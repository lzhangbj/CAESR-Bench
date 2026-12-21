"""Analytic geometry controls; synthetic receipts do not approve real labels."""
import copy
import hashlib
import json

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
from caesrbench.tasks.d2_reconstruction.supported_geometry import (
    REVIEW_VERSION, SUPPORT_VERSION, evaluate_supported_geometry,
    first_hit_distances, support_digest, validate_support,
)

CASE = 'a'*64


def fixture():
    asset = {'scene': box([2., 2., 2.], [.5, .5, .5]), 'rig': None}
    asset['sha256'] = asset_digest(asset)
    capture = dict(version='d2-animation-v1', interval=[0., 1.], bindings=[dict(
        target_id='object', asset_id='cube', asset_sha256=asset['sha256'],
        times=[0., 1.], translations=[[0., 0., 0.]]*2,
        quaternions=[[1., 0., 0., 0.]]*2, joints={})])
    records = []
    for i, time in enumerate((0., .5, 1.)):
        records.append(dict(id=f'r{i}', target_id='object', time=time,
            point_world_m=[0., 0., 1.], ray_origin_world_m=[0., 0., 3.],
            observed_range_m=2., position_uncertainty_m=.01, range_uncertainty_m=.01,
            time_uncertainty_s=0., source_method='lidar_first_return',
            source_observation_id=f'native{i}', evidence_ids=['sensor']))
    support = dict(version=SUPPORT_VERSION, case_sha256=CASE,
        coordinate_frame='fixture-world', units={'position':'metres', 'time':'seconds'},
        interval=[0., 1.], time_basis='exact-supported-acquisition-times',
        targets={'object': {'weight':1., 'eligible_observations':6,
                           'population_description':'six predefined test rays'}}, records=records)
    return capture, {'cube': asset}, support


def seal(root, support, **changes):
    (root/'sensor.json').write_text('{"synthetic_fixture":true}')
    receipt = dict(version=REVIEW_VERSION, reviewer='synthetic fixture; NOT HUMAN REVIEW',
        decision='accept', reference_basis='independent_measured_first_returns',
        support_sha256=support_digest(support), identity_reviewed=True,
        uncertainty_reviewed=True, acquisition_time_reviewed=True,
        evidence={'sensor': {'path':'sensor.json',
            'sha256':hashlib.sha256((root/'sensor.json').read_bytes()).hexdigest()}})
    receipt.update(changes)
    (root/'receipt.json').write_text(json.dumps(receipt))
    support['review_receipt'] = dict(path='receipt.json',
        sha256=hashlib.sha256((root/'receipt.json').read_bytes()).hexdigest())


def evaluate(root, capture, assets, support, **kwargs):
    return evaluate_supported_geometry(capture, assets, support,
        evidence_root=root, case_sha256=CASE, **kwargs)


