"""v3: shared nonperiodic wind, fixed onboard RGB, distributed drag and contacts.

World z up; body x forward, y left, z up. Local state is inspectable, target state
is never an observation. Geometry is a checkpoint-1 simplification, not CFD.
"""
import math
import numpy as np
import mujoco as mj
from .scene import geometry
from .wind import WindRecord

TASK_ID='D10.3'
VERSION='d103-random-wind-contact-v3'
DT=0.001
CONTROL_DT=0.02
FPS=50
WIDTH,HEIGHT,FOVY=640,480,64
CAMERAS={'onboard':None}
ROTOR_XY=np.array([[0.24,0.24],[-0.24,0.24],[-0.24,-0.24],[0.24,-0.24]])
SPINS=np.array([1.0,-1.0,1.0,-1.0])
MASS=1.2
CAMERA_POS=np.array([0.19,0,0.06])
# Camera x right, y up, looks along -z; optical axis pitched 14 degrees down.
_a=math.radians(14)
CAMERA_ROT=np.column_stack(([0,-1,0],[math.sin(_a),0,math.cos(_a)],[-math.cos(_a),0,math.sin(_a)]))
DRAG_POINTS=np.array([[0.24,0.24,0],[-0.24,0.24,0],[-0.24,-0.24,0],[0.24,-0.24,0],[0.09,0,0.035],[-0.09,0,0.035]])
DRAG_WEIGHTS=np.array([0.12,0.12,0.12,0.12,0.26,0.26])

def calibration():
    f=HEIGHT/(2*np.tan(np.radians(FOVY)/2))
    return {'onboard':dict(width=WIDTH,height=HEIGHT,K=[[f,0,WIDTH/2],[0,f,HEIGHT/2],[0,0,1]],
        position_body=CAMERA_POS.tolist(),rotation_camera_to_body=CAMERA_ROT.tolist(),
        axes='camera x right, y up, looks along -z; pixels x right y down, half-integer centers',
        rigid_mount=True)}


_WIND=WindRecord()
def wind(points,t,p=None):
    return _WIND.sample(points,t)


def aerodynamic_wrench(position,R,velocity,omega_body,t,record=None,coefficients=None):
    local_velocity=np.asarray(velocity)+np.cross(R@omega_body,DRAG_POINTS@R.T)
    points=DRAG_POINTS@R.T+position
    record=record or _WIND
    flow=record.sample(points,t) if coefficients is None else record.at_coefficients(points,coefficients)
    relative_body=(local_velocity-flow)@R
    forces_body=-DRAG_WEIGHTS[:,None]*np.array([0.16,0.12,0.18])*relative_body*np.abs(relative_body)
    return np.sum(forces_body,axis=0)@R.T, np.sum(np.cross(DRAG_POINTS,forces_body),axis=0)@R.T


