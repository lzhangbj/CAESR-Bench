"""Independent image-supported shape and RGB; legacy appearance stays unchanged."""
import copy
import numpy as np
import pytest
from PIL import Image

from caesrbench.tasks.d2_reconstruction import supported_visual as visual
from caesrbench.tasks.d2_reconstruction.supported_policy import IMAGE_VERSION, PIXEL_VERSION, make_policy


def arrays():
    truth=np.full((6,6,3),100,np.uint8)
    foreground=np.zeros((6,6),bool);foreground[1:5,1:5]=True
    return truth,foreground,np.ones((6,6),bool)


def row(target='a',camera='view',**changes):
    truth,fg,support=arrays()
    rgb=changes.pop('rgb',truth);prediction=changes.pop('prediction',fg)
    support=changes.pop('support',support)
    return dict(target_id=target,camera_id=camera,time=.5,split='novel_time',
                **visual.supported_pixel_score(truth,rgb,fg,support,prediction,
                     rgb_aggregation='mean-pixel-credit',appearance_mode='rgb-only'),**changes)


def aggregate(rows,weights=None):
    return visual.aggregate_visual_records(rows,weights or {'a':1.},image_supported=True)


def test_perfect_geometry_and_rgb_both_receive_one():
    result=aggregate([row()])
    assert result['score']==result['projected_shape_component']['score']==1
    assert result['silhouette_mixture_weight']==0
    assert not result['projected_shape_component']['depth_scored']


def test_wrong_color_preserves_shape_without_silhouette_floor_in_rgb():
    result=aggregate([row(rgb=np.full((6,6,3),255,np.uint8))])
    assert result['projected_shape_component']['score']==1
    assert result['score']<1e-10


def test_wrong_mask_penalizes_shape_and_matching_background_color():
    truth,fg,support=arrays();prediction=np.zeros_like(fg);prediction[0,0]=True
    result=aggregate([row(prediction=prediction)])
    assert result['projected_shape_component']['score']==0
    assert result['score']<1e-20


def test_partial_geometry_credit_is_not_added_to_rgb_again():
    truth,fg,support=arrays();prediction=fg.copy();prediction[1:3]=False
    result=aggregate([row(prediction=prediction)])
    assert result['score']==pytest.approx(.5)
    assert result['projected_shape_component']['score']==.5
    wrong_color=aggregate([row(prediction=prediction,rgb=np.full_like(truth,255))])
    assert wrong_color['score']<1e-10
    assert wrong_color['projected_shape_component']['score']==.5


def test_missing_target_is_zero_and_retains_equal_target_weight():
    _,fg,_=arrays()
    rows=[row('a',camera=f'a{i}') for i in range(10)]+[row('b',prediction=np.zeros_like(fg))]
    result=aggregate(rows,{'a':.5,'b':.5})
    assert result['available'] and result['projected_shape_component']['available']
    assert result['score']==result['projected_shape_component']['score']==.5
    assert result['targets']['b']==result['projected_shape_component']['targets']['b']==0


@pytest.mark.parametrize('rows',[[],[row('a')]])
def test_missing_reference_is_unavailable_and_not_renormalized(rows):
    result=aggregate(rows,{'a':.5,'b':.5})
    assert not result['available'] and result['score'] is None
    assert not result['projected_shape_component']['available']
    assert result['projected_shape_component']['score'] is None


def test_uncertain_pixels_are_excluded_from_both_components():
    _,fg,support=arrays();support[0]=False;prediction=fg.copy();prediction[0]=True
    result=aggregate([row(prediction=prediction,support=support)])
    assert result['score']==result['projected_shape_component']['score']==1


def test_legacy_appearance_mix_and_output_schema_unchanged():
    truth,fg,support=arrays();rgb=np.full_like(truth,255)
    old=visual.supported_pixel_score(truth,rgb,fg,support,fg,rgb_aggregation='mean-pixel-credit')
    assert old['score']==pytest.approx(.75*old['rgb_credit']+.25)
    assert 'appearance_mode' not in old and 'projected_shape_score' not in old
    legacy_row=dict(target_id='a',camera_id='view',time=.5,split='novel_time',**old)
    result=visual.aggregate_visual_records([legacy_row],{'a':1.})
    assert result['score']==old['score']
    assert 'projected_shape_component' not in result
    with pytest.raises(ValueError,match='RGB-only'):
        aggregate([legacy_row])


def test_duplicate_reference_region_is_rejected_for_new_scope():
    value=row()
    with pytest.raises(ValueError,match='Duplicate'):
        aggregate([value,copy.deepcopy(value)])


def test_new_rgb_mode_cannot_use_legacy_mean_error_kernel():
    truth,fg,support=arrays()
    with pytest.raises(ValueError,match='mean-pixel-credit'):
        visual.supported_pixel_score(truth,truth,fg,support,fg,appearance_mode='rgb-only')


@pytest.mark.parametrize('version',[IMAGE_VERSION,PIXEL_VERSION])
@pytest.mark.parametrize('missing',[False,True])
def test_visual_dispatch_tuple_and_component_versioning(tmp_path,monkeypatch,version,missing):
    truth,fg,support=arrays()
    Image.fromarray(truth).save(tmp_path/'rgb.png')
    Image.fromarray(fg.astype(np.uint8)*255).save(tmp_path/'fg.png')
    Image.fromarray(support.astype(np.uint8)*255).save(tmp_path/'support.png')
    settings=dict(device='CUDA',samples=64,cpu_threads=2,denoise=False,view_transform='Standard')
    contract=dict(task_id='D2.4',renderer='blender-cycles-v1',render_settings=settings,targets=[dict(target_id='a')])
    policy=make_policy(contract,dict(weights=dict(geometry=.25,motion=.25,appearance=.25,temporal=.15,interaction=.1)),version=version)
    manifest=dict(views=[dict(camera_id='view',camera={},time=.5,split='novel_time',image='rgb.png',
                             masks=[dict(target_id='a',foreground='fg.png',support='support.png')],occlusions=[])])
    monkeypatch.setattr(visual,'evaluate_animation',lambda *a:{'targets':{}})
    monkeypatch.setattr(visual,'instance_masks',lambda *a:{} if missing else {'a':fg})
    def renderer(jobs,**kwargs):
        assert kwargs['settings']['device']=='CUDA'
        return [np.full_like(truth,255) for _ in jobs]
    result=visual.evaluate_visual({}, {},contract,manifest,tmp_path,policy,renderer=renderer)
    assert isinstance(result,tuple) and len(result)==3
    appearance,interaction,context=result
    assert appearance['available'] and not interaction['available'] and not context['available']
    if version==IMAGE_VERSION:
        assert appearance['projected_shape_component']['score']==int(not missing)
        assert appearance['score']==0 if missing else appearance['score']<1e-10
    else:
        assert 'projected_shape_component' not in appearance
        assert appearance['score']==pytest.approx(0 if missing else .25)
    empty=visual.evaluate_visual({}, {},contract,{'views':[]},tmp_path,policy,renderer=renderer)[0]
    assert not empty['available']
    if version==IMAGE_VERSION:
        assert not empty['projected_shape_component']['available']
