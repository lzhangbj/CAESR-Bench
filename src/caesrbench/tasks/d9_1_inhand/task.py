"""Private substep terminal judge and resettable D9.1 case; no historical rewards."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks


from collections import deque
from dataclasses import asdict
import json
from pathlib import Path

import mujoco
import numpy as np

from .scene import ASSETS, World, Spec, CONTROL_DT, PALM_R
from caesrbench.tasks.c3_common.subgoal_scoring import ScoringContract, SubGoal, score

SUBGOALS = (
    SubGoal(
        "flip",
        1,
        description="Legally supported; blue face normal within 10 degrees of world UP",
    ),
    SubGoal(
        "turn",
        1,
        description="Object held in hand and full orientation error <=10 degrees at finish",
    ),
    SubGoal(
        "stable",
        1,
        description="Held at target throughout the last 2 s, linear speed <=0.01 m/s and angular speed <=0.15 rad/s",
    ),
)


def contract():
    # Only p3 uses a 2 s substep window; p1/p2 are current terminal predicates.
    return ScoringContract(
        "d91-flip-r400-20261101",
        SUBGOALS,
        reference_ticks('D9.1'),
        1.0,
        CONTROL_DT,
        101,
        success_bonus=0.0,
        efficiency_max=40.0,
        reference_status="User-selected reference 400; new flip cases not yet solution-qualified",
    )


def metadata():
    r = contract().metadata()
    r.update(
        subgoal_role="p1/p2 at termination; p3 on every physical substep in the final 2 s",
        hold_seconds=2.0,
        flip_normal_error_deg=10.0,
        orientation_error_deg=10.0,
        linear_speed_m_s=0.01,
        angular_speed_rad_s=0.15,
        initial_credit=False,
        formula="20*(p1+p2+p3)+40*G*min(1,400/max(N,1)); G=p1*p2*p3",
        collision_terminates_execution=False,
    )
    return r


class Case:
    def __init__(self, name="dev_1"):
        if name not in case_names():
            raise ValueError("Unknown case")
        root = ASSETS / "cases" / name
        self.name = name
        self.meta = json.loads((root / "case.json").read_text())
        self.world = World(Spec(**self.meta["spec"]), xml_path=root / "scene.xml")
        data = np.load(root / "initial.npz", allow_pickle=False)
        self.initial = dict(
            state=data["state"],
            target=data["target"],
            ticks=0,
            max_penetration=0.0,
            max_torque=0.0,
        )
        self.goal = np.asarray(self.meta["goal_rotation_palm"], float)
        self.hand_ids = {
            self.world.m.body(n).id
            for n in (
                "palm",
                "ff_base",
                "ff_proximal",
                "ff_medial",
                "ff_distal",
                "ff_tip",
                "mf_base",
                "mf_proximal",
                "mf_medial",
                "mf_distal",
                "mf_tip",
                "rf_base",
                "rf_proximal",
                "rf_medial",
                "rf_distal",
                "rf_tip",
                "th_base",
                "th_proximal",
                "th_medial",
                "th_distal",
                "th_tip",
            )
        }
        self.contract = contract()
        self.reset()

    def reset(self):
        self.world.restore(self.initial)
        self.world.d.time = 0.0
        self.world.ticks = 0
        self.window = deque(maxlen=round(2 / self.world.spec.physics_dt))
        self.actions = []
        self.terminated = False
        self.invalid_reason = None
        self.stable_substeps = 0
        self.samples = [self.sample()]

    @property
    def ticks(self):
        return self.world.ticks

    def sample(self):
        w = self.world
        p, r = w.object_pose()
        e = float(
            np.degrees(np.arccos(np.clip((np.trace(self.goal.T @ r) - 1) / 2, -1, 1)))
        )
        normal_error = float(np.degrees(np.arccos(np.clip((PALM_R @ r)[2, 2], -1, 1))))
        hand = False
        external = False

        for c in w.d.contact:
            b1, b2 = w.m.geom_bodyid[c.geom1], w.m.geom_bodyid[c.geom2]
            if w.oid not in (b1, b2) or c.dist > 0:
                continue
            other = b2 if b1 == w.oid else b1
            if other in self.hand_ids:
                hand = True
            else:
                external = True
        inside = bool(-0.005 < p[0] < 0.18 and abs(p[1]) < 0.17 and -0.12 < p[2] < 0.19)
        held = hand and not external and inside
        v = float(np.linalg.norm(w.d.qvel[w.ov : w.ov + 3]))
        omega = float(np.linalg.norm(w.d.qvel[w.ov + 3 : w.ov + 6]))
        return dict(
            error_deg=e,
            normal_error_deg=normal_error,
            external=external,
            inside=inside,
            linear_speed_m_s=v,
            angular_speed_rad_s=omega,
            held=bool(held),
            lost=bool(external),
            flip=bool(held and normal_error <= 10),
            target=bool(held and e <= 10),
            stable_now=bool(held and e <= 10 and v <= 0.01 and omega <= 0.15),
        )

    def _substep(self, w):
        s = self.sample()
        self.stable_substeps = self.stable_substeps + 1 if s["stable_now"] else 0
        if s["external"]:
            self.invalid_reason = "external_contact"

    def step(self, row):
        if self.terminated:
            raise RuntimeError("Case has ended")
        before = self.snapshot()
        try:
            self.world.step(row, self._substep)
            if np.any(self.world.d.warning.number):
                raise RuntimeError("MuJoCo warning; invalid physics run")
        except Exception:
            self.restore(before)
            raise
        self.actions.append(list(map(float, row)))
        self.samples.append(self.sample())

    def score(self):
        s = self.sample()
        held_window = self.stable_substeps >= round(2 / self.world.spec.physics_dt)
        credit = dict(
            flip=float(s["flip"]), turn=float(s["target"]), stable=float(held_window)
        )
        if self.invalid_reason:
            credit = {k: 0.0 for k in credit}
        return score(self.contract, credit, self.ticks)

    def snapshot(self):
        return dict(
            world=self.world.snapshot(),
            stable_substeps=self.stable_substeps,
            invalid_reason=self.invalid_reason,
            count=len(self.actions),
        )

    def restore(self, state):
        self.world.restore(state["world"])
        self.stable_substeps = state["stable_substeps"]
        self.invalid_reason = state["invalid_reason"]
        self.terminated = False
        del self.actions[state["count"] :]
        del self.samples[state["count"] + 1 :]


def case_names():
    return json.loads((ASSETS / "cases/manifest.json").read_text())["cases"]


def development_names():
    return [name for name in case_names() if name.startswith("dev_")]


def public_case(case):
    m = case.world.m
    i = case.world.oid
    r = np.empty(9)
    mujoco.mju_quat2Mat(r, m.body_iquat[i])
    r = r.reshape(3, 3)
    inertia = r @ np.diag(m.body_inertia[i]) @ r.T
    return dict(
        name=case.name if case.name.startswith("dev_") else "evaluation",
        goal_rotation_palm=case.goal.tolist(),
        quaternion_convention="wxyz, active, right-handed",
        object_dimensions_m=case.meta["spec"]["dimensions"],
        object_mass_kg=case.meta["spec"]["mass"],
        object_inertia_kg_m2=inertia.tolist(),
        object_center_of_mass_O_m=m.body_ipos[i].tolist(),
        goal="Bright blue face UP (+world Z), its arrow NORTH (+world X); hold for 2 s",
        world_directions={
            "north": [1, 0, 0],
            "south": [-1, 0, 0],
            "east": [0, -1, 0],
            "west": [0, 1, 0],
            "up": [0, 0, 1],
        },
        goal_rotation_world=np.eye(3).tolist(),
        target_reference_images=[
            "target_left.png",
            "target_right.png",
            "target_south.png",
        ],
    )
