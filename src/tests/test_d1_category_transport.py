"""Current metric identity must survive private judge-stage allowlists."""
import json
from pathlib import Path

import pytest

from caesrbench.runtime.d1_smoke import private_bundle
from caesrbench.runtime.d1_3_evaluation import reference_subset
from caesrbench.tasks.c1_scoring import policy


def fixture(tmp_path, task):
    case=tmp_path/'case'; private=case/'private'; private.mkdir(parents=True)
    (private/'reference.json').write_text(json.dumps(dict(task_id=task,cameras=dict(inputs=[],hidden=[]))))
    (private/'reference.npz').write_bytes(b'fixture')
    (private/'category_scoring.json').write_text(json.dumps(policy(task)))
    (private/'oracle.blend').write_bytes(b'excluded')
    return case, private


@pytest.mark.parametrize('task', ['D1.2','D1.3','D1.4'])
def test_private_bundle_preserves_current_policy_without_reference_scene(tmp_path, task):
    case, private=fixture(tmp_path,task)
    copied=private_bundle(case,tmp_path/'bundle')
    assert (copied/'category_scoring.json').read_bytes()==(private/'category_scoring.json').read_bytes()
    assert not (copied/'oracle.blend').exists()


def test_score_subset_preserves_policy_but_alignment_does_not_need_it(tmp_path):
    case, private=fixture(tmp_path,'D1.3')
    (private/'support_audit').mkdir();(private/'support_audit/fit_support.npz').write_bytes(b'fixture')
    packed=private_bundle(case,tmp_path/'packed')
    # The phase helper receives the packed private root used in real judging.
    (packed/'support_audit').mkdir();(packed/'support_audit/fit_support.npz').write_bytes(b'fixture')
    score=reference_subset(packed,'score',tmp_path/'score')
    align=reference_subset(packed,'align',tmp_path/'align')
    assert (score/'category_scoring.json').read_bytes()==(private/'category_scoring.json').read_bytes()
    assert not (align/'category_scoring.json').exists()
    assert not (score/'oracle.blend').exists()


def test_rejects_wrong_task_policy_before_judge_transport(tmp_path):
    case,private=fixture(tmp_path,'D1.3')
    (private/'category_scoring.json').write_text(json.dumps(policy('D1.2')))
    with pytest.raises(ValueError,match='Category policy differs'):
        private_bundle(case,tmp_path/'bundle')
    with pytest.raises(ValueError,match='Category policy differs'):
        reference_subset(private,'score',tmp_path/'score')
