"""Executable original world and trusted target backend using the same model."""
import numpy as np
from .native import NativeWorld
from .physics import OBS_DT as CONTROL_DT

class World:
    def __init__(self,*,render=True,blender=None):
        self.physics=NativeWorld();self.model=self.physics.m;self.data=self.physics.d
        self.render_enabled=render;self.blender=blender;self.renderer=None;self._cached=None
        self.physics_seconds=0.0;self.render_seconds=0.0;self.reset()
    def reset(self):
        self.physics.reset();self.tick=0;self.target=self.physics.targets.copy();self._cached=None
    def validate_action(self,action):
        if not isinstance(action,(list,tuple,np.ndarray)) or len(action)!=46:raise ValueError('46 joint targets required')
        if any(isinstance(x,(bool,np.bool_)) or not isinstance(x,(int,float,np.integer,np.floating)) for x in action):raise ValueError('Numeric nonboolean controls required')
        a=np.asarray(action,dtype=float)
        if a.shape!=(46,) or not np.isfinite(a).all():raise ValueError('Finite controls required')
        lo,hi=self.model.jnt_range[self.physics.jids].T
        if np.any(a<lo) or np.any(a>hi):raise ValueError('Joint target outside declared bounds')
        return a.copy()
    def step(self,action):
        action=self.validate_action(action)
        result=self.physics.step(action,record=False);self.physics_seconds+=result['simulation_seconds']
        if any(w.number for w in self.data.warning):raise RuntimeError('Simulator numerical warning')
        self.target=action;self.tick+=1;self._cached=None
    def calibration(self):
        import json
        from .contract import DATA
        return json.loads((DATA/'binding.json').read_text())['calibration']
    def observe(self):
        if self._cached is not None:return self._cached
        obs=dict(tick=self.tick,time_s=self.tick*CONTROL_DT,applied_target=self.target.tolist())
        if self.render_enabled:
            from .renderer import Renderer
            if self.renderer is None:self.renderer=Renderer(blender=self.blender)
            images,elapsed=self.renderer.render(self.physics.state());self.render_seconds+=elapsed
            obs['cameras']={name:dict(rgb=rgb,tick=self.tick,time_s=obs['time_s']) for name,rgb in images.items()}
        self._cached=obs;return obs
    def close(self):
        if self.renderer is not None:self.renderer.close();self.renderer=None
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
