"""Primary-score semantics, missing evidence, and the actual judge entrypoint."""
import copy
import json
import math
import sys
import types

import numpy as np
import pytest
from PIL import Image

from caesrbench.tasks.d1_2_complex_object.scoring import VERSION, summarize, visual_components
from caesrbench.tasks.d1_common.metrics import VERSION as SHARED_VERSION


def view(depth=1., error=0., pixels=1):
    return dict(status='available', version=VERSION, foreground_pixels=pixels,
                foreground_rgb_mae=error, depth_consistency=depth,
                appearance=dict(profile=SHARED_VERSION,ssim=1.,lpips=dict(value=0.),rgb_mae=error))


def report():
    return dict(task_id='D1.2', status='evaluated_engineering', geometry_diagnostic=1.,
                official_run=False, scientific_admission=False,
                appearance=dict(views=[dict(id=f'h{i}', samples=128, reconstruction=view())
                                       for i in range(6)]))


HIDDEN = [f'h{i}' for i in range(6)]


def test_identity_weights_and_admission_are_independent():
    result = summarize(report(), HIDDEN)
    assert result['primary_score'] == 100
    assert result['primary_score_status'] == 'available'
    assert result['primary_score_version'] == VERSION
    assert not result['official_run'] and not result['scientific_admission']
    result['geometry_diagnostic'] = 0.
    assert summarize(result, HIDDEN)['primary_score'] == 50
    for row in result['appearance']['views']:
        row['reconstruction'] = view(depth=0, error=.25)
    assert summarize(result, HIDDEN)['primary_score'] == pytest.approx(25 * math.exp(-1/3))


def test_depth_macro_average_color_pixel_pooling_and_order_invariance():
    result = report()
    result['appearance']['views'][0]['reconstruction'] = view(depth=0, error=1, pixels=5)
    summarize(result, HIDDEN)
    assert result['primary_score_components']['depth_consistency'] == pytest.approx(5 / 6)
    assert result['primary_score_components']['foreground_rgb_mae'] == .5
    assert result['primary_score_components']['appearance'] == pytest.approx(math.exp(-2/3))
    score = result['primary_score']
    result['appearance']['views'].reverse()
    assert summarize(result, HIDDEN)['primary_score'] == score


@pytest.mark.parametrize('change', ['geometry_only', 'missing', 'duplicate', 'wrong_id',
                                   'no_depth', 'old_version', 'low_samples', 'failed'])
def test_incomplete_evaluation_has_no_primary_score_or_stale_components(change):
    result = summarize(report(), HIDDEN)
    rows = result['appearance']['views']
    if change == 'geometry_only': result.pop('appearance')
    elif change == 'missing': rows.pop()
    elif change == 'duplicate': rows[0] = copy.deepcopy(rows[1])
    elif change == 'wrong_id': rows[0]['id'] = 'unexpected'
    elif change == 'no_depth': rows[0]['reconstruction'] = dict(status='unavailable')
    elif change == 'old_version': rows[0]['reconstruction']['version'] = 'old'
    elif change == 'low_samples': rows[0]['samples'] = 32
    else: result['status'] = 'invalid_submission'
    summarize(result, HIDDEN)
    assert result['primary_score'] is None
    assert result['primary_score_components'] is None
    assert result['primary_score_status'] == 'unavailable'
    assert result['primary_score_reason']


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1, 1.1, True, None])
def test_invalid_components_rejected(bad):
    result = report()
    result['geometry_diagnostic'] = bad
    with pytest.raises(ValueError): summarize(result, HIDDEN)
    result = report()
    result['appearance']['views'][0]['reconstruction']['depth_consistency'] = bad
    with pytest.raises(ValueError): summarize(result, HIDDEN)


def test_foreground_depth_missing_predictions_and_scale_invariance():
    rgb = np.zeros((1, 3, 3))
    mask = [[1, 1, 0]]
    kwargs = dict(reference_rgb=rgb, prediction_rgb=rgb,
                  reference_depth=[[2., 2., 0.]], prediction_depth=[[2., 0., 99.]],
                  foreground=mask, scale=1., diagonal=1.)
    assert visual_components(**kwargs)['depth_consistency'] == .5
    kwargs['prediction_depth'] = [[1., float('nan'), 99.]]
    kwargs['scale'] = 2.
    assert visual_components(**kwargs)['depth_consistency'] == .5
    kwargs.update(prediction_depth=[[1., 1.025, 99.]])
    assert visual_components(**kwargs)['depth_consistency'] == pytest.approx((1 + math.exp(-1)) / 2)
    kwargs.update(reference_depth=[[20., 20., 0.]], scale=20., diagonal=10.)
    assert visual_components(**kwargs)['depth_consistency'] == pytest.approx((1 + math.exp(-1)) / 2)


def test_color_not_diluted_by_background_or_prediction_mask():
    rgb = np.zeros((10, 10, 3))
    pred = rgb.copy(); pred[0, 0] = .5
    mask = np.zeros((10, 10), bool); mask[0, 0] = True
    result = visual_components(rgb, pred, mask.astype(float), np.zeros((10, 10)),
                               mask, scale=1, diagonal=1)
    assert result['foreground_rgb_mae'] == .5
    assert result['foreground_pixels'] == 1
    assert result['depth_consistency'] == 0
    pred[~mask] = 1
    assert visual_components(rgb, pred, mask.astype(float), np.zeros((10, 10)),
                             mask, scale=1, diagonal=1) == result


