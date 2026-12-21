"""One D7.5 trajectory. Only explicit public views cross the simulator boundary."""
from dataclasses import dataclass, asdict
from copy import deepcopy
from caesrbench.tasks.c3_common.request_validation import fingerprint
import math
from caesrbench.tasks.c3_common.subgoal_gateway import Gateway as BaseGateway

from caesrbench.tasks.c3_common.online_feedback import FeedbackConfig


class Gateway(BaseGateway):
    REQUEST_LIMIT=None
    ALLOW_IMAGE_OMISSION=False

    def __init__(self,*args,feedback_config=None,**kwargs):
        super().__init__(*args,**kwargs)
        if self.mode!='online':raise ValueError('D7.5 requires online mode')
        self.visibility=FeedbackConfig.parse(feedback_config)
        self.invalid=False;self.fault=None;self._report=None;self._receipts={}
        self._last_valid=deepcopy(self.world.result())

    def _feedback(self):
        r=self._last_valid if self.invalid else self.world.public_result()
        value=dict(terminated=self.finished,can_continue=not self.finished,valid=not self.invalid,
                   current_target=self.world.physics.judge.public()['current_target'])
        if self.visibility.task_success:value['success']=bool(r['success'] and not self.invalid)
        if self.visibility.task_progress:
            value['checkpoints']={k:bool(v['credit']) for k,v in r['subgoals'].items()}
            value['hits']=sum(value['checkpoints'].values())

        return value

    def observation(self,include_arrays=True):
        obs=super().observation(include_arrays)
        obs['feedback']=self._feedback()
        return obs

    def public_terminal(self):
        reason=self.terminal
        if reason=='success' and not self.visibility.task_success:reason='task_ended'
        return dict(episode_id=self.episode_id,tick=self.tick,control_ticks=self.tick,
                    time_s=self.tick*self.spec.control_dt_s,termination_reason=reason,**self._feedback())

    def result(self):
        if self._report is not None:return deepcopy(self._report)
        out=deepcopy(self._last_valid) if self.invalid else self.world.result()
        out.update(episode_id=self.episode_id,tick=self.tick,time_s=self.tick*self.spec.control_dt_s,
                   task_id=self.task_id,profile=self.profile,mode=self.mode,termination_reason=self.terminal,
                   valid=not self.invalid,status='invalid' if self.invalid else 'evaluated')
        if self.invalid:
            out.update(score=None,completion_score=None,efficiency_score=None,success=False,fault=self.fault)
        return out

    def _end(self,reason):
        if self.terminal is None:
            self.terminal=reason;self.finished=True
            self._report=deepcopy(self.result())
            self.history[self.episode_id]={'report':deepcopy(self._report)}
            self.audit.append(dict(op='terminal',tick=self.tick,reason=reason))
        return self.result()

    def _fault(self,exc):
        # Keep residual evidence private and JSON finite; never resume this world.
        self.invalid=True;self._report=None
        self.world.invalid_reason=self.world.invalid_reason or (type(exc).__name__+": "+str(exc))
        self.fault=dict(type=type(exc).__name__,message=str(exc),completed_tick=self.tick,
            physics_time_s=float(self.world.data.time) if math.isfinite(self.world.data.time) else None,
            qpos=[float(v) if math.isfinite(v) else None for v in self.world.data.qpos])
        self.terminal=None
        self._end('simulator_failure')

    def terminate(self,reason='agent_stop'):
        with self._lock:
            if self.terminal is None:
                if reason in ('agent_fault','infrastructure_error','simulator_failure'):
                    self._fault(RuntimeError('Trusted service ended an invalid run'))
                else:
                    if self.world.terminated:reason='success'
                    elif reason=='success':reason='finish'
                    self._end(reason)
            return self.result()

    def _error(self,code,message,terminal=False):
        out=dict(ok=False,error=dict(code=code,message=message))
        if terminal:out['terminal']=self.public_terminal()
        return out

    def _handle(self,r):
        if not isinstance(r,dict) or r.get('session_id')!=self.session_id:return self._error('unauthorized','Invalid session')
        rid=r.get('request_id')
        if not isinstance(rid,str) or not 1<=len(rid)<=128:return self._error('request_id','A bounded request ID is required')
        try:
            digest=fingerprint(r,128*1024)
        except ValueError:return self._error('request_format','Finite bounded JSON required')
        if rid in self._seen:
            if self._seen[rid]!=digest:return self._receipt(r,self._error('retry_conflict','Request ID has a different payload'))
            if rid in self._cache:return self._cache[rid]
            out=self._receipt(r,self._error('response_expired','Already processed; no action repeated. Observe current state.',self.finished))
            if rid in self._receipts:out['original_executed_actions']=self._receipts[rid]
            return out
        if not self.finished and self.budget.expired():self._end('stage_timeout')
        out=self._receipt(r,self._dispatch(r,r.get('op')))
        if 'executed_actions' in out:self._receipts[rid]=out['executed_actions']
        self.audit.append(dict(op='request',request_id=rid,digest=digest,tick=self.tick,ok=out.get('ok'),error=(out.get('error') or {}).get('code')))
        self._seen[rid]=digest;self._cache[rid]=out
        while len(self._cache)>4:self._cache.popitem(last=False)
        return out

    def _receipt(self,r,out):
        if r.get('op') in ('step','execute','refresh_ball'):
            requested=(len(r['actions']) if isinstance(r.get('actions'),list) else None) if r['op']=='execute' else (1 if r['op']=='refresh_ball' or 'action' in r else None)
            out.setdefault('requested_actions',requested)
            out.setdefault('executed_actions',0)
            out.update(control_ticks=self.tick,episode_id=self.episode_id,
                       terminated=self.finished,can_continue=not self.finished)
            if self.finished:out.setdefault('terminal',self.public_terminal())
        return out

    def _observe_reply(self,images=True):
        out=dict(ok=not self.invalid)
        if not self.invalid:
            try:out['observation']=self.observation(images)
            except Exception as exc:self._fault(exc);out['ok']=False
        if self.invalid:out['error']=dict(code='simulator_failure',message='Simulator or observation failed; run invalid')
        if self.finished:out['terminal']=self.public_terminal()
        return out

    def _dispatch(self,r,op):
        if op in ('reset','rewind','end_episode','export_actions'):return self._error('forbidden','One irrevocable episode; operation forbidden')
        if op=='get_time':
            now=self.budget.clock();elapsed=max(0.,now-self.budget.start)
            out=dict(ok=True,elapsed_seconds=elapsed,remaining_seconds=max(0.,self.budget.stage_seconds-elapsed),
                     deadline_monotonic=self.budget.start+self.budget.stage_seconds,control_ticks=self.tick)
            if self.finished:out['terminal']=self.public_terminal()
            return out
        if op not in ('observe','finish','step','execute','refresh_ball'):return self._error('operation','Unknown operation')
        images=r.get('include_images',True)
        if type(images) is not bool or not images:return self._error('observation_options','D7.5 requires include_images=True')
        if op=='observe':return self._observe_reply(images)
        if op=='finish':
            self._end('finish')
            return self._observe_reply(images)
        if self.finished:return self._error('finished','Episode ended; no further actions',True)
        if r.get('episode_id')!=self.episode_id or type(r.get('expected_tick')) is not int or r['expected_tick']!=self.tick:
            return self._error('stale_tick','Observe to establish current episode/tick')
        if op=='refresh_ball':
            before=self.world.tick
            try:
                refreshed=self.world.refresh_ball()
                if refreshed['status']=='spawn_blocked':
                    return self._error('spawn_blocked','Move robot away from the fixed spawn volume')
                self.tick+=1;self.budget.total_ticks+=1
                self._last_valid=deepcopy(self.world.result())
                self.audit.append(dict(op='refresh_ball',tick=self.tick,generation=refreshed['generation']))
                if self.world.terminated:self._end('success')
                elif self.budget.expired():self._end('stage_timeout')
            except Exception as exc:
                if self.world.tick==before+1 and self.tick==before:
                    self.tick+=1;self.budget.total_ticks+=1
                self._fault(exc)
            out=self._observe_reply(images)
            if not self.invalid:out['refresh']=refreshed
            out.update(requested_actions=1,executed_actions=self.world.tick-before,control_ticks=self.tick)
            return out
        try:
            batch=[r['action']] if op=='step' else r['actions']
            if not isinstance(batch,list) or not 1<=len(batch)<=self.spec.batch_max_actions:raise ValueError('Batch must contain 1–20 actions')
        except (KeyError,ValueError,TypeError) as exc:return self._error('invalid_action',str(exc))
        rows=[]
        for index,a in enumerate(batch):
            try:rows.append(self.spec.validate_action(a))
            except (ValueError,TypeError,KeyError) as exc:
                out=self._error('invalid_action',str(exc));out['error']['action_index']=index
                out.update(requested_actions=len(batch),executed_actions=0,control_ticks=self.tick)
                return out
        executed=0
        for row in rows:
            if self.budget.expired():self._end('stage_timeout');break
            before=self.world.tick
            try:self.world.step(row)
            except Exception as exc:
                if self.world.tick==before+1:self._record_action(row);executed+=1
                self._fault(exc);break
            self._record_action(row);executed+=1
            # A started action completes atomically. A valid successful boundary
            # wins over wall expiry observed after it; faults always invalidate.
            if self.world.terminated:self._end('success');break
            if self.budget.expired():self._end('stage_timeout');break
        out=self._observe_reply(images)
        out.update(requested_actions=len(rows),executed_actions=executed,control_ticks=self.tick)
        return out

    def _record_action(self,row):
        self.tick+=1;self.budget.total_ticks+=1;self.actions.append(list(row))
        self._last_valid=deepcopy(self.world.result())
        self.audit.append(dict(op='step',episode_id=self.episode_id,tick=self.tick))
