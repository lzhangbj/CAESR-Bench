"""Finite-actuation G1 development scene; physics never writes pose after reset."""

from dataclasses import dataclass, asdict
from pathlib import Path
import hashlib, json
import xml.etree.ElementTree as ET
import numpy as np
import mujoco as mj
from .locomotion import DEFAULT, KP, KD, POLICY_DT, OwnState

ROOT = Path(__file__).resolve().parents[4]
ASSETS = Path(__file__).with_name("assets") / "robot"
DT = 0.002


@dataclass(frozen=True)
class SceneSpec:
    layout: str = "empty"
    load: bool = False
    mass: float = 2.0
    half_size: tuple = (0.125, 0.275, 0.10)
    box_position: tuple = (0.28, 0, 0.91)
    door_width: float = 0.78
    door_x: float = 1.05
    turn_sign: int = 1
    goal_y: float = 2.65
    corridor_end: float = 3.2
    boundary_markers: bool = True


def camera(world, name, pos, target, fovy=55):
    z = np.array(pos, dtype=float) - target
    z /= np.linalg.norm(z)
    x = np.cross([0, 0, 1], z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    ET.SubElement(
        world,
        "camera",
        name=name,
        pos=" ".join(map(str, pos)),
        xyaxes=" ".join(map(str, np.r_[x, y])),
        fovy=str(fovy),
    )


def make_xml(spec=SceneSpec()):
    if (
        spec.turn_sign not in (-1, 1)
        or spec.corridor_end < spec.goal_y + 0.45
        or not 0.65 <= spec.door_width <= 1.2
    ):
        raise ValueError("Invalid passage geometry")
    manifest = json.loads((ASSETS / "manifest.json").read_text())
    if manifest["revision"] != "f3b6013629c7b94f8ee93fd977b161fa8350f9bc":
        raise ValueError("Robot version mismatch")
    for name, digest in manifest["files"].items():
        if hashlib.sha256((ASSETS / name).read_bytes()).hexdigest() != digest:
            raise ValueError("Robot asset hash mismatch: " + name)
    root = ET.parse(ASSETS / "g1_with_hands.xml").getroot()
    root.set("model", "d92-g1-load-passage-v4")
    root.find("compiler").set("meshdir", str(ASSETS / "assets"))
    root.find("option").set("timestep", str(DT))
    root.find("option").set("cone", "elliptic")
    root.find("option").set("impratio", "10")
    root.remove(root.find("keyframe"))
    for sensor in root.find("sensor"):
        sensor.attrib.pop("noise", None)
    world = root.find("worldbody")
    for i, g in enumerate(world.iter("geom")):
        if "name" not in g.attrib:
            g.set("name", f"robot_geom_{i:03}")
    ET.SubElement(
        world,
        "geom",
        name="ground",
        type="plane",
        size="8 8 .05",
        rgba=".22 .27 .29 1",
        friction=".6 .005 .0001",
    )
    # Preserve upper-body servos and original joint effort limits. Leg PD gains
    # match the source checkpoint, expressed as bounded position actuators.
    for i, a in enumerate(list(root.find("actuator"))[:12]):
        a.set("kp", str(KP[i]))
        a.set("kv", str(KD[i]))
        a.set("dampratio", "0")
    torso = world.find(".//body[@name='torso_link']")
    for side, y in [("left", 0.032), ("right", -0.032)]:
        ET.SubElement(
            torso,
            "camera",
            name="head_" + side,
            pos=f".065 {y} .39",
            xyaxes="0 -1 0 .173648 0 .984808",
            fovy="75",
        )
        wrist = world.find(f".//body[@name='{side}_wrist_yaw_link']")
        ET.SubElement(
            wrist,
            "camera",
            name="wrist_" + side,
            pos=".025 0 .065",
            xyaxes="0 -1 0 .70710678 0 .70710678",
            fovy="85",
        )
        ET.SubElement(
            wrist,
            "site",
            name=side + "_wrist_ft",
            pos="0 0 0",
            size=".002",
            rgba="0 0 0 0",
        )
        ET.SubElement(
            root.find("sensor"),
            "force",
            name=side + "_wrist_force",
            site=side + "_wrist_ft",
        )
        ET.SubElement(
            root.find("sensor"),
            "torque",
            name=side + "_wrist_torque",
            site=side + "_wrist_ft",
        )
    if spec.load:
        body = ET.SubElement(
            world, "body", name="load_box", pos=" ".join(map(str, spec.box_position))
        )
        ET.SubElement(body, "freejoint", name="load_free")
        ET.SubElement(
            body,
            "geom",
            name="load_surface",
            type="box",
            size=" ".join(map(str, spec.half_size)),
            mass=str(spec.mass),
            rgba=".91 .48 .12 1",
            friction=".8 .005 .0001",
            condim="4",
        )

    def box(name, pos, size, color=".42 .52 .54 1", collision=True):
        pos = (pos[0], pos[1] * spec.turn_sign, pos[2])
        return ET.SubElement(
            world,
            "geom",
            name=name,
            type="box",
            pos=" ".join(map(str, pos)),
            size=" ".join(map(str, size)),
            rgba=color,
            contype=str(int(collision)),
            conaffinity=str(int(collision)),
        )

    if spec.layout == "corridor":
        # L-shaped free space: x=-.8..3.1,y=-.6...6, then x=1.9..3.1,y=.6..3.2.
        box("south_wall", (1.1, -0.68, 0.9), (2, 0.08, 0.9))
        box("north_wall", (0.51, 0.68, 0.9), (1.31, 0.08, 0.9))
        box(
            "east_wall",
            (3.18, (spec.corridor_end - 0.6) / 2, 0.9),
            (0.08, (spec.corridor_end + 0.8) / 2, 0.9),
        )
        box(
            "inner_corner",
            (1.82, (spec.corridor_end + 0.78) / 2, 0.9),
            (0.08, (spec.corridor_end - 0.42) / 2, 0.9),
        )
        half = (1.2 - spec.door_width) / 4
        for sign, label in [(-1, "south"), (1, "north")]:
            box(
                "door_" + label,
                (spec.door_x, sign * (spec.door_width / 2 + half), 0.95),
                (0.10, half, 0.95),
                ".28 .38 .42 1",
            )
        box(
            "goal_marker",
            (2.5, spec.goal_y, 0.003),
            (0.5, 0.45, 0.003),
            ".21 .68 .55 1",
            False,
        )
        if spec.boundary_markers:
            # Paint only: no new collision, support, map sensor or route hint.
            # Stripe centre lines coincide with the nominal evaluator polygon.
            polygon = [
                (-0.8, -0.6),
                (3.1, -0.6),
                (3.1, spec.corridor_end),
                (1.9, spec.corridor_end),
                (1.9, 0.6),
                (-0.8, 0.6),
            ]
            for i, (start, end) in enumerate(zip(polygon, polygon[1:] + polygon[:1])):
                x, y = (np.array(start) + end) / 2
                dx, dy = np.abs(np.array(end) - start) / 2
                box(
                    f"boundary_marker_{i}",
                    (x, y, 0.007),
                    (max(dx, 0.025), max(dy, 0.025), 0.001),
                    ".85 .08 .04 1",
                    False,
                )
            for i, (x, y, sx, sy) in enumerate(
                [
                    (2.0, spec.goal_y, 0.012, 0.45),
                    (3.0, spec.goal_y, 0.012, 0.45),
                    (2.5, spec.goal_y - 0.45, 0.5, 0.012),
                    (2.5, spec.goal_y + 0.45, 0.5, 0.012),
                ]
            ):
                box(
                    f"goal_outline_{i}",
                    (x, y, 0.007),
                    (sx, sy, 0.001),
                    ".95 .95 .95 1",
                    False,
                )
    elif spec.layout != "empty":
        raise ValueError("Unknown layout")
    camera(world, "review", (-0.65, -0.50, 1.5), np.array([0.2, 0, 0.85]), 62)
    camera(
        world,
        "overview",
        (0.0, -spec.turn_sign * 2.4, 7.7),
        np.array([1.25, spec.turn_sign * (spec.corridor_end - 0.6) / 2, 0.2]),
        52,
    )
    camera(world, "side", (0, -4, 1.4), np.array([0.3, 0, 0.75]), 42)
    return ET.tostring(root, encoding="unicode")


class PassageWorld:
    def __init__(self, spec=SceneSpec()):
        if mj.__version__ != "3.3.2":
            raise RuntimeError("MuJoCo 3.3.2 required")
        self.spec = spec
        self.xml = make_xml(spec)
        self.model = mj.MjModel.from_xml_string(self.xml)
        self.data = mj.MjData(self.model)
        self.joints = self.model.actuator_trnid[:, 0].copy()
        self.qadr = self.model.jnt_qposadr[self.joints]
        self.vadr = self.model.jnt_dofadr[self.joints]
        self.names = [self.model.joint(int(j)).name for j in self.joints]
        self.limits = self.model.jnt_range[self.joints].copy()
        self.effort = self.model.jnt_actfrcrange[self.joints].copy()
        root = ET.parse(ASSETS / "g1_with_hands.xml").getroot()
        self.initial = np.array(
            list(map(float, root.find("keyframe/key").get("qpos").split()))
        )
        self.home = np.clip(
            self.initial[self.qadr], self.limits[:, 0], self.limits[:, 1]
        )
        self.home[:12] = DEFAULT
        self.initial[self.qadr] = self.home
        self.reset()

    def reset(self, robot_qpos=None, box_pose=None):
        mj.mj_resetData(self.model, self.data)
        self.data.qpos[: len(self.initial)] = (
            self.initial if robot_qpos is None else robot_qpos
        )
        if self.spec.load:
            a = self.model.joint("load_free").qposadr[0]
            self.data.qpos[a : a + 7] = (
                np.r_[self.spec.box_position, 1, 0, 0, 0]
                if box_pose is None
                else box_pose
            )
        mj.mj_forward(self.model, self.data)
        if robot_qpos is None:
            feet = [
                g
                for g in range(self.model.ngeom)
                if self.model.geom_type[g] == mj.mjtGeom.mjGEOM_SPHERE
                and self.model.geom_size[g, 0] == 0.005
            ]
            bottom = min(self.data.geom_xpos[g, 2] - 0.005 for g in feet)
            self.data.qpos[2] -= bottom - 0.001
        self.target = self.data.qpos[self.qadr].copy()
        self.data.ctrl[:] = self.target
        self.ticks = 0
        mj.mj_forward(self.model, self.data)

    def own_state(self):
        # Local sole loads choose stance feet; Jacobian uses only own-body
        # kinematics and measured joint/gyro rates. No base translation velocity.
        pressure = np.zeros(2)
        feet = [self.model.body(s + "_ankle_roll_link").id for s in ["left", "right"]]
        for i, c in enumerate(self.data.contact):
            f = np.zeros(6)
            mj.mj_contactForce(self.model, self.data, i, f)
            for g in c.geom:
                b = int(self.model.geom_bodyid[g])
                if b in feet:
                    pressure[feet.index(b)] += max(0.0, f[0])
        estimates = []
        for side in ["left", "right"]:
            jac = np.zeros((3, self.model.nv))
            mj.mj_jacSite(
                self.model, self.data, jac, None, self.model.site(side + "_foot").id
            )
            estimates.append(
                -jac[:, 3:6] @ self.data.qvel[3:6]
                - jac[:, self.vadr] @ self.data.qvel[self.vadr]
            )
        vel = (
            np.average(estimates, axis=0, weights=pressure)
            if pressure.sum() > 1
            else np.zeros(3)
        )
        rotation = self.data.xmat[self.model.body("pelvis").id].reshape(3, 3)
        return OwnState(
            self.data.qpos[self.qadr].copy(),
            self.data.qvel[self.vadr].copy(),
            self.data.qpos[3:7].copy(),
            self.data.qvel[3:6].copy(),
            rotation.T @ vel,
        )

    def step(self, legs, upper=None, *, on_substep=None):
        upper = self.home[12:] if upper is None else np.asarray(upper, dtype=float)
        legs = np.asarray(legs, dtype=float)
        if (
            legs.shape != (12,)
            or upper.shape != (31,)
            or not np.isfinite(np.r_[legs, upper]).all()
        ):
            raise ValueError("Invalid joint targets")
        if np.any(upper < self.limits[12:, 0]) or np.any(upper > self.limits[12:, 1]):
            raise ValueError("Upper target outside range")
        self.target[:12] = np.clip(legs, self.limits[:12, 0], self.limits[:12, 1])
        for _ in range(round(POLICY_DT / DT)):
            self.target[12:] += np.clip(upper - self.target[12:], -1.5 * DT, 1.5 * DT)
            self.data.ctrl[:] = self.target
            mj.mj_step(self.model, self.data)
            if not np.isfinite(self.data.qpos).all() or np.any(
                self.data.warning.number
            ):
                raise RuntimeError("Invalid numerical integration")
            if on_substep is not None and on_substep(self):
                break
        self.ticks += 1
        mj.mj_forward(self.model, self.data)

    def metadata(self):
        return dict(
            spec=asdict(self.spec),
            mujoco=mj.__version__,
            actuators=self.model.nu,
            robot_mass_kg=float(
                self.model.body_mass.sum() - (self.spec.mass if self.spec.load else 0)
            ),
            physics_dt=DT,
            control_dt=POLICY_DT,
        )

    def export_xml(self):
        # mj_saveLastXML uses process-global last parsed XML; own-body controller
        # models may have been parsed later. Export this scene's tree explicitly.
        root = ET.fromstring(self.xml)
        for i, a in enumerate(root.find("actuator")):
            a.set("kp", str(self.model.actuator_gainprm[i, 0]))
            a.set("kv", str(-self.model.actuator_biasprm[i, 2]))
            a.set("dampratio", "0")
        return ET.tostring(root, encoding="unicode")
