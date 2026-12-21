"""Task adapter around the approved model."""
from pathlib import Path
import time
import numpy as np
from .model import Boat, CONTROL_DT
from .contract import ACTION_LOW, ACTION_HIGH, EPISODE_STEPS


class World:
    def __init__(self, *, render=True, assets=None, blender=None):
        self.boat = Boat()
        root = Path(__file__).resolve().parents[4]
        self.assets = Path(assets) if assets is not None else (
            root/'assets' if (root/'assets').is_dir() else root/'artifacts/d11_4_surface_craft/waves_v2/assets')
        self.render_enabled=render; self.blender=blender; self.renderer=None
        self.physics_seconds=0.0; self.render_seconds=0.0; self.reset()

    def reset(self):
        self.boat.reset(); self.tick=0; self._cached=None

    def validate_action(self, action):
        if not isinstance(action, (list,tuple,np.ndarray)) or len(action)!=2:
            raise ValueError('Two controls required')
        if any(isinstance(v,(bool,np.bool_)) or not isinstance(v,(int,float,np.integer,np.floating)) for v in action):
            raise ValueError('Numeric nonboolean controls required')
        a=np.asarray(action,dtype=float)
        if a.shape!=(2,) or not np.isfinite(a).all() or np.any(a<ACTION_LOW) or np.any(a>ACTION_HIGH):
            raise ValueError('Action outside public bounds')
        return a.copy()

    def step(self, action):
        a=self.validate_action(action)
        if self.tick>=EPISODE_STEPS:raise ValueError('Fixed episode complete; reset required')
        start=time.perf_counter();self.boat.step(a);self.physics_seconds+=time.perf_counter()-start
        self.tick+=1; self._cached=None

    def observe(self):
        if self._cached is None:
            obs=dict(tick=self.tick,time_s=self.tick*CONTROL_DT,telemetry=self.boat.telemetry())
            if self.render_enabled:
                if self.renderer is None:
                    from .renderer import Renderer
                    self.renderer=Renderer(self.assets,binary=self.blender)
                start=time.perf_counter();rgb=self.renderer.render(self.boat.state,self.boat.time)
                self.render_seconds+=time.perf_counter()-start
                obs['cameras']={'ego':dict(rgb=rgb,tick=self.tick,time_s=obs['time_s'])}
            self._cached=obs
        return self._cached

    def close(self):
        if self.renderer is not None:self.renderer.close();self.renderer=None
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
