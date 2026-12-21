"""Native execution of the same declared fixed-step contact equations."""
import ctypes,time
import numpy as np
import mujoco
from .physics import ContactWorld,OUT,OBS_DT

class NativeWorld(ContactWorld):
 def __init__(self):
  assert mujoco.__version__=='3.3.2','Rebuild and validate for a different runtime'
  super().__init__()
  from .native_build import native_library
  self._lib=ctypes.CDLL(str(native_library()));self._advance=self._lib.advance
  pointer=ctypes.c_void_p
  self._advance.argtypes=[pointer,pointer]+[pointer]*9+[ctypes.c_int,ctypes.c_int,pointer,ctypes.c_int]
  self._advance.restype=None
  self.sq=np.asarray(self.sq,dtype=np.int32);self.sv=np.asarray(self.sv,dtype=np.int32);self.qa=np.asarray(self.qa,dtype=np.int32);self.va=np.asarray(self.va,dtype=np.int32)
  self.limits=np.array([87 if '_arm_j' in n and int(n[-1])<4 else 12 if '_arm_j' in n else 0.35 for n in self.names],dtype=float)
  self.kp=np.array([900 if '_arm_j' in n else 2.5 for n in self.names],dtype=float)
  self.kd=np.array([60 if '_arm_j' in n else 0.065 for n in self.names],dtype=float)
  self.native_state=np.zeros(13)
 def reset(self):
  super().reset()
  if hasattr(self,'native_state'):self.native_state[:]=0
 def step(self,targets=None,record=True):
  start=time.perf_counter()
  if targets is not None:
   t=np.asarray(targets,dtype=float)
   if t.shape!=(self.m.nu,) or not np.isfinite(t).all():raise ValueError('Finite joint target vector required')
   self.targets=np.clip(t,self.m.jnt_range[self.jids,0],self.m.jnt_range[self.jids,1])
  self.native_state[:2]=[self.phi,self.last_yaw]
  arrays=(self.K,self.sq,self.sv,self.qa,self.va,self.targets,self.limits,self.kp,self.kd)
  self._advance(self.m._address,self.d._address,*[a.ctypes.data for a in arrays],self.bottle,self.cap,self.native_state.ctypes.data,round(OBS_DT/self.m.opt.timestep))
  self.phi,self.last_yaw=self.native_state[:2];v=self.native_state
  self.last_thread=dict(engaged=bool(v[6]),lift=float(v[2]),phi=float(v[0]),flank_force=float(v[3]),friction=float(v[4]),helical_gap=float(v[5]),wrench_force=v[7:10].tolist(),wrench_torque=v[10:13].tolist())
  mujoco.mj_forward(self.m,self.d)
  if not np.isfinite(self.d.qpos).all() or np.linalg.norm(self.d.qvel)>100000.0:raise RuntimeError('Unstable dynamics')
  state=self.state() if record else {};state['simulation_seconds']=time.perf_counter()-start;state['backend']='mujoco-3.3.2-native-contact'
  return state
