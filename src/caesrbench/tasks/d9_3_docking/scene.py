"""Finite pulsed thrusters, free station/vehicle and physical radial capture jaws.

All dimensions are an explicit synthetic engineering model, not flight hardware.
X points out of the station ports; the vehicle nose faces its local -X.
No pose corrections, welds, magnetic forces, external damping or docking autopilot.
"""

from dataclasses import dataclass, asdict
import math
import json
import numpy as np
import mujoco
from scipy.spatial.transform import Rotation

DT = 0.002
CONTROL_DT = 0.1
THRUST = 20.0
MIN_PULSE = 0.01
MASS = 250.0
INERTIA = np.array([70.0, 85.0, 85.0])
PORT_X = 2.3
PORT_Y = {"A": 1.45, "B": -1.45}
NOSE_X = -1.05
# Opposed directions at two opposite lever arms per axis: nonnegative authority
# in all six wrench directions with exactly 12 unidirectional jets.
THRUSTERS = []
for axis in range(3):
    arm_axis = (axis + 1) % 3
    for arm_sign in (-1, 1):
        for direction in (-1, 1):
            r = np.zeros(3)
            r[arm_axis] = arm_sign * 0.65
            f = np.zeros(3)
            f[axis] = direction
            THRUSTERS.append((r, f))
WRENCH = THRUST * np.array([np.r_[f, np.cross(r, f)] for r, f in THRUSTERS]).T


@dataclass(frozen=True)
class Case:
    name: str = "development_01"
    target: str = "A"
    distance: float = 8.0  # initial nose distance from station port plane
    lateral: float = 1.2
    vertical: float = 0.3
    rotation: float = 0.002  # rad/s around station principal Z axis
    yaw: float = 0.05
    approach_velocity: float = 0.0
    obstacle: bool = False  # Legacy manifest field; obstacle geometry removed.
    obstacle_y: float = 2.2
    duration: float = 240.0


def _v(x):
    return " ".join(f"{float(v):.9g}" for v in x)


def ring(name, x, radius, thickness, halfwidth, rgba, count=32):
    """Boxes form an actual hollow ring; x is axial, yz is the ring plane."""
    parts = []
    for i in range(count):
        a = 2 * math.pi * i / count
        # Local geom y axis radial, z tangential. Small overlap avoids seams.
        parts.append(
            f'<geom name="{name}_{i}" type="box" pos="{_v([x,radius*math.cos(a),radius*math.sin(a)])}" size="{thickness} {halfwidth} {radius*math.tan(math.pi/count)*1.03}" quat="{_v([math.cos(a/2),math.sin(a/2),0,0])}" rgba="{rgba}"/>'
        )
    return "".join(parts)


