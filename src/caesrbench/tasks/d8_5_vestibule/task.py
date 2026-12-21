from caesrbench.tasks.c3_common.scoring_math import checkpoint_score
"""D8.5 event/terminal scoring candidate. Geometry/torso speed await validation."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from collections import deque
from copy import deepcopy
import math
import mujoco
import numpy as np
from .robot import TiagoWorld,TRAVEL,CLOSE_DAMPING,OPEN_DAMPING
from caesrbench.tasks.c3_common import d8_state

WEIGHTS=dict(opened=5,door1=15,door2=20,parked_closed=10,stowed=5,stopped=5)
GOAL=(2.7,3.7,-1.,1.)
TORSO_SPEED=.02


def envelope(x,y,yaw):
    ex=abs(math.cos(yaw))*.36+abs(math.sin(yaw))*.30
    ey=abs(math.sin(yaw))*.36+abs(math.cos(yaw))*.30
    return x-ex,x+ex,y-ey,y+ey


class Physics(TiagoWorld):
    def scoring_pose(self):
        # mj_step integrates qpos after computing xpos/xmat. Read the completed
        # substep without mj_forward, which would alter controller caches.
        x,y=self.data.qpos[:2]
        qw,qx,qy,qz=self.data.qpos[3:7]
        return x,y,math.atan2(2*(qw*qz+qx*qy),1-2*(qy*qy+qz*qz))

    def scoring_up_z(self):
        qx,qy=self.data.qpos[4:6]
        return 1-2*(qx*qx+qy*qy)

    def __init__(self,**kwargs):
        super().__init__(**kwargs)
        # Outboard, distal optical centres clear the wrist housing. Keep the
        # existing orientation toward the fingertips and all physical geometry.
        for side,sign in (('left',-1),('right',1)):
            self.model.cam_pos[self.model.camera(side+'_wrist').id]=(.075,0,sign*.15)
        # The original X=.10 optical centre was inside the head shell (front
        # X=.108). Put the entrance pupil outside it; keep orientation/FOV.
        self.model.cam_pos[self.model.camera('head').id]=(.120,.080,0.)
        mujoco.mj_forward(self.model,self.data)

    def apply_latches(self):
        a1,a2=[abs(self.door_angle(n)) for n in ('door1','door2')]
        lever=self.data.qpos[self.model.joint('handle1').qposadr[0]]
        bar=self.data.qpos[self.model.joint('bar2').qposadr[0]]
        self.latched['door1']=(self.latched['door1'] or a1<math.radians(.5)) and lever<=math.radians(25)
        self.latched['door2']=(self.latched['door2'] or a2<math.radians(.5)) and not (bar>.015 and a1<math.radians(1))
        for i,name in enumerate(('door1','door2')):
            j=self.doors[name]
            self.model.jnt_range[j.id]=(0,math.radians(.5) if self.latched[name] else math.radians(110))
            self.model.dof_damping[j.dofadr[0]]=CLOSE_DAMPING[i] if self.data.qvel[j.dofadr[0]]<0 else OPEN_DAMPING[i]


class Task:
    def __init__(self):
        self.world=Physics();self.reset()
    @property
    def ticks(self):return self.world.tick
    def reset(self):
        self.world.reset();self.terminated=False;self.earned=dict(opened=False,door1=False,door2=False)
        self.pending=dict(self.earned);self.crossing={n:False for n in ('door1','door2')}
        self.samples=deque(maxlen=21);self.samples.append(self.sample())
        self.world.observe_substep=self.monitor
    def monitor(self,w):
        d=w.data
        if not (np.isfinite(d.qpos).all() and np.isfinite(d.qvel).all() and np.isfinite(d.qacc).all()):
            raise RuntimeError('Nonfinite simulator state')
        # Numerical corruption and exhausted contact/constraint capacity make
        # the run invalid. A singular-inertia warning alone is not a reset.
        invalid_warnings=('mjWARN_BADQPOS','mjWARN_BADQVEL','mjWARN_BADQACC',
                          'mjWARN_BADCTRL','mjWARN_CONTACTFULL','mjWARN_CNSTRFULL')
        if any(d.warning.number[int(getattr(mujoco.mjtWarning,name))] for name in invalid_warnings):
            raise RuntimeError('MuJoCo integration failure')
        if w.scoring_up_z()<=math.cos(math.pi/4):self.terminated='safety_tilt'
        if abs(w.door_angle('door1'))>=math.radians(30):self.pending['opened']=True
        lo,hi,ylo,yhi=envelope(*w.scoring_pose())
        for name,x in (('door1',0.),('door2',1.35)):
            if hi<x-.05:self.crossing[name]=True
            if lo<=x+.05 and hi>=x-.05 and (ylo<-.5 or yhi>.5):self.crossing[name]=False
            if lo>x+.05 and self.crossing[name]:
                if name=='door1' or self.pending['door1']:self.pending[name]=True
                self.crossing[name]=False
    def sample(self):
        w=self.world;d=w.data;lo,hi,ylo,yhi=envelope(*w.scoring_pose())
        goal=bool(self.earned['door2'] and lo>=GOAL[0] and hi<=GOAL[1] and ylo>=GOAL[2] and yhi<=GOAL[3])
        armerr=max(float(np.max(np.abs(d.qpos[w.arms[s]['q']]-TRAVEL[s]))) for s in w.arms)
        armspeed=max(float(np.max(np.abs(d.qvel[w.arms[s]['v']]))) for s in w.arms)
        torso=float(abs(d.qvel[w.model.joint('torso_lift_joint').dofadr[0]]))
        return dict(parked_closed=bool(goal and all(abs(w.door_angle(n))<math.radians(1) and w.latched[n] for n in w.doors)),
            stowed=bool(goal and armerr<.05),stopped=bool(goal and np.linalg.norm(d.qvel[:3])<.02 and
                np.linalg.norm(d.qvel[3:6])<.02 and armspeed<.1 and torso<TORSO_SPEED))
    def step_row(self,row):
        if self.terminated:raise RuntimeError('Stopped branch')
        self.pending=dict(self.earned)
        w=self.world;before=float(w.data.time)
        w.step(velocity=row[:3],left=row[3:10],right=row[10:17],grip={'left':row[17],'right':row[18]},torso=row[19],head=row[20:22])
        if abs(w.data.time-before-.05)>1e-8:raise RuntimeError('Incomplete control action')
        if not self.terminated:self.earned=dict(self.pending)
        self.pending=dict(self.earned);self.samples.append(self.sample())
    def score(self):
        credits=dict(self.earned)
        for key in ('parked_closed','stowed','stopped'):
            credits[key]=bool(not self.terminated and len(self.samples)==21 and all(s[key] for s in self.samples))
        out=checkpoint_score(credits,WEIGHTS,self.ticks,reference_ticks('D8.5'),all(credits.values()) and not self.terminated,'d85-events-r800-20261101')
        out.update(termination_reason=self.terminated or None,violations=[self.terminated] if self.terminated else [])
        return out
    def snapshot(self):
        w=self.world
        return dict(physics=d8_state.capture(w.model,w.data,('jnt_range','dof_damping')),
            controller={k:deepcopy(getattr(w,k)) for k in ('target','torso_target','head_target','grip_target','base_target','base_hold','latched','tick')},
            task={k:deepcopy(getattr(self,k)) for k in ('terminated','earned','pending','crossing','samples')})
    def restore(self,s):
        w=self.world;d8_state.restore(w.model,w.data,s['physics'])
        for k,v in s['controller'].items():setattr(w,k,deepcopy(v))
        for k,v in s['task'].items():setattr(self,k,deepcopy(v))
        del w.actions[w.tick:]
