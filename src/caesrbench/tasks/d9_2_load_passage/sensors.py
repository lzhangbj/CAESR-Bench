"""Declared local instruments; no contacted-object identity or external pose."""

import mujoco as mj
import numpy as np

SIDES = ("left", "right")
TOUCH_LINKS = (
    "wrist_yaw_link",
    "hand_thumb_0_link",
    "hand_thumb_1_link",
    "hand_thumb_2_link",
    "hand_index_0_link",
    "hand_index_1_link",
    "hand_middle_0_link",
    "hand_middle_1_link",
)


class Instruments:
    def __init__(self, world):
        self.world = world
        m = world.model
        self.touch = {
            m.body(s + "_" + link).id: i
            for i, (s, link) in enumerate(
                (s, link) for s in SIDES for link in TOUCH_LINKS
            )
        }
        self.feet = {m.body(s + "_ankle_roll_link").id: i for i, s in enumerate(SIDES)}

    def read(self):
        w = self.world
        m, d = w.model, w.data
        touch = np.zeros(16)
        pressure = np.zeros(2)
        for i, c in enumerate(d.contact):
            if c.dist > 0:
                continue
            f = np.zeros(6)
            mj.mj_contactForce(m, d, i, f)
            # Sensor channels include contact with anything, including own links.
            for g in c.geom:
                b = int(m.geom_bodyid[g])
                normal = max(0.0, float(f[0]))
                if b in self.touch:
                    touch[self.touch[b]] += normal
                if b in self.feet:
                    pressure[self.feet[b]] += normal
        ft = []
        for side in SIDES:
            ft.extend(d.sensor(side + "_wrist_force").data.tolist())
            ft.extend(d.sensor(side + "_wrist_torque").data.tolist())
        return dict(
            joint_position_rad=d.qpos[w.qadr].tolist(),
            joint_velocity_rad_s=d.qvel[w.vadr].tolist(),
            pelvis_orientation_wxyz=d.qpos[3:7].tolist(),
            pelvis_gyro_rad_s=d.sensor("imu-pelvis-angular-velocity").data.tolist(),
            pelvis_accelerometer_m_s2=d.sensor(
                "imu-pelvis-linear-acceleration"
            ).data.tolist(),
            foot_normal_force_N=pressure.tolist(),
            wrist_wrench=ft,
            hand_touch_normal_force_N=touch.tolist(),
            servo_target_rad=w.target.tolist(),
            joint_effort_Nm=d.qfrc_actuator[w.vadr].tolist(),
        )