def scene_xml(case=Case()):
    parts = [
        '<mujoco model="D9.3 orbital service docking dev-v1">',
        '<compiler angle="radian" inertiafromgeom="false"/>',
        f'<option timestep="{DT}" gravity="0 0 0" integrator="implicitfast" iterations="60" tolerance="1e-9"/>',
        '<size nconmax="2000" njmax="6000"/>',
        '<default><joint damping="0" armature="0"/><geom friction=".35 .003 .0001" condim="3" solref=".004 1" solimp=".95 .99 .001" margin="0" density="0"/></default>',
        '<visual><global offwidth="1280" offheight="960"/><map znear=".05" zfar="150"/></visual>',
        '<worldbody><light pos="10 -10 15" dir="-1 1 -1" diffuse="1 1 1" directional="true"/>',
        '<camera name="review" pos="14 -19 13" xyaxes=".82 .57 0 -.25 .36 .9" fovy="48"/>',
        '<camera name="mechanism" pos="4.5 3.8 2.4" xyaxes="-.7 .7 0 -.4 -.4 .82" fovy="38"/>',
        '<body name="station"><freejoint name="station_free"/><inertial pos="0 0 0" mass="12000" diaginertia="45000 60000 70000"/>',
        '<geom name="habitat" type="cylinder" size="1 1.6" quat=".70710678 0 .70710678 0" rgba=".67 .73 .76 1"/>',
        '<geom name="node" type="box" pos="1.25 0 0" size=".45 1.8 .65" rgba=".77 .8 .82 1"/>',
        '<geom name="truss" type="box" pos="-1.4 0 0" size=".18 4.8 .18" rgba=".32 .37 .4 1"/>',
    ]
    for side in (-1, 1):
        parts.append(
            f'<geom name="solar_{side}" type="box" pos="-1.4 {side*3.6} 0" size="1.4 1.7 .035" rgba=".018 .075 .23 1"/>'
        )
    for port, y in PORT_Y.items():
        parts.append(
            f'<geom name="marker_plate_{port}" type="box" pos="2.28 {y} .80" size=".02 .36 .16" rgba=".03 .05 .07 1"/>'
        )
        parts.append(f'<body name="mount_{port}" pos="{PORT_X} {y} 0">')
        parts.append(ring("tunnel_" + port, -0.4, 0.46, 0.4, 0.10, ".43 .47 .50 1"))
        parts.append(
            f'<body name="capture_{port}"><joint name="compliance_{port}" type="slide" axis="1 0 0" range="-.025 .025" stiffness="20000" springref="0" damping="450"/><inertial pos="0 0 0" mass="12" diaginertia="1.5 .8 .8"/>'
        )
        parts.append(ring("seat_" + port, 0, 0.41, 0.02, 0.095, ".78 .80 .84 1"))
        # Guide petals outside the capture flange; wider opening at the front.
        for i in range(3):
            a = i * 2 * math.pi / 3
            radial = np.array([0, math.cos(a), math.sin(a)])
            # Capsule ramps provide real oblique guiding contact.
            start = np.array([0.035, 0, 0]) + radial * 0.485
            end = np.array([0.38, 0, 0]) + radial * 0.62
            parts.append(
                f'<geom name="guide_{port}_{i}" type="capsule" fromto="{_v(start)} {_v(end)}" size=".035" rgba=".72 .58 .22 1"/>'
            )
            parts.append(
                f'<body name="jaw_{port}_{i}" pos="{_v(np.array([.105,0,0])+radial*.53)}" quat="{_v([math.cos(a/2),math.sin(a/2),0,0])}"><joint name="jaw_{port}_{i}" type="slide" axis="0 -1 0" range="0 .12" damping="20"/><inertial pos="0 0 0" mass=".6" diaginertia=".003 .003 .003"/><geom name="jaw_{port}_{i}" type="box" size=".025 .07 .085" rgba=".95 .45 .08 1"/></body>'
            )
            # Small pad touch sites coincide with seating face, no hidden pose sensor.
            pos = np.array([0.021, 0, 0]) + radial * 0.405
            parts.append(
                f'<site name="pad_{port}_{i}" type="sphere" pos="{_v(pos)}" size=".035" rgba="0 0 0 0"/>'
            )
        parts.append(
            f'<site name="port_{port}" pos=".045 0 0" size=".01" rgba="0 0 0 0"/></body></body>'
        )
    parts.append("</body>")
    x = PORT_X + case.distance - NOSE_X
    y = PORT_Y[case.target] + case.lateral
    q = np.roll(Rotation.from_euler("z", case.yaw).as_quat(), 1)
    parts.append(
        f'<body name="vehicle" pos="{_v([x,y,case.vertical])}" quat="{_v(q)}"><freejoint name="vehicle_free"/><inertial pos="0 0 0" mass="{MASS}" diaginertia="{_v(INERTIA)}"/>'
    )
    parts.append(
        '<geom name="vehicle_bus" type="box" size=".65 .55 .55" rgba=".65 .49 .17 1"/>'
    )
    parts.append(
        '<geom name="vehicle_neck" type="cylinder" pos="-.8 0 0" quat=".70710678 0 .70710678 0" size=".30 .16" rgba=".4 .45 .5 1"/>'
    )
    parts.append(ring("flange", NOSE_X, 0.385, 0.025, 0.045, ".82 .84 .87 1"))
    # Short hollow neck joins the docking ring to the hull without filling the ring.
    parts.append(ring("collar", -0.94, 0.335, 0.09, 0.025, ".48 .53 .57 1"))
    for i, (r, f) in enumerate(THRUSTERS):
        parts.append(f'<site name="jet_{i}" pos="{_v(r)}" size=".025" rgba="0 0 0 0"/>')
        parts.append(
            f'<geom name="thruster_{i}" type="capsule" fromto="{_v(r)} {_v(r-f*.15)}" size=".04" rgba=".18 .2 .23 1"/>'
        )
    parts.append(f'<site name="nose" pos="{NOSE_X} 0 0" size=".01" rgba="0 0 0 0"/>')
    # Camera local -Z points along body -X; local +Y points along body +Z.
    for name, y in [("left", 0.22), ("right", -0.22)]:
        parts.append(
            f'<geom name="camera_housing_{name}" type="box" pos="-.69 {y} .63" size=".05 .07 .08" rgba=".05 .07 .09 1"/>'
        )
        parts.append(
            f'<camera name="{name}" pos="-.75 {y} .68" xyaxes="0 1 0 0 0 1" fovy="60"/>'
        )
    parts.append(
        '<site name="imu" pos="0 0 0" size=".01" rgba="0 0 0 0"/></body></worldbody><actuator>'
    )
    for port in PORT_Y:
        for i in range(3):
            parts.append(
                f'<position name="jaw_{port}_{i}" joint="jaw_{port}_{i}" kp="1800" ctrlrange="0 .12" forcerange="-40 40"/>'
            )
    parts.append(
        '</actuator><sensor><gyro name="gyro" site="imu"/><accelerometer name="accel" site="imu"/>'
    )
    for port in PORT_Y:
        for i in range(3):
            parts.append(f'<touch name="touch_{port}_{i}" site="pad_{port}_{i}"/>')
    parts.append("</sensor></mujoco>")
    return "".join(parts)


