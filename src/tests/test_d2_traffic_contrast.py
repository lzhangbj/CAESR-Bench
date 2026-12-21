"""Lane discrimination and complete expanded-scene render evidence."""
from copy import deepcopy
import json

import numpy as np
from PIL import Image
import pytest

from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import lane_contrast_score


@pytest.mark.parametrize('with_context', [False, True])
@pytest.mark.parametrize('near_clip', [False, True])
def test_combined_ownership_preserves_occlusion_extras_and_near_clipping(with_context, near_clip):
    from caesrbench.tasks.d2_common.evaluation import instance_masks
    from caesrbench.tasks.d2_reconstruction.supported_context_rgb import static_context_ownership
    from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import scene_ownership
    vertices = {'known': [[-.8,-.6,2.],[.8,-.6,2.],[0.,.9,2.]],
                'extra_actor': [[-.2,-.5,-.1 if near_clip else 1.],[.8,-.5,1.],[.3,.5,1.]]}
    assets = {k:dict(scene=dict(meshes=[dict(vertices=v,triangles=[[0,1,2]])])) for k,v in vertices.items()}
    state = dict(targets={k:dict(vertices=v) for k,v in vertices.items()})
    context = dict(meshes=[dict(vertices=[[-4.,-4.,3.],[4.,-4.,3.],[4.,4.,3.],[-4.,4.,3.]],
                              triangles=[[0,1,2],[0,2,3]])]) if with_context else None
    contract = dict(context=context,targets=[dict(target_id=k,asset_id=k) for k in vertices])
    camera = dict(id='probe',fx=8.,fy=8.,cx=8.,cy=8.,skew=0.,distortion=[0.]*5,
                  width=16,height=16,world_from_camera=np.eye(4).tolist())
    before = deepcopy((state,assets,contract))
    expected_dynamic = instance_masks(state,assets,contract,camera)
    expected_static = static_context_ownership(state,assets,contract,camera)
    dynamic,static = scene_ownership(state,assets,contract,camera)
    assert set(dynamic)==set(vertices)
    assert all(np.array_equal(dynamic[k],expected_dynamic[k]) for k in dynamic)
    assert np.array_equal(static,expected_static)
    assert before==(state,assets,contract)
    assert any(mask.any() for mask in dynamic.values())
    assert static.any()==with_context


def test_native_box_replay_tolerance_cannot_hide_annotation_changes():
    from caesrbench.tasks.d2_reconstruction.supported_nominal_boxes import replay_rows_match
    rows = [dict(id='v0:1',time=1.,box=dict(center=[1,2,3]),
                 region_from_ego=np.eye(4).tolist(),center_region_m=[1.,2.,3.])]
    modified=deepcopy(rows); modified[0]['center_region_m'][1] += 2e-12
    assert replay_rows_match(modified, rows)
    modified[0]['center_region_m'][1] += 1e-8
    assert not replay_rows_match(modified, rows)
    for key, value in [('id','v1:1'),('time',1.000000000001),('box',dict(center=[1,2,3.000000000001]))]:
        modified=deepcopy(rows);modified[0][key]=value
        assert not replay_rows_match(modified,rows)


def test_lane_contrast_rejects_uniform_misplaced_and_missing_road_predictions():
    fg = np.zeros((16, 16), bool); fg[:4] = True
    road = np.zeros_like(fg); road[8:12] = True
    rgb = np.full((16, 16, 3), 40, np.uint8); rgb[fg] = 200
    own = np.ones_like(fg)
    assert lane_contrast_score(rgb, rgb, fg, road, own)['contrast_multiplier'] == 1
    flat = np.full_like(rgb, 200)
    assert lane_contrast_score(rgb, flat, fg, road, own)['contrast_credit'] == pytest.approx(1/16)
    wrong = np.full_like(rgb, 40); wrong[road] = 200
    assert lane_contrast_score(rgb, wrong, fg, road, own)['contrast_credit'] < 1e-4
    own[road] = False
    assert lane_contrast_score(rgb, rgb, fg, road, own)['contrast_multiplier'] == 0
    changed = rgb.copy(); changed[~(fg | road)] = 255
    assert lane_contrast_score(rgb, changed, fg, road, np.ones_like(fg))['contrast_multiplier'] == 1
    with pytest.raises(ValueError, match='Insufficient'):
        lane_contrast_score(flat, rgb, fg, road, own)


