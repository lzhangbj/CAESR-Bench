"""D1-style geometry: analytic surface checks, frozen calibration and legacy dispatch."""
from copy import deepcopy
import json

import numpy as np
import pytest

from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import mesh_scene
from caesrbench.tasks.d2_reconstruction.evaluation import (
    InvalidCaseError, credit, evaluate, geometry_metrics, validate_scoring,
)
from caesrbench.tasks.d2_reconstruction.metric_policy import SOFT_METRIC_VERSION
from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case


def plane(z=0.):
    return mesh_scene([[0,0,z],[1,0,z],[0,1,z]], [[0,1,2]], [.5]*3)


def test_parallel_surfaces_have_analytic_soft_f_and_legacy_is_unchanged():
    # Every point is exactly 5 mm from the opposing triangle.
    result = geometry_metrics(plane(.005), plane(), soft_scale=1.)
    expected = np.exp(-.005/np.array([.0025,.005,.01]))
    np.testing.assert_allclose(result['soft_precision'], expected)
    np.testing.assert_allclose(result['soft_recall'], expected)
    np.testing.assert_allclose(result['soft_f'], expected)
    assert result['score'] == pytest.approx(expected.mean())
    assert result['symmetric_surface_m'] == pytest.approx(.005)
    old = geometry_metrics(plane(.005), plane())
    assert old['score'] == pytest.approx(credit(.005,.03))
    assert 'soft_f' not in old


def test_extra_and_missing_surfaces_penalize_precision_and_recall():
    original = plane()
    extra = deepcopy(original)
    extra['meshes'].extend(plane(1.)['meshes'])
    a = geometry_metrics(extra, original, soft_scale=1., samples=1024)
    b = geometry_metrics(original, extra, soft_scale=1., samples=1024)
    assert a['score'] < .7 and b['score'] < .7
    assert max(a['soft_precision']) < .51
    assert min(a['soft_recall']) == pytest.approx(1)
    np.testing.assert_allclose(a['soft_precision'], b['soft_recall'])
    np.testing.assert_allclose(a['soft_recall'], b['soft_precision'])
    assert geometry_metrics(original, original, soft_scale=1.)['score'] == pytest.approx(1)


@pytest.fixture
def case(tmp_path):
    root = prepare_case(tmp_path/'case', resolution=16, renderer='cpu-triangle-fixture-v1')
    return root, json.loads((root/'private/reference_submission.json').read_text())


def test_current_case_scores_and_missing_soft_policy_is_rejected(case):
    root, oracle = case
    new = evaluate(oracle, root)
    assert new['metric_version'] == SOFT_METRIC_VERSION
    assert new['components']['geometry']['score'] == pytest.approx(1)
    assert not new['qualified']
    for row in new['components']['geometry']['assets'].values():
        assert row['samples_per_direction'] == 1024
        assert row['scoring'] == 'mean-soft-surface-f'
    for relative in ('public/scoring_policy.json','private/scoring.json'):
        path = root/relative
        value = json.loads(path.read_text()); value.pop('geometry_metric')
        path.write_text(json.dumps(value))
    with pytest.raises(InvalidCaseError, match='soft geometry policy'):
        evaluate(oracle, root)


@pytest.mark.parametrize('both', [False, True])
def test_calibration_cannot_change_in_public_or_both_policies(case, both):
    root, oracle = case
    paths = ['public/scoring_policy.json'] + (['private/scoring.json'] if both else [])
    for relative in paths:
        path = root/relative
        value = json.loads(path.read_text())
        value['geometry_metric']['reference_scales_m']['a0'] *= 2
        path.write_text(json.dumps(value))
    with pytest.raises(InvalidCaseError, match='[Gg]eometry metric'):
        evaluate(oracle, root)


@pytest.mark.parametrize('change', ['version', 'negative', 'missing', 'nan', 'task'])
def test_reject_invalid_or_out_of_scope_policy(case, change):
    root, _ = case
    scoring = json.loads((root/'private/scoring.json').read_text())
    contract = json.loads((root/'public/scene_contract.json').read_text())
    policy = scoring['geometry_metric']
    if change == 'version': policy['version'] = 'unknown'
    elif change == 'negative': policy['reference_scales_m']['a0'] = -1
    elif change == 'missing': policy['reference_scales_m'].pop('a0')
    elif change == 'nan': policy['reference_scales_m']['a0'] = float('nan')
    else: contract['task_id'] = scoring['task_id'] = 'D2.3'
    with pytest.raises(InvalidCaseError, match='[Gg]eometry metric'):
        validate_scoring(scoring, contract)


def test_d22_preparation_also_discloses_soft_geometry(tmp_path):
    pytest.importorskip('pybullet')
    root = prepare_case(tmp_path/'case', task_id='D2.2', resolution=16,
                        renderer='cpu-triangle-fixture-v1')
    scoring = json.loads((root/'private/scoring.json').read_text())
    public = json.loads((root/'public/scoring_policy.json').read_text())
    assert public['geometry_metric'] == scoring['geometry_metric']
    assert len(public['geometry_metric']['reference_scales_m']) == 10
    oracle = json.loads((root/'private/reference_submission.json').read_text())
    result = evaluate(oracle, root)
    assert result['metric_version'] == SOFT_METRIC_VERSION
    assert result['components']['geometry']['score'] == pytest.approx(1)


def test_isolated_judge_package_includes_shared_d1_bands():
    from caesrbench.runtime.d2_reconstruction_stages import runtime_files
    for task in ('D2.1', 'D2.2'):
        files = runtime_files(task, 'judge')
        assert 'caesrbench/tasks/d1_common/metrics.py' in files
        assert 'caesrbench/tasks/d1_common/__init__.py' in files
