"""Supported scoring policy, coverage and image/3D uncertainty controls."""
import copy

import numpy as np
import pytest

from test_d2_supported_motion_diagnostics import fixture, seal, CASE
from caesrbench.tasks.d2_reconstruction.supported_motion import (
    POLICY_VERSION, IMAGE_POLICY_VERSION, policy_digest, observation_id,
    score_supported_joints, _image_scores,
)
from caesrbench.tasks.d2_reconstruction.supported_motion_diagnostics import support_digest


def policy(digest, image=False):
    result = dict(version=IMAGE_POLICY_VERSION if image else POLICY_VERSION,
        support_sha256=digest, target_weights={'person':1.}, position_scale=.7,
        velocity_scale=.3, kernel='half-credit-squared-excess',
        missing_prediction='zero', missing_reference='unavailable')
    if image:
        result.update(temporal_pairs=[],camera_streams={},time_basis='nominal-recorded-frame-times',
                      position_scale=10.,velocity_scale=10.)
    return result


def joints(tmp_path, capture, assets, support, score_policy):
    return score_supported_joints(capture,assets,support,score_policy,evidence_root=tmp_path,
        case_sha256=CASE,policy_sha256=policy_digest(score_policy))


def test_position_and_velocity_use_half_credit_at_one_excess_scale(tmp_path):
    capture,assets,support=fixture();seal(tmp_path,support);p=policy(support_digest(support))
    result=joints(tmp_path,capture,assets,support,p)
    assert result['motion']['score']==pytest.approx(.75)
    assert result['temporal']['score']==pytest.approx(.5)
    assert result['temporal_pairs'][0]['uncertainty_m_s']==pytest.approx(.2)
    assert result['overall_score'] is None and not result['admission_changed']


def test_missing_prediction_scores_zero_not_partial_average(tmp_path):
    capture,assets,support=fixture();seal(tmp_path,support);p=policy(support_digest(support))
    capture['bindings'][0]['times']=[0.,1.]
    result=joints(tmp_path,capture,assets,support,p)
    assert result['motion']['score']==.5
    assert result['temporal']['score']==0.
    assert result['motion']['per_target']['person']['all_required_mean_error'] is None
    assert result['motion']['prediction_coverage']==.5


def test_missing_reference_target_invalidates_aggregate_without_reweighting(tmp_path):
    capture,assets,support=fixture();seal(tmp_path,support);p=policy(support_digest(support))
    p['target_weights']={'person':.25,'unobserved':.75}
    result=joints(tmp_path,capture,assets,support,p)
    assert result['motion']['score'] is None
    assert result['motion']['missing_reference_targets']==['unobserved']
    assert result['motion']['reference_weight_coverage']==.25
    assert result['motion']['per_target']['person']['score']==pytest.approx(.75)


@pytest.mark.parametrize('change',['support','hash','weight','scale','kernel'])
def test_frozen_policy_is_bound_and_validated(tmp_path,change):
    capture,assets,support=fixture();seal(tmp_path,support);p=policy(support_digest(support))
    expected=policy_digest(p)
    if change=='support':p['support_sha256']='b'*64
    if change=='weight':p['target_weights']['person']=.3
    if change=='scale':p['position_scale']=0.
    if change=='kernel':p['kernel']='favorable'
    if change=='hash':p['position_scale']=1.
    if change!='hash':expected=policy_digest(p)
    with pytest.raises(ValueError):
        score_supported_joints(capture,assets,support,p,evidence_root=tmp_path,
                               case_sha256=CASE,policy_sha256=expected)


