"""Pure geometry for render-only belts. Absolute encoder phase supports replay/rewind."""

import numpy as np
from functools import lru_cache

BELTS = (
    "left_track",
    "right_track",
    "front_left_flipper",
    "rear_left_flipper",
    "front_right_flipper",
    "rear_right_flipper",
)


@lru_cache(maxsize=6)
def profile(name):
    main = name.endswith("track")
    centers = (
        [(-0.25, 0.01855, 0.089), (0.25, 0.01855, 0.089)]
        if main
        else [(0, 0, 0.089), (0.33 if "left" in name else -0.33, 0, 0.029)]
    )
    points = sorted(
        set(
            (x + r * np.cos(t), z + r * np.sin(t))
            for x, z, r in centers
            for t in np.linspace(0, 2 * np.pi, 64, endpoint=False)
        )
    )

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    halves = []
    for seq in (points, points[::-1]):
        h = []
        for p in seq:
            while len(h) > 1 and cross(h[-2], h[-1], p) <= 0:
                h.pop()
            h.append(p)
        halves.append(h[:-1])
    path = np.array(halves[0] + halves[1])
    delta = np.roll(path, -1, axis=0) - path
    lengths = np.linalg.norm(delta, axis=1)
    arc = np.r_[0, np.cumsum(lengths)]
    return path, delta / lengths[:, None], arc, 0.097 if main else 0.04981


def tread_vertices(name, displacement):
    path, tangent, arc, width = profile(name)
    count = round(arc[-1] / 0.027)
    s = (np.arange(count) * arc[-1] / count + float(displacement)) % arc[-1]
    idx = np.minimum(np.searchsorted(arc, s, side="right") - 1, len(path) - 1)
    t = tangent[idx]
    normal = np.column_stack((t[:, 1], -t[:, 0]))
    center = path[idx] + (s - arc[idx])[:, None] * t - 0.004 * normal
    vertices = []
    for along, side, out in [
        (-1, -1, -1),
        (1, -1, -1),
        (1, 1, -1),
        (-1, 1, -1),
        (-1, -1, 1),
        (1, -1, 1),
        (1, 1, 1),
        (-1, 1, 1),
    ]:
        xz = center + along * 0.0085 * t + out * 0.0038 * normal
        vertices.append(
            np.column_stack((xz[:, 0], np.full(count, side * width / 2), xz[:, 1]))
        )
    return np.stack(vertices, axis=1).reshape(-1, 3).astype(np.float32)


def tread_faces(count):
    return [
        (8 * i + a, 8 * i + b, 8 * i + c, 8 * i + d)
        for i in range(count)
        for a, b, c, d in [
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]
    ]
