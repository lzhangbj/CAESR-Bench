"""Fixed initialization stabilizer, used only before tick zero; no route or solution."""

import numpy as np
from .scene import ROTOR_XY, SPINS


class Controller:
    def __init__(self, world, yaw=0.0, swing_gain=0.0):
        self.yaw = yaw
        self.swing_gain = swing_gain
        self.w = world
        self.integral = np.zeros(3)
        c = world.c
        self.allocation = np.array(
            [np.ones(4), ROTOR_XY[:, 1], -ROTOR_XY[:, 0], SPINS * c.torque_ratio]
        )

    def command(self, target, velocity=None):
        w = self.w
        d = w.data
        c = w.c
        R = d.xmat[w.drone].reshape(3, 3)
        e = np.asarray(target) - d.qpos[:3]
        v = d.qvel[:3]
        vd = np.zeros(3) if velocity is None else velocity
        self.integral = np.clip(self.integral + e * c.control_dt, -1, 1)
        a = (
            np.array([1.3, 1.3, 3.0]) * e
            + np.array([2.4, 2.4, 3.0]) * (vd - v)
            + 0.45 * self.integral
        )
        if self.swing_gain and not w.released:
            # True load relative velocity: privileged diagnostic feedback, never public.
            relative = d.qvel[6:8] - v[:2]
            a[:2] += self.swing_gain * np.sqrt(9.81 / c.length) * relative
        # Static wind trim from private known drag, not supplied as a public inner loop.
        mass = c.body_mass + (0 if w.released else c.mass)
        wind = np.asarray(c.wind)
        force = mass * (a + [0, 0, 9.81]) - 0.06 * np.linalg.norm(wind) * wind
        if not w.released:
            force -= 0.045 * np.linalg.norm(wind) * wind
        force[:2] = np.clip(force[:2], -mass * 2, mass * 2)
        z = force / np.linalg.norm(force)
        y = np.cross(z, [np.cos(self.yaw), np.sin(self.yaw), 0])
        y /= np.linalg.norm(y)
        x = np.cross(y, z)
        Rd = np.column_stack([x, y, z])
        er = 0.5 * (Rd.T @ R - R.T @ Rd)
        err = np.array([er[2, 1], er[0, 2], er[1, 0]])
        omega = d.qvel[3:6]
        torque = -np.array([2.8, 2.8, 2.0]) * err - np.array([0.65, 0.65, 0.6]) * omega
        thrust = max(0.0, float(force @ R[:, 2]))
        motor = np.clip(
            np.linalg.solve(self.allocation, np.r_[thrust, torque]),
            0,
            c.thrust_coefficient * (c.max_rpm * 2 * np.pi / 60) ** 2,
        )
        return np.sqrt(motor / c.thrust_coefficient) * 60 / (2 * np.pi)
