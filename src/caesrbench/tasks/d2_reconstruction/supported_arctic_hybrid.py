"""Image hand landmarks and geometry-defined nominal object fiducials.

This explicitly versioned convention is not a physical marker attachment. Only
validated reconstruction assets/captures enter prediction; callers cannot supply
marker trajectories, offsets, or a replacement calibration.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

import numpy as np

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_common.real_case import rigid
from . import arctic_object_marker_adapter as adapter
from .supported_markers import digest, validate_nominal_marker_reference, _compare
from .supported_motion import evaluate_image_motion
from .supported_motion_diagnostics import _file

VERSION = 'd2-arctic-hybrid-nominal-motion-v1'
REFERENCE_VERSION = 'd2-arctic-hybrid-reference-v1'
CONVENTION_VERSION = 'd2-arctic-public-nominal-fiducials-v1'
TARGETS = ('t_left', 't_object', 't_right')
MARKERS = tuple(['Bottom'+str(i) for i in range(1, 5)]+['Top'+str(i) for i in range(1, 6)])
PUBLIC_NAME = 'object_fiducials.json'


def file_sha(path):
    with Path(path).open('rb') as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024*1024), b''):
            checksum.update(block)
        return checksum.hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _read(path):
    return json.loads(Path(path).read_text())


def retained_object_inventory(nominal):
    records = [dict(row, uncertainty_m=0.) for row in nominal['records']
               if row['target_id'] == 't_object' and row['split'] == 'heldout']
    pairs = []
    for marker in MARKERS:
        rows = sorted((r for r in records if r['marker_id'] == marker), key=lambda r: r['time'])
        _require(len(rows) == 60, 'Expected sixty retained heldout frames per object marker')
        for first, second in zip(rows, rows[1:]):
            pairs.append(dict(id='object-secant-'+str(len(pairs)), start=first['id'], end=second['id']))
    _require(len(records) == 540 and len(pairs) == 531, 'Changed object reference inventory')
    return records, pairs


def _source_obj(raw):
    vertices, triangles = [], []
    for line in raw.decode().splitlines():
        if line.startswith('v '):
            vertices.append([float(v)/1000 for v in line.split()[1:4]])
        elif line.startswith('f '):
            values = [int(v.split('/')[0])-1 for v in line.split()[1:]]
            _require(len(values) == 3, 'Released source triangles required')
            triangles.append(values)
    return vertices, triangles


def validate_arctic_hybrid_reference(reference_root, *, case_dir, reference_sha256):
    """Fail closed on changed source, frame, convention, implementation or pairs."""
    root, case = Path(reference_root).resolve(), Path(case_dir).resolve()
    _require(file_sha(root/'reference.json') == reference_sha256, 'Hybrid reference checksum mismatch')
    ref = _read(root/'reference.json')
    expected = {'version', 'case_sha256', 'image_manifest_sha256', 'image_policy_sha256', 'nominal_reference',
                'nominal_reference_digest', 'adapter_sha256', 'calibration', 'source_geometry', 'source_layout',
                'source_parts', 'source_hinge_rest', 'source_hinge_axis', 'public_convention', 'records', 'temporal_pairs'}
    _require(set(ref) == expected and ref['version'] == REFERENCE_VERSION, 'Unknown hybrid reference schema')
    _require(file_sha(case/'public/scene_contract.json') == ref['case_sha256'], 'Hybrid reference case/frame mismatch')
    _require(file_sha(case/'private/supported_images/manifest.json') == ref['image_manifest_sha256'], 'Hybrid image support changed')
    scoring = _read(case/'private/scoring.json')
    _require(scoring.get('image_motion_policy_sha256') == ref['image_policy_sha256'] and
             digest(scoring.get('image_motion_policy')) == ref['image_policy_sha256'], 'Hybrid hand policy changed before preflight')
    _require(scoring['image_motion_policy']['target_weights'] == {t: 1/3 for t in TARGETS} and
             scoring['image_motion_policy']['position_scale'] == 5. and
             scoring['image_motion_policy']['velocity_scale'] == 20., 'Hybrid hand scales/weights changed')
    _require(file_sha(Path(adapter.__file__)) == ref['adapter_sha256'], 'Object adapter implementation changed')
    nominal_path = _file(root, ref['nominal_reference'])
    nominal = _read(nominal_path)
    validate_nominal_marker_reference(nominal, evidence_root=nominal_path.parent,
                                     case_sha256=ref['case_sha256'], reference_sha256=ref['nominal_reference_digest'])
    _require(file_sha(case/'public/observations.json') == nominal['public_observations']['sha256'], 'Public/heldout frame evidence changed')
    _require({k for k, v in nominal['markers'].items() if v['target_id'] == 't_object'} == set(MARKERS), 'Object marker identity changed')
    records, pairs = retained_object_inventory(nominal)
    _require(ref['records'] == records and ref['temporal_pairs'] == pairs, 'Changed marker positions or retained temporal pairs')
    calibration = _read(_file(root, ref['calibration']))
    with np.load(_file(root, ref['source_geometry']), allow_pickle=False) as archive:
        _require(set(archive.files) == {'vertices', 'base_triangles', 'hinge_triangles'}, 'Unexpected calibration geometry arrays')
        centers = {p: adapter.hull_volume_centroid(archive['vertices'], archive[p+'_triangles']) for p in ('base', 'hinge')}
    _require(set(ref['source_parts']) == {'base', 'hinge'}, 'Both released part geometries required')
    for part, item in ref['source_parts'].items():
        actual = adapter.hull_volume_centroid(*_source_obj(_file(root, item).read_bytes()))
        _require(np.allclose(actual, centers[part], atol=1e-9, rtol=0), 'Calibrated hull differs from released source geometry')
    layout = _read(_file(root, ref['source_layout']))
    raw_markers = np.r_[layout['mocap_bottom'], layout['mocap_top']]/1000
    _require(raw_markers.shape == (9, 3), 'Released layout must contain nine marker centers')
    _require(ref['source_hinge_rest'] == np.eye(4).tolist() and ref['source_hinge_axis'] == [0, 0, -1], 'Released hinge frame changed')
    geometry = dict(version=adapter.VERSION, centroids=centers, hinge_rest=np.eye(4), axis=np.array([0., 0., -1.]))
    calibrated = adapter.calibrate_released_layout(geometry, {
        name: dict(part='base' if i < 4 else 'hinge', position_m=raw_markers[i].tolist()) for i, name in enumerate(MARKERS)})
    _require(digest(calibration) == digest(calibrated), 'Canonical offsets differ from released calibration')
    public = _read(_file(root, ref['public_convention']))
    _require(file_sha(case/'public'/PUBLIC_NAME) == ref['public_convention']['sha256'], 'Public canonical convention missing or changed')
    _require(public == public_convention(calibration, ref['calibration']['sha256']), 'Canonical public disclosure changed')
    return dict(reference=ref, calibration=calibration, records=records, temporal_pairs=pairs,
                observation_reference_qualified=True, physical_attachment_claim=False)


def public_convention(calibration, calibration_sha256):
    """Only neutral offsets/algorithm; no measured trajectories or target meshes."""
    return dict(version=CONVENTION_VERSION, adapter=adapter.VERSION, calibration_sha256=calibration_sha256,
                calibration=calibration, observable='geometry-defined-nominal-object-fiducials',
                physical_marker_attachment_claim=False, metric_deadband_m=0.,
                deadband_semantics='metric-choice-not-physical-uncertainty',
                position_scale_m=.03, velocity_scale_m_s=.2,
                frame=dict(centroid='convex-volume centroid of referenced part triangle vertices',
                           origin='projection of centroid onto signed hinge line', x='normalized radial direction',
                           z='signed hinge axis', y='z cross x'),
                undefined_part='zero credit for every dependent marker observation and secant; no denominator removal',
                coupling='Changed shape may change the fiducial frame and its motion score',
                timing='successive retained heldout nominal recorded frames; actual endpoint dt; secant not instantaneous velocity')


def _partial_geometry(asset):
    """Keep a valid part when only the other part has an undefined envelope."""
    rig = asset.get('rig') or {}
    joints = rig.get('joints', [])
    _require(rig.get('backend') == 'linear-blend-skinning-v1' and len(joints) == 2 and
             [(j.get('name'), j.get('parent'), j.get('kind')) for j in joints] ==
             [('base', -1, 'fixed'), ('hinge', 0, 'revolute')], 'Invalid declared object skeleton')
    _require(np.allclose(rigid(joints[0]['rest']), np.eye(4), atol=1e-12, rtol=0), 'Invalid fixed base rest')
    rest = rigid(joints[1]['rest']); axis = np.asarray(joints[1]['axis'], dtype=float)
    _require(axis.shape == (3,) and np.isfinite(axis).all() and abs(np.linalg.norm(axis)-1) < 1e-9, 'Invalid signed axis')
    vertices, triangles, offset = [], [], 0
    for mesh in asset['scene']['meshes']:
        vertices.extend(mesh['vertices']); triangles.extend((np.asarray(mesh['triangles'], dtype=int).reshape(-1, 3)+offset).tolist())
        offset += len(mesh['vertices'])
    vertices = np.asarray(vertices, dtype=float); triangles = np.asarray(triangles, dtype=int).reshape(-1, 3)
    weights = np.asarray(rig['weights'])
    _require(weights.shape == (len(vertices), 2) and np.all((weights == 0) | (weights == 1)) and
             np.all(weights.sum(axis=1) == 1), 'One-hot object part weights required')
    labels = weights.argmax(axis=1)
    _require(not len(triangles) or (triangles.min() >= 0 and triangles.max() < len(vertices)), 'Invalid triangle indices')
    _require(not np.any(labels[triangles] != labels[triangles[:, :1]]), 'Cross-part triangles')
    centers, failures = {}, {}
    for part, label in [('base', 0), ('hinge', 1)]:
        try:
            centers[part] = adapter.hull_volume_centroid(vertices, triangles[labels[triangles[:, 0]] == label])
        except ValueError as error:
            failures[part] = str(error)
    return dict(version=adapter.VERSION, centroids=centers, hinge_rest=rest, axis=axis), failures


def object_predictions(capture, assets, records, calibration):
    """Trusted adapter output only; missing/inactive/undefined part stays absent."""
    candidates = [b for b in capture['bindings'] if b['target_id'] == 't_object']
    _require(len(candidates) <= 1, 'Duplicate target binding')
    if not candidates:
        return {}, {'object': 'missing target binding'}
    binding = candidates[0]; asset = assets.get(binding['asset_id'])
    _require(asset is not None and asset_digest(asset) == binding['asset_sha256'], 'Object asset/binding digest mismatch')
    try:
        geometry, failures = _partial_geometry(asset)
    except (KeyError, TypeError, ValueError) as error:
        return {}, {'object': str(error)}
    values = {}
    for time in sorted({r['time'] for r in records}):
        for part in ('base', 'hinge'):
            if part not in geometry['centroids']:
                continue
            part_geometry = dict(geometry, centroids={part: geometry['centroids'][part]})
            part_calibration = dict(calibration, markers={k: v for k, v in calibration['markers'].items() if v['part'] == part})
            try:
                predictions = adapter.predict_object_marker_centers(part_geometry, binding, time, part_calibration)
            except (KeyError, TypeError, ValueError, np.linalg.LinAlgError) as error:
                failures[part] = str(error)
                continue
            values.update({(time, marker): xyz for marker, xyz in predictions.items()})
    return {r['id']: values[(r['time'], r['marker_id'])] for r in records if (r['time'], r['marker_id']) in values}, failures


def combine_components(image, obj):
    result = {}
    for component in ('motion', 'temporal'):
        per_target = {}
        for target in TARGETS:
            source = obj if target == 't_object' else image
            row = deepcopy(source[component]['per_target'][target])
            row.update(weight=1/3, units=('metres' if component == 'motion' else 'metres/second') if target == 't_object'
                       else ('pixels' if component == 'motion' else 'pixels/second'))
            per_target[target] = row
        missing = [t for t, r in per_target.items() if not r['reference_supported']]
        required = sum(r['required_records'] for r in per_target.values())
        available = sum(r['available_predictions'] for r in per_target.values())
        result[component] = dict(available=not missing, score=None if missing else sum(r['score']/3 for r in per_target.values()),
            per_target=per_target, units='dimensionless credit; raw units per target', missing_reference_targets=missing,
            required_records=required, available_predictions=available, missing_predictions=required-available,
            prediction_coverage=available/required if required else None, reference_target_coverage=(3-len(missing))/3,
            reference_weight_coverage=(3-len(missing))/3, reason='Missing hybrid reference target' if missing else None)
    return result


def evaluate_arctic_hybrid_motion(capture, assets, manifest_path, *, case_dir, image_policy,
                                 image_policy_sha256, reference_root, reference_sha256):
    qualified = validate_arctic_hybrid_reference(reference_root, case_dir=case_dir, reference_sha256=reference_sha256)
    ref = qualified['reference']
    _require(image_policy_sha256 == ref['image_policy_sha256'] and digest(image_policy) == image_policy_sha256,
             'Hybrid hand policy mismatch')
    _require(image_policy['target_weights'] == {t: 1/3 for t in TARGETS} and
             image_policy['position_scale'] == 5. and image_policy['velocity_scale'] == 20., 'Changed hybrid hand scales/weights')
    path = Path(manifest_path); path = path/'manifest.json' if path.is_dir() else path
    _require(file_sha(path) == ref['image_manifest_sha256'], 'Hybrid manifest argument mismatch')
    image = evaluate_image_motion(capture, assets, path, case_dir=case_dir, policy=image_policy, policy_sha256=image_policy_sha256)
    predictions, failures = object_predictions(capture, assets, qualified['records'], qualified['calibration'])
    obj = _compare(qualified['records'], predictions, qualified['temporal_pairs'], {'t_object': 1.}, .03, .2)
    obj.update(adapter=adapter.VERSION, failures=failures, metric_deadband_m=0.,
               physical_attachment_claim=False, scope='released processed marker agreement under a public geometry-defined fiducial convention')
    return dict(version=VERSION, **combine_components(image, obj), image=image, object=obj,
                reference_sha256=reference_sha256, physical_depth_or_hand_marker_claim=False,
                admission_changed=False, scales=dict(hand_position_px=5., hand_secant_px_s=20., object_position_m=.03, object_secant_m_s=.2))
