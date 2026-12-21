from copy import deepcopy
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_reconstruction import supported_arctic_hybrid as m
from caesrbench.tasks.d2_reconstruction import arctic_object_marker_adapter as adapter
from caesrbench.tasks.d2_reconstruction.supported_markers import _compare


def fixture():
    tetra = np.array([[.1, 0., 0.], [.2, 0., 0.], [.1, .1, 0.], [.1, 0., .1]])
    faces = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]])
    vertices = np.r_[tetra, tetra+[0., 0., .2]]
    asset = dict(scene={'meshes': [dict(vertices=vertices.tolist(), triangles=np.r_[faces, faces+4].tolist())]},
                 rig=dict(backend='linear-blend-skinning-v1', joints=[
                     dict(name='base', parent=-1, kind='fixed', rest=np.eye(4).tolist()),
                     dict(name='hinge', parent=0, kind='revolute', rest=np.eye(4).tolist(), axis=[0, 0, -1])],
                     weights=[[1, 0]]*4+[[0, 1]]*4))
    binding = dict(target_id='t_object', asset_id='a', asset_sha256=asset_digest(asset),
                   times=[0., 1.], translations=[[0., 0., 0.], [.1, .2, 0.]],
                   quaternions=[[1., 0., 0., 0.]]*2, joints={'hinge': [0., .5]})
    geometry = adapter.prepare_object_geometry(asset)
    layout = {name: dict(part='base' if i < 4 else 'hinge', position_m=[.15, .025, .025 if i < 4 else .225])
              for i, name in enumerate(m.MARKERS)}
    calibration = adapter.calibrate_released_layout(geometry, layout)
    rows = [dict(id=f'{i}-{name}', marker_id=name, target_id='t_object', time=t, uncertainty_m=0.,
                 position_world_m=adapter.predict_object_marker_centers(geometry, binding, t, calibration)[name].tolist())
            for i, t in enumerate([0., .2, 1.]) for name in m.MARKERS]
    pairs = [dict(id=name, start='0-'+name, end='2-'+name) for name in m.MARKERS]
    return asset, binding, calibration, rows, pairs


def test_exact_geometry_adapter_is_perfect_and_reports_nominal_units():
    asset, binding, calibration, rows, pairs = fixture()
    predictions, failures = m.object_predictions({'bindings': [binding]}, {'a': asset}, rows, calibration)
    score = _compare(rows, predictions, pairs, {'t_object': 1.}, .03, .2)
    assert not failures and score['motion']['score'] == score['temporal']['score'] == 1.
    assert score['motion']['units'] == 'metres'


def test_missing_object_stays_in_every_observation_and_pair_denominator():
    _, _, calibration, rows, pairs = fixture()
    predictions, _ = m.object_predictions({'bindings': []}, {}, rows, calibration)
    score = _compare(rows, predictions, pairs, {'t_object': 1.}, .03, .2)
    assert score['motion']['score'] == score['temporal']['score'] == 0.
    assert score['motion']['required_records'] == 27 and score['temporal']['required_records'] == 9


def test_inactive_endpoints_get_zero_in_dependent_secants():
    asset, binding, calibration, rows, pairs = fixture()
    binding['active_intervals'] = [[0., .3]]
    predictions, _ = m.object_predictions({'bindings': [binding]}, {'a': asset}, rows, calibration)
    score = _compare(rows, predictions, pairs, {'t_object': 1.}, .03, .2)
    assert score['motion']['available_predictions'] == 18
    assert score['temporal']['score'] == 0.


def test_undefined_hinge_part_preserves_base_and_penalizes_hinge():
    asset, binding, calibration, rows, pairs = fixture()
    mesh = asset['scene']['meshes'][0]
    for v in mesh['vertices'][4:]:
        v[2] = .2
    binding['asset_sha256'] = asset_digest(asset)
    predictions, failures = m.object_predictions({'bindings': [binding]}, {'a': asset}, rows, calibration)
    assert set(failures) == {'hinge'} and len(predictions) == 12
    score = _compare(rows, predictions, pairs, {'t_object': 1.}, .03, .2)
    assert score['motion']['score'] == pytest.approx(4/9)
    assert score['temporal']['score'] == pytest.approx(4/9)


def test_wrong_asset_digest_rejected():
    asset, binding, calibration, rows, _ = fixture()
    binding['asset_sha256'] = '0'*64
    with pytest.raises(ValueError, match='digest'):
        m.object_predictions({'bindings': [binding]}, {'a': asset}, rows, calibration)


def test_duplicate_object_binding_rejected():
    asset, binding, calibration, rows, _ = fixture()
    with pytest.raises(ValueError, match='Duplicate'):
        m.object_predictions({'bindings': [binding, binding]}, {'a': asset}, rows, calibration)


def test_root_local_translation_gauge_leaves_nominal_predictions_unchanged():
    asset, binding, calibration, rows, _ = fixture()
    baseline, _ = m.object_predictions({'bindings': [binding]}, {'a': asset}, rows, calibration)
    moved, motion = deepcopy(asset), deepcopy(binding)
    shift = np.array([.03, -.07, .04])
    for mesh in moved['scene']['meshes']:
        mesh['vertices'] = (np.asarray(mesh['vertices'])+shift).tolist()
    rest = np.eye(4); rest[:3, 3] = shift
    moved['rig']['joints'][1]['rest'] = rest.tolist()
    motion['translations'] = (np.asarray(motion['translations'])-shift).tolist()
    motion['asset_sha256'] = asset_digest(moved)
    predictions, _ = m.object_predictions({'bindings': [motion]}, {'a': moved}, rows, calibration)
    for key in baseline:
        np.testing.assert_allclose(predictions[key], baseline[key], atol=1e-14)


