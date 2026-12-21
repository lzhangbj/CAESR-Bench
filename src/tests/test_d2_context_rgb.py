"""Context pixels require static ownership, fixed support and explicit review."""
import hashlib
import numpy as np
from PIL import Image
import pytest
from caesrbench.tasks.d2_reconstruction import supported_context_rgb as rgb


def test_pixel_credit_no_color_floor_and_no_ownership_credit():
    truth=np.full((5,5,3),128,np.uint8);mask=np.ones((5,5),bool)
    assert rgb.context_pixel_credit(truth,truth,mask,mask)['score']==1
    assert rgb.context_pixel_credit(truth,np.zeros_like(truth),mask,mask)['score']<1e-7
    assert rgb.context_pixel_credit(truth,truth,mask,np.zeros_like(mask))['score']==0
    half=mask.copy();half[:2]=False
    assert rgb.context_pixel_credit(truth,truth,mask,half)['score']==pytest.approx(.6)


def test_pixel_mean_is_not_kernel_of_mean_error():
    truth=np.zeros((2,1,3),np.uint8);pred=truth.copy();pred[1]=255;mask=np.ones((2,1),bool)
    assert rgb.context_pixel_credit(truth,pred,mask,mask)['score']==pytest.approx(.5)


def test_polygon_rounding_and_exact_boundary_erosion():
    polygon=[[1.2,1.2],[7.2,1.2],[7.2,7.2],[1.2,7.2]]
    a=rgb.polygon_mask(polygon,9,9,0);b=rgb.polygon_mask(polygon,9,9,1)
    assert a.sum()==49 and b.sum()==25
    assert b[2,2] and not b[1,1]
    assert rgb.polygon_mask([[0,0],[8,0],[8,8],[0,8]],9,9,1).sum()==49
    with pytest.raises(ValueError):rgb.polygon_mask([[0,0],[8,8],[0,8],[8,0]],9,9,0)
    with pytest.raises(ValueError):rgb.polygon_mask(polygon,9,9,1.5)


def scene(z):
    vertices=[[-1,-1,z],[1,-1,z],[1,1,z],[-1,1,z]]
    return dict(meshes=[dict(vertices=vertices,triangles=[[0,1,2],[0,2,3]])])


def test_static_ownership_respects_actor_occlusion_and_absent_context():
    camera=dict(width=20,height=20,fx=10,fy=10,cx=10,cy=10,world_from_camera=np.eye(4).tolist())
    contract=dict(context=scene(4),targets=[dict(target_id='actor',asset_id='asset')])
    assets={'asset':dict(scene=scene(2))};state={'targets':{'actor':dict(vertices=scene(2)['meshes'][0]['vertices'])}}
    assert not rgb.static_context_ownership(state,assets,contract,camera).any()
    state['targets']={};visible=rgb.static_context_ownership(state,assets,contract,camera)
    assert visible.any() and visible[10,10]
    assert not rgb.static_context_ownership(state,assets,{**contract,'context':None},camera).any()


def test_incomplete_review_never_renders(monkeypatch):
    monkeypatch.setattr(rgb,'validate_context_rgb_reference',lambda *a,**k:dict(complete=False,pending_cells=['one']))
    def render(*a,**k):raise AssertionError('Unreviewed reference must not render')
    result=rgb.evaluate_context_rgb({}, {},{}, {},evidence_root='.',case_sha256='0'*64,scoring={},renderer=render)
    assert not result['available'] and result['score'] is None and result['rendered_views']==0


def test_equal_six_cells_and_missing_geometry_stays_zero(tmp_path,monkeypatch):
    truth=np.full((4,4,3),100,np.uint8);support=np.ones((4,4),bool)
    def file(name,array):
        path=tmp_path/name;Image.fromarray(array).save(path)
        return dict(path=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    image=file('rgb.png',truth);mask=file('support.png',support.astype(np.uint8)*255)
    cells=[dict(id=str(i),camera_id=str(i),native_class=18+i%3,scan_timestamp_micros=i//3,image=image,support=mask) for i in range(6)]
    views=[dict(camera_id=str(i),camera={'id':str(i),'height':4,'width':4},time=i) for i in range(6)]
    monkeypatch.setattr(rgb,'validate_context_rgb_reference',lambda *a,**k:dict(complete=True,views=views))
    monkeypatch.setattr(rgb,'evaluate_animation',lambda *a:{})
    monkeypatch.setattr(rgb,'rendering_policy',lambda *a:dict(device='CUDA'))
    monkeypatch.setattr(rgb,'static_context_ownership',lambda s,a,c,camera:support if camera['id']!='5' else np.zeros_like(support))
    def renderer(jobs,**kwargs):return [truth for job in jobs]
    result=rgb.evaluate_context_rgb({}, {},{}, dict(cells=cells),evidence_root=tmp_path,case_sha256='0'*64,scoring={},renderer=renderer)
    assert result['score']==pytest.approx(5/6) and result['records'][-1]['score']==0