def test_reference_support_cannot_silently_drop_missing_depth():
    rgb = np.zeros((1, 2, 3))
    with pytest.raises(ValueError, match='reliable reference depth'):
        visual_components(rgb, rgb, [[1, 0]], [[1, 1]], [[1, 1]], scale=1, diagonal=1)
    result = visual_components(rgb, rgb, [[1, 0]], [[1, 1]], [[1, 1]],
                               scale=1, diagonal=1, valid=[[1, 0]])
    assert result['foreground_pixels'] == 1


@pytest.mark.parametrize('has_auxiliary', [True, False])
def test_appearance_produces_primary_components_from_reference_passes(tmp_path, monkeypatch, has_auxiliary):
    from caesrbench.tasks.d1_common import evaluation
    from caesrbench.domains import mesh_renderer
    private = tmp_path / 'private'; private.mkdir()
    rgb = np.zeros((2, 2, 3), np.uint8)
    Image.fromarray(rgb).save(private / 'image.png')
    mask = np.array([[1, 0], [0, 0]], bool)
    np.savez(private / 'passes.npz', silhouette=mask, depth=mask.astype(float))
    camera = dict(id='h0', fx=10, fy=10, cx=1, cy=1, skew=0, distortion=[0]*5,
                  world_from_camera=np.eye(4).tolist(), width=2, height=2, image='private/image.png')
    if has_auxiliary:
        camera.update(auxiliary='private/passes.npz', auxiliary_qualification='synthetic_exact', depth_kind='synthetic_exact')
    meta = dict(task_id='D1.2', normalization_scale=1., cameras=dict(hidden=[camera]))
    monkeypatch.setitem(sys.modules, 'bpy', types.SimpleNamespace())
    monkeypatch.setattr(evaluation, 'load_reference', lambda root: (meta, {}))
    monkeypatch.setattr(mesh_renderer, 'load_scene', lambda *args: types.SimpleNamespace(cycles=types.SimpleNamespace()))
    def render(scene, record, target, **kwargs):
        Image.fromarray(rgb).save(target)
        np.savez(kwargs['auxiliary_output'], silhouette=mask, depth=mask.astype(float) / 2)
    monkeypatch.setattr(mesh_renderer, 'render_camera', render)
    result = evaluation.appearance({}, tmp_path, dict(rotation=np.eye(3), translation=[0]*3, scale=2), tmp_path / 'out')
    component = result['views'][0]['reconstruction']
    if has_auxiliary:
        assert component['depth_consistency'] == 1
        assert component['appearance']['score'] == 1
        assert component['appearance']['lpips']['value'] == 0
    else:
        assert component['status'] == 'unavailable'


@pytest.mark.parametrize('geometry_only', [False, True])
def test_judge_writes_primary_score_only_after_full_evaluation(tmp_path, monkeypatch, geometry_only):
    from caesrbench.tasks.d1_common import judge
    public = tmp_path / 'public'; public.mkdir()
    private = tmp_path / 'private'; private.mkdir()
    (public / 'task_profile.json').write_text(json.dumps(dict(shared_intrinsics=True, image_sizes={})))
    (public / 'observations.json').write_text('[]')
    (private / 'reference.json').write_text(json.dumps(dict(cameras=dict(hidden=[dict(id=i) for i in HIDDEN]))))
    capture = tmp_path / 'capture.json'; capture.write_text('{}')
    monkeypatch.setattr(judge, 'parse_capture', lambda *args, **kwargs: {})
    base = report(); views = base.pop('appearance'); base['alignment'] = {}
    monkeypatch.setattr(judge, 'evaluate', lambda *args, **kwargs: copy.deepcopy(base))
    monkeypatch.setattr(judge, 'appearance', lambda *args, **kwargs: views)
    out = tmp_path / 'out'
    argv = ['judge', '--case', str(tmp_path), '--capture', str(capture), '--output', str(out)]
    monkeypatch.setattr(sys, 'argv', argv + (['--geometry-only'] if geometry_only else []))
    judge.main()
    result = json.loads((out / 'report.json').read_text())
    assert result['primary_score'] == (None if geometry_only else 100.)
    assert result['primary_score_status'] == ('unavailable' if geometry_only else 'available')


def test_scoring_disclosure_and_private_runtime_staging():
    from caesrbench.runtime.d1_stages import public_interface, runtime_files
    public = public_interface('D1.2')
    assert 'interface/SCORING.md' not in public
    assert not any(name.endswith('scoring.py') for name in public)
    assert 'caesrbench/tasks/d1_2_complex_object/scoring.py' in runtime_files('D1.2', 'judge')
    for name in ('registration', 'observed_region', 'geometry_evaluation'):
        path=f'caesrbench/tasks/d1_2_complex_object/{name}.py'
        assert path in runtime_files('D1.2', 'judge')
        assert 'interface/'+path not in public
    # Scoring implementations remain private for every task.
