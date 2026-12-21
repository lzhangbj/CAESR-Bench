"""D2.2 acquisition candidates and explicit ambiguity diagnostics.

Schedules are fixed before agent evaluation. Reduced inputs are experimental,
not a verified minimum. Diagnostics may reject a schedule but never certify
image-only recovery merely by interpolating privileged reference poses.
"""
from copy import deepcopy
from itertools import combinations

import numpy as np

TIMES = (0., .50, .62, .80, 1., 1.25, 1.60, 3.)
FULL_TIMES = (0., .10, .20, .30, .40, .50, .60, .70, .80, .90, 1., 1.10,
              1.20, 1.30, 1.40, 1.50, 1.60, 1.70, 1.80, 1.90, 2., 2.10,
              2.20, 2.30, 2.40, 2.50, 2.60, 2.70, 2.80, 2.90, 2.95, 3.)
# Frozen after the 256-pixel, variant-0 studio visibility audit: the overhead
# view loses domino coverage, so the opposing obliques win at all eight times.
# Other scene variants require their own audited schedule before adoption.
PAIRS = ((0, 1),) * 8
PROFILES = ('full96', 'three_view24', 'sparse16')


def schedule(profile='sparse16', *, pairs=None):
    if profile not in PROFILES:
        raise ValueError('Unknown D2.2 acquisition profile')
    times = FULL_TIMES if profile == 'full96' else TIMES
    selected = PAIRS if pairs is None else pairs
    if len(selected) != len(TIMES) or any(len(pair) != 2 or len(set(pair)) != 2 or
            any(type(v) is not int or v not in (0, 1, 2) for v in pair) for pair in selected):
        raise ValueError('Each sparse exposure requires two distinct existing cameras')
    return [{'time': t, 'views': list(selected[i]) if profile == 'sparse16' else [0, 1, 2]}
            for i, t in enumerate(times)]


def apply_contract(contract, profile, *, pairs=None):
    from .d22_studio import PHYSICS_PRIORS
    result = deepcopy(contract)
    rows = schedule(profile, pairs=pairs)
    result['observation_profile'] = 'd2.2-acquisition-' + profile + '-v1'
    result['public_times'] = [row['time'] for row in rows]
    result['motion_policy']['public_times'] = result['public_times'][:]
    result['physics_priors'] = deepcopy(PHYSICS_PRIORS)
    result['acquisition'] = {'version': 'd2.2-sparse-acquisition-v1', 'profile': profile,
        'schedule': rows, 'adopted': False, 'verified_minimum': False,
        'qualification_required': ['visibility', 'full_input_recovery_comparison',
                                   'geometry_ambiguity', 'intermediate_motion_ambiguity', 'contact_timing_ambiguity']}
    return result


def select_pairs(visibility, directions):
    """Deterministic design-time choice from measured target visibility.

    visibility: [time, camera, target] visible pixel counts. Favor the worst
    target's two-view support, then complementary viewing directions. Receipt
    retains every pair's support so choices can be reviewed and frozen.
    """
    visibility = np.asarray(visibility)
    directions = np.asarray(directions, dtype=float)
    if visibility.shape != (8, 3, 10) or not np.isfinite(visibility).all() or (visibility < 0).any():
        raise ValueError('Expected nonnegative visibility for eight times, three cameras, ten targets')
    if directions.shape != (3, 3) or not np.isfinite(directions).all() or (np.linalg.norm(directions, axis=1) == 0).any():
        raise ValueError('Expected three finite nonzero viewing directions')
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    receipt, chosen = [], []
    for i, t in enumerate(TIMES):
        candidates = []
        for a, b in combinations(range(3), 2):
            both = np.minimum(visibility[i, a], visibility[i, b])
            union = visibility[i, a] + visibility[i, b]
            complement = float(1 - abs(np.dot(directions[a], directions[b])))
            key = (int((both > 0).sum()), float(both.min()),
                   float(np.log1p(both).sum()) + complement, float(union.sum()))
            candidates.append({'views': [a, b], 'two_view_visible_targets': key[0],
                'minimum_two_view_pixels': key[1], 'selection_score': list(key),
                'visible_pixels': visibility[i, [a, b]].tolist()})
        best = max(candidates, key=lambda candidate: candidate['selection_score'])
        chosen.append(best['views'])
        receipt.append({'time': t, 'selected': best['views'], 'candidates': candidates})
    return chosen, receipt


def contact_brackets(events, rows, *, timing_scale=.03):
    """Expose timing uncertainty from sampling; not a physics identifiability proof."""
    times = sorted({row['time'] for row in rows})
    result = []
    for event in events:
        t = event['time']
        before = max((v for v in times if v <= t), default=None)
        after = min((v for v in times if v >= t), default=None)
        width = None if before is None or after is None else after-before
        result.append({'pair': event['pair'], 'reference_time': t, 'bracket': [before, after],
                       'width_seconds': width, 'wider_than_timing_scale': width is None or width > timing_scale+1e-12})
    return result


