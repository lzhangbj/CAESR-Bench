"""Local-only simulator. No target connection exists in this SDK."""
from pathlib import Path
import copy
import time
import numpy as np
import mujoco
from .model import CAMERAS, CONTROL_DT, DT, WIDTH, HEIGHT, scene_xml

class World:
    def __init__(self, sequence='s01', *, seconds=6000, history=True):
        self.deadline = time.monotonic() + seconds
        self.sequence = sequence
        self.keep_history = history
        self.renderer = None
        self._load()

    def _load(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
        self.model = mujoco.MjModel.from_xml_string(scene_xml(self.sequence), assets={p.name: p.read_bytes() for p in (Path(__file__).parent / "assets").glob("*.png")})
        self.data = mujoco.MjData(self.model)
        self.dofs = np.array([self.model.joint(n).dofadr[0] for n in ('left_wheel','right_wheel','brush_spin')])
        self.state_spec = mujoco.mjtState.mjSTATE_INTEGRATION
        self.reset()

    def _active(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('Local development budget expired')

    def get_time(self):
        return max(0, self.deadline-time.monotonic())

    def _snapshot(self):
        state = np.empty(mujoco.mj_stateSize(self.model, self.state_spec))
        mujoco.mj_getState(self.model, self.data, state, self.state_spec)
        return (state, self.motor.copy(), self.tick, self.brush_integral)

    def reset(self):
        self._active()
        mujoco.mj_resetData(self.model, self.data)
        for _ in range(600):
            mujoco.mj_step(self.model, self.data)
        self.data.time = 0.0
        self.motor = np.zeros(3)
        self.brush_integral = 0.0
        self.tick = 0
        mujoco.mj_forward(self.model, self.data)
        self.history = [self._snapshot()] if self.keep_history else []
        return self.receipt()

    def rewind(self, actions):
        self._active()
        if type(actions) is not int or actions < 0 or not self.keep_history or actions >= len(self.history):
            raise ValueError('Rewind must address completed actions of this world')
        if actions:
            self.history = self.history[:-actions]
        state, self.motor, self.tick, self.brush_integral = copy.deepcopy(self.history[-1])
        mujoco.mj_setState(self.model, self.data, state, self.state_spec)
        warmstart = self.data.qacc_warmstart.copy()
        mujoco.mj_forward(self.model, self.data)
        self.data.qacc_warmstart[:] = warmstart
        return self.receipt()

    def receipt(self):
        return {'tick': self.tick, 'simulation_time': float(self.data.time)}

    @staticmethod
    def validate_action(action):
        a = np.asarray(action, dtype=float)
        if a.shape != (3,) or not np.isfinite(a).all() or np.any(np.abs(a) > [5, 5, 20]):
            raise ValueError('Expected 3 finite speed targets in bounds ±[5,5,20] rad/s')
        return a

    def step(self, action, *, observe=False):
        self._active()
        action = self.validate_action(action)
        lag = np.array([0.025, 0.025, 0.008])
        for _ in range(round(CONTROL_DT / DT)):
            # Finite-torque PI speed servo, disclosed integral clamp/anti-windup.
            # It applies forces only; no qpos/qvel or passive-object overrides.
            error = action-self.data.qvel[self.dofs]
            desired = np.clip(np.array([0.3, 0.3, 0.09])*error,
                -np.array([0.6, 0.6, 0.4]),
                np.array([0.6, 0.6, 0.4]))
            raw = 0.09*error[2] + 0.65*self.brush_integral
            if abs(raw) < 0.4 or raw*error[2] < 0:
                self.brush_integral = float(np.clip(self.brush_integral+DT*error[2], -0.3, 0.3))
            desired[2] = np.clip(0.09*error[2]+0.65*self.brush_integral, -0.4, 0.4)
            self.motor += (1-np.exp(-DT/lag))*(desired-self.motor)
            self.data.ctrl[:] = self.motor
            mujoco.mj_step(self.model, self.data)
        self.tick += 1
        mujoco.mj_forward(self.model, self.data)
        if self.keep_history:
            self.history.append(self._snapshot())
        out = self.receipt()
        if observe:
            out['observation'] = self.observe()
        return out

    def execute(self, actions):
        self._active()
        rows = [self.validate_action(a) for a in actions]
        if len(rows) > 1000:
            raise ValueError('At most 1000 actions per batch')
        done, stop = 0, None
        for row in rows:
            try:
                self.step(row)
                done += 1
            except TimeoutError:
                stop = 'budget_expired'
                break
        # Observe only final actual state; physics never advances on observation.
        return self.receipt() | {'requested': len(rows), 'executed': done, 'stop': stop, 'observation': self.observe(check_budget=False)}

    def observe(self, *, check_budget=True):
        if check_budget:
            self._active()
        from .render_backend import observe
        return self.receipt() | {'rgb': {'ego': observe(self)}}

    def calibration(self):
        result = {}
        for name in CAMERAS:
            cid = self.model.camera(name).id
            f = HEIGHT/(2*np.tan(np.deg2rad(self.model.cam_fovy[cid])/2))
            result[name] = {'width':WIDTH,'height':HEIGHT,'fx':float(f),'fy':float(f),'cx':WIDTH/2,'cy':HEIGHT/2,
                'attached_body':'chassis', 'position_in_body':self.model.cam_pos[cid].tolist(), 'quaternion_camera_to_body_wxyz':self.model.cam_quat[cid].tolist(),
                'target_camera_world_trajectory_provided':False,
                'convention':'Camera local +x right, +y up, -z optical forward. Pixel u right, v down. Pixel centers at half integers.'}
        return result

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
