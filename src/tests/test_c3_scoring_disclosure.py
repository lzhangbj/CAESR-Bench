"""Agent visibility never changes trusted scoring or hides physical goal rules."""
import json
import pytest
from caesrbench.tasks.c3_common.scoring_disclosure import (
    PRIVATE_FIELDS, audit_public_file, specification,
)
from caesrbench.tasks.c3_common import d8_feedback, d9_feedback
from caesrbench.tasks.c3_common.current_scoring import reference_ticks
from caesrbench.tasks.c3_common.wave1_profiles import TASK_PROFILES, task_module, submission_module
from caesrbench.tasks.c3_common.effective_contract import resolve


@pytest.mark.parametrize('task', TASK_PROFILES)
def test_no_scoring_parameters_in_effective_public_contract(task, tmp_path):
    c = resolve(TASK_PROFILES[task])
    path = tmp_path/'contract.json'
    path.write_text(json.dumps(c.public()))
    audit_public_file(path)
    assert c.final_max_actions == (None if task.startswith('D7.') else 20*reference_ticks(task))
    if task.startswith('D8.'):
        module = submission_module(TASK_PROFILES[task])
        assert module.MAX_ROWS == c.final_max_actions


@pytest.mark.parametrize('module', [d8_feedback, d9_feedback])
@pytest.mark.parametrize('progress', [False, True])
def test_feedback_removes_weighted_values_even_with_progress(module, progress):
    trusted = dict(score=87, completion_score=45, completion_delta=15, progress=.75,
        efficiency_score=42, reference_ticks=317, scoring_id='secret-r317',
        subgoals={'goal': {'weight': 15, 'points':15, 'credit':1., 'secret':99}},
        success=False, control_ticks=99)
    original = json.dumps(trusted, sort_keys=True)
    config = module.FeedbackConfig(task_progress=progress, task_failure_details=True)
    for key in ('feedback', 'terminal', 'previous_terminal', 'result'):
        visible = module.visible({key: trusted}, config)[key]
        assert not set(visible) & PRIVATE_FIELDS
        assert visible.get('subgoals') == ({'goal': {'credit': 1.}} if progress else None)
    assert json.dumps(trusted, sort_keys=True) == original


def test_physical_thresholds_and_checkpoint_descriptions_survive():
    raw = dict(subgoals=[dict(name='lift',weight=20,description='Hold 0.5 s')],
        scoring=dict(reference_ticks=300,formula='secret',thresholds=dict(
            shelf_weight_fraction=.8, hand_gap_m=.015, reference_ticks=300)))
    public = specification(raw)
    assert public['subgoals'] == [dict(name='lift', description='Hold 0.5 s')]
    assert public['scoring']['thresholds'] == dict(shelf_weight_fraction=.8, hand_gap_m=.015)
    assert raw['subgoals'][0]['weight'] == 20


@pytest.mark.parametrize('text', ['Each checkpoint earns 15 points.', 'R=300',
    'score = C + 40*G*min(1,300/max(N,1))', 'scoring-id-r300', '每项 15 分。'])
def test_public_package_audit_rejects_numeric_scoring(text, tmp_path):
    path=tmp_path/'EVALUATION.md';path.write_text(text)
    with pytest.raises(ValueError, match='disclosure'):audit_public_file(path)
