"""Approved D2.4 scope has exact weights and cannot silently score physical depth."""
from copy import deepcopy
import json

import pytest

from caesrbench.tasks.d2_reconstruction.evaluation import InvalidCaseError, evaluate
from caesrbench.tasks.d2_reconstruction.supported_policy import (
    IMAGE_VERSION, IMAGE_WEIGHTS, PIXEL_VERSION, make_policy, public_policy, validate_policy,
)


def fixture(task='D2.4'):
    contract=dict(task_id=task,renderer='blender-cycles-v1',reconstruction={},
        render_settings=dict(device='CUDA',samples=64,cpu_threads=2,denoise=False,view_transform='Standard'),
        targets=[dict(target_id='a'),dict(target_id='b')])
    old=make_policy(contract,dict(weights=dict(geometry=.25,motion=.25,appearance=.25,temporal=.15,interaction=.1)),version=PIXEL_VERSION)
    return contract,old


def test_approved_scope_does_not_change_previous_policy():
    contract,old=fixture();snapshot=deepcopy(old)
    policy=make_policy(contract,old,version=IMAGE_VERSION)
    assert old==snapshot
    assert policy['weights']==IMAGE_WEIGHTS
    assert policy['appearance_policy']['rgb_weight']==1
    assert policy['appearance_policy']['silhouette_weight']==0
    assert set(policy['scales'])=={'landmark_px','landmark_velocity_px_s','rgb'}
    assert 'geometry' not in policy['methods']
    validate_policy(policy,public_policy(policy),contract)
    validate_policy(old,public_policy(old),contract)


@pytest.mark.parametrize('task',['D2.3','D2.5'])
def test_scope_cannot_be_applied_to_other_real_tasks(task):
    contract,old=fixture(task)
    with pytest.raises(ValueError,match='specific to D2.4'):
        make_policy(contract,old,version=IMAGE_VERSION)


@pytest.mark.parametrize('field,value',[
    ('weights',dict(projected_shape=.3,motion=.2,appearance=.25,temporal=.15,interaction=.1)),
    ('target_weights',{'a':.75,'b':.25}),
    ('scales',dict(landmark_px=5.,landmark_velocity_px_s=20.,rgb=.2)),
    ('surface_claim','complete world-space surface truth'),
    ('coverage_policy','renormalize missing observations'),
    ('observed_geometry',{'path':'unreachable.json','sha256':'a'*64}),
    ('nominal_lidar',{'path':'unreachable.json','sha256':'a'*64}),
])
def test_mutating_private_and_public_together_cannot_change_approved_scope(field,value):
    contract,old=fixture();policy=make_policy(contract,old,version=IMAGE_VERSION)
    policy[field]=value
    with pytest.raises(InvalidCaseError):validate_policy(policy,public_policy(policy),contract)


def test_iou_cannot_be_counted_twice():
    contract,old=fixture();policy=make_policy(contract,old,version=IMAGE_VERSION)
    policy['appearance_policy'].update(rgb_weight=.75,silhouette_weight=.25)
    with pytest.raises(InvalidCaseError,match='appearance aggregation'):
        validate_policy(policy,public_policy(policy),contract)


@pytest.mark.parametrize('missing',[None,'projected_shape','appearance'])
def test_dispatch_aggregates_five_image_components_without_depth(tmp_path,monkeypatch,missing):
    from caesrbench.tasks.d2_reconstruction import supported_evaluation as dispatch
    from caesrbench.tasks.d2_reconstruction.supported_motion import IMAGE_POLICY_VERSION,policy_digest
    import hashlib
    contract,old=fixture();scoring=make_policy(contract,old,version=IMAGE_VERSION)
    public,private=tmp_path/'public',tmp_path/'private';public.mkdir();private.mkdir()
    image=private/'images.json';image.write_text('{}');sha=hashlib.sha256(image.read_bytes()).hexdigest()
    motion=dict(version=IMAGE_POLICY_VERSION,support_sha256=sha,target_weights=scoring['target_weights'],
        position_scale=5.,velocity_scale=20.,kernel='half-credit-squared-excess',
        missing_prediction='zero',missing_reference='unavailable',temporal_pairs=[],camera_streams={},
        time_basis='nominal-recorded-frame-times')
    scoring.update(images=dict(path='images.json',sha256=sha),image_motion_policy=motion,
                   image_motion_policy_sha256=policy_digest(motion))
    for path,value in ((public/'scene_contract.json',contract),(public/'assets.json',{}),
                       (public/'scoring_policy.json',public_policy(scoring)),(private/'scoring.json',scoring)):
        path.write_text(json.dumps(value))
    # This test isolates current component dispatch/aggregation. Reference and
    # numeric scene validation have independent non-mocked tests.
    monkeypatch.setattr(dispatch,'validate_assets_policy',lambda *a:None)
    monkeypatch.setattr(dispatch,'validate_image_motion_reference',lambda *a:None)
    monkeypatch.setattr(dispatch,'load_supported_images',lambda *a,**k:dict(coverage={}))
    monkeypatch.setattr(dispatch,'materialize_reconstruction',lambda *a:({}, {}, {}))
    monkeypatch.setattr(dispatch,'evaluate_image_motion',lambda *a,**k:dict(
        motion=dict(available=True,score=.8),temporal=dict(available=True,score=.4)))
    def visual(*args,**kwargs):
        shape=dict(available=missing!='projected_shape',score=None if missing=='projected_shape' else .6)
        rgb=dict(available=missing!='appearance',score=None if missing=='appearance' else .2,
                 projected_shape_component=shape)
        return rgb,dict(available=True,score=1.),dict(available=False,score=None)
    monkeypatch.setattr(dispatch,'evaluate_visual',visual)
    result=evaluate({},tmp_path)
    assert set(result['components'])==set(IMAGE_WEIGHTS)
    assert not result['official_run_qualified']
    assert result['metric_version']==IMAGE_VERSION
    if missing:
        assert result['overall_score'] is None and result['missing_components']==[missing]
    else:
        assert result['overall_score']==pytest.approx(56.)
        assert result['missing_components']==[]
