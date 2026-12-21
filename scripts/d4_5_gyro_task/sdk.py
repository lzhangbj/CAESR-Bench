"""Public kinematics and torque semantics; contains no target inertial parameters."""
import json
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

BODY_NAMES=['carrier']+[n for i in range(3) for n in [f'gimbal_{i}',f'rotor_{i}']]

def controls(t, case):
    u=np.zeros(4)
    for channel, amplitude, center, width in case['pulses']:
        z=(t-center)/width
        if abs(z)<1: u[channel]+=amplitude*np.cos(np.pi*z/2)**2
    if 0<t<6.5:
        for channel, amplitude, frequency, phase in case['sinusoids']:
            u[channel]+=amplitude*np.sin(np.pi*t/6.5)**4*np.sin(2*np.pi*frequency*t+phase)
    return u

def poses(q, assembly):
    """q: carrier rotation vector, then [gimbal, rotor] * 3, radians."""
    rot=Rotation.from_rotvec(q[:3]).as_matrix()
    rotations=[rot];positions=[np.array(assembly['pivot'])]
    for i in range(3):
        mount=np.array(assembly['mount_rotations'][i])
        g=rot@mount@Rotation.from_rotvec([q[3+2*i],0,0]).as_matrix()
        r=g@Rotation.from_rotvec([0,0,q[4+2*i]]).as_matrix()
        rotations.extend([g,r]);p=positions[0]+rot@assembly['centers'][i];positions.extend([p,p])
    return np.array(positions),np.array(rotations)

def trajectory(q, assembly):
    p,r=zip(*(poses(x,assembly) for x in q));r=np.array(r)
    xyzw=Rotation.from_matrix(r.reshape(-1,3,3)).as_quat().reshape(len(q),7,4)
    return dict(xpos=np.array(p),xquat=xyzw[:,:,[3,0,1,2]])

def initial_coordinates(case):
    q=case['initial_qpos'];return np.r_[Rotation.from_quat(np.array(q[:4])[[1,2,3,0]]).as_rotvec(),q[4:]]
