"""Same flexible-hoist dynamics with explicit numerical-fault classification."""
import mujoco
import numpy as np
from .flex_scene import World as BaseWorld, DT, CONTROL_DT, SEGMENTS

# Capacity exhaustion and invalid integration/input state invalidate this action.
# INERTIA is a diagnostic, not by itself evidence that integration was reset.
INVALID_WARNINGS=tuple(int(getattr(mujoco.mjtWarning, name)) for name in (
    'mjWARN_CONTACTFULL','mjWARN_CNSTRFULL',
    'mjWARN_BADQPOS','mjWARN_BADQVEL','mjWARN_BADQACC','mjWARN_BADCTRL'))

def validate_substep(w, before_time, before_warnings):
    d=w.d
    if not np.isfinite(d.time) or abs(d.time-(before_time+DT))>1e-9:
        raise RuntimeError('Invalid integration time or internal reset')
    if any(not np.isfinite(getattr(d,k)).all() for k in ('qpos','qvel','qacc','ctrl','actuator_force')):
        raise RuntimeError('Nonfinite simulator state')
    if any(d.warning.number[i]>before_warnings[i] for i in INVALID_WARNINGS):
        raise RuntimeError('Invalid integration or capacity exhaustion')

class World(BaseWorld):
    def step(self,cmd):
        vals=np.array([cmd.slew,cmd.luff,cmd.length,cmd.yaw,cmd.gate]);lo=[-.95,.2,.5,-3.3,0];hi=[.95,1.25,6.,3.3,.44]
        if not np.isfinite(vals).all() or np.any(vals<lo) or np.any(vals>hi):raise ValueError('Invalid command')
        rates=np.array([.10,.08,.5,.30]);desired=np.array([cmd.slew,cmd.luff,cmd.yaw,cmd.gate])
        for _ in range(round(CONTROL_DT/DT)):
            self.targets+=np.clip(desired-self.targets,-rates*DT,rates*DT)
            delta=float(np.clip(cmd.length-self.length,-.28*DT,.28*DT));self.length+=delta
            self.d.ctrl[:4]=self.targets;self.d.ctrl[4:]=self.length/SEGMENTS
            # Dashpot acts on extension rate, including uniform rest-length payout.
            taut=self.d.ten_length[2:]>self.length/SEGMENTS
            c=600*taut
            self.m.actuator_biasprm[4:,2]=-c
            self.m.actuator_biasprm[4:,0]=c*delta/(DT*SEGMENTS)
            before_time=float(self.d.time)
            before_warnings=self.d.warning.number.copy()
            mujoco.mj_step(self.m,self.d)
            validate_substep(self, before_time, before_warnings)
            if self.d.ncon:self.max_penetration=max(self.max_penetration,max(0.,-float(min(self.d.contact.dist))))
        self.tensions=-self.d.actuator_force[[4,4+SEGMENTS]].copy();self.command=cmd;self.ticks+=1
