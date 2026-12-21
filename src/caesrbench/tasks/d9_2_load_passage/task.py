"""Version 4: historical checkpoints, arrival-only final state, exact branch rewind."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction


import copy, hashlib
from pathlib import Path
import numpy as np
import mujoco as mj
from .scene import PassageWorld, ROOT
from .locomotion import VelocityFeedbackWalking
from .evaluation import Monitor
from .family import get_case

FIXTURE = Path(__file__).with_name("assets") / "fixture.npz"
FIXTURE_HASH = "cb1d60b99f75cb5c3cbfaf62c3ce0e6f7a4fcf47bab28981c3cb31b333e29fda"
FAILURES = {
    "fallen": dict(
        affected="robot",
        rule="Base height < 0.45 m, tilt > 1 rad, or non-foot ground normal force > 10 N continuously for 0.10 s.",
    ),
    "load_dropped": dict(
        affected="box",
        rule="Box center height < 0.45 m or box-ground normal force > 1 N.",
    ),
    "released_load": dict(
        affected="box",
        rule="Total hand-box normal force < 1 N continuously for 0.10 s.",
    ),
    "environment_support": dict(
        affected="robot or box",
        rule="Upward environment support > 10% robot weight or > 20% box weight for accumulated 0.50 s in a rolling 1 s window; normal foot-ground support excluded.",
    ),
    "outside_passage": dict(
        affected="robot or box",
        rule="Actual collision geometry extends outside the marked passage polygon by more than 0.02 m.",
    ),
}


def metadata():
    return dict(
        id="d92-arrival-v4",
        formula="20*C_door+20*C_corner+20*C_arrival+40*G*min(1,500/max(N,1))",
        reference_ticks=reference_ticks('D9.2'),
        exponent_k=1,
        control_dt_s=0.02,
        success_bonus=0,
        efficiency_max=40,
        completion_max=60,
        window_seconds=0,
        reference_status="Chosen normalization; six-case reference solutions deferred",
    )


class PassageTask:
    def __init__(self, case="dev_1"):
        self.case = get_case(case) if isinstance(case, str) else case
        self.world = PassageWorld(self.case.scene())
        self.controller = VelocityFeedbackWalking()
        if hashlib.sha256(FIXTURE.read_bytes()).hexdigest() != FIXTURE_HASH:
            raise ValueError("Unreviewed reset fixture")
        with np.load(FIXTURE, allow_pickle=False) as f:
            self.fixture = {k: f[k].copy() for k in f.files}
        self.initial = self.fixture["qpos"].copy()
        self.initial_upper = self.fixture["upper"].copy()
        self.reset()

    def reset(self):
        w = self.world
        d = w.data
        f = self.fixture
        w.reset(robot_qpos=self.initial[: len(w.initial)], box_pose=self.initial[-7:])
        self.controller.reset()
        d.qvel[:] = f["qvel"]
        d.qacc_warmstart[:] = f["warmstart"]
        w.target[:] = f["target"]
        d.ctrl[:] = w.target
        self.controller.restore({k: f[k] for k in self.controller.snapshot()})
        mj.mj_forward(w.model, d)
        self.last_upper_command = self.initial_upper.copy()
        self.monitor = Monitor(w)
        self.samples = [{}]
        self.actions = []

    @property
    def ticks(self):
        return self.world.ticks

    @property
    def terminated(self):
        return self.monitor.logic.reason or False

    @property
    def failure(self):
        return self.monitor.logic.reason

    def snapshot(self):
        w = self.world
        kind = mj.mjtState.mjSTATE_INTEGRATION
        state = np.empty(mj.mj_stateSize(w.model, kind))
        mj.mj_getState(w.model, w.data, state, kind)
        return dict(
            state=state,
            target=w.target.copy(),
            ticks=w.ticks,
            controller=self.controller.snapshot(),
            logic=copy.deepcopy(self.monitor.logic),
            peak=self.monitor.peak_support.copy(),
            duration=self.monitor.max_support_duration.copy(),
            upper=self.last_upper_command.copy(),
            length=len(self.actions),
        )

    def restore(self, s):
        w = self.world
        mj.mj_setState(w.model, w.data, s["state"], mj.mjtState.mjSTATE_INTEGRATION)
        w.target[:] = s["target"]
        w.ticks = s["ticks"]
        self.controller.restore(s["controller"])
        self.last_upper_command = s["upper"].copy()
        self.monitor.logic = copy.deepcopy(s["logic"])
        self.monitor.peak_support = s["peak"].copy()
        self.monitor.max_support_duration = s["duration"].copy()
        del self.actions[s["length"] :]
        del self.samples[s["length"] + 1 :]
        warm = w.data.qacc_warmstart.copy()
        mj.mj_forward(w.model, w.data)
        w.data.qacc_warmstart[:] = warm

    def step(self, velocity, upper):
        if self.terminated:
            raise RuntimeError("Episode ended")
        velocity = np.asarray(velocity, dtype=float)
        upper = np.asarray(upper, dtype=float)
        if (
            velocity.shape != (3,)
            or upper.shape != (31,)
            or not np.isfinite(np.r_[velocity, upper]).all()
        ):
            raise ValueError("Invalid action")
        if (
            np.any(np.abs(velocity) > [0.5, 0.3, 0.5])
            or np.any(upper < self.world.limits[12:, 0])
            or np.any(upper > self.world.limits[12:, 1])
        ):
            raise ValueError("Action outside range")
        before = self.snapshot()
        try:
            legs = self.controller.targets(self.world.own_state(), velocity)
            self.world.step(legs, upper, on_substep=self.monitor)
        except Exception:
            self.restore(before)
            raise
        self.last_upper_command = upper.copy()
        self.actions.append(np.r_[velocity, upper].tolist())
        self.samples.append(dict(self.monitor.logic.last))

    def score(self):
        credits = self.monitor.logic.last.get(
            "credits", dict(door=False, corner=False, arrival=False)
        )
        credits = dict(credits)
        if self.failure:
            credits["arrival"] = False
        success = bool(credits["arrival"] and not self.failure)
        eff = 40 * efficiency_fraction(success,self.ticks,reference_ticks('D9.2'))
        parts = {
            k: dict(credit=float(v), score=20 * float(v), weight=1)
            for k, v in credits.items()
        }
        return dict(
            score=sum(v["score"] for v in parts.values()) + eff,
            success=success,
            subgoals=parts,
            completion_score=sum(v["score"] for v in parts.values()),
            success_bonus=0.0,
            efficiency_score=eff,
            ticks=self.ticks,
            scoring_id="d92-arrival-v4",
            success_score=0.0,
            progress=sum(float(v) for v in credits.values()) / 3,
            reference_ticks=reference_ticks('D9.2'),
            exponent_k=1.0,
            control_ticks=self.ticks,
        )
