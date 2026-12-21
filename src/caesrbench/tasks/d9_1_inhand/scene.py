"""Pinned Allegro, finite servos and a free rounded cuboid. Maintainer-side physics."""

from dataclasses import dataclass, asdict
from pathlib import Path
import hashlib
import json
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from itertools import product

ASSETS = Path(__file__).with_name("assets")
PALM_POS = np.array([0.0, 0.0, 0.26])
# Upstream palm x is its outward normal, z points along the extended fingers.
PALM_QUAT = np.array([0.0, 2**-0.5, 0.0, 2**-0.5])
PALM_R = np.array([[0.0, 0.0, 1.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0]])
CONTROL_DT = 0.02
STATE_KIND = mujoco.mjtState.mjSTATE_INTEGRATION


@dataclass(frozen=True)
class Spec:
    dimensions: tuple = (0.05, 0.04, 0.03)
    mass: float = 0.08
    radius: float = 0.003
    friction: float = 0.7
    kp: float = 3.0
    kv: float = 0.08
    torque: float = 0.5
    slew: float = 1.0
    multiccd: bool = False
    contact_time: float = 0.008
    physics_dt: float = 0.0001
    compass_layout: bool = False
    south_camera: bool = False


def vec(a):
    return " ".join(format(float(x), ".12g") for x in a)


def quat_from_matrix(r):
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, np.asarray(r).ravel())
    return q


