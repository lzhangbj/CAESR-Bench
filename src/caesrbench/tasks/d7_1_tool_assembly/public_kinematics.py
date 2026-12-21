"""Optional own-robot FK/IK. Reads only robot_model.json; sends no actions.

No scene geometry, tool poses, grasp targets, collision avoidance or task strategy
is contained here. IK candidates must be checked and executed by the agent.
"""
import json
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


def rotation_wxyz(q):
    w,x,y,z=q
    return Rotation.from_quat([x,y,z,w]).as_matrix()


class Kinematics:
    def __init__(self, model):
        self.bodies=model['bodies']
        self.joints=[a['joint'] for a in model['actuators']]
        self.limits={j['name']:j['range'] for b in self.bodies.values() for j in b['joints']}
        self.fixed={n:(np.array(b['pos_in_parent_m']),rotation_wxyz(b['quat_in_parent_wxyz'])) for n,b in self.bodies.items()}

    @classmethod
    def from_file(cls,path='/public/robot_model.json'):
        return cls(json.loads(Path(path).read_text()))

    def positions_from_observation(self,observation):
        values=[*observation['left_position'],*observation['right_position']]
        if len(values)!=len(self.joints):raise ValueError('Observation joint count mismatch')
        return dict(zip(self.joints,map(float,values)))

    def forward(self,positions):
        """Return body -> (world position [3], world rotation [3,3])."""
        if set(positions)!=set(self.joints) or not np.isfinite(list(positions.values())).all():
            raise ValueError('Supply finite values for every named robot joint')
        poses={'world':(np.zeros(3),np.eye(3))}
        pending=dict(self.bodies)
        while pending:
            before=len(pending)
            for name,body in list(pending.items()):
                if body['parent'] not in poses:continue
                pp,pr=poses[body['parent']];lp,lr=self.fixed[name];p=pp+pr@lp;r=pr@lr
                for joint in body['joints']:
                    axis=np.asarray(joint['axis']);value=float(positions[joint['name']])
                    if joint['type']=='hinge':
                        local=Rotation.from_rotvec(axis*value).as_matrix();anchor=np.asarray(joint['pos_in_body_m'])
                        p=p+r@(anchor-local@anchor);r=r@local
                    elif joint['type']=='slide':p=p+r@axis*value
                    else:raise ValueError('Unsupported own-robot joint type')
                poses[name]=(p,r);del pending[name]
            if len(pending)==before:raise ValueError('Robot tree has unresolved parents')
        poses.pop('world');return poses

    def solve_arm(self,side,positions,target_position,target_rotation=None,*,max_nfev=120):
        """Numerical palm IK; returns a candidate, residuals and explicit success.

        This does not check collisions, move the hand, choose finger joints or
        guarantee reachability. All goals must come from the agent's reasoning.
        """
        if side not in ('left','right'):raise ValueError('side must be left or right')
        target=np.asarray(target_position,dtype=float)
        if target.shape!=(3,) or not np.isfinite(target).all():raise ValueError('Finite xyz required')
        desired=None if target_rotation is None else np.asarray(target_rotation,dtype=float)
        if desired is not None and (desired.shape!=(3,3) or not np.isfinite(desired).all() or not np.allclose(desired.T@desired,np.eye(3),atol=1e-6) or np.linalg.det(desired)<0):raise ValueError('Proper rotation matrix required')
        names=[n for n in self.joints if n.startswith(side+'_arm_')];bounds=np.array([self.limits[n] for n in names]).T
        seed=np.clip([positions[n] for n in names],bounds[0]+1e-8,bounds[1]-1e-8)
        def residual(q):
            values=dict(positions);values.update(zip(names,q));p,r=self.forward(values)[side+'_hand_palm']
            return p-target if desired is None else np.r_[p-target,.15*Rotation.from_matrix(desired.T@r).as_rotvec()]
        result=least_squares(residual,seed,bounds=bounds,max_nfev=max_nfev,ftol=1e-9,xtol=1e-9,gtol=1e-9)
        error=residual(result.x);pe=float(np.linalg.norm(error[:3]));re=0. if desired is None else float(np.linalg.norm(error[3:])/.15)
        return dict(arm=result.x.tolist(),position_error_m=pe,rotation_error_rad=re,success=pe<.001 and re<.02)
