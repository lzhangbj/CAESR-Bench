"""Public anchor selection and independent reference-support admission checks."""
from copy import deepcopy
import json

import pytest

from caesrbench.tasks.d2_reconstruction.evaluation import InvalidCaseError, evaluate
from caesrbench.tasks.d2_reconstruction.metric_policy import rigid_frame_policy
from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value)+'\n')


@pytest.fixture
def case(tmp_path):
    root = prepare_case(tmp_path/'case', resolution=24, renderer='cpu-triangle-fixture-v1')
    # Test the public first-exposure fallback; no hidden trajectory picks anchors.
    write(root/'public/target_identities.json', [])
    contract = read(root/'public/scene_contract.json')
    policy = rigid_frame_policy(contract, read(root/'public/observations.json'), [])
    for path in (root/'private/scoring.json', root/'public/scoring_policy.json'):
        value = read(path); value['rigid_frame_policy'] = policy; write(path, value)
    return root, read(root/'private/reference_submission.json')


def test_identity_anchor_uses_actual_exposure_not_nominal_identity_timestamp():
    contract = {'targets':[{'target_id':'v0','asset_id':'a0'},
                           {'target_id':'v1','asset_id':'a1'},
                           {'target_id':'person','asset_id':'a2'}],
                'reconstruction':{'assets':{'a0':{'mode':'rigid'},'a1':{'mode':'rigid'},'a2':{'mode':'skinned'}}}}
    observations = [{'path':'observations/early.png','time':.013},
                    {'path':'observations/late.png','time':1.037}]
    identities = {'anchors':[{'actor_id':'v0','source_observation':'observations/late.png','time':1.}]}
    policy = rigid_frame_policy(contract, observations, identities)
    assert policy['anchors'] == {'v0':1.037,'v1':.013}
    # List identity format follows the same rule, regardless of observation order.
    alternate = rigid_frame_policy(contract, reversed(observations),
                                    [{'target_id':'v0','image':'observations/late.png','time':-100}])
    assert alternate == policy


def test_identity_anchor_cannot_select_a_private_or_missing_image():
    contract = {'targets':[{'target_id':'v0','asset_id':'a0'}],
                'reconstruction':{'assets':{'a0':{'mode':'rigid'}}}}
    with pytest.raises(ValueError, match='public image'):
        rigid_frame_policy(contract,[{'path':'observations/a.png','time':0.}],
                           [{'target_id':'v0','image':'private/reference.png'}])


def test_nonobserved_anchor_fails_before_invalid_submission(case):
    root, _ = case
    for path in (root/'private/scoring.json', root/'public/scoring_policy.json'):
        value = read(path); value['rigid_frame_policy']['anchors']['t0'] = .012345
        write(path, value)
    with pytest.raises(InvalidCaseError):
        evaluate({},root)


def test_changing_both_policies_cannot_override_public_identity_selection(case):
    root, _ = case
    observed = {o['time'] for o in read(root/'public/observations.json')}
    assert .25 in observed
    for path in (root/'private/scoring.json', root/'public/scoring_policy.json'):
        value = read(path); value['rigid_frame_policy']['anchors']['t0'] = .25
        write(path, value)
    # Even internally matching policies must follow the public-only selector.
    with pytest.raises(InvalidCaseError):
        evaluate({},root)


def test_reference_absence_at_public_anchor_is_a_case_error(case):
    root, _ = case
    # Use traffic's partial-presence contract to distinguish absent support from
    # malformed curve endpoints. The data remains this tiny synthetic fixture.
    path = root/'public/scene_contract.json'; contract = read(path)
    contract['task_id'] = 'D2.5'; write(path, contract)
    path = root/'private/scoring.json'; scoring = read(path)
    scoring['task_id'] = 'D2.5'; scoring.pop('geometry_metric'); write(path, scoring)
    path = root/'public/scoring_policy.json'; policy = read(path)
    policy.pop('geometry_metric'); write(path, policy)
    path = root/'private/reference_capture.json'; reference = read(path)
    reference['bindings'][0]['active_intervals'] = [[.25,2.]]; write(path,reference)
    with pytest.raises(InvalidCaseError,match='reference presence'):
        evaluate({},root)


def test_reviewed_motion_without_reviewed_anchor_sample_is_a_case_error(case):
    root, _ = case
    path = root/'private/scoring.json'; scoring = read(path)
    scoring['motion']['reference_kind'] = 'reviewed_motion'
    assert 0. not in scoring['motion']['times']
    write(path,scoring)
    with pytest.raises(InvalidCaseError,match='reviewed pose sample'):
        evaluate({},root)


def test_reviewed_rigid_anchor_does_not_silently_assume_exact_frame(case):
    root, submission = case
    path = root/'private/scoring.json'; scoring = read(path)
    scoring['motion']['reference_kind'] = 'reviewed_motion'
    scoring['motion']['times'] = sorted({0.,*scoring['motion']['times']})
    scoring['motion']['orientation_uncertainty_deg'] = 2.
    write(path,scoring)
    report = evaluate(submission,root)
    assert report['overall_score'] is None
    assert not report['qualified']
    for component in ('geometry','motion','temporal'):
        assert not report['components'][component]['available']


def test_unsupported_motion_cannot_supply_an_anchor_for_supported_geometry(case):
    root, submission = case
    path = root/'private/scoring.json'; scoring = read(path)
    scoring['motion']['reference_kind'] = 'fitted_unreviewed'; write(path,scoring)
    report = evaluate(submission,root)
    assert report['overall_score'] is None
    for component in ('geometry','motion','temporal'):
        assert not report['components'][component]['available']
