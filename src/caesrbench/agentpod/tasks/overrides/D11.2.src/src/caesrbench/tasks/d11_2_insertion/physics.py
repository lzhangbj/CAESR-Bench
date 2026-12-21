"""Continuous finite-effort rigid contact. No workpiece resets between actions."""
import time
import mujoco
import numpy as np
from .model import build,DT,SUBSTEPS
from .control import INITIAL_COMMAND,ARM_SLEW,FINGER_WIDTH_SLEW,expand,validate_action

class Physics:
    def __init__(self):
        if mujoco.__version__!='3.17.0':raise RuntimeError('MuJoCo 3.17.0 is required')
        self.m,self.xml,self.scene=build();self.d=mujoco.MjData(self.m)
        ids=[self.m.joint(f'a{a}_{n}').id for a in (0,1) for n in [*[f'joint{i}' for i in range(1,8)],'finger_joint1','finger_joint2']]
        self.qa=self.m.jnt_qposadr[ids];self.va=self.m.jnt_dofadr[ids]
        self.kp=np.array(([2500]*4+[1500]*3+[2500]*2)*2);self.kd=np.array(([80]*4+[40]*3+[30]*2)*2)
        self.caps=np.array(([87]*4+[12]*3+[30]*2)*2);self.slew=np.array(([ARM_SLEW]*7+[FINGER_WIDTH_SLEW])*2)
        self.reset()
    def reset(self):
        mujoco.mj_resetData(self.m,self.d);self.target=np.array(INITIAL_COMMAND);self.d.qpos[self.qa]=expand(self.target)
        mujoco.mj_forward(self.m,self.d);self.tick=0
    def step(self,action,*,audit=None):
        start=time.perf_counter();action=validate_action(action)
        target=self.target+np.clip(action-self.target,-self.slew*DT*SUBSTEPS,self.slew*DT*SUBSTEPS)
        previous=expand(self.target);goal=expand(target)
        for sub in range(SUBSTEPS):
            reference=previous+(goal-previous)*((sub+1)/SUBSTEPS)
            self.d.ctrl[:]=np.clip(self.kp*(reference-self.d.qpos[self.qa])-self.kd*self.d.qvel[self.va]+self.d.qfrc_bias[self.va],-self.caps,self.caps)
            mujoco.mj_step(self.m,self.d)
            if audit is not None:audit(self.m,self.d)
            if not np.isfinite(self.d.qpos).all() or not np.isfinite(self.d.qvel).all() or any(w.number for w in self.d.warning):
                raise RuntimeError('Numerical simulator failure')
        mujoco.mj_forward(self.m,self.d);self.target=target;self.tick+=1
        return time.perf_counter()-start
    def state(self):
        """Private renderer bridge only. Never returned by target observations."""
        return dict(body_pos=self.d.xpos.tolist(),body_quat=self.d.xquat.tolist())