def test_preview_examples_preserve_qualified_dependencies():
    from caesrbench.runtime.d2_reconstruction_stages import public_interface
    text = public_interface('D2.5')['interface/STATUS.md'].decode()
    assert 'PYTHONPATH=/public/interface:/opt/vendor python3' in text
    assert 'PYTHONPATH=/public/interface python' not in text


def test_contrast_policy_is_separate_from_historical_scene_policy():
    from test_d2_traffic_observable_scene import scene
    from caesrbench.tasks.d2_reconstruction.supported_policy import (
        make_policy, public_policy, validate_policy, TRAFFIC_SCENE_VERSION,
        TRAFFIC_SCENE_CONTRAST_VERSION)
    contract, _, _ = scene()
    contract.update(renderer='blender-cycles-v1', render_settings=dict(
        device='CUDA', samples=64, cpu_threads=2, denoise=False, view_transform='Standard'))
    old = make_policy(contract, dict(weights={}), version=TRAFFIC_SCENE_VERSION)
    new = make_policy(contract, dict(weights={}), version=TRAFFIC_SCENE_CONTRAST_VERSION)
    assert 'lane_contrast' not in old['scene_appearance_policy']
    assert old['weights'] == new['weights']
    validate_policy(new, public_policy(new), contract)
    new['scene_appearance_policy']['lane_contrast']['minimum_road_pixels'] = 1
    with pytest.raises(ValueError, match='scene_appearance_policy'):
        validate_policy(new, public_policy(new), contract)


def test_render_admission_requires_all_scene_views_without_discarded_actor_rgb(tmp_path, monkeypatch):
    from caesrbench.runtime import d2_reconstruction_release as release
    from caesrbench.tasks.d2_reconstruction import traffic_scene_appearance as appearance
    def write(name, value):
        path = tmp_path/name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value)); return path
    def record(path):
        return dict(path=path.name, sha256=release.file_record(path)['sha256'])
    camera = dict(id='actor',fx=2.,fy=2.,cx=1.,cy=1.,skew=0.,distortion=[0.]*5,
                  world_from_camera=np.eye(4).tolist(),width=2,height=2)
    other = dict(camera, id='static')
    images = write('private/images.json', dict(views=[dict(camera=camera,masks=[{}],occlusions=[])]))
    reference = write('private/scene.json', {})
    write('public/scene_contract.json', {}); write('public/observations.json', [])
    monkeypatch.setattr(appearance, 'validate_reference', lambda *a, **kw: dict(
        complete=True, views={'static':dict(camera={k:v for k,v in other.items() if k!='id'})}))
    settings = dict(device='CUDA',samples=64,cpu_threads=2,denoise=False,view_transform='Standard')
    policy = dict(images=record(images),scene_appearance=record(reference),render_settings=settings)
    rows = []
    for cam in (camera, other):
        p = tmp_path/(cam['id']+'.png'); Image.fromarray(np.zeros((2,2,3),np.uint8)).save(p)
        rows.append(dict(camera=cam,width=2,height=2,image=p.name,sha256=release.file_record(p)['sha256']))
    proof = dict(device='CUDA',blender_version='4.5.3',settings=settings,jobs=2)
    receipt = write('receipt.json',dict(proof=dict(proof,jobs=1),views=rows[1:]))
    assert len(release._supported_render_images({'batch':receipt},['batch'],policy,tmp_path)) == 1
    write('receipt.json',dict(proof=proof,views=rows))
    with pytest.raises(ValueError,match='inventory differs'):
        release._supported_render_images({'batch':receipt},['batch'],policy,tmp_path)
    write('receipt.json',dict(proof=dict(proof,jobs=1),views=rows[:1]))
    with pytest.raises(ValueError,match='inventory differs'):
        release._supported_render_images({'batch':receipt},['batch'],policy,tmp_path)


