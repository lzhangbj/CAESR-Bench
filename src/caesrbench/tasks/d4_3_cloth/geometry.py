"""Discrete nonadjacent triangle proximity and proper intersection diagnostics."""

import json, sys, time
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from numba import njit


@njit(cache=True)
def dot(a, b):
    return np.dot(a, b)


@njit(cache=True)
def segment_distance(a, b, c, d):
    u = b - a
    v = d - c
    w = a - c
    aa = dot(u, u)
    bb = dot(u, v)
    cc = dot(v, v)
    dd = dot(u, w)
    ee = dot(v, w)
    den = aa * cc - bb * bb
    s = 0.0 if den < 1e-24 else min(1.0, max(0.0, (bb * ee - cc * dd) / den))
    t = (bb * s + ee) / max(cc, 1e-30)
    if t < 0:
        t = 0.0
        s = min(1.0, max(0.0, -dd / max(aa, 1e-30)))
    elif t > 1:
        t = 1.0
        s = min(1.0, max(0.0, (bb - dd) / max(aa, 1e-30)))
    q = w + s * u - t * v
    return dot(q, q)


@njit(cache=True)
def point_triangle(p, a, b, c):
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = dot(ab, ap)
    d2 = dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return dot(ap, ap)
    bp = p - b
    d3 = dot(ab, bp)
    d4 = dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return dot(bp, bp)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        q = ap - (d1 / max(d1 - d3, 1e-30)) * ab
        return dot(q, q)
    cp = p - c
    d5 = dot(ab, cp)
    d6 = dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return dot(cp, cp)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        q = ap - (d2 / max(d2 - d6, 1e-30)) * ac
        return dot(q, q)
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
        q = bp - ((d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-30)) * (c - b)
        return dot(q, q)
    den = va + vb + vc
    if abs(den) < 1e-30:
        return min(
            segment_distance(p, p, a, b),
            segment_distance(p, p, b, c),
            segment_distance(p, p, c, a),
        )
    q = ap - (vb / den) * ab - (vc / den) * ac
    return dot(q, q)


@njit(cache=True)
def crosses(p, q, a, b, c):
    direction = q - p
    e1 = b - a
    e2 = c - a
    h = np.cross(direction, e2)
    det = dot(e1, h)
    if abs(det) < 1e-14:
        return False
    inv = 1 / det
    s = p - a
    u = inv * dot(s, h)
    if u < 1e-9 or u > 1 - 1e-9:
        return False
    r = np.cross(s, e1)
    v = inv * dot(direction, r)
    if v < 1e-9 or u + v > 1 - 1e-9:
        return False
    t = inv * dot(e2, r)
    return t > 1e-9 and t < 1 - 1e-9


@njit(cache=True)
def narrow(tri, faces, pairs, cutoff):
    minimum = cutoff
    near = 0
    cross = 0
    pair = np.array([-1, -1])
    native_band = 0
    for k in range(len(pairs)):
        i, j = pairs[k]
        shared = False
        for u in range(3):
            for v in range(3):
                if faces[i, u] == faces[j, v]:
                    shared = True
        if shared:
            continue
        a = tri[i]
        b = tri[j]
        discard = False
        for axis in range(3):
            if (
                max(a[:, axis]) < min(b[:, axis]) - cutoff
                or max(b[:, axis]) < min(a[:, axis]) - cutoff
            ):
                discard = True
        if discard:
            continue
        hit = False
        for u in range(3):
            if crosses(a[u], a[(u + 1) % 3], b[0], b[1], b[2]) or crosses(
                b[u], b[(u + 1) % 3], a[0], a[1], a[2]
            ):
                hit = True
        if hit:
            cross += 1
        d = 0.0 if hit else cutoff * cutoff
        if not hit:
            for u in range(3):
                d = min(
                    d,
                    point_triangle(a[u], b[0], b[1], b[2]),
                    point_triangle(b[u], a[0], a[1], a[2]),
                )
                for v in range(3):
                    d = min(
                        d, segment_distance(a[u], a[(u + 1) % 3], b[v], b[(v + 1) % 3])
                    )
        distance = np.sqrt(max(d, 0.0))
        if distance < cutoff:
            near += 1
            if distance < 0.0037:
                native_band += 1
            if distance < minimum:
                minimum = distance
                pair[0] = i
                pair[1] = j
    return minimum, near, cross, pair, native_band


def audit(path, rest, output):
    started = time.monotonic()
    z = np.load(path)
    pos = z["positions"]
    times = z["times_s"]
    faces = rest["faces"]
    restarea = rest["rest_areas"]
    edges = np.unique(
        np.sort(
            np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]),
            axis=1,
        ),
        axis=0,
    )
    lengths = np.linalg.norm(
        rest["positions"][edges[:, 0]] - rest["positions"][edges[:, 1]], axis=-1
    )
    rows = []
    minarea = 1.0
    maxedge = 0.0
    for n, x in enumerate(pos):
        tri = x[faces]
        centers = tri.mean(axis=1)
        radius = np.linalg.norm(tri - centers[:, None], axis=-1).max()
        pairs = cKDTree(centers).query_pairs(2 * radius + 0.006, output_type="ndarray")
        gap, count, cross, pair, band = narrow(tri, faces, pairs, 0.006)
        area = 0.5 * np.linalg.norm(
            np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=-1
        )
        minarea = min(minarea, float((area / restarea).min()))
        maxedge = max(
            maxedge,
            float(
                (
                    np.linalg.norm(x[edges[:, 0]] - x[edges[:, 1]], axis=-1) / lengths
                ).max()
            ),
        )
        if count:
            rows.append(
                dict(
                    frame=n,
                    time_s=float(times[n]),
                    min_gap_m=float(gap),
                    pairs_within_6mm=int(count),
                    pairs_within_3_7mm=int(band),
                    proper_crossings=int(cross),
                    closest_triangles=pair.tolist(),
                )
            )
        if n % 100 == 0:
            print(path.parent.name, n, len(pos), flush=True)
    report = dict(
        source=str(path),
        frames=len(pos),
        dt_s=float(times[1] - times[0]),
        finite=bool(np.isfinite(pos).all()),
        minimum_area_ratio=minarea,
        maximum_edge_ratio=maxedge,
        frames_with_proper_crossings=sum(r["proper_crossings"] > 0 for r in rows),
        frames_with_gap_below_3_7mm=sum(r["pairs_within_3_7mm"] > 0 for r in rows),
        minimum_nonadjacent_gap_m=min([r["min_gap_m"] for r in rows], default=None),
        near_frames=rows,
        wall_seconds=time.monotonic() - started,
        limitations="Discrete sampled steps only. Shared-vertex triangles excluded. Proper crossing test excludes coplanar/edge-touch cases, covered as proximity only. 3.7 mm = 2*1 mm thickness radius + 1.7 mm barrier distance, a candidate activation band, not an active contact count. No native force query.",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")

