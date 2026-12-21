"""Versioned scores on explicitly supported motion observations.

This consumer certifies neither hidden joints/surfaces nor continuous physical
motion. References and score policy are independently hash-bound. Missing
predictions receive zero credit; missing *reference* targets make the component
unavailable rather than silently renormalizing target weights.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from caesrbench.domains.animation_capture import canonical_bytes, number
from caesrbench.domains.animated_scene import _deform, interpolate, rotation
from caesrbench.tasks.d2_common.evaluation import project
from caesrbench.tasks.d2_common.real_case import rigid
from .evaluation import credit
from .supported_motion_diagnostics import (
    _bindings, _digest, _name, _prediction, evaluate_supported_motion, support_digest,
)

VERSION = 'd2-supported-motion-score-v1'
POLICY_VERSION = 'd2-supported-motion-policy-v1'
IMAGE_POLICY_VERSION = 'd2-supported-image-motion-policy-v1'


def policy_digest(policy):
    return hashlib.sha256(canonical_bytes(policy)).hexdigest()


def observation_id(view, landmark):
    return f"{view['camera_id']}|{view['time']:.17g}|{landmark['target_id']}|{landmark['joint_index']}"


def _policy(policy, expected_sha256, reference_digest, *, image=False):
    keys = {'version', 'support_sha256', 'target_weights', 'position_scale', 'velocity_scale',
            'kernel', 'missing_prediction', 'missing_reference'}
    if image:
        keys |= {'temporal_pairs', 'camera_streams', 'time_basis'}
    if (type(policy) is not dict or set(policy) != keys or
            policy['version'] != (IMAGE_POLICY_VERSION if image else POLICY_VERSION)):
        raise ValueError('Unexpected supported motion policy schema')
    if policy_digest(policy) != _digest(expected_sha256):
        raise ValueError('Supported motion policy checksum mismatch')
    if _digest(policy['support_sha256']) != reference_digest:
        raise ValueError('Motion policy belongs to different reference support')
    if (policy['kernel'] != 'half-credit-squared-excess' or
            policy['missing_prediction'] != 'zero' or policy['missing_reference'] != 'unavailable'):
        raise ValueError('Unsupported credit/coverage policy')
    weights = policy['target_weights']
    if type(weights) is not dict or not weights:
        raise ValueError('Explicit target weights required')
    for target, weight in weights.items():
        _name(target, 'weighted target')
        if number(weight) <= 0:
            raise ValueError('Target weights must be positive')
    if not math.isclose(sum(weights.values()), 1., rel_tol=0., abs_tol=1e-12):
        raise ValueError('Target weights must sum to one; no implicit renormalization')
    for key in ('position_scale', 'velocity_scale'):
        if number(policy[key]) <= 0:
            raise ValueError('Positive finite scales required')
    if image:
        if policy['time_basis'] != 'nominal-recorded-frame-times':
            raise ValueError('Image observations support nominal recorded frames only')
        if type(policy['camera_streams']) is not dict or type(policy['temporal_pairs']) is not list:
            raise ValueError('Explicit camera streams and temporal pairs required')
        for camera, stream in policy['camera_streams'].items():
            _name(camera, 'camera'); _name(stream, 'camera stream')
    return weights


def _aggregate(rows, weights, *, error_key, excess_key, units):
    """Mean sample credits within targets, then immutable declared target weights."""
    if any(row['target_id'] not in weights for row in rows):
        raise ValueError('Reference target absent from declared weighting policy')
    targets = {}
    for target, weight in weights.items():
        required = [row for row in rows if row['target_id'] == target]
        available = [row for row in required if row['available']]
        mean = lambda key: float(np.mean([row[key] for row in available])) if available else None
        targets[target] = dict(weight=weight, reference_supported=bool(required),
            required_records=len(required), available_predictions=len(available),
            missing_predictions=len(required)-len(available),
            prediction_coverage=len(available)/len(required) if required else None,
            score=float(np.mean([row['score'] for row in required])) if required else None,
            available_only_mean_error=mean(error_key), available_only_mean_excess=mean(excess_key),
            all_required_mean_error=mean(error_key) if required and len(available)==len(required) else None)
    supported = [target for target, row in targets.items() if row['reference_supported']]
    missing = [target for target in weights if target not in supported]
    all_available = [row for row in rows if row['available']]
    return dict(available=not missing, score=None if missing else sum(weights[t]*targets[t]['score'] for t in weights),
        missing_reference_targets=missing, reference_target_coverage=len(supported)/len(weights),
        reference_weight_coverage=sum(weights[t] for t in supported), required_records=len(rows),
        available_predictions=len(all_available), missing_predictions=len(rows)-len(all_available),
        prediction_coverage=len(all_available)/len(rows) if rows else None,
        units=units, per_target=targets,
        reason='Missing independently supported reference targets' if missing else None)


def score_supported_joints(capture, assets, support, policy, *, evidence_root,
                           case_sha256, policy_sha256):
    """Score reviewed measured/triangulated joints and explicitly supported pairs.

    Uses the diagnostics v1 support/receipt schema, including exact comparison
    times, independent evidence hashes, explicit excluded joints and uncertainty.
    No source-fitted joint or unreviewed triangulation is admitted by this call.
    """
    weights = _policy(policy, policy_sha256, support_digest(support))
    result = evaluate_supported_motion(capture, assets, support,
                                      evidence_root=evidence_root, case_sha256=case_sha256)
    observations = result['observations']; pairs = result['temporal_pairs']
    for row in observations:
        row['score'] = credit(row['excess_error_m'], policy['position_scale']) if row['available'] else 0.
    for row in pairs:
        row['score'] = credit(row['excess_error_m_s'], policy['velocity_scale']) if row['available'] else 0.
    return dict(version=VERSION, scope='reviewed-world-joint-subset', overall_score=None,
        admission_changed=False, policy_sha256=policy_sha256, support_sha256=support_digest(support),
        observations=observations, excluded_unsupported=result['excluded_unsupported'], temporal_pairs=pairs,
        motion=_aggregate(observations, weights, error_key='error_m', excess_key='excess_error_m', units='metres'),
        temporal=_aggregate(pairs, weights, error_key='error_m_s', excess_key='excess_error_m_s', units='metres/second'),
        limitations=['Only declared observed joints/times; no whole-rig or hidden-surface correctness.',
                    'Temporal scores compare endpoint secant velocities, not instantaneous motion.',
                    'Position uncertainty propagates as (u0+u1)/dt at exact comparison times.',
                    'Component scores do not themselves admit a release.'])


def validate_image_motion_reference(manifest, policy, policy_sha256, manifest_sha256):
    """Preflight trusted image policy/references before handling any submission.

    This is a structural/numeric check of an already hash-verified package, not
    an independent reference approval. It requires no predicted assets/capture.
    """
    weights = _policy(policy,policy_sha256,manifest_sha256,image=True)
    if type(manifest) is not dict or type(manifest.get('views')) is not list:
        raise ValueError('Expected supported image view inventory')
    records = {}; supported = {}; cameras = {}; views_seen = set()
    for view in manifest['views']:
        if type(view) is not dict:
            raise ValueError('Malformed supported image view')
        camera_id = _name(view.get('camera_id'),'camera ID')
        time = number(view.get('time'))
        if (camera_id,time) in views_seen:
            raise ValueError('Duplicate image view identity')
        views_seen.add((camera_id,time))
        camera = view.get('camera')
        if type(camera) is not dict:
            raise ValueError('Missing bound camera calibration')
        for key in ('width','height'):
            if type(camera.get(key)) is not int or camera[key] <= 0:
                raise ValueError('Positive integer camera dimensions required')
        for key in ('fx','fy'):
            if number(camera.get(key)) <= 0:
                raise ValueError('Positive camera focal length required')
        for key in ('cx','cy'):
            number(camera.get(key))
        number(camera.get('skew',0.))
        distortion = camera.get('distortion',[0.]*5)
        if type(distortion) is not list or len(distortion)!=5 or any(number(v)!=0 for v in distortion):
            raise ValueError('Only audited rectified cameras are supported')
        rigid(camera.get('world_from_camera'))
        stream = camera.get('stream_id',camera_id)
        _name(stream,'native camera stream')
        declared = policy['camera_streams'].get(camera_id)
        if declared is not None and declared != stream:
            raise ValueError('Policy camera stream contradicts bound source calibration')
        if camera_id in cameras and cameras[camera_id] != camera:
            raise ValueError('Camera identity has inconsistent bound calibration')
        cameras[camera_id] = camera
        landmarks = view.get('landmarks')
        if type(landmarks) is not list:
            raise ValueError('Explicit landmark inventory required')
        for landmark in landmarks:
            if type(landmark) is not dict:
                raise ValueError('Malformed landmark reference')
            target = _name(landmark.get('target_id'),'landmark target')
            joint_index = landmark.get('joint_index')
            if type(joint_index) is not int or joint_index < 0:
                raise ValueError('Invalid source landmark index')
            mapping = landmark.get('mapping')
            if type(mapping) is not dict or len(mapping)!=1 or not set(mapping)<={'joint','vertex'}:
                raise ValueError('Expected a single trusted joint or vertex mapping')
            if 'joint' in mapping:
                _name(mapping['joint'],'mapped joint name')
            elif type(mapping['vertex']) is not int or mapping['vertex']<0:
                raise ValueError('Vertex mapping index must be a nonnegative integer')
            xy = landmark.get('xy')
            if type(xy) is not list or len(xy)!=2:
                raise ValueError('Expected image landmark coordinates')
            if not (0 <= number(xy[0]) < camera['width'] and 0 <= number(xy[1]) < camera['height']):
                raise ValueError('Reference landmark is outside calibrated image')
            if number(landmark.get('uncertainty_px')) < 0:
                raise ValueError('Negative image landmark uncertainty')
            if type(landmark.get('eligible')) is not bool:
                raise ValueError('Explicit boolean reference eligibility required')
            identity = observation_id(view,landmark)
            if identity in records:
                raise ValueError('Duplicate image motion observation')
            records[identity] = (view,landmark)
            if landmark['eligible']:
                if target not in weights:
                    raise ValueError('Reference target absent from declared weighting policy')
                supported[identity] = (view,landmark)
    if set(policy['camera_streams'])-set(cameras):
        raise ValueError('Camera stream policy names an unknown camera')
    seen = set(); endpoints = set()
    for pair in policy['temporal_pairs']:
        if type(pair) is not dict or set(pair)!={'id','start','end'}:
            raise ValueError('Explicit image temporal pair required')
        for key in ('id','start','end'):
            _name(pair[key],'temporal '+key)
        if pair['id'] in seen or (pair['start'],pair['end']) in endpoints:
            raise ValueError('Duplicate image temporal pair')
        seen.add(pair['id']);endpoints.add((pair['start'],pair['end']))
        if pair['start'] not in supported or pair['end'] not in supported:
            raise ValueError('Temporal pair endpoint is not an eligible reference')
        va,a = supported[pair['start']];vb,b = supported[pair['end']]
        if a['target_id']!=b['target_id'] or a['joint_index']!=b['joint_index'] or vb['time']<=va['time']:
            raise ValueError('Temporal pair requires increasing supported samples of the same landmark')
        if a['mapping']!=b['mapping']:
            raise ValueError('Image landmark semantics change across temporal pair')
        sa=policy['camera_streams'].get(va['camera_id']);sb=policy['camera_streams'].get(vb['camera_id'])
        if sa is None or sa!=sb:
            raise ValueError('Image temporal pair must use one explicitly declared camera stream')
        for key in ('width','height','fx','fy','cx','cy','skew','distortion'):
            default=0 if key=='skew' else [0]*5 if key=='distortion' else None
            if va['camera'].get(key,default)!=vb['camera'].get(key,default):
                raise ValueError('Image temporal pair changes pixel coordinate calibration')
        bound=(a['uncertainty_px']+b['uncertainty_px'])/(vb['time']-va['time'])
        if not math.isfinite(bound):
            raise ValueError('Nonfinite image velocity uncertainty')
    return dict(eligible_observations=len(supported),excluded_observations=len(records)-len(supported),
                temporal_pairs=len(seen),reference_target_ids=sorted({p['target_id'] for _,p in supported.values()}))


def _image_scores(capture, assets, manifest, policy, policy_sha256, manifest_sha256, *, landmark_bindings=None):
    """Internal pure computation; caller must verify manifest/evidence before use."""
    validate_image_motion_reference(manifest,policy,policy_sha256,manifest_sha256)
    weights = policy['target_weights']
    bindings = _bindings(capture, assets)
    states = {}; observations = []; excluded = []; lookup = {}; records = {}
    for view in manifest['views']:
        time = number(view['time'])
        for landmark in view.get('landmarks', []):
            identity = observation_id(view, landmark)
            if identity in records:
                raise ValueError('Duplicate image motion observation')
            records[identity] = (view, landmark)
            if not landmark['eligible']:
                excluded.append(dict(id=identity, target_id=landmark['target_id'],
                                     reason='Reviewed but outside declared precision/visibility eligibility'))
                continue
            uncertainty = number(landmark['uncertainty_px'])
            if uncertainty < 0:
                raise ValueError('Negative image landmark uncertainty')
            row = dict(id=identity, target_id=landmark['target_id'], joint_index=landmark['joint_index'],
                camera_id=view['camera_id'], time=time, uncertainty_px=uncertainty,
                reference_xy=landmark['xy'], predicted_xy=None, available=False,
                status='missing_target_or_inactive', error_px=None, excess_error_px=None, score=0.)
            target_id = landmark['target_id']; binding_entry = bindings.get(target_id)
            if (binding_entry and capture['interval'][0] <= time <= capture['interval'][1]
                    and any(lo <= time <= hi for lo,hi in binding_entry[1])):
                mapping = landmark['mapping']
                if type(mapping) is not dict or len(mapping) != 1 or not set(mapping) <= {'joint','vertex'}:
                    raise ValueError('Expected a single trusted joint or vertex mapping')
                if landmark_bindings is not None:
                    from caesrbench.domains.reconstruction_flexible import REFERENCE_NAMES, anchor_point
                    name = REFERENCE_NAMES.get(mapping.get('joint'))
                    if name is None:
                        raise ValueError('Reference landmark lacks a semantic name')
                    binding = binding_entry[0]
                    point = anchor_point(landmark_bindings[target_id][name], binding,
                                         assets[binding['asset_id']], time)
                elif 'joint' in mapping:
                    _name(mapping['joint'], 'mapped joint name')
                    point, _ = _prediction(dict(time=time,target_id=target_id,joint_name=mapping['joint']),
                                           capture,assets,bindings)
                else:
                    if type(mapping['vertex']) is not int or mapping['vertex'] < 0:
                        raise ValueError('Vertex mapping index must be a nonnegative integer')
                    key = (time,target_id)
                    if key not in states:
                        # Use the same trusted skinning/FK as scene evaluation;
                        # normal/triangle regeneration is irrelevant to landmarks.
                        binding = binding_entry[0]
                        translation, quaternion, channels = interpolate(binding,time)
                        vertices, _ = _deform(assets[binding['asset_id']],channels)
                        states[key] = vertices @ rotation(quaternion).T + np.asarray(translation)
                    vertices = states[key]
                    point = vertices[mapping['vertex']] if mapping['vertex'] < len(vertices) else None
                    if point is not None and not np.isfinite(point).all():
                        point = None
                row['status'] = 'missing_mapped_landmark'
                if point is not None:
                    xy, depth = project(np.asarray([point]), view['camera'])
                    row['status'] = 'point_behind_camera_or_nonfinite'
                    if depth[0] > 0 and np.isfinite(xy).all():
                        error = math.dist(xy[0], landmark['xy'])
                        if not math.isfinite(error):
                            raise ValueError('Nonfinite image error')
                        row.update(available=True, status='available', predicted_xy=xy[0].tolist(),
                                   error_px=error, excess_error_px=max(0., error-uncertainty),
                                   score=credit(error, policy['position_scale'], uncertainty))
            observations.append(row); lookup[identity] = row
    pairs = []; seen = set(); endpoints = set()
    for pair in policy['temporal_pairs']:
        if type(pair) is not dict or set(pair) != {'id','start','end'}:
            raise ValueError('Explicit image temporal pair required')
        _name(pair['id'], 'image temporal pair')
        if pair['id'] in seen or (pair['start'],pair['end']) in endpoints:
            raise ValueError('Duplicate image temporal pair')
        seen.add(pair['id']); endpoints.add((pair['start'],pair['end']))
        a, b = lookup.get(pair['start']), lookup.get(pair['end'])
        if (a is None or b is None or a['target_id'] != b['target_id']
                or a['joint_index'] != b['joint_index'] or b['time'] <= a['time']):
            raise ValueError('Temporal pair requires increasing supported samples of the same landmark')
        stream_a = policy['camera_streams'].get(a['camera_id'])
        stream_b = policy['camera_streams'].get(b['camera_id'])
        if stream_a is None or stream_a != stream_b:
            raise ValueError('Image temporal pair must use one explicitly declared camera stream')
        view_a, landmark_a = records[a['id']]; view_b, landmark_b = records[b['id']]
        if landmark_a['mapping'] != landmark_b['mapping']:
            raise ValueError('Image landmark semantics change across temporal pair')
        for key in ('width','height','fx','fy','cx','cy','skew','distortion'):
            default = 0 if key=='skew' else [0]*5 if key=='distortion' else None
            if view_a['camera'].get(key,default) != view_b['camera'].get(key,default):
                raise ValueError('Image temporal pair changes pixel coordinate calibration')
        dt = b['time']-a['time']; uncertainty = (a['uncertainty_px']+b['uncertainty_px'])/dt
        if not math.isfinite(uncertainty):
            raise ValueError('Nonfinite image velocity uncertainty')
        available = (a['available'] and b['available'] and
            any(lo <= a['time'] < b['time'] <= hi for lo,hi in bindings[a['target_id']][1]))
        row = dict(pair, target_id=a['target_id'], joint_index=a['joint_index'], dt_s=dt,
                   camera_stream_id=stream_a, available=available, uncertainty_px_s=uncertainty,
                   error_px_s=None, excess_error_px_s=None, predicted_velocity_px_s=None,
                   reference_velocity_px_s=None, score=0.,
                   status='available' if available else 'missing_endpoint_or_inactive_interval')
        if available:
            predicted = (np.asarray(b['predicted_xy'])-a['predicted_xy'])/dt
            reference = (np.asarray(b['reference_xy'])-a['reference_xy'])/dt
            error = math.dist(predicted,reference)
            if not math.isfinite(error):
                raise ValueError('Nonfinite image temporal error')
            row.update(error_px_s=error, excess_error_px_s=max(0.,error-uncertainty),
                       predicted_velocity_px_s=predicted.tolist(), reference_velocity_px_s=reference.tolist(),
                       score=credit(error,policy['velocity_scale'],uncertainty))
        pairs.append(row)
    return dict(version=VERSION, scope='reviewed-image-landmark-subset', overall_score=None,
        admission_changed=False, policy_sha256=policy_sha256, support_sha256=manifest_sha256,
        observations=observations, excluded_unsupported=excluded, temporal_pairs=pairs,
        motion=_aggregate(observations,weights,error_key='error_px',excess_key='excess_error_px',units='pixels'),
        temporal=_aggregate(pairs,weights,error_key='error_px_s',excess_key='excess_error_px_s',units='pixels/second'),
        limitations=['Nominal recorded frame reprojection; not world-pose or hidden-joint accuracy.',
                    'Temporal scores are image displacement secants, including camera motion, on one declared camera stream.',
                    'Pixel endpoint uncertainty propagates as (u0+u1)/dt; no claim about unmeasured shutter timing.',
                    'All policy-weighted targets need independent support; no missing-target renormalization.',
                    'Component scores do not themselves admit a release.'])


def evaluate_image_motion(capture, assets, manifest_path, *, case_dir, policy, policy_sha256, landmark_bindings=None):
    """Validate a supported-images package and score its eligible image landmarks.

    ``manifest_path`` is a package directory or its manifest.json. Policy uses
    IMAGE_POLICY_VERSION, binds the exact manifest file SHA-256, and explicitly
    declares target_weights, pixel scales, camera_streams and temporal_pairs.
    Pair endpoints are ``observation_id(view, landmark)``. References are loaded
    and verified independently of the agent capture, including case binding.
    """
    from .supported_images import load_supported_images
    path = Path(manifest_path)
    if path.is_dir():
        path = path/'manifest.json'
    manifest = load_supported_images(path, case_dir=case_dir)
    with path.open('rb') as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024*1024), b''):
            checksum.update(block)
        digest = checksum.hexdigest()
    return _image_scores(capture,assets,manifest,policy,policy_sha256,digest, landmark_bindings=landmark_bindings)
