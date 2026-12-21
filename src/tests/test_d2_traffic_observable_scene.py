"""Open scene inventory and frozen balanced appearance behavior."""
from copy import deepcopy
import json

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.reconstruction_capture import validate_reconstruction, materialize_reconstruction
from caesrbench.domains.reconstruction_sdk import Reconstruction, initial_context
from caesrbench.domains.traffic_scene_scope import make_scope
from caesrbench.tasks.d2_reconstruction.synthetic import specification
from caesrbench.tasks.d2_reconstruction.supported_policy import (
    TRAFFIC_SCENE_VERSION, TRAFFIC_FIVE_VERSION, make_policy, public_policy, validate_policy,
)
from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import (
    VERSION, aggregate_records, digest, inventory_digest, validate_reference, evaluate_appearance,
)
from caesrbench.tasks.d2_reconstruction.supported_visual import supported_pixel_score


def scene():
    templates, contract, _, _, _ = specification('D2.1')
    contract.update(task_id='D2.5')
    contract.pop('motion_policy', None)
    contract['reconstruction'].update(context_mode='reconstruct', context_bounds=dict(min=[-30., -30., -3.], max=[30., 30., 10.]))
    contract['context'] = None
    contract['scene_scope'] = make_scope('a0')
    assets = deepcopy(templates)
    assets['extra_cyclist'] = deepcopy(templates['a0'])
    reconstruction = Reconstruction(contract['interval'], assets, initial_context(contract, assets))
    for tid, aid in [('t0', 'a0'), ('extra_cyclist', 'extra_cyclist')]:
        reconstruction.animation.register_rigid_motion(tid, aid, contract['interval'],
            [[0, 0, 0], [1, 0, 0]], [[1, 0, 0, 0]]*2)
    # Use the fixture's declared target identity, independently of its spelling.
    reconstruction.animation.capture['bindings'][0]['target_id'] = contract['targets'][0]['target_id']
    return contract, templates, reconstruction.to_capture()


def test_extra_actors_survive_validation_materialization_and_playback():
    from caesrbench.domains.animated_scene import evaluate_animation
    contract, templates, submitted = scene()
    before = deepcopy(contract)
    assets, animation, effective = materialize_reconstruction(submitted, contract, templates)
    assert contract == before
    assert effective['targets'][-1]['target_id'] == 'extra_cyclist'
    state = evaluate_animation(animation, assets, contract['interval'][0], contract=effective)
    assert 'extra_cyclist' in state['targets']


def test_scene_can_contain_more_than_five_active_actors():
    contract, templates, submitted = scene()
    for i in range(7):
        aid = f'extra_actor{i}'
        submitted['assets'][aid] = deepcopy(submitted['assets']['extra_cyclist'])
        binding = deepcopy(submitted['animation']['bindings'][-1])
        binding.update(target_id=aid, asset_id=aid)
        submitted['animation']['bindings'].append(binding)
    assets, animation, effective = materialize_reconstruction(submitted, contract, templates)
    from caesrbench.domains.animated_scene import evaluate_animation
    assert len(evaluate_animation(animation, assets, contract['interval'][0], contract=effective)['targets']) == 9


def test_old_contract_does_not_silently_allow_extra_actors():
    contract, templates, submitted = scene(); contract.pop('scene_scope')
    with pytest.raises(ValueError, match='inventory'):
        validate_reconstruction(submitted, contract, templates)


