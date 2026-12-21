"""Finite-actuator grasp dynamics with a radial shell and unilateral screw flanks.

This is an engineering prototype, not calibrated polymer FEM. Robot and object
poses are integrated by MuJoCo. IK sets actuator targets only. Bottle/cap have
free joints; there are no equality welds, grasp flags, or object pose writes.
The screw is an analytic, finite-extent compliant contact, not a hard joint.
"""
from pathlib import Path
import json,math,time
import numpy as np
import mujoco
from scipy.spatial.transform import Rotation

# Model files (scene.xml, its meshes, model.json, contact_native.cpp) live in this package.
OUT=Path(__file__).resolve().parent
LEAD=0.006/(2*math.pi)
OBS_DT=0.05

class ContactWorld:
 def __init__(self):
  self.meta=json.loads((OUT/'model.json').read_text())
  self.m=mujoco.MjModel.from_xml_path(str(OUT/'scene.xml'));self.d=mujoco.MjData(self.m)
  self.names=list(self.meta['initial']);self.jids=np.array([self.m.joint(n).id for n in self.names]);self.qa=self.m.jnt_qposadr[self.jids];self.va=self.m.jnt_dofadr[self.jids]
  self.bottle=self.m.body('bottle').id;self.cap=self.m.body('cap').id
  self.shell_names=[f'wall_{k}_{j}' for k in range(4) for j in range(16)]
  self.sq=np.array([self.m.joint(n).qposadr[0] for n in self.shell_names]);self.sv=np.array([self.m.joint(n).dofadr[0] for n in self.shell_names])
  self.wall_geoms={self.m.geom(n).id for n in self.shell_names}
  self.pad_geoms={self.m.geom(n).id for n in ['lower_'+s+'_pad' for s in ('mf5','pf5','if5','th5')]}
  for i in self.wall_geoms:self.m.geom_priority[i]=2
  R=0.045;da=2*math.pi/16;dz=0.035
  A=np.zeros((16,16))
  for j in range(16):A[j,j]=1/R**2-2/(R*da)**2;A[j,(j-1)%16]=A[j,(j+1)%16]=1/(R*da)**2
  Z=np.diag(np.full(4,-2.0)) + np.diag(np.ones(3),1)+np.diag(np.ones(3),-1)
  # Clamped radial ends at base and shoulder; paired thin-shell curvature energy.
  D=180000000.0*0.00085**3/(12*(1-0.46**2));area=R*da*dz
  lap=np.kron(np.eye(4),A)+np.kron(Z/dz**2,np.eye(16))
  self.K=D*area*(lap.T@lap)+np.kron(np.eye(4),np.ones((16,16))/16)*1000.0
  self.reset()
 def reset(self):
  mujoco.mj_resetData(self.m,self.d)
  self.d.qpos[self.qa]=list(self.meta['initial'].values());self.targets=self.d.qpos[self.qa].copy()
  self.phi=0.0;self.last_yaw=0.0;self.last_thread={};self.max_penetration=0.0
  mujoco.mj_forward(self.m,self.d)
 def transform(self,bid):
  T=np.eye(4);T[:3,:3]=self.d.xmat[bid].reshape(3,3);T[:3,3]=self.d.xpos[bid];return T
 def thread_force(self):
  d=self.d;m=self.m;B=self.transform(self.bottle);C=self.transform(self.cap);R=B[:3,:3];axis=R[:,2]
  rel=R.T@(C[:3,3]-B[:3,3]);Q=R.T@C[:3,:3]
  yaw=math.atan2(Q[1,0],Q[0,0]);self.phi+=(yaw-self.last_yaw+math.pi)%(2*math.pi)-math.pi;self.last_yaw=yaw
  lift=rel[2]-0.186
  vb=np.zeros(6);vc=np.zeros(6)
  mujoco.mj_objectVelocity(m,d,mujoco.mjtObj.mjOBJ_BODY,self.bottle,vb,0)
  mujoco.mj_objectVelocity(m,d,mujoco.mjtObj.mjOBJ_BODY,self.cap,vc,0)
  delta=C[:3,3]-B[:3,3]
  origin_vc=vc[3:]+np.cross(vc[:3],C[:3,3]-d.xipos[self.cap])
  origin_vb=vb[3:]+np.cross(vb[:3],B[:3,3]-d.xipos[self.bottle])
  vel=origin_vc-origin_vb-np.cross(vb[:3],delta)
  omega=vc[:3]-vb[:3];v=R.T@vel;spin=float(omega@axis)
  force=np.zeros(3);torque=np.zeros(3);flank=0.0;friction=0.0
  # Threads have 13.5 mm overlap. No capture after complete unthreading, nor
  # at large lateral offset; re-engagement needs a physically aligned neck.
  engaged=(-0.003<lift<0.0135 and np.linalg.norm(rel[:2])<0.008 and Q[2,2]>0.96)
  if engaged:
   # Two unilateral helical flanks with 0.20 mm total axial backlash.
   gap=lift-LEAD*self.phi;speed=v[2]-LEAD*spin
   if gap>0.0001:flank=-max(0.0,18000*(gap-0.0001)+2.0*speed)
   elif gap<-0.0001:flank=max(0.0,18000*(-gap-0.0001)-2.0*speed)
   force[2]+=flank;torque[2]-=LEAD*flank
   # Equal and opposite Coulomb friction along the helix tangent.
   sliding=0.029*spin+LEAD/0.029*v[2]
   friction=-0.18*abs(flank)*math.tanh(sliding/0.0003)
   torque[2]+=0.029*friction;force[2]+=LEAD/0.029*friction
   for k in (0,1):
    excess=max(abs(rel[k])-0.0003,0.0)
    if excess:force[k]=-math.copysign(max(0.0,12000*excess+1.0*math.copysign(1,rel[k])*v[k]),rel[k])
   # Two radial guiding bands resist tilt while the thread overlap remains.
   tilt=np.cross(np.array([0.0,0.0,1.0]),Q[:,2]);torque[:2]-=5*tilt[:2]+0.02*(R.T@omega)[:2]
   if lift<-0.0001:force[2]+=max(0.0,25000*(-lift-0.0001)-2*v[2])
  fw=R@force;tw=R@torque
  # xfrc_applied is a COM wrench. Transfer it to each COM, including lever arms.
  contact=C[:3,3]
  d.xfrc_applied[self.cap,:3]+=fw;d.xfrc_applied[self.cap,3:]+=tw+np.cross(contact-d.xipos[self.cap],fw)
  d.xfrc_applied[self.bottle,:3]-=fw;d.xfrc_applied[self.bottle,3:]-=tw+np.cross(contact-d.xipos[self.bottle],fw)
  self.last_thread=dict(engaged=bool(engaged),lift=float(lift),phi=float(self.phi),flank_force=float(flank),friction=float(friction),helical_gap=float(lift-LEAD*self.phi),wrench_force=fw.tolist(),wrench_torque=tw.tolist())
 def step(self,targets=None,record=True):
  start=time.perf_counter()
  if targets is not None:
   t=np.asarray(targets,dtype=float)
   if t.shape!=(self.m.nu,) or not np.isfinite(t).all():raise ValueError('Finite joint target vector required')
   self.targets=np.clip(t,self.m.jnt_range[self.jids,0],self.m.jnt_range[self.jids,1])
  for _ in range(round(OBS_DT/self.m.opt.timestep)):
   self.d.qfrc_applied[:]=0;self.d.xfrc_applied[:]=0
   self.d.qfrc_applied[self.sv]=-self.K@self.d.qpos[self.sq]-0.2*self.d.qvel[self.sv]
   limits=np.array([87 if '_arm_j' in n and int(n[-1])<4 else 12 if '_arm_j' in n else 0.35 for n in self.names])
   kp=np.array([900 if '_arm_j' in n else 2.5 for n in self.names])
   kd=np.array([60 if '_arm_j' in n else 0.065 for n in self.names])
   # Bounded inverse-dynamics bias compensation plus joint-space PD.
   self.d.ctrl[:]=np.clip(kp*(self.targets-self.d.qpos[self.qa])-kd*self.d.qvel[self.va]+self.d.qfrc_bias[self.va],-limits,limits)
   self.thread_force();mujoco.mj_step(self.m,self.d)
  mujoco.mj_forward(self.m,self.d)
  if not np.isfinite(self.d.qpos).all() or np.linalg.norm(self.d.qvel)>100000.0:raise RuntimeError('Unstable dynamics')
  state=self.state() if record else {}
  state['simulation_seconds']=time.perf_counter()-start
  return state
 def state(self):
  transforms={}
  for name,offset in self.meta['visual_offsets'].items():transforms[name]=(self.transform(self.m.body(name).id)@np.array(offset)).tolist()
  for side in ('upper','lower'):
   for i in range(8):transforms[f'{side}_arm{i}']=self.transform(self.m.body(f'{side}_arm{i}').id).tolist()
  contacts=[];force=np.zeros(6)
  for i in range(self.d.ncon):
   c=self.d.contact[i]
   if c.geom1 in self.wall_geoms or c.geom2 in self.wall_geoms or c.geom1 in self.pad_geoms or c.geom2 in self.pad_geoms:
    mujoco.mj_contactForce(self.m,self.d,i,force)
    contacts.append(dict(geom1=self.m.geom(c.geom1).name,geom2=self.m.geom(c.geom2).name,distance=float(c.dist),normal_force=float(force[0]),tangent_force=float(np.linalg.norm(force[1:3]))))
  return dict(time=float(self.d.time),bottle_matrix=self.transform(self.bottle).tolist(),cap_matrix=self.transform(self.cap).tolist(),shell=self.d.qpos[self.sq].reshape(4,16).tolist(),robot_matrices=transforms,palms={s:self.transform(self.m.body(s+'_base_link').id).tolist() for s in ('lower','upper')},contacts=contacts,thread=self.last_thread.copy(),qpos=self.d.qpos.tolist(),qvel=self.d.qvel.tolist(),ctrl=self.d.ctrl.tolist(),actuator_force=self.d.actuator_force.tolist(),warnings=[int(w.number) for w in self.d.warning])
