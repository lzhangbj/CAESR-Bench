"""Public robot-only controls. No task trajectory or target-state access."""
import numpy as np
import mujoco
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation
JOINT_LIMITS=[[-2.8973,2.8973],[-1.7628,1.7628],[-2.8973,2.8973],[-3.0718,-0.0698],[-2.8973,2.8973],[-0.0175,3.7525],[-2.8973,2.8973]]
INITIAL_COMMAND=[-1.0286150526495712,0.47211684869560255,0.4733264422823336,-2.119199465729722,-0.36106380031884316,2.5144590134206792,-2.660133655570861,0.072,0.04442762862738053,0.19326460409596458,0.6447661778255774,-2.5672385740122916,-0.2781104103291852,2.7076417515465536,-1.4225295671703622,0.072]
ARM_SLEW=0.8
FINGER_WIDTH_SLEW=0.06

def validate_action(action):
    if not isinstance(action,(list,tuple,np.ndarray)) or len(action)!=16:raise ValueError('16 controls required')
    if any(isinstance(x,(bool,np.bool_)) or not isinstance(x,(int,float,np.integer,np.floating)) for x in action):raise ValueError('Numeric nonboolean controls required')
    a=np.asarray(action,dtype=float)
    bounds=np.array([*JOINT_LIMITS,[0.0,0.08]]*2)
    if a.shape!=(16,) or not np.isfinite(a).all() or np.any(a<bounds[:,0]) or np.any(a>bounds[:,1]):
        raise ValueError('Control outside public joint/jaw limits')
    return a.copy()

def expand(command):
    return np.concatenate([np.r_[command[8*a:8*a+7],command[8*a+7]/2,command[8*a+7]/2] for a in (0,1)])

def inverse_kinematics(model,arm,position_m,rotation,guess):
    """Solve a requested grasp-site pose using an agent-owned public model only.

    Inputs are world-frame metres, a proper 3x3 rotation, and seven seed angles.
    This function does not move any world or read a remote robot configuration.
    """
    if type(arm) is not int or arm not in (0,1):raise ValueError('arm must be 0 or 1')
    pos=np.asarray(position_m,float);rot=np.asarray(rotation,float);q=np.asarray(guess,float)
    if pos.shape!=(3,) or rot.shape!=(3,3) or q.shape!=(7,) or not all(np.isfinite(x).all() for x in (pos,rot,q)):
        raise ValueError('Finite pose and seed required')
    if not np.allclose(rot.T@rot,np.eye(3),atol=1e-07) or abs(np.linalg.det(rot)-1)>1e-07:raise ValueError('Proper rotation required')
    data=mujoco.MjData(model);indices=np.array([model.joint(f'a{arm}_joint{i}').qposadr[0] for i in range(1,8)])
    site=model.site(f'a{arm}_grasp').id;lo,hi=np.array(JOINT_LIMITS).T
    def residual(value):
        data.qpos[indices]=value;mujoco.mj_kinematics(model,data)
        delta=rot@data.site_xmat[site].reshape(3,3).T
        return np.r_[data.site_xpos[site]-pos,0.25*Rotation.from_matrix(delta).as_rotvec(),2e-05*(value-q)]
    fit=least_squares(residual,np.clip(q,lo+1e-06,hi-1e-06),bounds=(lo+1e-07,hi-1e-07),max_nfev=150,ftol=1e-09,xtol=1e-09,gtol=1e-09)
    if np.linalg.norm(residual(fit.x)[:6])>0.001:raise ValueError('Pose not reachable from supplied seed')
    return fit.x
