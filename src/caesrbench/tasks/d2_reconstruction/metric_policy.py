"""Frozen geometry calibration and public-only rigid metric-frame selection."""


def rigid_frame_policy(contract, observations, identities=None):
    """Choose existing image identity exposures, otherwise the first input time.

    Caller must independently establish reference support at these fixed times;
    it may not optimize anchors using a submission or private trajectories.
    """
    observations = list(observations)
    by_path = {o['path']: o['time'] for o in observations}
    if not observations:
        raise ValueError('Public observations required to choose metric anchors')
    first = min(o['time'] for o in observations)
    identity_times = {}
    if isinstance(identities, list):
        for identity in identities:
            path = identity.get('image') or identity.get('source_observation')
            if path not in by_path:
                raise ValueError('Identity anchor must reference a public image')
            identity_times[identity['target_id']] = by_path[path]
    elif isinstance(identities, dict):
        for identity in identities.get('anchors', []):
            path = identity['source_observation']
            if path not in by_path:
                raise ValueError('Identity anchor must reference a public image')
            identity_times[identity.get('target_id', identity.get('actor_id'))] = by_path[path]
    return {'version': 'anchor-world-centroid-v1',
            'anchors': {target['target_id']: identity_times.get(target['target_id'], first)
                        for target in contract['targets']
                        if contract['reconstruction']['assets'][target['asset_id']]['mode'] == 'rigid'},
            'anchor_outside_prediction': 'clamp_orientation_only',
            'geometry': 'centered-world-oriented-at-anchor', 'position': 'world-surface-centroid',
            'orientation': 'relative-world-rotation'}


SOFT_GEOMETRY_VERSION = 'd2-d1-soft-surface-v1'
SOFT_METRIC_VERSION = 'd2-joint-reconstruction-metrics-v3'


def soft_geometry_policy(reference_assets):
    """Freeze per-asset length scales from authored references, never submissions."""
    import numpy as np
    from caesrbench.tasks.d1_common.metrics import GEOMETRY_FRACTIONS
    from .evaluation import triangles
    return dict(version=SOFT_GEOMETRY_VERSION,
                band_fractions=list(GEOMETRY_FRACTIONS), samples_per_direction=1024,
                scale_definition='authored-reference-aabb-diagonal',
                reference_scales_m={aid: float(np.linalg.norm(np.ptp(
                    triangles(asset['scene']).reshape(-1, 3), axis=0)))
                    for aid, asset in sorted(reference_assets.items())})


def joint_metric_version(scoring):
    if scoring.get('geometry_metric') is None:
        from .evaluation import InvalidCaseError
        raise InvalidCaseError('Current synthetic reconstruction requires the soft geometry policy')
    return SOFT_METRIC_VERSION


def validate_geometry_policy(policy, contract):
    if policy is None:
        from .evaluation import InvalidCaseError
        if contract.get('task_id') in {'D2.1', 'D2.2'}:
            raise InvalidCaseError('Current synthetic reconstruction requires the soft geometry policy')
        return
    import math
    from caesrbench.tasks.d1_common.metrics import GEOMETRY_FRACTIONS
    from .evaluation import InvalidCaseError
    required = {'version', 'band_fractions', 'samples_per_direction',
                'scale_definition', 'reference_scales_m'}
    if type(policy) is not dict or set(policy) != required:
        raise InvalidCaseError('Malformed geometry metric policy')
    if (contract.get('task_id') not in {'D2.1', 'D2.2'} or
            policy['version'] != SOFT_GEOMETRY_VERSION or
            policy['band_fractions'] != list(GEOMETRY_FRACTIONS) or
            type(policy['samples_per_direction']) is not int or
            policy['samples_per_direction'] != 1024 or
            policy['scale_definition'] != 'authored-reference-aabb-diagonal'):
        raise InvalidCaseError('Unsupported geometry metric policy')
    scales = policy['reference_scales_m']
    expected = {t['asset_id'] for t in contract['targets']}
    if (type(scales) is not dict or set(scales) != expected or
            any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                for v in scales.values())):
        raise InvalidCaseError('Geometry metric requires positive frozen scales for every asset')
