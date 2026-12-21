"""D8.1 v5 preserves v4 physics; current checkpoints and recoverable snapshots."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks


from collections import deque

import mujoco

import numpy as np

CONTROL_DT = .02

from .scene import World
from .robot_scene import Spec
from .initialization import settle

from .control import JointControl

from .evaluation import EvaluationSpec,measure

from caesrbench.tasks.c3_common.subgoal_scoring import ScoringContract,SubGoal,score

SUBGOALS=tuple(SubGoal(n,1.,description=d) for n,d in [
 ('guide_A','Cable inside slot A'),('guide_B','Cable inside slot B'),
 ('plug_inserted','Keyed plug seated'),('locked','Both collar lugs retained behind the ears')])

def contract():
    return ScoringContract('d81-current-r1000-20261101',SUBGOALS,reference_ticks('D8.1'),1.,CONTROL_DT,2,success_bonus=0.,efficiency_max=40.,reference_status='User-selected R; reference and agent runs deferred')

def metadata():
    out=contract().metadata();out.update(formula='15*C+40*G*min(1,1000/max(N,1)); G=(C==4)',window_samples=1,window_seconds=0.,subgoal_role='Current state only; no order, release, stability or historical credit',partial_max=45.,full_success_min=60.,reference_ticks=1000)
    return out

class D81Task:
    def __init__(self,scoring=None,scene_spec=None,*,use_initialization_cache=True):
        self.world=World(robots=True,spec=scene_spec or Spec(instrumented=True))
        self.world.model,self.world.data=self.world.m,self.world.d
        self.control=JointControl(self.world);self.contract=scoring or contract();self.evaluation=EvaluationSpec()
        self.state_spec=mujoco.mjtState.mjSTATE_INTEGRATION
        self.initialization=settle(self.world,use_cache=use_initialization_cache)
        self.initial=np.zeros(mujoco.mj_stateSize(self.world.m,self.state_spec));mujoco.mj_getState(self.world.m,self.world.d,self.initial,self.state_spec)
        self._observation_data=mujoco.MjData(self.world.m);self._snapshot=np.zeros_like(self.initial)
        self._observation_pending=False
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.world.m,self.world.d)
        mujoco.mj_resetData(self.world.m,self._observation_data)
        mujoco.mj_setState(self.world.m,self.world.d,self.initial,self.state_spec)
        warm=self.world.d.qacc_warmstart.copy();mujoco.mj_forward(self.world.m,self.world.d);self.world.d.qacc_warmstart[:]=warm
        self.ticks=0;self.actions=[];self.terminated=False;self.peak_penetration_m=0.
        self.samples=deque(maxlen=self.contract.window_samples);self._capture()

    def _capture(self):
        mujoco.mj_getState(self.world.m,self.world.d,self._snapshot,self.state_spec)
        mujoco.mj_setState(self.world.m,self._observation_data,self._snapshot,self.state_spec)
        # All checkpoints use current qpos and body/geom transforms. Computing
        # these needs kinematics, not a second contact/constraint solve. Full
        # forces and sensors are materialized only when an observation is read.
        mujoco.mj_kinematics(self.world.m,self._observation_data)
        self._observation_pending=True
        self.samples=deque([measure(self.world.m,self._observation_data,self.evaluation)],maxlen=1)

    @property
    def observation_data(self):
        if self._observation_pending:
            mujoco.mj_forward(self.world.m,self._observation_data)
            self._observation_pending=False
        return self._observation_data

    def step(self,row):
        before=self.snapshot()
        try:self._integrate(row)
        except RuntimeError:
            self.restore(before);self.terminated='numerical_failure';raise

    def score(self):
        if self.terminated=='numerical_failure':
            return dict(score=None,success=False,valid=False,invalid_reason='numerical_failure',control_ticks=self.ticks)
        s=self.samples[-1];out=score(self.contract,{k:float(v) for k,v in s['goals'].items()},self.ticks)
        out.update(valid=True,reasons=s['reasons']);return out

    def _integrate(self,row):
        if self.terminated:raise RuntimeError('Episode has terminated')
        target=np.asarray(row,dtype=float);m,d=self.world.m,self.world.d
        if target.shape!=(m.nu,) or not np.isfinite(target).all() or np.any(target<m.actuator_ctrlrange[:,0]) or np.any(target>m.actuator_ctrlrange[:,1]):raise ValueError('Invalid nominal joint target')
        dofs=m.jnt_dofadr[m.actuator_trnid[:,0]]
        try:
            for _ in range(round(CONTROL_DT/m.opt.timestep)):
                self.control._step_nominal_validated(target,dofs)
                if d.ncon:self.peak_penetration_m=max(self.peak_penetration_m,-float(d.contact.dist.min()))
                if self.peak_penetration_m>.004:raise RuntimeError('Numerical contact penetration exceeds 4 mm')
        except RuntimeError:
            self.terminated='numerical_failure';raise
        self.actions.append(target.tolist());self.ticks+=1;self._capture()

    def snapshot(self):
        state=np.empty_like(self.initial);mujoco.mj_getState(self.world.m,self.world.d,state,self.state_spec)
        return dict(state=state,ticks=self.ticks,terminated=self.terminated,peak=self.peak_penetration_m,
                    bias=self.world.d.qfrc_bias.copy(),warnings=self.world.d.warning.number.copy(),warning_info=self.world.d.warning.lastinfo.copy())

    def restore(self,s):
        m,d=self.world.m,self.world.d
        mujoco.mj_resetData(m,d);mujoco.mj_setState(m,d,s['state'],self.state_spec)
        warm=d.qacc_warmstart.copy();mujoco.mj_forward(m,d);d.qacc_warmstart[:]=warm
        d.qfrc_bias[:]=s['bias']
        d.warning.number[:]=s['warnings'];d.warning.lastinfo[:]=s['warning_info']
        self.ticks=s['ticks'];self.terminated=s['terminated'];self.peak_penetration_m=s['peak']
        del self.actions[self.ticks:];self._capture()
