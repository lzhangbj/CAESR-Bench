"""The simulated world: model, finite-effort physics and optional RGB rendering."""
import copy
from .physics import Physics
from .control import validate_action
CONTROL_DT=1/30

class World:
    def __init__(self,*,render=True,blender=None):
        self.physics=Physics();self.model=self.physics.m;self.data=self.physics.d
        self.render_enabled=render;self.blender=blender;self.renderer=None;self.physics_seconds=0.0;self.render_seconds=0.0;self._cached=None
    @property
    def tick(self):return self.physics.tick
    @property
    def target(self):return self.physics.target.copy()
    validate_action=staticmethod(validate_action)
    def reset(self):self.physics.reset();self._cached=None
    def step(self,action):
        self.physics_seconds+=self.physics.step(action);self._cached=None
    def observe(self):
        if self._cached is None:
            obs=dict(tick=self.tick,time_s=self.tick*CONTROL_DT,applied_target=self.target.tolist())
            if self.render_enabled:
                from .renderer import Renderer
                if self.renderer is None:self.renderer=Renderer(self.physics,blender=self.blender)
                images,elapsed=self.renderer.render(self.physics.state());self.render_seconds+=elapsed
                obs['cameras']={name:dict(rgb=rgb,tick=self.tick,time_s=obs['time_s']) for name,rgb in images.items()}
            self._cached=obs
        return copy.deepcopy(self._cached)
    def close(self):
        if self.renderer is not None:self.renderer.close();self.renderer=None
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
