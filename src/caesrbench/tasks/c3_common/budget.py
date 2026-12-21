"""Monotonic, session-owned counters; reset never renews development capacity."""
import time
from dataclasses import dataclass,field

@dataclass
class Budget:
    stage_seconds: float=6000
    horizon: int | None=3000
    dev_ticks: int=60000
    dev_episodes: int=64
    clock: object=time.monotonic
    total_ticks: int=0
    episodes: int=1
    max_horizon: int=3000
    start: float=field(init=False)

    def __post_init__(self):
        if not 0<self.stage_seconds<=6000 or (self.horizon is not None and not 1<=self.horizon<=self.max_horizon):
            raise ValueError('Invalid stage or episode budget')
        if not 1<=self.dev_ticks<=60000 or not 1<=self.dev_episodes<=64:
            raise ValueError('Invalid development budget')
        self.start=self.clock()

    def remaining(self,tick,development):
        out={'episode_ticks_remaining':None if self.horizon is None else max(0,self.horizon-tick),
             'stage_seconds_remaining':max(0.,self.stage_seconds-(self.clock()-self.start))}
        if development:
            out.update(development_ticks_remaining=max(0,self.dev_ticks-self.total_ticks),
                       development_episodes_remaining=max(0,self.dev_episodes-self.episodes))
        return out

    def expired(self):return self.clock()-self.start>=self.stage_seconds
