"""Approved scopes cannot be altered by editing public and private policy together."""
from copy import deepcopy

import pytest

from caesrbench.tasks.d2_reconstruction.evaluation import InvalidCaseError
from caesrbench.tasks.d2_reconstruction.supported_policy import (
    HYBRID_VERSION, TRAFFIC_VERSION, TRAFFIC_FIVE_VERSION, NOMINAL_VERSION, IMAGE_WEIGHTS,
    make_policy, public_policy, validate_policy, rgb_aggregation,
)
from caesrbench.runtime.d2_reconstruction_pilot import judge_metric_for_policy


def fixture(version):
    task, ids = ('D2.3', ['t_left','t_object','t_right']) if version == HYBRID_VERSION else ('D2.5', [f'v{i}' for i in range(5)])
    contract = dict(task_id=task, targets=[dict(target_id=t) for t in ids], renderer='blender-cycles-v1',
                    render_settings=dict(device='CUDA', samples=64, cpu_threads=2, denoise=False, view_transform='Standard'))
    previous = make_policy(contract, dict(weights=dict(geometry=.25,motion=.25,appearance=.25,temporal=.15,interaction=.1)),version=NOMINAL_VERSION)
    return contract, previous, make_policy(contract, previous, version=version)


@pytest.mark.parametrize('version',[HYBRID_VERSION,TRAFFIC_VERSION,TRAFFIC_FIVE_VERSION])
def test_new_scopes_preserve_prior_policy_and_exact_runtime_metric(version):
    contract, previous, policy = fixture(version)
    before = deepcopy(previous)
    validate_policy(policy,public_policy(policy),contract)
    assert previous == before
    assert rgb_aggregation(policy) == 'mean-pixel-credit'
    assert judge_metric_for_policy(policy) == version
    assert sum(policy['weights'].values()) == pytest.approx(1)


def test_hybrid_has_no_duplicate_shape_term_or_hand_physical_attachments():
    _, _, policy = fixture(HYBRID_VERSION)
    assert policy['weights'] == IMAGE_WEIGHTS
    assert policy['appearance_policy']['silhouette_weight'] == 0
    assert not policy['hybrid_motion_policy']['physical_hand_marker_attachments']
    assert policy['hybrid_motion_policy']['shape_motion_coupling']
    assert policy['scales']['joint_m'] == .03


def test_traffic_retains_target_appearance_and_equal_context_subweights():
    _, _, policy = fixture(TRAFFIC_VERSION)
    assert policy['weights'] == dict(geometry=.2,motion=.2,appearance=.2,temporal=.1,interaction=.1,context=.2)
    assert policy['appearance_policy']['silhouette_weight'] == .25
    assert policy['context_policy']['weights'] == dict(nominal_static_geometry=.5,reviewed_bounded_context_rgb=.5)
    assert not policy['context_policy']['full_frame_rgb']
    assert not policy['box_policy']['physical_accuracy_claim']


@pytest.mark.parametrize('version',[HYBRID_VERSION,TRAFFIC_VERSION,TRAFFIC_FIVE_VERSION])
@pytest.mark.parametrize('field,value',[
    ('scales',dict(geometry_m=.1,landmark_px=5,landmark_velocity_px_s=20,joint_m=.03,joint_velocity_m_s=.2,rgb=.1)),
    ('coverage_policy','drop missing references'),
    ('surface_claim','full physical surface accuracy'),
    ('weights',dict(motion=1.)),
    ('observed_geometry',dict(path='never-read',sha256='a'*64)),
])
def test_scope_mutation_rejected_even_if_disclosed(version,field,value):
    contract, _, policy = fixture(version)
    policy[field] = value
    with pytest.raises(InvalidCaseError):
        validate_policy(policy,public_policy(policy),contract)


@pytest.mark.parametrize('version',[HYBRID_VERSION,TRAFFIC_VERSION,TRAFFIC_FIVE_VERSION])
def test_target_inventory_cannot_be_shortened(version):
    contract, old, _ = fixture(version)
    contract['targets'].pop()
    with pytest.raises(ValueError,match='requires'):
        make_policy(contract,old,version=version)


@pytest.mark.parametrize('version',[HYBRID_VERSION,TRAFFIC_VERSION,TRAFFIC_FIVE_VERSION])
def test_subcomponent_definition_is_pinned(version):
    contract, _, policy = fixture(version)
    key = 'hybrid_motion_policy' if version == HYBRID_VERSION else 'context_policy'
    policy[key]['aggregation'] = 'renormalize available targets'
    with pytest.raises(InvalidCaseError,match='disclosure'):
        validate_policy(policy,public_policy(policy),contract)


def test_five_cell_approval_preserves_top_level_and_geometry_weights():
    contract, previous, policy = fixture(TRAFFIC_FIVE_VERSION)
    old = make_policy(contract, previous, version=TRAFFIC_VERSION)
    changed = {key for key in old if old[key] != policy[key]}
    assert changed == {'version','context_policy'}
    context = policy['context_policy']
    assert context['weights'] == old['context_policy']['weights']
    assert context['geometry'] == old['context_policy']['geometry']
    assert context['cell_weights'] == {'first:18':1/6,'first:19':1/3,'first:20':1/6,'later:18':1/6,'later:20':1/6}
    for cls in ('18','19','20'):
        assert sum(v for k,v in context['cell_weights'].items() if k.endswith(':'+cls)) == pytest.approx(1/3)
    context['cell_weights'] = {key:.2 for key in context['cell_weights']}
    with pytest.raises(InvalidCaseError, match='context_policy'):
        validate_policy(policy,public_policy(policy),contract)
