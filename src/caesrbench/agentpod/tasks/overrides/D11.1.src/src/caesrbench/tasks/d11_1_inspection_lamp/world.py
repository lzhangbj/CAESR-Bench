"""Physics with RGB-only target observations and command-derived bookkeeping."""
import time
import tempfile
from pathlib import Path

import mujoco
import numpy as np

from .model import compile_model, HOME, PHYSICS_DT, CONTROL_DT, CAMERAS, ROBOT


class World:
    def __init__(self, *, render=True, blender=None, robot_dir=None):
        self.model=compile_model(robot_dir)
        self.data=mujoco.MjData(self.model)
        self.renderer=None
        self._mesh_cache=None
        self.render_enabled=render
        self.blender=blender
        self.robot_dir=Path(robot_dir or ROBOT)
        self.physics_seconds=0.0
        self.render_seconds=0.0
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.model,self.data)
        self.data.qpos[:9]=np.r_[HOME,0.04,0.04]
        self.target=np.r_[HOME,0.08]
        self.data.ctrl[:]=np.r_[HOME,0.04]
        # Deterministic rack settling, identical code for local and target worlds.
        for _ in range(round(3.0/self.model.opt.timestep)):mujoco.mj_step(self.model,self.data)
        self.data.time=0.0
        mujoco.mj_forward(self.model,self.data)
        self.tick=0
        self._cached=None

    def validate_action(self,action):
        if (not isinstance(action,(list,tuple,np.ndarray)) or len(action)!=8 or
            any(isinstance(x,(bool,np.bool_)) or not isinstance(x,(int,float,np.integer,np.floating)) for x in action)):
            raise ValueError('Eight numeric, nonboolean controls required')
        a=np.asarray(action,dtype=float)
        if a.shape!=(8,) or not np.isfinite(a).all():raise ValueError('Eight finite controls required')
        lo,hi=self.model.actuator_ctrlrange[:7].T
        if np.any(a[:7]<lo) or np.any(a[:7]>hi) or not 0<=a[7]<=0.08:
            raise ValueError('Action outside published joint/aperture bounds')
        return a

    def step(self,action):
        a=self.validate_action(action)
        # Published slew limits; receipt exposes actual clipped targets.
        self.target += np.clip(a-self.target,-np.r_[np.full(7,0.5),0.04]*CONTROL_DT,
                              np.r_[np.full(7,0.5),0.04]*CONTROL_DT)
        self.data.ctrl[:]=np.r_[self.target[:7],self.target[7]/2]
        start=time.perf_counter()
        for _ in range(round(CONTROL_DT/self.model.opt.timestep)):mujoco.mj_step(self.model,self.data)
        mujoco.mj_forward(self.model,self.data)
        self.physics_seconds+=time.perf_counter()-start
        self.tick+=1;self._cached=None
        if not np.isfinite(self.data.qpos).all():raise RuntimeError('Nonfinite simulator state')

    def sensors(self):
        d=self.data
        return {'tick':self.tick,'time_s':float(d.time),
            'joint_pos':d.qpos[:7].copy(),'joint_vel':d.qvel[:7].copy(),
            'finger_pos':d.qpos[7:9].copy(),'finger_vel':d.qvel[7:9].copy(),
            'wrist_force_N':d.sensor('wrist_force').data.copy(),
            'wrist_torque_Nm':d.sensor('wrist_torque').data.copy(),
            'finger_touch_N':np.array([d.sensor(f'{s}_touch').data[0] for s in ('left','right')]),
            'applied_target':self.target.copy()}

    def calibration(self):
        """Local model diagnostics only; actual wrist extrinsics are NOT returned by RPC."""
        result={}
        for name,(width,height) in CAMERAS.items():
            i=self.model.camera(name).id
            f=0.5*height/np.tan(np.deg2rad(self.model.cam_fovy[i])/2)
            result[name]={'width':width,'height':height,'focal_pixels':float(f),
                'principal_point':[(width-1)/2,(height-1)/2],
                'position':self.data.cam_xpos[i].tolist(),
                'rotation':self.data.cam_xmat[i].reshape(3,3).tolist(),
                'axes':'+x right, +y up, -z forward; integer pixel centres'}
        return result

    def observe(self):
        if self._cached is not None:return self._cached
        obs={'tick':self.tick,'time_s':self.tick*CONTROL_DT,
             'applied_target':self.target.copy()}
        if self.render_enabled:
            if self.renderer is None:
                from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
                self._mesh_cache=tempfile.TemporaryDirectory(prefix='d111-compiled-mesh-')
                # MuJoCo centres/rotates meshes during compilation. Export the
                # compiled vertices so geom_pos/quat are applied exactly once.
                m=self.model
                for i in range(m.nmesh):
                    start=m.mesh_vertadr[i];vertices=m.mesh_vert[start:start+m.mesh_vertnum[i]]
                    start=m.mesh_faceadr[i];faces=m.mesh_face[start:start+m.mesh_facenum[i]]
                    path=Path(self._mesh_cache.name)/(m.mesh(i).name+'.obj')
                    with path.open('w') as fh:
                        for v in vertices:fh.write('v %.9g %.9g %.9g\n'%tuple(v))
                        for f in faces:fh.write('f %d %d %d\n'%tuple(f+1))
                # Collision meshes duplicate robot visual meshes and must not be rendered.
                self.renderer=BlenderRenderer(self.model,CAMERAS,blender=self.blender,
                    geom_filter=lambda m,g:int(m.geom_group[g])!=3,
                    mesh_dir=self._mesh_cache.name,depth_mode='none',
                    render_threads=16,process_threads=16,rgb_format='TARGA_RAW',
                    style=Path(__file__).with_name('style.py'))
            start=time.perf_counter()
            self.renderer.sync(self.data)
            frames=self.renderer.render()
            obs['cameras']={name:{'rgb':rgb,'time_s':obs['time_s'],'tick':self.tick}
                            for name,(rgb,_) in frames.items()}
            self.render_seconds+=time.perf_counter()-start
        self._cached=obs
        return obs

    def close(self):
        if self.renderer is not None:self.renderer.close();self.renderer=None
        if self._mesh_cache is not None:self._mesh_cache.cleanup();self._mesh_cache=None

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
