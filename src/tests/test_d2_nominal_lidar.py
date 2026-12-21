"""Nominal recorded geometry has strict source replay and analytic controls."""
import copy
import hashlib
import json

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
from caesrbench.tasks.d2_reconstruction import supported_nominal_lidar as m

CASE='a'*64


def fixture(root):
    def save(name,value):
        p=root/name
        if name.endswith('.npz'):np.savez_compressed(p,**value)
        else:p.write_text(json.dumps(value))
        return dict(path=name,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    asset={'scene':box([2.,2.,2.],[.5,.5,.5]),'rig':None};asset['sha256']=asset_digest(asset)
    capture=dict(version='d2-animation-v1',interval=[0.,1.],bindings=[dict(
        target_id=t,asset_id='cube',asset_sha256=asset['sha256'],times=[0.,1.],
        translations=[[0.,0.,0.]]*2,quaternions=[[1.,0.,0.,0.]]*2,joints={}) for t in ['a','b']])
    ref=dict(version=m.VERSION,task_id='D2.5',case_sha256=CASE,coordinate_frame='synthetic-fixture',
        units={'position':'metres','time':'seconds'},interval=[0.,1.],time_origin_epoch_seconds=1.,
        time_basis=m.TIME_BASIS,scope=m.SCOPE,target_weights={'a':.5,'b':.5},target_ids=['a','b'],
        sampling={'method':'source-identity-sha256-rank-v1','dynamic_per_target_scan':128,
                  'static_per_class_scan':32,'aggregation':'equal-scans-within-target; declared-target-weights',
                  'context_aggregation':'equal-classes-within-scan; equal-scans; diagnostic-only'},
        split={'public_image_timestamps':[],'asset_evidence_timestamps':[],
               'selected_timestamps':[1000000,1500000,2000000],'claim':'heldout-time-and-private-lidar-modality'},
        frames=[],records=[],provenance={})
    inventories={k:{'frames':[]} for k in ['source_rays','associations','return_order']}
    for t in ref['split']['selected_timestamps']:
        points=np.array([[0.,0.,1.],[.2,0.,1.],[0.,0.,1.]])
        native={'points_region_m':points,'range_pixel_index':np.array([10,11,12]),'native_semantic':np.array([1,1,18])}
        assoc={'range_pixel_index':native['range_pixel_index'],'candidates':np.array([[1,0],[0,1],[0,0]],bool)}
        stat={'range_pixel_index':native['range_pixel_index'],'static_candidates':np.array([0,0,1],bool)}
        sources=[]
        for prefix,data,inventory in [('native',native,'source_rays'),('association',assoc,'associations'),('static',stat,'return_order')]:
            entry=save(f'{prefix}_{t}.npz',data);ref['provenance'][f'{prefix}_{t}']=entry;sources.append(entry['sha256'])
            inventories[inventory]['frames'].append({'source_frame_timestamp_micros':t,
                ('ray_sha256' if prefix=='native' else 'candidate_sha256'):entry['sha256']})
        pool=save(f'pool-{t}.npz',dict(points_world_m=points,source_pixel_index=native['range_pixel_index'],
                                    target_index=np.array([0,1,2]),semantic_class=native['native_semantic']))
        time=t/1e6-1.
        ref['frames'].append(dict(timestamp_micros=t,nominal_time=time,pool=pool,
                                 source_ray_sha256=sources[0],source_association_sha256=sources[1],source_static_sha256=sources[2]))
        for i,target in enumerate(['a','b','__context__']):
            ref['records'].append(dict(id=f'{t}:{10+i}',target_id=target,timestamp_micros=t,time=time,
                pool_index=i,source_pixel_index=10+i,semantic_class=int(native['native_semantic'][i]),point_world_m=points[i].tolist()))
    inventories.update(source_selection={'source_public_timestamps':[],'source_hidden_timestamps':ref['split']['selected_timestamps']},
                       shape_evidence={'targets':[]},preprocessing={'time_origin_epoch_seconds':1.},
                       case_contract={'interval':[0.,1.]},case_scoring={'target_weights':ref['target_weights'],'source_case_sha256':CASE},producer={'synthetic':True})
    for k,v in inventories.items():ref['provenance'][k]=save(k+'.json',v)
    return capture,{'cube':asset},ref


def score(root,capture,assets,ref,**kwargs):
    return m.evaluate_nominal_lidar_geometry(capture,assets,ref,evidence_root=root,case_sha256=CASE,**kwargs)


def test_exact_and_half_credit_are_point_to_surface_not_ray_hits(tmp_path):
    c,a,r=fixture(tmp_path)
    s=score(tmp_path,c,a,r,context_scene=a['cube']['scene'])
    assert s['geometry']['score']==1 and s['context_geometry']['score']==1
    assert not s['geometry']['ray_or_free_space_scored']
    for b in c['bindings']:b['translations']=[[0.,0.,-.03]]*2
    assert score(tmp_path,c,a,r)['geometry']['score']==pytest.approx(.5)


def test_missing_target_retains_weight_and_context_is_separate(tmp_path):
    c,a,r=fixture(tmp_path);c['bindings']=c['bindings'][:1]
    s=score(tmp_path,c,a,r)
    assert s['geometry']['score']==.5 and s['context_geometry']['score']==0
    assert s['geometry']['targets']['b']['predicted_surface_coverage']==0


def test_distance_diagnostics_do_not_hide_missing_predictions_or_change_score(tmp_path):
    c,a,r=fixture(tmp_path)
    c['bindings'][0]['translations']=[[0.,0.,-.03]]*2
    c['bindings'][1]['active_intervals']=[[0.,.25]]
    result=score(tmp_path,c,a,r)['geometry']
    assert result['score']==pytest.approx((.5+1/3)/2)
    first=result['targets']['a']['distance_diagnostics']
    assert first['mean_m']==pytest.approx(.03)
    assert first['median_m']==pytest.approx(.03)
    assert first['p95_m']==pytest.approx(.03)
    second=result['targets']['b']['distance_diagnostics']
    assert second['finite_prediction_count']==1 and second['missing_prediction_count']==2
    assert second['within_scale_fraction_of_required']==pytest.approx(1/3)
    c['bindings']=[]
    result=score(tmp_path,c,a,r)['geometry']
    assert result['score']==0
    for row in result['targets'].values():
        d=row['distance_diagnostics']
        assert d['mean_m'] is None and d['p95_m'] is None
        assert d['within_scale_fraction_of_required']==0 and d['missing_prediction_count']==3


def test_missing_nominal_time_and_inactive_geometry_are_zero(tmp_path):
    c,a,r=fixture(tmp_path)
    for b in c['bindings']:b['active_intervals']=[[0.,.25]]
    assert score(tmp_path,c,a,r)['geometry']['score']==pytest.approx(1/3)


def test_unrelated_foreground_context_does_not_change_actor_point_agreement(tmp_path):
    c,a,r=fixture(tmp_path);context=copy.deepcopy(a['cube']['scene'])
    for mesh in context['meshes']:
        for vertex in mesh['vertices']:vertex[2]+=3
    assert score(tmp_path,c,a,r,context_scene=context)['geometry']['score']==1


@pytest.mark.parametrize('change',['clock','point','drop','duplicate','case','split','source_hash','target_order'])
def test_reference_mutations_fail_before_scoring(tmp_path,change):
    c,a,r=fixture(tmp_path)
    if change=='clock':r['frames'][0]['nominal_time']+=.01
    elif change=='point':r['records'][0]['point_world_m'][0]+=.1
    elif change=='drop':r['records'].pop()
    elif change=='duplicate':r['records'].append(copy.deepcopy(r['records'][0]))
    elif change=='case':r['case_sha256']='b'*64
    elif change=='split':r['split']['public_image_timestamps']=[999]
    elif change=='target_order':r['target_ids'].reverse()
    else:r['frames'][0]['source_ray_sha256']='b'*64
    with pytest.raises(ValueError):score(tmp_path,c,a,r)


def test_rehashed_but_fabricated_pool_cannot_replace_recorded_points(tmp_path):
    c,a,r=fixture(tmp_path);record=r['frames'][0]['pool'];path=tmp_path/record['path']
    with np.load(path) as d:pool={k:d[k] for k in d.files}
    pool['points_world_m'][0,0]=.5;np.savez_compressed(path,**pool)
    record['sha256']=hashlib.sha256(path.read_bytes()).hexdigest();r['records'][0]['point_world_m'][0]=.5
    with pytest.raises(ValueError,match='does not replay'):score(tmp_path,c,a,r)


def test_sampling_is_identity_deterministic_and_bounded():
    pixels=np.arange(1000);indices=m.selected_indices(pixels,123,'a',128)
    assert len(indices)==len(set(indices))==128
    reverse=m.selected_indices(pixels[::-1],123,'a',128)
    assert np.array_equal(pixels[indices],pixels[::-1][reverse])
