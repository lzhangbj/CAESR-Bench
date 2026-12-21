"""Latched progress checkpoints and current-state success, without state edits."""
import copy
import mujoco,numpy as np
from .mixer_quick import SEAT,RETURN

CHECKPOINTS=('lid_opened','old_returned','replacement','lid_closed')
LID_OPEN_ANGLE=.7

class QuickJudge:
    def __init__(self,model):
        # Generate near contacts in a judge-only model; the live solver's zero
        # margins must not silently erase the declared 0.2 mm release guard.
        self.m=copy.copy(model)
        for g in range(self.m.ngeom):
            if self.m.body(self.m.geom_bodyid[g]).name.startswith(('left_hand_','right_hand_')):
                self.m.geom_margin[g]=max(float(self.m.geom_margin[g]),.000201)
        self.scratch=mujoco.MjData(self.m);self.since=None;self.success=False
        self.predicates=dict(replacement=False,old_returned=False,lid_closed=False)
        self.checkpoints=dict.fromkeys(CHECKPOINTS,False)
        self.checkpoint_times=dict.fromkeys(CHECKPOINTS,None)
        self.hands_clear=False;self.quiet=False
    def update(self,data):
        m,s=self.m,self.scratch;s.qpos[:]=data.qpos;s.qvel[:]=data.qvel
        mujoco.mj_kinematics(m,s);mujoco.mj_comPos(m,s);mujoco.mj_collision(m,s)
        new=s.body('new_gearbox');old=s.body('old_gearbox')
        angle=2*np.arccos(np.clip(abs(float(new.xquat[0])),0.,1.))
        replacement=np.linalg.norm(new.xpos-SEAT)<.002 and angle<np.radians(5) and np.linalg.norm(old.xpos-SEAT)>.06
        returned=np.linalg.norm(old.xpos-RETURN)<.004
        closed=abs(float(data.joint('lid_hinge').qpos[0]))<.03
        self.predicates=dict(replacement=bool(replacement),old_returned=bool(returned),lid_closed=bool(replacement and closed))
        reached=dict(lid_opened=float(data.joint('lid_hinge').qpos[0])>=LID_OPEN_ANGLE,
                     old_returned=returned,replacement=replacement,
                     lid_closed=replacement and returned and closed)
        for name in CHECKPOINTS:
            if reached[name] and not self.checkpoints[name]:
                self.checkpoints[name]=True
                self.checkpoint_times[name]=float(data.time)
        self.hands_clear=not any(c.dist<=.0002 and any(m.body(m.geom_bodyid[g]).name.startswith(('left_hand_','right_hand_')) for g in c.geom) and any(not m.body(m.geom_bodyid[g]).name.startswith(('left_','right_')) for g in c.geom) for c in s.contact)
        self.quiet=bool(np.max(abs(data.qvel))<.05)
        eligible=all(self.checkpoints.values()) and all(self.predicates.values()) and self.hands_clear and self.quiet
        if not eligible:self.since=None
        elif self.since is None:self.since=float(data.time)
        self.success=bool(eligible and float(data.time)-self.since>=1.-1e-9)
        return self.success
