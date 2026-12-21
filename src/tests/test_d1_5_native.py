"""Native scoring behavior and isolation contracts, independent of source assets."""
import json
from pathlib import Path
import numpy as np
import pytest
from caesrbench.tasks.d1_5_street import scoring


def camera():
    return dict(id='i00', fx=20., fy=20., cx=8., cy=8., skew=0., distortion=[0]*5,
                world_from_camera=np.eye(4).tolist(), width=16, height=16)


def surface():
    c = camera()
    depth = np.full((16, 16), 5., np.float32)
    labels = np.tile(np.arange(16)%3, (16, 1)).astype(np.int16)
    return dict(depth=depth, position=scoring.backproject(depth, c), labels=labels,
                surface_valid=np.ones((16, 16), bool))


def test_requested_weights_and_arithmetic_mean():
    assert scoring.WEIGHTS == {'G': .5, 'A': .25, 'D': .25}
    assert scoring.aggregate(dict(G=1., A=1., D=1.)) == 100
    assert scoring.aggregate(dict(G=.25, A=1., D=1.)) == pytest.approx(62.5)
    assert scoring.aggregate(dict(G=1., A=.25, D=.25)) == pytest.approx(62.5)
    assert scoring.aggregate(dict(G=0., A=1., D=1.)) == 50
    assert scoring.aggregate(dict(G=1., A=0., D=1.)) == 75
    assert scoring.aggregate(dict(G=1., A=1., D=0.)) == 75
    assert scoring.aggregate(dict(G=0., A=0., D=0.)) == 0
    assert scoring.aggregate(dict(G=.0014752619571198275, A=.13948964839911718, D=0.)) == pytest.approx(3.561004307833921)
    for bad in (float('nan'), float('inf'), -1., 1.01, True):
        with pytest.raises(ValueError):
            scoring.aggregate(dict(G=bad, A=1., D=1.))
    with pytest.raises(ValueError):
        scoring.aggregate(dict(G=1., A=1.))


def test_rgb_uses_all_pixels_and_reports_regions_without_fitting():
    target = np.zeros((8, 8, 3))
    predicted = target.copy()
    predicted[:4] = 1
    observed = np.zeros((8, 8), bool)
    observed[4:] = True
    result = scoring.appearance(target, predicted, observed)
    assert result['rgb_mae'] == .5
    assert result['observed_rgb_mae'] == 0
    assert result['unobserved_rgb_mae'] == 1


def test_missing_depth_loses_credit_and_wrong_depth_is_monotone():
    target = np.ones((4, 4))*5
    valid = np.ones_like(target, bool)
    assert scoring.depth(target, target, valid)['score'] == 1
    assert scoring.depth(target, np.zeros_like(target), valid)['score'] == 0
    assert scoring.depth(target, target*1.01, valid)['score'] > scoring.depth(target, target*1.1, valid)['score']
    prediction = target.copy()
    prediction[:2] = 0
    assert scoring.depth(target, prediction, valid)['score'] == .5


def test_geometry_exact_missing_and_extra_foreground():
    ref, c = surface(), camera()
    good = scoring.geometry([c], [ref], [ref], 10.)
    missing = scoring.geometry([c], [ref], [dict(depth=np.zeros((16, 16)))], 10.)
    extra = scoring.geometry([c], [ref], [dict(depth=np.full((16, 16), 2.))], 10.)
    assert good['score'] == pytest.approx(1)
    assert missing['score'] == 0
    assert extra['score'] < .1
    assert extra['precision_coverage'] == 1
    assert extra['free_space_score'] < .1


def test_geometry_query_sampling_does_not_penalize_identical_surfaces():
    ref, c = surface(), camera()
    for maximum in (16, 32, 256):
        result = scoring.geometry([c], [ref], [ref], 10., maximum=maximum)
        assert result['score'] == pytest.approx(1)
        assert result['reference_search_points'] == 256
        assert result['prediction_search_points'] == 256


def test_unseen_backsides_are_unknown_but_free_space_is_known():
    points = np.array([[0, 0, 2], [0, 0, 5], [0, 0, 8]])
    assert scoring.observable(points, [camera()], [surface()], .1).tolist() == [True, True, False]


def test_missing_hidden_views_not_renormalized_and_qualification_separate():
    from caesrbench.tasks.d1_common.metrics import VERSION
    view = dict(id='h00', appearance=dict(rgb_mae=0.), depth=dict(score=1.),
                appearance_metrics=dict(profile=VERSION,ssim=1.,lpips=dict(value=0.),rgb_mae=0.))
    with pytest.raises(ValueError):
        scoring.summarize(dict(score=1.), [view], ['h00', 'h01'])
    with pytest.raises(ValueError):
        scoring.summarize(dict(score=1.), [view, view], ['h00'])
    result = scoring.summarize(dict(score=1.), [view], ['h00'])
    assert result['candidate_primary_score'] == 100
    assert result['primary_score'] is None
    assert scoring.summarize(dict(score=1.), [view], ['h00'], qualified=True)['primary_score'] == 100


def test_native_public_boundary_and_pinned_render_policy():
    from caesrbench.runtime.d1_stages import public_interface
    files = public_interface('D1.5')
    assert 'interface/caesrbench/domains/native_worker.py' in files
    assert not any('/d1_5_street/' in path for path in files)
    assert not any('native_judge' in path or 'qualification' in path for path in files)
    policy = json.loads(files['interface/caesrbench/domains/native_render_policy.json'])
    assert policy['blender'] == '4.5.3'
    assert policy['samples'] == 128
    assert policy['exposure'] == 1
    assert 'interface/SCORING.md' not in files
    assert b'README.md' not in files.get('interface/STATUS.md', b'')


