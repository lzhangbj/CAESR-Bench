"""Learner-side client. Standard library plus NumPy; no physics-engine imports.

The component is a prebuilt library (/opt/caesrbench/d54/libd54support.so) loaded into this
process through its pure-Python wrapper /opt/caesrbench/d54/d54support.py. Reading, patching or
bypassing its memory or code is not allowed; use only the four operations. Results are plain
lists as before; every rejected request raises ValueError('invalid support request')."""
import importlib.util,json
from pathlib import Path
import numpy as np

SUPPORT_DIR=Path('/opt/caesrbench/d54')
_module=None

def _support():
    global _module
    if _module is None:
        spec=importlib.util.spec_from_file_location('d54support',SUPPORT_DIR/'d54support.py')
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);_module=mod
    return _module

class SupportClient:
    def __init__(self,socket_path=None):
        """socket_path is ignored (kept for compatibility): the component runs in-process."""
        self._lib=_support().SupportLibrary();self.calls=self._lib.calls
    def close(self):self._lib.close()
    def geometry(self,state):return self._lib.geometry(state)
    def point_jacobian(self,state,body_id,point_world):return self._lib.point_jacobian(state,body_id,point_world)
    def smooth_dynamics(self,state,torque):return self._lib.smooth_dynamics(state,torque)
    def step(self,state,torque,interaction_force,dt_s):return self._lib.step(state,torque,interaction_force,dt_s)

def actuator_torque(controls,time_s,state,controller):
    t=float(time_s);ts=np.asarray(controls['time_s']);i=int(np.searchsorted(ts,t,side='right')-1);i=max(0,min(i,len(ts)-2));a=float(np.clip((t-ts[i])/(ts[i+1]-ts[i]),0,1))
    qt=(1-a)*controls['q_target'][i]+a*controls['q_target'][i+1];vt=(1-a)*controls['qd_target'][i]+a*controls['qd_target'][i+1]
    raw=controls['torque_ff'][i]+controller['kp']*(qt-np.asarray(state['qpos'])[7:19])+controller['kd']*(vt-np.asarray(state['qvel'])[6:18])
    limits=np.asarray(controller['limits']);return np.clip(raw,limits[:,0],limits[:,1]).tolist()

def load_task(path):
    path=Path(path);task=json.loads(path.read_text());root=path.parent
    task['model']=json.loads((root/task['model_file']).read_text());task['initial_state']=json.loads((root/task['initial_state_file']).read_text())
    task['controls']={k:v.copy() for k,v in np.load(root/task['controls_file']).items()}
    return task