def camera(parent, name, eye, target, fovy=45):
    z = np.asarray(eye) - target
    z = z / np.linalg.norm(z)
    x = np.cross([0, 0, 1], z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return ET.SubElement(
        parent,
        "camera",
        name=name,
        pos=vec(eye),
        quat=vec(quat_from_matrix(np.column_stack((x, y, z)))),
        fovy=str(fovy),
    )


def rounded_mesh(spec):
    """Convex sampled rounded box, shared by visual and collision geometry."""
    from scipy.spatial import ConvexHull
    import trimesh

    half = np.array(spec.dimensions) / 2
    if not 0 < spec.radius < min(half):
        raise ValueError("Invalid rounding radius")
    points = []
    for theta in np.linspace(0, np.pi, 17):
        for phi in np.linspace(0, 2 * np.pi, 32, endpoint=False):
            u = np.array(
                [
                    np.sin(theta) * np.cos(phi),
                    np.sin(theta) * np.sin(phi),
                    np.cos(theta),
                ]
            )
            # Each octant has a different corner sphere; include flat-face boundaries.
            for sign in (
                [np.sign(u)]
                if np.all(abs(u) > 1e-10)
                else [
                    np.array(s)
                    for s in product((-1, 1), repeat=3)
                    if np.all(np.array(s) * u >= -1e-10)
                ]
            ):
                points.append(sign * (half - spec.radius) + spec.radius * u)
    vertices = np.unique(np.round(points, 12), axis=0)
    hull = ConvexHull(vertices)
    mesh = trimesh.Trimesh(vertices=vertices, faces=hull.simplices, process=True)
    trimesh.repair.fix_normals(mesh)
    mesh.density = spec.mass / mesh.volume
    return mesh


def build_xml(spec=Spec(), assets=ASSETS):
    from scipy.spatial.transform import Rotation

    root = ET.parse(assets / "wonik_allegro/right_hand.xml").getroot()
    root.set("model", "d91-allegro-fixed-palm-dev-v1")
    root.find("compiler").set(
        "meshdir", str((assets / "wonik_allegro/assets").resolve())
    )
    opt = root.find("option")
    opt.attrib.update(
        timestep=str(spec.physics_dt),
        gravity="0 0 -9.81",
        integrator="implicitfast",
        solver="Newton",
        iterations="100",
        cone="elliptic",
    )
    if spec.multiccd:
        ET.SubElement(opt, "flag", multiccd="enable")
    ET.SubElement(root, "size", njmax="3000", nconmax="500")
    ET.SubElement(root, "visual").append(
        ET.Element("global", offwidth="1280", offheight="960")
    )
    for geom in root.findall("./default//geom"):
        if geom.get("contype") != "0":
            geom.attrib.update(
                friction=vec((spec.friction, 0.002, 0.0001)),
                condim="4",
                solref=f"{spec.contact_time} 1",
                solimp=".95 .99 .001",
            )
    wb = root.find("worldbody")
    palm = wb.find("body")
    palm.set("pos", vec(PALM_POS))
    palm.set("quat", vec(PALM_QUAT))
    for i, g in enumerate(palm.iter("geom")):
        g.set("name", f"hand_geom_{i}")
    for name, offset in [
        ("ff_tip", 0.019),
        ("mf_tip", 0.019),
        ("rf_tip", 0.019),
        ("th_tip", 0.035),
    ]:
        ET.SubElement(
            palm.find(f".//body[@name='{name}']"),
            "site",
            name=name + "_center",
            pos=f"0 0 {offset}",
            size=".002",
            rgba="0 0 0 0",
        )
    for actuator in root.find("actuator"):
        actuator.attrib.update(
            kp=str(spec.kp),
            kv=str(spec.kv),
            forcelimited="true",
            forcerange=vec((-spec.torque, spec.torque)),
        )
    # Fixed mounting adapter bridges the stand and palm. World-body contact is
    # external support for scoring, never a hand contact.
    ET.SubElement(wb, "geom", name="palm_mount", type="box",
                  pos="-.047 0 .22775", size=".041 .045 .00275",
                  rgba=".24 .27 .29 1")
    # Visible stand behind the palm, entirely below the palm contact surface.
    ET.SubElement(
        wb,
        "geom",
        name="stand",
        type="box",
        pos="-.05 0 .115",
        size=".055 .08 .11",
        rgba=".12 .18 .22 1",
    )
    ET.SubElement(
        wb,
        "geom",
        name="tray",
        type="box",
        pos=".08 0 .015",
        size=".30 .25 .015",
        rgba=".32 .38 .40 1",
    )
    ET.SubElement(
        wb, "geom", name="floor", type="plane", size="2 2 .01", rgba=".09 .12 .15 1"
    )
    mesh = rounded_mesh(spec)
    ET.SubElement(
        root.find("asset"),
        "mesh",
        name="rounded_block",
        vertex=vec(mesh.vertices.ravel()),
        face=" ".join(str(int(v)) for v in mesh.faces.ravel()),
    )
    obj = ET.SubElement(
        wb,
        "body",
        name="object",
        pos=vec(PALM_POS + PALM_R @ np.array([0.055, 0, 0.065])),
    )
    ET.SubElement(obj, "freejoint", name="object_free")
    inertia = mesh.moment_inertia
    ET.SubElement(
        obj,
        "inertial",
        pos="0 0 0",
        mass=str(spec.mass),
        fullinertia=vec(
            [
                inertia[0, 0],
                inertia[1, 1],
                inertia[2, 2],
                inertia[0, 1],
                inertia[0, 2],
                inertia[1, 2],
            ]
        ),
    )
    ET.SubElement(
        obj,
        "geom",
        name="block",
        type="mesh",
        mesh="rounded_block",
        rgba=".91 .72 .25 1",
        friction=vec((spec.friction, 0.002, 0.0001)),
        condim="4",
        solref=f"{spec.contact_time} 1",
        solimp=".95 .99 .001",
    )
    # Flush noncollision face patches and asymmetric arrows. These move rigidly with the block.
    colors = [
        (0.91, 0.24, 0.18),
        (0.46, 0.13, 0.12),
        (0.16, 0.70, 0.44),
        (0.10, 0.34, 0.22),
        (0.19, 0.45, 0.94),
        (0.13, 0.22, 0.48),
    ]
    for axis in range(3):
        other = [i for i in range(3) if i != axis]
        for side in (-1, 1):
            center = np.zeros(3)
            center[axis] = side * (spec.dimensions[axis] / 2 + 0.00003)
            size = np.array(spec.dimensions) / 2 - spec.radius - 0.001
            size[axis] = 0.00003
            color = colors[2 * axis + (side < 0)]
            ET.SubElement(
                obj,
                "geom",
                name=f"face_{axis}_{side}",
                type="box",
                pos=vec(center),
                size=vec(size),
                rgba=vec((*color, 1)),
                contype="0",
                conaffinity="0",
                mass="0",
                group="2",
            )
            # Arrow made of a shaft and two strokes; explicitly a surface marking.
            a, b = other
            center[axis] += side * 0.00007
            for j, (du, dv, length, angle) in enumerate(
                [
                    (0, 0, 0.006, 0),
                    (0.003, 0.002, 0.003, -np.pi / 4),
                    (0.003, -0.002, 0.003, np.pi / 4),
                ]
            ):
                p = center.copy()
                p[a] += du
                p[b] += dv
                dims = np.full(3, 0.00004)
                dims[a] = length
                dims[b] = 0.00055
                rot = Rotation.from_rotvec(np.eye(3)[axis] * angle).as_matrix()
                ET.SubElement(
                    obj,
                    "geom",
                    name=f"arrow_{axis}_{side}_{j}",
                    type="box",
                    pos=vec(p),
                    size=vec(dims),
                    quat=vec(quat_from_matrix(rot)),
                    rgba=".97 .97 .92 1",
                    contype="0",
                    conaffinity="0",
                    mass="0",
                    group="2",
                )
    if spec.compass_layout:
        for name, pos in [
            ("N", (0.14, 0, 0.265)),
            ("S", (-0.16, 0, 0.265)),
            ("E", (-0.025, -0.12, 0.265)),
            ("W", (-0.025, 0.12, 0.265)),
        ]:
            ET.SubElement(
                wb,
                "geom",
                name="compass_" + name,
                type="sphere",
                pos=vec(pos),
                size=".001",
                rgba=".2 .8 .6 1",
                contype="0",
                conaffinity="0",
                group="2",
            )
        camera(
            wb, "review", np.array([0.24, -0.3, 0.62]), np.array([-0.025, 0, 0.28]), 44
        )
        camera(
            wb, "left", np.array([0.14, -0.14, 0.48]), np.array([-0.025, 0, 0.28]), 48
        )
        camera(
            wb, "right", np.array([0.14, 0.14, 0.48]), np.array([-0.025, 0, 0.28]), 48
        )
    else:
        camera(
            wb, "review", np.array([0.39, -0.43, 0.61]), np.array([0.045, 0, 0.29]), 40
        )
        camera(
            wb, "left", np.array([0.20, -0.15, 0.55]), np.array([0.065, 0, 0.31]), 42
        )
        camera(
            wb, "right", np.array([0.20, -0.09, 0.55]), np.array([0.065, 0, 0.31]), 42
        )
    if spec.south_camera:
        camera(wb, "south", np.array([-0.30, 0, 0.55]), np.array([-0.025, 0, 0.28]), 48)
    ET.SubElement(wb, "light", pos="0 -.4 1", dir="0 .2 -1", diffuse=".8 .8 .8")
    return ET.tostring(root, encoding="unicode")


class World:
    def __init__(self, spec=Spec(), xml_path=None):
        if mujoco.__version__ != "3.3.2":
            raise RuntimeError("D9.1 requires MuJoCo 3.3.2")
        self.spec = spec
        if xml_path is None:
            self.xml = build_xml(spec)
        else:
            root = ET.fromstring(Path(xml_path).read_text())
            root.find("compiler").set(
                "meshdir", str((ASSETS / "wonik_allegro/assets").resolve())
            )
            self.xml = ET.tostring(root, encoding="unicode")
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self.jids = self.m.actuator_trnid[:, 0]
        self.qa = self.m.jnt_qposadr[self.jids]
        self.va = self.m.jnt_dofadr[self.jids]
        self.limits = self.m.jnt_range[self.jids].copy()
        self.oid = self.m.body("object").id
        self.oq = self.m.joint("object_free").qposadr[0]
        self.ov = self.m.joint("object_free").dofadr[0]
        self.target = np.clip(np.zeros(16), self.limits[:, 0], self.limits[:, 1])
        self.ticks = 0
        self.max_penetration = 0.0
        self.max_torque = 0.0
        self.initialize(self.target, np.array([0.055, 0, 0.065]), np.eye(3))

    def initialize(self, q, object_pos, object_rotation):
        """Private initial-scene construction only, never exposed as an action."""
        mujoco.mj_resetData(self.m, self.d)
        self.target = np.clip(
            np.asarray(q, float), self.limits[:, 0], self.limits[:, 1]
        )
        self.d.qpos[self.qa] = self.target
        self.d.ctrl[:] = self.target
        self.d.qpos[self.oq : self.oq + 3] = PALM_POS + PALM_R @ object_pos
        self.d.qpos[self.oq + 3 : self.oq + 7] = quat_from_matrix(
            PALM_R @ object_rotation
        )
        self.ticks = 0
        self.max_penetration = 0.0
        self.max_torque = 0.0
        mujoco.mj_forward(self.m, self.d)

    def snapshot(self):
        s = np.empty(mujoco.mj_stateSize(self.m, STATE_KIND))
        mujoco.mj_getState(self.m, self.d, s, STATE_KIND)
        return dict(
            state=s,
            target=self.target.copy(),
            ticks=self.ticks,
            max_penetration=self.max_penetration,
            max_torque=self.max_torque,
        )

    def restore(self, snapshot):
        mujoco.mj_setState(self.m, self.d, snapshot["state"], STATE_KIND)
        self.target = snapshot["target"].copy()
        self.ticks = snapshot["ticks"]
        self.max_penetration = snapshot["max_penetration"]
        self.max_torque = snapshot["max_torque"]
        mujoco.mj_forward(self.m, self.d)

    def step(self, target, callback=None):
        q = np.asarray(target, float)
        if q.shape != (16,) or not np.all(np.isfinite(q)):
            raise ValueError("Expected 16 finite joint targets")
        if np.any(q < self.limits[:, 0] - 1e-8) or np.any(q > self.limits[:, 1] + 1e-8):
            raise ValueError("Joint target outside published range")
        dt = self.spec.physics_dt
        for _ in range(round(CONTROL_DT / dt)):
            self.target += np.clip(
                q - self.target, -self.spec.slew * dt, self.spec.slew * dt
            )
            self.d.ctrl[:] = self.target
            mujoco.mj_step(self.m, self.d)
            if self.d.ncon:
                self.max_penetration = max(
                    self.max_penetration, float(-np.min(self.d.contact.dist))
                )
            self.max_torque = max(
                self.max_torque, float(np.max(abs(self.d.actuator_force)))
            )
            if callback:
                callback(self)
        mujoco.mj_forward(self.m, self.d)
        if not np.all(np.isfinite(self.d.qpos)):
            raise RuntimeError("Nonfinite physics state")
        self.ticks += 1

    def object_pose(self):
        p = self.d.qpos[self.oq : self.oq + 3]
        q = self.d.qpos[self.oq + 3 : self.oq + 7]
        r = np.empty(9)
        mujoco.mju_quat2Mat(r, q)
        return PALM_R.T @ (p - PALM_POS), PALM_R.T @ r.reshape(3, 3)

    @property
    def model(self):
        return self.m

    @property
    def data(self):
        return self.d

    def contacts(self):
        rows = []
        for i, c in enumerate(self.d.contact):
            b1, b2 = self.m.geom_bodyid[c.geom1], self.m.geom_bodyid[c.geom2]
            if self.oid in (b1, b2):
                other = b2 if b1 == self.oid else b1
                force = np.zeros(6)
                mujoco.mj_contactForce(self.m, self.d, i, force)
                rows.append(
                    dict(
                        body=self.m.body(other).name,
                        distance=float(c.dist),
                        normal_force=float(force[0]),
                    )
                )
        return rows

    def report(self):
        pos, r = self.object_pose()
        return dict(
            time_s=float(self.d.time),
            ticks=self.ticks,
            object_pos_palm=pos.tolist(),
            object_rotation_palm=r.tolist(),
            contacts=self.contacts(),
            max_penetration_m=self.max_penetration,
            max_torque_nm=self.max_torque,
            spec=asdict(self.spec),
        )


def verify_assets():
    manifest = json.loads((ASSETS / "manifest.json").read_text())
    for name, digest in manifest["files"].items():
        if hashlib.sha256((ASSETS / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError("Asset mismatch: " + name)
    return manifest
