"""Analytic box geometry, coordinate gauges and frozen native-reference replay."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_reconstruction import supported_nominal_boxes as b
from test_d2_nominal_lidar import fixture as lidar_fixture


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def corners(size=(2,2,2),center=(0,0,0),angle=0):
    points=np.asarray([[x,y,z] for x in [-.5,.5] for y in [-.5,.5] for z in [-.5,.5]])*size
    c,s=np.cos(angle),np.sin(angle)
    return points@np.asarray([[c,s,0],[-s,c,0],[0,0,1]])+center


def fixture(root):
    retained=root/'retained';retained.mkdir()
    capture,assets,lidar=lidar_fixture(retained)
    def rename(value):
        if isinstance(value,str):return {'a':'v0','b':'v1'}.get(value,value)
        if isinstance(value,list):return [rename(v) for v in value]
        if isinstance(value,dict):return {rename(k):rename(v) for k,v in value.items()}
        return value
    lidar=rename(lidar);capture=rename(capture)
    for path in retained.glob('*.json'):
        path.write_text(json.dumps(rename(json.loads(path.read_text()))))
    source=dict(provenance=dict(actor_census=[dict(track_id='track0'),dict(track_id='track1')]))
    (root/'source.json').write_text(json.dumps(source));case_sha=sha(root/'source.json')
    native=dict(boxes=[],poses=[])
    for t in lidar['split']['selected_timestamps']:
        native['poses'].append({b.K:t,b.POSE:np.eye(4).reshape(-1).tolist()})
        for track in ['track0','track1']:
            row={b.K:t,b.TRACK:track,b.BOX+'heading':0.}
            for a in 'xyz':row[b.BOX+'center.'+a]=0.;row[b.BOX+'size.'+a]=2.
            native['boxes'].append(row)
    def save(name,data):
        path=root/name
        path.write_text(json.dumps(data))
        return dict(path=name,sha256=sha(path))
    native_box=save('box.parquet',{'synthetic_fixture_original':True})
    native_pose=save('pose.parquet',{'synthetic_fixture_original':True})
    inventory=json.loads((retained/'source_rays.json').read_text())
    inventory['native_sources']=[dict(path='fixture/lidar_box/source.parquet',sha256=native_box['sha256']),dict(path='fixture/vehicle_pose/source.parquet',sha256=native_pose['sha256'])]
    (retained/'source_rays.json').write_text(json.dumps(inventory))
    preprocessing=dict(time_origin_epoch_seconds=1.,world_from_region=np.eye(4).tolist())
    (retained/'preprocessing.json').write_text(json.dumps(preprocessing))
    scoring=json.loads((retained/'case_scoring.json').read_text());scoring['source_case_sha256']=case_sha
    (retained/'case_scoring.json').write_text(json.dumps(scoring))
    lidar['case_sha256']=case_sha
    for entry in lidar['provenance'].values():entry['sha256']=sha(retained/entry['path'])
    provenance=dict(lidar_reference=save('retained/reference.json',lidar),source_case=dict(path='source.json',sha256=case_sha),
                    preprocessing=save('preprocessing.json',preprocessing),native_rows=save('native.json',native),
                    native_box_parquet=native_box,native_pose_parquet=native_pose,
                    producer=save('producer.json',{'synthetic_fixture':True}),adapter=save('adapter.json',b.ADAPTER))
    provenance['extraction_receipt']=save('receipt.json',dict(version='d2-waymo-native-box-extraction-v1',parquet_replay_verified=True,
        native_rows_sha256=provenance['native_rows']['sha256'],native_box_sha256=native_box['sha256'],native_pose_sha256=native_pose['sha256']))
    rows,pairs=b.native_records(lidar,source,preprocessing,native)
    reference=dict(version=b.VERSION,task_id='D2.5',case_sha256=case_sha,adapter=copy.deepcopy(b.ADAPTER),
                   target_weights=lidar['target_weights'],interval=lidar['interval'],rows=rows,pairs=pairs,
                   provenance=provenance,split=lidar['split'])
    return capture,assets,reference,case_sha


def score(root,capture,assets,reference,case_sha):
    return b.evaluate_nominal_boxes(capture,assets,reference,evidence_root=root,case_sha256=case_sha)


def test_analytic_iou_translation_rotation_and_z():
    a=b.upright_box(corners())
    assert b.box_iou(a,a)==pytest.approx(1)
    assert b.box_iou(a,b.upright_box(corners(center=(1,0,0))))==pytest.approx(1/3)
    assert b.box_iou(a,b.upright_box(corners(center=(0,0,1))))==pytest.approx(1/3)
    assert b.box_iou(a,b.upright_box(corners(center=(3,0,0))))==0
    assert b.box_iou(a,b.upright_box(corners(angle=np.pi/4)))==pytest.approx(1/np.sqrt(2))


def test_square_near_square_ties_order_duplicates_and_interior_points():
    for size in [(2,2,1),(2,2.00000001,1),(4,2,1)]:
        points=corners(size,center=(1e4,-2e4,.3),angle=.31)
        a=b.upright_box(points)
        b2=b.upright_box(np.concatenate([points[::-1],points,[[1e4,-2e4,.3]]]))
        assert a['center']==pytest.approx(b2['center'])
        assert a['heading']==pytest.approx(.31)
        assert a['size']==pytest.approx(b2['size'])
        assert a['diagnostics']['near_square']==(size[0]<3)
        assert b.box_iou(a,b2)==pytest.approx(1,abs=1e-10)
    octagon=np.asarray([[np.cos(t),np.sin(t),z] for t in np.arange(8)*np.pi/4 for z in [-1,1]])
    square=b.upright_box(octagon)
    assert square['heading']==pytest.approx(np.pi/8)
    assert square['diagnostics']['distinct_tied_angles']==2


def test_unused_vertices_ignored_and_triangle_multiplicity_invariant():
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
    scene=box([4,2,1],[.5,.5,.5]);expected=b.box_from_scene(scene,np.eye(4))
    changed=copy.deepcopy(scene)
    changed['meshes'][0]['vertices'].append([1e6,1e6,1e6])
    changed['meshes'][0]['triangles']*=3
    assert b.box_from_scene(changed,np.eye(4))==expected


@pytest.mark.parametrize('points',[[],[[0,0,0]]*3,[[0,0,0],[1,0,0],[0,1,0]]])
def test_empty_flat_geometry_is_undefined(points):
    with pytest.raises(ValueError):b.upright_box(points)


def test_exact_boxes_and_missing_target_never_renormalize(tmp_path):
    c,a,r,h=fixture(tmp_path)
    result=score(tmp_path,c,a,r,h)
    assert result['motion']['score']==result['temporal']['score']==1
    c['bindings']=c['bindings'][:1]
    result=score(tmp_path,c,a,r,h)
    assert result['motion']['score']==result['temporal']['score']==.5
    assert result['motion']['targets']['v1']['required_observations']==3
    assert result['temporal']['targets']['v1']['required_observations']==2
    assert not result['motion']['root_pose_scored']
    c['bindings']=[]
    result=score(tmp_path,c,a,r,h)
    assert result['motion']['score']==result['temporal']['score']==0


def test_known_secant_error_has_half_credit_and_constant_shift_has_no_velocity_error(tmp_path):
    c,a,r,h=fixture(tmp_path)
    for binding in c['bindings']:
        binding['translations']=[[0,0,0],[.2,0,0]]
    result=score(tmp_path,c,a,r,h)
    assert result['temporal']['score']==pytest.approx(.5)
    assert all(p['error_m_s']==pytest.approx(.2) for p in result['temporal']['records'])
    for binding in c['bindings']:binding['translations']=[[1,0,0],[1,0,0]]
    result=score(tmp_path,c,a,r,h)
    assert result['temporal']['score']==1
    assert result['motion']['score']==pytest.approx(1/3)


def test_root_origin_and_local_rotation_gauge_preserve_both_scores(tmp_path):
    c,a,r,h=fixture(tmp_path)
    expected=score(tmp_path,c,a,r,h)
    theta=.41;rotation=np.asarray([[np.cos(theta),-np.sin(theta),0],[np.sin(theta),np.cos(theta),0],[0,0,1]])
    offset=np.asarray([8.,-3.,2.])
    for mesh in a['cube']['scene']['meshes']:
        mesh['vertices']=((np.asarray(mesh['vertices'])-offset)@rotation).tolist()
    a['cube']['sha256']=asset_digest(a['cube'])
    for binding in c['bindings']:
        binding['asset_sha256']=a['cube']['sha256'];binding['translations']=[offset.tolist()]*2
        binding['quaternions']=[[float(np.cos(theta/2)),0,0,float(np.sin(theta/2))]]*2
    actual=score(tmp_path,c,a,r,h)
    assert actual['motion']['score']==pytest.approx(expected['motion']['score'],abs=1e-12)
    assert actual['temporal']['score']==pytest.approx(expected['temporal']['score'])


def test_inactive_endpoints_zero_all_dependent_pairs(tmp_path):
    c,a,r,h=fixture(tmp_path)
    for binding in c['bindings']:binding['active_intervals']=[[0,.1]]
    result=score(tmp_path,c,a,r,h)
    assert result['motion']['score']==pytest.approx(1/3)
    assert result['temporal']['score']==0


@pytest.mark.parametrize('mutation',['box','pose','identity','time','drop','pairs','pair_dt','weight','adapter','case','split'])
def test_reference_mutations_fail_preflight(tmp_path,mutation):
    c,a,r,h=fixture(tmp_path)
    if mutation=='box':r['rows'][0]['box']['center'][0]+=.1
    elif mutation=='pose':r['rows'][0]['region_from_ego'][0][3]+=.1
    elif mutation=='identity':r['rows'][0]['native_track_id']='other'
    elif mutation=='time':r['rows'][0]['time']+=.1
    elif mutation=='drop':r['rows'].pop()
    elif mutation=='pairs':r['pairs'].pop()
    elif mutation=='pair_dt':r['pairs'][0]['dt_s']+=1
    elif mutation=='weight':r['target_weights']={'v0':.9,'v1':.1}
    elif mutation=='adapter':r['adapter']['area_relative_tolerance']=1e-3
    elif mutation=='case':r['case_sha256']='f'*64
    else:r['split']['selected_timestamps'].pop()
    with pytest.raises(ValueError):score(tmp_path,c,a,r,h)


def test_corrupt_native_source_bytes_rejected(tmp_path):
    c,a,r,h=fixture(tmp_path)
    (tmp_path/r['provenance']['native_box_parquet']['path']).write_text('corrupt')
    with pytest.raises(ValueError):score(tmp_path,c,a,r,h)


def test_rehashed_derived_box_cannot_override_native_rows(tmp_path):
    c,a,r,h=fixture(tmp_path)
    r['rows'][0]['box']['size'][0]=3
    assert b.digest(r)
    with pytest.raises(ValueError,match='replay'):score(tmp_path,c,a,r,h)


def test_nominal_ego_transform_preserves_physical_box():
    points=corners((4,2,1),center=(2,3,4),angle=.2)
    transform=np.eye(4);theta=.17
    transform[:3,:3]=[[1,0,0],[0,np.cos(theta),-np.sin(theta)],[0,np.sin(theta),np.cos(theta)]]
    transform[:3,3]=[10,-4,2]
    region=b.transform_points(points,transform)
    restored=b.transform_points(region,np.linalg.inv(transform))
    assert b.box_iou(b.upright_box(points),b.upright_box(restored))==pytest.approx(1)


def test_wrong_actor_identity_cannot_borrow_other_vehicle_box(tmp_path):
    c,a,r,h=fixture(tmp_path)
    native_path=tmp_path/r['provenance']['native_rows']['path']
    native=json.loads(native_path.read_text())
    for row in native['boxes']:
        if row[b.TRACK]=='track1':row[b.BOX+'center.x']=6.
    native_path.write_text(json.dumps(native))
    r['provenance']['native_rows']['sha256']=sha(native_path)
    receipt_path=tmp_path/r['provenance']['extraction_receipt']['path']
    receipt=json.loads(receipt_path.read_text());receipt['native_rows_sha256']=sha(native_path)
    receipt_path.write_text(json.dumps(receipt));r['provenance']['extraction_receipt']['sha256']=sha(receipt_path)
    read=lambda name:json.loads((tmp_path/r['provenance'][name]['path']).read_text())
    r['rows'],r['pairs']=b.native_records(read('lidar_reference'),read('source_case'),read('preprocessing'),native)
    c['bindings'][1]['translations']=[[6.,0,0]]*2
    assert score(tmp_path,c,a,r,h)['motion']['score']==1
    c['bindings'][0]['target_id'],c['bindings'][1]['target_id']='v1','v0'
    result=score(tmp_path,c,a,r,h)
    assert result['motion']['score']==0
    # Both actors are stationary: a secant metric correctly has no position term.
    assert result['temporal']['score']==1
