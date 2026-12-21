"""Measured marker-center motion, separate from joints and surface geometry.

The strict consumer requires a hash-bound, approved measurement/mapping receipt.
Numeric sensitivity diagnostics deliberately cannot admit a reference. Neither
function infers uncertainty from source fits or treats finite samples as proof
of direct measurement. Part transforms must come from a trusted capture adapter;
this module does not accept executable submissions or create marker geometry.
The separate nominal-reference version qualifies agreement with released,
processed coordinates without claiming a physical measurement-error bound.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from caesrbench.domains.animation_capture import canonical_bytes, number, vector
from caesrbench.tasks.d2_common.real_case import read_json, rigid
from .evaluation import credit
from .supported_motion import _aggregate
from .supported_motion_diagnostics import _digest, _file, _name

VERSION = 'd2-supported-marker-centers-v1'
POLICY_VERSION = 'd2-supported-marker-policy-v1'
NOMINAL_REFERENCE_VERSION = 'd2-nominal-recorded-marker-reference-v1'
NOMINAL_POLICY_VERSION = 'd2-nominal-recorded-marker-policy-v1'
NOMINAL_ATTACHMENT_VERSION = 'd2-nominal-marker-attachments-v1'
NOMINAL_SCOPE = 'agreement-with-released-processed-marker-centers-at-nominal-frame-indices'


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def support_digest(reference):
    """Bind the support without introducing a receipt/hash cycle."""
    return digest({k: v for k, v in reference.items() if k != 'qualification_receipt'})


def _weights(weights):
    if type(weights) is not dict or not weights:
        raise ValueError('Explicit nonempty target weights required')
    for target, weight in weights.items():
        _name(target, 'weighted target')
        if number(weight) <= 0:
            raise ValueError('Positive finite target weights required')
    if not math.isclose(sum(weights.values()), 1., rel_tol=0., abs_tol=1e-12):
        raise ValueError('Target weights must sum to one')


def _compare(records, predictions, pairs, weights, position_scale_m, velocity_scale_m_s):
    """Shared numeric kernel. Callers must validate their reference first."""
    rows = []
    lookup = {r['id']: r for r in records}
    for record in records:
        predicted = predictions.get(record['id'])
        available = predicted is not None and np.asarray(predicted).shape == (3,) and np.isfinite(predicted).all()
        error = float(np.linalg.norm(np.asarray(predicted) - record['position_world_m'])) if available else None
        excess = max(0., error - record['uncertainty_m']) if available else None
        rows.append(dict(id=record['id'], target_id=record['target_id'], marker_id=record['marker_id'],
                         time=record['time'], available=bool(available), error_m=error, excess_error_m=excess,
                         score=credit(excess, position_scale_m) if available else 0.))
    temporal = []
    for pair in pairs:
        start, end = lookup[pair['start']], lookup[pair['end']]
        dt = end['time'] - start['time']
        a, b = predictions.get(start['id']), predictions.get(end['id'])
        available = all(v is not None and np.asarray(v).shape == (3,) and np.isfinite(v).all() for v in (a, b))
        error = float(np.linalg.norm((np.asarray(b)-a) - (np.asarray(end['position_world_m'])-start['position_world_m'])) / dt) if available else None
        uncertainty = (start['uncertainty_m'] + end['uncertainty_m']) / dt
        excess = max(0., error - uncertainty) if available else None
        temporal.append(dict(id=pair['id'], target_id=start['target_id'], marker_id=start['marker_id'],
                             start=pair['start'], end=pair['end'], dt_s=dt, available=bool(available),
                             error_m_s=error, uncertainty_m_s=uncertainty, excess_error_m_s=excess,
                             score=credit(excess, velocity_scale_m_s) if available else 0.))
    return dict(observations=rows, temporal_pairs=temporal,
                motion=_aggregate(rows, weights, error_key='error_m', excess_key='excess_error_m', units='metres'),
                temporal=_aggregate(temporal, weights, error_key='error_m_s', excess_key='excess_error_m_s', units='metres/second'))


def validate_marker_reference(reference, *, evidence_root, case_sha256):
    """Check trusted qualification metadata and evidence; no approval by fiat.

    A reviewer must externally justify the per-record combined position bound,
    including timing at the declared nominal frame and marker mapping error.
    No such approved receipt currently exists for the ARCTIC candidate data.
    """
    fields = {'version', 'case_sha256', 'coordinate_frame', 'units', 'time_basis',
              'interval', 'markers', 'records', 'temporal_pairs', 'qualification_receipt'}
    if type(reference) is not dict or set(reference) != fields or reference['version'] != VERSION:
        raise ValueError('Unexpected marker reference schema')
    if _digest(reference['case_sha256']) != _digest(case_sha256):
        raise ValueError('Marker reference belongs to a different case')
    _name(reference['coordinate_frame'], 'world coordinate frame')
    if reference['units'] != {'position': 'metres', 'time': 'seconds'} or reference['time_basis'] != 'nominal-recorded-frame-times':
        raise ValueError('Explicit metric units and recorded-frame timing required')
    vector(reference['interval'], 2)
    lo, hi = reference['interval']
    if hi <= lo:
        raise ValueError('Invalid marker interval')
    root = Path(evidence_root).resolve()
    receipt = read_json(_file(root, reference['qualification_receipt']))
    if (receipt.get('approved') is not True or receipt.get('support_sha256') != support_digest(reference)
            or receipt.get('case_sha256') != case_sha256):
        raise ValueError('Marker reference is unqualified or changed')
    _name(receipt.get('reviewer'), 'measurement reviewer')
    required = {'measurement_quality', 'position_uncertainty', 'timing_uncertainty', 'marker_mapping'}
    evidence = receipt.get('evidence')
    if type(evidence) is not dict or set(evidence) != required:
        raise ValueError('Measurement, timing, mapping and uncertainty evidence are all required')
    for entry in evidence.values():
        _file(root, entry)
    if receipt.get('uncertainty_semantics') != 'combined-position-bound-at-nominal-time':
        raise ValueError('Uncertainty must include sensor, timing and mapping error')
    markers = reference['markers']
    if type(markers) is not dict or not 1 <= len(markers) <= 10000:
        raise ValueError('Bounded explicit marker inventory required')
    for marker_id, marker in markers.items():
        _name(marker_id, 'marker ID')
        if (type(marker) is not dict or set(marker) != {'target_id', 'part_id', 'position_part_m', 'observable', 'mapping'}
                or marker['observable'] != 'physical-marker-center'
                or marker['mapping'] != 'qualified-rigid-part-offset'):
            raise ValueError('Only qualified rigid-part marker-center mappings are supported')
        _name(marker['target_id'], 'marker target'); _name(marker['part_id'], 'rigid part')
        vector(marker['position_part_m'], 3)
    records, pairs = reference['records'], reference['temporal_pairs']
    if type(records) is not list or not 1 <= len(records) <= 100000 or type(pairs) is not list or len(pairs) > 100000:
        raise ValueError('Bounded explicit records and temporal pairs required')
    lookup, identities, previous = {}, set(), {}
    for row in records:
        if type(row) is not dict or set(row) != {'id', 'marker_id', 'target_id', 'time', 'position_world_m', 'uncertainty_m', 'quality'}:
            raise ValueError('Missing marker observation metadata')
        _name(row['id'], 'observation ID')
        marker = markers.get(row['marker_id'])
        if marker is None or marker['target_id'] != row['target_id']:
            raise ValueError('Marker identity/target mapping mismatch')
        time = number(row['time'])
        stamp = row['marker_id'], time
        if row['id'] in lookup or stamp in identities or not lo <= time <= hi or time <= previous.get(row['marker_id'], -math.inf):
            raise ValueError('Duplicate, unordered or out-of-range marker observation')
        if row['quality'] != 'qualified-measurement' or number(row['uncertainty_m']) < 0:
            raise ValueError('Unqualified marker quality or uncertainty')
        vector(row['position_world_m'], 3)
        lookup[row['id']] = row; identities.add(stamp); previous[row['marker_id']] = time
    pair_ids, endpoints = set(), set()
    for pair in pairs:
        if type(pair) is not dict or set(pair) != {'id', 'start', 'end'}:
            raise ValueError('Explicit temporal pair required')
        _name(pair['id'], 'temporal pair ID')
        a, b = lookup.get(pair['start']), lookup.get(pair['end'])
        key = pair['start'], pair['end']
        if (pair['id'] in pair_ids or key in endpoints or a is None or b is None
                or a['marker_id'] != b['marker_id'] or b['time'] <= a['time']):
            raise ValueError('Duplicate, cross-marker or reversed temporal pair')
        pair_ids.add(pair['id']); endpoints.add(key)
    return records, pairs


def score_supported_markers(reference, policy, predicted_world_from_part, *, evidence_root,
                            case_sha256, reference_sha256, policy_sha256):
    """Score qualified fixed marker offsets transformed by submitted rigid parts.

    Keys for predicted_world_from_part are (target_id, part_id, time). Missing or
    invalid transforms earn zero on every dependent observation/pair. No implicit
    interpolation, nearest-surface substitution or target-weight renormalization.
    """
    if digest(reference) != _digest(reference_sha256) or digest(policy) != _digest(policy_sha256):
        raise ValueError('Marker reference or policy checksum mismatch')
    records, pairs = validate_marker_reference(reference, evidence_root=evidence_root, case_sha256=case_sha256)
    keys = {'version', 'reference_sha256', 'target_weights', 'position_scale_m', 'velocity_scale_m_s',
            'kernel', 'missing_prediction', 'missing_reference'}
    if type(policy) is not dict or set(policy) != keys or policy['version'] != POLICY_VERSION or policy['reference_sha256'] != reference_sha256:
        raise ValueError('Unexpected marker policy or binding')
    if (policy['kernel'] != 'half-credit-squared-excess' or policy['missing_prediction'] != 'zero'
            or policy['missing_reference'] != 'unavailable'):
        raise ValueError('Unsupported marker scoring semantics')
    _weights(policy['target_weights'])
    for field in ('position_scale_m', 'velocity_scale_m_s'):
        if number(policy[field]) <= 0:
            raise ValueError('Positive finite marker scales required')
    predictions = {}
    for record in records:
        marker = reference['markers'][record['marker_id']]
        transform = predicted_world_from_part.get((record['target_id'], marker['part_id'], record['time']))
        if transform is None:
            continue
        try:
            world = rigid(transform)
            predictions[record['id']] = world[:3, :3] @ marker['position_part_m'] + world[:3, 3]
        except (ValueError, TypeError, OverflowError):
            continue
    result = _compare(records, predictions, pairs, policy['target_weights'], policy['position_scale_m'], policy['velocity_scale_m_s'])
    return dict(version=VERSION, scope='qualified-rigid-part-marker-centers', overall_score=None,
                admission_changed=False, reference_sha256=reference_sha256, policy_sha256=policy_sha256, **result)


def diagnose_marker_arrays(observed, predicted, times, targets, weights, *, position_scale_m=.01,
                           velocity_scale_m_s=.2, uncertainty_m=0.):
    """Engineering sensitivity only; zero uncertainty is an assumption, not truth.

    Dense adjacent-frame secants are formed independently for each marker. NaN
    predictions represent missing samples and never remove reference obligations.
    Absent reference targets make the aggregate unavailable. Input arrays are
    [time, marker, xyz]; targets identify each column, with fixed target weights.
    """
    observed, predicted, times = map(lambda a: np.asarray(a, dtype=float), (observed, predicted, times))
    if (observed.ndim != 3 or observed.shape[-1] != 3 or predicted.shape != observed.shape
            or times.shape != (len(observed),) or len(times) < 2 or observed.shape[1] != len(targets)
            or not np.isfinite(observed).all() or not np.isfinite(times).all() or not (np.diff(times) > 0).all()):
        raise ValueError('Finite references with matching array shapes and increasing times required')
    _weights(weights)
    for scale in (position_scale_m, velocity_scale_m_s):
        if number(scale) <= 0:
            raise ValueError('Positive finite diagnostic scales required')
    if number(uncertainty_m) < 0:
        raise ValueError('Nonnegative finite assumed uncertainty required')
    if any(target not in weights for target in targets):
        raise ValueError('Marker target absent from declared weighting policy')
    records, pairs, predictions = [], [], {}
    for i, time in enumerate(times):
        for j, target in enumerate(targets):
            identity = f'f{i}_m{j}'
            records.append(dict(id=identity, target_id=target, marker_id=f'm{j}', time=float(time),
                                position_world_m=observed[i, j], uncertainty_m=uncertainty_m))
            predictions[identity] = predicted[i, j]
            if i:
                pairs.append(dict(id=identity, start=f'f{i-1}_m{j}', end=identity))
    return dict(version=VERSION, engineering_only=True, qualified=False, admitted=False, overall_score=None,
                assumed_uncertainty_m=uncertainty_m, position_scale_m=position_scale_m, velocity_scale_m_s=velocity_scale_m_s,
                **_compare(records, predictions, pairs, weights, position_scale_m, velocity_scale_m_s))


def nominal_support_digest(reference):
    return digest({k: v for k, v in reference.items() if k != 'observation_receipt'})


def validate_nominal_marker_reference(reference, *, evidence_root, case_sha256, reference_sha256):
    """Qualify released observations without asserting physical metrology.

    Every coordinate, label and source-frame identity is checked against bounded
    numeric arrays. Unknown filtering/gap filling is permitted and disclosed.
    This validates observations only; it never qualifies prediction attachments.
    """
    keys = {'version', 'scope', 'case_sha256', 'coordinate_frame', 'units', 'time_axis',
            'processing_disclosure', 'source_arrays', 'source_provenance', 'public_observations',
            'public_source_frames', 'markers', 'records', 'observation_receipt'}
    if type(reference) is not dict or set(reference) != keys or reference['version'] != NOMINAL_REFERENCE_VERSION:
        raise ValueError('Unexpected nominal marker reference schema')
    if digest(reference) != _digest(reference_sha256) or _digest(reference['case_sha256']) != _digest(case_sha256):
        raise ValueError('Nominal marker reference checksum/case mismatch')
    if reference['scope'] != NOMINAL_SCOPE or reference['units'] != {'position': 'metres', 'time': 'nominal-seconds'}:
        raise ValueError('Nominal scope and metric units must be explicit')
    _name(reference['coordinate_frame'], 'coordinate frame')
    disclosure = {'coordinates': 'released-processed-marker-centers', 'filtering': 'unknown',
                  'gap_filling': 'unknown', 'physical_error_bound': 'not-asserted',
                  'acquisition_clock_accuracy': 'not-asserted'}
    if reference['processing_disclosure'] != disclosure:
        raise ValueError('Missing or altered processed-reference limitations')
    axis = reference['time_axis']
    if (type(axis) is not dict or set(axis) != {'basis', 'origin_source_frame', 'frames_per_second', 'source_frames'}
            or axis['basis'] != 'nominal-source-frame-index' or type(axis['origin_source_frame']) is not int
            or number(axis['frames_per_second']) <= 0):
        raise ValueError('Explicit nominal source-frame axis required')
    frames = axis['source_frames']
    if (type(frames) is not list or not 2 <= len(frames) <= 10000 or any(type(f) is not int for f in frames)
            or frames != sorted(set(frames)) or axis['origin_source_frame'] != frames[0]):
        raise ValueError('Bounded increasing integer source frames required')
    root = Path(evidence_root).resolve()
    arrays_path = _file(root, reference['source_arrays'])
    provenance = read_json(_file(root, reference['source_provenance']))
    if (provenance.get('array_sha256') != reference['source_arrays']['sha256']
            or provenance.get('scope') != NOMINAL_SCOPE):
        raise ValueError('Nominal source provenance does not bind these arrays')
    _digest(provenance.get('native_archive_sha256')); _digest(provenance.get('native_member_sha256'))
    public = read_json(_file(root, reference['public_observations']))
    if type(public) is not list or not public:
        raise ValueError('Actual public timestamp evidence required')
    expected_public = set()
    for image in public:
        time = number(image['time'])
        native = axis['origin_source_frame']+time*axis['frames_per_second']
        frame = round(native)
        if abs(frame-native) > 1e-8 or frame not in frames:
            raise ValueError('Public observation does not map to the nominal source-frame axis')
        expected_public.add(frame)
    if reference['public_source_frames'] != sorted(expected_public):
        raise ValueError('Public/heldout source-frame split mismatch')
    receipt = read_json(_file(root, reference['observation_receipt']))
    if (receipt.get('version') != 'd2-nominal-marker-observation-receipt-v1' or receipt.get('approved') is not True
            or receipt.get('scope') != NOMINAL_SCOPE or receipt.get('case_sha256') != case_sha256
            or receipt.get('support_sha256') != nominal_support_digest(reference)
            or receipt.get('physical_measurement_accuracy_qualified') is not False):
        raise ValueError('Nominal observation qualification missing or changed')
    _name(receipt.get('authority'), 'nominal reference authority')
    markers = reference['markers']; records = reference['records']
    if type(markers) is not dict or not 1 <= len(markers) <= 10000:
        raise ValueError('Bounded explicit nominal marker inventory required')
    if type(records) is not list or len(records) != len(frames)*len(markers) or len(records) > 100000:
        raise ValueError('Complete declared marker/frame inventory required')
    # Disallow pickle/object data and unreasonable expansion before loading.
    import zipfile
    with zipfile.ZipFile(arrays_path) as archive:
        if len(archive.infolist()) > 128 or sum(i.file_size for i in archive.infolist()) > 64*1024*1024:
            raise ValueError('Nominal numeric evidence exceeds bounded inventory')
    with np.load(arrays_path, allow_pickle=False) as archive:
        arrays = {key: archive[key] for key in archive.files}
    if ('source_frames' not in arrays or arrays['source_frames'].dtype.kind not in 'iu'
            or not np.array_equal(arrays['source_frames'], frames)):
        raise ValueError('Numeric source-frame array differs from reference')
    seen_columns = set()
    for marker_id, marker in markers.items():
        _name(marker_id, 'marker ID')
        if type(marker) is not dict or set(marker) != {'target_id', 'source_label', 'positions_key', 'labels_key', 'column'}:
            raise ValueError('Explicit native marker identity required')
        for field in ('target_id', 'source_label', 'positions_key', 'labels_key'):
            _name(marker[field], field)
        column = marker['column']; key = marker['positions_key']; label_key = marker['labels_key']
        if type(column) is not int or column < 0 or key not in arrays or label_key not in arrays:
            raise ValueError('Marker array/column binding invalid')
        positions, labels = arrays[key], arrays[label_key]
        if (positions.ndim != 3 or positions.shape[0] != len(frames) or positions.shape[2] != 3
                or labels.ndim != 1 or len(labels) != positions.shape[1] or column >= len(labels)
                or labels.dtype.kind not in 'US' or str(labels[column]) != marker['source_label']
                or not np.isfinite(positions).all()):
            raise ValueError('Marker label/coordinate array mismatch')
        identity = key, column
        if identity in seen_columns:
            raise ValueError('One source marker cannot masquerade as multiple identities')
        seen_columns.add(identity)
    lookup = {}; stamps = set(); frame_indices = {f: i for i, f in enumerate(frames)}
    for row in records:
        if type(row) is not dict or set(row) != {'id', 'marker_id', 'target_id', 'source_frame', 'time', 'position_world_m', 'split'}:
            raise ValueError('Nominal observation metadata missing')
        _name(row['id'], 'nominal observation ID')
        marker = markers.get(row['marker_id']); frame = row['source_frame']
        if type(frame) is not int or frame not in frame_indices or marker is None or row['target_id'] != marker['target_id']:
            raise ValueError('Nominal marker/frame/target identity mismatch')
        if row['id'] in lookup or (row['marker_id'], frame) in stamps:
            raise ValueError('Duplicate nominal marker observation')
        time = (frame-axis['origin_source_frame'])/axis['frames_per_second']
        if abs(number(row['time'])-time) > 1e-12 or row['split'] != ('public' if frame in expected_public else 'heldout'):
            raise ValueError('Nominal time or evaluation split mismatch')
        vector(row['position_world_m'], 3)
        measured = arrays[marker['positions_key']][frame_indices[frame], marker['column']]
        if not np.array_equal(measured, row['position_world_m']):
            raise ValueError('Reference position differs from released numeric evidence')
        lookup[row['id']] = row; stamps.add((row['marker_id'], frame))
    return dict(observation_reference_qualified=True, physical_measurement_accuracy_qualified=False,
                prediction_attachment_qualified=False, records=records, source_frames=frames,
                public_frames=len(expected_public), heldout_frames=len(frames)-len(expected_public))


def score_nominal_markers(reference, policy, predictions, attachments, *, evidence_root,
                          case_sha256, reference_sha256, policy_sha256, attachments_sha256):
    """Separate nominal-observation qualification from trusted attachment gates.

    Predictions are trusted adapter-produced world marker centers keyed by
    observation ID, never new agent-submitted point tracks. Current ARCTIC
    attachments remain unavailable. Synthetic qualified attachments exercise
    scoring; this function neither invents offsets nor maps generic SDK frames.
    """
    validated = validate_nominal_marker_reference(reference, evidence_root=evidence_root,
                    case_sha256=case_sha256, reference_sha256=reference_sha256)
    if digest(policy) != _digest(policy_sha256) or digest(attachments) != _digest(attachments_sha256):
        raise ValueError('Nominal policy/attachment checksum mismatch')
    keys = {'version', 'scope', 'reference_sha256', 'target_weights', 'evaluation_split', 'position_scale_m',
            'velocity_scale_m_s', 'metric_deadband_m', 'deadband_semantics', 'temporal', 'missing_prediction', 'missing_attachment'}
    if (type(policy) is not dict or set(policy) != keys or policy['version'] != NOMINAL_POLICY_VERSION
            or policy['scope'] != NOMINAL_SCOPE or policy['reference_sha256'] != reference_sha256):
        raise ValueError('Unexpected nominal policy/reference binding')
    if (policy['evaluation_split'] not in ('public', 'heldout', 'all') or number(policy['metric_deadband_m']) != 0
            or policy['deadband_semantics'] != 'metric-choice-not-physical-uncertainty'
            or policy['temporal'] != 'adjacent-selected-frame-secants-per-marker'
            or policy['missing_prediction'] != 'zero' or policy['missing_attachment'] != 'unavailable'):
        raise ValueError('Unsupported nominal marker semantics')
    _weights(policy['target_weights'])
    if set(policy['target_weights']) != {marker['target_id'] for marker in reference['markers'].values()}:
        raise ValueError('Nominal policy must retain the complete declared target inventory')
    for key in ('position_scale_m', 'velocity_scale_m_s'):
        if number(policy[key]) <= 0:
            raise ValueError('Positive finite nominal score scales required')
    if (type(attachments) is not dict or set(attachments) != {'version', 'reference_sha256', 'markers'}
            or attachments['version'] != NOMINAL_ATTACHMENT_VERSION or attachments['reference_sha256'] != reference_sha256
            or type(attachments['markers']) is not dict or set(attachments['markers']) != set(reference['markers'])):
        raise ValueError('Explicit attachment inventory bound to nominal reference required')
    missing = []
    root = Path(evidence_root).resolve()
    for marker_id, binding in attachments['markers'].items():
        if type(binding) is not dict or binding.get('status') not in ('qualified', 'unavailable'):
            raise ValueError('Attachment status required')
        if binding['status'] == 'unavailable':
            if set(binding) != {'status', 'reason'}:
                raise ValueError('Unknown attachment must disclose its limitation')
            _name(binding['reason'], 'attachment limitation'); missing.append(marker_id)
        else:
            if set(binding) != {'status', 'adapter_id', 'receipt'}:
                raise ValueError('Qualified attachment requires a trusted adapter receipt')
            _name(binding['adapter_id'], 'trusted attachment adapter')
            receipt = read_json(_file(root, binding['receipt']))
            if (receipt.get('approved') is not True or receipt.get('marker_id') != marker_id
                    or receipt.get('target_id') != reference['markers'][marker_id]['target_id']
                    or receipt.get('reference_sha256') != reference_sha256
                    or receipt.get('adapter_id') != binding['adapter_id']
                    or receipt.get('observable') != 'physical-marker-center'
                    or receipt.get('coordinate_frame') != reference['coordinate_frame']):
                raise ValueError('Unqualified or mismatched marker attachment receipt')
            _file(root, receipt.get('geometry_and_offset_evidence'))
    selected = [dict(row, uncertainty_m=0.) for row in validated['records']
                if policy['evaluation_split'] == 'all' or row['split'] == policy['evaluation_split']]
    pairs = []
    for marker_id in reference['markers']:
        track = sorted([row for row in selected if row['marker_id'] == marker_id], key=lambda row: row['source_frame'])
        for a, b in zip(track, track[1:]):
            pairs.append(dict(id=a['id']+'__'+b['id'], start=a['id'], end=b['id']))
    result = dict(version=NOMINAL_POLICY_VERSION, scope=NOMINAL_SCOPE, overall_score=None, admission_changed=False,
                  observation_reference_qualified=True, physical_measurement_accuracy_qualified=False,
                  prediction_attachment_qualified=not missing, missing_attachment_markers=sorted(missing),
                  selected_records=len(selected), selected_temporal_pairs=len(pairs),
                  metric_deadband_m=0., deadband_semantics='metric-choice-not-physical-uncertainty',
                  prediction_input_semantics='trusted-maintainer-adapter-output-only-not-agent-point-tracks',
                  reference_sha256=reference_sha256, policy_sha256=policy_sha256, attachments_sha256=attachments_sha256)
    if missing:
        unavailable = dict(available=False, score=None, reason='Prediction marker-center attachments are not qualified')
        return dict(result, motion=unavailable.copy(), temporal=unavailable.copy())
    numeric = _compare(selected, predictions, pairs, policy['target_weights'], policy['position_scale_m'], policy['velocity_scale_m_s'])
    # The shared kernel's zero excess allowance is a metric deadband here, not a
    # physical uncertainty estimate. Remove uncertainty wording from public rows.
    for row in numeric['temporal_pairs']:
        row['metric_deadband_m_s'] = row.pop('uncertainty_m_s')
    return dict(result, **numeric)
