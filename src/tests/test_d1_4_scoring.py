"""Current D1.4 score: person balance, failure semantics and judge integration."""
import copy
import json
import math
import sys
import types

import numpy as np
import pytest
from PIL import Image

from caesrbench.tasks.d1_4_multi_human.scoring import VERSION, summarize, visual_components
from caesrbench.tasks.d1_common.metrics import VERSION as SHARED_VERSION


HIDDEN = ['h0', 'h1']


def report():
    return dict(task_id='D1.4', status='evaluated_engineering', geometry_diagnostic=1.,
                official_run=False, scientific_admission=False, body=dict(artifact_success=1,aggregate_body_score=1.),
                appearance=dict(views=[dict(id=i, samples=128,
                    silhouette=dict(silhouette_iou=1., prediction_policy='all_submitted_geometry_including_context'),
                    reconstruction=dict(status='available', people=[
                        dict(reference_person_id=p, foreground_pixels=1, foreground_rgb_mae=0.,
                             appearance=dict(profile=SHARED_VERSION,ssim=1.,lpips=dict(value=0.),rgb_mae=0.))
                        for p in ('0', '1')])) for i in HIDDEN]))


def test_formula_endpoints_and_body_accuracy_is_scored():
    result = summarize(report(), HIDDEN)
    assert result['primary_score'] == 100
    assert result['primary_score_version'] == VERSION
    assert not result['official_run'] and not result['scientific_admission']
    result['geometry_diagnostic'] = 0.
    result['body']['aggregate_body_score'] = 0.
    assert summarize(result, HIDDEN)['primary_score'] == 30
    for row in result['appearance']['views']:
        row['silhouette']['silhouette_iou'] = 0.
        for person in row['reconstruction']['people']:
            person['foreground_rgb_mae'] = .25
            person['appearance']['rgb_mae'] = .25
    assert summarize(result, HIDDEN)['primary_score'] == pytest.approx(15 * math.exp(-1/3))


def test_equal_person_and_view_weights_ignore_area_and_prediction_count():
    result = report()
    result['body'].update(missing_people=1, person_count_recall=.5)
    first = result['appearance']['views'][0]
    first['silhouette']['silhouette_iou'] = 0.
    first['reconstruction']['people'][0].update(foreground_pixels=9999, foreground_rgb_mae=1.)
    first['reconstruction']['people'][0]['appearance']['rgb_mae'] = 1.
    summarize(result, HIDDEN)
    values = result['primary_score_components']
    assert values['silhouette'] == .5
    assert values['balanced_foreground_rgb_mae'] == .25
    assert values['appearance'] == pytest.approx(math.exp(-1/3))
    expected = 70 + 7.5 + 15 * math.exp(-1/3)
    assert result['primary_score'] == pytest.approx(expected)
    result['appearance']['views'].reverse()
    for row in result['appearance']['views']:
        row['reconstruction']['people'].reverse()
    assert summarize(result, HIDDEN)['primary_score'] == pytest.approx(expected)


def test_fixed_reference_masks_keep_missing_people_and_exclude_background():
    ref = np.ones((2, 4, 3))
    pred = ref.copy(); pred[0, 0] = 0
    masks = {'0': np.array([[1, 0, 0, 0], [0, 0, 0, 0]]),
             '1': np.array([[0, 1, 1, 1], [0, 0, 0, 0]])}
    result = visual_components(ref, pred, masks)
    assert result['balanced_foreground_rgb_mae'] == .5  # Not pixel-weighted .25.
    assert [p['foreground_pixels'] for p in result['people']] == [1, 3]
    pred[1] = 0
    assert visual_components(ref, pred, masks) == result
    assert visual_components(ref, ref, masks)['balanced_foreground_rgb_mae'] == 0.
    assert visual_components(ref, pred, {'0': masks['0']})['status'] == 'unavailable'
    assert visual_components(ref, pred, masks, valid=masks['1'])['status'] == 'unavailable'


@pytest.mark.parametrize('change', ['geometry_only', 'missing_view', 'duplicate_view', 'wrong_view',
    'missing_silhouette', 'filtered_silhouette', 'missing_color', 'missing_person',
    'duplicate_person', 'low_samples', 'missing_body_validation', 'judge_failure'])
def test_incomplete_evidence_never_renormalizes_or_retains_stale_score(change):
    result = summarize(report(), HIDDEN)
    views = result['appearance']['views']
    if change == 'geometry_only': result.pop('appearance')
    elif change == 'missing_view': views.pop()
    elif change == 'duplicate_view': views[0] = copy.deepcopy(views[1])
    elif change == 'wrong_view': views[0]['id'] = 'other'
    elif change == 'missing_silhouette': views[0].pop('silhouette')
    elif change == 'filtered_silhouette': views[0]['silhouette']['prediction_policy'] = 'people_only'
    elif change == 'missing_color': views[0]['reconstruction']['status'] = 'unavailable'
    elif change == 'missing_person': views[0]['reconstruction']['people'].pop()
    elif change == 'duplicate_person': views[0]['reconstruction']['people'][0]['reference_person_id'] = '1'
    elif change == 'low_samples': views[0]['samples'] = 32
    elif change == 'missing_body_validation': result.pop('body')
    else: result['status'] = 'infrastructure_failed'
    summarize(result, HIDDEN)
    assert result['primary_score'] is None
    assert result['primary_score_components'] is None
    assert result['primary_score_status'] == 'unavailable'
    assert result['primary_score_reason']