def time_warp(capture, observation_times, *, fraction=.65):
    """Competing authored animation exactly agreeing at all public timestamps.

    A smooth monotone time warp shifts unobserved events without changing any
    observed world state. This is a privileged ambiguity control, NOT an
    image-only baseline or a physically simulated alternative.
    """
    if not 0 < fraction < .95:
        raise ValueError('Warp fraction must be in (0, .95)')
    from caesrbench.domains.animated_scene import interpolate
    result = deepcopy(capture)
    times = np.asarray(sorted(set(observation_times)), dtype=float)
    if len(times) < 2 or times[0] != capture['interval'][0] or times[-1] != capture['interval'][1]:
        raise ValueError('Observation times must bracket the whole episode')
    def inverse(value):
        if value in times:
            return float(value)
        i = max(0, min(len(times)-2, int(np.searchsorted(times, value))-1))
        a, b = times[i:i+2]
        # warp(u) = u + f*sin(2*pi*u)/(2*pi); derivative stays positive.
        target = (value-a)/(b-a)
        lo, hi = 0., 1.
        for _ in range(50):
            u = (lo+hi)/2
            if u + fraction*np.sin(2*np.pi*u)/(2*np.pi) < target:
                lo = u
            else:
                hi = u
        return float(a+(b-a)*(lo+hi)/2)
    for original, binding in zip(capture['bindings'], result['bindings']):
        source_times = sorted(set(original['times']) | {float(t) for t in times})
        poses = [interpolate(original, t) for t in source_times]
        binding['times'] = [inverse(t) for t in source_times]
        binding['translations'] = [p[0] for p in poses]
        binding['quaternions'] = [p[1] for p in poses]
        if binding.get('joints'):
            binding['joints'] = {key: [p[2][key] for p in poses] for key in binding['joints']}
    return result


def refine_contact_intervals(events, rows, *, maximum_gap=.03):
    """Add midpoint exposures until every reference onset is tightly bracketed.

    This private design-time diagnostic proposes observations, not public event
    labels. Freeze the resulting images/schedule before any agent evaluation.
    The result still needs geometry/motion recovery and visibility qualification.
    """
    if not 0 < maximum_gap <= .03:
        raise ValueError('Refinement must respect the current 30 ms timing scale')
    result = deepcopy(rows)
    for event in sorted(events, key=lambda event: event['time']):
        for _ in range(20):
            times = sorted(row['time'] for row in result)
            t = event['time']
            before = max((v for v in times if v <= t), default=None)
            after = min((v for v in times if v >= t), default=None)
            if before is None or after is None:
                raise ValueError('Event outside observed interval')
            if after-before <= maximum_gap+1e-12:
                break
            midpoint = round((before+after)/2, 9)
            # Inherit the earlier interval's pair; inspect visibility afterwards.
            views = next(row['views'] for row in result if row['time'] == before)
            result.append({'time': midpoint, 'views': list(views)})
        else:
            raise ValueError('Contact refinement did not converge')
    return sorted(result, key=lambda row: row['time'])


def refine_motion_intervals(capture, rows, *, position_scale=.05, orientation_scale=10.,
                            orientation_targets=(), fraction=.65):
    """Privileged design-time refinement against the same bounded warp family.

    Controls translation and observable rotation between images. It is a finite
    sensitivity check, not a proof that physics-consistent alternatives vanish.
    """
    from caesrbench.domains.animated_scene import interpolate
    if position_scale <= 0 or orientation_scale <= 0 or not 0 < fraction < .95:
        raise ValueError('Invalid motion refinement bounds')
    result = deepcopy(rows)
    receipts = []
    for iteration in range(12):
        result.sort(key=lambda row:row['time'])
        additions=[];intervals=[]
        for left,right in zip(result,result[1:]):
            a,b=left['time'],right['time'];position=angle=0.
            for u in np.linspace(0,1,33):
                t=float(a+(b-a)*u)
                warped=float(a+(b-a)*(u+fraction*np.sin(2*np.pi*u)/(2*np.pi)))
                for binding in capture['bindings']:
                    p,q,_=interpolate(binding,t);other,rotation,_=interpolate(binding,warped)
                    position=max(position,float(np.linalg.norm(np.asarray(p)-other)))
                    if binding['target_id'] in orientation_targets:
                        angle=max(angle,float(np.degrees(2*np.arccos(np.clip(abs(np.dot(q,rotation)),0,1)))))
            intervals.append(dict(interval=[a,b],position_difference_m=position,orientation_difference_deg=angle))
            if position > position_scale or angle > orientation_scale:
                additions.append(dict(time=round((a+b)/2,9),views=left['views'][:]))
        receipts.append(dict(iteration=iteration,intervals=intervals,added_times=[r['time'] for r in additions]))
        if not additions:
            return result,receipts
        result.extend(additions)
    raise ValueError('Motion refinement exceeded twelve rounds')
