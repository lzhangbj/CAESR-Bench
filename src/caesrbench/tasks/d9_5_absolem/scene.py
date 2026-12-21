from dataclasses import dataclass, asdict
import math
import xml.etree.ElementTree as E
import numpy as np
import mujoco
from scipy.spatial.transform import Rotation
from shapely.geometry import Polygon
from shapely.ops import unary_union
from .robot import add_robot, fmt, FLIPPERS, FLIPPER_RATE, ASSETS

DT = 0.05
PHYSICS_DT = 0.0025


@dataclass
class Case:
    name: str = "dev_1"
    order: str = "ABC"
    riser: float = 0.1
    tread: float = 0.32
    count: int = 3
    last_tread: float = 0.32
    landing: float = 0.85
    width: float = 1.05
    turn_room: float = 1.05
    turn_width: float = 0.75
    turn: int = 1
    gap: float = 0.65
    gap_width: float = 0.57
    pit_depth: float = 0.5
    approach: float = 0.8
    recovery: float = 1.2
    gap_lane_width: float = 0.68

    def __post_init__(self):
        if not 0 < self.gap_lane_width <= self.width:
            raise ValueError(
                "gap_lane_width must be positive and no wider than the main corridor"
            )


def box(parent, name, center, half, rgba=".43 .44 .43 1", yaw=0, **kw):
    return E.SubElement(
        parent,
        "geom",
        name=name,
        type="box",
        pos=fmt(center),
        size=fmt(half),
        euler=fmt([0, 0, yaw]),
        rgba=rgba,
        **kw,
    )


def _robot_scene(visual=True):
    root = E.Element("mujoco", model="d95_absolem_dev_v1")
    E.SubElement(root, "compiler", angle="radian", autolimits="true")
    E.SubElement(
        root,
        "option",
        timestep=str(PHYSICS_DT),
        integrator="implicitfast",
        cone="elliptic",
        iterations="80",
        impratio="5",
    )
    defaults = E.SubElement(root, "default")
    E.SubElement(
        defaults,
        "geom",
        friction=".8 .003 .0001",
        solref=".012 1",
        solimp=".95 .99 .001",
        condim="3",
    )
    E.SubElement(root, "asset")
    world = E.SubElement(root, "worldbody")
    E.SubElement(root, "actuator")
    E.SubElement(root, "equality")
    E.SubElement(world, "light", pos="0 -3 8", dir="0 .3 -1", diffuse=".8 .8 .8")
    box(world, "flat_floor", [0, 0, -0.1], [10, 10, 0.1])
    layout = dict(route=[], zones=[], goal=[5, 0, 0], bounds=[-2, -2, 6, 2])
    robot = add_robot(root, start=(0.75, 0, 0.074), visual=visual)
    E.SubElement(
        world, "camera", name="review", pos="4 -5 6", xyaxes="1 0 0 0 .7 .7", fovy="55"
    )
    sensor = E.SubElement(root, "sensor")
    E.SubElement(sensor, "gyro", name="imu_gyro", site="imu")
    E.SubElement(sensor, "accelerometer", name="imu_acc", site="imu")
    return (E.tostring(root, encoding="unicode"), layout, robot)