@pytest.mark.parametrize('defect', ['identity', 'asset_alias', 'unbound_asset', 'oversize', 'extra_camera', 'actor_budget'])
def test_open_inventory_stays_bounded(defect):
    contract, templates, submitted = scene()
    if defect == 'identity':
        submitted['animation']['bindings'][-1]['target_id'] = '__context'
    elif defect == 'asset_alias':
        submitted['animation']['bindings'][-1]['asset_id'] = 'a0'
    elif defect == 'unbound_asset':
        submitted['assets']['extra_unused'] = deepcopy(submitted['assets']['extra_cyclist'])
    elif defect == 'actor_budget':
        contract['scene_scope']['max_actors'] = 1
    else:
        asset = submitted['assets']['extra_cyclist']
        if defect == 'oversize':
            for mesh in asset['scene']['meshes']:
                mesh['vertices'] = [[x*1000, y, z] for x,y,z in mesh['vertices']]
        else:
            asset['scene']['environment']['strength'] += 1
        asset['sha256'] = asset_digest(asset)
        submitted['animation']['bindings'][-1]['asset_sha256'] = asset['sha256']
    with pytest.raises(ValueError):
        validate_reconstruction(submitted, contract, templates)


def appearance_inventory():
    return dict(actors=['a', 'b'], static_regions={'road':['near','far'], 'marking':['crosswalk']}, cells=[
        dict(id='a1',kind='dynamic',actor_id='a'), dict(id='a2',kind='dynamic',actor_id='a'),
        dict(id='b1',kind='dynamic',actor_id='b'),
        dict(id='near1',kind='static',category='road',region_id='near'),
        dict(id='near2',kind='static',category='road',region_id='near'),
        dict(id='far1',kind='static',category='road',region_id='far'),
        dict(id='marking1',kind='static',category='marking',region_id='crosswalk')])


def test_balancing_is_per_actor_then_per_category_and_region_not_pixels_or_rows():
    reference = appearance_inventory()
    values = [1., 1., 0., 1., 1., 0., 0.]
    rows = [dict(id=c['id'],score=s) for c,s in zip(reference['cells'], values)]
    result = aggregate_records(rows, reference)
    assert result['dynamic_score'] == .5
    assert result['static_score'] == .25
    assert result['score'] == .375
    assert result['region_scores']['road'] == {'near':1.,'far':0.}
    with pytest.raises(ValueError, match='obligation'):
        aggregate_records(rows[:-1], reference)
    with pytest.raises(ValueError, match='obligation'):
        aggregate_records([*rows, rows[0]], reference)


def test_missing_content_overcoverage_and_unsupported_pixels():
    rgb = np.full((10,10,3),128,np.uint8)
    foreground = np.zeros((10,10),bool); foreground[2:5,2:5] = True
    support = np.zeros_like(foreground); support[1:8,1:8] = True
    def score(pred):
        return supported_pixel_score(rgb,rgb,foreground,support,pred,rgb_aggregation='mean-pixel-credit')['score']
    assert score(foreground) == 1
    assert score(np.zeros_like(foreground)) == 0
    pred = foreground.copy(); pred[0,:] = True
    assert score(pred) == 1
    pred[6,6] = True
    assert score(pred) < 1


def test_candidate_metric_supports_any_audited_actor_count_and_discloses_weight_change():
    contract, templates, _ = scene()
    contract.update(renderer='blender-cycles-v1',render_settings=dict(device='CUDA',samples=64,cpu_threads=2,denoise=False,view_transform='Standard'))
    policy = make_policy(contract, dict(weights={}), version=TRAFFIC_SCENE_VERSION)
    validate_policy(policy, public_policy(policy), contract)
    assert policy['weights']['appearance'] == .3
    assert policy['weights']['context'] == .1
    assert policy['scene_appearance_policy']['dynamic_weight'] == .5
    assert policy['target_weights'] == {t['target_id']:1/len(contract['targets']) for t in contract['targets']}
    with pytest.raises(ValueError, match='five'):
        make_policy(contract, dict(weights={}), version=TRAFFIC_FIVE_VERSION)
    changed=deepcopy(policy); changed['scene_appearance_policy']['dynamic_weight']=.9
    with pytest.raises(ValueError, match='scene_appearance_policy'):
        validate_policy(changed, public_policy(changed), contract)


