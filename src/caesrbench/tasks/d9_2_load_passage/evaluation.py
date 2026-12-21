"""Private, substep-sampled arrival and trajectory predicates (development v1)."""

from dataclasses import dataclass, asdict, replace
from collections import deque
import mujoco as mj
import numpy as np
from .scene import DT
from .geometry import CollisionGeometry


@dataclass(frozen=True)
class Rules:
    goal_low: tuple = (2.0, 2.2)
    goal_high: tuple = (3.0, 3.1)
    min_base_height: float = 0.45
    min_load_height: float = 0.45
    max_tilt: float = 1.0
    min_hand_normal_N: float = 1.0
    max_hand_gap_s: float = 0.10
    max_environment_support_s: float = 0.50
    environment_support_window_s: float = 1.0
    robot_support_weight_fraction: float = 0.10
    load_support_weight_fraction: float = 0.20
    max_nonfoot_ground_s: float = 0.10
    nonfoot_ground_N: float = 10.0
    path_tolerance_m: float = 0.02
    horizon_s: float = 60.0


def geometry_bounds(model, data, ids):
    rotations = data.geom_xmat[ids].reshape(-1, 3, 3)
    centers = data.geom_xpos[ids] + np.einsum(
        "nij,nj->ni", rotations, model.geom_aabb[ids, :3]
    )
    half = np.einsum("nij,nj->ni", np.abs(rotations), model.geom_aabb[ids, 3:])
    return centers - half, centers + half


class Predicates:
    """Pure temporal logic. Failures are sticky and win same-step arrival ties."""

    def __init__(self, rules=Rules(), door_rear=1.15):
        self.door_rear = door_rear
        self.rules = rules
        self.reason = None
        self.door_passed = False
        self.corner_passed = False
        self.first_times = {}
        self.support_history = deque()
        self.support_window = np.zeros(2)
        self.hand_gap = 0.0
        self.support = np.zeros(2)
        self.ground = 0.0
        self.last = {}
        self.last_time = 0.0

    def update(self, s):
        if self.reason:
            return self.reason
        elapsed = s["time_s"] - self.last_time
        if elapsed <= 0 or elapsed > DT + 1e-8:
            raise ValueError("Every physics substep must be evaluated in order")
        self.last_time = s["time_s"]
        r = self.rules
        held = s["hand_normal_N"] >= r.min_hand_normal_N
        self.hand_gap = 0.0 if held else self.hand_gap + elapsed
        self.support = np.where(
            np.asarray(s["support_fraction"])
            > [r.robot_support_weight_fraction, r.load_support_weight_fraction],
            self.support + elapsed,
            0.0,
        )
        active = np.asarray(s["support_fraction"]) > [
            r.robot_support_weight_fraction,
            r.load_support_weight_fraction,
        ]
        self.support_history.append((s["time_s"], elapsed, active))
        self.support_window += elapsed * active
        while (
            self.support_history
            and self.support_history[0][0]
            <= s["time_s"] - r.environment_support_window_s + 1e-10
        ):
            _, duration, flags = self.support_history.popleft()
            self.support_window -= duration * flags
        self.support_window = np.maximum(self.support_window, 0.0)
        self.ground = (
            self.ground + elapsed if s["nonfoot_ground_N"] > r.nonfoot_ground_N else 0.0
        )
        # Any sustained path or contact violation invalidates subsequent arrivals.
        failures = [
            (
                "fallen",
                s["base_height"] < r.min_base_height
                or s["tilt"] > r.max_tilt
                or self.ground + 1e-10 >= r.max_nonfoot_ground_s,
            ),
            (
                "load_dropped",
                s["load_height"] < r.min_load_height or s["load_ground_N"] > 1.0,
            ),
            ("released_load", self.hand_gap + 1e-10 >= r.max_hand_gap_s),
            (
                "environment_support",
                bool(
                    np.any(self.support_window + 1e-10 >= r.max_environment_support_s)
                ),
            ),
            ("outside_passage", not s["inside_passage"]),
        ]
        for reason, failed in failures:
            if failed:
                self.reason = reason
                break
        low = np.asarray(s["low"])
        high = np.asarray(s["high"])
        if self.reason is None and held:
            if low[0] >= self.door_rear:
                self.door_passed = True
            if self.door_passed and low[1] >= 0.6:
                self.corner_passed = True
            if self.door_passed:
                self.first_times.setdefault("door", s["time_s"])
            if self.corner_passed:
                self.first_times.setdefault("corner", s["time_s"])
        arrival = bool(
            self.reason is None
            and held
            and self.door_passed
            and self.corner_passed
            and np.all(low[:2] >= r.goal_low)
            and np.all(high[:2] <= r.goal_high)
        )
        credits = {
            "door": self.door_passed,
            "corner": self.corner_passed,
            "arrival": arrival,
        }
        self.last = dict(
            s,
            hand_gap_s=self.hand_gap,
            support_duration_s=self.support.tolist(),
            support_window_s=self.support_window.tolist(),
            credits=credits,
            termination_reason=self.reason,
        )
        return self.reason


