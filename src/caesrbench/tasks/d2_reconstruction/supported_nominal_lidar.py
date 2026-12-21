"""Versioned agreement with recorded LiDAR samples at declared nominal times.

This deliberately does not call the physical first-return consumer. Native
return1 is not certified nearest opaque depth; no ray or free-space score is
computed. Dynamic scan distortion is part of the recorded observation.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import zipfile

import numpy as np

from caesrbench.domains.animation_capture import canonical_bytes, number, vector
from caesrbench.domains.animated_scene import evaluate_animation
from .evaluation import credit, surface_distances
from .supported_motion_diagnostics import _bindings, _digest, _file, _name

VERSION = 'd2-nominal-recorded-lidar-reference-v1'
RESULT_VERSION = 'd2-nominal-recorded-lidar-score-v1'
METHOD = 'nominal-recorded-point-to-surface-agreement'
TIME_BASIS = 'source-scan-frame-key-minus-declared-origin; not-per-return-firing-time'
SCOPE = 'recorded-ego-deskewed-samples; dynamic-nominal-scan-snapshot'
MAX_RECORDS = 8192
MAX_POOL_POINTS = 300000


def reference_digest(reference):
    return hashlib.sha256(canonical_bytes(reference)).hexdigest()


def selected_indices(pixel_indices, timestamp, target, count):
    """Fixed source-identity hash ranking; independent of submission or geometry."""
    return np.asarray(sorted(range(len(pixel_indices)), key=lambda i: hashlib.sha256(
        f'nominal-lidar-v1:{timestamp}:{target}:{int(pixel_indices[i])}'.encode()).digest())[:count], dtype=int)


def _pool(path):
    with zipfile.ZipFile(path) as archive:
        if sum(m.file_size for m in archive.infolist()) > 64*1024*1024:
            raise ValueError('Nominal pool decompressed byte limit')
    with np.load(path, allow_pickle=False) as loaded:
        if set(loaded.files) != {'points_world_m', 'source_pixel_index', 'target_index', 'semantic_class'}:
            raise ValueError('Unexpected nominal pool fields')
        pool = {k: loaded[k] for k in loaded.files}
    n = len(pool['source_pixel_index'])
    if not 1 <= n <= MAX_POOL_POINTS or pool['points_world_m'].shape != (n, 3):
        raise ValueError('Bounded Nx3 source pool required')
    for k in ('source_pixel_index', 'target_index', 'semantic_class'):
        if pool[k].shape != (n,) or pool[k].dtype.kind not in 'iu':
            raise ValueError('Integer source identities and classes required')
    if (not np.isfinite(pool['points_world_m']).all() or (pool['source_pixel_index'] < 0).any()
            or len(set(map(int, pool['source_pixel_index']))) != n):
        raise ValueError('Nonfinite or duplicate nominal source samples')
    return pool


def _source_arrays(path):
    with zipfile.ZipFile(path) as archive:
        if sum(m.file_size for m in archive.infolist()) > 64*1024*1024:
            raise ValueError('Source decompressed byte limit')
    with np.load(path,allow_pickle=False) as loaded:
        return {k:loaded[k] for k in loaded.files}


def validate_nominal_lidar_reference(reference, evidence_root, *, case_sha256):
    fields = {'version','task_id','case_sha256','coordinate_frame','units','interval','time_origin_epoch_seconds',
              'time_basis','scope','target_weights','target_ids','sampling','split','frames','records','provenance'}
    if type(reference) is not dict or set(reference) != fields or reference['version'] != VERSION:
        raise ValueError('Unexpected nominal LiDAR reference schema')
    if reference['task_id'] != 'D2.5' or _digest(reference['case_sha256']) != _digest(case_sha256):
        raise ValueError('Nominal LiDAR task/case mismatch')
    if reference['scope'] != SCOPE or reference['time_basis'] != TIME_BASIS:
        raise ValueError('Nominal scan timing/scope disclosure mismatch')
    if reference['units'] != {'position':'metres','time':'seconds'}:
        raise ValueError('Explicit nominal metric units required')
    _name(reference['coordinate_frame'], 'coordinate frame')
    vector(reference['interval'],2); lo,hi=reference['interval']
    if lo >= hi:
        raise ValueError('Invalid nominal interval')
    origin = number(reference['time_origin_epoch_seconds'])
    ids = reference['target_ids']; weights=reference['target_weights']
    if (type(ids) is not list or not ids or len(ids)>100 or len(set(ids))!=len(ids)
            or '__context__' in ids or type(weights) is not dict or set(weights)!=set(ids)):
        raise ValueError('Exact nominal target inventory required')
    for target in ids:
        _name(target,'target')
        if number(weights[target])<=0:
            raise ValueError('Positive target weights required')
    if not math.isclose(sum(weights.values()),1.,abs_tol=1e-12,rel_tol=0):
        raise ValueError('Target weights must sum to one')
    sampling=reference['sampling']
    if (sampling != {'method':'source-identity-sha256-rank-v1','dynamic_per_target_scan':128,
                     'static_per_class_scan':32,'aggregation':'equal-scans-within-target; declared-target-weights',
                     'context_aggregation':'equal-classes-within-scan; equal-scans; diagnostic-only'}):
        raise ValueError('Unrecognized frozen sampling/aggregation policy')
    split=reference['split']
    if type(split) is not dict or set(split)!={'public_image_timestamps','asset_evidence_timestamps','selected_timestamps','claim'}:
        raise ValueError('Explicit nominal source split required')
    if split['claim']!='heldout-time-and-private-lidar-modality':
        raise ValueError('Unrecognized nominal split claim')
    for key in ('public_image_timestamps','asset_evidence_timestamps','selected_timestamps'):
        if type(split[key]) is not list or any(type(t) is not int for t in split[key]) or len(set(split[key]))!=len(split[key]):
            raise ValueError('Unique native timestamp inventory required')
    if set(split['selected_timestamps']) & (set(split['public_image_timestamps']) | set(split['asset_evidence_timestamps'])):
        raise ValueError('Claimed heldout LiDAR timestamp overlaps public/asset evidence')
    root=Path(evidence_root).resolve()
    if type(reference['provenance']) is not dict or not reference['provenance']:
        raise ValueError('Bound producer/source evidence required')
    evidence={name:_file(root,source) for name,source in reference['provenance'].items()}
    required={'source_rays','associations','return_order','source_selection','shape_evidence','preprocessing','case_scoring','case_contract','producer'}
    if not required<=set(evidence): raise ValueError('Missing bound source inventories')
    sources={name:json.loads(evidence[name].read_text()) for name in required-{'producer'}}
    selection=sources['source_selection']; shapes=sources['shape_evidence']
    if (split['public_image_timestamps']!=selection['source_public_timestamps']
            or split['selected_timestamps']!=selection['source_hidden_timestamps']
            or split['asset_evidence_timestamps']!=sorted({int(t) for a in shapes['targets'] for t in a['asset_evidence_ids']})
            or origin!=sources['preprocessing']['time_origin_epoch_seconds']
            or reference['interval']!=sources['case_contract']['interval']
            or weights!=sources['case_scoring']['target_weights']
            or ids!=sorted(sources['case_scoring']['target_weights'])
            or reference['case_sha256']!=sources['case_scoring']['source_case_sha256']):
        raise ValueError('Declared split/origin/contract differs from bound source inventory')
    source_frames={name:{f['source_frame_timestamp_micros']:f for f in sources[name]['frames']}
                   for name in ('source_rays','associations','return_order')}
    frames=reference['frames']
    if type(frames) is not list or not 1<=len(frames)<=100:
        raise ValueError('Bounded nominal frames required')
    pools={}; expected={}; populations={}
    for frame in frames:
        if type(frame) is not dict or set(frame)!={'timestamp_micros','nominal_time','pool','source_ray_sha256','source_association_sha256','source_static_sha256'}:
            raise ValueError('Unexpected nominal frame fields')
        timestamp=frame['timestamp_micros']
        if type(timestamp) is not int or timestamp in pools or timestamp not in split['selected_timestamps']:
            raise ValueError('Duplicate or undeclared frame')
        time=number(frame['nominal_time'])
        if time != timestamp/1e6-origin or not lo<=time<=hi:
            raise ValueError('Nominal timestamp differs from declared clock convention')
        for key in ('source_ray_sha256','source_association_sha256','source_static_sha256'):
            _digest(frame[key])
        pool=_pool(_file(root,frame['pool'])); pools[timestamp]=pool
        source_kinds=[('source_rays','native','source_ray_sha256','ray_sha256'),
                      ('associations','association','source_association_sha256','candidate_sha256'),
                      ('return_order','static','source_static_sha256','candidate_sha256')]
        original=[]
        for inventory,prefix,field,source_field in source_kinds:
            key=f'{prefix}_{timestamp}'
            if key not in evidence or timestamp not in source_frames[inventory]:
                raise ValueError('Missing native source scan binding')
            expected_hash=source_frames[inventory][timestamp][source_field]
            if frame[field]!=expected_hash or reference['provenance'][key]['sha256']!=expected_hash:
                raise ValueError('Nominal scan source hash not in bound inventory')
            original.append(_source_arrays(evidence[key]))
        native,association,static_source=original
        if any(not np.array_equal(native['range_pixel_index'],x['range_pixel_index']) for x in original[1:]):
            raise ValueError('Source scan indices disagree')
        actor=association['candidates']; static_mask=static_source['static_candidates']
        if (actor.shape!=(len(native['range_pixel_index']),len(ids)) or actor.dtype.kind!='b'
                or static_mask.shape!=(len(actor),) or static_mask.dtype.kind!='b'
                or (actor.sum(1)>1).any() or (actor.any(1)&static_mask).any()):
            raise ValueError('Ambiguous source point association')
        kept=actor.any(1)|static_mask
        source_target=np.full(len(actor),len(ids),dtype=int)
        for i in range(len(ids)):source_target[actor[:,i]]=i
        expected_arrays={'points_world_m':native['points_region_m'][kept],
                         'source_pixel_index':native['range_pixel_index'][kept],
                         'target_index':source_target[kept],'semantic_class':native['native_semantic'][kept]}
        if any(not np.array_equal(pool[k],v) for k,v in expected_arrays.items()):
            raise ValueError('Nominal pool does not replay from native measured/source associations')
        if ((pool['target_index']<0)|(pool['target_index']>len(ids))).any():
            raise ValueError('Unknown pool target')
        dynamic=pool['target_index']<len(ids)
        if (~np.isin(pool['semantic_class'][dynamic],[-1,0,1,2,3,4])).any():
            raise ValueError('Known nonvehicle point retained as target')
        static=~dynamic
        if (~np.isin(pool['semantic_class'][static],[8,9,10,14,16,17,18,19,20,21,22])).any():
            raise ValueError('Unknown static semantic class')
        for target_index in range(len(ids)+1):
            target='__context__' if target_index==len(ids) else ids[target_index]
            classes=np.unique(pool['semantic_class'][static]).tolist() if target=='__context__' else [None]
            for semantic in classes:
                mask=pool['target_index']==target_index
                if semantic is not None: mask &= pool['semantic_class']==semantic
                indices=np.flatnonzero(mask)
                if not len(indices): continue
                count=32 if semantic is not None else 128
                group=(target,timestamp,semantic)
                populations[group]=len(indices)
                chosen=indices[selected_indices(pool['source_pixel_index'][indices],timestamp,target+':'+str(semantic),count)]
                for index in chosen: expected[(timestamp,int(index))]=(target,time,semantic)
    if set(pools)!=set(split['selected_timestamps']):
        raise ValueError('Frame inventory differs from split')
    rows=reference['records']
    if type(rows) is not list or not 1<=len(rows)<=MAX_RECORDS:
        raise ValueError('Bounded nonempty nominal samples required')
    seen=set(); present=set()
    for row in rows:
        if type(row) is not dict or set(row)!={'id','target_id','timestamp_micros','time','pool_index','source_pixel_index','semantic_class','point_world_m'}:
            raise ValueError('Unexpected nominal observation fields')
        timestamp=row['timestamp_micros']; index=row['pool_index']; key=(timestamp,index)
        if type(index) is not int or key not in expected or key in seen:
            raise ValueError('Duplicate/unselected source observation')
        seen.add(key); target,time,semantic=expected[key]; pool=pools[timestamp]
        expected_id=f'{timestamp}:{int(pool["source_pixel_index"][index])}'
        if (row['id']!=expected_id or row['target_id']!=target or row['time']!=time
                or row['source_pixel_index']!=int(pool['source_pixel_index'][index])
                or row['semantic_class']!=int(pool['semantic_class'][index])):
            raise ValueError('Nominal source identity/time mismatch')
        vector(row['point_world_m'],3)
        if not np.array_equal(row['point_world_m'],pool['points_world_m'][index]):
            raise ValueError('Nominal point differs from bound recorded source')
        present.add(target)
    if seen!=set(expected) or not set(ids)<=present:
        raise ValueError('Dropped frozen observations or missing target reference')
    return {'populations':populations,'pool_points':sum(len(p['source_pixel_index']) for p in pools.values())}


def evaluate_nominal_lidar_geometry(capture, assets, reference, *, evidence_root, case_sha256,
                                   scale_m=.03, context_scene=None):
    """Score recorded points, balancing fixed times then fixed target weights.

    Missing/inactive targets or absent context receive zero without dropping
    observations. Context geometry is returned separately as a diagnostic.
    """
    if number(scale_m)<=0: raise ValueError('Positive finite nominal geometry scale required')
    validation=validate_nominal_lidar_reference(reference,evidence_root,case_sha256=case_sha256)
    bindings=_bindings(capture,assets)
    if '__context__' in bindings: raise ValueError('Reserved static context identity')
    by_time={}
    for row in reference['records']: by_time.setdefault(row['time'],[]).append(row)
    observations=[]; grouped={}
    for time,rows in sorted(by_time.items()):
        # Associated point-to-surface distances do not use other actors' geometry.
        targets={r['target_id'] for r in rows}
        measured={**capture,'bindings':[b for b in capture['bindings'] if b['target_id'] in targets]}
        state=evaluate_animation(measured,assets,time) if capture['interval'][0]<=time<=capture['interval'][1] else {'targets':{}}
        for target in sorted({r['target_id'] for r in rows}):
            subset=[r for r in rows if r['target_id']==target]
            scene=context_scene if target=='__context__' else state['targets'].get(target)
            distances=np.full(len(subset),np.inf)
            if scene is not None and scene.get('meshes'):
                try:
                    distances=surface_distances(np.asarray([r['point_world_m'] for r in subset]),scene)
                except (ValueError,TypeError,KeyError,IndexError,OverflowError):
                    pass
            for row,distance in zip(subset,distances):
                available=bool(np.isfinite(distance)); score=credit(float(distance),scale_m) if available else 0.
                semantic=row['semantic_class'] if target=='__context__' else None
                group=(target,row['timestamp_micros'],semantic)
                grouped.setdefault(group,[]).append(score)
                observations.append(dict(id=row['id'],target_id=target,time=time,available=available,
                                         point_to_surface_m=float(distance) if available else None,score=score))
    targets={}
    for target in reference['target_ids']:
        scan_scores=[float(np.mean(scores)) for group,scores in grouped.items() if group[0]==target]
        own=[r for r in observations if r['target_id']==target]
        targets[target]=dict(score=float(np.mean(scan_scores)),required_observations=len(own),
            required_scan_times=len(scan_scores),eligible_observations=sum(n for g,n in validation['populations'].items() if g[0]==target),
            predicted_surface_coverage=sum(r['available'] for r in own)/len(own))
        distances=np.asarray([r['point_to_surface_m'] for r in own if r['available']],float)
        targets[target]['distance_diagnostics']=dict(
            aggregation='point-weighted within target; finite predictions only; not the score aggregation',
            finite_prediction_count=len(distances),missing_prediction_count=len(own)-len(distances),
            mean_m=float(np.mean(distances)) if len(distances) else None,
            median_m=float(np.median(distances)) if len(distances) else None,
            p95_m=float(np.quantile(distances,.95)) if len(distances) else None,
            within_scale_fraction_of_required=float(np.sum(distances<=scale_m)/len(own)))
    score=sum(reference['target_weights'][t]*targets[t]['score'] for t in targets)
    context_by_scan={}
    for (target,timestamp,semantic),scores in grouped.items():
        if target=='__context__': context_by_scan.setdefault(timestamp,[]).append(float(np.mean(scores)))
    context=dict(available=bool(context_by_scan),score=float(np.mean([np.mean(v) for v in context_by_scan.values()])) if context_by_scan else None,
                 diagnostic_only=True,method=METHOD,required_scan_times=len(context_by_scan))
    geometry = dict(version=RESULT_VERSION,method=METHOD,available=True,score=score,score_range=[0.,1.],scale_m=scale_m,
        scale_semantics='declared benchmark half-credit distance, not physical uncertainty',
        case_sha256=case_sha256,reference_sha256=reference_digest(reference),targets=targets,observations=observations,
        recorded_pool_points=validation['pool_points'],time_basis=TIME_BASIS,
        ray_or_free_space_scored=False,physical_temporal_correspondence_scored=False,hidden_surface_accuracy_scored=False,
        admission_changed=False,limitations=['Dynamic native scans contain motion distortion; comparison is at nominal scan keys.',
            'Point-to-target-surface agreement does not certify nearest opaque depth or penalize all invented surfaces.',
            'Source calibration and association errors are retained; no physical uncertainty bound is claimed.'])
    return dict(geometry=geometry,context_geometry=context)
