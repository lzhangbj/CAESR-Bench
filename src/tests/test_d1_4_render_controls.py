"""Fresh render controls use current masks without a historical reanalysis pass."""
import json
import numpy as np
from PIL import Image
import pytest

from caesrbench.tasks.d1_4_multi_human import qualification_checks as controls
from caesrbench.tasks.d1_common import metrics
from caesrbench.domains import mesh_renderer


@pytest.mark.parametrize('device,gpu_count', [('CPU', 0), ('CUDA', 1)])
def test_fresh_controls_bind_current_masks_and_render_settings(tmp_path, monkeypatch, device, gpu_count):
    case = tmp_path/'case'
    masks = case/'private/masks'
    masks.mkdir(parents=True)
    # Two people, plus an uncertain boundary pixel excluded by current support.
    union = np.zeros((8, 8), bool)
    union[2:6, 1:7] = True
    support = union.copy()
    support[2, 1] = False
    valid = np.ones_like(union)
    valid[2, 1] = False
    people = [union.copy(), union.copy()]
    people[0][:, 4:] = False
    people[1][:, :4] = False
    cameras = {'inputs': [], 'hidden': []}
    for i in range(8):
        cid = f'view_{i}'
        for label, mask in [('0', people[0]), ('1', people[1]), ('all', union),
                            ('support', support), ('valid', valid)]:
            Image.fromarray(mask.astype('uint8')*255).save(masks/f'{cid}_{label}.png')
        image = f'private/{cid}.png'
        Image.fromarray(np.full((8, 8, 3), 128, np.uint8)).save(case/image)
        cameras['inputs' if i < 6 else 'hidden'].append(dict(
            id=cid, image=image, width=8, height=8,
            mask=f'private/masks/{cid}_support.png',
            silhouette_valid=f'private/masks/{cid}_valid.png'))
    (case/'private/reference.json').write_text(json.dumps({'cameras': cameras}))
    np.savez(case/'private/reference.npz', points=np.zeros((1, 3)))

    monkeypatch.setattr(controls, 'textured_reference', lambda *args: {})
    monkeypatch.setattr(mesh_renderer, 'load_scene', lambda *args: object())
    calls = []

    def render(scene, camera, target, **kwargs):
        calls.append(kwargs)
        pixels = np.full((8, 8, 3), 128, np.uint8)
        # Repetition and higher sampling differ only at the excluded boundary.
        if target.stem.endswith(('_repeat', '_512')):
            pixels[2, 1] = 255
        Image.fromarray(pixels).save(target)
        if kwargs.get('auxiliary_output'):
            np.savez(kwargs['auxiliary_output'], silhouette=support)

    def visual(reference, prediction, person_masks, *, valid):
        assert np.array_equal(valid, support)
        error = float(np.abs(reference[valid]-prediction[valid]).mean())
        return dict(balanced_foreground_rgb_mae=error,
                    people=[dict(appearance={'score': 1-error}) for _ in person_masks])

    monkeypatch.setattr(mesh_renderer, 'render_camera', render)
    monkeypatch.setattr(controls, 'visual_components', visual)
    monkeypatch.setattr(metrics, 'aggregate_appearance',
                        lambda rows: {'score': np.mean([r['score'] for r in rows])})
    out = tmp_path/'renders'
    result = controls.render_controls(case, tmp_path/'capture.json', out,
                                      device=device, gpu_count=gpu_count, cpu_threads=4)
    assert result['status'] == 'passed'
    assert all(row['silhouette_iou'] == 1 for row in result['views'])
    assert all(row.get('sampling_128_vs_512_appearance_delta', 0) == 0 for row in result['views'])
    assert len(calls) == 12
    assert all((c['device'], c['gpu_count'], c['cpu_threads']) == (device, gpu_count, 4) for c in calls)
    assert (result['render_device'], result['gpu_count']) == (device, gpu_count)
    assert len(result['render_sha256']) == 20
    assert result['current_reference_sha256'] == controls.sha256(case/'private/reference.npz')
    assert result['reference_metadata_sha256'] == controls.sha256(case/'private/reference.json')
    for camera in cameras['inputs']+cameras['hidden']:
        for field in ('image', 'mask', 'silhouette_valid'):
            assert result['input_sha256'][camera[field]] == controls.sha256(case/camera[field])
    for name, digest in result['render_sha256'].items():
        assert digest == controls.sha256(out/name)
    assert json.loads((out/'render_controls.json').read_text())['status'] == 'passed'