def xml(dt=DT):
    parts=['<mujoco model="d103-random-wind-contact-v3"><compiler angle="radian"/>',
           f'<option timestep="{dt}" integrator="implicitfast" gravity="0 0 -9.81" iterations="80" tolerance="1e-10"/>',
           '<default><geom contype="1" conaffinity="1" friction="0.65 0.015 0.002" solref="0.008 1" solimp="0.95 0.99 0.001"/></default><worldbody>']
    for g in geometry():
        attrs=' '.join(f'{k}="'+(' '.join(map(str,v)) if isinstance(v,list) else str(v))+'"' for k,v in g.items())
        parts.append('<geom '+attrs+'/>')
    parts.append('<body name="aircraft" pos="0 0 2"><freejoint/><inertial pos="0 0 0" mass="1.2" diaginertia="0.06 0.06 0.1"/>')
    parts.append('<geom name="shell" type="box" size="0.15 0.11 0.045" rgba="0.4 0.43 0.4 1"/>')
    for i,(x,y) in enumerate(ROTOR_XY):
        parts.append(f'<geom name="arm_{i}" type="capsule" fromto="0 0 0 {x} {y} 0" size="0.02" rgba="0.12 0.13 0.12 1"/><site name="rotor_{i}" pos="{x} {y} 0.04"/>')
    for side in (-1,1):
        parts.append(f'<geom name="skid_{side}" type="capsule" fromto="-0.22 {side*0.19} -0.13 0.22 {side*0.19} -0.13" size="0.025" rgba="0.16 0.18 0.17 1"/>')
    for i,(x,y) in enumerate(ROTOR_XY):
        parts.append(f'<geom name="motor_housing_{i}" type="ellipsoid" pos="{x} {y} 0.025" size="0.045 0.045 0.04" rgba="0.22 0.24 0.21 1"/>')
        # Fixed protective hull; no unmodeled rotor damage on contact.
        parts.append(f'<geom name="rotor_guard_{i}" type="ellipsoid" pos="{x} {y} 0.055" size="0.115 0.115 0.025" rgba="0.3 0.33 0.28 1"/>')
    parts.append('<camera name="onboard" pos="'+' '.join(map(str,CAMERA_POS))+'" xyaxes="'+' '.join(map(str,np.r_[CAMERA_ROT[:,0],CAMERA_ROT[:,1]]))+f'" fovy="{FOVY}"/>')
    parts.append('</body></worldbody><actuator>')
    for i,s in enumerate(SPINS):
        parts.append(f'<general name="thrust_{i}" site="rotor_{i}" gear="0 0 1 0 0 0"/><general name="reaction_{i}" site="rotor_{i}" gear="0 0 0 0 0 {s}"/>')
    parts.append('</actuator></mujoco>')
    return ''.join(parts)

