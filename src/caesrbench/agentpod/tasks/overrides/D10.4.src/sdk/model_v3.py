"""Development v3: fixed-step rigid rock-road vehicle.

Known rigid rock-road envelope contact; not a calibrated real vehicle.
MuJoCo constrained vehicle + explicit pneumatic/brush wheel contact.

SI; world/body x forward, y left, z up. Quaternion wxyz. Four vertical sliding
unsprung assemblies are a reduced independent suspension (no camber linkage).
Steering is a bounded PD actuator, not a prescribed chassis trajectory.
Tire normal contact uses a five-sample longitudinal envelope and a single
pneumatic patch; valid for rounded embedded rocks, not cliffs/soil. Tangential contact uses a dissipative regularized
brush approximation with load-dependent saturation. No target telemetry is public.
"""
import time
from .vector_kernel import cross3
import numpy as np
import mujoco
from . import tire
from . import terrain_v3 as terrain

WHEELS=('FL','FR','RL','RR')
LOCATIONS=((1.3,0.82),(1.3,-0.82),(-1.3,0.82),(-1.3,-0.82))
DT=1/1500


def xml(payload):
    mass,px,py=payload
    chassis=1500
    m=chassis+mass
    cg=(chassis*np.array([0.0,0.0,0.0])+mass*np.array([px,py,0.25]))/m
    # Two mass distributions with fixed shapes; combine by parallel-axis theorem.
    inertia=chassis*np.diag([0.34,1.02,1.15])
    for mm,pos in [(chassis,np.array([0.0,0.0,0.0])),(mass,np.array([px,py,0.25]))]:
        r=pos-cg;inertia+=mm*(np.dot(r,r)*np.eye(3)-np.outer(r,r))
    inertia+=mass*np.diag([0.025,0.045,0.045])
    parts=[]
    for i,(w,(x,y)) in enumerate(zip(WHEELS,LOCATIONS)):
        steer=f'<joint name="steer_{w}" axis="0 0 1" range="-0.5 0.5" damping="20"/>' if i<2 else ''
        parts.append(f'''<body name="carrier_{w}" pos="{x} {y} -0.5">
          <joint name="susp_{w}" type="slide" axis="0 0 1" range="-0.2 0.14"/>
          <inertial pos="0 0 0" mass="8" diaginertia="0.1 0.1 0.1"/>
          <body name="knuckle_{w}">{steer}
            <inertial pos="0 0 0" mass="4" diaginertia="0.05 0.05 0.05"/>
            <body name="wheel_{w}"><joint name="spin_{w}" axis="0 1 0" damping="0.08"/>
              <inertial pos="0 0 0" mass="33" diaginertia="1.4 2.2 1.4"/>
              <geom type="cylinder" size="0.37 0.135" euler="{np.pi/2} 0 0" contype="0" conaffinity="0" rgba="0.08 0.08 0.08 1"/>
            </body></body></body>''')
    ii=inertia
    return f'''<mujoco model="d104_offroad"><compiler angle="radian"/>
    <option timestep="{DT}" integrator="implicitfast" gravity="0 0 -9.81"/>
    <default><joint limited="auto"/><geom friction="0.8 0.01 0.001"/></default>
    <worldbody><body name="chassis" pos="0 0 0.9"><freejoint/>
      <inertial pos="{' '.join(map(str,cg))}" mass="{m}" fullinertia="{ii[0,0]} {ii[1,1]} {ii[2,2]} {ii[0,1]} {ii[0,2]} {ii[1,2]}"/>
      <geom type="box" size="1.85 0.72 0.2" contype="0" conaffinity="0" rgba="0.24 0.32 0.18 1"/>
      {''.join(parts)}</body></worldbody></mujoco>'''


