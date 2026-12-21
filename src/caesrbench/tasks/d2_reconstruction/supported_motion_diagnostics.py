"""Standalone partial 3D joint diagnostics; never an official score or admission.

Only declared reviewed observations and explicitly selected temporal pairs are
used. Reference uncertainty is an absolute Euclidean position-error radius at
exact recorded comparison times. Timing uncertainty/continuous velocities are
outside this diagnostic; nonzero timestamp uncertainty is rejected.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np

from caesrbench.domains.animation_capture import (
    canonical_bytes, number, validate_assets, validate_capture, vector,
)
from caesrbench.domains.animated_scene import interpolate, rotation

VERSION = 'd2-supported-motion-diagnostics-v1'
SUPPORT_VERSION = 'd2-supported-joint-observations-v1'
REVIEW_VERSION = 'd2-supported-joint-review-v1'
HEX = re.compile(r'[0-9a-f]{64}\Z')
MAX_RECORDS = 100000


def support_digest(support):
    """Receipt binds every record, pair, frame and unit field; excludes itself."""
    return hashlib.sha256(canonical_bytes({k: v for k, v in support.items()
                                          if k != 'review_receipt'})).hexdigest()


def _name(value, label):
    if type(value) is not str or not value.strip() or len(value) > 512:
        raise ValueError('Missing or invalid ' + label)
    return value


def _digest(value):
    if type(value) is not str or not HEX.fullmatch(value):
        raise ValueError('Invalid SHA-256 metadata')
    return value


def _file(root, record):
    if type(record) is not dict or set(record) != {'path', 'sha256'}:
        raise ValueError('Missing evidence path/hash metadata')
    path = Path(_name(record['path'], 'evidence path'))
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Evidence path must stay inside private evidence root')
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError('Missing or escaped private evidence file')
    with resolved.open('rb') as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024*1024), b''):
            checksum.update(block)
        actual = checksum.hexdigest()
    if actual != _digest(record['sha256']):
        raise ValueError('Private evidence hash mismatch')
    return resolved


def validate_support(support, evidence_root, *, case_sha256):
    """Validate trusted review metadata/integrity, not physical truth by fiat."""
    expected = {'version', 'case_sha256', 'coordinate_frame', 'units', 'interval',
                'time_basis', 'records', 'temporal_pairs', 'review_receipt'}
    if type(support) is not dict or set(support) != expected or support['version'] != SUPPORT_VERSION:
        raise ValueError('Unexpected or missing supported-observation fields')
    if _digest(support['case_sha256']) != _digest(case_sha256):
        raise ValueError('Support belongs to a different case')
    _name(support['coordinate_frame'], 'coordinate frame')
    if support['units'] != {'position': 'metres', 'time': 'seconds'}:
        raise ValueError('Explicit metric units required')
    if support['time_basis'] != 'exact-recorded-comparison-times':
        raise ValueError('Unsupported temporal uncertainty convention')
    vector(support['interval'], 2)
    lo, hi = support['interval']
    if lo >= hi:
        raise ValueError('Invalid support interval')
    root = Path(evidence_root).resolve()
    receipt_path = _file(root, support['review_receipt'])
    if receipt_path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Review receipt byte limit')
    receipt = json.loads(receipt_path.read_text())
    if (receipt.get('version') != REVIEW_VERSION or receipt.get('decision') != 'accept'
            or receipt.get('reference_basis') != 'independent_observations'
            or receipt.get('support_sha256') != support_digest(support)):
        raise ValueError('Unqualified or changed reviewed observation support')
    _name(receipt.get('reviewer'), 'reviewer')
    evidence = receipt.get('evidence')
    if type(evidence) is not dict or not evidence:
        raise ValueError('Missing independently reviewed source evidence')
    for key, record in evidence.items():
        _name(key, 'evidence ID')
        _file(root, record)
    records, pairs = support['records'], support['temporal_pairs']
    if type(records) is not list or not 1 <= len(records) <= MAX_RECORDS:
        raise ValueError('Bounded nonempty support records required')
    if type(pairs) is not list or len(pairs) > MAX_RECORDS:
        raise ValueError('Bounded explicit temporal pairs required')
    lookup, seen_times, previous = {}, set(), {}
    base = {'id', 'target_id', 'joint_name', 'time', 'support'}
    approved = {'position_world_m', 'uncertainty_m', 'time_uncertainty_s',
                'reference_kind', 'source_method', 'evidence_ids'}
    for row in records:
        if type(row) is not dict or row.get('support') not in ('supported', 'unsupported'):
            raise ValueError('Unqualified support record; pending/fitted labels are not observations')
        keys = base | (approved if row['support'] == 'supported' else {'reason'})
        if set(row) != keys:
            raise ValueError('Missing or unexpected joint support metadata')
        for key in ('id', 'target_id', 'joint_name'):
            _name(row[key], key)
        time = number(row['time'])
        if not lo <= time <= hi:
            raise ValueError('Reference timestamp outside support interval')
        identity = row['target_id'], row['joint_name']
        stamp = (*identity, time)
        if row['id'] in lookup or stamp in seen_times:
            raise ValueError('Duplicate observation identity or timestamp')
        if time <= previous.get(identity, -math.inf):
            raise ValueError('Joint timestamps must strictly increase')
        previous[identity] = time
        seen_times.add(stamp)
        lookup[row['id']] = row
        if row['support'] == 'unsupported':
            _name(row['reason'], 'unsupported reason')
            continue
        if (row['reference_kind'] != 'reviewed_observation'
                or row['source_method'] not in ('measured_3d', 'triangulated_3d')):
            raise ValueError('Fitted or unreviewed positions are not independent observations')
        vector(row['position_world_m'], 3)
        if number(row['uncertainty_m']) < 0:
            raise ValueError('Position uncertainty must be finite and nonnegative')
        if number(row['time_uncertainty_s']) != 0:
            raise ValueError('Nonzero timestamp uncertainty requires a separate timing consumer')
        if (type(row['evidence_ids']) is not list or not row['evidence_ids']
                or any(type(e) is not str or e not in evidence for e in row['evidence_ids'])):
            raise ValueError('Observation lacks bound source evidence')
    seen_pairs, seen_endpoints = set(), set()
    for pair in pairs:
        if type(pair) is not dict or set(pair) != {'id', 'start', 'end'}:
            raise ValueError('Explicit temporal pair metadata required')
        _name(pair['id'], 'pair ID')
        _name(pair['start'], 'pair start')
        _name(pair['end'], 'pair end')
        if pair['id'] in seen_pairs or (pair['start'], pair['end']) in seen_endpoints:
            raise ValueError('Duplicate temporal pair')
        seen_pairs.add(pair['id']); seen_endpoints.add((pair['start'], pair['end']))
        a, b = lookup.get(pair['start']), lookup.get(pair['end'])
        if (not a or not b or a['support'] != 'supported' or b['support'] != 'supported'
                or a['target_id'] != b['target_id'] or a['joint_name'] != b['joint_name']
                or b['time'] <= a['time']):
            raise ValueError('Temporal pairs require increasing supported samples of the same joint')
    return receipt


def _bindings(capture, assets):
    """Validate numeric curves while permitting diagnostically missing coverage."""
    validate_assets(assets)
    if (type(capture) is not dict or set(capture) != {'version', 'interval', 'bindings'}
            or capture['version'] != 'd2-animation-v1' or type(capture['bindings']) is not list):
        raise ValueError('Expected numeric animation capture')
    vector(capture['interval'], 2)
    lo, hi = capture['interval']
    if lo >= hi:
        raise ValueError('Invalid prediction interval')
    lookup = {}
    for binding in capture['bindings']:
        if type(binding) is not dict:
            raise ValueError('Prediction binding must be numeric metadata')
        target = _name(binding.get('target_id'), 'prediction target')
        if target in lookup:
            raise ValueError('Duplicate prediction target')
        times = binding.get('times')
        if type(times) is not list or len(times) < 2:
            raise ValueError('Prediction needs ordered motion knots')
        for time in times:
            number(time)
        if not lo <= times[0] < times[-1] <= hi:
            raise ValueError('Prediction motion lies outside declared interval')
        plain = copy.deepcopy(binding)
        intervals = plain.pop('active_intervals', [[times[0], times[-1]]])
        if type(intervals) is not list or not intervals:
            raise ValueError('Invalid active intervals')
        previous = -math.inf
        for interval in intervals:
            vector(interval, 2)
            if not times[0] <= interval[0] < interval[1] <= times[-1] or interval[0] <= previous:
                raise ValueError('Invalid active intervals')
            previous = interval[1]
        # Reuse the numeric boundary for rig/channel/digest validation. A partial
        # diagnostic trajectory is a valid capture on its own knot interval.
        tiny = dict(version=capture['version'], interval=[times[0], times[-1]], bindings=[plain])
        contract = dict(interval=tiny['interval'], targets=[dict(target_id=target, asset_id=plain['asset_id'])])
        # The entire asset collection was validated above. Rechecking unrelated
        # meshes for each single-binding capture makes this quadratic in actors.
        aid = plain['asset_id']
        if aid not in assets:
            raise ValueError('Target bound to incorrect asset')
        validate_capture(tiny, contract, {aid: assets[aid]})
        lookup[target] = (binding, intervals)
    return lookup


def _prediction(record, capture, assets, bindings):
    time = record['time']
    if not capture['interval'][0] <= time <= capture['interval'][1]:
        return None, 'outside_prediction_interval'
    if record['target_id'] not in bindings:
        return None, 'missing_target'
    binding, intervals = bindings[record['target_id']]
    if not binding['times'][0] <= time <= binding['times'][-1]:
        return None, 'outside_motion_knots'
    if not any(a <= time <= b for a, b in intervals):
        return None, 'target_inactive'
    rig = assets[binding['asset_id']].get('rig') or {}
    if record['joint_name'] not in {j['name'] for j in rig.get('joints', [])}:
        return None, 'missing_joint'
    translation, quaternion, channels = interpolate(binding, time)
    posed = []
    for joint in rig['joints']:
        local = np.eye(4); kind = joint['kind']; value = channels.get(joint['name'])
        if kind == 'rotation':
            local[:3, :3] = rotation(value)
        elif kind == 'revolute':
            local[:3, :3] = rotation([math.cos(value/2), *[a*math.sin(value/2) for a in joint['axis']]])
        elif kind == 'prismatic':
            local[:3, 3] = np.asarray(joint['axis']) * value
        parent = joint['parent']
        posed.append((posed[parent] if parent >= 0 else np.eye(4)) @ np.asarray(joint['rest']) @ local)
        if joint['name'] == record['joint_name']:
            point = rotation(quaternion) @ posed[-1][:3, 3] + translation
            return (point, 'available') if np.isfinite(point).all() else (None, 'nonfinite_prediction')
    raise AssertionError('Validated joint absent')


def _summary(rows, error, excess):
    available = [r for r in rows if r['available']]
    complete = len(available) == len(rows) and bool(rows)
    mean = lambda key: float(np.mean([r[key] for r in available])) if available else None
    return dict(required_records=len(rows), available_predictions=len(available),
                missing_predictions=len(rows)-len(available),
                prediction_coverage=len(available)/len(rows) if rows else None,
                complete=complete, available_only_mean_error=mean(error),
                available_only_mean_excess=mean(excess),
                all_required_mean_error=mean(error) if complete else None,
                units='metres' if error == 'error_m' else 'metres/second')


def evaluate_supported_motion(capture, assets, support, *, evidence_root, case_sha256):
    receipt = validate_support(support, evidence_root, case_sha256=case_sha256)
    bindings = _bindings(capture, assets)
    observations, excluded, by_id = [], [], {}
    for record in support['records']:
        if record['support'] == 'unsupported':
            excluded.append({k: record[k] for k in ('id', 'target_id', 'joint_name', 'time', 'reason')})
            continue
        point, status = _prediction(record, capture, assets, bindings)
        row = {k: record[k] for k in ('id', 'target_id', 'joint_name', 'time', 'uncertainty_m')}
        row.update(available=point is not None, status=status, reference_world_m=record['position_world_m'],
                   predicted_world_m=point.tolist() if point is not None else None,
                   error_m=None, excess_error_m=None)
        if point is not None:
            error = math.dist(point, record['position_world_m'])
            if not math.isfinite(error):
                raise ValueError('Nonfinite diagnostic error')
            row.update(error_m=error, excess_error_m=max(error-record['uncertainty_m'], 0.))
        observations.append(row); by_id[row['id']] = row
    pairs = []
    for pair in support['temporal_pairs']:
        a, b = by_id[pair['start']], by_id[pair['end']]
        dt = b['time'] - a['time']
        bound = (a['uncertainty_m'] + b['uncertainty_m'])/dt
        if not math.isfinite(bound):
            raise ValueError('Nonfinite temporal uncertainty')
        available = a['available'] and b['available']
        if available:
            available = any(lo <= a['time'] < b['time'] <= hi for lo, hi in bindings[a['target_id']][1])
        row = dict(id=pair['id'], start=pair['start'], end=pair['end'], target_id=a['target_id'],
                   joint_name=a['joint_name'], dt_s=dt, uncertainty_m_s=bound,
                   available=available, status='available' if available else 'missing_endpoint_or_inactive_interval',
                   predicted_velocity_m_s=None, reference_velocity_m_s=None,
                   error_m_s=None, excess_error_m_s=None)
        if available:
            pv = (np.asarray(b['predicted_world_m'])-a['predicted_world_m'])/dt
            rv = (np.asarray(b['reference_world_m'])-a['reference_world_m'])/dt
            error = math.dist(pv, rv)
            if not math.isfinite(error):
                raise ValueError('Nonfinite temporal error')
            row.update(predicted_velocity_m_s=pv.tolist(), reference_velocity_m_s=rv.tolist(),
                       error_m_s=error, excess_error_m_s=max(error-bound, 0.))
        pairs.append(row)
    return dict(version=VERSION, diagnostic_only=True, qualified=False, admission_changed=False,
                overall_score=None, case_sha256=case_sha256, support_sha256=support_digest(support),
                review_receipt_sha256=support['review_receipt']['sha256'], reviewer=receipt['reviewer'],
                coordinate_frame=support['coordinate_frame'], observations=observations,
                excluded_unsupported=excluded, temporal_pairs=pairs,
                position_summary=_summary(observations, 'error_m', 'excess_error_m'),
                temporal_summary=_summary(pairs, 'error_m_s', 'excess_error_m_s'),
                limitations=['Subset diagnostics only; no whole-rig, hidden-surface or official score.',
                             'Available-only means are partial; missing predictions remain explicit and invalidate all-required means.',
                             'Temporal values are endpoint secant velocities, not instantaneous or continuous-motion certification.',
                             'Velocity radius (u0+u1)/dt assumes absolute Euclidean position bounds at exact recorded comparison times.',
                             'Receipt integrity checks do not independently establish the physical correctness of reference observations.',
                             'Numeric animation validation here does not replace case reconstruction-policy/materialization validation.'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('capture', 'assets', 'support', 'evidence-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--case-sha256', required=True)
    args = parser.parse_args()
    read = lambda path: json.loads(path.read_text())
    result = evaluate_supported_motion(read(args.capture), read(args.assets), read(args.support),
        evidence_root=args.evidence_root, case_sha256=args.case_sha256)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False); stream.write('\n')


if __name__ == '__main__':
    main()
