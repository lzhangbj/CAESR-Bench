"""Audited real-data interchange. Never mount this preparation module in a builder.

A manifest is a maintainer-authored selection, not a native dataset directory.
Only canonical meshes, declared calibration and re-encoded selected pixels cross
its public boundary. Source provenance and all references remain private.
"""
from pathlib import Path
import hashlib
import json
import math
import re
import shutil
import tempfile

import numpy as np

VERSION = 'd2-real-case-v1'
SOURCES = {'D2.3': 'ARCTIC', 'D2.4': 'Harmony4D', 'D2.5': 'Waymo Perception'}


def read_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def write_json(path, value, *, compact=False):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, allow_nan=False, sort_keys=True, indent=None if compact else 2, separators=(',', ':') if compact else None) + '\n')


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', value):
        raise ValueError('Unsafe or missing opaque identifier')
    return value


def source_path(root, name):
    path = Path(name)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Source path must be relative and contained')
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
        raise ValueError('Source file missing or outside root: ' + name)
    return resolved


def finite(value, shape=None):
    array = np.asarray(value, dtype=float)
    if not np.isfinite(array).all() or (shape is not None and array.shape != shape):
        raise ValueError('Nonfinite or incorrectly shaped reference')
    return array


def rigid(matrix):
    value = finite(matrix, (4, 4))
    if not np.allclose(value[3], [0, 0, 0, 1]) or not np.allclose(value[:3,:3].T @ value[:3,:3], np.eye(3), atol=1e-6) or np.linalg.det(value[:3,:3]) < .999999:
        raise ValueError('Expected proper rigid metric transform')
    return value


