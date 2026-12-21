import copy
import numpy as np
import pytest
from caesrbench.tasks.d2_reconstruction.supported_visual import supported_pixel_score, ordinal_occlusion_score
from caesrbench.tasks.d2_reconstruction.supported_policy import aggregate_components, make_policy, public_policy, validate_policy
from caesrbench.tasks.d2_reconstruction.evaluation import InvalidCaseError


def test_exact_and_missing_and_wrong_rgb():
    rgb=np.full((8,8,3),100,np.uint8);fg=np.zeros((8,8),bool);fg[2:6,2:6]=True;support=np.ones_like(fg)
    assert supported_pixel_score(rgb,rgb,fg,support,fg)['score']==1
    assert supported_pixel_score(rgb,rgb,fg,support,np.zeros_like(fg))['score']==0
    assert supported_pixel_score(rgb,np.zeros_like(rgb),fg,support,fg)['score']<.3


def test_outside_support_excluded_and_false_positive_inside_penalized():
    rgb=np.full((8,8,3),100,np.uint8);fg=np.zeros((8,8),bool);fg[2:6,2:6]=True;support=np.ones_like(fg);support[0]=False
    pred=fg.copy();pred[0]=True
    assert supported_pixel_score(rgb,rgb,fg,support,pred)['score']==1
    pred[1]=True
    assert supported_pixel_score(rgb,rgb,fg,support,pred)['score']<1


def test_occlusion_missing_and_wrong_order_are_zero():
    a=np.ones((2,2));b=a*2;s=np.ones((2,2),bool)
    assert ordinal_occlusion_score(a,b,s,s)['score']==1
    assert ordinal_occlusion_score(b,a,s,s)['score']==0
    assert ordinal_occlusion_score(a,b*np.inf,s,s)['score']==0
    assert ordinal_occlusion_score(a,b,s,np.zeros_like(s))['score']==0


def test_missing_reference_does_not_renormalize():
    c={'geometry':{'available':False,'score':None},'appearance':{'available':True,'score':1.}}
    assert aggregate_components(c,{'geometry':.5,'appearance':.5})==(None,['geometry'])
    c['geometry']={'available':True,'score':0.}
    assert aggregate_components(c,{'geometry':.5,'appearance':.5})==(50.,[])
    c['geometry']['score']=float('nan')
    with pytest.raises(ValueError):aggregate_components(c,{'geometry':.5,'appearance':.5})


def policy():
    settings={'device':'CUDA','samples':64,'cpu_threads':2,'denoise':False,'view_transform':'Standard'}
    contract={'task_id':'D2.3','renderer':'blender-cycles-v1','render_settings':settings,'targets':[{'target_id':'a'},{'target_id':'b'}]}
    private=make_policy(contract,{'weights':{'geometry':.25,'motion':.25,'appearance':.25,'temporal':.25}})
    return contract,private






def test_one_pixel_matching_background_cannot_collect_rgb_credit():
    rgb=np.full((12,12,3),100,np.uint8);fg=np.zeros((12,12),bool);fg[1:11,1:11]=True;s=np.ones_like(fg)
    p=np.zeros_like(fg);p[1,1]=True
    assert supported_pixel_score(rgb,rgb,fg,s,p)['score']<.003
    p[:]=False;p[0,0]=True
    assert supported_pixel_score(rgb,rgb,fg,s,p)['score']<1e-20


def test_pixel_credit_preserves_good_regions_without_rewarding_missing_geometry():
    truth=np.zeros((10,10,3),np.uint8);rgb=truth.copy()
    fg=np.ones((10,10),bool);support=fg.copy();prediction=fg.copy()
    rgb[:5]=255
    legacy=supported_pixel_score(truth,rgb,fg,support,prediction)
    pixel=supported_pixel_score(truth,rgb,fg,support,prediction,rgb_aggregation='mean-pixel-credit')
    assert pixel['score']==pytest.approx(.625)
    assert legacy['score']<.251
    prediction[:]=False;prediction[0,0]=True
    assert supported_pixel_score(truth,truth,fg,support,prediction,rgb_aggregation='mean-pixel-credit')['score']==pytest.approx(.01)
    prediction[:]=False
    assert supported_pixel_score(truth,truth,fg,support,prediction,rgb_aggregation='mean-pixel-credit')['score']==0




@pytest.mark.parametrize('scale',[0,-1,float('nan'),float('inf')])
def test_invalid_rgb_scale_rejected(scale):
    rgb=np.zeros((1,1,3),np.uint8);mask=np.ones((1,1),bool)
    with pytest.raises(ValueError,match='scale'):supported_pixel_score(rgb,rgb,mask,mask,mask,rgb_scale=scale)
