"""Measured first-return geometry in the declared world frame.

Reference points are compared to their declared target. First-hit ray depth is
compared to the entire submitted scene, so an invented foreground occluder is
penalized even when the correct target surface is also present. Neither term
claims correctness of unobserved surfaces. This consumer does not admit cases.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from caesrbench.domains.animation_capture import canonical_bytes, number, vector
from caesrbench.domains.animated_scene import evaluate_animation
from .evaluation import surface_distances, triangles
from .supported_motion_diagnostics import _bindings, _digest, _file, _name

VERSION = 'd2-supported-geometry-v1'
SUPPORT_VERSION = 'd2-supported-first-returns-v1'
REVIEW_VERSION = 'd2-supported-first-return-review-v1'
MAX_RECORDS = 4096
METHOD = 'target-balanced-measured-point-and-whole-scene-first-hit-v1'


def support_digest(support):
    return hashlib.sha256(canonical_bytes({k: v for k, v in support.items()
                                          if k != 'review_receipt'})).hexdigest()


def validate_support(support, evidence_root, *, case_sha256):
    """Check source integrity and explicit scope; a hash is not physical proof."""
    keys = {'version', 'case_sha256', 'coordinate_frame', 'units', 'interval',
            'time_basis', 'targets', 'records', 'review_receipt'}
    if type(support) is not dict or set(support) != keys or support['version'] != SUPPORT_VERSION:
        raise ValueError('Unexpected supported first-return fields')
    if _digest(support['case_sha256']) != _digest(case_sha256):
        raise ValueError('Observed geometry belongs to another case')
    _name(support['coordinate_frame'], 'coordinate frame')
    if support['units'] != {'position': 'metres', 'time': 'seconds'}:
        raise ValueError('Explicit metric units required')
    if support['time_basis'] != 'exact-supported-acquisition-times':
        raise ValueError('Unqualified acquisition-time convention')
    vector(support['interval'], 2)
    lo, hi = support['interval']
    if lo >= hi:
        raise ValueError('Invalid observed interval')
    targets = support['targets']
    if type(targets) is not dict or not targets:
        raise ValueError('Declared target weights and observation populations required')
    for target, metadata in targets.items():
        _name(target, 'target identity')
        if type(metadata) is not dict or set(metadata) != {'weight', 'eligible_observations', 'population_description'}:
            raise ValueError('Missing target observation population')
        if number(metadata['weight']) <= 0:
            raise ValueError('Target weights must be positive')
        if type(metadata['eligible_observations']) is not int or metadata['eligible_observations'] < 1:
            raise ValueError('Positive eligible observation count required')
        _name(metadata['population_description'], 'population description')
    root = Path(evidence_root).resolve()
    receipt_path = _file(root, support['review_receipt'])
    if receipt_path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Review receipt byte limit')
    receipt = json.loads(receipt_path.read_text())
    if (receipt.get('version') != REVIEW_VERSION or receipt.get('decision') != 'accept'
            or receipt.get('reference_basis') != 'independent_measured_first_returns'
            or receipt.get('support_sha256') != support_digest(support)
            or receipt.get('identity_reviewed') is not True
            or receipt.get('uncertainty_reviewed') is not True
            or receipt.get('acquisition_time_reviewed') is not True):
        raise ValueError('First-return identity, timing and uncertainty require explicit bound review')
    _name(receipt.get('reviewer'), 'reviewer')
    evidence = receipt.get('evidence')
    if type(evidence) is not dict or not evidence:
        raise ValueError('Missing independently reviewed sensor evidence')
    for key, record in evidence.items():
        _name(key, 'evidence ID')
        _file(root, record)
    records = support['records']
    if type(records) is not list or not 1 <= len(records) <= MAX_RECORDS:
        raise ValueError('Bounded nonempty first-return records required')
    counts, seen, source_seen = dict.fromkeys(targets, 0), set(), set()
    fields = {'id', 'target_id', 'time', 'point_world_m', 'ray_origin_world_m',
              'observed_range_m', 'position_uncertainty_m', 'range_uncertainty_m',
              'time_uncertainty_s', 'source_method', 'source_observation_id', 'evidence_ids'}
    for row in records:
        if type(row) is not dict or set(row) != fields:
            raise ValueError('Missing or unexpected first-return metadata')
        _name(row['id'], 'observation ID')
        _name(row['source_observation_id'], 'native observation identity')
        if row['id'] in seen or row['source_observation_id'] in source_seen:
            raise ValueError('Repeated observation or native return identity')
        seen.add(row['id']); source_seen.add(row['source_observation_id'])
        if row['target_id'] not in targets:
            raise ValueError('Undeclared observed target')
        counts[row['target_id']] += 1
        if not lo <= number(row['time']) <= hi:
            raise ValueError('Acquisition time outside support interval')
        vector(row['point_world_m'], 3); vector(row['ray_origin_world_m'], 3)
        radius = number(row['observed_range_m'])
        if radius <= 0 or not math.isclose(math.dist(row['point_world_m'], row['ray_origin_world_m']),
                                           radius, rel_tol=1e-9, abs_tol=1e-7):
            raise ValueError('Point, origin and native range are inconsistent')
        for key in ('position_uncertainty_m', 'range_uncertainty_m'):
            if number(row[key]) < 0:
                raise ValueError('Uncertainty must be finite and nonnegative')
        if number(row['time_uncertainty_s']) != 0:
            raise ValueError('Nonzero acquisition-time uncertainty needs a qualified timing consumer')
        if row['source_method'] not in {'lidar_first_return', 'measured_depth_first_return'}:
            raise ValueError('Fitted meshes and completed/proxy surfaces are not measured first returns')
        if (type(row['evidence_ids']) is not list or not row['evidence_ids']
                or any(type(e) is not str or e not in evidence for e in row['evidence_ids'])):
            raise ValueError('Observation lacks bound source evidence')
    for target, count in counts.items():
        if count < 1 or count > targets[target]['eligible_observations']:
            raise ValueError('Every declared target needs support within its declared population')
    return receipt


def first_hit_distances(origins, directions, scene):
    """Double-sided exact triangle intersections; misses are positive infinity.

    Geometry-only rays, not an alternate appearance renderer. Bounded batches
    avoid allocating a full rays-by-triangles array for large submissions.
    """
    origins, directions = np.asarray(origins, float), np.asarray(directions, float)
    if (origins.ndim != 2 or origins.shape[1:] != (3,) or directions.shape != origins.shape
            or not np.isfinite(origins).all() or not np.isfinite(directions).all()
            or not np.allclose(np.linalg.norm(directions, axis=1), 1, atol=1e-10, rtol=0)):
        raise ValueError('Finite origins and unit ray directions required')
    if not scene['meshes']:
        return np.full(len(origins), np.inf)
    tri = triangles(scene)
    result = np.full(len(origins), np.inf)
    for ri in range(0, len(origins), 32):
        origin, direction = origins[ri:ri+32], directions[ri:ri+32]
        best = np.full(len(origin), np.inf)
        for ti in range(0, len(tri), 2048):
            a, b, c = np.moveaxis(tri[ti:ti+2048], 1, 0)
            e1, e2 = b-a, c-a
            p = np.cross(direction[:, None, :], e2[None, :, :])
            det = np.sum(e1[None] * p, axis=-1)
            nonparallel = np.abs(det) > 1e-12 * np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
            inv = np.divide(1., det, out=np.zeros_like(det), where=nonparallel)
            delta = origin[:, None, :] - a[None]
            u = np.sum(delta*p, axis=-1)*inv
            q = np.cross(delta, e1[None])
            v = np.sum(direction[:, None, :]*q, axis=-1)*inv
            distance = np.sum(e2[None]*q, axis=-1)*inv
            valid = nonparallel & (u >= -1e-10) & (v >= -1e-10) & (u+v <= 1+1e-10) & (distance >= 0)
            best = np.minimum(best, np.min(np.where(valid, distance, np.inf), axis=1))
        result[ri:ri+len(origin)] = best
    return result


def evaluate_supported_geometry(capture, assets, support, *, evidence_root, case_sha256,
                                scale_m=.03, context_scene=None):
    """Return target-balanced [0, 1] credit and observation coverage.

    For each observation, credit is the mean of exp(-excess/scale) for measured
    point-to-target-surface distance and whole-scene first-hit range error.
    Missing target, inactive prediction or ray miss gets zero for that term.
    Supported populations/weights must be frozen before seeing submissions.
    """
    if number(scale_m) <= 0:
        raise ValueError('Positive finite geometry scale required')
    receipt = validate_support(support, evidence_root, case_sha256=case_sha256)
    bindings = _bindings(capture, assets)
    if '__context__' in bindings:
        raise ValueError('__context__ is reserved for separately supplied static context')
    # Case validation must also validate declared static context policy. Here
    # only numeric triangles are consumed, never a renderer or a hidden fit.
    if context_scene is not None and context_scene['meshes']:
        triangles(context_scene)
    by_time = {}
    for row in support['records']:
        by_time.setdefault(row['time'], []).append(row)
    observations = []
    for time, records in sorted(by_time.items()):
        if capture['interval'][0] <= time <= capture['interval'][1]:
            state = evaluate_animation(capture, assets, time)
        else:
            state = {'scene': {'meshes': []}, 'targets': {}}
        meshes = list(state['scene']['meshes'])
        if context_scene is not None:
            meshes.extend(context_scene['meshes'])
        scene = {'meshes': meshes}
        origins = np.asarray([r['ray_origin_world_m'] for r in records])
        points = np.asarray([r['point_world_m'] for r in records])
        ranges = np.asarray([r['observed_range_m'] for r in records])
        directions = (points-origins)/ranges[:, None]
        depths = first_hit_distances(origins, directions, scene)
        distances = np.full(len(records), np.inf)
        for target in {r['target_id'] for r in records}:
            indices = [i for i, r in enumerate(records) if r['target_id'] == target]
            target_scene = context_scene if target == '__context__' else state['targets'].get(target)
            if target_scene is not None and target_scene['meshes']:
                distances[indices] = surface_distances(points[indices], target_scene)
        for r, point_distance, depth in zip(records, distances, depths):
            available, hit = math.isfinite(point_distance), math.isfinite(depth)
            excess_point = max(point_distance-r['position_uncertainty_m'], 0.) if available else None
            range_error = abs(depth-r['observed_range_m']) if hit else None
            excess_range = max(range_error-r['range_uncertainty_m'], 0.) if hit else None
            free_space = max(r['observed_range_m']-depth-r['range_uncertainty_m'], 0.) if hit else None
            point_credit = math.exp(-excess_point/scale_m) if available else 0.
            ray_credit = math.exp(-excess_range/scale_m) if hit and available else 0.
            observations.append(dict(id=r['id'], target_id=r['target_id'], time=time,
                predicted_surface_available=available, predicted_ray_hit=hit,
                point_to_surface_m=float(point_distance) if available else None,
                excess_point_to_surface_m=excess_point,
                predicted_range_m=float(depth) if hit else None, range_error_m=range_error,
                excess_range_error_m=excess_range, free_space_violation_m=free_space,
                completeness_credit=point_credit, first_hit_credit=ray_credit,
                score=.5*(point_credit+ray_credit)))
    targets = {}
    for target, metadata in support['targets'].items():
        rows = [r for r in observations if r['target_id'] == target]
        targets[target] = dict(score=float(np.mean([r['score'] for r in rows])),
            required_observations=len(rows), eligible_observations=metadata['eligible_observations'],
            reference_sampling_coverage=len(rows)/metadata['eligible_observations'],
            predicted_surface_coverage=sum(r['predicted_surface_available'] for r in rows)/len(rows),
            predicted_ray_hit_coverage=sum(r['predicted_ray_hit'] for r in rows)/len(rows))
    score = sum(targets[t]['score']*meta['weight'] for t, meta in support['targets'].items()) / sum(
        meta['weight'] for meta in support['targets'].values())
    return dict(version=VERSION, method=METHOD, available=True, score=score, score_range=[0., 1.], scale_m=scale_m,
        case_sha256=case_sha256, support_sha256=support_digest(support),
        review_receipt_sha256=support['review_receipt']['sha256'], reviewer=receipt['reviewer'],
        coordinate_frame=support['coordinate_frame'], targets=targets, observations=observations,
        hidden_surface_accuracy_scored=False, admission_changed=False,
        limitations=['Observed acquisition times and declared first-return rays only; unseen surfaces are unscored.',
                     'Coverage is a count of reviewed measured observations, not a fraction of complete surface area.',
                     'Free-space consistency can detect foreground additions on supported rays only.',
                     'The caller must qualify source physics, timing, uncertainty, case policy and scale independently.'])
