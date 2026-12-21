"""Wave-1 case names and scored rows have different report locations."""
from caesrbench.tasks.c3_common.report_schema import result_summary

def report(cleanup=True):
    rows=[dict(case=n,score=s,control_ticks=2400,termination_reason='horizon',policy_status='world_terminal',reference_ticks=560,scoring_id='d93-test',exponent_k=.7) for n,s in [('development_01',20.),('heldout_01',0.)]]
    result=dict(score=10.,cases=rows,case_count=2)
    return dict(status='evaluated',score=10.,result=result,development_cleanup_confirmed=True,
                evaluation=dict(cases=['development_01','heldout_01'],result=result,cleanup_confirmed=cleanup))

def test_named_cases_resolve_scores_and_task_metadata():
    r=result_summary(report(),'D9.3')
    assert r['valid_score'] and r['score']==10 and r['cleanup_confirmed'] is True
    assert r['reference_ticks']==560 and r['scoring_id']=='d93-test'
    assert [(c['case_id'],c['score']) for c in r['cases']]==[('development_01',20.),('heldout_01',0.)]
    assert all(c['control_ticks']==2400 for c in r['cases'])

def test_case_cleanup_failure_is_not_masked():
    assert result_summary(report(False),'D9.3')['cleanup_confirmed'] is False
