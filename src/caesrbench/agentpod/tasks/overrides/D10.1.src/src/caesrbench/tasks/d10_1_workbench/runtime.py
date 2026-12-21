"""Maintainer IK authoring and deterministic low-level replay; no target controller."""
import copy
import mujoco
import numpy as np
from scipy.optimize import least_squares
from .model import ARM_JOINTS,HOME,compile_model,passive_forces

DOWN=np.diag([1.0,-1.0,-1.0])

def inverse_kinematics(model,position,rotation=DOWN,guess=None):
    d=mujoco.MjData(model);adr=np.array([model.joint(n).qposadr[0] for n in ARM_JOINTS]);sid=model.site('grip_pinch').id
    def residual(q):
        d.qpos[adr]=q;mujoco.mj_kinematics(model,d);mujoco.mj_comPos(model,d)
        return np.r_[d.site_xpos[sid]-position,0.18*(d.site_xmat[sid].reshape(3,3)-rotation).ravel()]
    dof=np.array([model.joint(n).dofadr[0] for n in ARM_JOINTS])
    def jacobian(q):
        residual(q)
        jp=np.zeros((3,model.nv));jr=np.zeros((3,model.nv))
        mujoco.mj_jacSite(model,d,jp,jr,sid)
        R=d.site_xmat[sid].reshape(3,3)
        columns=[]
        for index in dof:
            x,y,z=jr[:,index]
            skew=np.array([[0,-z,y],[z,0,-x],[-y,x,0]])
            columns.append(np.r_[jp[:,index],0.18*(skew@R).ravel()])
        return np.array(columns).T
    bounds=np.array([model.jnt_range[model.joint(n).id] for n in ARM_JOINTS])
    best=None
    for q0 in ([HOME,np.array([0,-1.5,1.6,-1.5,-1.57,0]),np.array([1.57,-1.5,1.6,-1.5,-1.57,0])] if guess is None else [guess,HOME,np.array([0,-1.5,1.6,-1.5,-1.57,0])]):
        r=least_squares(residual,np.clip(q0,bounds[:,0]+1e-05,bounds[:,1]-1e-05),bounds=(bounds[:,0],bounds[:,1]),jac=jacobian,max_nfev=150,ftol=1e-10,xtol=1e-10,gtol=1e-10)
        if best is None or np.linalg.norm(r.fun)<np.linalg.norm(best.fun):best=r
        if np.linalg.norm(r.fun)<1e-05:break
    if np.linalg.norm(best.fun)>0.002:raise ValueError(f'IK residual {np.linalg.norm(best.fun)} at {position}')
    answer=best.x.copy()
    if guess is not None:
        for j in range(6):
            candidates=[answer[j]+k*2*np.pi for k in (-1,0,1)]
            candidates=[v for v in candidates if bounds[j,0]<=v<=bounds[j,1]]
            answer[j]=min(candidates,key=lambda v:abs(v-guess[j]))
    return answer