def image_fixture():
    capture,assets,_=fixture()
    capture['bindings'][0]['translations']=[[0,0,10],[2,0,10]]
    camera=dict(stream_id='camera-stream',width=100,height=100,fx=100.,fy=100.,cx=50.,cy=50.,
                world_from_camera=np.eye(4).tolist())
    def view(time,x):
        return dict(camera_id='cam_'+str(time),time=time,camera=copy.deepcopy(camera),
            landmarks=[dict(target_id='person',joint_index=1,mapping={'joint':'wrist'},
                            xy=[x,60.],uncertainty_px=1.,eligible=True)])
    manifest=dict(views=[view(0.,50.),view(2.,74.)])
    p=policy('c'*64,True)
    p['camera_streams']={v['camera_id']:'camera-stream' for v in manifest['views']}
    p['temporal_pairs']=[dict(id='secant',start=observation_id(manifest['views'][0],manifest['views'][0]['landmarks'][0]),
                                  end=observation_id(manifest['views'][1],manifest['views'][1]['landmarks'][0]))]
    return capture,assets,manifest,p


def image(capture,assets,manifest,p):
    return _image_scores(capture,assets,manifest,p,policy_digest(p),'c'*64)


def test_image_reprojection_and_propagated_temporal_uncertainty():
    capture,assets,manifest,p=image_fixture();result=image(capture,assets,manifest,p)
    assert result['observations'][0]['predicted_xy']==[50.,60.]
    assert result['observations'][1]['error_px']==4.
    assert result['observations'][1]['excess_error_px']==3.
    pair=result['temporal_pairs'][0]
    assert pair['error_px_s']==2.
    assert pair['uncertainty_px_s']==1.
    assert pair['excess_error_px_s']==1.
    assert result['motion']['score']==pytest.approx((1+2**(-.09))/2)
    assert result['temporal']['score']==pytest.approx(2**(-.01))


@pytest.mark.parametrize('missing',['target','joint','time','inactive','behind'])
def test_missing_image_predictions_have_zero_credit(missing):
    capture,assets,manifest,p=image_fixture()
    if missing=='target':capture['bindings']=[]
    elif missing=='joint':
        for v in manifest['views']:v['landmarks'][0]['mapping']={'joint':'missing'}
    elif missing=='time':capture['bindings'][0]['times']=[0.,1.]
    elif missing=='inactive':capture['bindings'][0]['active_intervals']=[[.1,1.9]]
    elif missing=='behind':capture['bindings'][0]['translations']=[[0,0,-10],[2,0,-10]]
    result=image(capture,assets,manifest,p)
    assert result['motion']['missing_predictions']>=1
    assert result['temporal']['score']==0.
    assert all(row['score']==0. for row in result['observations'] if not row['available'])


def test_temporal_cannot_bridge_prediction_inactive_period():
    capture,assets,manifest,p=image_fixture()
    capture['bindings'][0]['active_intervals']=[[0.,.5],[1.5,2.]]
    result=image(capture,assets,manifest,p)
    assert result['motion']['prediction_coverage']==1.
    assert result['temporal']['score']==0.


@pytest.mark.parametrize('change',['stream','intrinsics','mapping','excluded','duplicate','reverse'])
def test_temporal_pairs_require_consistent_independently_supported_semantics(change):
    capture,assets,manifest,p=image_fixture()
    if change=='stream':p['camera_streams']['cam_2.0']='other'
    elif change=='intrinsics':manifest['views'][1]['camera']['fx']=101.
    elif change=='mapping':manifest['views'][1]['landmarks'][0]['mapping']={'joint':'root'}
    elif change=='excluded':manifest['views'][1]['landmarks'][0]['eligible']=False
    elif change=='duplicate':p['temporal_pairs'].append(copy.deepcopy(p['temporal_pairs'][0]))
    elif change=='reverse':
        pair=p['temporal_pairs'][0];pair['start'],pair['end']=pair['end'],pair['start']
    with pytest.raises(ValueError):image(capture,assets,manifest,p)


def test_reviewed_outside_precision_scope_is_reported_not_silently_admitted():
    capture,assets,manifest,p=image_fixture();p['temporal_pairs']=[]
    manifest['views'][1]['landmarks'][0].update(eligible=False,uncertainty_px=7.)
    result=image(capture,assets,manifest,p)
    assert len(result['excluded_unsupported'])==1
    assert result['motion']['required_records']==1
    assert not result['temporal']['available']