def test_exact_control_and_coverage(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['score'] == 1.
    assert result['targets']['object']['reference_sampling_coverage'] == .5
    assert result['targets']['object']['predicted_surface_coverage'] == 1.
    assert not result['hidden_surface_accuracy_scored']
    assert not result['admission_changed']


def test_pointwise_uncertainty_then_translation_penalty(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    capture['bindings'][0]['translations'] = [[0., 0., .005]]*2
    assert evaluate(tmp_path, capture, assets, support)['score'] == 1.
    capture['bindings'][0]['translations'] = [[0., 0., .1]]*2
    result = evaluate(tmp_path, capture, assets, support)
    assert result['score'] == pytest.approx(np.exp(-3))
    assert result['observations'][0]['free_space_violation_m'] == pytest.approx(.09)


def test_foreground_sheet_fails_first_hit_even_with_exact_target(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    context = box([10., 10., .2], [.5, .5, .5])
    for mesh in context['meshes']:
        for vertex in mesh['vertices']:
            vertex[2] += 2.
    result = evaluate(tmp_path, capture, assets, support, context_scene=context)
    assert result['score'] == pytest.approx(.5)
    assert all(r['completeness_credit'] == 1. for r in result['observations'])
    assert all(r['first_hit_credit'] < 1e-10 for r in result['observations'])


def test_unseen_backside_additions_are_not_claimed_as_error(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    context = box([10., 10., .2], [.5, .5, .5])
    for mesh in context['meshes']:
        for vertex in mesh['vertices']:
            vertex[2] -= 5.
    assert evaluate(tmp_path, capture, assets, support, context_scene=context)['score'] == 1.


@pytest.mark.parametrize('missing', ['target', 'inactive', 'time'])
def test_missing_predictions_are_zero_not_dropped(tmp_path, missing):
    capture, assets, support = fixture(); seal(tmp_path, support)
    if missing == 'target':
        capture['bindings'] = []
    elif missing == 'inactive':
        capture['bindings'][0]['active_intervals'] = [[0., .25]]
    else:
        capture['interval'] = [0., .25]
        capture['bindings'][0]['times'] = [0., .25]
    result = evaluate(tmp_path, capture, assets, support)
    assert result['score'] == pytest.approx(0. if missing == 'target' else 1/3)
    assert len(result['observations']) == 3


def test_other_target_cannot_replace_missing_identity(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    capture['bindings'][0]['target_id'] = 'impostor'
    result = evaluate(tmp_path, capture, assets, support)
    assert result['score'] == 0.
    assert all(r['predicted_ray_hit'] for r in result['observations'])


def test_target_weights_not_point_count_control_aggregation(tmp_path):
    capture, assets, support = fixture()
    support['targets']['missing'] = dict(weight=3., eligible_observations=1, population_description='missing fixture')
    extra = copy.deepcopy(support['records'][0]); extra.update(id='missing', target_id='missing', source_observation_id='new')
    support['records'].append(extra); seal(tmp_path, support)
    assert evaluate(tmp_path, capture, assets, support)['score'] == .25


def test_context_target_is_explicit_and_supported(tmp_path):
    capture, assets, support = fixture()
    for row in support['records']: row['target_id'] = '__context__'
    support['targets']['__context__'] = support['targets'].pop('object')
    capture['bindings'] = []; seal(tmp_path, support)
    assert evaluate(tmp_path, capture, assets, support, context_scene=assets['cube']['scene'])['score'] == 1.


def test_exact_rays_are_double_sided_and_misses_are_not_finite():
    scene = box([2., 2., 2.], [.5, .5, .5])
    result = first_hit_distances([[0, 0, 3], [0, 0, 0], [3, 0, 3]], [[0, 0, -1]]*3, scene)
    assert list(result[:2]) == [2., 1.]
    assert np.isinf(result[2])
    with pytest.raises(ValueError, match='unit ray'): first_hit_distances([[0, 0, 3]], [[0, 0, -2]], scene)


@pytest.mark.parametrize('change', ['range', 'negative_uncertainty', 'timing', 'proxy',
    'unknown_source', 'duplicate', 'unknown_target', 'no_population', 'empty', 'nonfinite', 'population'])
def test_unqualified_observations_rejected(tmp_path, change):
    capture, assets, support = fixture(); row = support['records'][0]
    if change == 'range': row['observed_range_m'] = 3.
    elif change == 'negative_uncertainty': row['position_uncertainty_m'] = -1.
    elif change == 'timing': row['time_uncertainty_s'] = .001
    elif change == 'proxy': row['source_method'] = 'fitted_mesh'
    elif change == 'unknown_source': row['evidence_ids'] = ['missing']
    elif change == 'duplicate': support['records'].append(copy.deepcopy(row))
    elif change == 'unknown_target': row['target_id'] = 'missing'
    elif change == 'no_population': support['targets']['object'].pop('eligible_observations')
    elif change == 'empty': support['records'] = []
    elif change == 'nonfinite': row['point_world_m'][0] = float('nan')
    elif change == 'population': support['targets']['object']['eligible_observations'] = 1
    if change == 'nonfinite':
        with pytest.raises(ValueError): seal(tmp_path, support)
        return
    seal(tmp_path, support)
    with pytest.raises(ValueError): evaluate(tmp_path, capture, assets, support)


@pytest.mark.parametrize('review_change', [dict(identity_reviewed=False), dict(uncertainty_reviewed=False),
    dict(acquisition_time_reviewed=False), dict(decision='pending'), dict(reference_basis='proxy_fit')])
def test_review_does_not_silently_approve_identity_or_uncertainty(tmp_path, review_change):
    capture, assets, support = fixture(); seal(tmp_path, support, **review_change)
    with pytest.raises(ValueError, match='explicit bound review'): evaluate(tmp_path, capture, assets, support)


def test_support_case_and_source_tampering_rejected(tmp_path):
    capture, assets, support = fixture(); seal(tmp_path, support)
    with pytest.raises(ValueError, match='another case'):
        validate_support(support, tmp_path, case_sha256='b'*64)
    support['records'][0]['time'] = .1
    with pytest.raises(ValueError, match='explicit bound review'): evaluate(tmp_path, capture, assets, support)
    support['records'][0]['time'] = 0.
    (tmp_path/'sensor.json').write_text('tamper')
    with pytest.raises(ValueError, match='hash mismatch'): evaluate(tmp_path, capture, assets, support)