def test_offset_motion_penalty_uses_declared_scale_and_zero_deadband():
    _, _, _, rows, pairs = fixture()
    predictions = {r['id']: np.asarray(r['position_world_m'])+[.03, 0., 0.] for r in rows}
    scores = _compare(rows, predictions, pairs, {'t_object': 1.}, .03, .2)
    assert scores['motion']['score'] == pytest.approx(.5)
    assert scores['temporal']['score'] == pytest.approx(1.)


def test_retained_pairs_bridge_public_gaps_with_actual_dt():
    nominal = {'records': [dict(id=f'{i}-{name}', target_id='t_object', marker_id=name, time=i/30,
                               split='public' if i % 5 == 0 else 'heldout')
                            for i in range(76) for name in m.MARKERS]}
    records, pairs = m.retained_object_inventory(nominal)
    assert len(records) == 540 and len(pairs) == 531
    lookup = {r['id']: r for r in records}
    assert any(lookup[p['end']]['time']-lookup[p['start']]['time'] == pytest.approx(2/30) for p in pairs)
    nominal['records'].pop(10)
    with pytest.raises(ValueError):
        m.retained_object_inventory(nominal)


def component(target, score, count):
    return dict(per_target={target: dict(reference_supported=True, score=score, required_records=count,
                                        available_predictions=count, missing_predictions=0, prediction_coverage=1.)})


def test_target_credit_equal_thirds_not_raw_pixels_metres_or_record_counts():
    image, obj = {}, {}
    for key in ('motion', 'temporal'):
        image[key] = component('t_left', .3, 13)
        image[key]['per_target'].update(component('t_right', .6, 20)['per_target'])
        obj[key] = component('t_object', .9, 540)
    result = m.combine_components(image, obj)
    assert result['motion']['score'] == pytest.approx(.6)
    assert result['motion']['per_target']['t_left']['units'] == 'pixels'
    assert result['motion']['per_target']['t_object']['units'] == 'metres'
    image['motion']['per_target']['t_left'].update(reference_supported=False, score=None)
    assert m.combine_components(image, obj)['motion']['score'] is None


def test_public_convention_has_only_static_calibration_not_observation_trajectories():
    _, _, calibration, _, _ = fixture()
    public = m.public_convention(calibration, 'a'*64)
    assert public['physical_marker_attachment_claim'] is False
    assert public['metric_deadband_m'] == 0.
    assert not {'records', 'times', 'positions_world_m', 'temporal_pairs'} & set(public)


def test_reference_checksum_fails_before_any_untrusted_contents(tmp_path):
    (tmp_path/'reference.json').write_text('{}')
    with pytest.raises(ValueError, match='checksum'):
        m.validate_arctic_hybrid_reference(tmp_path, case_dir=tmp_path, reference_sha256='0'*64)


@pytest.fixture
def real_package(tmp_path):
    source = Path(__file__).resolve().parents[2]/'artifacts/d2_3/current/case'
    if not (source/'private/arctic_hybrid/reference.json').is_file():
        pytest.skip('Current licensed ARCTIC package not installed')
    case, root = tmp_path/'case', tmp_path/'reference'
    (case/'public').mkdir(parents=True); (case/'private').mkdir()
    for name in ('scene_contract.json', 'observations.json', 'object_fiducials.json'):
        shutil.copyfile(source/'public'/name, case/'public'/name)
    shutil.copyfile(source/'private/scoring.json', case/'private/scoring.json')
    (case/'private/supported_images').symlink_to(source/'private/supported_images', target_is_directory=True)
    shutil.copytree(source/'private/arctic_hybrid', root)
    return root, case


def test_real_reference_recomputes_layout_and_all_nominal_observations(real_package):
    root, case = real_package
    result = m.validate_arctic_hybrid_reference(root, case_dir=case, reference_sha256=m.file_sha(root/'reference.json'))
    assert len(result['records']) == 540 and len(result['temporal_pairs']) == 531
    assert result['physical_attachment_claim'] is False


@pytest.mark.parametrize('mutation', ['policy', 'offset', 'pair', 'time', 'public', 'adapter'])
def test_real_reference_rejects_rehashed_semantic_changes(real_package, mutation):
    root, case = real_package
    ref = json.loads((root/'reference.json').read_text())
    if mutation == 'policy':
        path = case/'private/scoring.json'; data = json.loads(path.read_text())
        data['image_motion_policy']['temporal_pairs'].pop()
        path.write_text(json.dumps(data))
    elif mutation == 'offset':
        path = root/'calibration.json'; data = json.loads(path.read_text())
        data['markers']['Bottom1']['offset_m'][0] += .01
        path.write_text(json.dumps(data)); ref['calibration']['sha256'] = m.file_sha(path)
    elif mutation == 'pair':
        ref['temporal_pairs'].pop()
    elif mutation == 'time':
        ref['records'][0]['time'] += .001
    elif mutation == 'public':
        path = case/'public/object_fiducials.json'; data = json.loads(path.read_text())
        data['calibration']['markers']['Bottom1']['offset_m'][0] += .01
        path.write_text(json.dumps(data))
    elif mutation == 'adapter':
        ref['adapter_sha256'] = '0'*64
    (root/'reference.json').write_text(json.dumps(ref))
    with pytest.raises(ValueError):
        m.validate_arctic_hybrid_reference(root, case_dir=case, reference_sha256=m.file_sha(root/'reference.json'))
