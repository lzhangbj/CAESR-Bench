"""Collision-shape containment; broad boxes never stand in for solid geometry."""

import itertools
import mujoco as mj
import numpy as np
from scipy.spatial import ConvexHull
from scipy.optimize import minimize_scalar


def clipped_max_y(vertices, x_limit):
    """Exact support of a polytope clipped by x <= x_limit (including edges)."""
    a = vertices[vertices[:, 0] <= x_limit]
    b = vertices[vertices[:, 0] > x_limit]
    if not len(a):
        return -np.inf
    value = float(a[:, 1].max())
    if len(b):
        f = (x_limit - a[:, 0, None]) / (b[None, :, 0] - a[:, 0, None])
        value = max(
            value, float((a[:, 1, None] + f * (b[None, :, 1] - a[:, 1, None])).max())
        )
    return value


class CollisionGeometry:
    def __init__(self, model, ids):
        self.model = model
        self.ids = ids
        self.vertices = {}
        for g in ids:
            kind = model.geom_type[g]
            if kind == mj.mjtGeom.mjGEOM_MESH:
                mesh = model.geom_dataid[g]
                i = model.mesh_vertadr[mesh]
                v = model.mesh_vert[i : i + model.mesh_vertnum[mesh]].astype(float)
                self.vertices[g] = v[ConvexHull(v).vertices]
            elif kind == mj.mjtGeom.mjGEOM_BOX:
                self.vertices[g] = (
                    np.array(list(itertools.product((-1, 1), repeat=3)))
                    * model.geom_size[g]
                )
            elif kind not in (
                mj.mjtGeom.mjGEOM_SPHERE,
                mj.mjtGeom.mjGEOM_CAPSULE,
                mj.mjtGeom.mjGEOM_CYLINDER,
                mj.mjtGeom.mjGEOM_ELLIPSOID,
            ):
                raise ValueError(f"Unsupported moving collision shape: {kind}")

        self.poly_ids = np.array(list(self.vertices), dtype=int)
        self.poly_slots = np.array(
            [int(np.flatnonzero(ids == g)[0]) for g in self.poly_ids]
        )
        self.counts = np.array(
            [len(self.vertices[g]) for g in self.poly_ids], dtype=int
        )
        self.starts = np.r_[0, np.cumsum(self.counts)[:-1]].astype(int)
        self.flat = (
            np.concatenate(list(self.vertices.values()))
            if len(self.vertices)
            else np.empty((0, 3))
        )
        self.point_ids = np.repeat(self.poly_ids, self.counts)

    def support(self, g, rotation, center, direction):
        d = rotation.T @ direction
        s = self.model.geom_size[g]
        kind = self.model.geom_type[g]
        if g in self.vertices:
            r = np.max(self.vertices[g] @ d)
        elif kind == mj.mjtGeom.mjGEOM_SPHERE:
            r = s[0] * np.linalg.norm(d)
        elif kind == mj.mjtGeom.mjGEOM_CAPSULE:
            r = s[0] * np.linalg.norm(d) + s[1] * abs(d[2])
        elif kind == mj.mjtGeom.mjGEOM_CYLINDER:
            r = s[0] * np.linalg.norm(d[:2]) + s[1] * abs(d[2])
        else:
            r = np.linalg.norm(s * d)
        return float(center @ direction + r)

    def measure(self, data, sign, end, tolerance):
        inside = True
        reflect = np.diag([1, sign, 1])
        m = self.model
        rotations = data.geom_xmat.reshape(-1, 3, 3)
        points = (
            np.einsum("nij,nj->ni", rotations[self.point_ids], self.flat)
            + data.geom_xpos[self.point_ids]
        )
        points[:, 1] *= sign
        low = np.empty((len(self.ids), 3))
        high = np.empty_like(low)
        if len(self.poly_ids):
            low[self.poly_slots] = np.minimum.reduceat(points, self.starts, axis=0)
            high[self.poly_slots] = np.maximum.reduceat(points, self.starts, axis=0)
        spans = {
            g: (start, start + count)
            for g, start, count in zip(self.poly_ids, self.starts, self.counts)
        }
        for slot, g in enumerate(self.ids):
            if g in self.vertices:
                continue
            rotation = rotations[g]
            center = data.geom_xpos[g].copy()
            center[1] *= sign
            size = m.geom_size[g]
            kind = m.geom_type[g]
            if kind == mj.mjtGeom.mjGEOM_SPHERE:
                extent = np.full(3, size[0])
            elif kind == mj.mjtGeom.mjGEOM_CAPSULE:
                extent = size[0] + size[1] * np.abs(rotation[:, 2])
            elif kind == mj.mjtGeom.mjGEOM_CYLINDER:
                extent = size[0] * np.linalg.norm(rotation[:, :2], axis=1) + size[
                    1
                ] * np.abs(rotation[:, 2])
            else:
                extent = np.linalg.norm(rotation * size, axis=1)
            low[slot] = center - extent
            high[slot] = center + extent
        if (
            np.any(low[:, 0] < -0.8 - tolerance)
            or np.any(high[:, 0] > 3.1 + tolerance)
            or np.any(low[:, 1] < -0.6 - tolerance)
            or np.any(high[:, 1] > end + tolerance)
        ):
            inside = False
        cut = 1.9 - tolerance
        ceiling = 0.6 + tolerance
        for slot in np.flatnonzero((low[:, 0] < cut) & (high[:, 1] > ceiling)):
            g = self.ids[slot]
            l = low[slot]
            h = high[slot]
            rotation = reflect @ rotations[g]
            center = reflect @ data.geom_xpos[g]
            v = points[slice(*spans[g])] if g in spans else None
            if (
                l[0] < -0.8 - tolerance
                or h[0] > 3.1 + tolerance
                or l[1] < -0.6 - tolerance
                or h[1] > end + tolerance
            ):
                inside = False
            cut = 1.9 - tolerance
            ceiling = 0.6 + tolerance
            if l[0] < cut and h[1] > ceiling:
                if v is not None:
                    maximum = clipped_max_y(v, cut)
                else:
                    # Convex support dual for intersection with x <= cut.
                    # Each objective value is a certified upper bound on y.
                    def objective(lam):
                        return (
                            self.support(
                                g, rotation, center, np.array([-lam, 1.0, 0.0])
                            )
                            + lam * cut
                        )

                    upper = 1.0
                    while upper < 1e8 and objective(upper) < objective(upper / 2):
                        upper *= 2
                    result = minimize_scalar(
                        objective,
                        bounds=(0.0, upper),
                        method="bounded",
                        options={"xatol": 1e-12},
                    )
                    maximum = min(objective(0.0), result.fun)
                if maximum > ceiling + 1e-9:
                    inside = False
        return low, high, inside
