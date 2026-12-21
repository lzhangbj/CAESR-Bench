"""Public D2.1 motion contract; no reference poses or evaluator dependencies."""
import heapq
import math
import numpy as np
from .animated_scene import interpolate

MAX_KNOTS_PER_TARGET = 4096
MODEL_POSITION_TOLERANCE_M = 1e-6
MODEL_ROTATION_TOLERANCE_DEG = 0.001


def rotation_error(a, b):
    """Stable physical angle in degrees; invariant to quaternion signs."""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    a = a / np.linalg.norm(a, axis=-1, keepdims=True)
    b = b / np.linalg.norm(b, axis=-1, keepdims=True)
    b = np.where(np.sum(a * b, axis=-1, keepdims=True) < 0, -b, b)
    return np.degrees(4 * np.arctan2(np.linalg.norm(a - b, axis=-1),
                                    np.linalg.norm(a + b, axis=-1)))


def breaks(*sequences):
    """Merge sorted knots without constructing an unbounded union set."""
    previous = None
    for t in heapq.merge(*sequences):
        if previous is None or t != previous:
            yield t
            previous = t


def segments(*sequences):
    iterator = iter(breaks(*sequences))
    previous = next(iterator)
    for t in iterator:
        yield previous, t
        previous = t


def motion_model_check(capture, public_times):
    """Check the declared public-time interpolant, allowing redundant knots.

    Linear translation needs endpoint checks. On each common segment, both
    rotations follow a shortest arc. Interior checks also distinguish the two
    possible half-turn paths. The tolerance covers the SDK's small-angle NLERP.
    """
    if (len(public_times) < 2 or list(public_times) != sorted(set(public_times))
            or [public_times[0], public_times[-1]] != capture['interval']):
        raise ValueError('D2.1 public timestamps must strictly increase and span the interval')
    excessive = {b['target_id']: len(b['times']) for b in capture['bindings']
                 if len(b['times']) > MAX_KNOTS_PER_TARGET}
    if excessive:
        return dict(valid=False, reason='knot_limit_exceeded',
                    max_knots_per_target=MAX_KNOTS_PER_TARGET, knot_counts=excessive)
    result = {}
    for binding in capture['bindings']:
        states = [interpolate(binding, t) for t in public_times]
        canonical = dict(binding, times=list(public_times),
                         translations=[p for p, q, j in states],
                         quaternions=[q for p, q, j in states])
        max_position = max_rotation = 0.0
        for lo, hi in segments(binding['times'], public_times):
            for t in (lo, lo + (hi-lo)/4, lo + (hi-lo)/2, lo + 3*(hi-lo)/4, hi):
                p, q, _ = interpolate(binding, t)
                cp, cq, _ = interpolate(canonical, t)
                max_position = max(max_position, math.dist(p, cp))
                max_rotation = max(max_rotation, float(rotation_error(q, cq)))
        result[binding['target_id']] = dict(position_deviation_m=max_position,
                                             rotation_deviation_deg=max_rotation)
    return dict(valid=all(v['position_deviation_m'] <= MODEL_POSITION_TOLERANCE_M and
                          v['rotation_deviation_deg'] <= MODEL_ROTATION_TOLERANCE_DEG
                          for v in result.values()), per_target=result,
                position_tolerance_m=MODEL_POSITION_TOLERANCE_M,
                rotation_tolerance_deg=MODEL_ROTATION_TOLERANCE_DEG)

