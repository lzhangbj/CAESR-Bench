"""CUDA evaluation delegation and fail-closed policy; never acquires a GPU."""
from copy import deepcopy
import json
from unittest.mock import patch

import numpy as np
from PIL import Image
import pytest

from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.tasks.d2_1_single_object_motion.data import asset, binding
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, camera
from caesrbench.tasks.d2_common.evaluation import instance_masks
from caesrbench.tasks.d2_reconstruction.evaluation import (
    DEFAULT_SCALES, InvalidCaseError, appearance_metrics, blender_predictions, evaluate, rendering_policy,
)


SETTINGS = dict(device='CUDA', samples=64, cpu_threads=2, denoise=False, view_transform='Standard')


@pytest.fixture
def visual_case(tmp_path):
    assets = {'a0': asset(box([.4, .3, .2], [.8, .2, .1]))}
    capture = dict(version='d2-animation-v1', interval=[0., 1.], bindings=[
        binding('t0', 'a0', assets['a0'], [0., 1.], [[-.2, 0., .1], [.2, 0., .1]])])
    contract = dict(targets=[dict(target_id='t0', asset_id='a0')],
                    renderer='blender-cycles-v1', render_settings=deepcopy(SETTINGS),
                    context=box([3., 3., .02], [.4]*3))
    scoring = dict(renderer='blender-cycles-v1', render_settings=deepcopy(SETTINGS), views=[],
                   render_timeout_s=123, context={'required': True})
    images = []
    for index, time in enumerate([.25, .75]):
        cam = camera('c'+str(index), 48, [1., -2., 1.])
        state = evaluate_animation(capture, assets, time)
        masks, _ = instance_masks(state, assets, contract,
                                  {**cam, 'width': 48, 'height': 32}, return_depth=True)
        mask = masks['t0']
        assert mask.any()
        rgb = np.full((32, 48, 3), 40 + index, dtype=np.uint8)
        rgb[mask] = [100, 80, 60]
        Image.fromarray(rgb).save(tmp_path / f'rgb{index}.png')
        Image.fromarray(mask.astype(np.uint8)*255).save(tmp_path / f'mask{index}.png')
        Image.fromarray((~mask).astype(np.uint8)*255).save(tmp_path / f'context{index}.png')
        scoring['views'].append(dict(time=time, camera=cam, rgb=f'rgb{index}.png',
            target_masks={'t0': f'mask{index}.png'}, context_mask=f'context{index}.png',
            split='novel_view_time', reference_kind='synthetic_exact'))
        images.append(rgb)
    return assets, capture, contract, scoring, tmp_path, images


def test_rgb_uses_shared_cuda_renderer_and_reports_effective_settings(visual_case):
    assets, capture, contract, scoring, private, images = visual_case
    with patch('caesrbench.domains.reconstruction_render.render_states', return_value=images) as renderer, \
         patch('caesrbench.tasks.d2_reconstruction.evaluation.render', side_effect=AssertionError('CPU RGB fallback')):
        visual, context = appearance_metrics(capture, assets, contract, scoring, private, DEFAULT_SCALES, {})
    assert visual['score'] == context['score'] == 1.
    assert visual['render_settings'] == context['render_settings'] == SETTINGS
    assert visual['mask_renderer'] == 'cpu-triangle-geometry-diagnostic-v1'
    args, kwargs = renderer.call_args
    assert kwargs == {'settings': SETTINGS, 'blender': None, 'timeout': 123}
    jobs = args[0]
    assert len(jobs) == 2
    assert all((job['width'], job['height']) == (48, 32) for job in jobs)
    assert jobs[0]['context'] == contract['context']
    assert jobs[0]['state']['targets']['t0']['translation'] != jobs[1]['state']['targets']['t0']['translation']


def test_rgb_difference_comes_from_gpu_image_not_cpu_fixture(visual_case):
    assets, capture, contract, scoring, private, images = visual_case
    with patch('caesrbench.domains.reconstruction_render.render_states',
               return_value=[np.full_like(rgb, 255) for rgb in images]):
        visual, context = appearance_metrics(capture, assets, contract, scoring, private, DEFAULT_SCALES, {})
    assert visual['score'] < .26  # Only the independently computed silhouette still matches.
    assert context['score'] < .01


