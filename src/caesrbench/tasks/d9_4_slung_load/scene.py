from dataclasses import dataclass, asdict
import numpy as np
import mujoco as mj
import xml.etree.ElementTree as ET


@dataclass(frozen=True)
class Config:
    gate_x: tuple = (6.0, 9.0, 12.0)
    platform_x: float = 14.0
    start_position: tuple = (4.0, 0.0, 3.0)
    start_yaw: float = 0.0
    settle_seconds: float = 0.0
    seed: int = 0
    mass: float = 0.5
    length: float = 1.0
    wind: tuple = (0.0, 2.0, 0.0)
    gate_y: tuple = (0.0, 0.8, -0.8)
    platform_y: float = 0.0
    dt: float = 0.002
    motor_tau: float = 0.04
    max_rpm: float = 9000.0
    thrust_coefficient: float = 1.7e-05
    torque_ratio: float = 0.018
    body_mass: float = 2.5
    control_dt: float = 0.02
    odometry_bias: tuple = (0.008, -0.006, 0.005)
    odometry_drift: tuple = (0.003, 0.002, 0.001)
    gate_width: tuple = (1.6, 1.4, 1.7)
    gate_height: tuple = (2.0, 1.9, 2.1)
    gate_bottom: tuple = (0.7, 1.4, 0.9)

    def __post_init__(self):
        arrays = (
            self.gate_x,
            self.gate_y,
            self.gate_width,
            self.gate_height,
            self.gate_bottom,
        )
        if (
            any((len(a) != 3 for a in arrays))
            or not np.isfinite(np.array(arrays)).all()
        ):
            raise ValueError("Three finite gate configurations required")
        if not all((a < b for a, b in zip(self.gate_x, self.gate_x[1:]))):
            raise ValueError("Gate planes must be ordered")
        if min(self.gate_width) < 1.15 or min(self.gate_height) < self.length + 0.65:
            raise ValueError(
                "Aperture must retain positive level aircraft/cargo clearance"
            )
        if min(self.gate_bottom) < 0.35:
            raise ValueError("Gate lower beam must clear the support feet")
        if (
            self.start_position[0] + 0.5 >= self.gate_x[0]
            or self.platform_x - 0.75 <= self.gate_x[-1] + 0.06
        ):
            raise ValueError("Start/platform must bracket the gate route")


ROTOR_XY = np.array([[0.27, 0.27], [-0.27, 0.27], [-0.27, -0.27], [0.27, -0.27]])
SPINS = np.array([1.0, -1.0, 1.0, -1.0])


def camera_axes(position, target):
    z = np.array(position) - np.array(target)
    z = z / np.linalg.norm(z)
    x = np.cross([0, 0, 1], z)
    x = x / np.linalg.norm(x)
    y = np.cross(z, x)
    return " ".join(map(str, np.r_[x, y]))


