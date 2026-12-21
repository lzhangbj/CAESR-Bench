"""Receipt lifecycle, cleanup ordering and settings provenance for the new pilot."""
import asyncio
import json
from pathlib import Path
import shutil
from unittest.mock import AsyncMock

import pytest

from caesrbench.runtime.d2_profiles import stage_allocation
from caesrbench.runtime.d2_reconstruction_development import run_development
from caesrbench.runtime.d2_reconstruction_submission import seal_package, inspect_snapshot
from caesrbench.runtime import d2_reconstruction_pilot as pilot


def source_package(root):
    root.mkdir()
    (root/'reconstruction.json').write_text('{}')
    (root/'summary.md').write_text('Static receipt fixture')
    seal_package(root,'D2.1')
    return inspect_snapshot(root,'D2.1')


class Agent:
    frozen = False
    async def next_action(self, context, feedback):
        self.context = context
        return {'type':'finish','explicit':True}
    def freeze(self):self.frozen = True
    def audit_record(self):return {'frozen':self.frozen}


def test_rejected_package_can_be_repaired_before_explicit_acceptance(tmp_path):
    source = tmp_path/'source';expected = source_package(source)
    backend=AsyncMock();backend.clean=True
    backend.accept_submission.side_effect=[ValueError('stale manifest'),
        {'id':'fixed','path':'sealed:fixed','digest':expected['digest']}]
    agent=Agent()
    async def transfer(receipt,path):
        assert agent.frozen
        shutil.copytree(source,path)
    backend.transfer_submission.side_effect=transfer
    result=asyncio.run(run_development(backend,agent,task_id='D2.1',archive=tmp_path/'archive',
        allocation=stage_allocation('D2.1','development',active_seconds=3)))
    assert result['status']=='frozen'
    assert backend.accept_submission.await_count==2
    assert result['snapshot']['digest']==expected['digest']
    assert 'geometry, appearance and continuous motion' in agent.context['task']
    backend.close.assert_not_called()


def test_transferred_source_must_match_immutable_receipt(tmp_path):
    source=tmp_path/'source';expected=source_package(source)
    backend=AsyncMock();backend.clean=True
    backend.accept_submission.return_value={'id':'frozen','path':'sealed:frozen','digest':expected['digest']}
    async def transfer(receipt,path):
        shutil.copytree(source,path)
        (path/'summary.md').write_text('Changed after acceptance')
        seal_package(path,'D2.1')
    backend.transfer_submission.side_effect=transfer
    with pytest.raises(RuntimeError,match='do not match receipt'):
        asyncio.run(run_development(backend,Agent(),task_id='D2.1',archive=tmp_path/'archive',
            allocation=stage_allocation('D2.1','development',active_seconds=3)))


def test_only_recorded_d11_settings_are_reused(tmp_path):
    path=tmp_path/'config.json'
    data=dict(task='D1.1',official_evaluation_authorized=True,requested_model='gpt-6-astra',
        requested_effort='high',provider='codex',agent_requests=None,provider_call_seconds=None,
        account_testing_seconds=None,allocation={'active_seconds':6000})
    path.write_text(json.dumps(data));result=pilot.d1_settings(path)
    assert result['development_seconds']==6000 and result['effort']=='high'
    assert result['basis_sha256']==pilot.sha(path)
    for key,value in [('task','D2.1'),('requested_effort','low'),('agent_requests',10),('provider','claude')]:
        path.write_text(json.dumps({**data,key:value}))
        with pytest.raises(ValueError):pilot.d1_settings(path)


@pytest.mark.parametrize('cleanup', [True,False])
def test_runner_judges_accepted_scene_only_after_development_cleanup(tmp_path,monkeypatch,cleanup):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case=prepare_case(tmp_path/'case',resolution=16, renderer='cpu-triangle-fixture-v1')
    source=tmp_path/'source';expected=source_package(source)
    backend=AsyncMock();backend.clean=True;backend.closed=False;backend.close.return_value=cleanup
    calls=[]
    async def close():calls.append('close');return cleanup
    backend.close.side_effect=close
    setup={'allocation':{'execution':{'gpu_count':1}},'cpu_enforcement':'cpuset'}
    monkeypatch.setattr(pilot,'prepare_stage',AsyncMock(return_value=(backend,setup)))
    monkeypatch.setattr(pilot,'run_development',AsyncMock(return_value={
        'status':'frozen','snapshot':expected,'acceptance':{'digest':expected['digest']}}))
    monkeypatch.setattr('caesrbench.runtime.d1_1_stages.final_resources',AsyncMock(return_value={}))
    async def judge(*args, **kwargs):
        assert calls == ['close']
        assert args[2] == source
        calls.append('judge')
        return {'status':'evaluated','cleanup_confirmed':True,'scores':{
            'metric_version':'d2-joint-reconstruction-metrics-v2','overall_score':23.}}
    judge_mock=AsyncMock(side_effect=judge)
    monkeypatch.setattr(pilot,'judge_capture',judge_mock)
    result=asyncio.run(pilot.run(case,tmp_path/'run',smoke=True,agent_factory=lambda root:(None,Agent())))
    assert result['official_run'] is False and result['benchmark_eligible'] is False
    assert 'build' not in result
    assert result['stages'] == ['development', 'judge']
    if cleanup:
        assert result['status']=='evaluated' and result['overall_score']==23.
        assert calls==['close','judge','close']
    else:
        assert result['status']=='infrastructure_failed' and result['overall_score'] is None
        judge_mock.assert_not_called()