class World:
    def __init__(self,timestep=0.001,configuration=None):
        self.configuration=copy.deepcopy(configuration or {})
        self.model=compile_model(timestep,self.configuration);self.data=mujoco.MjData(self.model)
        self.adr=np.array([self.model.joint(n).qposadr[0] for n in ARM_JOINTS])
        self.dof=np.array([self.model.joint(n).dofadr[0] for n in ARM_JOINTS])
        self.peak_arm_torque=np.zeros(6)
        if not np.all(self.model.actuator_gear[:6,0]==1) or not np.all(self.model.actuator_dyntype[:6]==0):
            raise ValueError('arm torque accounting requires the pinned unit-gear, stateless joint servos')
    def reset(self,q=None,warmup=0.8,initial_joints=None,initial_bodies=None):
        mujoco.mj_resetData(self.model,self.data);self.peak_arm_torque[:]=0
        # Declared episode construction only; never invoked during replay.
        for name,value in (initial_joints or {}).items():
            joint=self.model.joint(name)
            if name in ARM_JOINTS or name.startswith('grip_') or joint.type[0] not in (mujoco.mjtJoint.mjJNT_HINGE,mujoco.mjtJoint.mjJNT_SLIDE):
                raise ValueError(f'not a passive scalar joint: {name}')
            if not np.isfinite(value) or not joint.range[0]<=value<=joint.range[1]:raise ValueError(name)
            self.data.qpos[joint.qposadr[0]]=value
        for name,position in (initial_bodies or {}).items():
            body=self.model.body(name);joint=self.model.joint(body.jntadr[0])
            if joint.type[0]!=mujoco.mjtJoint.mjJNT_FREE:raise ValueError(f'not a free body: {name}')
            position=np.asarray(position)
            if position.shape!=(3,) or not np.isfinite(position).all():raise ValueError(name)
            self.data.qpos[joint.qposadr[0]:joint.qposadr[0]+3]=position
        if q is None:q=inverse_kinematics(self.model,np.array([-0.05,-0.33,1.3]))
        self.data.qpos[self.adr]=q;self.data.ctrl[:6]=q;self.data.ctrl[6]=0
        mujoco.mj_forward(self.model,self.data)
        if not np.isfinite(warmup) or warmup<0:raise ValueError('invalid warmup duration')
        if warmup:self.step(np.r_[q,0.0],warmup)
        self.data.time=0
    def step(self,command,seconds=0.02):
        c=np.asarray(command,dtype=float)
        if c.shape not in ((7,),(8,)) or not np.isfinite(c).all() or not 0<=c[6]<=255 or (len(c)==8 and not 0<=c[7]<=5):
            raise ValueError('six joint targets, gripper [0,255], optional drive cap [0,5] required')
        count=round(seconds/self.model.opt.timestep)
        if count<1 or abs(count*self.model.opt.timestep-seconds)>1e-10:raise ValueError('duration must be a positive integer number of integration steps')
        cap=float(c[7]) if len(c)==8 else 5
        self.model.actuator_forcerange[6]=[-cap,cap]
        self.data.ctrl[:]=c[:7]
        for _ in range(count):
            self.data.qfrc_applied[:]=0
            # Count bias compensation inside the same total motor-torque
            # bound, not as an unbounded extra source of arm actuation.
            model=self.model;data=self.data
            u=np.where(model.actuator_ctrllimited[:6],np.clip(c[:6],model.actuator_ctrlrange[:6,0],model.actuator_ctrlrange[:6,1]),c[:6])
            bias=model.actuator_biasprm[:6]
            servo=model.actuator_gainprm[:6,0]*u+bias[:,0]+bias[:,1]*data.qpos[self.adr]+bias[:,2]*data.qvel[self.dof]
            lo=model.actuator_forcerange[:6,0];hi=model.actuator_forcerange[:6,1]
            servo=np.clip(servo,lo,hi)
            data.qfrc_applied[self.dof]=np.clip(data.qfrc_bias[self.dof],lo-servo,hi-servo)
            passive_forces(model,data)
            mujoco.mj_step(model,data)
            total=data.actuator_force[:6]+data.qfrc_applied[self.dof]
            self.peak_arm_torque=np.maximum(self.peak_arm_torque,abs(total))
            if np.any(total<lo-1e-07) or np.any(total>hi+1e-07):raise RuntimeError('total arm torque bound violated')
        if not np.isfinite(self.data.qpos).all():raise RuntimeError('nonfinite simulation')
    def contacts(self):
        return [(self.model.geom(c.geom1).name,self.model.geom(c.geom2).name,float(c.dist)) for c in self.data.contact]

def joint_commands(knots,dt=0.02):
    ts=np.arange(round(knots[-1][0]/dt)+1)*dt;out=[]
    for t in ts:
        k=min(max(np.searchsorted([x[0] for x in knots],t,side='right')-1,0),len(knots)-2)
        a,qa=knots[k];b,qb=knots[k+1];u=np.clip((t-a)/(b-a),0,1);w=10*u**3-15*u**4+6*u**5
        out.append(np.array(qa)+(np.array(qb)-qa)*w)
    return ts,np.array(out)


def continuous_knots(model,knots,max_speed=1.2):
    """Unwrap equivalent revolute angles, then enforce quintic peak speed.

    Fails if the complete path cannot fit physical joint limits. This only
    authors public controls; replay never adjusts to observed target states.
    """
    times=np.array([k[0] for k in knots]);values=np.array([k[1] for k in knots])
    values[:,:6]=np.unwrap(values[:,:6],axis=0)
    for j,name in enumerate(ARM_JOINTS):
        lo,hi=model.joint(name).range
        shifts=[k*2*np.pi for k in range(-3,4) if values[:,j].min()+k*2*np.pi>=lo and values[:,j].max()+k*2*np.pi<=hi]
        if not shifts:raise ValueError(f'continuous path exceeds limits: {name}: {values[:,j].min()}..{values[:,j].max()}')
        values[:,j]+=min(shifts,key=abs)
    duration=np.maximum(np.diff(times),1.875*np.max(abs(np.diff(values[:,:6],axis=0)),axis=1)/max_speed)
    times=np.r_[0,np.cumsum(duration)]
    return list(zip(times,values))
