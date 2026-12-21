"""Task adapter around the unchanged, user-approved model and render style."""
import tempfile
import time
from pathlib import Path
import mujoco
import numpy as np
from .model import World as ApprovedWorld, CAMERAS, CONTROL_DT


class World:
    def __init__(self, *, render=True, blender=None):
        base=ApprovedWorld()
        self.model,self.data=base.model,base.data
        self._initial={k:getattr(self.data,k).copy() for k in ('qpos','qvel','ctrl','qacc_warmstart')}
        self.render_enabled=render;self.blender=blender
        self.renderer=None;self._mesh_cache=None
        self.physics_seconds=0.0;self.render_seconds=0.0
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.model,self.data)
        for k,v in self._initial.items():getattr(self.data,k)[:]=v
        self.data.time=0.0;mujoco.mj_forward(self.model,self.data)
        self.target=np.r_[self.data.ctrl[:7],self.data.ctrl[7]*2]
        self.tick=0;self._cached=None

    def validate_action(self,action):
        if not isinstance(action,(list,tuple,np.ndarray)) or len(action)!=8:
            raise ValueError('Eight numeric controls required')
        if any(isinstance(x,(bool,np.bool_)) or not isinstance(x,(int,float,np.integer,np.floating)) for x in action):
            raise ValueError('Numeric nonboolean controls required')
        a=np.asarray(action,dtype=float)
        if a.shape!=(8,) or not np.isfinite(a).all():raise ValueError('Finite controls required')
        lo,hi=self.model.actuator_ctrlrange[:7].T
        if np.any(a[:7]<lo) or np.any(a[:7]>hi) or not 0<=a[7]<=0.08:
            raise ValueError('Action outside actuator bounds')
        return a.copy()

    def step(self,action):
        a=self.validate_action(action);self.target=a
        self.data.ctrl[:]=np.r_[a[:7],a[7]/2]
        start=time.perf_counter()
        for _ in range(50):mujoco.mj_step(self.model,self.data)
        mujoco.mj_forward(self.model,self.data)
        self.physics_seconds+=time.perf_counter()-start
        self.tick+=1;self._cached=None
        if not np.isfinite(self.data.qpos).all():raise RuntimeError('Nonfinite simulator')

    def calibration(self):
        result={}
        for name,(width,height) in CAMERAS.items():
            i=self.model.camera(name).id
            result[name]=dict(width=width,height=height,
                focal_pixels=float(0.5*height/np.tan(np.deg2rad(self.model.cam_fovy[i])/2)),
                principal_point=[(width-1)/2,(height-1)/2],
                position=self.data.cam_xpos[i].tolist(),rotation=self.data.cam_xmat[i].reshape(3,3).tolist(),
                axes='+x right, +y up, -z forward; fixed world cameras')
        return result

    def observe(self):
        if self._cached is not None:return self._cached
        obs=dict(tick=self.tick,time_s=self.tick*CONTROL_DT,applied_target=self.target.copy())
        if self.render_enabled:
            if self.renderer is None:self._start_renderer()
            start=time.perf_counter();self.renderer.sync(self.data)
            obs['cameras']={n:dict(rgb=rgb,tick=self.tick,time_s=obs['time_s'])
                            for n,(rgb,_) in self.renderer.render().items()}
            self.render_seconds+=time.perf_counter()-start
        self._cached=obs
        return obs

    def _start_renderer(self):
        from caesrbench.tasks.c3_common.blender_bridge import CameraGroupRenderer
        self._mesh_cache=tempfile.TemporaryDirectory(prefix='d115-compiled-mesh-')
        m=self.model
        for i in range(m.nmesh):
            vs=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]]
            fs=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]]
            with (Path(self._mesh_cache.name)/(m.mesh(i).name+'.obj')).open('w') as f:
                for v in vs:f.write('v %.9g %.9g %.9g\n'%tuple(v))
                for face in fs:f.write('f %d %d %d\n'%tuple(face+1))
        self.renderer=CameraGroupRenderer(m,CAMERAS,workers=2,blender=self.blender,
            mesh_dir=self._mesh_cache.name,geom_filter=lambda m,g:int(m.geom_group[g])!=3,
            depth_mode='none',rgb_format='TARGA_RAW',style=Path(__file__).with_name('style.py'))

    def close(self):
        try:
            if self.renderer is not None:self.renderer.close();self.renderer=None
        finally:
            if self._mesh_cache is not None:self._mesh_cache.cleanup();self._mesh_cache=None

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
