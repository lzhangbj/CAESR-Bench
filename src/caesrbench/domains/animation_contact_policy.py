"""Public D2.2 curve/resource limits, independent of reference motion."""
import math
import numpy as np
from .animated_scene import interpolate

VERSION = 'd2.2-bounded-curves-v1'
MAX_KNOTS_PER_TARGET = 4096
MAX_SCAN_SAMPLES = 20000


def scan_schedule(capture, assets):
    knots = sorted({t for b in capture['bindings'] for t in b['times']})
    radii = {aid: float(np.linalg.norm(np.asarray([v for m in a['scene']['meshes'] for v in m['vertices']]), axis=1).max())
             for aid, a in assets.items()}
    yield knots[0]
    for lo, hi in zip(knots, knots[1:]):
        travel = 0.
        for b in capture['bindings']:
            p, q, _ = interpolate(b, lo)
            r, s, _ = interpolate(b, hi)
            arc = 2 * math.acos(min(1., abs(float(np.dot(q, s)))))
            travel = max(travel, math.dist(p, r) + radii[b['asset_id']] * arc)
        steps = max(1, math.ceil((hi-lo)*240), math.ceil(2*travel/.001))
        for i in range(1, steps+1):
            yield hi if i == steps else lo+(hi-lo)*(i/steps)


def validate_motion_budget(capture, assets):
    if any(len(b['times']) > MAX_KNOTS_PER_TARGET for b in capture['bindings']):
        raise ValueError('D2.2 motion exceeds 4096 knots per target')
    for count, _ in enumerate(scan_schedule(capture, assets), 1):
        if count > MAX_SCAN_SAMPLES:
            raise ValueError('D2.2 motion exceeds the disclosed 20000-sample contact scan budget')
    return count
