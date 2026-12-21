"""Synthetic review receipts exercise mechanics, never admit a real reference."""
import copy
import hashlib
import json
import math

import numpy as np
import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
from caesrbench.tasks.d2_reconstruction.supported_motion_diagnostics import (
    VERSION, SUPPORT_VERSION, REVIEW_VERSION, evaluate_supported_motion, support_digest,
)

CASE = 'a'*64


def fixture():
    rest = np.eye(4); wrist = rest.copy(); wrist[1, 3] = 1
    scene = box([1, 1, 1], [.5, .5, .5])
    joints = [dict(name='root', parent=-1, rest=rest.tolist(), kind='fixed', axis=[0, 0, 1], limits=None),
              dict(name='wrist', parent=0, rest=wrist.tolist(), kind='fixed', axis=[0, 0, 1], limits=None),
              dict(name='toe', parent=0, rest=rest.tolist(), kind='prismatic', axis=[0, 0, 1], limits=None)]
    count = sum(len(m['vertices']) for m in scene['meshes'])
    asset = dict(scene=scene, rig=dict(backend='linear-blend-skinning-v1', joints=joints,
                                     weights=[[1., 0., 0.] for _ in range(count)]))
    asset['sha256'] = asset_digest(asset)
    capture = dict(version='d2-animation-v1', interval=[0., 2.], bindings=[dict(target_id='person',
        asset_id='body', asset_sha256=asset['sha256'], times=[0., 2.], translations=[[0, 0, 0], [2, 0, 0]],
        quaternions=[[1., 0, 0, 0]]*2, joints={'toe': [1000., 1000.]})])
    def record(name, time, position, uncertainty):
        return dict(id=name, target_id='person', joint_name='wrist', time=time, support='supported',
                    position_world_m=position, uncertainty_m=uncertainty, time_uncertainty_s=0.,
                    reference_kind='reviewed_observation', source_method='measured_3d', evidence_ids=['sensor'])
    support = dict(version=SUPPORT_VERSION, case_sha256=CASE, coordinate_frame='fixture metric world',
                   units={'position': 'metres', 'time': 'seconds'}, interval=[0., 2.],
                   time_basis='exact-recorded-comparison-times',
                   records=[record('first', 0., [0., 1., 0.], .1), record('last', 2., [3., 1., 0.], .3)],
                   temporal_pairs=[dict(id='velocity', start='first', end='last')])
    return capture, {'body': asset}, support


def seal(tmp_path, support, *, decision='accept', basis='independent_observations'):
    (tmp_path/'source.json').write_text('{"test_fixture":true}')
    receipt = dict(version=REVIEW_VERSION, reviewer='synthetic fixture reviewer', decision=decision,
                   reference_basis=basis, support_sha256=support_digest(support),
                   evidence={'sensor': dict(path='source.json', sha256=hashlib.sha256((tmp_path/'source.json').read_bytes()).hexdigest())})
    (tmp_path/'receipt.json').write_text(json.dumps(receipt))
    support['review_receipt'] = dict(path='receipt.json', sha256=hashlib.sha256((tmp_path/'receipt.json').read_bytes()).hexdigest())


def evaluate(tmp_path, capture, assets, support):
    return evaluate_supported_motion(capture, assets, support, evidence_root=tmp_path, case_sha256=CASE)


def test_supported_subset_excludes_unsupported_joint_and_propagates_endpoint_bound(tmp_path):
    capture, assets, support = fixture()
    support['records'].append(dict(id='not-observed', target_id='person', joint_name='toe', time=0.,
                                   support='unsupported', reason='not independently visible'))
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['version'] == VERSION and result['diagnostic_only'] and not result['qualified']
    assert result['overall_score'] is None and not result['admission_changed']
    assert len(result['observations']) == 2 and len(result['excluded_unsupported']) == 1
    assert result['position_summary']['all_required_mean_error'] == .5
    assert result['observations'][1]['excess_error_m'] == pytest.approx(.7)
    pair = result['temporal_pairs'][0]
    assert pair['error_m_s'] == .5
    assert pair['uncertainty_m_s'] == pytest.approx((.1+.3)/2)
    assert pair['excess_error_m_s'] == pytest.approx(.3)


@pytest.mark.parametrize('missing', ['target', 'joint', 'time', 'inactive'])
def test_missing_prediction_never_becomes_zero_or_silent_partial_average(tmp_path, missing):
    capture, assets, support = fixture()
    if missing == 'target':
        capture['bindings'] = []
    elif missing == 'joint':
        support['records'][1]['joint_name'] = 'unavailable-wrist'
        support['temporal_pairs'] = []
    elif missing == 'time':
        capture['bindings'][0]['times'] = [0., 1.]
        capture['bindings'][0]['translations'][1] = [1., 0, 0]
    else:
        capture['bindings'][0]['active_intervals'] = [[0., 1.]]
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    summary = result['position_summary']
    assert summary['missing_predictions'] >= 1
    assert summary['prediction_coverage'] < 1 and summary['all_required_mean_error'] is None
    assert all(r['error_m'] is None for r in result['observations'] if not r['available'])
    if result['temporal_pairs']:
        assert not result['temporal_pairs'][0]['available']
        assert result['temporal_summary']['all_required_mean_error'] is None


