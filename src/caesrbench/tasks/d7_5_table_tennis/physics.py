"""Private ball dynamics, contact judge and ball-only refresh transaction."""
import numpy as np
import mujoco as mj
from .scene import World, BALL
from .game import Judge

# Explicit ideal-sphere approximation, not a fitted ping-pong aerodynamic model.
AIR_DENSITY=1.225
DRAG_COEFFICIENT=.47
DRAG_K=.5*AIR_DENSITY*DRAG_COEFFICIENT*np.pi*.02**2
CONTROL_DT=.02

class Physics(World):
    def __init__(self,xml=None):
        super().__init__(xml)
        m=self.model
        self.ball=m.body('ball').id;self.bg=m.geom('ball_geom').id
        self.bq=int(m.jnt_qposadr[m.joint('ball_free').id]);self.bv=int(m.jnt_dofadr[m.joint('ball_free').id])
        self.pads={m.geom('finger_a_pad').id,m.geom('finger_b_pad').id}
        self.paddle=m.geom('paddle_blade').id
        self.robot=set()
        for g in range(m.ngeom):
            b=int(m.geom_bodyid[g])
            while b:
                if m.body(b).name=='pelvis':self.robot.add(g);break
                b=int(m.body_parentid[b])
        self.judge=Judge();self.max_ball_speed=0.;self.max_ball_penetration=0.

    def _substep(self):
        m,d=self.model,self.data;a=d.qpos[self.bq:self.bq+3].copy()
        v=d.qvel[self.bv:self.bv+3]
        d.xfrc_applied[self.ball,:3]=-DRAG_K*np.linalg.norm(v)*v
        mj.mj_step(m,d)
        if not np.isfinite(d.qpos).all() or any(x.number for x in d.warning):raise RuntimeError('invalid_simulation')
        # mj_forward updates contacts to the newly integrated positions.
        mj.mj_forward(m,d)
        touching=set()
        for c in d.contact:
            if self.bg in c.geom and c.dist<=0:
                touching.add(int(c.geom2 if c.geom1==self.bg else c.geom1))
                self.max_ball_penetration=max(self.max_ball_penetration,-float(c.dist))
        speed=float(np.linalg.norm(d.qvel[self.bv:self.bv+3]));self.max_ball_speed=max(self.max_ball_speed,speed)
        if speed>30:raise RuntimeError('ball_speed_outside_validated_envelope')
        self.judge.update(a,d.qpos[self.bq:self.bq+3],dt=m.opt.timestep,
            fingers=tuple(g in touching for g in sorted(self.pads)),paddle=self.paddle in touching,
            other_robot=bool((touching & self.robot)-self.pads-{self.paddle}),
            off_cradle=d.qpos[self.bq+2]>BALL[2]+.03,time=float(d.time))

    def refresh_ball(self):
        m,d=self.model,self.data
        probe=mj.MjData(m);probe.qpos[:]=d.qpos;probe.qvel[:]=d.qvel
        probe.qpos[self.bq:self.bq+7]=np.r_[BALL,1.,0,0,0]
        mj.mj_forward(m,probe)
        # Query all collidable geometries, including fixed robot links.
        for g in range(m.ngeom):
            if g==self.bg or m.geom(g).name=='cradle_top':continue
            if not ((m.geom_contype[g]&m.geom_conaffinity[self.bg]) or (m.geom_contype[self.bg]&m.geom_conaffinity[g])):continue
            distance=mj.mj_geomDistance(m,probe,self.bg,g,.001,None)
            if distance<.0001:return {'status':'spawn_blocked'}
        d.qpos[self.bq:self.bq+7]=np.r_[BALL,1.,0,0,0];d.qvel[self.bv:self.bv+6]=0
        d.qacc_warmstart[:]=0;d.xfrc_applied[self.ball]=0
        self.judge.refresh(float(d.time));mj.mj_forward(m,d)
        return {'status':'refreshed','generation':self.judge.generation}