def course(world, c):
    p = np.array([0.0, 0.0])
    heading = 0.0
    z = 0.0
    polys = []
    support = []
    voids = []
    route = []
    zones = []

    def rect(name, center, length, width, angle, level, load_bearing=True):
        R = Rotation.from_euler("z", angle).as_matrix()[:2, :2]
        vertices = (
            np.array(
                [
                    [-length / 2, -width / 2],
                    [length / 2, -width / 2],
                    [length / 2, width / 2],
                    [-length / 2, width / 2],
                ]
            )
            @ R.T
            + center
        )
        polys.append(Polygon(vertices))
        if load_bearing:
            box(
                world,
                name,
                [*center, level - 0.2],
                [length / 2, width / 2, 0.2],
                yaw=angle,
            )
            support.append(dict(name=name, polygon=vertices.tolist(), level=level))
        return vertices

    def straight(length, name, width=None):
        nonlocal p
        d = np.array([np.cos(heading), np.sin(heading)])
        mid = p + d * length / 2
        rect(name, mid, length, c.width if width is None else width, heading, z)
        p += d * length

    def point(label, position=None):
        v = p if position is None else position
        route.append(
            dict(x=float(v[0]), y=float(v[1]), z=z, heading=heading, zone=label)
        )

    straight(1.5, "start_floor")
    point("start", np.array([0.75, 0.0]))
    for k, kind in enumerate(c.order):
        start = p.copy()
        initial_z = z
        entry_heading = heading
        extra = {}
        if kind == "A":
            for j in range(c.count):
                z += c.riser
                straight(
                    c.last_tread if j == c.count - 1 else c.tread, f"stair_{k}_{j}"
                )
            straight(c.landing, f"landing_{k}")
            point("A_exit")
        elif kind == "B":
            straight(1.2, f"turn_entry_{k}", c.turn_width)
            d = np.array([np.cos(heading), np.sin(heading)])
            center = p + d * c.turn_room / 2
            rect(f"turn_floor_{k}", center, c.turn_room, c.turn_room, heading, z)
            point("B_pivot", center)
            heading += c.turn * np.pi / 2
            p = center + np.array([np.cos(heading), np.sin(heading)]) * c.turn_room / 2
            extra["center"] = center.tolist()
            extra["room"] = c.turn_room
            straight(0.65, f"turn_exit_{k}", c.turn_width)
            point("B_exit")
        elif kind == "C":
            lane_width = getattr(c, "gap_lane_width", c.width)
            straight(c.approach, f"near_bank_{k}", lane_width)
            near = p.copy()
            d = np.array([np.cos(heading), np.sin(heading)])
            vertices = rect(
                "void",
                p + d * c.gap_width / 2,
                c.gap_width,
                lane_width,
                heading,
                z,
                False,
            )
            box(
                world,
                f"pit_catch_{k}",
                [*p + d * c.gap_width / 2, z - c.pit_depth - 0.05],
                [c.gap_width / 2, lane_width / 2, 0.05],
                yaw=heading,
                rgba=".20 .23 .22 1",
            )
            p += d * c.gap_width
            far = p.copy()
            voids.append(
                dict(
                    polygon=vertices.tolist(),
                    level=z,
                    depth=c.pit_depth,
                    catch=f"pit_catch_{k}",
                )
            )
            extra.update(near=near.tolist(), far=far.tolist(), width=c.gap_width)
            straight(c.recovery, f"far_bank_{k}", lane_width)
            point("C_exit")
        else:
            raise ValueError(kind)
        zones.append(
            dict(
                kind=kind,
                start=start.tolist(),
                end=p.tolist(),
                heading=entry_heading,
                exit_heading=heading,
                level_before=initial_z,
                level_after=z,
                **extra,
            )
        )
        straight(
            c.gap,
            f"transition_{k}",
            c.turn_width if k + 1 < len(c.order) and c.order[k + 1] == "B" else c.width,
        )
    goal = p + np.array([np.cos(heading), np.sin(heading)]) * 0.9
    straight(1.8, "goal_floor")
    box(
        world,
        "goal_mark",
        [*goal, z + 0.003],
        [0.65, c.width / 2 - 0.08, 0.003],
        rgba=".15 .60 .38 1",
        yaw=heading,
        contype="0",
        conaffinity="0",
    )
    point("goal", goal)
    footprint = unary_union(
        [poly.buffer(1e-07, join_style=2) for poly in polys]
    ).buffer(-1e-07, join_style=2)
    if footprint.geom_type != "Polygon" or footprint.interiors:
        raise ValueError("Unexpected corridor topology")
    for j, (a, b) in enumerate(
        zip(list(footprint.exterior.coords)[:-1], list(footprint.exterior.coords)[1:])
    ):
        a = np.array(a)
        b = np.array(b)
        v = b - a
        mid = (a + b) / 2
        outward = (
            np.array([v[1], -v[0]])
            if footprint.exterior.is_ccw
            else np.array([-v[1], v[0]])
        )
        mid += 0.035 * outward / np.linalg.norm(outward)
        box(
            world,
            f"wall_{j}",
            [*mid, (z + 0.78 - 0.6) / 2],
            [np.linalg.norm(v) / 2, 0.035, (z + 0.78 + 0.6) / 2],
            rgba=".50 .53 .51 1",
            yaw=math.atan2(v[1], v[0]),
        )
    return dict(
        revision="absolem-v2-unfrozen",
        zones=zones,
        route=route,
        goal=[*goal, z],
        goal_heading=heading,
        footprint=list(footprint.exterior.coords),
        bounds=footprint.bounds,
        parameters=asdict(c),
        support_surfaces=support,
        voids=voids,
    )