class World:
    def __init__(self, case=Case()):
        self.case = case
        self.xml = scene_xml(case)
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self.vehicle = self.m.body("vehicle").id
        self.station = self.m.body("station").id
        self.vq = self.m.joint("vehicle_free").qposadr[0]
        self.vv = self.m.joint("vehicle_free").dofadr[0]
        self.sv = self.m.joint("station_free").dofadr[0]
        self.d.qvel[self.sv + 5] = case.rotation
        self.d.qvel[self.vv] = case.approach_velocity
        self.fuel = 1.5
        self.ticks = 0
        self.stable = 0.0
        self.max_penetration = 0.0
        self.last_pulses = np.zeros(12)
        self.capture_contact = False
        self.ever_contact = False
        mujoco.mj_forward(self.m, self.d)
        self.initial = self.snapshot()

    def snapshot(self):
        size = mujoco.mj_stateSize(self.m, mujoco.mjtState.mjSTATE_INTEGRATION)
        state = np.empty(size)
        mujoco.mj_getState(self.m, self.d, state, mujoco.mjtState.mjSTATE_INTEGRATION)
        return dict(
            state=state.copy(),
            fuel=self.fuel,
            ticks=self.ticks,
            stable=self.stable,
            max_penetration=self.max_penetration,
            last_pulses=self.last_pulses.copy(),
            capture_contact=self.capture_contact,
            ever_contact=self.ever_contact,
        )

    def restore(self, snapshot):
        mujoco.mj_setState(
            self.m, self.d, snapshot["state"], mujoco.mjtState.mjSTATE_INTEGRATION
        )
        for k in (
            "fuel",
            "ticks",
            "stable",
            "max_penetration",
            "capture_contact",
            "ever_contact",
        ):
            setattr(self, k, snapshot[k])
        self.last_pulses = snapshot["last_pulses"].copy()
        mujoco.mj_forward(self.m, self.d)

    def reset(self):
        self.restore(self.initial)

    def relative(self, port=None):
        port = port or self.case.target
        s = self.m.site("port_" + port).id
        n = self.m.site("nose").id
        R = self.d.xmat[self.station].reshape(3, 3)
        p = R.T @ (self.d.site_xpos[n] - self.d.site_xpos[s])
        angle = Rotation.from_matrix(
            R.T @ self.d.xmat[self.vehicle].reshape(3, 3)
        ).magnitude()
        a = np.empty(6)
        b = np.empty(6)
        mujoco.mj_objectVelocity(self.m, self.d, mujoco.mjtObj.mjOBJ_SITE, n, a, 0)
        mujoco.mj_objectVelocity(self.m, self.d, mujoco.mjtObj.mjOBJ_SITE, s, b, 0)
        return (
            p,
            float(angle),
            float(np.linalg.norm(a[3:] - b[3:])),
            float(np.linalg.norm(a[:3] - b[:3])),
        )

    def jaws(self, port=None):
        port = port or self.case.target
        return np.array(
            [self.d.qpos[self.m.joint(f"jaw_{port}_{i}").qposadr[0]] for i in range(3)]
        )

    def predicates(self):
        p, a, v, w = self.relative()
        aligned = bool(
            abs(p[0]) < 0.16 and np.linalg.norm(p[1:]) < 0.07 and a < math.radians(7)
        )
        captured = bool(
            aligned
            and self.ever_contact
            and abs(p[0]) < 0.045
            and np.linalg.norm(p[1:]) < 0.04
            and v < 0.08
            and np.min(self.jaws()) > 0.055
        )
        locked = bool(
            captured and np.min(self.jaws()) > 0.088 and v < 0.025 and w < 0.015
        )
        return aligned, captured, locked

    def step(self, pulses, lock=False, callback=None):
        u = np.asarray(pulses, dtype=float)
        # Validate before any mutation; explicit quantization, no silent clipping.
        if (
            u.shape != (12,)
            or not np.isfinite(u).all()
            or np.any(u < 0)
            or np.any(u > CONTROL_DT + 1e-9)
        ):
            raise ValueError("12 finite pulse durations in [0, 0.1] seconds required")
        if np.any((u > 1e-9) & (u < MIN_PULSE - 1e-9)) or np.any(
            np.abs(u / DT - np.round(u / DT)) > 1e-7
        ):
            raise ValueError(
                "nonzero pulses >=0.01 seconds, quantized to 0.002 seconds"
            )
        if type(lock) is not bool:
            raise ValueError("lock must be a boolean")
        self.last_pulses = np.zeros(12)
        # Latches are armed by this one explicit command, both ports move identically.
        # No target identity or hidden pose enters this physical servo.
        self.d.ctrl[:] = 0.095 if lock else 0.0
        for sub in range(round(CONTROL_DT / DT)):
            active = (sub * DT + 1e-10 < u).astype(float)
            cost = active.sum() * THRUST * DT / (220 * 9.80665)
            if cost > self.fuel + 1e-15:
                active[:] = 0
                cost = 0.0
            self.fuel -= cost
            self.last_pulses += active * DT
            R = self.d.xmat[self.vehicle].reshape(3, 3)
            self.d.xfrc_applied[:] = 0
            wrench = WRENCH @ active
            self.d.xfrc_applied[self.vehicle, :3] = R @ wrench[:3]
            self.d.xfrc_applied[self.vehicle, 3:] = R @ wrench[3:]
            mujoco.mj_step(self.m, self.d)
            if not np.isfinite(self.d.qpos).all() or self.d.warning.number.any():
                raise RuntimeError(
                    "invalid physics run: nonfinite state or MuJoCo warning"
                )
            self.capture_contact = False
            for c in self.d.contact:
                self.max_penetration = max(self.max_penetration, -float(c.dist))
                names = [self.m.geom(c.geom1).name, self.m.geom(c.geom2).name]
                if (
                    c.dist <= 0.0005
                    and any(n.startswith("flange_") for n in names)
                    and any(
                        n.startswith(
                            (
                                "seat_" + self.case.target + "_",
                                "jaw_" + self.case.target + "_",
                            )
                        )
                        for n in names
                    )
                ):
                    self.capture_contact = True
            self.ever_contact |= self.capture_contact
            mujoco.mj_kinematics(self.m, self.d)
            mujoco.mj_comPos(self.m, self.d)
            mujoco.mj_comVel(self.m, self.d)
            self.stable = self.stable + DT if self.predicates()[2] else 0.0
            if callback:
                callback(self)
        self.ticks += 1
        mujoco.mj_forward(self.m, self.d)
        return self.report()

    def observe(self):
        # Only own inertial attitude/rates, accelerometer and local mechanism data.
        q = self.d.xquat[self.vehicle].copy()
        return dict(
            time=float(self.d.time),
            star_tracker_wxyz=q.tolist(),
            gyro=self.d.sensor("gyro").data.tolist(),
            accelerometer=self.d.sensor("accel").data.tolist(),
            fuel_kg=float(self.fuel),
            last_pulses_s=self.last_pulses.tolist(),
            lock_command=bool(self.d.ctrl[0] > 0.06),
            # Vehicle-mounted contact summary, not remote station jaw encoders.
            contact=bool(
                any(
                    c.dist <= 0.0005
                    and any(
                        self.m.geom(g).name.startswith("flange_")
                        for g in (c.geom1, c.geom2)
                    )
                    for c in self.d.contact
                )
            ),
        )

    def report(self):
        p, a, v, w = self.relative()
        pred = self.predicates()
        return dict(
            time_s=float(self.d.time),
            ticks=self.ticks,
            relative_position_m=p.tolist(),
            angle_deg=math.degrees(a),
            relative_speed_m_s=v,
            relative_omega_rad_s=w,
            jaws_m=self.jaws().tolist(),
            aligned=pred[0],
            captured=pred[1],
            locked=pred[2],
            stable_s=self.stable,
            success=bool(self.stable >= 2.0),
            fuel_kg=float(self.fuel),
            max_penetration_m=self.max_penetration,
        )

    def manifest(self):
        return dict(
            version="dev-v1",
            status="engineering prototype, not admitted",
            case=asdict(self.case),
            mujoco=mujoco.__version__,
            physics_dt=DT,
            control_dt=CONTROL_DT,
            thrusters=[
                dict(id=i, position_m=r.tolist(), direction=f.tolist(), thrust_N=THRUST)
                for i, (r, f) in enumerate(THRUSTERS)
            ],
            mass_kg=MASS,
            inertia_kg_m2=INERTIA.tolist(),
            fuel_kg=1.5,
            fuel_model="constant mass, Isp 220 s bookkeeping",
            minimum_pulse_s=MIN_PULSE,
            pulse_quantum_s=DT,
            pulse_timing="all commanded pulses start at start of tick",
            lock="explicit bool driving all six finite-force station jaws; no pose trigger",
            capture="physical seat, axial spring, guide petals, radial locking jaws; no welds",
        )