class Monitor:
    def __init__(self, world, rules=Rules()):
        self.world = world
        self.logic = Predicates(
            replace(
                rules,
                goal_low=(2.0, world.spec.goal_y - 0.45),
                goal_high=(3.0, world.spec.goal_y + 0.45),
            ),
            door_rear=world.spec.door_x + 0.10,
        )
        m = world.model
        self.geometry = mj.MjData(
            m
        )  # Kinematics only; never alters the simulated data.
        self.ids = np.flatnonzero(
            (m.geom_bodyid != 0) & ((m.geom_contype | m.geom_conaffinity) != 0)
        )
        self.shapes = CollisionGeometry(m, self.ids)
        self.entity_shapes = {
            name: CollisionGeometry(
                m,
                np.array(
                    [
                        g
                        for g in self.ids
                        if (m.geom(g).name == "load_surface") == (name == "box")
                    ]
                ),
            )
            for name in ("robot", "box")
        }
        self.ground = m.geom("ground").id
        self.load = m.geom("load_surface").id
        self.feet = {m.body(s + "_ankle_roll_link").id for s in ("left", "right")}
        self.hands = {
            b
            for b in range(m.nbody)
            if any(x in m.body(b).name for x in ("wrist_yaw", "hand_"))
        }
        self.environment = {
            g
            for g in range(m.ngeom)
            if m.geom_bodyid[g] == 0 and (m.geom_contype[g] or m.geom_conaffinity[g])
        }
        self.weights = (
            np.array([world.metadata()["robot_mass_kg"], world.spec.mass]) * 9.81
        )
        self.peak_support = np.zeros(2)
        self.max_support_duration = np.zeros(2)

    def __call__(self, world):
        m, d = world.model, world.data
        r = self.logic.rules
        self.geometry.qpos[:] = d.qpos
        mj.mj_kinematics(m, self.geometry)
        lo, hi, inside = self.shapes.measure(
            self.geometry,
            world.spec.turn_sign,
            world.spec.corridor_end,
            r.path_tolerance_m,
        )
        support = np.zeros(2)
        hand = 0.0
        ground = 0.0
        load_ground = 0.0
        for j, c in enumerate(d.contact):
            if c.dist > 0:
                continue
            a, b = map(int, c.geom)
            f = np.zeros(6)
            mj.mj_contactForce(m, d, j, f)
            normal = max(0.0, float(f[0]))
            if self.load in (a, b):
                other = b if a == self.load else a
                if int(m.geom_bodyid[other]) in self.hands:
                    hand += normal
                if other == self.ground:
                    load_ground += normal
            if self.ground in (a, b):
                other = b if a == self.ground else a
                if other != self.load and int(m.geom_bodyid[other]) not in self.feet:
                    ground += normal
            if a in self.environment or b in self.environment:
                env = a if a in self.environment else b
                other = b if env == a else a
                if env == self.ground and other != self.load:
                    continue
                sign = 1.0 if env == a else -1.0
                support[int(other == self.load)] += max(
                    0.0, float((c.frame.reshape(3, 3).T @ f[:3])[2]) * sign
                )
        quat = d.qpos[3:7]
        up = 1 - 2 * (quat[1] ** 2 + quat[2] ** 2)
        sample = dict(
            time_s=float(d.time),
            base_height=float(d.qpos[2]),
            load_height=float(self.geometry.body("load_box").xpos[2]),
            tilt=float(np.arccos(np.clip(up, -1, 1))),
            hand_normal_N=hand,
            support_fraction=(support / self.weights).tolist(),
            nonfoot_ground_N=ground,
            load_ground_N=load_ground,
            inside_passage=bool(inside),
            low=lo.min(axis=0).tolist(),
            high=hi.max(axis=0).tolist(),
        )
        if not inside:
            sample["outside_entities"] = [
                name
                for name, shapes in self.entity_shapes.items()
                if not shapes.measure(
                    self.geometry,
                    world.spec.turn_sign,
                    world.spec.corridor_end,
                    r.path_tolerance_m,
                )[2]
            ]
        result = self.logic.update(sample)
        self.peak_support = np.maximum(self.peak_support, support)
        self.max_support_duration = np.maximum(
            self.max_support_duration, self.logic.support
        )
        return bool(result)

    def report(self):
        return dict(
            rules=asdict(self.logic.rules),
            milestone_first_times_s=self.logic.first_times,
            last=self.logic.last,
            peak_environment_support_N=self.peak_support.tolist(),
            max_environment_support_duration_s=self.max_support_duration.tolist(),
        )