@pytest.mark.parametrize('component', ['boxes', 'lidar'])
def test_associated_measurements_preserve_scores_without_compiling_unmeasured_actors(tmp_path, monkeypatch, component):
    from caesrbench.domains.animated_scene import evaluate_animation
    if component == 'boxes':
        from test_d2_nominal_boxes import fixture, score
        from caesrbench.tasks.d2_reconstruction import supported_nominal_boxes as module
        capture,assets,reference,case_sha=fixture(tmp_path)
        run=lambda: score(tmp_path,capture,assets,reference,case_sha)
    else:
        from test_d2_nominal_lidar import fixture, score
        from caesrbench.tasks.d2_reconstruction import supported_nominal_lidar as module
        capture,assets,reference=fixture(tmp_path)
        run=lambda: score(tmp_path,capture,assets,reference)
    extra=deepcopy(capture['bindings'][0]);extra['target_id']='unreviewed'
    capture['bindings'].append(extra)
    original=deepcopy(capture);compiled=[]
    def measured(c,a,t):
        compiled.append({b['target_id'] for b in c['bindings']})
        return evaluate_animation(c,a,t)
    monkeypatch.setattr(module,'evaluate_animation',measured)
    optimized=run()
    assert compiled and all('unreviewed' not in ids for ids in compiled)
    monkeypatch.setattr(module,'evaluate_animation',lambda c,a,t: evaluate_animation(capture,a,t))
    assert run()==optimized
    assert capture==original


@pytest.mark.parametrize('extra_occluder', [False, True])
def test_interaction_only_preserves_legacy_depth_score(tmp_path, monkeypatch, extra_occluder):
    from caesrbench.tasks.d2_reconstruction import supported_visual as module
    vertices={k:[[-2.,-2.,z],[2.,-2.,z],[0.,2.,z]] for k,z in [('front',2.),('back',3.)]}
    if extra_occluder:vertices['extra']=[[-2.,-2.,1.],[2.,-2.,1.],[0.,2.,1.]]
    state=dict(targets={k:dict(vertices=v) for k,v in vertices.items()})
    assets={k:dict(scene=dict(meshes=[dict(vertices=v,triangles=[[0,1,2]])])) for k,v in vertices.items()}
    contract=dict(context=None,targets=[dict(target_id=k,asset_id=k) for k in vertices])
    camera=dict(fx=2.,fy=2.,cx=2.,cy=2.,world_from_camera=np.eye(4).tolist())
    Image.fromarray(np.zeros((4,4,3),np.uint8)).save(tmp_path/'photo.png')
    Image.fromarray(np.full((4,4),255,np.uint8)).save(tmp_path/'support.png')
    view=dict(camera_id='view',camera=camera,time=0.,image='photo.png',masks=[],
        occlusions=[dict(front_actor='front',actors=['front','back'],support='support.png',review_record_id='r')])
    manifest=dict(views=[view]); calls=[]
    monkeypatch.setattr(module,'evaluate_animation',lambda *a: state)
    monkeypatch.setattr(module,'rendering_policy',lambda *a: dict(device='CUDA'))
    monkeypatch.setattr(module,'rgb_aggregation',lambda *a: 'credit-of-mean-error')
    scoring=dict(target_weights={'front':1.},calibration_status='test')
    def render(jobs,**kwargs):
        calls.append(len(jobs));return [np.zeros((4,4,3),np.uint8) for _ in jobs]
    legacy=module.evaluate_visual({},assets,contract,manifest,tmp_path,scoring,renderer=render)[1]
    assert calls==[1]
    assert module.evaluate_interactions({},assets,contract,manifest,tmp_path)==legacy
    assert (legacy['score']==0.) if extra_occluder else (legacy['score']>0.)


def test_motion_binding_validation_keeps_full_asset_boundary_without_quadratic_rechecks(tmp_path, monkeypatch):
    from test_d2_nominal_lidar import fixture
    from caesrbench.tasks.d2_reconstruction import supported_motion_diagnostics as module
    capture,assets,_=fixture(tmp_path)
    assets['unused']=deepcopy(assets['cube'])
    full_validate=module.validate_capture;calls=[]
    def counted(c,contract,a):
        calls.append(set(a));return full_validate(c,contract,a)
    monkeypatch.setattr(module,'validate_capture',counted)
    actual=module._bindings(capture,assets)
    assert calls==[{'cube'}]*len(capture['bindings'])
    monkeypatch.setattr(module,'validate_capture',lambda c,contract,a: full_validate(c,contract,assets))
    assert module._bindings(capture,assets)==actual
    # Even an unreferenced malformed asset must still fail the initial boundary.
    assets['unused']['sha256']='0'*64
    with pytest.raises(ValueError):module._bindings(capture,assets)


def test_motion_binding_validation_rejects_unknown_asset(tmp_path):
    from test_d2_nominal_lidar import fixture
    from caesrbench.tasks.d2_reconstruction.supported_motion_diagnostics import _bindings
    capture,assets,_=fixture(tmp_path);capture['bindings'][0]['asset_id']='missing'
    with pytest.raises(ValueError,match='incorrect asset'):_bindings(capture,assets)
