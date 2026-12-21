"""Nominal measurement agreement cannot silently become physical truth."""
from copy import deepcopy

import pytest

from caesrbench.tasks.d2_reconstruction.evaluation import InvalidCaseError
from caesrbench.tasks.d2_reconstruction.supported_policy import (
    NOMINAL_VERSION, PIXEL_VERSION, make_policy, public_policy, validate_policy,
    rgb_aggregation,
)


def fixture(task='D2.5', version=NOMINAL_VERSION):
    contract = dict(task_id=task, renderer='blender-cycles-v1',
                    render_settings=dict(device='CUDA', samples=64, cpu_threads=2,
                                         denoise=False, view_transform='Standard'),
                    targets=[dict(target_id='a'), dict(target_id='b')])
    policy = make_policy(contract, dict(weights=dict(geometry=.25, motion=.25,
        appearance=.25, temporal=.25)), version=version)
    return contract, policy


@pytest.mark.parametrize('task', ['D2.3', 'D2.5'])
def test_nominal_disclosure_preserves_unknown_physical_bounds(task):
    contract, policy = fixture(task)
    validate_policy(policy, public_policy(policy), contract)
    record = policy['recorded_measurements']
    assert record['metric_deadband_m'] == 0
    assert record['physical_accuracy_bound_m'] is None
    assert record['sensor_timing_accuracy_bound_s'] is None
    assert not record['physical_accuracy_claim']
    assert rgb_aggregation(policy) == 'mean-pixel-credit'


@pytest.mark.parametrize('key,value', [
    ('physical_accuracy_bound_m', 0), ('physical_accuracy_claim', True),
    ('sensor_timing_accuracy_bound_s', .001), ('metric_deadband_m', .03),
    ('time_basis', 'certified-exposure-time'),
    ('prediction_binding', 'arbitrary-sdk-root-frame'),
])
def test_false_disclosure_rejected_even_if_public_matches(key, value):
    contract, policy = fixture()
    policy['recorded_measurements'][key] = value
    with pytest.raises(InvalidCaseError, match='disclosure'):
        validate_policy(policy, public_policy(policy), contract)


def test_v3_requires_matching_public_disclosure_and_no_first_return_claim():
    contract, policy = fixture()
    public = public_policy(policy)
    del public['recorded_measurements']
    with pytest.raises(InvalidCaseError, match='public/private'):
        validate_policy(policy, public, contract)
    policy['methods']['geometry'] = 'measured-point-to-surface-and-first-return-ray-consistency'
    with pytest.raises(InvalidCaseError, match='semantics'):
        validate_policy(policy, public_policy(policy), contract)


def test_nominal_choice_does_not_relabel_d24_or_mutate_v2():
    with pytest.raises(ValueError, match='only to D2.3 and D2.5'):
        fixture('D2.4')
    contract, old = fixture(version=PIXEL_VERSION)
    snapshot = deepcopy(old)
    new = make_policy(contract, old, version=NOMINAL_VERSION)
    assert old == snapshot
    assert old['weights'] == new['weights']
    assert old['scales'] == new['scales']
    assert 'recorded_measurements' not in public_policy(old)
    validate_policy(old, public_policy(old), contract)


@pytest.mark.parametrize('field,value', [
    ('surface_claim', 'complete hidden surfaces with certified physical accuracy'),
    ('coverage_policy', 'drop missing predictions; renormalize available components'),
])
def test_nominal_cannot_disclose_false_surface_or_coverage_claims(field, value):
    contract, policy = fixture()
    policy[field] = value
    with pytest.raises(InvalidCaseError, match='disclosure'):
        validate_policy(policy, public_policy(policy), contract)
