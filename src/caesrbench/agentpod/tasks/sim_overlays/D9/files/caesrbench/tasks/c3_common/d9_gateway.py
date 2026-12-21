"""Shared D9 session machine; task physics/scoring remain in task adapters.

Returns complete records to the authenticated trusted controller. The guest proxy
and policy mailbox apply d9_feedback before exposing any of these records.
"""
import copy
import time
import uuid
from .subgoal_gateway import Gateway as Base
from .d9_feedback import FeedbackConfig

class Gateway(Base):
    REQUEST_LIMIT=None
    def __init__(self,*args,stage='development',feedback_config=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.final=stage=='evaluation'
        self.feedback_config=FeedbackConfig.parse(feedback_config)
        self._final_initialized=False
        if not self.final:self.budget.horizon=None
        self.checkpoints=[];self._previous_score=0.
        self.world.camera_frames(False);self._checkpoint()

    def _checkpoint(self):
        pending=dict(self.checkpoints[-1]['pending']) if self.checkpoints else {}
        pending.update(copy.deepcopy(self.world._pending_frames))
        # Deferred Blender samples can be re-rendered from saved poses. Do not
        # retain every historical RGB array in a wall-time-only dev session.
        frames={} if self.world.defer_blender_frames and self.world.renderer_kind=='blender' else dict(self.world._frames)
        self.checkpoints.append(dict(task=self.world.task.snapshot(),frames=frames,pending=pending))

    def observation(self,include_arrays=True):
        out=super().observation(include_arrays and (self.world.terminated or self.tick % getattr(self,'camera_every_ticks',1)==0))
        out['time_s']=getattr(self.world,'execution_time_s',out['time_s'])
        scoring=self.world.task.score()
        out['feedback'].update(completion_score=scoring['completion_score'],
            completion_delta=scoring['completion_score']-self._previous_score,
            success=scoring['success'],subgoals=scoring['subgoals'],progress=scoring['progress'],
            terminated=bool(self.terminal or self.world.terminated),can_continue=not bool(self.terminal or self.world.terminated or self.finished))
        if self.final:
            out['case']='evaluation';out['budget']={'episode_ticks_remaining':max(0,self.budget.horizon-self.tick)}
        else:out['budget']=self.get_time()
        return out

    def result(self):
        out=super().result();feedback=self.world.feedback()
        out['time_s']=getattr(self.world,'execution_time_s',out['time_s'])
        for key in ('branch_valid','reasons','details','failure'):
            if key in feedback:out[key]=feedback[key]
        out['task_failure']=getattr(self.world.task,'failure',None) or self.world.termination_reason
        out['terminated']=bool(self.terminal or self.world.terminated)
        out['can_continue']=not bool(self.terminal or self.world.terminated or self.finished)
        if self.final:out['case']='evaluation'
        if hasattr(self.world,'adjust_terminal_result'):out=self.world.adjust_terminal_result(out,self.terminal)
        return out

    def get_time(self):
        elapsed=max(0.,self.budget.clock()-self.budget.start)
        return dict(elapsed_seconds=elapsed,remaining_seconds=max(0.,self.budget.stage_seconds-elapsed),
                    deadline_monotonic=self.budget.start+self.budget.stage_seconds,
                    total_seconds=self.budget.stage_seconds)

    def _dispatch(self,r,op):
        if self.finished:return self._error('finished','Session has ended',True)
        if op=='configure_observation':
            validator=getattr(self.world,'validate_observation_options',None)
            if validator is None:return self._error('operation','Observation configuration is not supported')
            try:options=validator({k:r[k] for k in ('camera_every_ticks','cameras') if k in r})
            except ValueError as exc:return self._error('observation_options',str(exc))
            self.camera_every_ticks=options['camera_every_ticks'];self.world.requested_cameras=set(options['cameras'])
            return dict(ok=True,**options)
        if op=='__reset_case':
            if not self.final or self._final_initialized:return self._error('forbidden','Final initialization already used')
            self._final_initialized=True
            op='reset'
        elif op=='reset' and self.final:return self._error('forbidden','Final evaluation cannot reset')
        if op=='get_time':return dict(ok=True,**self.get_time())
        if op=='observe':return dict(ok=True,observation=self.observation(),case_file=self._case_file())
        if op=='reset':
            case=r.get('case',self.case)
            if case not in self.case_names:return self._error('case','Unknown permitted case')
            self._end('reset')
            if case!=self.case:self.world.select_case(case)
            self.world.reset();self.case=case
            self.tick=0;self.episode_id=uuid.uuid4().hex;self.terminal=None;self.actions=[]
            self._previous_score=0.;self.checkpoints=[];self.world.camera_frames(False);self._checkpoint()
            return dict(ok=True,observation=self.observation(),case_file=self._case_file())
        if op=='rewind':
            if self.final or not self.feedback_config.allow_rewind:return self._error('forbidden','Rewind is disabled')
            n=r.get('n')
            if type(n) is not int or not 0<=n<=self.tick:return self._error('rewind','n must be an integer in [0,current tick]')
            before=self.world.task.score()['completion_score'];target=self.tick-n;s=self.checkpoints[target]
            self.audit.append(dict(op='rewind',from_tick=self.tick,to_tick=target,episode_id=self.episode_id))
            self.world.task.restore(s['task']);self.world._frames=dict(s['frames']);self.world._pending_frames=copy.deepcopy(s['pending'])
            self.tick=target;del self.actions[target:];del self.checkpoints[target+1:]
            self.terminal=self.world.termination_reason;self._previous_score=before
            return dict(ok=True,observation=self.observation())
        if op=='end_episode':
            # A report, not a dev freeze. The final outer controller stops separately.
            if self.final:return dict(ok=True,terminal=self._end('policy_stop'))
            return dict(ok=True,terminal=self.result(),observation=self.observation())
        if op=='export_actions':return super()._dispatch(r,op)
        if op not in ('step','execute'):return self._error('operation','Unknown operation')
        if self.terminal:return self._error('episode_terminal','Task stopped; dev may rewind/reset',True)
        if r.get('episode_id')!=self.episode_id or (type(r.get('expected_tick')) is not int or r['expected_tick']!=self.tick):return self._error('stale_tick','Episode/tick changed')
        rows=[]
        try:
            actions=[r['action']] if op=='step' else r['actions']
            if not isinstance(actions,list) or not 1<=len(actions)<=self.spec.batch_max_actions:raise ValueError('Expected 1..%d actions' % self.spec.batch_max_actions)
            for i,a in enumerate(actions):
                try:rows.append(self.spec.validate_action(a))
                except (ValueError,TypeError,KeyError) as exc:
                    return dict(ok=False,requested_actions=len(actions),executed_actions=0,error=dict(code='invalid_action',batch_index=i,field='/'.join(f.name for f in self.spec.actions),message=str(exc),index_base=0))
        except (KeyError,TypeError,ValueError) as exc:return self._error('invalid_action',str(exc))
        count=0;reason=None
        run_remaining=r.get('run_remaining',len(rows))
        if type(run_remaining) is not int or run_remaining<0:return self._error('invalid_action','Invalid run limit')
        self._previous_score=self.world.task.score()['completion_score']
        for row in rows[:run_remaining]:
            if self.budget.expired():reason='stage_timeout';self.finished=True;break
            if self.final and self.tick>=self.budget.horizon:reason='horizon';break
            try:self.world.step(row)
            except Exception as exc:
                # Restore the last committed state, never score half an action.
                self.world.task.restore(self.checkpoints[-1]['task'])
                self.audit.append(dict(op='step_failed',tick=self.tick+1,episode_id=self.episode_id,action=row,
                                       error_type=type(exc).__name__,error=str(exc)[:1000]))
                return dict(ok=False,error=dict(code='simulator_failure',message=str(exc)),requested_actions=len(rows),executed_actions=count)
            self.tick+=1;count+=1;self.budget.total_ticks+=1;self.actions.append(row)
            self.world.camera_frames(False);self._checkpoint()
            self.audit.append(dict(op='step',tick=self.tick,episode_id=self.episode_id,action=row))
            if self.world.terminated:reason=self.world.termination_reason;break
        if not reason and self.final and self.tick>=self.budget.horizon:reason='horizon'
        if not reason and count<len(rows):reason='max_steps'
        terminal=self._end(reason) if reason and reason!='max_steps' else None
        out=dict(ok=True,observation=self.observation(),requested_actions=len(rows),executed_actions=count,stop_reason=reason)
        if terminal is not None:out['terminal']=terminal
        return out

    def _case_file(self):
        result=self.world.public_case()
        result=dict(result)
        result['profile']=self.profile
        if self.final:
            for key in ('name','case_name','case'):
                if key in result:result[key]='evaluation'
            for key in ('seed','case_id','group','split'):result.pop(key,None)
        return result