def test_image_missing_reference_target_blocks_total():
    capture,assets,manifest,p=image_fixture();p['target_weights']={'person':.5,'other':.5}
    result=image(capture,assets,manifest,p)
    assert not result['motion']['available'] and result['motion']['score'] is None
    assert result['motion']['reference_weight_coverage']==.5


def test_public_entrypoint_verifies_package_and_rejects_invented_camera_stream(tmp_path,monkeypatch):
    from caesrbench.tasks.d2_reconstruction import supported_images
    from caesrbench.tasks.d2_reconstruction.supported_motion import evaluate_image_motion
    import hashlib
    capture,assets,manifest,p=image_fixture()
    path=tmp_path/'manifest.json';path.write_text('{}')
    p['support_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    seen=[]
    def load(source,case_dir=None):
        seen.append((source,case_dir));return manifest
    monkeypatch.setattr(supported_images,'load_supported_images',load)
    for v in manifest['views']:v['camera']['stream_id']='camera-stream'
    result=evaluate_image_motion(capture,assets,tmp_path,case_dir='bound-case',policy=p,policy_sha256=policy_digest(p))
    assert len(seen)==1 and seen[0][1]=='bound-case'
    assert result['motion']['available']
    p['camera_streams']={k:'fabricated-stream' for k in p['camera_streams']}
    with pytest.raises(ValueError,match='stream contradicts'):
        evaluate_image_motion(capture,assets,path,case_dir='bound-case',policy=p,policy_sha256=policy_digest(p))


def test_all_predictions_absent_is_supported_zero_not_missing_reference():
    capture,assets,manifest,p=image_fixture();capture['bindings']=[]
    result=image(capture,assets,manifest,p)
    assert result['motion']['available'] and result['motion']['score']==0.
    assert result['temporal']['available'] and result['temporal']['score']==0.
    assert result['motion']['prediction_coverage']==0.


def test_surface_landmark_uses_same_deformed_vertices_as_trusted_scene():
    from caesrbench.domains.animated_scene import evaluate_animation
    from caesrbench.tasks.d2_common.evaluation import project
    capture,assets,manifest,p=image_fixture()
    for view in manifest['views']:
        point=view['landmarks'][0];point['mapping']={'vertex':0}
        state=evaluate_animation(capture,assets,view['time'])
        xy,_=project(np.asarray([state['targets']['person']['vertices'][0]]),view['camera'])
        point['xy']=xy[0].tolist()
    result=image(capture,assets,manifest,p)
    assert result['motion']['score']==1.
    assert result['temporal']['score']==1.
    assert all(row['error_px']<1e-10 for row in result['observations'])


@pytest.mark.parametrize('invalid',['mapping','vertex','joint','xy','time','eligible','uncertainty','camera','pair'])
def test_trusted_reference_errors_precede_malformed_predictions(invalid):
    from caesrbench.tasks.d2_reconstruction.supported_motion import validate_image_motion_reference
    capture,assets,manifest,p=image_fixture();point=manifest['views'][0]['landmarks'][0]
    if invalid=='mapping':point['mapping']={'joint':'wrist','vertex':0}
    elif invalid=='vertex':point['mapping']={'vertex':-1}
    elif invalid=='joint':point['mapping']={'joint':0}
    elif invalid=='xy':point['xy']=[float('nan'),3.]
    elif invalid=='time':manifest['views'][0]['time']=float('nan')
    elif invalid=='eligible':point['eligible']='yes'
    elif invalid=='uncertainty':point['uncertainty_px']=-1
    elif invalid=='camera':manifest['views'][0]['camera']['fx']=0.
    elif invalid=='pair':p['temporal_pairs'][0]['end']='nonexistent'
    with pytest.raises(ValueError):validate_image_motion_reference(manifest,p,policy_digest(p),'c'*64)
    # The same reference check runs before validating a nonsensical submission.
    with pytest.raises(ValueError) as result:_image_scores(None,None,manifest,p,policy_digest(p),'c'*64)
    assert 'asset' not in str(result.value).lower() and 'capture' not in str(result.value).lower()
