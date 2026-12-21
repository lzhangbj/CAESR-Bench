"""Current task: variable gates, live five-checkpoint scoring, reversible branches."""
from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction


import copy
import numpy as np
import mujoco as mj
from .scene import World as Physics
from .family import CASES
from .evaluation import Judge, R_TICKS

SUBGOALS = (
    "gate_1",
    "gate_2",
    "gate_3",
    "supported_placement",
    "stable_release_and_clearance",
)
WEIGHTS = (10, 10, 10, 15, 15)


def clone_judge(j):
    c = copy.copy(j)
    c.previous = {b: (lo.copy(), hi.copy()) for b, (lo, hi) in j.previous.items()}
    c.previous_rope = j.previous_rope.copy()
    c.progress = j.progress.copy()
    c.checkpoints = j.checkpoints.copy()
    c.invalid = j.invalid.copy()
    # Events and window tuples are append-only; copy containers, not immutable history.
    c.events = j.events.copy()
    c.window = j.window.copy()
    return c


class Task:
    def __init__(self, case="dev_1"):
        self.case = case
        self.world = Physics(CASES[case])
        self.reset()
        self.gate_ids = {
            i
            for i in range(self.world.model.ngeom)
            if (self.world.model.geom(i).name or "").startswith("gate")
        }

    def reset(self):
        self.world.reset()
        self.judge = Judge(self.world)
        self.ticks = 0
        self.failure = None
        self.terminated = False
        self.samples = [{}]

    def snapshot(self):
        w = self.world
        flag = mj.mjtState.mjSTATE_INTEGRATION
        state = np.empty(mj.mj_stateSize(w.model, flag))
        mj.mj_getState(w.model, w.data, state, flag)
        return dict(
            state=state,
            qacc=w.data.qacc.copy(),
            sensors=w.data.sensordata.copy(),
            rpm=w.rpm.copy(),
            released=w.released,
            release_time=w.release_time,
            tick=w.tick,
            limited=int(w.model.tendon_limited[0]),
            judge=clone_judge(self.judge),
            failure=self.failure,
            terminated=self.terminated,
            samples=None,
        )

    def restore(self, s):
        w = self.world
        w.model.tendon_limited[0] = s["limited"]
        flag = mj.mjtState.mjSTATE_INTEGRATION
        mj.mj_setState(w.model, w.data, s["state"], flag)
        mj.mj_forward(w.model, w.data)
        # Forward rebuilds contacts; put all integrated/warm-start fields back exactly.
        mj.mj_setState(w.model, w.data, s["state"], flag)
        w.data.qacc[:] = s["qacc"]
        w.data.sensordata[:] = s["sensors"]
        w.rpm = s["rpm"].copy()
        w.released = s["released"]
        w.release_time = s["release_time"]
        w.tick = s["tick"]
        self.ticks = w.tick
        self.judge = clone_judge(s["judge"])
        self.failure = s["failure"]
        self.terminated = s["terminated"]
        self.samples = [self.judge.result(w)]

    def _observe(self, w):
        self.judge.observe(w)
        if not np.isfinite(w.data.qvel).all():
            raise RuntimeError("Nonfinite simulator velocity")
        x, y, z = w.data.qpos[:3]
        if not (-5 <= x <= 25 and -10 <= y <= 10 and -0.5 <= z <= 12):
            self.judge.fail("flight_envelope_exit")
        # Physical contact with a gate is illegal even if an AABB boundary rounds inward.
        if w.data.ncon:
            for contact in w.data.contact:
                if contact.dist <= 0 and any(
                    int(g) in self.gate_ids for g in contact.geom
                ):
                    self.judge.fail("gate_contact")
        if self.judge.invalid and self.failure is None:
            self.failure = self.judge.invalid[0]

    def step(self, row):
        if self.terminated:
            raise RuntimeError("Task failed; rewind or reset before continuing")
        before = self.snapshot()
        w = self.world
        try:
            if row[4] and not w.released:
                self.judge.before_release(w)
            w.step(row[:4], bool(row[4]), self._observe)
            self.judge.sample(w)
            self.ticks = w.tick
            self.failure = self.failure or (
                self.judge.invalid[0] if self.judge.invalid else None
            )
            self.terminated = self.failure or False
            self.samples = [self.judge.result(w)]
        except Exception:
            self.restore(before)
            raise

    def score(self):
        r = self.judge.result(self.world)
        credits = r["subgoals"]
        completion = sum(weight * value for weight, value in zip(WEIGHTS, credits))
        efficiency = 40 * efficiency_fraction(r["success"],self.ticks,R_TICKS)
        return dict(
            score=completion + efficiency,
            success=bool(r["success"]),
            completion_score=completion,
            success_score=0.0,
            efficiency_score=efficiency,
            progress=completion / 60,
            subgoals={
                name: dict(weight=weight, credit=float(value))
                for name, weight, value in zip(SUBGOALS, WEIGHTS, credits)
            },
            scoring_id="d94-checkpoints-r1000-20261101",
            reference_ticks=R_TICKS,
            exponent_k=1.0,
            control_ticks=self.ticks,
        )
