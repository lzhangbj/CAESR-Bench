# Reused from d7_2_handwheel/assistance.py; isolated runtime copy, original asset provenance retained.
"""P2 standing prototype: own-robot reference kinematics and IMU ankle feedback.

This is NOT a qualified handwheel-load controller or recovery policy.
The kinematic solver only writes a separate reference data object. Live physics
receives joint targets; floating-base pose and foot positions are never set.
"""
from dataclasses import dataclass

import mujoco as mj
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .robot import CONTROL_DT, make_model


@dataclass(frozen=True)
class OwnState:
    """Explicit own-body input whitelist; no world/scene object reference."""
    joints: np.ndarray
    velocities: np.ndarray
    pelvis_quat_wxyz: np.ndarray
    pelvis_angular_velocity: np.ndarray


class Standing:
    def __init__(self, asset_root=None):
        self.model = make_model(asset_root)  # Robot-only model, never the live task model.
        self.ref = mj.MjData(self.model)
        mj.mj_resetDataKeyframe(self.model, self.ref, 0)
        mj.mj_forward(self.model, self.ref)
        self.feet = [mj.mj_name2id(self.model, mj.mjtObj.mjOBJ_SITE, s + '_foot') for s in ('left', 'right')]
        self.foot_positions = self.ref.site_xpos[self.feet].copy()
        self.foot_rotations = self.ref.site_xmat[self.feet].reshape(2, 3, 3).copy()
        self.com_xy = self.ref.subtree_com[1, :2].copy()
        # Fixed support-center reference: foot pads span x=-0.05..0.12 m.
        # The upstream straight-leg pose places COM near x=0, close to the heels.
        # Ramp toward the pad midpoint, independent of any task/load state.
        self.support_center = np.array([.035, 0.])
        self.jids = self.model.actuator_trnid[:, 0].copy()
        self.qadr = self.model.jnt_qposadr[self.jids].copy()
        self.home = self.ref.qpos[self.qadr].copy()
        self.bounds = (np.r_[[-.2, -.1], self.model.jnt_range[1:13, 0] + .001],
                       np.r_[[.2, .1], self.model.jnt_range[1:13, 1] - .001])
        # Select the forward-knee standing IK branch, rather than the shallow
        # backward-knee solution that hits its limit during asymmetric lean.
        self.bounds[0][[5, 11]] = .001
        self.x = np.r_[self.ref.qpos[:2], self.ref.qpos[7:19]]
        self.x = np.clip(self.x, self.bounds[0], self.bounds[1])
        self.height = .79
        self.lean = np.zeros(2)
        self.last_upper = self.home[12:].copy()
        self.last_residual = 0.
        self.last_saturated = False

    def targets(self, state, *, height=.79, lean=(0., 0.), upper=None):
        """Solve leg targets. Upper body targets remain agent owned.

        Heights .66-.79 m and lean +-0.12 rad are candidate test ranges, not
        qualified limits. Own measured upper posture informs the COM estimate;
        the requested upper targets pass through unchanged to their servos.
        """
        lean = np.asarray(lean, dtype=float)
        upper = self.home[12:].copy() if upper is None else np.asarray(upper, dtype=float)
        if not np.isfinite(height) or not .66 <= height <= .79:
            raise ValueError('Height outside candidate standing range')
        if lean.shape != (2,) or not np.isfinite(lean).all() or np.max(np.abs(lean)) > .12:
            raise ValueError('Lean outside candidate standing range')
        if upper.shape != self.home[12:].shape or not np.isfinite(upper).all():
            raise ValueError('Invalid upper body targets')
        ranges = self.model.jnt_range[self.jids[12:]]
        if np.any(upper < ranges[:, 0]) or np.any(upper > ranges[:, 1]):
            raise ValueError('Upper body target outside joint range')
        # Slow posture references avoid sudden contact demands. These limits are public.
        self.height += np.clip(height - self.height, -.015 * CONTROL_DT, .015 * CONTROL_DT)
        self.lean += np.clip(lean - self.lean, -.08 * CONTROL_DT, .08 * CONTROL_DT)
        self.com_xy += np.clip(self.support_center - self.com_xy, -.015 * CONTROL_DT, .015 * CONTROL_DT)
        self.ref.qpos[:] = self.model.key_qpos[0]
        self.ref.qpos[self.qadr[12:]] = state.joints[12:]
        self.ref.qpos[2] = self.height
        self.ref.qpos[3:7] = np.roll(Rotation.from_euler('xy', self.lean).as_quat(), 1)
        # A perfectly straight knee is a singular seed for a vertical descent.
        if self.height < .785 and max(self.x[5], self.x[11]) < .1:
            self.x[[2, 8]] = -.15
            self.x[[5, 11]] = .3
            self.x[[6, 12]] = -.15

        def residual(x):
            self.ref.qpos[:2] = x[:2]
            self.ref.qpos[7:19] = x[2:]
            mj.mj_kinematics(self.model, self.ref)
            mj.mj_comPos(self.model, self.ref)
            err = []
            for i, site in enumerate(self.feet):
                err.extend((self.ref.site_xpos[site] - self.foot_positions[i]) * 10)
                rot = self.ref.site_xmat[site].reshape(3, 3) @ self.foot_rotations[i].T
                err.extend(Rotation.from_matrix(rot).as_rotvec())
            err.extend((self.ref.subtree_com[1, :2] - self.com_xy) * 10)
            return err

        result = least_squares(residual, self.x, bounds=self.bounds, max_nfev=30, ftol=1e-7)
        self.x = result.x.copy()
        self.last_residual = float(np.linalg.norm(residual(self.x)))
        output = self.ref.qpos[self.qadr].copy()
        output[12:] = upper
        # Own-body ankle feedback. Position IK alone cannot reject a horizontal
        # push. No object force/pose or task-goal input is used for this term.
        angles = Rotation.from_quat(np.roll(state.pelvis_quat_wxyz, -1)).as_euler('xyz')[:2]
        correction = .7 * (angles - self.lean) + .12 * state.pelvis_angular_velocity[:2]
        self.last_saturated = bool(np.any(np.abs(correction) > .16))
        correction = np.clip(correction, -.16, .16)
        for pitch, roll in ((4, 5), (10, 11)):
            output[pitch] += correction[1]
            output[roll] += correction[0]
        limits = self.model.jnt_range[self.jids[:12]]
        self.last_saturated |= bool(np.any(output[:12] < limits[:, 0]) or np.any(output[:12] > limits[:, 1]))
        output[:12] = np.clip(output[:12], limits[:, 0], limits[:, 1])
        self.last_upper = upper.copy()
        return output


def own_state(world):
    """Trusted adapter: copies own state, never exposes the simulation object to assistance."""
    d = world.data
    return OwnState(d.qpos[world.qadr].copy(), d.qvel[world.vadr].copy(),
                    d.qpos[3:7].copy(), d.qvel[3:6].copy())