def build(case=None, visual=True):
    xml, _, robot = _robot_scene(visual=visual)
    root = E.fromstring(xml)
    root.set("model", "d95_absolem_dev_v2")
    world = root.find("worldbody")
    world.remove(world.find("geom[@name='flat_floor']"))
    layout = course(world, case or Case())
    return (E.tostring(root, encoding="unicode"), layout, robot)


class World:

    def __init__(self, case=None, visual=True, physics_dt=None):
        self.case = case or Case()
        self.xml, self.layout, self.robot = build(self.case, visual)
        self.model = mujoco.MjModel.from_xml_string(self.xml)
        self.data = mujoco.MjData(self.model)
        if physics_dt is not None:
            if physics_dt <= 0 or abs(DT / physics_dt - round(DT / physics_dt)) > 1e-08:
                raise ValueError("Physics timestep must divide control timestep")
            self.model.opt.timestep = physics_dt
            effective = E.fromstring(self.xml)
            effective.find("option").set("timestep", str(physics_dt))
            self.xml = E.tostring(effective, encoding="unicode")
        self.layout["physics_dt_s"] = float(self.model.opt.timestep)
        self.fq = np.array([self.model.joint(n).qposadr[0] for n in FLIPPERS])
        self.fv = np.array([self.model.joint(n).dofadr[0] for n in FLIPPERS])
        self.fa = np.array([self.model.actuator(n).id for n in FLIPPERS])
        self.sign = np.array([self.robot["flipper_signs"][n] for n in FLIPPERS])
        self.ta = [self.model.actuator("track_" + s).id for s in ("left", "right")]
        self.tq = [
            self.model.joint(s + "_track_wheel0").qposadr[0] for s in ("left", "right")
        ]
        self.tv = [
            self.model.joint(s + "_track_wheel0").dofadr[0] for s in ("left", "right")
        ]
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.model, self.data)
        self.tick = 0
        self.terminated = False
        self.speeds = np.zeros(2)
        self.target = self.sign * 0.193732
        self.data.qpos[self.fq] = self.target
        self.data.ctrl[self.fa] = self.target
        mujoco.mj_forward(self.model, self.data)
        for _ in range(200):
            mujoco.mj_step(self.model, self.data)
        self.data.time = 0.0

    def step(self, speeds, angles):
        if self.terminated:
            raise RuntimeError("Episode terminated")
        v = np.asarray(speeds, dtype=float)
        a = np.asarray(angles, dtype=float)
        if v.shape != (2,) or a.shape != (4,) or (not np.all(np.isfinite(np.r_[v, a]))):
            raise ValueError("Invalid action")
        desired = self.sign * (a + 0.193732)
        self.target += np.clip(
            desired - self.target, -FLIPPER_RATE * DT, FLIPPER_RATE * DT
        )
        self.speeds += np.clip(np.clip(v, -0.4, 0.4) - self.speeds, -3 * DT, 3 * DT)
        self.data.ctrl[self.fa] = self.target
        self.data.ctrl[self.ta] = self.speeds / 0.089
        for _ in range(round(DT / self.model.opt.timestep)):
            mujoco.mj_step(self.model, self.data)
        self.tick += 1
        if max(abs(self.rpy()[:2])) > np.deg2rad(75):
            self.terminated = "rollover"
        for void in self.layout["voids"]:
            from shapely.geometry import Point

            if (
                Polygon(void["polygon"]).covers(Point(self.data.qpos[:2]))
                and self.data.qpos[2] < void["level"] - 0.15
            ):
                self.terminated = "fell_into_gap"

    def rpy(self):
        q = self.data.qpos[3:7]
        return Rotation.from_quat([*q[1:], q[0]]).as_euler("xyz")

    def flippers(self):
        return self.data.qpos[self.fq] * self.sign - 0.193732

    def report(self):
        return dict(
            tick=self.tick,
            time_s=self.tick * DT,
            position=self.data.qpos[:3].tolist(),
            rpy_deg=np.degrees(self.rpy()).tolist(),
            speed=float(np.linalg.norm(self.data.qvel[:2])),
            flippers=self.flippers().tolist(),
            torques=self.data.actuator_force[self.fa].tolist(),
            track_torques=self.data.actuator_force[self.ta].tolist(),
            terminated=self.terminated,
            warnings=self.data.warning.number.tolist(),
        )
