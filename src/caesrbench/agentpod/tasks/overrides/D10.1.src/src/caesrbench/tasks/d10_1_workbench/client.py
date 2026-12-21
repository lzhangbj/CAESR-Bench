"""Local hypothesis-world SDK. This module has no target-world interface.

The outer agent runner owns the actual development deadline. The optional
deadline here is a matching local limit, never a replacement for isolation.
"""
from copy import deepcopy
import math

import mujoco
import numpy as np

from caesrbench.runtime.agent_time import AgentTimeBudget
from .model import ARM_JOINTS
from .runtime import World


class Client:
    def __init__(self, *, budget_seconds=6000, deadline=None,
                 render=False, timestep=0.001, reset=None, configuration=None, clock=None):
        self.budget = AgentTimeBudget(budget_seconds, deadline=deadline, clock=clock)
        self.render_enabled = render
        self.renderer = None
        self.render_data = None
        self.timestep = timestep
        self.configuration = deepcopy(configuration or {})
        self.reset_spec = deepcopy(reset or {})
        self.world = World(timestep=self.timestep, configuration=self.configuration)
        self.ended = False
        self.history = []
        self.reset()

    def _check(self, *, allow_ended=False):
        if self.budget.remaining() <= 0:
            raise TimeoutError('Development deadline reached')
        if self.ended and not allow_ended:
            raise RuntimeError('Episode ended; reset before another operation')

    def _snapshot(self):
        kind = mujoco.mjtState.mjSTATE_INTEGRATION
        state = np.empty(mujoco.mj_stateSize(self.world.model, kind))
        mujoco.mj_getState(self.world.model, self.world.data, state, kind)
        # The controller consumes the last integration step's bias forces.
        # Restoring only qpos/qvel and recomputing forward would change that
        # first controller input, as well as omit solver warm-start state.
        return state, self.world.data.qfrc_bias.copy(), self.world.peak_arm_torque.copy(), self.world.model.actuator_forcerange[6].copy()

    def _observation(self, render=None):
        timing = self.budget.context()
        timing.pop('remaining_seconds', None)  # Numeric countdown is opt-in via get_time().
        result = {'time_s': float(self.world.data.time),
                  'completed_actions': len(self.history)-1, 'rgb': {},
                  'time_policy': timing}
        if self.render_enabled if render is None else render:
            if self.renderer is None:
                from .render_backend import Renderer
                self.renderer = Renderer(self.world.model, deadline=self.budget.deadline)
                self.render_data = mujoco.MjData(self.world.model)
            self.render_data.qpos[:] = self.world.data.qpos
            mujoco.mj_forward(self.world.model, self.render_data)
            for camera in ('inspection', 'wrist'):
                result['rgb'][camera] = self.renderer.render(self.render_data,camera)
        return result

    def observe(self, *, render=None):
        self._check()
        return self._observation(render)

    def inspect(self):
        self._check()
        d = self.world.data
        return {'time_s': float(d.time), 'qpos': d.qpos.copy(),
                'qvel': d.qvel.copy(), 'contacts': self.world.contacts()}

    def execute(self, actions):
        self._check()
        rows = np.asarray(actions, dtype=float)
        bounds = np.array([self.world.model.joint(n).range for n in ARM_JOINTS])
        if (rows.ndim != 2 or rows.shape[1] not in (7,8) or not 1 <= len(rows) <= 1000
                or not np.isfinite(rows).all()
                or np.any(rows[:, :6] < bounds[:, 0]) or np.any(rows[:, :6] > bounds[:, 1])
                or np.any(rows[:, 6] < 0) or np.any(rows[:, 6] > 255)
                or (rows.shape[1]==8 and (np.any(rows[:,7]<0) or np.any(rows[:,7]>5)))):
            raise ValueError('Expected 1–1000 valid joint/gripper actions with optional drive cap [0,5]')
        executed = 0
        for row in rows:
            if self.budget.remaining() <= 0:
                break
            self.world.step(row)
            self.history.append(self._snapshot())
            executed += 1
        # Return the last actually executed state even when the deadline cuts
        # the batch short. Validation above makes invalid batches atomic.
        return {'observation': self._observation(), 'requested_count': len(rows),
                'executed_count': executed,
                'stop_reason': 'batch_complete' if executed == len(rows) else 'deadline'}

    def step(self, action):
        return self.execute([action])['observation']

    def reset(self):
        self._check(allow_ended=True)
        spec = self.reset_spec
        self.world.reset(spec.get('arm_q'), warmup=spec.get('warmup_seconds', 0.8),
                         initial_joints=spec.get('initial_joints'),
                         initial_bodies=spec.get('initial_bodies'))
        self.ended = False
        self.history = [self._snapshot()]
        return self._observation()

    def rewind(self, completed_actions):
        self._check()
        if type(completed_actions) is not int or not 0 <= completed_actions < len(self.history):
            raise ValueError('Unknown completed-action index')
        state, bias, peak, force_range = self.history[completed_actions]
        kind = mujoco.mjtState.mjSTATE_INTEGRATION
        model, data = self.world.model, self.world.data
        model.actuator_forcerange[6] = force_range
        mujoco.mj_setState(model, data, state, kind)
        mujoco.mj_forward(model, data)
        mujoco.mj_setState(model, data, state, kind)
        data.qfrc_bias[:] = bias
        self.world.peak_arm_torque[:] = peak
        del self.history[completed_actions+1:]
        return self._observation()

    def end_episode(self):
        self._check()
        self.ended = True
        return {'ended': True, 'completed_actions': len(self.history)-1}

    def get_time(self):
        return self.budget.query()

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
            self.render_data = None