@pytest.mark.parametrize('error', [RuntimeError('CUDA unavailable'), RuntimeError('Blender absent')])
def test_gpu_failure_propagates_without_cpu_fallback(visual_case, error):
    assets, capture, contract, scoring, private, _ = visual_case
    with patch('caesrbench.domains.reconstruction_render.render_states', side_effect=error), \
         patch('caesrbench.tasks.d2_reconstruction.evaluation.render', side_effect=AssertionError('CPU fallback')):
        with pytest.raises(RuntimeError, match=str(error)):
            appearance_metrics(capture, assets, contract, scoring, private, DEFAULT_SCALES, {})


@pytest.mark.parametrize('images', [[], [np.zeros((32, 48, 3), dtype=np.uint8)],
    [np.zeros((48, 32, 3), dtype=np.uint8)]*2, [np.zeros((32, 48, 3), dtype=float)]*2])
def test_missing_or_malformed_gpu_outputs_are_infrastructure_errors(visual_case, images):
    assets, capture, contract, scoring, private, _ = visual_case
    with patch('caesrbench.domains.reconstruction_render.render_states', return_value=images):
        with pytest.raises(RuntimeError, match='Trusted GPU renderer'):
            blender_predictions(capture, assets, contract, scoring, private, {})


@pytest.mark.parametrize('change', ['cpu', 'missing', 'mismatch', 'private_renderer', 'public_renderer'])
def test_render_policy_cannot_be_undisclosed_or_differ(change):
    contract = {'renderer': 'blender-cycles-v1', 'render_settings': deepcopy(SETTINGS)}
    scoring = deepcopy(contract)
    if change == 'cpu':
        contract['render_settings']['device'] = scoring['render_settings']['device'] = 'CPU'
    elif change == 'missing':
        contract.pop('render_settings'); scoring.pop('render_settings')
    elif change == 'mismatch':
        scoring['render_settings']['samples'] = 32
    elif change == 'private_renderer':
        scoring['renderer'] = 'cpu-triangle-fixture-v1'
    else:
        contract['renderer'] = 'cpu-triangle-fixture-v1'
    with pytest.raises(InvalidCaseError):
        rendering_policy(scoring, contract)


def test_bad_render_policy_is_rejected_before_invalid_agent_data(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case = prepare_case(tmp_path / 'case', resolution=16, renderer='cpu-triangle-fixture-v1')
    for relative in ['public/scene_contract.json', 'private/scoring.json']:
        path = case / relative
        value = json.loads(path.read_text())
        value.update(renderer='blender-cycles-v1', render_settings=deepcopy(SETTINGS))
        if relative.startswith('private'):
            value['render_settings']['samples'] = 32
        path.write_text(json.dumps(value))
    with pytest.raises(InvalidCaseError, match='GPU render settings'):
        evaluate({}, case)


def test_empty_supported_batch_does_not_start_blender(visual_case):
    assets, capture, contract, scoring, private, _ = visual_case
    scoring['views'] = []
    with patch('caesrbench.domains.reconstruction_render.render_states') as renderer:
        assert blender_predictions(capture, assets, contract, scoring, private, {}) == {}
    renderer.assert_not_called()


def test_public_scoring_disclosure_must_match_gpu_contract_and_private_policy(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case = prepare_case(tmp_path / 'case', resolution=16, renderer='cpu-triangle-fixture-v1')
    for relative in ['public/scene_contract.json', 'private/scoring.json', 'public/scoring_policy.json']:
        path = case / relative
        value = json.loads(path.read_text())
        value.update(renderer='blender-cycles-v1', render_settings=deepcopy(SETTINGS))
        if relative == 'public/scoring_policy.json':
            value['render_settings']['samples'] = 32
        path.write_text(json.dumps(value))
    with pytest.raises(InvalidCaseError, match='Public scoring policy'):
        evaluate({}, case)