def test_wrong_metric_and_unclean_judge_never_receive_score():
    result={'status':'evaluated','development_cleanup_confirmed':True,
            'build':{'cleanup_confirmed':True},'judge':{'cleanup_confirmed':True,
                'scores':{'metric_version':'legacy-motion-only','overall_score':99.}}}
    with pytest.raises(ValueError,match='metric'):pilot.finalize(result)
    result['judge']['cleanup_confirmed']=False
    pilot.finalize(result)
    assert result['status']=='infrastructure_failed' and result['overall_score'] is None


def test_fresh_case_is_pilot_ready_and_modified_evidence_is_rejected(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case=prepare_case(tmp_path/'case',resolution=16, renderer='cpu-triangle-fixture-v1')
    assert pilot.verify_case(case)[0]=='D2.1'
    (case/'public/TASK.md').write_text('Changed after preparation')
    with pytest.raises(ValueError,match='inventory mismatch'):
        pilot.verify_case(case)


@pytest.mark.parametrize('declared', [None, 45.])
def test_operational_prompt_discloses_effective_scales_without_changing_case(tmp_path, declared):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case=prepare_case(tmp_path/'case',resolution=16,renderer='cpu-triangle-fixture-v1')
    path=case/'public/scoring_policy.json'
    policy=json.loads(path.read_text())
    policy['scales'].pop('angular_velocity_deg_s',None)
    if declared is not None:
        policy['scales']['angular_velocity_deg_s']=declared
    path.write_text(json.dumps(policy))
    original=path.read_bytes()
    public=pilot.operational_public(case,tmp_path/'public','D2.1',6000)
    assert path.read_bytes()==original==(public/'scoring_policy.json').read_bytes()
    assert f'"angular_velocity_deg_s": {90. if declared is None else declared}' in (public/'TASK.md').read_text()


@pytest.mark.parametrize('task,version,scope', [
    ('D2.1', 'd2-joint-reconstruction-v1', 'Recover motion at the disclosed breakpoints.'),
    ('D2.2', 'd2-joint-reconstruction-v1', 'Recover contact motion and target geometry.'),
    ('D2.3', 'd2-arctic-hybrid-reconstruction-v1', 'Score image-supported hands and nominal object fiducials.'),
    ('D2.4', 'd2-image-supported-reconstruction-v1', 'Physical depth is outside this image-supported score.'),
    ('D2.5', 'd2-traffic-nominal-reconstruction-v2', 'Score five visible context cells with equal native-class weight.'),
])
@pytest.mark.parametrize('admitted_mode', [None, 'validation', 'official'])
def test_operational_refresh_preserves_case_scope_and_evidence(tmp_path, task, version, scope, admitted_mode):
    case = tmp_path/'case'
    public = case/'public'
    public.mkdir(parents=True)
    original = f'# {task}\n\n{scope}\n'
    (public/'TASK.md').write_text(original)
    (public/'scene_contract.json').write_text(json.dumps(dict(task_id=task)))
    (public/'scoring_policy.json').write_text(json.dumps(dict(version=version, scales={})))
    (public/'cameras.json').write_text('{"source": "frozen camera evidence"}\n')
    before = {p.name: p.read_bytes() for p in public.iterdir()}
    delivered = pilot.operational_public(case, tmp_path/'delivered', task, 6000,
                                         admitted_mode=admitted_mode)
    text = (delivered/'TASK.md').read_text()
    assert text.count(original) == 1
    assert text.index(original) < text.index('Effective scoring scales')
    assert 'Reconstruct the target objects\' geometry' not in text
    assert {p.name: p.read_bytes() for p in public.iterdir()} == before
    for name in ('scene_contract.json', 'scoring_policy.json', 'cameras.json'):
        assert (delivered/name).read_bytes() == before[name]
    assert json.loads((delivered/'budget.json').read_text())['stages']['development']['active_seconds'] == 6000