def test_pairs_do_not_bridge_declared_inactive_intervals(tmp_path):
    capture, assets, support = fixture()
    capture['bindings'][0]['active_intervals'] = [[0., .5], [1.5, 2.]]
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['position_summary']['prediction_coverage'] == 1
    assert not result['temporal_pairs'][0]['available']


@pytest.mark.parametrize('change', ['negative_uncertainty', 'nonfinite_time', 'outside_time', 'duplicate_time',
                                    'reverse_pair', 'wrong_joint_pair', 'pending', 'fitted', 'missing_metadata',
                                    'time_uncertainty', 'wrong_frame'])
def test_rejects_invalid_or_unqualified_observation_metadata(tmp_path, change):
    capture, assets, support = fixture()
    if change == 'negative_uncertainty':support['records'][0]['uncertainty_m'] = -.1
    elif change == 'nonfinite_time':support['records'][0]['time'] = float('nan')
    elif change == 'outside_time':support['records'][1]['time'] = 3.
    elif change == 'duplicate_time':support['records'][1]['time'] = 0.
    elif change == 'reverse_pair':support['temporal_pairs'][0].update(start='last', end='first')
    elif change == 'wrong_joint_pair':support['records'][1]['joint_name'] = 'root'
    elif change == 'pending':support['records'][0]['support'] = 'pending'
    elif change == 'fitted':support['records'][0]['source_method'] = 'fitted_model'
    elif change == 'missing_metadata':support['records'][0].pop('evidence_ids')
    elif change == 'time_uncertainty':support['records'][0]['time_uncertainty_s'] = .005
    elif change == 'wrong_frame':support['coordinate_frame'] = ''
    if change == 'nonfinite_time':
        # Even canonical review sealing refuses nonfinite observations.
        with pytest.raises(ValueError):seal(tmp_path, support)
    else:
        seal(tmp_path, support)
        with pytest.raises(ValueError):evaluate(tmp_path, capture, assets, support)


@pytest.mark.parametrize('tamper', ['source', 'record', 'receipt', 'case', 'review_pending', 'basis_fitted', 'path_escape'])
def test_hash_case_and_review_binding_fail_closed(tmp_path, tamper):
    capture, assets, support = fixture()
    seal(tmp_path, support, decision='pending' if tamper=='review_pending' else 'accept',
         basis='fitted_model' if tamper=='basis_fitted' else 'independent_observations')
    if tamper=='source':(tmp_path/'source.json').write_text('changed')
    elif tamper=='record':support['records'][0]['position_world_m'][0] = .2
    elif tamper=='receipt':(tmp_path/'receipt.json').write_text('{}')
    elif tamper=='case':support['case_sha256'] = 'b'*64
    elif tamper=='path_escape':support['review_receipt']['path'] = '../receipt.json'
    with pytest.raises(ValueError):evaluate(tmp_path, capture, assets, support)


def test_world_joint_fk_and_nonuniform_explicit_times(tmp_path):
    capture, assets, support = fixture()
    q = [math.sqrt(.5), 0, 0, math.sqrt(.5)]
    capture['bindings'][0]['quaternions'] = [q, q]
    support['records'][0].update(time=.25, position_world_m=[-.75, 0, 0], uncertainty_m=0.)
    support['records'][1].update(time=1.75, position_world_m=[.75, 0, 0], uncertainty_m=0.)
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['position_summary']['all_required_mean_error'] < 1e-12
    assert result['temporal_pairs'][0]['dt_s'] == 1.5
    assert result['temporal_pairs'][0]['error_m_s'] < 1e-12


def test_no_supported_records_reports_no_measured_mean(tmp_path):
    capture, assets, support = fixture()
    support['records'] = [dict(id='no-label', target_id='person', joint_name='wrist', time=0.,
                                support='unsupported', reason='occluded')]
    support['temporal_pairs'] = []
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['position_summary']['prediction_coverage'] is None
    assert result['position_summary']['all_required_mean_error'] is None
    assert not result['position_summary']['complete']


@pytest.mark.parametrize('kind', ['rotation', 'revolute', 'prismatic'])
def test_joint_kinematics_match_existing_animation_playback(tmp_path, kind):
    from caesrbench.domains.animated_scene import evaluate_animation
    capture, assets, support = fixture()
    rig = assets['body']['rig']
    rig['joints'][1]['kind'] = kind
    rig['joints'][2]['parent'] = 1
    rig['joints'][2]['rest'][0][3] = 1.
    assets['body']['sha256'] = asset_digest(assets['body'])
    binding = capture['bindings'][0]
    binding['asset_sha256'] = assets['body']['sha256']
    binding['joints']['wrist'] = ([[1., 0, 0, 0], [math.sqrt(.5), 0, 0, math.sqrt(.5)]]
                                  if kind == 'rotation' else [0., 1.2])
    binding['joints']['toe'] = [0., .2]
    for row, time in zip(support['records'], [.25, 1.75]):
        row.update(joint_name='toe', time=time, uncertainty_m=0.,
                   position_world_m=evaluate_animation(capture, assets, time)['targets']['person']['joint_positions']['toe'])
    seal(tmp_path, support)
    result = evaluate(tmp_path, capture, assets, support)
    assert result['position_summary']['all_required_mean_error'] < 1e-12
    assert result['temporal_pairs'][0]['error_m_s'] < 1e-12