def validate_manifest(data, *, qualified=False):
    if data.get('version') != VERSION or data.get('task_id') not in SOURCES:
        raise ValueError('Unknown real-case version/task')
    task = data['task_id']
    from caesrbench.domains.animation_capture import validate_assets
    validate_assets(data['assets'])
    provenance = data['provenance']
    if provenance.get('dataset') != SOURCES[task]:
        raise ValueError('Wrong dataset for task')
    for key in ('release', 'access', 'source_hashes', 'conversion', 'split_group'):
        if not provenance.get(key):
            raise ValueError('Missing private provenance: ' + key)
    start, end = finite(data['contract']['interval'], (2,))
    if start != 0 or end <= start:
        raise ValueError('Interval must be [0,T]')
    targets = data['contract']['targets']
    ids = [identifier(t['target_id']) for t in targets]
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate targets')
    roles = [t['role'] for t in targets]
    expected = {'D2.3': ['left_hand', 'right_hand', 'object'], 'D2.4': ['person', 'person']}
    if task in expected and sorted(roles) != sorted(expected[task]):
        raise ValueError('Wrong target roles')
    if task == 'D2.5' and (not 3 <= len(ids) <= 6 or set(roles) != {'vehicle'}):
        raise ValueError('D2.5 requires 3–6 rigid vehicles')
    observations = data['observations']
    times = [float(o['time']) for o in observations]
    if not times or min(times) != start or max(times) != end or not all(math.isfinite(t) and start <= t <= end for t in times):
        raise ValueError('Public evidence must bracket the interval')
    cameras = data['cameras']
    for camera_id, camera in cameras.items():
        identifier(camera_id)
        allowed = {'fx','fy','cx','cy','skew','distortion','world_from_camera','width','height','time','stream_id'}
        if set(camera) - allowed:
            raise ValueError('Camera contains undeclared/target-dependent fields')
        rigid(camera['world_from_camera'])
        if any(type(camera[k]) is not int for k in ('width','height')):
            raise ValueError('Camera dimensions must be integer pixels')
        if 'stream_id' in camera:identifier(camera['stream_id'])
        if min(camera['fx'],camera['fy'],camera['width'],camera['height']) <= 0:
            raise ValueError('Invalid camera dimensions/focal length')
        finite([camera['fx'],camera['fy'],camera['cx'],camera['cy'],camera.get('skew',0)])
        finite(camera.get('distortion',[0]*5),(5,))
    for o in observations:
        if o['path'] not in provenance['source_hashes']:
            raise ValueError('Every selected source image requires an integrity hash')
        if set(o) != {'path','camera_id','time'} or o['camera_id'] not in cameras:
            raise ValueError('Observation schema mismatch')
    if any(t['asset_id'] not in data['assets'] for t in targets):
        raise ValueError('Missing target asset')
    references = data['references']
    if set(references['targets']) != set(ids):
        raise ValueError('Reference target inventory mismatch')
    for tid, ref in references['targets'].items():
        role=next(t['role'] for t in targets if t['target_id']==tid)
        if role in ('left_hand','right_hand','person') and (not {'joints','joint_support'} <= set(ref) or not ('joint_regressor' in ref or 'joint_map' in ref)):
            raise ValueError('Articulated targets require mesh-grounded joint references')
        if role in ('object','vehicle') and 'quaternions' not in ref:
            raise ValueError('Rigid pose references require orientation')
        if role=='object' and 'hinge' not in ref:
            raise ValueError('ARCTIC object requires articulated hinge reference')
        sample_times = finite(ref['times'])
        if sample_times.ndim != 1 or not len(sample_times) or np.any(np.diff(sample_times)<=0) or sample_times[0]<start or sample_times[-1]>end:
            raise ValueError('Invalid reference times')
        finite(ref['translations'], (len(sample_times),3))
        support = np.asarray(ref['support'])
        if support.dtype != bool or support.shape != sample_times.shape or not support.any():
            raise ValueError('Empty or invalid required position support')
        if 'quaternions' in ref:
            q = finite(ref['quaternions'],(len(sample_times),4))
            os=np.asarray(ref.get('orientation_support',ref['support']))
            if os.dtype!=bool or os.shape!=sample_times.shape or not os.any():
                raise ValueError('Empty or invalid orientation support')
            if not np.allclose(np.linalg.norm(q,axis=1),1,atol=1e-5):
                raise ValueError('Reference quaternion is not unit')
        if 'joints' in ref:
            if 'joint_map' in ref:
                target=next(t for t in targets if t['target_id']==tid);asset=data['assets'][target['asset_id']]
                names={j['name'] for j in (asset.get('rig') or {}).get('joints',[])}
                vertices=sum(len(m['vertices']) for m in asset['scene']['meshes'])
                for mapping in ref['joint_map']:
                    if set(mapping)=={'joint'} and mapping['joint'] in names:continue
                    if set(mapping)=={'vertex'} and type(mapping['vertex']) is int and 0<=mapping['vertex']<vertices:continue
                    raise ValueError('Invalid trusted joint/vertex mapping')
            joints=finite(ref['joints'])
            if 'joint_map' in ref and len(ref['joint_map'])!=joints.shape[1]:raise ValueError('Joint mapping/reference count mismatch')
            js=np.asarray(ref['joint_support'])
            if joints.ndim!=3 or joints.shape[0]!=len(sample_times) or joints.shape[2]!=3 or js.dtype!=bool or js.shape!=joints.shape[:2] or not js.any():
                raise ValueError('Empty or invalid joint support')
    hidden_times=set(references.get('withheld_times',[]))
    if any(type(t) not in (int,float) or not math.isfinite(t) or not start<=t<=end for t in hidden_times):
        raise ValueError('Invalid withheld timestamp')
    if hidden_times & set(times):
        raise ValueError('Withheld time leaks through a public camera stream')
    if task == 'D2.5':
        preparation = set(provenance.get('asset_evidence_ids', []))
        scoring = set(provenance.get('scoring_evidence_ids', []))
        if not preparation or not scoring or preparation & scoring:
            raise ValueError('Vehicle asset and scoring evidence must be independently identified and disjoint')
    if 'context' in data['contract']:
        from caesrbench.domains.mesh_scene import validate_capture
        validate_capture(data['contract']['context'],[])
    for event in references.get('events',[]):
        et=finite(event['times'])
        if event.get('kind')!='plane_crossing' or et.ndim!=1 or len(et)<2 or np.any(np.diff(et)<=0) or et[0]<start or et[-1]>end:
            raise ValueError('Invalid event schedule')
        if not set(event['reference_windows'])<=set(ids):raise ValueError('Unknown event target')
        for window in event['reference_windows'].values():
            lo,hi=finite(window,(2,))
            if not start<=lo<=hi<=end:raise ValueError('Invalid event uncertainty window')
        if not math.isfinite(event['tolerance_seconds']) or event['tolerance_seconds']<0:raise ValueError('Invalid event tolerance')
    validate_views(data)
    if qualified:
        validate_evidence_profile(data)
        for target in targets:
            rig=data['assets'][target['asset_id']].get('rig')
            if target['role'] in ('left_hand','right_hand','person') and (not rig or rig['backend']!='pose-corrective-lbs-v1'):
                raise ValueError('Real articulated body requires pose-corrective model backend and parity audit')
            if target['role']=='object' and not rig:
                raise ValueError('ARCTIC object requires articulated geometry')
        if data.get('audits',{}).get('context_occlusion') is not True:
            raise ValueError('Static context or excluded contextual occluders require audit')
        if provenance.get('fixture'):
            raise ValueError('A synthetic adapter fixture cannot qualify a real-data task')
        for key in ('metric_scale','timing','identity','model_parity','public_observability','independent_visual'):
            if data.get('audits',{}).get(key) is not True:
                raise ValueError('Missing measured real-case audit: ' + key)
        if task=='D2.5' and not references.get('events'):
            raise ValueError('Qualified traffic case requires an audited event')
        if not references.get('views'):
            raise ValueError('Independent image-grounded visual reference required')
    return data






