"""V3 scene-review evaluator: variable gate slabs and five checkpoints."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction


import numpy as np
import mujoco as mj

# User-confirmed reference; this is not the episode horizon.
R_TICKS = reference_ticks('D9.4')


def bounds(w, body):
    """Conservative world AABB of actual collision shapes, incl. rotor disks."""
    m, d = w.model, w.data
    lo = np.full(3, np.inf)
    hi = -lo
    for g in np.where(m.geom_bodyid == body)[0]:
        typ = int(m.geom_type[g])
        s = m.geom_size[g]
        rot = d.geom_xmat[g].reshape(3, 3)
        if typ == int(mj.mjtGeom.mjGEOM_SPHERE):
            e = np.full(3, s[0])
        elif typ == int(mj.mjtGeom.mjGEOM_BOX):
            e = np.abs(rot) @ s
        elif typ == int(mj.mjtGeom.mjGEOM_ELLIPSOID):
            e = np.sqrt((rot**2) @ (s**2))
        elif typ == int(mj.mjtGeom.mjGEOM_CAPSULE):
            e = s[0] + s[1] * np.abs(rot[:, 2])
        elif typ == int(mj.mjtGeom.mjGEOM_CYLINDER):
            e = s[0] * np.sqrt(np.maximum(0, 1 - rot[:, 2] ** 2)) + s[1] * np.abs(
                rot[:, 2]
            )
        else:
            raise ValueError("Unvalidated shape")
        lo = np.minimum(lo, d.geom_xpos[g] - e)
        hi = np.maximum(hi, d.geom_xpos[g] + e)
    return lo, hi


def slab_bounds(previous, current, x, half=0.06):
    """Bound the swept AABB within a gate slab, even when a step skips the plane.

    Endpoint AABB interpolation with 1 mm padding. Rotation nonlinearity is bounded
    by the angular sweep padding in Judge.observe; not a mesh CCD assertion.
    """
    plo, phi = previous
    lo, hi = current
    lower, upper = 0.0, 1.0
    # hi_x(u)>=slab_left and lo_x(u)<=slab_right
    for v0, v1 in [
        (phi[0] - (x - half), hi[0] - (x - half)),
        ((x + half) - plo[0], (x + half) - lo[0]),
    ]:
        if v0 < 0 and v1 < 0:
            return None
        if v0 < 0:
            lower = max(lower, -v0 / (v1 - v0))
        if v1 < 0:
            upper = min(upper, -v0 / (v1 - v0))
    if lower > upper:
        return None
    a = plo + (lo - plo) * lower
    b = plo + (lo - plo) * upper
    c = phi + (hi - phi) * lower
    e = phi + (hi - phi) * upper
    return np.minimum(a, b), np.maximum(c, e)


class Judge:
    def __init__(self, w):
        self.previous = {b: bounds(w, b) for b in (w.drone, w.load)}
        self.checkpoints = [False] * 3
        self.progress = {b: 0 for b in self.previous}
        self.invalid = []
        self.events = []
        self.window = []
        self.release_valid = False
        self.min_clearance = np.inf
        self.previous_rope = np.array(
            [w.data.site_xpos[w.hook], w.data.site_xpos[w.load_hook]]
        )

    def fail(self, reason):
        if reason not in self.invalid:
            self.invalid.append(reason)

    def support(self, w):
        names = {w.model.geom("platform").id, w.model.geom("cargo").id}
        return any(
            set(map(int, c.geom)) == names and c.dist < 0.001 for c in w.data.contact
        )

    def placement(self, w):
        lo, hi = bounds(w, w.load)
        return bool(
            lo[0] >= w.c.platform_x - 0.5
            and hi[0] <= w.c.platform_x + 0.5
            and lo[1] >= w.c.platform_y - 0.5
            and hi[1] <= w.c.platform_y + 0.5
            and self.support(w)
        )

    def before_release(self, w):
        self.release_valid = (
            all(v == 3 for v in self.progress.values())
            and not self.invalid
            and self.placement(w)
        )
        if not self.release_valid:
            self.fail("release_before_valid_route_and_supported_placement")
        self.events.append(
            dict(type="release", t=float(w.data.time), valid=self.release_valid)
        )

    def observe(self, w):
        d = w.data
        for b in self.previous:
            current = bounds(w, b)
            prev = self.previous[b]
            adr = 0 if b == w.drone else 6
            pad = (
                0.001
                + (0.65 if b == w.drone else 0.27)
                * np.linalg.norm(d.qvel[adr + 3 : adr + 6])
                * w.c.dt
            )
            for i, (x, y) in enumerate(zip(w.c.gate_x, w.c.gate_y)):
                swept = slab_bounds(prev, current, x)
                if swept is not None:
                    lo, hi = swept
                    clearance = (
                        min(
                            lo[1] - y + w.c.gate_width[i] / 2,
                            y + w.c.gate_width[i] / 2 - hi[1],
                            lo[2] - w.c.gate_bottom[i],
                            w.c.gate_bottom[i] + w.c.gate_height[i] - hi[2],
                        )
                        - pad
                    )
                    self.min_clearance = min(self.min_clearance, clearance)
                    if clearance < 0:
                        self.fail(f"{w.model.body(b).name}_gate_{i+1}_outside_aperture")
                if prev[0][0] <= x + 0.06 and current[0][0] > x + 0.06:
                    if w.released:
                        self.fail("crossing_after_release")
                    if self.progress[b] != i:
                        self.fail("out_of_order_crossing")
                    else:
                        self.progress[b] += 1
                        self.events.append(
                            dict(
                                type="gate",
                                body=w.model.body(b).name,
                                gate=i + 1,
                                t=float(d.time),
                            )
                        )
                if (
                    prev[1][0] >= x - 0.06
                    and current[1][0] < x - 0.06
                    and self.progress[b] > i
                ):
                    self.fail("reverse_crossing_after_completed_gate")
            self.previous[b] = current
        # The declared massless straight-line cable envelope (also while slack).
        # Convex hull of previous/current endpoints conservatively encloses its
        # linearly swept segment; edge-plane intersections bound the aperture slice.
        endpoints = np.array([d.site_xpos[w.hook], d.site_xpos[w.load_hook]])
        if not w.released:
            points = np.concatenate([self.previous_rope, endpoints])
            xmin = points[:, 0].min()
            xmax = points[:, 0].max()
            for i, (x, y) in enumerate(zip(w.c.gate_x, w.c.gate_y)):
                if xmax < x - 0.065 or xmin > x + 0.065:
                    continue
                for plane in [x - 0.065, x, x + 0.065]:
                    for a in range(4):
                        for b in range(a + 1, 4):
                            delta = points[b] - points[a]
                            if abs(delta[0]) < 1e-12:
                                candidates = (
                                    [points[a], points[b]]
                                    if abs(points[a, 0] - plane) < 1e-10
                                    else []
                                )
                            else:
                                u = (plane - points[a, 0]) / delta[0]
                                candidates = (
                                    [points[a] + u * delta] if 0 <= u <= 1 else []
                                )
                            for p in candidates:
                                if (
                                    abs(p[1] - y) > w.c.gate_width[i] / 2 - 0.005
                                    or not w.c.gate_bottom[i] + 0.005
                                    <= p[2]
                                    <= w.c.gate_bottom[i] + w.c.gate_height[i] - 0.005
                                ):
                                    self.fail("cable_swept_envelope_gate_intersection")
        for i in range(3):
            if (
                not self.invalid
                and not w.released
                and all(v > i for v in self.progress.values())
            ):
                self.checkpoints[i] = True
        self.previous_rope = endpoints
        if not np.isfinite(d.qpos).all():
            raise RuntimeError("Nonfinite simulator state")

    def sample(self, w):
        d = w.data
        placed = self.placement(w)
        cargoR = d.xmat[w.load].reshape(3, 3)
        stable = (
            placed
            and np.linalg.norm(d.qvel[6:9]) < 0.05
            and np.linalg.norm(d.qvel[9:12]) < 0.1
            and cargoR[2, 2] > np.cos(np.deg2rad(10))
        )
        lo, hi = bounds(w, w.drone)
        safe = (
            lo[2] > 0.5 + 1.8
            and np.linalg.norm(d.qpos[:2] - [w.c.platform_x, w.c.platform_y]) < 1
            and np.linalg.norm(d.qvel[:3]) < 0.15
            and np.linalg.norm(d.qvel[3:6]) < 0.2
        )
        self.window.append((float(d.time), placed, stable, bool(safe)))
        self.window = [x for x in self.window if x[0] >= d.time - 2.000001]

    def result(self, w):
        route = all(v == 3 for v in self.progress.values()) and not self.invalid
        placed = bool(self.window and self.window[-1][1] and route)
        detached = placed and w.released and self.release_valid
        full_window = bool(
            self.window and self.window[-1][0] - self.window[0][0] >= 1.9999
        )
        stable = detached and full_window and all(x[2] for x in self.window)
        clear = stable and all(x[3] for x in self.window)
        goals = [*self.checkpoints, placed, clear]
        success = all(goals) and route
        score = (
            10 * sum(self.checkpoints)
            + 15 * placed
            + 15 * clear
            + 40 * efficiency_fraction(success,w.tick,R_TICKS)
        )
        return dict(
            score=score,
            success=success,
            subgoals=goals,
            route_valid=route,
            invalid_reasons=self.invalid,
            events=self.events,
            min_gate_clearance_m=(
                float(self.min_clearance) if np.isfinite(self.min_clearance) else None
            ),
            ticks=w.tick,
        )
