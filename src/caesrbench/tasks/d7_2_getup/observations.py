"""Candidate proprioceptive observations, with an explicit public allowlist.

Local patch force is an ideal, simulated distributed tactile sensor. It must be
published as such, not claimed to be installed Asimov hardware. No full-body
contacts, world pose, root velocity or scoring fields are returned.
"""
from dataclasses import dataclass

import mujoco as mj
import numpy as np


@dataclass(frozen=True)
class ContactPatch:
    name: str
    body_name: str
    lower: tuple
    upper: tuple


class Proprioception:
    def __init__(self, model, servo, patches=()):
        self.model, self.servo = model, servo
        self.sensors = {}
        for output, name, kind in [('angular_velocity_rad_s', 'imu_ang_vel', mj.mjtSensor.mjSENS_GYRO), ('specific_force_m_s2', 'imu_lin_acc', mj.mjtSensor.mjSENS_ACCELEROMETER)]:
            sid = model.sensor(name).id
            if model.sensor_type[sid] != kind or model.sensor_dim[sid] != 3:
                raise ValueError('Wrong raw IMU sensor: ' + name)
            self.sensors[output] = slice(model.sensor_adr[sid], model.sensor_adr[sid] + 3)
        self.patches = []
        seen = set()
        for patch in patches:
            lo, hi = np.array(patch.lower), np.array(patch.upper)
            if patch.name in seen or lo.shape != (3,) or hi.shape != (3,) or not np.isfinite([lo, hi]).all() or np.any(lo >= hi):
                raise ValueError('Invalid contact patch')
            seen.add(patch.name)
            self.patches.append((patch, model.body(patch.body_name).id, lo, hi))

    def read(self, data, tick):
        """Read already refreshed physics data; does not advance or mutate it."""
        contacts = {}
        for patch, body, lo, hi in self.patches:
            rotation = data.xmat[body].reshape(3, 3)
            total = np.zeros(3)
            active = False
            for i, c in enumerate(data.contact):
                b1, b2 = self.model.geom_bodyid[c.geom]
                if (b1 == body) == (b2 == body):
                    continue
                local = rotation.T @ (c.pos - data.xpos[body])
                if np.any(local < lo) or np.any(local > hi):
                    continue
                wrench = np.zeros(6)
                mj.mj_contactForce(self.model, data, i, wrench)
                # MuJoCo contact force acts on geom2; contact axes are matrix rows.
                force = c.frame.reshape(3, 3).T @ wrench[:3]
                total += rotation.T @ (force if b2 == body else -force)
                active |= bool(np.linalg.norm(wrench[:3]) > 1e-6)
            contacts[patch.name] = dict(contact=active, force_N=total.tolist(), frame=patch.body_name)
        return dict(tick=int(tick), simulation_time_s=float(data.time), joints=dict(names=list(self.servo.names), position_rad=data.qpos[self.servo.qadr].tolist(), velocity_rad_s=data.qvel[self.servo.vadr].tolist(), applied_target_rad=self.servo.target.tolist(), saturated=self.servo.saturated.tolist()), imu={key: data.sensordata[value].tolist() for key, value in self.sensors.items()}, tactile=contacts)