def _vehicle_xml(c: Config):
    gates = []
    for i, (x, y) in enumerate(zip(c.gate_x, c.gate_y)):
        for tag, pos, size in [
            ("left", (x, y - 1.06, 2), (0.06, 0.06, 1.36)),
            ("right", (x, y + 1.06, 2), (0.06, 0.06, 1.36)),
            ("top", (x, y, 3.36), (0.06, 1.12, 0.06)),
            ("bottom", (x, y, 0.64), (0.06, 1.12, 0.06)),
        ]:
            gates.append(
                f'<geom name="gate{i}_{tag}" type="box" pos="{' '.join(map(str, pos))}" size="{' '.join(map(str, size))}" rgba=".09 .35 .39 1"/>'
            )
        for yy in (y - 1.06, y + 1.06):
            gates.append(
                f'<geom name="gate{i}_foot{yy}" type="box" pos="{x} {yy} .15" size=".35 .16 .15" rgba=".16 .19 .21 1"/>'
            )
    rotors = []
    act = []
    for i, ((x, y), s) in enumerate(zip(ROTOR_XY, SPINS)):
        rotors.append(
            f'<geom name="arm{i}" type="capsule" fromto="0 0 0 {x} {y} 0" size=".035" rgba=".12 .14 .18 1"/><geom name="motor{i}" type="cylinder" pos="{x} {y} .035" size=".045 .045" rgba=".12 .13 .16 1"/><geom name="rotor{i}" type="cylinder" pos="{x} {y} .09" size=".15 .008" rgba=".2 .23 .27 .55"/><site name="rotor{i}" pos="{x} {y} .09" size=".01"/>'
        )
        act.append(
            f'<general name="motor{i}" site="rotor{i}" gear="0 0 1 0 0 {s * c.torque_ratio}" ctrllimited="true" ctrlrange="0 16"/>'
        )
    sx, sy, sz = c.start_position
    quat = f"{np.cos(c.start_yaw / 2)} 0 0 {np.sin(c.start_yaw / 2)}"
    zload = sz - 0.18 - c.length - 0.15
    return f'<mujoco model="d94-slung-load-dev-v1">\n<compiler angle="radian"/><option timestep="{c.dt}" integrator="implicitfast" gravity="0 0 -9.81" iterations="80" tolerance="1e-10"/><size njmax="2000" nconmax="300"/>\n<default><geom friction=".7 .02 .002" solref=".008 1" solimp=".95 .99 .001"/><joint damping="0"/></default>\n<worldbody><geom name="ground" type="plane" size="22 14 .1" rgba=".42 .44 .43 1"/>\n{''.join(gates)}\n<geom name="platform" type="box" pos="{c.platform_x} {c.platform_y} .25" size=".75 .75 .25" rgba=".16 .22 .25 1"/>\n<camera name="overview" pos="22 -21 15" xyaxes="{camera_axes((22, -21, 15), (10, 0, 1.3))}" fovy="46"/>\n<camera name="side" pos="10 -19 6" xyaxes="{camera_axes((10, -19, 6), (10, 0, 2))}" fovy="55"/>\n<body name="drone" pos="{sx} {sy} {sz}" quat="{quat}"><freejoint name="drone_free"/><inertial pos="0 0 0" mass="{c.body_mass}" diaginertia=".09 .09 .16"/>\n<geom name="fuselage" type="ellipsoid" size=".20 .14 .09" rgba=".84 .32 .09 1"/>\n{''.join(rotors)}\n<geom name="skid_left" type="capsule" fromto="-.18 .15 -.16 .18 .15 -.16" size=".018" rgba=".13 .15 .18 1"/><geom name="skid_right" type="capsule" fromto="-.18 -.15 -.16 .18 -.15 -.16" size=".018" rgba=".13 .15 .18 1"/>\n<geom name="hook" type="sphere" pos="0 0 -.18" size=".028" rgba=".8 .7 .2 1"/><site name="hook" pos="0 0 -.18" size=".015"/>\n<camera name="forward" pos=".21 0 -.02" xyaxes="0 -1 0 0 0 1" fovy="72"/>\n<camera name="downward" pos=".12 0 -.19" xyaxes="0 -1 0 1 0 0" fovy="85"/>\n<camera name="follow" pos="-3 -5 2.8" xyaxes="{camera_axes((-3, -5, 2.8), (1, 0, -0.7))}" fovy="60"/>\n</body>\n<body name="load" pos="{sx} {sy} {zload}" quat="{quat}"><freejoint name="load_free"/><inertial pos="0 0 0" mass="{c.mass}" diaginertia="{c.mass * 0.015} {c.mass * 0.015} {c.mass * 0.015}"/><geom name="cargo" type="box" size=".15 .15 .15" rgba=".78 .52 .20 1"/><site name="cargo_hook" pos="0 0 .15" size=".01"/></body>\n<body name="rope_top" mocap="true" pos="{sx} {sy} {sz - 0.18}"/><body name="rope_end" mocap="true" pos="{sx} {sy} {zload + 0.15}"/>\n</worldbody><tendon><spatial name="cable" limited="true" range="0 {c.length}" width=".005" solreflimit=".008 1" solimplimit=".99 .999 .0001"><site site="hook"/><site site="cargo_hook"/></spatial></tendon>\n<actuator>{''.join(act)}</actuator>\n<sensor><framequat name="attitude" objtype="body" objname="drone"/><gyro name="gyro" site="hook"/><accelerometer name="accelerometer" site="hook"/></sensor>\n</mujoco>'


def xml(c):
    root = ET.fromstring(_vehicle_xml(c))
    root.set("model", "d94-variable-aperture-v3")
    world = root.find("worldbody")
    for geom in list(world.findall("geom")):
        if geom.get("name", "").startswith("gate"):
            world.remove(geom)
    for i, (x, y, width, height, bottom) in enumerate(
        zip(c.gate_x, c.gate_y, c.gate_width, c.gate_height, c.gate_bottom)
    ):
        top = bottom + height
        zmid = (0.3 + top + 0.12) / 2
        zhalf = (top + 0.12 - 0.3) / 2
        parts = [
            ("left", (x, y - width / 2 - 0.06, zmid), (0.06, 0.06, zhalf)),
            ("right", (x, y + width / 2 + 0.06, zmid), (0.06, 0.06, zhalf)),
            ("top", (x, y, top + 0.06), (0.06, width / 2 + 0.12, 0.06)),
            ("bottom", (x, y, bottom - 0.06), (0.06, width / 2 + 0.12, 0.06)),
            ("foot_left", (x, y - width / 2 - 0.06, 0.15), (0.35, 0.16, 0.15)),
            ("foot_right", (x, y + width / 2 + 0.06, 0.15), (0.35, 0.16, 0.15)),
        ]
        for tag, pos, size in parts:
            ET.SubElement(
                world,
                "geom",
                name=f"gate{i}_{tag}",
                type="box",
                pos=" ".join(map(str, pos)),
                size=" ".join(map(str, size)),
                rgba=".09 .35 .39 1",
            )
    return ET.tostring(root, encoding="unicode")


