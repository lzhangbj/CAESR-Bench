"""Learner-side client. Standard library plus NumPy; no native physics imports."""
import json,socket
from pathlib import Path
import numpy as np

class SupportClient:
    def __init__(self,socket_path):
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.socket.settimeout(30);self.socket.connect(str(socket_path));self.file=self.socket.makefile('rwb');self.calls={}
    def close(self):self.file.close();self.socket.close()
    def _call(self,op,**kw):
        self.calls[op]=self.calls.get(op,0)+1
        self.file.write(json.dumps(dict(op=op,**kw),allow_nan=False,default=lambda x:x.tolist() if isinstance(x,np.ndarray) else x.item() if isinstance(x,np.generic) else (_ for _ in ()).throw(TypeError('not JSON serializable'))).encode()+b'\n');self.file.flush();raw=self.file.readline(4*1024*1024+1)
        if len(raw)>4*1024*1024:raise RuntimeError("support response too large")
        if not raw:raise RuntimeError('support disconnected')
        response=json.loads(raw)
        if not response.get('ok'):raise ValueError(response.get('error','support error'))
        return response['result']
    def geometry(self,state):return self._call('geometry',state=state)
    def point_jacobian(self,state,body_id,point_world):return self._call('point_jacobian',state=state,body_id=body_id,point_world=point_world)
    def smooth_dynamics(self,state,torque):return self._call('smooth_dynamics',state=state,torque=torque)
    def step(self,state,torque,interaction_force,dt_s):return self._call('step',state=state,torque=torque,interaction_force=interaction_force,dt_s=dt_s)

def connector_internal(extension_m,extension_rate_m_s,parameters):
    """Unclamped constitutive trial force. Activation/noncompression is agent work."""
    return parameters['stiffness_n_m']*extension_m+parameters['damping_ns_m']*extension_rate_m_s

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