class Vehicle:
    def __init__(self,payload=(0.0,0.0,0.0),dt=DT):
        if dt != DT: raise ValueError("authoritative timestep is fixed")
        self.payload=tuple(map(float,payload))
        if len(self.payload)!=3 or not np.isfinite(self.payload).all() or self.payload[0]<0:raise ValueError('invalid known payload')
        self.model=mujoco.MjModel.from_xml_string(xml(self.payload))
        self.model.opt.timestep=dt;self.data=mujoco.MjData(self.model)
        self.ids=[self.model.body('wheel_'+w).id for w in WHEELS]
        self.susp=[self.model.joint('susp_'+w) for w in WHEELS]
        self.spin=[self.model.joint('spin_'+w) for w in WHEELS]
        self.steer=[self.model.joint('steer_'+w) for w in WHEELS[:2]]
        self.deflection=np.zeros(4);self.normal=np.zeros(4);self.slip=np.zeros((4,2))
        self._velocity=np.zeros(6)
        mujoco.mj_forward(self.model,self.data)

    def step(self,action):
        # drive torque per wheel [Nm], common steering [rad], brake fraction.
        action=np.asarray(action,float)
        if action.shape!=(3,) or not np.isfinite(action).all():raise ValueError('invalid action')
        drive,steer,brake=action
        if abs(drive)>500 or abs(steer)>0.35 or not 0<=brake<=1:raise ValueError('action outside domain')
        m,d=self.model,self.data
        mujoco.mj_step1(m,d)
        d.qfrc_applied[:]=0
        for j in self.steer:
            q=int(j.qposadr[0]);v=int(j.dofadr[0])
            d.qfrc_applied[v]=np.clip(2500*(steer-d.qpos[q])-120*d.qvel[v],-850,850)
        for i,bid in enumerate(self.ids):
            s=self.susp[i];sq=int(s.qposadr[0]);sv=int(s.dofadr[0]);wv=int(self.spin[i].dofadr[0])
            damping=2000 if d.qvel[sv]>=0 else 3000
            d.qfrc_applied[sv]=-32000*(d.qpos[sq]+0.13)-damping*d.qvel[sv]
            omega=d.qvel[wv]
            d.qfrc_applied[wv]=drive-700*brake*np.tanh(omega/0.12)
            center=d.xpos[bid];ax=d.xmat[bid].reshape(3,3)[:,1]
            heading=np.array([ax[1],-ax[0]]);heading/=max(np.linalg.norm(heading),1e-12)
            h,n=terrain.support(center[0],center[1],tire.RADIUS,heading[0],heading[1])
            distance=(center[2]-h)*n[2];delta=tire.RADIUS-distance
            mujoco.mj_objectVelocity(m,d,mujoco.mjtObj.mjOBJ_BODY,bid,self._velocity,0)
            vel=self._velocity[3:].copy();angular=self._velocity[:3].copy()
            # Evaluate at the flattened contact plane; radius reduces with load.
            arm=-max(distance,0.0)*n;point=center+arm
            contact_velocity=vel+cross3(angular,arm)
            fn=tire.normal_force(delta,-np.dot(vel,n),220000)
            axle=d.xmat[bid].reshape(3,3)[:,1]
            longitudinal=cross3(axle,n);longitudinal/=np.linalg.norm(longitudinal)
            lateral=cross3(n,longitudinal)
            slip=np.array([contact_velocity@longitudinal,contact_velocity@lateral])
            # Patch length changes with deformation; distributed tread shear.
            length=2*np.sqrt(max(2*tire.RADIUS*delta,0.0))
            viscous=18000*length*np.array([1.0,0.8])*slip
            norm=np.linalg.norm(viscous);limit=0.85*fn
            tangential=-viscous*(limit*np.tanh(norm/max(limit,1e-12))/max(norm,1e-12))
            force=fn*n+tangential[0]*longitudinal+tangential[1]*lateral
            mujoco.mj_applyFT(m,d,force,np.zeros(3),point,bid,d.qfrc_applied)
            self.deflection[i]=max(delta,0.0);self.normal[i]=fn;self.slip[i]=slip
        # Known aerodynamic/rolling losses; no stabilizing chassis controller.
        d.qfrc_applied[:2]-=18*d.qvel[:2]+0.35*d.qvel[:2]*np.abs(d.qvel[:2])
        # Four underside corners against the same rigid height surface.
        cb=m.body('chassis').id
        rotation=d.xmat[cb].reshape(3,3)
        mujoco.mj_objectVelocity(m,d,mujoco.mjtObj.mjOBJ_BODY,cb,self._velocity,0)
        for xx in (-1.85,1.85):
            for yy in (-0.72,0.72):
                arm=rotation@np.array([xx,yy,-0.2]);point=d.xpos[cb]+arm
                h,n=terrain.sample(point[0],point[1]);penetration=(h-point[2])*n[2]
                if penetration>0:
                    velocity=self._velocity[3:]+cross3(self._velocity[:3],arm)
                    magnitude=max(0.0,180000*penetration-2000*np.dot(velocity,n))
                    mujoco.mj_applyFT(m,d,magnitude*n,np.zeros(3),point,cb,d.qfrc_applied)
        mujoco.mj_step2(m,d)
        if not np.isfinite(d.qpos).all():raise RuntimeError('nonfinite simulation')
        # Reject numerical divergence; underside normal penalties are explicit.
        if not np.isfinite(d.qvel).all():raise RuntimeError('nonfinite velocity')

    def settle(self,seconds=2.0):
        for _ in range(round(seconds/self.model.opt.timestep)):self.step([0,0,1])
        self.data.time=0.0

    def snapshot(self):
        mujoco.mj_forward(self.model,self.data)
        return {'qpos':self.data.qpos.copy(),'qvel':self.data.qvel.copy(),
                'body_position':self.data.xpos.copy(),'body_rotation':self.data.xmat.copy(),
                'deflection':self.deflection.copy(),'normal_force':self.normal.copy()}


def simulate(actions,payload=(0.0,0.0,0.0),hz=30,dt=DT):
    if abs(round(1/hz/dt)*dt-1/hz)>1e-09:raise ValueError('sample interval must be a multiple of physics dt')
    start=time.perf_counter();v=Vehicle(payload,dt);v.settle()
    states=[v.snapshot()]
    for action in actions:
        for _ in range(round(1/hz/dt)):v.step(action)
        states.append(v.snapshot())
    result={k:np.array([s[k] for s in states]) for k in states[0]}
    result['times']=np.arange(len(states))/hz
    result['body_names']=np.array([v.model.body(i).name for i in range(v.model.nbody)])
    result['elapsed_s']=np.array(time.perf_counter()-start)
    return result
