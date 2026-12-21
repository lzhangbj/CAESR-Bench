"""Private terminal-window predicates; no feedback channel to the agent."""
from collections import deque
from dataclasses import asdict, dataclass
import math


@dataclass(frozen=True)
class StandingSample:
    height: float
    pelvis_up: float
    torso_up: float
    foot_loads: tuple
    nonsole_clearance: float
    nonsole_force: float
    linear_speed: float
    angular_speed: float
    joint_speed: float
    floor_load: float | None = None


class StandingWindow:
    def __init__(self, *, mass, reference_height, physics_dt, window_s=2.):
        if not all(math.isfinite(x) and x > 0 for x in (mass, reference_height, physics_dt, window_s)):
            raise ValueError('Positive finite scoring parameters required')
        steps = window_s / physics_dt
        if abs(steps-round(steps)) > 1e-8:
            raise ValueError('Window must span complete physics steps')
        self.size = round(steps)
        self.history = deque(maxlen=self.size)
        self.mass, self.reference_height = mass, reference_height
        self.total_samples = 0
        self.last_sample = None

    def add(self, sample):
        values = [sample.height,sample.pelvis_up,sample.torso_up,*sample.foot_loads,sample.nonsole_clearance,sample.nonsole_force,sample.linear_speed,sample.angular_speed,sample.joint_speed]
        if len(sample.foot_loads) != 2 or not all(math.isfinite(x) for x in values):
            raise ValueError('Invalid physical sample')
        mg = self.mass * 9.81
        raised = sample.height >= .85*self.reference_height and min(sample.pelvis_up,sample.torso_up) >= math.cos(math.radians(15)) and max(sample.foot_loads) >= .1*mg
        released = raised and sample.nonsole_clearance >= .005 and sample.nonsole_force < 1.
        bilateral = raised and min(sample.foot_loads) >= .1*mg and sum(sample.foot_loads) >= .8*mg
        settled = raised and released and bilateral and sample.linear_speed <= .05 and sample.angular_speed <= .1 and sample.joint_speed <= .2
        self.history.append((raised,released,bilateral,settled))
        self.total_samples += 1
        self.last_sample = sample

    def terminal(self):
        flags = [False]*4 if len(self.history)<self.size else [all(row[i] for row in self.history) for i in range(4)]
        return dict(predicates=dict(zip(('raised','released','bilateral_support','settled'), flags)), persistent_fraction=sum(flags)/4, success=all(flags), samples=len(self.history), required_samples=self.size)

    def diagnostics(self):
        result = self.terminal()
        return dict(stage='STABLE' if result['success'] else 'GET_UP',
                    total_samples=self.total_samples, reference_height_m=self.reference_height,
                    last_sample=None if self.last_sample is None else asdict(self.last_sample),
                    current_predicates=None if not self.history else dict(zip(
                        ('raised','released','bilateral_support','settled'),self.history[-1])),
                    terminal_window=result)


CHECKPOINTS = ('body_raised', 'higher_posture', 'independent_standing', 'stable_standing')


class GetupCheckpoints:
    """Private v3 counters. Caller commits one complete action atomically.

    The first three milestones latch after 0.5 s. Full success is evaluated at
    an action boundary, after 2 s of all standing conditions simultaneously.
    """
    def __init__(self, *, mass, reference_height, physics_dt):
        if not all(math.isfinite(x) and x > 0 for x in (mass, reference_height, physics_dt)):
            raise ValueError('Positive finite scoring parameters required')
        self.mass, self.reference_height = mass, reference_height
        self.required = [round(.5 / physics_dt)] * 3 + [round(2. / physics_dt)]
        if any(abs(n * physics_dt - seconds) > 1e-9 for n, seconds in zip(self.required, [.5, .5, .5, 2.])):
            raise ValueError('Windows must span complete physics steps')
        self.counts = [0] * 4
        self.credits = [False] * 4
        self.total_samples = 0
        self.last_sample = None
        self.current = [False] * 4

    def add(self, s):
        values = [s.height, s.pelvis_up, s.torso_up, *s.foot_loads,
                  s.nonsole_clearance, s.nonsole_force, s.linear_speed,
                  s.angular_speed, s.joint_speed, s.floor_load]
        if len(s.foot_loads) != 2 or not all(x is not None and math.isfinite(x) for x in values):
            raise ValueError('Invalid physical sample')
        mg = self.mass * 9.81
        tilt = min(s.pelvis_up, s.torso_up)
        supported = s.floor_load >= .5 * mg
        low = supported and s.height >= .35 * self.reference_height and tilt >= math.cos(math.radians(60))
        high = supported and s.height >= .60 * self.reference_height and tilt >= math.cos(math.radians(30))
        standing = (s.height >= .85 * self.reference_height and tilt >= math.cos(math.radians(15))
                    and min(s.foot_loads) >= .1 * mg and sum(s.foot_loads) >= .8 * mg
                    and s.nonsole_clearance >= .005 and s.nonsole_force < 1.)
        stable = standing and s.linear_speed <= .05 and s.angular_speed <= .1 and s.joint_speed <= .2
        self.current = [low, high, standing, stable]
        for i, value in enumerate(self.current):
            self.counts[i] = min(self.required[i], self.counts[i] + 1) if value else 0
            if i < 3 and self.counts[i] >= self.required[i]:
                self.credits[i] = True
        self.total_samples += 1
        self.last_sample = s

    def commit(self):
        if self.counts[3] >= self.required[3]:
            self.credits[3] = True

    def terminal(self):
        return dict(predicates=dict(zip(CHECKPOINTS, self.credits)),
                    persistent_fraction=sum(self.credits) / 4,
                    success=self.counts[3] >= self.required[3] and all(self.credits),
                    samples=self.total_samples, required_samples=self.required[3])

    def diagnostics(self):
        return dict(total_samples=self.total_samples, reference_height_m=self.reference_height,
                    last_sample=None if self.last_sample is None else asdict(self.last_sample),
                    current_predicates=dict(zip(CHECKPOINTS, self.current)),
                    consecutive_samples=dict(zip(CHECKPOINTS, self.counts)),
                    terminal_window=self.terminal())