def test_invalid_bodies_zero_overall_but_preserve_measured_components():
    result = report()
    result['body'] = dict(artifact_success=0, status='invalid_body_artifact')
    summarize(result, HIDDEN)
    assert result['primary_score'] == 0
    assert result['primary_score_status'] == 'incomplete_submission'
    assert result['primary_score_components']['geometry'] == 1
    assert result['primary_score_components']['appearance'] == 1
    # Missing references take priority over attributing a reconstruction failure.
    result['appearance']['views'].pop()
    assert summarize(result, HIDDEN)['primary_score'] is None
    result = summarize(dict(task_id='D1.4', status='invalid_submission'), [])
    assert result['primary_score'] == 0
    assert result['primary_score_components'] is None


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1, 1.1, True, None])
@pytest.mark.parametrize('field', ['geometry', 'silhouette', 'color'])
def test_invalid_measurements_cannot_be_scores(bad, field):
    result = report()
    if field == 'geometry': result['geometry_diagnostic'] = bad
    elif field == 'silhouette': result['appearance']['views'][0]['silhouette']['silhouette_iou'] = bad
    else: result['appearance']['views'][0]['reconstruction']['people'][0]['foreground_rgb_mae'] = bad
    with pytest.raises(ValueError): summarize(result, HIDDEN)


@pytest.mark.parametrize('has_masks', [True, False])
def test_appearance_emits_balanced_color_and_full_scene_silhouette(tmp_path, monkeypatch, has_masks):
    from caesrbench.tasks.d1_common import evaluation
    from caesrbench.domains import mesh_renderer
    private = tmp_path / 'private'; private.mkdir()
    rgb = np.ones((2, 2, 3), np.uint8) * 255
    Image.fromarray(rgb).save(private / 'image.png')
    for name, mask in [('0', [[255, 0], [0, 0]]), ('1', [[0, 255], [0, 0]]),
                       ('all', [[255, 255], [0, 0]])]:
        Image.fromarray(np.array(mask, np.uint8)).save(private / f'{name}.png')
    camera = dict(id='h0', fx=10, fy=10, cx=1, cy=1, skew=0, distortion=[0]*5,
        world_from_camera=np.eye(4).tolist(), width=2, height=2, image='private/image.png',
        mask='private/all.png', silhouette_mask='private/all.png')
    if has_masks: camera['person_silhouette_masks'] = {p: f'private/{p}.png' for p in ('0', '1')}
    monkeypatch.setitem(sys.modules, 'bpy', types.SimpleNamespace())
    monkeypatch.setattr(evaluation, 'load_reference', lambda root: (dict(task_id='D1.4', cameras=dict(hidden=[camera])), {}))
    monkeypatch.setattr(mesh_renderer, 'load_scene', lambda *args: types.SimpleNamespace(cycles=types.SimpleNamespace()))
    def render(scene, record, target, **kwargs):
        pred = rgb.copy(); pred[0, 0] = 0; pred[1] = 0
        Image.fromarray(pred).save(target)
        np.savez(kwargs['auxiliary_output'], silhouette=np.ones((2, 2), bool), depth=np.ones((2, 2)))
    monkeypatch.setattr(mesh_renderer, 'render_camera', render)
    result = evaluation.appearance({}, tmp_path, dict(rotation=np.eye(3), translation=[0]*3, scale=1), tmp_path/'out')
    row = result['views'][0]
    assert row['silhouette']['silhouette_iou'] == .5  # Context remains a false positive.
    if has_masks:
        assert row['reconstruction']['balanced_foreground_rgb_mae'] == .5
    else:
        assert row['reconstruction']['status'] == 'unavailable'


@pytest.mark.parametrize('mode', ['full', 'geometry_only', 'invalid_body', 'invalid_capture'])
def test_judge_entrypoint_writes_current_score(tmp_path, monkeypatch, mode):
    from caesrbench.tasks.d1_common import judge
    public = tmp_path / 'public'; public.mkdir()
    private = tmp_path / 'private'; private.mkdir()
    (public / 'task_profile.json').write_text(json.dumps(dict(task_id='D1.4', shared_intrinsics=False, image_sizes={})))
    (public / 'observations.json').write_text('[]')
    (private / 'reference.json').write_text(json.dumps(dict(cameras=dict(hidden=[dict(id=i) for i in HIDDEN]))))
    capture = tmp_path / 'capture.json'; capture.write_text('{}')
    def parse(*args, **kwargs):
        if mode == 'invalid_capture': raise ValueError('bad capture')
        return {}
    monkeypatch.setattr(judge, 'parse_capture', parse)
    base = report(); appearance = base.pop('appearance'); base['alignment'] = {}
    if mode == 'invalid_body': base['body']['artifact_success'] = 0
    monkeypatch.setattr(judge, 'evaluate', lambda *args, **kwargs: copy.deepcopy(base))
    monkeypatch.setattr(judge, 'appearance', lambda *args, **kwargs: appearance)
    out = tmp_path / 'out'
    argv = ['judge', '--case', str(tmp_path), '--capture', str(capture), '--output', str(out)]
    monkeypatch.setattr(sys, 'argv', argv + (['--geometry-only'] if mode == 'geometry_only' else []))
    judge.main()
    result = json.loads((out / 'report.json').read_text())
    assert result['primary_score'] == {'full': 100., 'geometry_only': None, 'invalid_body': 0., 'invalid_capture': 0.}[mode]
    assert result['primary_score_version'] == VERSION


def test_public_disclosure_and_isolated_private_staging():
    from caesrbench.runtime.d1_stages import public_interface, runtime_files
    public = public_interface('D1.4')
    assert 'interface/SCORING.md' not in public
    assert not any(name.endswith('scoring.py') for name in public)
    assert all(b'SCORING.md' not in data for name, data in public.items() if name.endswith('.md'))
    assert 'caesrbench/tasks/d1_4_multi_human/scoring.py' in runtime_files('D1.4', 'judge')
    assert 'caesrbench/tasks/d1_4_multi_human/scoring.py' not in runtime_files('D1.4', 'build')
