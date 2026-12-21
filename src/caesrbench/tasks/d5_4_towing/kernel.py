"""HOST ONLY: contact-disabled component dynamics; never stage in learner bundle."""
from pathlib import Path
import numpy as np
import mujoco

class ComponentKernel:
    def __init__(self,model_path):
        self.model=mujoco.MjModel.from_xml_path(str(Path(model_path).resolve()))
        self.model.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_CONTACT)
        self.data=mujoco.MjData(self.model)
    def _state(self,state):
        m,d=self.model,self.data
        arrays={}
        for key,n in [('qpos',m.nq),('qvel',m.nv),('qacc_warmstart',m.nv)]:
            a=np.asarray(state[key],dtype=float)
            if a.shape!=(n,) or not np.isfinite(a).all():raise ValueError(f'invalid {key}')
            arrays[key]=a
        if abs(np.linalg.norm(arrays['qpos'][3:7])-1)>1e-6 or abs(np.linalg.norm(arrays['qpos'][22:26])-1)>1e-6:raise ValueError('free-body quaternions must be normalized')
        time=float(state['time_s'])
        if not np.isfinite(time):raise ValueError('invalid time')
        mujoco.mj_resetData(m,d)
        for key,value in arrays.items():getattr(d,key)[:]=value
        d.time=time
    def _vector(self,value,n):
        a=np.asarray(value,dtype=float)
        if a.shape!=(n,) or not np.isfinite(a).all():raise ValueError('invalid vector')
        return a
    def step(self,state,torque,interaction_force,dt_s):
        self._state(state);m,d=self.model,self.data
        dt=float(dt_s)
        if not np.isfinite(dt) or not 1e-5<=dt<=.01:raise ValueError('invalid timestep')
        m.opt.timestep=dt;d.ctrl[:]=self._vector(torque,m.nu)
        if np.any(d.ctrl<m.actuator_ctrlrange[:,0]) or np.any(d.ctrl>m.actuator_ctrlrange[:,1]):raise ValueError('torque outside limits')
        d.qfrc_applied[:]=self._vector(interaction_force,m.nv)
        mujoco.mj_step(m,d)
        if d.ncon:raise RuntimeError('contact boundary violated')
        if any(w.number for w in d.warning):raise RuntimeError('component dynamics warning')
        return dict(time_s=float(d.time),qpos=d.qpos.tolist(),qvel=d.qvel.tolist(),qacc_warmstart=d.qacc_warmstart.tolist())
    def geometry(self,state):
        self._state(state);m,d=self.model,self.data;mujoco.mj_kinematics(m,d);mujoco.mj_comPos(m,d)
        return dict(body_positions=d.xpos.tolist(),body_rotations=d.xmat.reshape(-1,3,3).tolist(),geom_positions=d.geom_xpos.tolist(),geom_rotations=d.geom_xmat.reshape(-1,3,3).tolist(),hitches={name:d.site_xpos[m.site(name).id].tolist() for name in ['dog_hitch','cart_hitch']})
    def point_jacobian(self,state,body_id,point_world):
        self._state(state);m,d=self.model,self.data
        if not isinstance(body_id,int) or not 0<=body_id<m.nbody:raise ValueError('invalid body')
        p=self._vector(point_world,3);mujoco.mj_kinematics(m,d);mujoco.mj_comPos(m,d)
        jp=np.zeros((3,m.nv));jr=jp.copy();mujoco.mj_jac(m,d,jp,jr,p,body_id)
        return dict(translation=jp.tolist(),rotation=jr.tolist())
    def smooth_dynamics(self,state,torque):
        self._state(state);m,d=self.model,self.data;d.ctrl[:]=self._vector(torque,m.nu)
        mujoco.mj_forward(m,d);mass=np.zeros((m.nv,m.nv));mujoco.mj_fullM(m,mass,d.qM)
        # Bearing constraints may be solved internally, but never expose that as a contact answer.
        return dict(mass=mass.tolist(),bias=d.qfrc_bias.tolist(),smooth_passive=d.qfrc_passive.tolist(),actuator=d.qfrc_actuator.tolist())
    def dispatch(self,request):
        op=request.get('op')
        if op=='step':return self.step(request['state'],request['torque'],request['interaction_force'],request['dt_s'])
        if op=='geometry':return self.geometry(request['state'])
        if op=='point_jacobian':return self.point_jacobian(request['state'],request['body_id'],request['point_world'])
        if op=='smooth_dynamics':return self.smooth_dynamics(request['state'],request['torque'])
        raise ValueError('unsupported operation')