def test_qualification_closes_on_stale_evidence_and_separates_resources(tmp_path, monkeypatch):
    from caesrbench.tasks.d1_5_street import qualification
    monkeypatch.setattr(qualification, 'fingerprint', lambda case: 'current')
    private = tmp_path/'private'
    private.mkdir()
    assert qualification.readiness(tmp_path)['score_ready'] is False
    receipt = {key: {'passed': True} for key in (
        'renderer_parity', 'registration_controls', 'geometry_audit', 'score_controls')}
    receipt.update(fingerprint='current', resource_measurement={'passed': False})
    path = private/'native_qualification.json'
    path.write_text(json.dumps(receipt))
    ready = qualification.readiness(tmp_path)
    assert ready['score_ready'] is True and ready['ready'] is False
    assert ready['blockers'] == ['resource_measurement']
    receipt['fingerprint'] = 'old'
    path.write_text(json.dumps(receipt))
    assert qualification.readiness(tmp_path)['score_ready'] is False
    receipt['fingerprint'] = 'current'
    receipt['renderer_parity']['passed'] = False
    path.write_text(json.dumps(receipt))
    assert qualification.readiness(tmp_path)['score_ready'] is False


@pytest.mark.parametrize('phase_seconds,expected_status', [(10.,'evaluated'),(1000.,'evaluated'),(1400.,'submission_failed')])
def test_native_workers_have_no_reference_mount_in_orchestration(phase_seconds,expected_status):
    # Exercise the orchestrator with a fake backend, checking concrete mounts and
    # decreasing phase deadlines without running native content on the host.
    import asyncio
    from unittest.mock import patch
    from caesrbench.runtime import d1_5_evaluation as runtime
    from tempfile import TemporaryDirectory
    calls = []
    class Timer:
        def cleaned(self): pass
        def report(self): return {'active_seconds': phase_seconds}
    class Backend:
        async def collect_directory(self, path, **kwargs):
            path.mkdir(parents=True)
            (path/'query').mkdir()
            (path/'report.json').write_text('{"status":"evaluated_engineering"}')
            return {}
        async def close(self): return True
    async def prepare(root, role, public, **kwargs):
        calls.append((root.name, kwargs['inputs'], kwargs['active_seconds']))
        return Backend(), {}
    async def active(*args): return {'exit_code': 0, 'cleanup_confirmed': True}, Timer()
    async def resources(*args): return {}
    with TemporaryDirectory() as folder, patch.object(runtime.shared, 'prepare_stage', prepare), patch.object(runtime.shared, 'run_active', active), patch.object(runtime.shared, 'final_resources', resources):
        root = Path(folder)
        result = asyncio.run(runtime.judge_native(root/'run', root/'native', root/'answers', root/'public'))
    assert result['active_seconds'] == 4*phase_seconds
    assert result['status'] == expected_status
    if expected_status == 'submission_failed':
        assert result['reason'] == 'active_time_limit'
    assert result['active_budget_seconds'] == 5400
    assert [call[2] for call in calls] == [5400-i*phase_seconds for i in range(4)]
    for phase, mounts, _ in calls:
        if phase in ('inspect', 'render'):
            assert 'private' not in mounts
            assert all(path.name != 'answers' for path in mounts.values())
        else:
            assert mounts['capture'].name == 'results'
            assert all(path.name != 'native' for path in mounts.values())
    assert calls[2][1]['submission'].name == 'query'


def test_native_decode_rejects_shape_and_member_injection(tmp_path):
    from caesrbench.tasks.d1_5_street.native_judge import read_pass
    path = tmp_path/'pass.npz'
    np.savez_compressed(path, depth=np.zeros((16, 16), np.float32),
                        position=np.zeros((16, 16, 3), np.float32),
                        normal=np.zeros((16, 16, 3), np.float32), labels=np.zeros((16, 16), np.int16))
    assert read_pass(path, 16, 16)['depth'].shape == (16, 16)
    with pytest.raises(ValueError):
        read_pass(path, 8, 8)
    np.savez_compressed(path, payload=np.zeros((16, 16)))
    with pytest.raises(ValueError):
        read_pass(path, 16, 16)


def test_input_camera_gauge_recovers_rotated_translated_scaled_scene():
    from scipy.spatial.transform import Rotation
    from caesrbench.tasks.d1_5_street.registration import align_input_cameras
    from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import apply
    rotation = Rotation.from_rotvec([.3, -.5, .7]).as_matrix()
    translation = np.array([25., -10., 7.])
    scale = 3.7
    references, estimates = [], []
    for i in range(8):
        pose = np.eye(4)
        pose[:3, 3] = [i*.2, .1*(i%2), .03*(i%3)]
        reference = dict(camera(), id=f'i{i:02}', world_from_camera=pose.tolist())
        local = pose.copy()
        local[:3, :3] = rotation.T @ pose[:3, :3]
        local[:3, 3] = rotation.T @ (pose[:3, 3]-translation)/scale
        references.append(reference)
        estimates.append(dict(reference, world_from_camera=local.tolist()))
    fitted = align_input_cameras(estimates, references)
    assert fitted['scale'] == pytest.approx(scale)
    assert np.allclose(fitted['rotation'], rotation)
    assert np.allclose(fitted['translation'], translation)
    assert fitted['uses_hidden_cameras'] is False
    points = np.array([[1., 2., 3.], [-4., 6., 2.]])
    local = (points-translation)@rotation/scale
    assert np.allclose(apply(local, fitted), points)