class World:

    def __init__(self, c=Config()):
        self.c = c
        self.model = mj.MjModel.from_xml_string(xml(c))
        self.data = mj.MjData(self.model)
        self.drone = self.model.body("drone").id
        self.load = self.model.body("load").id
        self.hook = self.model.site("hook").id
        self.load_hook = self.model.site("cargo_hook").id
        self.reset()

    def reset(self):
        mj.mj_resetData(self.model, self.data)
        self.model.tendon_limited[0] = 1
        self.released = False
        self.release_time = None
        self.rpm = np.full(
            4,
            np.sqrt(
                (self.c.body_mass + self.c.mass) * 9.81 / 4 / self.c.thrust_coefficient
            )
            * 60
            / (2 * np.pi),
        )
        self.tick = 0
        mj.mj_forward(self.model, self.data)
        if self.c.settle_seconds:
            from .initialization import Controller

            controller = Controller(self, yaw=self.c.start_yaw)
            for _ in range(round(self.c.settle_seconds / self.c.control_dt)):
                self.step(controller.command(self.c.start_position))
            self.data.time = 0.0
            self.tick = 0
            mj.mj_forward(self.model, self.data)
        self.rope_pose()

    def rope_pose(self):
        d = self.data
        d.mocap_pos[0] = d.site_xpos[self.hook]
        d.mocap_pos[1] = (
            d.site_xpos[self.load_hook]
            if not self.released
            else d.site_xpos[self.hook] + [0, 0, -self.c.length]
        )

    def release_hook(self):
        if not self.released:
            self.model.tendon_limited[0] = 0
            self.released = True
            self.release_time = float(self.data.time)

    def step(self, rpm, release=False, observer=None):
        a = np.asarray(rpm, dtype=float)
        if a.shape != (4,) or not np.isfinite(a).all():
            raise ValueError("Four finite RPM targets required")
        if type(release) is not bool:
            raise ValueError("release must be boolean")
        if release:
            self.release_hook()
        target = np.clip(a, 0, self.c.max_rpm)
        for _ in range(round(self.c.control_dt / self.c.dt)):
            self.rpm += (target - self.rpm) * -np.expm1(-self.c.dt / self.c.motor_tau)
            self.data.ctrl[:] = (
                self.c.thrust_coefficient * (self.rpm * 2 * np.pi / 60) ** 2
            )
            self.data.xfrc_applied[:] = 0
            for b, adr, drag in [(self.drone, 0, 0.06), (self.load, 6, 0.045)]:
                v = self.data.qvel[adr : adr + 3] - np.asarray(self.c.wind)
                self.data.xfrc_applied[b, :3] = -drag * np.linalg.norm(v) * v
            mj.mj_step(self.model, self.data)
            mj.mj_forward(self.model, self.data)
            if observer:
                observer(self)
        self.rope_pose()
        self.tick += 1

    def tension(self):
        d = self.data
        ids = (d.efc_type == int(mj.mjtConstraint.mjCNSTR_LIMIT_TENDON)) & (
            d.efc_id == 0
        )
        return (
            float(np.maximum(d.efc_force[ids], 0).sum()) if not self.released else 0.0
        )

    def observation(self):
        d = self.data
        t = float(d.time)
        return dict(
            time=t,
            imu=dict(
                quaternion=d.sensordata[:4].tolist(),
                gyro=d.sensordata[4:7].tolist(),
                specific_force=d.sensordata[7:10].tolist(),
            ),
            barometric_altitude=float(d.qpos[2]),
            odometry=(
                d.qpos[:3]
                + np.asarray(self.c.odometry_bias)
                + t * np.asarray(self.c.odometry_drift)
            ).tolist(),
            cable_tension=self.tension(),
            motor_rpm=self.rpm.tolist(),
            battery_voltage=22.2,
            hook_released=self.released,
        )
