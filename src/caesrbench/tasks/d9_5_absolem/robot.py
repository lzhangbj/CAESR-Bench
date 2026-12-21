"""SC1 undercarriage and custom enclosed body; explicit belt-coupled wheel approximation.

SC1 upstream now uses Gazebo TrackController. MuJoCo's wheel approximation is a
declared adaptation, not a claim of equivalent tread contact. Motor cap is a
provisional 15 N m/side engineering parameter (not a documented hardware rating).
"""

from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
from .compact_body import PROFILES, prism, camera_frame, mass_properties, REVISION

ROOT = Path(__file__).resolve().parents[4]
ASSETS = Path(__file__).with_name("assets")
FLIPPERS = (
    "front_left_flipper",
    "front_right_flipper",
    "rear_left_flipper",
    "rear_right_flipper",
)
TRACK_RADIUS = 0.089
TRACK_TORQUE = 15.0
FLIPPER_TORQUE = 20.0
FLIPPER_RATE = 0.785398


def fmt(v):
    return " ".join(f"{float(x):.10g}" for x in v)


def pose(s):
    v = np.array([float(x) for x in (s or "0 0 0 0 0 0").split()])
    t = np.eye(4)
    t[:3, :3] = Rotation.from_euler("xyz", v[3:]).as_matrix()
    t[:3, 3] = v[:3]
    return t


def attrs(t):
    q = Rotation.from_matrix(t[:3, :3]).as_quat()
    return dict(pos=fmt(t[:3, 3]), quat=fmt([q[3], *q[:3]]))


