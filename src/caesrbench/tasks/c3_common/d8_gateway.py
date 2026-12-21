"""D8 fixed-action lifecycle. Trusted task adapters supply complete snapshots."""
import uuid
import numpy as np
from caesrbench.tasks.c3_common.subgoal_gateway import Gateway as Base
from .d8_feedback import FeedbackConfig, visible
import copy
from .d8_history import Checkpoints, RequestDigests

class Gateway(Base):
    REQUEST_LIMIT=None
    ALLOW_IMAGE_OMISSION=True
    def __init__(self,*args,stage='development',feedback_config=None,final_max_ticks=60000,**kwargs):
        super().__init__(*args,**kwargs)
        self.feedback_config=FeedbackConfig.parse(feedback_config)
        self.final_max_ticks=final_max_ticks
        self._seen=RequestDigests()
        self.final=stage=='evaluation';self.checkpoints=Checkpoints();self.previous_score=self.world.public_result().get('completion_score');self.invalid_reason=None
        self._sample_cameras();self._checkpoint()
    def _sample_cameras(self):
        if hasattr(self.world,'camera_frames'):self.world.camera_frames(False)
        else:self.world.observe(include_arrays=False)
    def _checkpoint(self):
        capture=getattr(self.world,'snapshot',None) or self.world.task.snapshot
        self.checkpoints.append(dict(task=capture(),
            pending=copy.deepcopy(getattr(self.world,'_pending_frames',{})),
            samples=copy.deepcopy(getattr(self.world,'_sample_states',{})),
            frames={} if self.world.renderer_kind=='blender' else dict(getattr(self.world,'_frames',{}))))
    def _restore(self,index):
        saved=self.checkpoints[index]
        restore=getattr(self.world,'restore',None) or self.world.task.restore
        restore(saved['task'])
        self.world._frames=dict(saved['frames'])
        self.world._pending_frames=copy.deepcopy(saved['pending'])
        self.world._sample_states=copy.deepcopy(saved['samples'])
    def handle(self,request):
        # All transport callers receive the same public projection. Internal
        # result()/audit remain available to the trusted maintainer.
        with self._lock:
            raw=self._handle(request)
            return visible(raw,self.feedback_config,instruments=[f.name for f in self.spec.instruments])
    def get_time(self):
        elapsed=max(0.,self.budget.clock()-self.budget.start)
        return dict(total_seconds=self.budget.stage_seconds,elapsed_seconds=elapsed,remaining_seconds=max(0.,self.budget.stage_seconds-elapsed),deadline_monotonic=self.budget.start+self.budget.stage_seconds)
    def result(self):
        r=dict(self.world.public_result(),episode_id=self.episode_id,tick=self.tick,profile=self.profile,task_id=self.task_id)
        r.update(execution_stopped=bool(self.terminal or self.world.terminated or self.finished),can_continue=not bool(self.terminal or self.world.terminated or self.finished),termination_reason=self.terminal or self.world.termination_reason)
        if self.invalid_reason:r.update(valid=False,score=None,final_success=False,success=False,invalid_reason=self.invalid_reason)
        return r
    def observation(self,include_arrays=True):
        obs=self.world.observe(include_arrays=include_arrays)
        feedback=self.result();now=feedback.get('completion_score');feedback['completion_delta']=None if now is None or self.previous_score is None else now-self.previous_score
        return dict(schema_version='c3-observation-v2',episode_id=self.episode_id,tick=self.tick,time_s=self.tick*self.spec.control_dt_s,
                    **{f.name:obs[f.name] for f in self.spec.instruments},cameras=obs['cameras'],feedback=feedback,budget=self.get_time())
    def _end(self,reason):
        self.terminal=reason
        self.audit.append(dict(op='terminal',episode_id=self.episode_id,tick=self.tick,reason=reason))
        self.history[self.episode_id]=dict(report=self.result(),actions=[list(a) for a in self.actions])
        return self.result()
    def _dispatch(self,r,op):
        start=self.tick
        try:return self._operate(r,op)
        except Exception as exc:
            # Rendering/observation failure after committed actions: the request
            # gets a cached error receipt, so retry cannot execute those actions again.
            self.invalid_reason='observation_failure';self.terminal='observation_failure'
            self.audit.append(dict(op='infrastructure_error',tick=self.tick,error=repr(exc)))
            return dict(ok=False,error=dict(code='infrastructure_invalid',message=str(exc),kind='observation_failure'),
                        requested_actions=len(r.get('actions',[])) if op=='execute' else int(op=='step'),
                        executed_actions=max(0,self.tick-start),episode_actions=self.tick,terminal=self.result(),
                        stop_reason='observation_failure',recovery='rewind/reset required; completed actions retained')
    def _operate(self,r,op):
        images=r.get('include_images',True)
        if type(images) is not bool:return self._error('observation_options','include_images must be boolean')
        if op=='get_time':return dict(ok=True,**self.get_time())
        if self.finished:return self._error('finished','Development deadline reached',True)
        self.previous_score=self.result().get('completion_score')
        if op=='observe':return dict(ok=True,observation=self.observation(images))
        if op=='end_episode':
            result=self._end(self.terminal or 'end_episode')
            return dict(ok=True,terminal=result,observation=self.observation(images))
        if op=='export_actions':
            if r.get('episode_id',self.episode_id)!=self.episode_id:return self._error('episode','Only current effective branch can be exported')
            return dict(ok=True,episode_id=self.episode_id,actions=dict(control_dt_s=self.spec.control_dt_s,columns=self.spec.action_columns,
                action_chunks=[np.asarray(self.actions[i:i+4000],dtype='<f8') for i in range(0,len(self.actions),4000)],rows=len(self.actions)))
        if op in ('reset','rewind'):
            if self.final or (op=='rewind' and not self.feedback_config.allow_rewind):return self._error('forbidden','Recovery operation disabled')
            if op=='reset':
                previous=self.result();self._end(self.terminal or 'reset')
                self.world.reset();self.tick=0;self.actions=[];self.episode_id=uuid.uuid4().hex;self.checkpoints.close();self.checkpoints=Checkpoints()
                self._sample_cameras();self._checkpoint()
            else:
                if r.get('episode_id')!=self.episode_id or type(r.get('expected_tick')) is not int or r['expected_tick']!=self.tick:
                    return self._error('stale_tick','Episode or expected tick changed')
                n=r.get('n')
                if type(n) is not int or not 0<=n<=self.tick:return self._error('rewind','n must be an integer in [0,current tick]')
                target=self.tick-n;self.audit.append(dict(op='rewind',episode_id=self.episode_id,from_tick=self.tick,to_tick=target))
                self._restore(target);self.tick=target;del self.actions[target:];del self.checkpoints[target+1:]
            self.terminal=self.world.termination_reason;self.invalid_reason=None
            out=dict(ok=True,observation=self.observation(images))
            if op=='reset':out['previous_terminal']=previous
            return out
        if op not in ('step','execute'):return self._error('operation','Unknown operation; submit is an explicit controller tool')
        if self.terminal or self.world.terminated:return self._error('episode_stopped','Use rewind/reset before actions',True)
        if r.get('episode_id')!=self.episode_id or type(r.get('expected_tick')) is not int or r['expected_tick']!=self.tick:return self._error('stale_tick','Episode or expected tick changed')
        actions=[r.get('action')] if op=='step' else r.get('actions')
        if not isinstance(actions,list) or not 1<=len(actions)<=self.spec.batch_max_actions:return self._error('invalid_action','Batch length must be 1..'+str(self.spec.batch_max_actions))
        rows=[]
        for index,a in enumerate(actions):
            try:rows.append(self.spec.validate_action(a))
            except (ValueError,KeyError,TypeError) as exc:
                field=next((f.name for f in self.spec.actions if f.name in str(exc)), 'action')
                return dict(ok=False,error=dict(code='invalid_action',message=str(exc),batch_index=index,index_base=0,field=field),requested_actions=len(actions),executed_actions=0,episode_actions=self.tick)
        count=0;reason=None;error=None
        for row in rows:
            if self.budget.expired():reason='stage_timeout';self.finished=True;break
            if self.final and self.tick>=self.final_max_ticks:reason='action_limit';break
            try:self.world.step(row)
            except Exception as exc:
                self._restore(self.tick);self.invalid_reason='numerical_failure';reason='numerical_failure'
                self.audit.append(dict(op='infrastructure_error',tick=self.tick,error=repr(exc)))
                error=dict(code='infrastructure_invalid',kind='numerical_failure',message=str(exc));break
            self.tick+=1;count+=1;self.actions.append(row);self.budget.total_ticks+=1
            # Save committed physics even if camera sampling/rendering fails.
            self._checkpoint()
            self._sample_cameras()
            saved=self.checkpoints[-1]
            saved['pending']=copy.deepcopy(getattr(self.world,'_pending_frames',{}))
            saved['samples']=copy.deepcopy(getattr(self.world,'_sample_states',{}))
            saved['frames']={} if self.world.renderer_kind=='blender' else dict(getattr(self.world,'_frames',{}))
            self.checkpoints[-1]=saved
            self.audit.append(dict(op='step',episode_id=self.episode_id,tick=self.tick,action=row))
            if self.world.terminated:reason=self.world.termination_reason;break
        if reason:self._end(reason)
        out=dict(ok=error is None,observation=self.observation(images if error is None else False),requested_actions=len(rows),executed_actions=count,episode_actions=self.tick,stop_reason=reason)
        if error:out['error']=error
        if reason:out['terminal']=self.result()
        return out
