"""Selected 19-image D2.1 acquisition and disclosed interpolation knots."""
from copy import deepcopy

KNOT_TIMES = (0., .25, .55, .90, 1.20, 1.55, 2.)
INTERMEDIATE_TIMES = (.10, .40, .70, 1.05, 1.35)
# Rotate coverage around the existing three cameras. This is a candidate, not
# a claim of visibility-optimal selection; audit per-target visibility below.
PAIRS = ((0, 1), (0, 2), (1, 2), (0, 1), (0, 2), (1, 2), (0, 1))
SINGLES = (2, 1, 0, 2, 1)
PROFILES = ('sparse19',)


def schedule(profile='sparse19'):
    if profile not in PROFILES:
        raise ValueError('Unknown D2.1 acquisition profile')
    rows = [{'time': t, 'views': list(pair)} for t, pair in zip(KNOT_TIMES, PAIRS)]
    if profile == 'sparse19':
        rows.extend({'time': t, 'views': [view]} for t, view in zip(INTERMEDIATE_TIMES, SINGLES))
    return sorted(rows, key=lambda row: row['time'])


def apply_contract(contract, profile):
    result = deepcopy(contract)
    rows = schedule(profile)
    result['observation_profile'] = 'd2.1-acquisition-' + profile + '-v1'
    result['public_times'] = [row['time'] for row in rows]
    result['acquisition'] = {'version': 'd2.1-sparse-acquisition-v1',
        'profile': profile, 'schedule': rows, 'adopted': True,
        'qualification_required': ['visibility', 'shape_motion_recovery', 'alternative_solution_ambiguity']}
    # The legacy validator uses the public_times key for interpolation knots.
    # Observation times and allowed knot times are intentionally different.
    result['motion_policy'].update(version='d2.1-disclosed-knots-v1',
        public_times=list(KNOT_TIMES), allowed_knot_times=list(KNOT_TIMES),
        all_reference_breakpoints_in_public_times=True)
    return result


def reference_motion_check(capture):
    """Check every original segment against the proposed seven-knot interpolant."""
    from caesrbench.domains.animation_motion_policy import motion_model_check
    report = motion_model_check(capture, list(KNOT_TIMES))
    if not report['valid']:
        raise ValueError('Reference motion is incompatible with the disclosed seven knots')
    return report