def add_robot(root, start=(0, 0, 0.073), yaw=0, visual=True):
    source = E.parse(ASSETS / "upstream/model.sdf").getroot().find("model")
    links = {b.get("name"): b for b in source.findall("link") if b.get("name") != "laser"}
    parents = {
        j.findtext("child"): j.findtext("parent") for j in source.findall("joint")
    }
    transforms = {n: pose(b.findtext("pose")) for n, b in links.items()}
    asset = root.find("asset")
    world = root.find("worldbody")
    act = root.find("actuator")
    eq = root.find("equality")
    meshpaths = {}
    wheel_specs = []
    flipper_signs = {}
    bodies = {}
    manifest = []
    for name, b in links.items():
        parent = parents.get(name)
        t = (
            transforms[name]
            if parent is None
            else np.linalg.inv(transforms[parent]) @ transforms[name]
        )
        body = E.SubElement(
            world if parent is None else bodies[parent], "body", name=name, **attrs(t)
        )
        bodies[name] = body
        if parent is None:
            body.set("pos", fmt(start))
            body.set("euler", fmt([0, 0, yaw]))
            body.attrib.pop("quat", None)
            E.SubElement(body, "freejoint", name="base")
        if name in FLIPPERS:
            E.SubElement(
                body,
                "joint",
                name=name,
                type="hinge",
                axis="0 1 0",
                damping="0.5",
                armature="0.01",
            )
            tip = np.array([0.33 if "left" in name else -0.33, 0, 0])
            sign = float(
                np.sign((transforms[name][:3, :3] @ np.cross([0, 1, 0], tip))[2])
            )
            flipper_signs[name] = sign
            E.SubElement(
                act,
                "position",
                name=name,
                joint=name,
                kp="80",
                kv="6",
                forcerange="-20 20",
            )
        # Fixed undercarriage transforms retain the source rest pose.
        inert = b.find("inertial")
        mass = float(inert.findtext("mass"))
        it = pose(inert.findtext("pose"))
        a = inert.find("inertia")
        vals = {
            n: float(a.findtext(n)) for n in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz")
        }
        I = np.array(
            [
                [vals["ixx"], vals["ixy"], vals["ixz"]],
                [vals["ixy"], vals["iyy"], vals["iyz"]],
                [vals["ixz"], vals["iyz"], vals["izz"]],
            ]
        )
        I = it[:3, :3] @ I @ it[:3, :3].T
        com = it[:3, 3]
        if name == "base_link":
            mass, com, I = mass_properties()
        parts = []
        if name.endswith("_track"):
            parts = [
                (np.array([x, 0, 0.01855]), 0.089, 0.0485, 0.04)
                for x in np.linspace(-0.25, 0.25, 9)
            ]
        elif name in FLIPPERS:
            direction = 1 if "left" in name else -1
            parts = [
                (np.array([direction * x, 0, 0]), r, 0.024905, 0.01)
                for x, r in zip(np.linspace(0, 0.33, 7), np.linspace(0.089, 0.029, 7))
            ]
        # Remove auxiliary rotating masses/inertias from the source composite.
        newmass = mass - sum(p[3] for p in parts)
        newcom = (mass * com - sum((p[3] * p[0] for p in parts), np.zeros(3))) / newmass
        parallel = lambda p: np.dot(p, p) * np.eye(3) - np.outer(p, p)
        originI = I + mass * parallel(com)
        for p, r, h, wm in parts:
            wi = np.diag(
                [
                    wm * (3 * r * r + 4 * h * h) / 12,
                    wm * r * r / 2,
                    wm * (3 * r * r + 4 * h * h) / 12,
                ]
            )
            originI -= wi + wm * parallel(p)
        newI = originI - newmass * parallel(newcom)
        if min(np.linalg.eigvalsh(newI)) <= 0:
            raise ValueError("Nonpositive residual inertia: " + name)
        E.SubElement(
            body,
            "inertial",
            pos=fmt(newcom),
            mass=str(newmass),
            fullinertia=fmt(
                [newI[0, 0], newI[1, 1], newI[2, 2], newI[0, 1], newI[0, 2], newI[1, 2]]
            ),
        )
        # Custom upper body replaces all source equipment collisions and visuals.
        if name == "base_link":
            for part, (outline, half_width) in PROFILES.items():
                vertices, faces = prism(outline, half_width)
                triangles = [(f[0], f[i], f[i+1]) for f in faces for i in range(1,len(f)-1)]
                mesh = "compact_" + part
                E.SubElement(asset, "mesh", name=mesh, vertex=fmt(np.array(vertices).ravel()), face=" ".join(str(i) for f in triangles for i in f))
                E.SubElement(body, "geom", name=mesh, type="mesh", mesh=mesh,
                             mass="0", group="3", contype="4", conaffinity="3", rgba=".3 .3 .3 0")
                if visual:
                    E.SubElement(body, "geom", name="visual_"+mesh, type="mesh", mesh=mesh,
                                 mass="0", group="1", contype="0", conaffinity="0", rgba=".42 .43 .40 1")
            for camera in ("front", "rear"):
                position, forward, rotation = camera_frame(camera)
                t=np.eye(4);t[:3,:3]=rotation;t[:3,3]=position-forward*.032
                E.SubElement(body, "geom", name="compact_"+camera+"_camera", type="box", size=".032 .052 .024",
                             **attrs(t), mass="0", group="3", contype="4", conaffinity="3", rgba="0 0 0 0")
                if visual:
                    E.SubElement(body, "geom", name="visual_compact_"+camera+"_camera", type="box", size=".032 .052 .024",
                                 **attrs(t), mass="0", group="1", contype="0", conaffinity="0", rgba=".06 .07 .07 1")
        # Rolling geoms replace source belt collisions.
        for g in b.findall("collision"):
            if parts or name == "base_link":
                continue
            geometry = g.find("geometry")
            kw = dict(
                name=g.get("name"),
                **attrs(pose(g.findtext("pose"))),
                rgba="0.15 0.2 0.22 0",
                group="3",
                contype="4",
                conaffinity="3",
            )
            if geometry.find("box") is not None:
                kw.update(
                    type="box",
                    size=fmt(np.fromstring(geometry.findtext("box/size"), sep=" ") / 2),
                )
            elif geometry.find("cylinder") is not None:
                kw.update(
                    type="cylinder",
                    size=fmt(
                        [
                            float(geometry.findtext("cylinder/radius")),
                            float(geometry.findtext("cylinder/length")) / 2,
                        ]
                    ),
                )
            elif geometry.find("sphere") is not None:
                kw.update(type="sphere", size=geometry.findtext("sphere/radius"))
            else:
                raise ValueError(E.tostring(geometry))
            E.SubElement(body, "geom", **kw)
        if parts:
            side = 0 if "left" in name else 1
            direction = float(np.sign(transforms[name][1, 1]))
            for i, (p, r, h, wm) in enumerate(parts):
                n = name + "_wheel" + str(i)
                wb = E.SubElement(body, "body", name=n, pos=fmt(p))
                E.SubElement(
                    wb,
                    "joint",
                    name=n,
                    type="hinge",
                    axis="0 1 0",
                    damping="0.006",
                    armature=".0001",
                )
                E.SubElement(
                    wb,
                    "geom",
                    name=n,
                    type="cylinder",
                    size=fmt([r, h]),
                    euler=fmt([np.pi / 2, 0, 0]),
                    mass=str(wm),
                    friction="1.0 0.003 0.0001",
                    priority="1",
                    rgba="0.05 0.06 0.065 0",
                    group="3",
                    contype="2",
                    conaffinity="1",
                )
                wheel_specs.append(
                    dict(
                        name=n,
                        radius=r,
                        side=side,
                        direction=direction,
                        main=name.endswith("_track"),
                    )
                )
            # Belt backing prevents a stair edge entering the gap between wheel samples.
            if name.endswith("_track"):
                E.SubElement(
                    body,
                    "geom",
                    name=name + "_backing",
                    type="box",
                    pos="0 0 0.015",
                    size=".25 .0485 .070",
                    mass="0",
                    friction=".25 .003 .0001",
                    rgba="0 0 0 0",
                    group="3",
                    contype="4",
                    conaffinity="1",
                )
            else:
                for g in b.findall("collision"):
                    if "bar" not in g.get("name"):
                        continue
                    size = np.fromstring(g.findtext("geometry/box/size"), sep=" ") / 2
                    size[2] *= 0.75
                    E.SubElement(
                        body,
                        "geom",
                        name=g.get("name"),
                        type="box",
                        size=fmt(size),
                        **attrs(pose(g.findtext("pose"))),
                        mass="0",
                        friction=".25 .003 .0001",
                        rgba="0 0 0 0",
                        group="3",
                        contype="4",
                        conaffinity="1",
                    )
        if visual and name != "base_link":
            for g in b.findall("visual"):
                uri = g.findtext("geometry/mesh/uri")
                kw = dict(
                    name="visual_" + g.get("name"),
                    **attrs(pose(g.findtext("pose"))),
                    contype="0",
                    conaffinity="0",
                    mass="0",
                    group="1",
                )
                if uri:
                    stem = Path(uri).stem
                    if stem not in meshpaths:
                        path = ASSETS / "meshes" / f"{stem}.obj"
                        E.SubElement(
                            asset,
                            "mesh",
                            name=stem,
                            file=str(path),
                            scale=g.findtext("geometry/mesh/scale", "1 1 1"),
                        )
                        meshpaths[stem] = str(path)
                    kw.update(type="mesh", mesh=stem)
                elif g.find("geometry/box") is not None:
                    kw.update(
                        type="box",
                        size=fmt(
                            np.fromstring(g.findtext("geometry/box/size"), sep=" ") / 2
                        ),
                    )
                elif g.find("geometry/cylinder") is not None:
                    kw.update(
                        type="cylinder",
                        size=fmt(
                            [
                                float(g.findtext("geometry/cylinder/radius")),
                                float(g.findtext("geometry/cylinder/length")) / 2,
                            ]
                        ),
                    )
                else:
                    continue
                color = ".1 .13 .14 1" if parts else ".72 .48 .13 1"
                if any(
                    k in g.get("name")
                    for k in ("camera", "laser", "antenna", "mobilicom")
                ):
                    color = ".16 .18 .20 1"
                kw["rgba"] = color
                E.SubElement(body, "geom", **kw)
        manifest.append(
            dict(
                name=name,
                source_mass=float(inert.findtext("mass")),
                adapted_mass=mass,
                residual_mass=newmass,
                auxiliary_mass=mass - newmass,
                flipper_raise_sign=flipper_signs.get(name),
            )
        )
    for side, s in enumerate(("left", "right")):
        driver = s + "_track_wheel0"
        E.SubElement(
            act,
            "velocity",
            name="track_" + s,
            joint=driver,
            kv="5",
            forcerange=f"-{TRACK_TORQUE} {TRACK_TORQUE}",
        )
        for w in wheel_specs:
            if w["side"] == side and w["name"] != driver:
                E.SubElement(
                    eq,
                    "joint",
                    joint1=w["name"],
                    joint2=driver,
                    polycoef=fmt([0, w["direction"] * 0.089 / w["radius"], 0, 0, 0]),
                    solref=".02 1",
                )
    base = bodies["base_link"]
    E.SubElement(base, "site", name="imu", pos="0 0 .12", size=".005")
    # Explicit benchmark camera mounts, not advertised as stock SC1 optics.
    E.SubElement(
        base,
        "camera",
        name="front",
        pos=".14 0 .43",
        xyaxes="0 -1 0 .342 0 .94",
        fovy="70",
    )
    E.SubElement(
        base,
        "camera",
        name="rear",
        pos="-.32 0 .32",
        xyaxes="0 1 0 -.342 0 .94",
        fovy="70",
    )
    return dict(
        upper_body_revision=REVISION,
        links=manifest,
        wheels=wheel_specs,
        flipper_signs=flipper_signs,
        meshpaths=meshpaths,
        adaptation="Custom compact inspection upper body with explicit component-budget inertia, total source mass retained; source SC1 undercarriage wheel/belt approximation. Source TrackController not ported verbatim. Track torque cap 15Nm/side is provisional, not hardware-rated. Auxiliary wheel armature 0.0001 kg m2 is a declared numerical rotor proxy; it is not source body inertia.",
    )