@pytest.fixture
def appearance_reference(tmp_path):
    import hashlib
    from PIL import Image
    tmp_path = tmp_path/'private'
    tmp_path.mkdir()
    def record(path):
        return dict(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    def write(name, data):
        path=tmp_path/name; path.write_text(json.dumps(data)); return record(path)
    rgb=tmp_path/'rgb.png'; Image.fromarray(np.zeros((8,8,3),np.uint8)).save(rgb)
    mask=tmp_path/'mask.png'; fg=np.zeros((8,8),np.uint8);fg[4,4]=255;Image.fromarray(fg).save(mask)
    actor_mask=tmp_path/'actor.png'; dyn=np.zeros((8,8),np.uint8);dyn[2,2]=255;Image.fromarray(dyn).save(actor_mask)
    static_support=tmp_path/'static-support.png';Image.fromarray(fg|dyn).save(static_support)
    bounds=dict(min=[-10.,-10.,-10.],max=[10.,10.,10.])
    contract=dict(task_id='D2.5',interval=[0.,2.],targets=[dict(target_id='v0')],
                  reconstruction=dict(context_bounds=bounds))
    observations=[dict(stream_id='c1',time=0.,sha256='different-public-photo')]
    camera=dict(id='c1_hidden',stream_id='c1',time=1.,width=8,height=8,fx=2.,fy=2.,cx=4.,cy=4.,skew=0.,
                distortion=[0.]*5,world_from_camera=np.eye(4).tolist())
    views=write('views.json',{'c1_hidden':dict(camera=camera,image=record(rgb))})
    pool=tmp_path/'pool.npz';np.savez(pool,points_world_m=np.array([[0.,0.,4.]]),semantic_class=np.array([18]),target_index=np.array([1]))
    evidence=write('evidence.json',dict(region_bounds=bounds,source_records=[0],source_pool=record(pool)))
    review=write('review.json',dict(polygon=[[0,0],[7,0],[7,7],[0,7]],uncertainty_px=0,visible_static_confirmed=True))
    status=dict(status='accepted',reviewer='Test fixture',evidence=review)
    ref=dict(version=VERSION,task_id='D2.5',actors=['v0'],static_regions={'18':['r0']},
        region_bounds=bounds,public_observations_sha256=digest(observations),recorded_views=views,
        cells=[dict(id='dynamic',kind='dynamic',actor_id='v0',camera_id='c1_hidden',foreground=record(actor_mask),support=record(actor_mask),review=status),
               dict(id='static',kind='static',category='18',region_id='r0',camera_id='c1_hidden',
                    foreground=record(mask),support=record(static_support),in_region_evidence=evidence,review=deepcopy(status))])
    ref['inventory_sha256']=inventory_digest(ref)
    return tmp_path,contract,observations,ref


def test_reference_requires_frozen_support_and_same_camera_withheld_times(appearance_reference):
    root,contract,observations,ref=appearance_reference
    assert validate_reference(ref,root,contract=contract,observations=observations)['complete']
    ref['cells'].pop()
    with pytest.raises(ValueError,match='frozen'):
        validate_reference(ref,root,contract=contract,observations=observations)
    ref['inventory_sha256']=inventory_digest(ref)
    coverage=validate_reference(ref,root,contract=contract,observations=observations)
    assert not coverage['complete'] and coverage['missing_groups']==['18/r0']


def test_pending_region_cannot_silently_earn_credit_or_trigger_rendering(appearance_reference):
    root,contract,observations,ref=appearance_reference
    cell=ref['cells'][1];cell.update(foreground=None,support=None,review=dict(status='pending'))
    ref['inventory_sha256']=inventory_digest(ref)
    def never_render(*args,**kwargs):
        pytest.fail('Missing reference must be detected before rendering')
    report=evaluate_appearance(None,None,contract,ref,root=root,observations=observations,scoring={},renderer=never_render)
    assert not report['available'] and report['score'] is None
    assert report['coverage']['pending_cells']==['static']


def test_changed_reference_file_and_unverified_masks_are_rejected(appearance_reference):
    root,contract,observations,ref=appearance_reference
    ref['cells'][1]['review']['status']='pending'
    ref['inventory_sha256']=inventory_digest(ref)
    with pytest.raises(ValueError,match='Unverified'):
        validate_reference(ref,root,contract=contract,observations=observations)
    ref['cells'][1]['review']['status']='accepted';ref['inventory_sha256']=inventory_digest(ref)
    (root/'evidence.json').write_text('{}')
    with pytest.raises(ValueError,match='hash mismatch'):
        validate_reference(ref,root,contract=contract,observations=observations)


def test_recorded_view_cannot_become_a_public_time(appearance_reference):
    root,contract,observations,ref=appearance_reference
    observations[0]['time']=1.;ref['public_observations_sha256']=digest(observations)
    ref['inventory_sha256']=inventory_digest(ref)
    with pytest.raises(ValueError,match='withheld'):
        validate_reference(ref,root,contract=contract,observations=observations)


def test_visually_accepted_but_sparse_static_support_cannot_be_admitted(appearance_reference):
    import hashlib
    from caesrbench.tasks.d2_reconstruction.traffic_scene_admission import reference_admission
    root, contract, observations, ref = appearance_reference
    path = root/'reference.json'; path.write_text(json.dumps(ref))
    public = root.parent/'public'; public.mkdir()
    (public/'observations.json').write_text(json.dumps(observations))
    scoring = dict(scene_appearance=dict(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    coverage = validate_reference(ref, root, contract=contract, observations=observations)
    assert coverage['complete']  # Visibility review and evidence density are distinct.
    assert coverage['static_foreground_pixels'] == {'static': 1}
    with pytest.raises(ValueError, match='admission floor of 8'):
        reference_admission(root.parent, contract, scoring)


def test_recorded_camera_map_key_supplies_renderer_identity(appearance_reference, monkeypatch):
    import hashlib
    from caesrbench.tasks.d2_reconstruction import traffic_scene_appearance as module
    root, contract, observations, ref = appearance_reference
    path = root/ref['recorded_views']['path']
    views = json.loads(path.read_text())
    del views['c1_hidden']['camera']['id']
    path.write_text(json.dumps(views))
    ref['recorded_views']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    ref['inventory_sha256'] = inventory_digest(ref)
    monkeypatch.setattr(module, 'evaluate_animation', lambda *a: {})
    monkeypatch.setattr(module, 'scene_ownership', lambda *a: ({}, np.zeros((8, 8), bool)))
    rendered = []
    def renderer(jobs, **kwargs):
        rendered.extend(job['camera']['id'] for job in jobs)
        return [np.zeros((8, 8, 3), np.uint8) for job in jobs]
    report = evaluate_appearance(None, None, contract, ref, root=root, observations=observations,
        scoring=dict(render_settings={}, scales=dict(rgb=.1)), renderer=renderer)
    assert rendered == ['c1_hidden']
    assert report['available'] and report['score'] == 0.
    assert 'id' not in json.loads(path.read_text())['c1_hidden']['camera']


@pytest.mark.parametrize('defect', [None, 'actor', 'semantic', 'nonplanar', 'region', 'duplicate', 'extrapolation'])
def test_dense_ground_support_is_bounded_by_independent_measured_surface(defect):
    from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import local_ground_support
    points = np.array([[x, y, 0.] for x in np.linspace(15.3, 15.7, 7)
                       for y in np.linspace(-4.7, -4.3, 7)])
    pool = dict(points_world_m=points, semantic_class=np.full(len(points), 18),
                target_index=np.full(len(points), 5))
    records = list(range(len(points)))
    anchors = np.array([[15.4, -4.6, 0.], [15.6, -4.4, 0.]])
    camera = dict(width=128, height=128, fx=200., fy=200., cx=64., cy=64., skew=0.,
                  distortion=[0.]*5, world_from_camera=np.eye(4).tolist())
    camera['world_from_camera'][0][3] = 15.5
    camera['world_from_camera'][1][3] = -4.5
    camera['world_from_camera'][2][3] = -4.
    bounds = dict(min=[-5., -12., -3.], max=[40., 12., 6.])
    if defect == 'actor': pool['target_index'][0] = 0
    if defect == 'semantic': pool['semantic_class'][0] = 1
    if defect == 'nonplanar': points[0, 2] = .3
    if defect == 'region': points[0, 0] = 14.99
    if defect == 'duplicate': records[-1] = records[0]
    if defect == 'extrapolation': points[0, 0] = 16.
    if defect:
        with pytest.raises(ValueError):
            local_ground_support(pool, records, anchors, camera, bounds, [4, 1], 5)
    else:
        support, diagnostics = local_ground_support(pool, records, anchors, camera, bounds, [4, 1], 5)
        assert support[64, 64] and support.sum() > 8
        assert not support[:54].any() and not support[75:].any()
        assert diagnostics['source_points'] == 49
        assert diagnostics['residual_rms_m'] == 0.


def test_dense_support_cannot_be_smuggled_into_old_reference_version(appearance_reference):
    import hashlib
    from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import GROUND_SUPPORT_VERSION
    root, contract, observations, ref = appearance_reference
    cell = ref['cells'][1]; path = root/cell['in_region_evidence']['path']
    evidence = json.loads(path.read_text())
    evidence['surface_support'] = dict(version=GROUND_SUPPORT_VERSION, source_records=[0])
    path.write_text(json.dumps(evidence))
    cell['in_region_evidence']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    ref['inventory_sha256'] = inventory_digest(ref)
    with pytest.raises(ValueError, match='explicit reference version'):
        validate_reference(ref, root, contract=contract, observations=observations)


@pytest.mark.parametrize('defect', [None, 'baseline', 'bounds', 'correspondence', 'outside_photo'])
def test_static_triangulation_requires_in_region_multiview_evidence(tmp_path, defect):
    import hashlib
    from PIL import Image
    from caesrbench.tasks.d2_common.evaluation import project
    from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import triangulated_static_support
    def record(path):
        return dict(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    photo = tmp_path/'photo.png'; Image.fromarray(np.zeros((128, 128, 3), np.uint8)).save(photo)
    camera = dict(width=128, height=128, fx=100., fy=100., cx=64., cy=64., skew=0.,
                  distortion=[0.]*5, world_from_camera=np.eye(4).tolist())
    views = {}
    for name, x in [('left', -1.), ('right', 1.)]:
        c = deepcopy(camera); c['world_from_camera'][0][3] = x
        views[name] = dict(camera=c, image=record(photo))
    landmarks = [dict(observations=[dict(camera_id=name,
        xy=project(np.array([point]), view['camera'])[0][0].tolist()) for name, view in views.items()])
        for point in [[0., 0., 4.], [.8, 0., 4.], [0., .8, 4.]]]
    bounds = dict(min=[-5., -12., -3.], max=[40., 12., 6.])
    if defect == 'baseline': views['right']['camera']['world_from_camera'][0][3] = -.5
    if defect == 'bounds': bounds['max'][2] = 3.
    if defect == 'correspondence': landmarks[0]['observations'][1]['xy'][1] += 20
    if defect == 'outside_photo': landmarks[0]['observations'][1]['xy'][0] = -1
    path = tmp_path/'views.json'; path.write_text(json.dumps(views))
    evidence = dict(source_views=record(path), landmarks=landmarks)
    if defect:
        with pytest.raises(ValueError):
            triangulated_static_support(evidence, tmp_path, camera, bounds)
    else:
        mask, diagnostics = triangulated_static_support(evidence, tmp_path, camera, bounds)
        assert mask.sum() > 8 and not mask[:64].any() and not mask[85:].any()
        assert np.allclose(diagnostics[0]['world_m'], [0., 0., 4.])
