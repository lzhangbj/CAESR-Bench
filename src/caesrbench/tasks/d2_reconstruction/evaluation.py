"""Known-frame joint geometry/appearance/motion evaluation, version one.

Private scoring support is authoritative. Fitted or provisional surfaces never
silently become exact references. CPU RGB is a *fixture* appearance metric and
cannot qualify real-image or Cycles appearance. All components remain visible;
missing positive-weight support prevents an overall score.
"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

from caesrbench.domains.animated_scene import evaluate_animation, interpolate, rotation
from caesrbench.tasks.d2_1_single_object_motion.geometry_pass import render

VERSION = 'd2-joint-reconstruction-v1'
FRAME_METRIC_VERSION = 'd2-joint-reconstruction-metrics-v2'
FRAME_POLICY_VERSION = 'anchor-world-centroid-v1'
DEFAULT_SCALES = dict(geometry_m=.03, position_m=.05, orientation_deg=10.,
                      joint_m=.03, rgb=.1, velocity_m_s=.2, angular_velocity_deg_s=90., interaction_m=.03)
SUPPORTED = {'synthetic_exact', 'reviewed_surface', 'reviewed_motion', 'reviewed_image'}
COMPONENTS = {'geometry', 'motion', 'appearance', 'temporal', 'interaction', 'context'}


class InvalidSubmissionError(ValueError):
    """A malformed submitted asset or animation, after trusted case preflight."""


class InvalidCaseError(ValueError):
    """Trusted case corruption/configuration error, never an agent accuracy zero."""


def validate_frame_policy(policy, contract):
    """A disclosed reference-independent anchor defines each rigid metric frame."""
    if policy is None:
        return
    required = {'version', 'anchors', 'anchor_outside_prediction', 'geometry', 'position', 'orientation'}
    if type(policy) is not dict or set(policy) != required:
        raise InvalidCaseError('Malformed rigid frame policy')
    expected = {'version': FRAME_POLICY_VERSION, 'anchor_outside_prediction': 'clamp_orientation_only',
                'geometry': 'centered-world-oriented-at-anchor', 'position': 'world-surface-centroid',
                'orientation': 'relative-world-rotation'}
    if any(policy[k] != v for k, v in expected.items()):
        raise InvalidCaseError('Unsupported rigid frame policy')
    rigid = [b for b in contract['targets'] if contract['reconstruction']['assets'][b['asset_id']]['mode'] == 'rigid']
    if len({b['asset_id'] for b in rigid}) != len(rigid):
        raise InvalidCaseError('Anchored rigid metrics require a distinct asset ID per target')
    if type(policy['anchors']) is not dict or set(policy['anchors']) != {b['target_id'] for b in rigid}:
        raise InvalidCaseError('Every rigid target requires exactly one disclosed anchor')
    for time in policy['anchors'].values():
        if type(time) not in (int, float) or not math.isfinite(time) or not contract['interval'][0] <= time <= contract['interval'][1]:
            raise InvalidCaseError('Anchor must be finite and inside the case interval')


def frame_cache(capture, assets, policy):
    if policy is None:
        return None
    from .rigid_frames import surface_centroid, anchor_quaternion
    return {b['target_id']: {'centroid_local': surface_centroid(assets[b['asset_id']]['scene']),
                             'anchor_quaternion': anchor_quaternion(b, policy['anchors'][b['target_id']])}
            for b in capture['bindings'] if b['target_id'] in policy['anchors']}


def anchored_geometry_metrics(predicted, reference, predicted_binding, reference_binding, anchor, **kwargs):
    """Centered geometry retains physical world orientation, with no fitted transform."""
    from .rigid_frames import anchor_geometry, anchor_quaternion
    if predicted_binding is None:
        return dict(available=True, score=0., reason='Rigid target has no motion binding for its anchor frame',
                    anchor_time=anchor, alignment='none', frame=FRAME_POLICY_VERSION)
    p = anchor_geometry(predicted['scene'], anchor_quaternion(predicted_binding, anchor))
    r = anchor_geometry(reference['scene'], anchor_quaternion(reference_binding, anchor))
    result = geometry_metrics(p, r, **kwargs)
    result.update(anchor_time=anchor, frame=FRAME_POLICY_VERSION,
                  interpretation='Shape and world orientation at the disclosed anchor; world placement scored separately')
    return result


def public_interaction_policy(policy):
    private_keys = {'reference_kind','reference_events','reference_max_penetration_m','reference_scan_samples','support_samples'}
    return {k:v for k,v in policy.items() if k not in private_keys}


def validate_interaction_policy(policy, contract):
    import itertools
    if policy.get('version') != 'd2-convex-contact-v1' or policy.get('geometry') != 'closed-convex':
        raise InvalidCaseError('Unsupported contact geometry policy')
    if policy.get('reference_kind') not in {'synthetic_exact','reviewed_motion'}:
        return
    ids = {b['target_id'] for b in contract['targets']}
    pairs = {tuple(sorted(p)) for p in policy['pairs']}
    if len(pairs) != len(policy['pairs']) or pairs != set(itertools.combinations(sorted(ids),2)):
        raise InvalidCaseError('Contact policy must cover every distinct unordered target pair')
    for key in ('scan_hz','max_surface_step_m','onset_distance_m','separation_reset_m','persistence_seconds','timing_scale_s','penetration_scale_m','support_scale_m'):
        value = policy[key]
        if type(value) not in (int,float) or not math.isfinite(value) or value <= 0:
            raise InvalidCaseError('Contact thresholds/resources must be finite positive numbers')
    if policy['separation_reset_m'] <= policy['onset_distance_m'] or type(policy['max_scan_samples']) is not int or not 1 <= policy['max_scan_samples'] <= 20000:
        raise InvalidCaseError('Invalid contact hysteresis or scan budget')
    maximum = policy['reference_max_penetration_m']
    if type(maximum) not in (int,float) or not math.isfinite(maximum) or maximum < 0:
        raise InvalidCaseError('Invalid reference penetration maximum')
    seen = set()
    lo,hi = contract['interval']
    for event in policy['reference_events']:
        pair = tuple(sorted(event['pair']))
        if pair not in pairs or pair in seen:
            raise InvalidCaseError('Contact references must contain one first onset per pair')
        seen.add(pair)
        if type(event['time']) not in (int,float) or not math.isfinite(event['time']) or not lo <= event['time'] <= hi:
            raise InvalidCaseError('Invalid reference contact event time')
        uncertainty = event.get('uncertainty',0)
        if type(uncertainty) not in (int,float) or not math.isfinite(uncertainty) or uncertainty < 0:
            raise InvalidCaseError('Invalid reference contact uncertainty')
    plane = policy.get('support_plane')
    if plane is None or len(plane) != 4 or not all(type(v) in (int,float) and math.isfinite(v) for v in plane) or not math.isclose(sum(v*v for v in plane[:3]),1.,abs_tol=1e-9):
        raise InvalidCaseError('Support reference plane requires a unit normal')
    for record in policy.get('support_samples',[]):
        if record['target_id'] not in ids or not lo <= record['time'] <= hi or not math.isfinite(record['reference_clearance_m']):
            raise InvalidCaseError('Invalid support-plane reference record')
        uncertainty = record.get('uncertainty_m',0)
        if type(uncertainty) not in (int,float) or not math.isfinite(uncertainty) or uncertainty < 0:
            raise InvalidCaseError('Invalid support-plane uncertainty')


def validate_scoring(scoring, contract):
    rendering_policy(scoring, contract)
    if scoring.get('version') != VERSION or scoring.get('task_id') != contract.get('task_id'):
        raise InvalidCaseError('Mismatched joint reconstruction scoring profile')
    weights = scoring.get('weights', {})
    if not weights or set(weights)-COMPONENTS or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in weights.values()) or not math.isclose(sum(weights.values()), 1., abs_tol=1e-9):
        raise InvalidCaseError('Component weights must be nonnegative and sum to one')
    if any(weights.get(key, 0) <= 0 for key in ('geometry', 'motion', 'appearance', 'temporal')):
        raise InvalidCaseError('Joint reconstruction requires positive geometry, motion, appearance and temporal weights')
    if scoring.get('context', {}).get('required') and weights.get('context', 0) <= 0:
        raise InvalidCaseError('Required surroundings reconstruction needs positive context weight')
    scales = {**DEFAULT_SCALES, **scoring.get('scales', {})}
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in scales.values()):
        raise InvalidCaseError('Metric scales must be positive finite numbers')
    for record in [*scoring.get('geometry', {}).values(), scoring.get('motion', {}), scoring.get('context', {}), *scoring.get('interactions', [])]:
        if record.get('reference_kind') not in SUPPORTED:
            continue
        for key, value in record.items():
            if 'uncertainty' in key and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                raise InvalidCaseError('Supported references require finite nonnegative uncertainty')
    target_weights = scoring.get('motion', {}).get('target_weights')
    if target_weights is not None:
        expected = {b['target_id'] for b in contract['targets']}
        if type(target_weights) is not dict or set(target_weights) != expected or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in target_weights.values()) or not math.isclose(sum(target_weights.values()), 1., abs_tol=1e-9):
            raise InvalidCaseError('Motion target weights require every target with positive finite weights summing to one')
    times = scoring.get('motion', {}).get('times', [])
    if scoring.get('motion', {}).get('reference_kind') in {'synthetic_exact', 'reviewed_motion'}:
        if len(times) < 2 or any(type(t) not in (int, float) or not math.isfinite(t) for t in times) or any(a >= b for a,b in zip(times,times[1:])):
            raise InvalidCaseError('Supported motion requires finite strictly ordered times')
        if times[0] < contract['interval'][0] or times[-1] > contract['interval'][1]:
            raise InvalidCaseError('Reference times outside scene interval')
    for view in scoring.get('views', []):
        if type(view.get('time')) not in (int, float) or not math.isfinite(view['time']) or not contract['interval'][0] <= view['time'] <= contract['interval'][1]:
            raise InvalidCaseError('Invalid reference view time')
        if view.get('split') not in {'novel_view', 'novel_time', 'novel_view_time'}:
            raise InvalidCaseError('Reference views require an explicit held-out split')
    for record in scoring.get('interactions', []):
        if record.get('reference_kind') in SUPPORTED:
            if type(record.get('reference_distance_m')) not in (int, float) or not math.isfinite(record['reference_distance_m']) or record['reference_distance_m'] < 0:
                raise InvalidCaseError('Invalid interaction distance reference')
    from .metric_policy import validate_geometry_policy
    validate_geometry_policy(scoring.get('geometry_metric'), contract)
    validate_frame_policy(scoring.get('rigid_frame_policy'), contract)
    if scoring.get('interaction_policy'):
        validate_interaction_policy(scoring['interaction_policy'], contract)
    return scales


def credit(error, scale, uncertainty=0.):
    """Half credit at one declared error scale beyond reference uncertainty."""
    if not math.isfinite(scale) or scale <= 0 or not math.isfinite(uncertainty) or uncertainty < 0:
        raise ValueError('Invalid scoring scale/uncertainty')
    value = max(0., float(error) - uncertainty) / scale
    return 0. if value > 32 else 2. ** (-value * value)


def unavailable(reason):
    return dict(available=False, score=None, reason=reason)


def triangles(scene):
    arrays = [np.asarray(m['vertices'], dtype=float)[np.asarray(m['triangles'], dtype=int)]
              for m in scene['meshes']]
    result = np.concatenate(arrays)
    if result.ndim != 3 or result.shape[1:] != (3, 3) or not np.isfinite(result).all():
        raise ValueError('Invalid triangle geometry')
    return result


def sample_surface(scene, count=256):
    """Deterministic area-weighted stratified samples, independent of vertex IDs."""
    tri = triangles(scene)
    area = np.linalg.norm(np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]), axis=1)
    if (area <= 0).any() or not np.isfinite(area.sum()) or area.sum() <= 0:
        raise ValueError('Degenerate reference surface')
    idx = np.searchsorted(np.cumsum(area)/area.sum(), (np.arange(count)+.5)/count)
    # A fixed low-discrepancy barycentric sequence avoids per-run RNG variation.
    u = np.sqrt(((np.arange(count)+.5)*.6180339887498949) % 1)
    v = ((np.arange(count)+.5)*.4142135623730951) % 1
    return ((1-u)[:, None]*tri[idx, 0] + (u*(1-v))[:, None]*tri[idx, 1]
            + (u*v)[:, None]*tri[idx, 2])


def surface_distances(points, scene):
    """Exact nearest-triangle distances for supplied query points, bounded memory.

    Surface sampling is approximate, but each distance is to the actual mesh,
    not a topology-dependent nearest vertex or another random point cloud.
    """
    tri = triangles(scene)
    result = []
    for p0 in range(0, len(points), 32):
        points_chunk = np.asarray(points[p0:p0+32], dtype=float)
        best = np.full(len(points_chunk), np.inf)
        for t0 in range(0, len(tri), 2048):
            a, b, c = np.moveaxis(tri[t0:t0+2048], 1, 0)
            ab, ac = b-a, c-a
            n = np.cross(ab, ac)
            n2 = np.sum(n*n, axis=1)
            if np.any(n2 <= 0):
                raise ValueError('Degenerate reference surface')
            pa = points_chunk[:, None, :] - a[None]
            height = np.sum(pa*n[None], axis=2)
            projection = pa - (height/n2)[:, :, None]*n[None]
            aa, bb, cc = (np.sum(ab*ab, axis=1), np.sum(ab*ac, axis=1),
                          np.sum(ac*ac, axis=1))
            ap, cp = np.sum(projection*ab[None], axis=2), np.sum(projection*ac[None], axis=2)
            determinant = aa*cc-bb*bb
            u, v = (cc*ap-bb*cp)/determinant, (aa*cp-bb*ap)/determinant
            inside = (u >= -1e-12) & (v >= -1e-12) & (u+v <= 1+1e-12)
            distance = np.where(inside, height*height/n2, np.inf)
            for start, end in ((a, b), (b, c), (c, a)):
                edge = end-start
                delta = points_chunk[:, None, :] - start[None]
                f = np.clip(np.sum(delta*edge[None], axis=2)/np.sum(edge*edge, axis=1), 0, 1)
                d = delta - f[:, :, None]*edge[None]
                distance = np.minimum(distance, np.sum(d*d, axis=2))
            best = np.minimum(best, distance.min(axis=1))
        result.extend(np.sqrt(np.maximum(best, 0)).tolist())
    return np.asarray(result)


def geometry_metrics(predicted, reference, *, scale=.03, uncertainty=0., samples=256, soft_scale=None):
    """No alignment/scaling: compare surfaces in the declared asset-local frame."""
    accuracy = surface_distances(sample_surface(predicted, samples), reference)
    completeness = surface_distances(sample_surface(reference, samples), predicted)
    pv, rv = triangles(predicted).reshape(-1, 3), triangles(reference).reshape(-1, 3)
    extent_error = np.abs(np.ptp(pv, axis=0)-np.ptp(rv, axis=0))
    error = float((accuracy.mean()+completeness.mean())/2)
    result = dict(available=True, score=credit(error, scale, uncertainty),
                symmetric_surface_m=error, accuracy_m=float(accuracy.mean()),
                completeness_m=float(completeness.mean()), p95_m=float(np.percentile(np.r_[accuracy, completeness], 95)),
                dimension_error_m=extent_error.tolist(), samples_per_direction=samples,
                alignment='none', method='area-stratified-samples-to-exact-triangles')
    if soft_scale is not None:
        from caesrbench.tasks.d1_common.metrics import geometry_bands
        bands = geometry_bands(soft_scale)
        precision = np.exp(-np.maximum(accuracy-uncertainty, 0)[:, None]/bands).mean(axis=0)
        recall = np.exp(-np.maximum(completeness-uncertainty, 0)[:, None]/bands).mean(axis=0)
        f = np.divide(2*precision*recall, precision+recall,
                      out=np.zeros_like(precision), where=(precision+recall) > 0)
        result.update(score=float(f.mean()), reference_scale_m=soft_scale,
                      bands_m=bands.tolist(), soft_precision=precision.tolist(),
                      soft_recall=recall.tolist(), soft_f=f.tolist(),
                      scoring='mean-soft-surface-f', uncertainty_m=uncertainty)
    return result


def _angle(a, b, symmetries=None):
    ra, rb = rotation(a), rotation(b)
    return min(math.degrees(math.acos(float(np.clip((np.trace(ra.T @ rb @ rotation(s))-1)/2, -1, 1))))
               for s in (symmetries or [[1, 0, 0, 0]]))


def pose_states(capture, assets, time, *, frames=None):
    """Evaluate only kinematics; identical joint transforms to trusted mesh playback."""
    targets = {}
    for binding in capture['bindings']:
        if not any(a <= time <= z for a, z in binding.get('active_intervals', [[binding['times'][0], binding['times'][-1]]])):
            continue
        p, q, joints = interpolate(binding, time)
        positions, posed = {}, []
        rig = assets[binding['asset_id']].get('rig')
        for joint in (rig['joints'] if rig else []):
            local = np.eye(4); kind = joint['kind']; value = joints.get(joint['name'])
            if kind == 'rotation':
                local[:3, :3] = rotation(value)
            elif kind == 'revolute':
                local[:3, :3] = rotation([math.cos(value/2), *[a*math.sin(value/2) for a in joint['axis']]])
            elif kind == 'prismatic':
                local[:3, 3] = np.asarray(joint['axis'])*value
            parent = joint['parent']
            posed.append((posed[parent] if parent >= 0 else np.eye(4)) @ np.asarray(joint['rest']) @ local)
            positions[joint['name']] = (rotation(q) @ posed[-1][:3, 3] + p).tolist()
        targets[binding['target_id']] = dict(translation=p, quaternion=q, joints=joints, joint_positions=positions)
        if frames and binding['target_id'] in frames:
            from .rigid_frames import matrix_quaternion, quaternion_matrix
            frame = frames[binding['target_id']]
            targets[binding['target_id']]['translation'] = (np.asarray(p) + rotation(q) @ frame['centroid_local']).tolist()
            targets[binding['target_id']]['quaternion'] = matrix_quaternion(quaternion_matrix(q) @ quaternion_matrix(frame['anchor_quaternion']).T)
    return targets


def target_mean(records, support):
    weights = support.get('target_weights')
    return float(sum(weights[tid]*record['score'] for tid,record in records.items()) if weights else np.mean([r['score'] for r in records.values()]))


def motion_metrics(predicted, reference, assets, reference_assets, contract, support, scales, *, frame_policy=None):
    if support.get('reference_kind') not in {'synthetic_exact', 'reviewed_motion'}:
        return unavailable('Motion reference is not independently supported'), unavailable('Temporal reference is not supported')
    times = np.asarray(support.get('times', []), dtype=float)
    if times.ndim != 1 or len(times) < 2 or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Supported motion requires at least two finite ordered reference times')
    if times[0] < reference['interval'][0] or times[-1] > reference['interval'][1]:
        raise ValueError('Motion support outside reference interval')
    pf, rf = frame_cache(predicted, assets, frame_policy), frame_cache(reference, reference_assets, frame_policy)
    ps = [pose_states(predicted, assets, float(t), frames=pf) for t in times]
    rs = [pose_states(reference, reference_assets, float(t), frames=rf) for t in times]
    per_target, temporal = {}, {}
    for binding in contract['targets']:
        tid = binding['target_id']
        credits, positions, angles, joints, presence = [], [], [], [], []
        velocities = []
        for i, (p, r) in enumerate(zip(ps, rs)):
            pp, rr = p.get(tid), r.get(tid)
            presence.append(int((pp is None) == (rr is None)))
            if pp is None or rr is None:
                credits.append(float(pp is None and rr is None))
                continue
            pe = float(np.linalg.norm(np.asarray(pp['translation'])-rr['translation']))
            positions.append(pe)
            terms = [credit(pe, scales['position_m'], support.get('position_uncertainty_m', 0))]
            if binding.get('observable_rotation', True):
                symmetries = binding.get('rotation_symmetries')
                if rf and tid in rf and symmetries:
                    from .rigid_frames import matrix_quaternion
                    anchor_rotation = rotation(rf[tid]['anchor_quaternion'])
                    symmetries = [matrix_quaternion(anchor_rotation @ rotation(s) @ anchor_rotation.T) for s in symmetries]
                angle = _angle(pp['quaternion'], rr['quaternion'], symmetries)
                angles.append(angle)
                terms.append(credit(angle, scales['orientation_deg'], support.get('orientation_uncertainty_deg', 0)))
            names = sorted(rr['joint_positions'])
            if names:
                errors = [np.linalg.norm(np.asarray(pp['joint_positions'][j])-rr['joint_positions'][j]) for j in names]
                joints.extend(map(float, errors))
                terms.append(float(np.mean([credit(e, scales['joint_m'], support.get('joint_uncertainty_m', 0)) for e in errors])))
            credits.append(float(np.mean(terms)))
        for i, dt in enumerate(np.diff(times)):
            if all(tid in state for state in (ps[i], ps[i+1], rs[i], rs[i+1])):
                pvelocity = (np.asarray(ps[i+1][tid]['translation'])-ps[i][tid]['translation'])/dt
                rvelocity = (np.asarray(rs[i+1][tid]['translation'])-rs[i][tid]['translation'])/dt
                errors = [float(np.linalg.norm(pvelocity-rvelocity))]
                for name in rs[i][tid]['joint_positions']:
                    pv = (np.asarray(ps[i+1][tid]['joint_positions'][name])-ps[i][tid]['joint_positions'][name])/dt
                    rv = (np.asarray(rs[i+1][tid]['joint_positions'][name])-rs[i][tid]['joint_positions'][name])/dt
                    errors.append(float(np.linalg.norm(pv-rv)))
                velocities.append((float(np.mean([credit(e, scales['velocity_m_s']) for e in errors])), float(dt)))
            else:
                # Supported absence also matters: extra/missing actors receive zero.
                correct = all((tid in ps[j]) == (tid in rs[j]) for j in (i, i+1))
                velocities.append((float(correct), float(dt)))
        per_target[tid] = dict(score=float(np.mean(credits)), position_m=float(np.mean(positions)) if positions else None,
                              orientation_deg=float(np.mean(angles)) if angles else None,
                              joint_m=float(np.mean(joints)) if joints else None, presence_accuracy=float(np.mean(presence)))
        temporal[tid] = dict(score=float(sum(s*w for s, w in velocities)/sum(w for _, w in velocities)))
    return (dict(available=True, score=target_mean(per_target, support), targets=per_target,
                 timestamps=times.tolist(), alignment='none', rigid_frame=FRAME_POLICY_VERSION if frame_policy else 'asset-local-root'),
            dict(available=True, score=target_mean(temporal, support), targets=temporal,
                 method='reference-time finite-difference surface-centroid and world-joint velocities' if frame_policy else 'reference-time finite-difference root and world-joint velocities',
                 rigid_frame=FRAME_POLICY_VERSION if frame_policy else 'asset-local-root',
                 limitation='Does not certify unsampled sub-interval motion or angular velocity'))


def continuous_temporal_metrics(predicted, reference, assets, reference_assets, contract, support, scales, *, frame_policy=None):
    """Integrate synthetic velocity error on both curves' knots and presence edges.

    Endpoint probes stay inside each interval to respect presence discontinuities.
    A 20 ms maximum step bounds articulation approximation. No smoothing or time
    alignment is applied. Redundant knots do not change interval denominators.
    """
    from scipy.spatial.transform import Rotation
    pf, rf = frame_cache(predicted, assets, frame_policy), frame_cache(reference, reference_assets, frame_policy)
    lo, hi = reference['interval']
    cuts = set(np.linspace(lo, hi, max(2, math.ceil((hi-lo)/.02)+1)))
    for capture in (predicted, reference):
        for binding in capture['bindings']:
            cuts.update(t for t in binding['times'] if lo < t < hi)
            cuts.update(t for span in binding.get('active_intervals', []) for t in span if lo < t < hi)
    cuts = sorted(cuts)
    accum = {b['target_id']:dict(credit=0., velocity_max_m_s=0., angular_velocity_max_deg_s=0.) for b in contract['targets']}
    for a, z in zip(cuts, cuts[1:]):
        dt = z-a
        epsilon = min(dt*1e-6, 1e-8)
        left, right = float(a+epsilon), float(z-epsilon)
        pl = pose_states(predicted, assets, left, frames=pf)
        pr = pose_states(predicted, assets, right, frames=pf)
        rl = pose_states(reference, reference_assets, left, frames=rf)
        rr = pose_states(reference, reference_assets, right, frames=rf)
        for binding in contract['targets']:
            tid = binding['target_id']; result = accum[tid]
            if not all(tid in state for state in (pl, pr, rl, rr)):
                same = all((tid in p) == (tid in r) for p, r in ((pl, rl), (pr, rr)))
                result['credit'] += dt*float(same)
                continue
            duration = right-left
            pv = (np.asarray(pr[tid]['translation'])-pl[tid]['translation'])/duration
            rv = (np.asarray(rr[tid]['translation'])-rl[tid]['translation'])/duration
            errors = [float(np.linalg.norm(pv-rv))]
            for name in rl[tid]['joint_positions']:
                pv = (np.asarray(pr[tid]['joint_positions'][name])-pl[tid]['joint_positions'][name])/duration
                rv = (np.asarray(rr[tid]['joint_positions'][name])-rl[tid]['joint_positions'][name])/duration
                errors.append(float(np.linalg.norm(pv-rv)))
            result['velocity_max_m_s'] = max(result['velocity_max_m_s'], max(errors))
            terms = [credit(e, scales['velocity_m_s']) for e in errors]
            if binding.get('observable_rotation', True):
                dp = rotation(pr[tid]['quaternion']) @ rotation(pl[tid]['quaternion']).T
                dr = rotation(rr[tid]['quaternion']) @ rotation(rl[tid]['quaternion']).T
                angular = float(np.linalg.norm(Rotation.from_matrix(dp).as_rotvec()-Rotation.from_matrix(dr).as_rotvec())/duration*180/math.pi)
                result['angular_velocity_max_deg_s'] = max(result['angular_velocity_max_deg_s'], angular)
                terms.append(credit(angular, scales['angular_velocity_deg_s']))
            result['credit'] += dt*float(np.mean(terms))
    for value in accum.values():
        value['score'] = value.pop('credit')/(hi-lo)
    return dict(available=True, score=target_mean(accum, support), targets=accum,
                method='duration-weighted surface-centroid/joint and angular velocities split at both curves knots' if frame_policy else 'duration-weighted root/joint and angular velocities split at both curves knots',
                rigid_frame=FRAME_POLICY_VERSION if frame_policy else 'asset-local-root',
                max_step_s=.02, interval=[lo, hi],
                limitation='Articulated velocity uses finite differences; unsigned interaction separation is scored separately')


def _private_file(root, relative):
    path = (root/relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Reference path escapes private directory')
    return path


def _mask(root, path, shape):
    data = np.asarray(Image.open(_private_file(root, path)).convert('L')) > 0
    if data.shape != shape:
        raise ValueError('Mask shape differs from RGB')
    return data


def _canonical_camera(camera):
    return {key:camera[key] for key in ('id','fx','fy','cx','cy','skew','distortion','world_from_camera')}


def camera_for_view(record, cameras):
    if record.get('camera'):
        return _canonical_camera(record['camera'])
    key = (record['camera_id'], float(record['time']))
    if key in cameras:
        return _canonical_camera(cameras[key])
    if record['camera_id'] in cameras:
        return _canonical_camera(cameras[record['camera_id']])
    raise InvalidCaseError('Held-out view lacks time-matched camera calibration')


def load_cameras(root):
    cameras, versions = {}, {}
    for path in (root/'public/cameras.json',root/'private/cameras.json'):
        if not path.exists():
            continue
        records = json.loads(path.read_text())
        if isinstance(records,dict):
            records = [dict(value,id=value.get('id',key)) if 'camera' not in value else value for key,value in records.items()]
        for record in records:
            raw = record.get('camera',record)
            camera = _canonical_camera(raw)
            versions.setdefault(camera['id'],[]).append(camera)
            time = record.get('time',raw.get('time'))
            if time is not None:
                cameras[(camera['id'],float(time))] = camera
    for camera_id, records in versions.items():
        if all(camera == records[0] for camera in records):
            cameras[camera_id] = records[0]
    return cameras


def rendering_policy(scoring, contract):
    """Require disclosed, matching CUDA policy before any candidate is inspected."""
    profile = scoring.get('renderer', contract.get('renderer'))
    if 'blender-cycles-v1' not in (profile, contract.get('renderer')):
        return None
    if contract.get('renderer') != 'blender-cycles-v1' or scoring.get('renderer') != 'blender-cycles-v1':
        raise InvalidCaseError('Public/private reconstruction renderer differs')
    public = contract.get('render_settings')
    private = scoring.get('render_settings')
    if type(public) is not dict or type(private) is not dict or public != private:
        raise InvalidCaseError('GPU render settings must be explicitly disclosed and match private scoring')
    from caesrbench.domains.reconstruction_render import validate_settings
    try:
        settings = validate_settings(public)
    except (ValueError, TypeError) as error:
        raise InvalidCaseError('Invalid trusted GPU render settings: '+str(error)) from error
    if settings.get('device') != 'CUDA':
        raise InvalidCaseError('GPU reconstruction judging requires CUDA; CPU fallback is forbidden')
    timeout = scoring.get('render_timeout_s', 1200)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 7200:
        raise InvalidCaseError('Invalid reconstruction render timeout')
    return settings


def blender_predictions(capture, assets, contract, scoring, private, cameras):
    """Shared CUDA RGB rendering, plus separate CPU geometric mask diagnostics.

    Render failures propagate as infrastructure errors; a GPU profile never
    falls back to the CPU fixture shader. Only trusted numeric scene jobs enter
    the shared renderer used by case preparation and agent previews.
    """
    from caesrbench.tasks.d2_common.evaluation import instance_masks
    from caesrbench.domains.reconstruction_render import render_states
    settings = rendering_policy(scoring, contract)
    jobs, diagnostics = [], []
    for index, record in enumerate(scoring['views']):
        if record.get('reference_kind') not in {'synthetic_exact', 'reviewed_image'}:
            continue
        with Image.open(_private_file(private, record['rgb'])) as source:
            width, height = source.size
        camera = camera_for_view(record, cameras)
        if camera.get('skew', 0) or any(camera.get('distortion', [0]*5)):
            raise InvalidCaseError('Reconstruction Blender scoring requires rectified zero-skew cameras')
        state = evaluate_animation(capture, assets, record['time'])
        masks, depth = instance_masks(state, assets, contract,
                                     {**camera, 'width': width, 'height': height}, return_depth=True)
        ids = np.full((height, width), -1, dtype=int)
        for target_index, tid in enumerate(sorted(state['targets'])):
            ids[masks[tid]] = target_index
        diagnostics.append((index, depth, ids))
        jobs.append(dict(state=state, context=contract.get('context'), camera=camera,
                         width=width, height=height))
    if not jobs:
        return {}
    images = render_states(jobs, settings=settings, blender=scoring.get('blender'),
                           timeout=scoring.get('render_timeout_s', 1200))
    if len(images) != len(jobs):
        raise RuntimeError('Trusted GPU renderer returned an incomplete image batch')
    results = {}
    for rgb, job, (index, depth, ids) in zip(images, jobs, diagnostics):
        if not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint8 or rgb.shape != (job['height'], job['width'], 3):
            raise RuntimeError('Trusted GPU renderer returned invalid RGB pixels')
        results[index] = (rgb, depth, ids)
    return results


def appearance_metrics(capture, assets, contract, scoring, private, scales, cameras):
    records = scoring.get('views', [])
    if not records:
        return unavailable('No supported held-out RGB views'), unavailable('No supported surrounding-scene views')
    profile = scoring.get('renderer', contract.get('renderer'))
    settings = rendering_policy(scoring, contract)
    if profile not in {'cpu-triangle-fixture-v1', 'blender-cycles-v1'}:
        return unavailable('Trusted matching RGB renderer not implemented for '+str(profile)), unavailable('Matching context renderer unavailable')
    supported_kinds = {'synthetic_exact'} if profile == 'cpu-triangle-fixture-v1' else {'synthetic_exact', 'reviewed_image'}
    if any(record.get('reference_kind') not in supported_kinds for record in records):
        return unavailable('Reference kind is unsupported by declared RGB renderer'), unavailable('Unsupported context reference kind')
    rendered = blender_predictions(capture, assets, contract, scoring, private, cameras) if profile == 'blender-cycles-v1' else None
    values, context_values, by_split = {}, [], {}
    rgb_values, silhouette_values = {}, {}
    for index, record in enumerate(records):
        rgb_path = _private_file(private, record['rgb'])
        if record.get('rgb_sha256') and hashlib.sha256(rgb_path.read_bytes()).hexdigest() != record['rgb_sha256']:
            raise ValueError('Private RGB reference checksum mismatch')
        truth = np.asarray(Image.open(rgb_path).convert('RGB'))
        height, width = truth.shape[:2]
        if profile == 'cpu-triangle-fixture-v1' and height != width:
            raise ValueError('CPU fixture rendering requires square images')
        camera = camera_for_view(record, cameras)
        state = evaluate_animation(capture, assets, record['time'])
        rgb, depth, ids = (rendered[index] if rendered is not None else render(state, camera, width, contract.get('context')))
        support = _mask(private, record['support'], (height, width)) if record.get('support') else np.ones((height, width), bool)
        difference = np.abs(rgb.astype(float)-truth.astype(float)).mean(axis=2)/255
        union = np.zeros((height, width), bool)
        ordered = sorted(state['targets'])
        target_records = {}
        for tid, path in record.get('target_masks', {}).items():
            truth_mask = _mask(private, path, (height, width)) & support
            union |= truth_mask
            if not truth_mask.any():
                continue
            pred_mask = (ids == ordered.index(tid)) & support if tid in ordered else np.zeros_like(support)
            mask_union = truth_mask | pred_mask
            error = float(difference[mask_union].mean())
            iou = float((truth_mask & pred_mask).sum()/mask_union.sum())
            score = .75*credit(error, scales['rgb'])+.25*iou
            target_records[tid] = dict(score=score, rgb_mae=error, silhouette_iou=iou)
            values.setdefault(tid, []).append(score)
            rgb_values.setdefault(tid, []).append(credit(error, scales['rgb']))
            silhouette_values.setdefault(tid, []).append(iou)
        split = record.get('split', 'unspecified')
        by_split.setdefault(split, []).append(dict(time=record['time'], camera_id=record.get('camera_id', camera.get('id')), targets=target_records))
        if scoring.get('context', {}).get('required'):
            if not record.get('context_mask'):
                continue
            context_mask = _mask(private, record['context_mask'], (height, width)) & support
            if context_mask.any():
                context_values.append(credit(float(difference[context_mask].mean()), scales['rgb']))
    split_summaries = {}
    for split, views in by_split.items():
        by_target = {}
        for view in views:
            for tid, result in view['targets'].items():
                by_target.setdefault(tid, []).append(result['score'])
        split_summaries[split] = dict(score=float(np.mean([np.mean(scores) for scores in by_target.values()])) if by_target else None,
                                     supported_targets=sorted(by_target), views=views)
    expected = {b['target_id'] for b in contract['targets']}
    missing = expected-set(values)
    visual = (unavailable('No visible supported appearance for targets: '+', '.join(sorted(missing))) if missing else
              dict(available=True, score=float(np.mean([np.mean(v) for v in values.values()])),
                   rgb_quality=float(np.mean([np.mean(v) for v in rgb_values.values()])),
                   silhouette_quality=float(np.mean([np.mean(v) for v in silhouette_values.values()])),
                   targets={k: float(np.mean(v)) for k, v in values.items()}, splits=split_summaries,
                   renderer=profile, method='target-balanced RGB MAE (75%) and silhouette IoU (25%)'))
    context = (dict(available=True, score=float(np.mean(context_values)), views=len(context_values)) if context_values
               else unavailable('No independently supported context masks'))
    visual.update(renderer=profile, render_settings=settings,
                  mask_renderer='cpu-triangle-geometry-diagnostic-v1' if settings else profile)
    context.update(renderer=profile, render_settings=settings)
    return visual, context


def surface_gap(first, second, samples=128):
    """Unsigned sampled surface separation; not a penetration/contact-force test."""
    a, b = {'meshes': first['meshes']}, {'meshes': second['meshes']}
    return float(min(surface_distances(sample_surface(a, samples), b).min(),
                     surface_distances(sample_surface(b, samples), a).min()))


CONTACT_DEFAULTS = dict(version='d2-convex-contact-v1', geometry='closed-convex',
                        scan_hz=240., max_surface_step_m=.001, max_scan_samples=20000,
                        onset_distance_m=.002, separation_reset_m=.004, persistence_seconds=.01,
                        timing_scale_s=.03, penetration_scale_m=.005, support_scale_m=.005)


def convex_contact_scan(capture, assets, policy):
    """Derive first persistent contacts and signed penetration from actual meshes.

    GJK/EPA on validated closed convex meshes computes signed separation. The
    scan includes every submitted knot and presence boundary, plus time/surface
    travel subdivisions. The resource cap is a disclosed submission constraint.
    """
    import fcl
    from caesrbench.domains.reconstruction_geometry import validate_closed_convex
    bindings = {b['target_id']:b for b in capture['bindings']}
    targets = sorted(bindings)
    models, objects, vertices, radii = {}, {}, {}, {}
    for tid,binding in bindings.items():
        asset = assets[binding['asset_id']]
        if asset.get('rig') is not None:
            raise ValueError('Convex contact policy applies to rigid targets only')
        hull = validate_closed_convex(asset['scene'])
        faces = np.column_stack([np.full(len(hull['triangles']),3),hull['triangles']]).astype(np.int32).ravel()
        models[tid] = fcl.Convex(hull['vertices'],len(hull['triangles']),faces)
        objects[tid] = fcl.CollisionObject(models[tid], fcl.Transform())
        vertices[tid] = hull['vertices']
        radii[tid] = float(np.linalg.norm(hull['vertices'],axis=1).max())
    # Omitted targets are scored as omissions, not invalid numeric captures.
    # Reference events/support retain their full inventory in the scorer below.
    pairs = [tuple(pair) for pair in policy['pairs'] if all(tid in bindings for tid in pair)]
    if not pairs:
        return dict(events=[], max_penetration_m=0., scan_samples=0,
                    method='GJK/EPA signed separation on validated actual convex meshes',
                    limitation='No represented target pairs; missing-target credit is zero')
    pair_indices = np.asarray([[targets.index(a),targets.index(b)] for a,b in pairs])
    states = {pair:dict(armed=False,start=None,recorded=False) for pair in pairs}
    knots = {float(t) for b in capture['bindings'] for t in b['times']}
    knots.update(float(t) for b in capture['bindings'] for span in b.get('active_intervals',[]) for t in span)
    knots.update(capture['interval'])
    knots = sorted(knots)
    def schedule():
        yield knots[0]
        for lo,hi in zip(knots,knots[1:]):
            travel = 0.
            for tid,binding in bindings.items():
                p,q,_ = interpolate(binding,lo); r,s,_ = interpolate(binding,hi)
                arc = 2*math.acos(min(1.,abs(float(np.dot(q,s)))))
                travel = max(travel,math.dist(p,r)+radii[tid]*arc)
            steps = max(1,math.ceil((hi-lo)*policy['scan_hz']),math.ceil(2*travel/policy['max_surface_step_m']))
            for i in range(1,steps+1):
                yield hi if i == steps else lo+(hi-lo)*(i/steps)
    events, penetration, count = [], 0., 0
    request = fcl.DistanceRequest(enable_signed_distance=True)
    for time in schedule():
        count += 1
        if count > policy['max_scan_samples']:
            raise ValueError('Submitted motion exceeds disclosed convex-contact scan budget')
        lower,upper,active = [],[],[]
        for tid in targets:
            binding = bindings[tid]
            p,q,_ = interpolate(binding,time); rot = rotation(q)
            points = vertices[tid]@rot.T+np.asarray(p)
            lower.append(points.min(axis=0)); upper.append(points.max(axis=0))
            objects[tid].setTransform(fcl.Transform(rot,np.asarray(p)))
            active.append(any(a<=time<=z for a,z in binding.get('active_intervals',[[binding['times'][0],binding['times'][-1]]])))
        lower,upper = np.asarray(lower),np.asarray(upper)
        a,b = pair_indices[:,0],pair_indices[:,1]
        gaps = np.maximum(lower[a]-upper[b],lower[b]-upper[a]).max(axis=1)
        for i,pair in enumerate(pairs):
            state = states[pair]
            if not active[a[i]] or not active[b[i]]:
                state.update(armed=False,start=None)
                continue
            distance = float(gaps[i])
            if distance <= policy['separation_reset_m']:
                result = fcl.DistanceResult()
                distance = float(fcl.distance(objects[pair[0]],objects[pair[1]],request,result))
                if not math.isfinite(distance):
                    raise ValueError('Nonfinite trusted convex contact distance')
            penetration = max(penetration,max(0.,-distance))
            if distance > policy['separation_reset_m']:
                state.update(armed=True,start=None)
            elif distance <= policy['onset_distance_m'] and state['armed']:
                if state['start'] is None:
                    state['start'] = time
                if time-state['start']+1e-10 >= policy['persistence_seconds'] and not state['recorded']:
                    events.append(dict(pair=list(pair),time=state['start'],uncertainty=1/policy['scan_hz']))
                    state['recorded'] = True
            elif not state['recorded']:
                state['start'] = None
    return dict(events=events,max_penetration_m=penetration,scan_samples=count,
                method='GJK/EPA signed separation on validated actual convex meshes',
                limitation='Adaptive finite scan, not a continuous collision proof')


def build_interaction_policy(capture, assets, *, support_plane=(0.,0.,1.,0.)):
    """Maintainer-only synthetic reference builder; never imported by agent SDK."""
    import itertools
    policy = dict(CONTACT_DEFAULTS, reference_kind='synthetic_exact',
                  pairs=[list(p) for p in itertools.combinations(sorted(b['target_id'] for b in capture['bindings']),2)],
                  support_plane=list(support_plane))
    reference = convex_contact_scan(capture, assets, policy)
    policy.update(reference_events=reference['events'],reference_max_penetration_m=reference['max_penetration_m'],
                  reference_scan_samples=reference['scan_samples'])
    samples = []
    for time in capture['interval']:
        state = evaluate_animation(capture,assets,time)['targets']
        for tid,target in state.items():
            clearance = float((np.asarray(target['vertices'])@np.asarray(support_plane[:3])+support_plane[3]).min())
            if abs(clearance) <= .005:
                samples.append(dict(target_id=tid,time=time,reference_clearance_m=clearance,uncertainty_m=.001))
    policy['support_samples'] = samples
    return policy


def contact_policy_metrics(capture, assets, policy):
    if policy.get('reference_kind') not in {'synthetic_exact','reviewed_motion'}:
        return unavailable('Contact timing/penetration references are not independently supported')
    try:
        scan = convex_contact_scan(capture,assets,policy)
    except ValueError as error:
        raise InvalidSubmissionError(str(error)) from error
    reference = {tuple(sorted(e['pair'])):e for e in policy['reference_events']}
    predicted = {tuple(sorted(e['pair'])):e for e in scan['events']}
    matches = []
    for pair,event in reference.items():
        if pair in predicted:
            error = abs(predicted[pair]['time']-event['time'])
            matches.append(dict(pair=list(pair),error_s=error,credit=credit(error,policy['timing_scale_s'],event.get('uncertainty',0))))
    total = sum(m['credit'] for m in matches)
    timing = 2*total/(len(predicted)+len(reference)) if predicted or reference else 1.
    excess = max(0.,scan['max_penetration_m']-policy['reference_max_penetration_m'])
    expected_targets = {tid for pair in policy['pairs'] for tid in pair}
    represented_targets = {binding['target_id'] for binding in capture['bindings']}
    coverage = len(expected_targets & represented_targets)/len(expected_targets) if expected_targets else 1.
    # An omitted collider supplies no evidence of correct nonpenetration.
    penetration = coverage*credit(excess,policy['penetration_scale_m'])
    if not reference and not predicted:
        timing *= coverage
    support = []
    for record in policy.get('support_samples',[]):
        target = evaluate_animation(capture,assets,record['time'])['targets'].get(record['target_id'])
        if target is None:
            support.append(dict(score=0.,target_id=record['target_id'],time=record['time']))
            continue
        plane = policy['support_plane']
        clearance = float((np.asarray(target['vertices'])@np.asarray(plane[:3])+plane[3]).min())
        error = abs(clearance-record['reference_clearance_m'])
        support.append(dict(score=credit(error,policy['support_scale_m'],record.get('uncertainty_m',0)),
                            clearance_m=clearance,error_m=error,target_id=record['target_id'],time=record['time']))
    support_score = float(np.mean([r['score'] for r in support])) if support else None
    terms = [timing,penetration]+([support_score] if support_score is not None else [])
    return dict(available=True,score=float(np.mean(terms)),timing_soft_f1=timing,
                timing_matches=matches,missing_events=len(reference)-len(matches),extra_events=len(predicted)-len(matches),
                predicted_events=scan['events'],max_penetration_m=scan['max_penetration_m'],
                excess_penetration_m=excess,penetration_score=penetration,support_score=support_score,
                represented_target_fraction=coverage, missing_targets=sorted(expected_targets-represented_targets),
                support_samples=support,scan_samples=scan['scan_samples'],method=scan['method'],limitation=scan['limitation'])


def interaction_metrics(capture, assets, scoring, scales):
    records = scoring.get('interactions', [])
    policy = scoring.get('interaction_policy')
    contacts = contact_policy_metrics(capture,assets,policy) if policy else None
    if not records:
        return contacts or unavailable('No supported interaction records')
    results = []
    for record in records:
        if record.get('reference_kind') not in {'synthetic_exact', 'reviewed_motion', 'reviewed_surface'}:
            return unavailable('Interaction reference is not independently supported')
        state = evaluate_animation(capture, assets, record['time'])['targets']
        first, second = record['targets']
        if first not in state or second not in state:
            results.append(dict(score=0., distance_m=None))
            continue
        distance = surface_gap(state[first], state[second])
        error = abs(distance-record['reference_distance_m'])
        results.append(dict(score=credit(error, scales['interaction_m'], record.get('uncertainty_m', 0)), distance_m=distance, error_m=error))
    separation_score = float(np.mean([r['score'] for r in results]))
    if contacts is not None:
        if not contacts['available']:
            return contacts
        return dict(available=True, score=.25*separation_score+.75*contacts['score'], separation_score=separation_score, records=results, contacts=contacts,
                    method='25% event-time surface separation; 75% mean timing, penetration and support')
    return dict(available=True, score=separation_score, records=results,
                method='sampled unsigned surface separation', limitation='No signed penetration or force inference')


def world_surface_diagnostics(capture, assets, reference, reference_assets, contract, scoring):
    """Posed-surface diagnostics expose shape/pose tradeoffs without fitted alignment."""
    support = scoring.get('motion', {})
    if not reference or support.get('reference_kind') not in {'synthetic_exact', 'reviewed_motion'}:
        return unavailable('World surfaces require supported geometry and motion')
    times = support['times']
    selected = [times[0], times[len(times)//2], times[-1]]
    records = {}
    for time in selected:
        pred = evaluate_animation(capture, assets, time)['targets']
        truth = evaluate_animation(reference, reference_assets, time)['targets']
        for binding in contract['targets']:
            tid, aid = binding['target_id'], binding['asset_id']
            if scoring.get('geometry', {}).get(aid, {}).get('reference_kind') not in {'synthetic_exact', 'reviewed_surface'}:
                continue
            if tid in truth:
                metric = (geometry_metrics({'meshes':pred[tid]['meshes']}, {'meshes':truth[tid]['meshes']}, samples=64)
                          if tid in pred else unavailable('Target missing at supported time'))
                records.setdefault(tid, []).append(dict(time=time, **metric))
    return dict(available=bool(records), targets=records, timestamps=selected, alignment='none',
                interpretation='World surfaces cross-check the separately reported geometry and motion components without fitted alignment')


def _evaluate(submission, case_dir):
    """Evaluate numeric submission. Invalid submissions raise ValueError.

    Unqualified *cases* are reported rather than conflated with invalid agent
    submissions. Engineering scores remain available for complete supported cases.
    """
    from caesrbench.domains.reconstruction_capture import materialize_reconstruction, validate_policy, _motion_contract
    root = Path(case_dir)
    read = lambda path: json.loads(path.read_text())
    private = root/'private'
    templates = read(root/'public/assets.json')
    contract = read(root/'public/scene_contract.json')
    scoring = read(private/'scoring.json')
    from .supported_policy import SUPPORTED_VERSIONS
    if scoring.get('version') in SUPPORTED_VERSIONS:
        from .supported_evaluation import evaluate_supported
        return evaluate_supported(submission, case_dir)
    scales = validate_scoring(scoring, contract)
    disclosure_path = root/'public/scoring_policy.json'
    frame_policy = scoring.get('rigid_frame_policy')
    geometry_policy = scoring.get('geometry_metric')
    if (scoring.get('motion', {}).get('target_weights') is not None or frame_policy is not None or geometry_policy is not None) and not disclosure_path.exists():
        raise InvalidCaseError('Custom motion weights and geometry/frame policies must be publicly disclosed')
    if disclosure_path.exists():
        disclosure = read(disclosure_path)
        if scoring.get('renderer') == 'blender-cycles-v1' and (
                disclosure.get('renderer') != scoring['renderer'] or
                disclosure.get('render_settings') != scoring['render_settings']):
            raise InvalidCaseError('Public scoring policy differs from trusted GPU renderer/settings')
        if (disclosure.get('version') != VERSION or disclosure.get('weights') != scoring.get('weights') or disclosure.get('scales') != scoring.get('scales') or disclosure.get('motion', {}).get('target_weights') != scoring.get('motion', {}).get('target_weights')):
            raise InvalidCaseError('Public/private scoring policy differs')
        if scoring.get('interaction_policy') and disclosure.get('interaction_policy') != public_interaction_policy(scoring['interaction_policy']):
            raise InvalidCaseError('Public/private contact policy differs')
        if disclosure.get('geometry_metric') != geometry_policy:
            raise InvalidCaseError('Public/private geometry metric policy differs')
        if disclosure.get('rigid_frame_policy') != frame_policy:
            raise InvalidCaseError('Public/private rigid frame policy differs')
    elif scoring.get('interaction_policy'):
        raise InvalidCaseError('Contact detection policy must be publicly disclosed')
    try:
        validate_policy(contract, templates)
    except (ValueError, KeyError, TypeError) as error:
        raise InvalidCaseError('Invalid public reconstruction policy: '+str(error)) from error
    reference_assets = read(private/'reference_assets.json') if (private/'reference_assets.json').exists() else {}
    reference = read(private/'reference_capture.json') if (private/'reference_capture.json').exists() else None
    from caesrbench.domains.animation_capture import validate_assets, validate_capture
    supported_geometry = any(v.get('reference_kind') in {'synthetic_exact', 'reviewed_surface'} for v in scoring.get('geometry', {}).values())
    supported_motion = scoring.get('motion', {}).get('reference_kind') in {'synthetic_exact', 'reviewed_motion'}
    # A reviewed root-pose band is not automatically a band for anchor-oriented
    # surfaces, world centroids or relative rotations involving two poses.
    # Keep real rigid-frame scores unavailable until those propagated bounds
    # have a reviewed representation and consumer; zero/missing bands are not
    # evidence of an exact anchor. Synthetic references have exact frames.
    pending_frame_uncertainty = bool(frame_policy and frame_policy['anchors'] and
                                     scoring.get('motion', {}).get('reference_kind') == 'reviewed_motion')
    if frame_policy is not None:
        observations = read(root/'public/observations.json')
        observed_times = {o['time'] for o in observations}
        if any(anchor not in observed_times for anchor in frame_policy['anchors'].values()):
            raise InvalidCaseError('Rigid anchors must be actual publicly supplied exposure times')
        from .metric_policy import rigid_frame_policy
        identity_path = root/'public/target_identities.json'
        identities = read(identity_path) if identity_path.exists() else None
        if frame_policy != rigid_frame_policy(contract, observations, identities):
            raise InvalidCaseError('Rigid frame policy differs from the public identity-exposure selection rule')
    try:
        if supported_geometry or supported_motion:
            validate_assets(reference_assets)
        if geometry_policy is not None:
            from .metric_policy import soft_geometry_policy
            if geometry_policy != soft_geometry_policy(reference_assets):
                raise ValueError('Geometry metric calibration differs from frozen references')
        if scoring.get('interaction_policy', {}).get('reference_kind') in {'synthetic_exact','reviewed_motion'}:
            from caesrbench.domains.reconstruction_geometry import validate_closed_convex
            for asset in reference_assets.values():
                validate_closed_convex(asset['scene'])
        if supported_motion:
            if reference is None:
                raise ValueError('Supported motion declared without private reference capture')
            validate_capture(reference, _motion_contract(contract), reference_assets)
            for time in scoring['motion']['times']:
                evaluate_animation(reference, reference_assets, time)
            if frame_policy:
                reference_bindings = {b['target_id']: b for b in reference['bindings']}
                for tid, anchor in frame_policy['anchors'].items():
                    b = reference_bindings.get(tid)
                    if b is None or not any(a <= anchor <= z for a, z in b.get('active_intervals', [[b['times'][0], b['times'][-1]]])):
                        raise ValueError('Public anchor lacks supported reference presence')
                    if scoring['motion']['reference_kind'] == 'reviewed_motion' and anchor not in scoring['motion']['times']:
                        raise ValueError('Real rigid anchor needs an independently reviewed pose sample')
    except (ValueError, KeyError, TypeError) as error:
        raise InvalidCaseError('Invalid private reconstruction reference: '+str(error)) from error
    cameras = load_cameras(root)
    for record in scoring.get('views', []):
        if record.get('reference_kind') not in {'synthetic_exact', 'reviewed_image'}:
            continue
        image_path = _private_file(private, record['rgb'])
        if record.get('rgb_sha256') and hashlib.sha256(image_path.read_bytes()).hexdigest() != record['rgb_sha256']:
            raise InvalidCaseError('Private RGB reference checksum mismatch')
        with Image.open(image_path) as image:
            shape = (image.height, image.width)
            image.verify()
        from caesrbench.domains.mesh_scene import validate_camera
        validate_camera(camera_for_view(record,cameras),width=shape[1],height=shape[0])
        for path in list(record.get('target_masks', {}).values()) + [record[k] for k in ('support', 'context_mask') if record.get(k)]:
            _mask(private, path, shape)
    context_support = scoring.get('context', {})
    if context_support.get('required') and context_support.get('reference_kind') in {'synthetic_exact', 'reviewed_surface'}:
        from caesrbench.domains.mesh_scene import validate_capture as validate_mesh
        context_path = _private_file(private, context_support.get('reference_file', 'reference_context.json'))
        validate_mesh(read(context_path), [])
    try:
        assets, capture, scene_contract = materialize_reconstruction(submission, contract, templates)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
        raise InvalidSubmissionError('Invalid reconstruction submission: '+str(error)) from error
    geometry, missing = {}, []
    expected = {t['asset_id'] for t in contract['targets']}
    asset_targets = {t['asset_id']: t['target_id'] for t in contract['targets']}
    predicted_bindings = {b['target_id']: b for b in capture['bindings']}
    reference_bindings = {b['target_id']: b for b in reference['bindings']} if reference else {}
    for aid in sorted(expected):
        support = scoring.get('geometry', {}).get(aid, {})
        if aid not in reference_assets or support.get('reference_kind') not in {'synthetic_exact', 'reviewed_surface'}:
            missing.append(aid)
            continue
        tid = asset_targets[aid]
        geometry_options = (dict(soft_scale=geometry_policy['reference_scales_m'][aid],
                                 samples=geometry_policy['samples_per_direction'])
                            if geometry_policy is not None else {})
        if frame_policy and tid in frame_policy['anchors']:
            if not supported_motion or pending_frame_uncertainty:
                missing.append(aid + (': reviewed anchor-frame uncertainty propagation pending' if pending_frame_uncertainty else ': supported anchor pose'))
                continue
            geometry[aid] = anchored_geometry_metrics(assets[aid], reference_assets[aid],
                predicted_bindings.get(tid), reference_bindings[tid], frame_policy['anchors'][tid],
                scale=scales['geometry_m'], uncertainty=support.get('uncertainty_m', 0), **geometry_options)
        else:
            geometry[aid] = geometry_metrics(assets[aid]['scene'], reference_assets[aid]['scene'],
                                             scale=scales['geometry_m'], uncertainty=support.get('uncertainty_m', 0), **geometry_options)
    geom = (unavailable('Missing independently supported target surfaces: '+', '.join(missing)) if missing else
            dict(available=True, score=float(np.mean([g['score'] for g in geometry.values()])), assets=geometry))
    geom['supported_assets'] = geometry
    if pending_frame_uncertainty:
        motion = unavailable('Reviewed rigid anchor-frame uncertainty propagation pending')
        temporal = unavailable('Reviewed rigid centroid uncertainty propagation pending')
    else:
        motion, temporal = (motion_metrics(capture, reference, assets, reference_assets, scene_contract, scoring.get('motion', {}), scales, frame_policy=frame_policy)
                            if reference else (unavailable('No reference motion capture'), unavailable('No reference motion capture')))
    if reference and scoring.get('motion', {}).get('reference_kind') == 'synthetic_exact' and temporal['available']:
        temporal = continuous_temporal_metrics(capture, reference, assets, reference_assets, scene_contract, scoring['motion'], scales, frame_policy=frame_policy)
    visual, context_visual = appearance_metrics(capture, assets, scene_contract, scoring, private, scales, cameras)
    context_policy = scoring.get('context', {})
    context = unavailable('Surroundings supplied; no reconstruction credit')
    if context_policy.get('required'):
        path = _private_file(private, context_policy.get('reference_file', 'reference_context.json'))
        if path.exists() and context_policy.get('reference_kind') in {'synthetic_exact', 'reviewed_surface'} and scene_contract.get('context'):
            context_geometry = geometry_metrics(scene_contract['context'], read(path), scale=scales['geometry_m'], uncertainty=context_policy.get('uncertainty_m', 0))
            if context_visual['available']:
                context = dict(available=True, score=(context_geometry['score']+context_visual['score'])/2,
                               geometry=context_geometry, appearance=context_visual)
            else:
                context = unavailable('Surroundings appearance unsupported')
                context['geometry'] = context_geometry
        else:
            context = unavailable('Surroundings geometry lacks independently supported reference or submission')
    components = dict(geometry=geom, motion=motion, appearance=visual, temporal=temporal,
                      interaction=interaction_metrics(capture, assets, scoring, scales), context=context)
    weights = scoring.get('weights', {})
    if not weights or set(weights)-COMPONENTS or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in weights.values()) or not math.isclose(sum(weights.values()), 1., abs_tol=1e-9):
        raise ValueError('Component weights must be nonnegative and sum to one')
    missing_components = [key for key, weight in weights.items() if weight > 0 and not components[key]['available']]
    overall = None if missing_components else 100*sum(weights[k]*v['score'] for k, v in components.items() if weights.get(k, 0) > 0)
    qualification = scoring.get('qualification', {})
    reasons = list(qualification.get('reasons', []))
    reasons.extend('Missing reference support: '+key for key in missing_components)
    if scoring.get('renderer', contract.get('renderer')) == 'cpu-triangle-fixture-v1':
        reasons.append('CPU fixture appearance is not a qualified release renderer')
    if frame_policy is None and any(rule.get('mode') == 'rigid' and not rule.get('preserve_topology') for rule in contract['reconstruction']['assets'].values()) and not contract.get('canonical_axes_independently_verified', False):
        reasons.append('Free rigid geometry still needs independently established canonical axes; local shape/root rotation can compensate in world space')
    if contract.get('qualified') is not True:
        reasons.append('Public case contract has not passed release qualification')
    qualified = qualification.get('qualified') is True and not reasons
    from .metric_policy import joint_metric_version
    return dict(version=VERSION, metric_version=joint_metric_version(scoring),
                geometry_metric=geometry_policy,
                rigid_frame_policy=frame_policy, task_id=contract['task_id'], overall_score=overall,
                components=components, weights=weights, scales=scales, qualified=qualified,
                qualification='qualified' if qualified else 'unqualified', qualification_reasons=reasons,
                missing_components=missing_components, score_status='engineering' if overall is not None and not qualified else ('qualified' if qualified else 'unavailable'),
                world_surface_diagnostics=world_surface_diagnostics(capture, assets, reference, reference_assets, scene_contract, scoring),
                alignment='none', official_run_qualified=False)


def evaluate(submission, case_dir):
    """Distinguish corrupt trusted cases from malformed agent submissions."""
    from caesrbench.domains.animated_scene import InvalidAnimationError
    try:
        from caesrbench.tasks.c1_scoring_adapters import apply_d2
        return apply_d2(_evaluate(submission, case_dir), case_dir)
    except (InvalidSubmissionError, InvalidCaseError):
        raise
    except InvalidAnimationError as error:
        raise InvalidSubmissionError('Submitted animation produces invalid geometry: '+str(error)) from error
    except (ValueError, KeyError, TypeError, IndexError, OSError) as error:
        raise InvalidCaseError('Invalid trusted reconstruction case: '+str(error)) from error