class World:
    def __init__(self,*,dt=DT,wind_record=None):
        self.dt=float(dt)
        if self.dt<=0 or abs(CONTROL_DT/self.dt-round(CONTROL_DT/self.dt))>1e-08:raise ValueError("dt must divide control_dt")
        self.wind=wind_record or _WIND
        self.model=mj.MjModel.from_xml_string(xml(self.dt));self.data=mj.MjData(self.model)
        self.body=self.model.body('aircraft').id;self.time_origin=0.0
    def reset(self,initial):
        for k,n in [('position',3),('quaternion_wxyz',4),('velocity_world_angular_body',6),('motor_rad_s',4)]:
            a=np.asarray(initial[k],dtype=float)
            if a.shape!=(n,) or not np.isfinite(a).all():raise ValueError('Invalid reset '+k)
        if abs(np.linalg.norm(initial['quaternion_wxyz'])-1)>1e-08:raise ValueError('Unit quaternion required')
        self.contact_cutoff_latched=False
        self.time_origin=float(initial['wind_time_origin'])
        if not np.isfinite(self.time_origin):raise ValueError('Finite wind time origin required')
        self.wind.coefficients(self.time_origin)
        self.motor=np.array(initial['motor_rad_s'],dtype=float)
        if (self.motor<0).any() or (self.motor>650).any():raise ValueError('Invalid motor reset')
        mj.mj_resetData(self.model,self.data)
        self.data.qpos[:3]=initial['position'];self.data.qpos[3:]=initial['quaternion_wxyz']
        self.data.qvel[:]=initial['velocity_world_angular_body'];mj.mj_forward(self.model,self.data)
    def snapshot(self):
        flag=mj.mjtState.mjSTATE_INTEGRATION;s=np.empty(mj.mj_stateSize(self.model,flag));mj.mj_getState(self.model,self.data,s,flag)
        return dict(state=s.copy(),motor=self.motor.copy(),time_origin=self.time_origin,wind_sha256=self.wind.digest,dt=self.dt,contact_cutoff_latched=self.contact_cutoff_latched)
    def restore(self,s):
        if s['wind_sha256']!=self.wind.digest or s['dt']!=self.dt:raise ValueError('Snapshot wind/dt mismatch')
        self.contact_cutoff_latched=bool(s['contact_cutoff_latched'])
        self.motor=np.array(s['motor']);self.time_origin=float(s['time_origin'])
        mj.mj_setState(self.model,self.data,s['state'],mj.mjtState.mjSTATE_INTEGRATION);mj.mj_forward(self.model,self.data)
        mj.mj_setState(self.model,self.data,s['state'],mj.mjtState.mjSTATE_INTEGRATION)
    def step(self,command):
        u=np.asarray(command,dtype=float)
        if u.shape!=(4,) or not np.isfinite(u).all() or (u<0).any() or (u>650).any():raise ValueError('Four rotor targets in [0,650] rad/s required')
        # Public impact interlock: identical actuator semantics in both worlds.
        # Frozen requested commands stay unchanged; actual motors decay after contact.
        if any(c.dist<=0 for c in self.data.contact):self.contact_cutoff_latched=True
        if self.contact_cutoff_latched:u=np.zeros(4)
        self.motor=u+(self.motor-u)*np.exp(-self.dt/0.08)
        self.data.ctrl[::2]=1.7e-05*self.motor**2
        self.data.ctrl[1::2]=3.06e-07*self.motor**2
        R=self.data.xmat[self.body].reshape(3,3)
        f,t=aerodynamic_wrench(self.data.qpos[:3],R,self.data.qvel[:3],self.data.qvel[3:],self.time_origin+self.data.time,self.wind)
        self.data.xfrc_applied[self.body]=np.r_[f,t]
        mj.mj_step(self.model,self.data);mj.mj_forward(self.model,self.data)
    def run(self,e):
        times=np.asarray(e['frame_times'],dtype=float);u=np.asarray(e['commands'],dtype=float)
        if times.ndim!=1 or len(times)<1 or times[0]!=0 or not np.isfinite(times).all() or (np.diff(times)<=0).any() or np.max(abs(times/self.dt-np.rint(times/self.dt)))>1e-07:raise ValueError('Invalid integration-grid frame times')
        if e['control_dt']!=CONTROL_DT or u.ndim!=2 or u.shape[1]!=4 or len(u)<max(1,int(np.ceil(times[-1]/CONTROL_DT))) or not np.isfinite(u).all() or (u<0).any() or (u>650).any():raise ValueError('Invalid complete control history')
        if e.get('wind_sha256',self.wind.digest)!=self.wind.digest:raise ValueError('Experiment wind hash mismatch')
        self.reset(e['initial']);q=[];v=[];campos=[];camrot=[];motors=[]
        samples=set(np.rint(times/self.dt).astype(int));end=round(times[-1]/self.dt)
        self.wind.coefficients(self.time_origin+times[-1])
        contact_counts=[];penetration=0.0;first_contact=None
        for tick in range(end+1):
            if self.data.ncon:
                penetration=max(penetration,max(0.0,-min(c.dist for c in self.data.contact)))
                if first_contact is None:first_contact=float(self.data.time)
            if not np.isfinite(self.data.qpos).all() or np.linalg.norm(self.data.qvel)>10000.0:raise RuntimeError('Nonfinite/unstable simulation')
            if tick in samples:
                contact_counts.append(int(self.data.ncon))
                q.append(self.data.qpos.copy());v.append(self.data.qvel.copy());campos.append(self.data.cam_xpos[0].copy());camrot.append(self.data.cam_xmat[0].reshape(3,3).copy());motors.append(self.motor.copy())
            if tick<end:self.step(u[min(tick//round(CONTROL_DT/self.dt),len(u)-1)])
        return dict(times=times,qpos=np.array(q),qvel=np.array(v),camera_position=np.array(campos),camera_rotation=np.array(camrot),motor=np.array(motors),contact_count=np.array(contact_counts),first_contact_s=np.array(-1.0 if first_contact is None else first_contact),max_penetration_m=np.array(penetration))

