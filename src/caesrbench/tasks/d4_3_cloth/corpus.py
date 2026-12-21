"""Smooth interpolation used by current cloth control trajectories."""

import numpy as np


def smooth(s):
    s = np.clip(s, 0, 1)
    return s * s * s * (10 + s * (-15 + 6 * s))


def profile(s, knots, values):
    s = np.asarray(s)
    v = np.zeros_like(s)
    for a, b, x, y in zip(knots[:-1], knots[1:], values[:-1], values[1:]):
        idx = (s >= a) & (s <= b)
        v[idx] = x + (y - x) * smooth((s[idx] - a) / (b - a))
    return v
