"""V4 terminal judge. Substep failure latches, complete-action accounting, exact rewind."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks


import numpy as np
from .scene import World, Case, DT, CONTROL_DT, THRUST, MIN_PULSE
from caesrbench.tasks.c3_common.subgoal_scoring import SubGoal

SUBGOALS = (
    SubGoal(
        "aligned",
        1,
        description="At selected port, axial error <0.16 m, lateral <0.07 m and angle <7 degrees",
    ),
    SubGoal(
        "captured",
        1,
        description="All three jaws >0.055 m after physical capture contact; connection remains within axial 0.045 m, lateral 0.04 m, speed 0.08 m/s",
    ),
    SubGoal(
        "stable_lock",
        1,
        description="All three jaws >0.088 m, relative speed <0.025 m/s, rate <0.015 rad/s for final 2 s",
    ),
)
from caesrbench.tasks.c3_common.subgoal_scoring import ScoringContract, score

# Minimum propellant for one jet's shortest legal pulse (10 ms). This is not
# the cost of an arbitrary requested multi-jet combination.
MIN_USABLE_FUEL_KG = THRUST * MIN_PULSE / (220 * 9.80665)
FUEL_TOLERANCE_KG = 1e-12


class DockingScoringContract(ScoringContract):
    def metadata(self):
        out = super().metadata()
        out.update(
            formula="20*(aligned+captured+stable_lock) + 40*G*min(1,300/max(N,1)); G = all predicates hold and no task failure",
            subgoal_role="Alignment/capture at stopping state; stable_lock throughout final 2 s at 0.002 s substeps; no historical best credit",
            collision_terminates_execution=True,
            collision_rule="Structural collision latches at substep; finish current action then stop. Intended mating contacts are exempt.",
            failure_credit="Retain currently valid aligned/captured credit; stable_lock and efficiency zero",
            initial_score=0,
        )
        return out


def contract():
    return DockingScoringContract(
        "d93-docking-r300-20261101",
        SUBGOALS,
        reference_ticks('D9.3'),
        1.0,
        CONTROL_DT,
        21,
        success_bonus=0.0,
        efficiency_max=40.0,
        reference_status="User-selected 300 actions; reference solutions excluded from current acceptance scope, not an empirical lower bound",
    )


class DockingTask:
    def __init__(self, case=Case()):
        self.case = case
        self.world = World(case)
        self.contract = contract()
        self.reset()

    def reset(self):
        self.world.reset()
        self.actions = []
        self.samples = [self.world.report()]
        self.failure = None
        self.failure_time_s = None
        self.fuel_exhausted = False

    @property
    def ticks(self):
        return self.world.ticks

    @property
    def terminated(self):
        return self.failure or False

    def structural_contact(self):
        w = self.world
        for c in w.d.contact:
            if c.dist > 0:
                continue
            g1, g2 = int(c.geom1), int(c.geom2)
            b1, b2 = int(w.m.geom_bodyid[g1]), int(w.m.geom_bodyid[g2])
            if (b1 == w.vehicle) == (b2 == w.vehicle):
                continue
            vg, sg = (g1, g2) if b1 == w.vehicle else (g2, g1)
            vn = w.m.geom(vg).name
            sn = w.m.geom(sg).name
            # Intended mating surfaces at either port can touch; wrong-port
            # docking is recoverable but never selected-port capture credit.
            if vn.startswith(("flange_", "collar_", "vehicle_neck")) and sn.startswith(
                ("guide_", "seat_", "jaw_", "tunnel_")
            ):
                continue
            return True
        return False

    def _substep(self, w):
        exhausted = bool(w.fuel + FUEL_TOLERANCE_KG < MIN_USABLE_FUEL_KG)
        self.fuel_exhausted |= exhausted
        reason = None
        if self.structural_contact():
            reason = "structural_collision"
        elif exhausted and not w.predicates()[1]:
            reason = "fuel_exhausted_without_capture"
        if reason and self.failure is None:
            self.failure = reason
            self.failure_time_s = float(w.d.time)

    def step(self, pulses, lock):
        if self.failure:
            raise RuntimeError("Task failure; rewind/reset in development to recover")
        before = self.snapshot()
        try:
            # If insufficient fuel for any complete legal pulse at action start,
            # only mechanism motion/coasting remains physically available.
            requested = np.asarray(pulses, float)
            # Validate the original action even when thrust will be unavailable.
            if (
                requested.shape != (12,)
                or not np.isfinite(requested).all()
                or np.any(requested < 0)
                or np.any(requested > CONTROL_DT + 1e-9)
                or np.any((requested > 1e-9) & (requested < MIN_PULSE - 1e-9))
                or np.any(np.abs(requested / DT - np.round(requested / DT)) > 1e-7)
            ):
                raise ValueError("Invalid pulse_s")
            if type(lock) is not bool:
                raise ValueError("lock must be bool")
            if self.world.fuel + FUEL_TOLERANCE_KG < MIN_USABLE_FUEL_KG:
                self._substep(self.world)
                delivered = np.zeros(12)
            else:
                delivered = requested
            self.world.step(delivered, lock, callback=self._substep)
        except Exception:
            self.restore(before)
            raise
        self.actions.append([requested.tolist(), lock])
        self.samples.append(self.world.report())

    def score(self):
        p = self.world.predicates()
        credit = dict(
            aligned=float(p[0]),
            captured=float(p[1]),
            stable_lock=float(self.world.stable >= 2.0 and not self.failure),
        )
        return score(self.contract, credit, self.ticks)

    def snapshot(self):
        return dict(
            world=self.world.snapshot(),
            failure=self.failure,
            failure_time_s=self.failure_time_s,
            fuel_exhausted=self.fuel_exhausted,
            count=len(self.actions),
        )

    def restore(self, state):
        self.world.restore(state["world"])
        self.failure = state["failure"]
        self.failure_time_s = state["failure_time_s"]
        self.fuel_exhausted = state["fuel_exhausted"]
        del self.actions[state["count"] :]
        del self.samples[state["count"] + 1 :]