def validate_views(data):
    ids={t['target_id'] for t in data['contract']['targets']}
    start,end=data['contract']['interval'];public={(o['camera_id'],float(o['time'])) for o in data['observations']}
    seen=set()
    for view in data['references'].get('views',[]):
        cid=view.get('camera_id');t=view.get('time')
        if cid not in data['cameras'] or type(t) not in (int,float) or not math.isfinite(t) or not start<=t<=end:
            raise ValueError('Visual reference camera/time is invalid')
        pair=(cid,float(t))
        if pair in public or pair in seen:raise ValueError('Visual reference is public or duplicated')
        seen.add(pair)
        if view.get('reference_kind')!='reviewed_image':raise ValueError('Independent reviewed image reference required')
        camera=data['cameras'][cid];shape=(camera['height'],camera['width'])
        if set(view.get('masks',{}))!=set(view.get('support',{})):raise ValueError('Visual mask/support inventory mismatch')
        for tid,mask in view.get('masks',{}).items():
            truth=np.asarray(mask);support=np.asarray(view['support'][tid])
            if tid not in ids or truth.dtype!=bool or support.dtype!=bool or truth.shape!=shape or support.shape!=shape:
                raise ValueError('Malformed visual mask/support')
            if not (truth&support).any() or not ((~truth)&support).any():
                raise ValueError('Silhouette support requires reliable foreground and background')
        for tid,landmarks in view.get('landmarks',{}).items():
            if tid not in ids or 'joints' not in data['references']['targets'][tid]:raise ValueError('Unknown landmark target')
            n=len(data['references']['targets'][tid]['joints'][0]);finite(landmarks['xy'],(n,2))
            support=np.asarray(landmarks['support'])
            if support.dtype!=bool or support.shape!=(n,) or not support.any():raise ValueError('Malformed visual landmark support')
        if not view.get('masks') and not view.get('landmarks'):raise ValueError('Empty visual reference')


def validate_evidence_profile(data):
    """Frozen draft admission counts; undersized engineering fixtures stay unqualified."""
    task=data['task_id'];observations=data['observations'];cameras=data['cameras']
    configs={'D2.3':(4,64,1024,70_000_000,2,3),'D2.4':(6,96,1280,160_000_000,3,5),'D2.5':(5,80,1280,135_000_000,4,5)}
    streams,count,edge,pixels,minimum,maximum=configs[task]
    duration=data['contract']['interval'][1]
    if not minimum<=duration<=maximum:raise ValueError('Episode duration does not match task evidence profile')
    # Moving cameras use an opaque stream_id per calibrated observation record.
    groups={}
    for o in observations:
        camera=cameras[o['camera_id']];stream=camera.get('stream_id',o['camera_id'])
        groups.setdefault(stream,[]).append(o['time'])
        if max(camera['width'],camera['height'])>edge:raise ValueError('Observation edge exceeds task profile')
    if (task!='D2.5' and len(groups)!=streams) or not 1<=len(groups)<=streams or len(observations)>count:
        raise ValueError('Camera/image count does not match task profile')
    if any(len(times)!=16 or len(set(times))!=16 for times in groups.values()):raise ValueError('Each camera stream requires 16 distinct public samples')
    if sum(cameras[o['camera_id']]['width']*cameras[o['camera_id']]['height'] for o in observations)>pixels:
        raise ValueError('Decoded observation pixel budget exceeded')
    if len(data['references'].get('views',[]))!=10:raise ValueError('Real profile requires ten scored camera-time views')
