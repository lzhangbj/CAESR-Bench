"""Offline tests of hosted stage isolation, receipts and collection lifecycle."""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from caesrbench.runtime import d2_reconstruction_stages as stages
from caesrbench.runtime.d2_reconstruction_submission import seal_package
from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case


@pytest.fixture
def case(tmp_path):
    return prepare_case(tmp_path/'case',resolution=16, renderer='cpu-triangle-fixture-v1')


def test_runtime_bundles_keep_private_logic_out_of_development():
    for task in ('D2.1','D2.2','D2.3','D2.4','D2.5'):
        for role in ('development','judge'):
            files=stages.runtime_files(task,role)
            assert {'warmup.py','warmup_blender.py','scientific_runtime.py','start'} <= files.keys()
            for name,data in files.items():
                if name.endswith('.py'):compile(data,name,'exec')
            if role!='judge':
                assert not any('/tasks/' in name or '/domains/' in name for name in files)
                assert 'judge.py' not in files
            else:
                assert b"/work/case" in files['judge.py']
                assert b'"/public"' in files['judge.py']
                assert b'"/stage/private"' in files['judge.py']
                assert b'/stage/case' not in files['judge.py']
                assert not any(name.endswith(('/synthetic.py','/real.py','/reconstruction_build.py')) for name in files)
            limit=stages.stage_allocation(task,role).execution.guest_file_bytes
            assert f'({limit},{limit})'.encode() in files['warmup.py']
            assert b'caesrbench-reconstruction' in files['scientific_runtime.py']
            if task=='D2.2':
                assert stages.FCL_WHEEL[2].encode() in files['scientific_runtime.py']
                assert b"import fcl" in files['warmup.py']
            else:
                assert b'python_fcl-' not in files['scientific_runtime.py']


def test_disclosures_describe_source_export_and_numeric_judge():
    for role in ('development','judge'):
        data=stages.allocation_disclosure('D2.1',role,active_seconds=17)
        assert data['active_seconds']==17
        assert data['submission_format']=='d2.1-direct-reconstruction-v2'
        assert data['capture_format']=='d2-reconstruction-v1'
        assert data['executes_submission_program']==(role!='judge')
        assert data['official_run'] is False and data['benchmark_eligible'] is False
        assert data['purpose']!='scene_preparation'


@pytest.mark.parametrize('mode', [None, 'validation', 'official'])
def test_interface_context_instructions_match_task(mode):
    traffic = stages.public_interface('D2.5', admitted_mode=mode)['interface/STATUS.md'].decode()
    assert 'Reconstruct static surroundings inside the declared context bounds' in traffic
    assert 'Fixed context must remain unchanged' not in traffic
    for task in ('D2.1', 'D2.2', 'D2.3', 'D2.4'):
        text = stages.public_interface(task, admitted_mode=mode)['interface/STATUS.md'].decode()
        assert 'Fixed context must remain unchanged' in text


def test_preserve_prompt_requires_frozen_instructions_before_installing(tmp_path):
    with pytest.raises(ValueError, match='missing case TASK.md'):
        stages.install_interface(tmp_path, 'D2.5', preserve_prompt=True)
    assert not list(tmp_path.iterdir())


def test_private_input_and_stale_sdk_rejected_before_provisioning(case,tmp_path,monkeypatch):
    provision=AsyncMock(side_effect=AssertionError('must reject before allocation'))
    monkeypatch.setattr(stages.shared,'prepare_stage',provision)
    with pytest.raises(ValueError,match='Input slot'):
        asyncio.run(stages.prepare_stage(tmp_path/'dev','D2.1','development',case/'public',inputs={'private':case/'private'}))
    wrapper=case/'public/interface/blender_submission.py'
    wrapper.write_text('raise RuntimeError("wrong source profile")\n')
    with pytest.raises(ValueError,match='missing or stale'):
        asyncio.run(stages.prepare_stage(tmp_path/'judge','D2.1','judge',case/'public'))
    provision.assert_not_called()


def test_public_private_file_rejected_before_provisioning(case,tmp_path,monkeypatch):
    (case/'public/reference_assets.json').write_text('{}')
    provision=AsyncMock(side_effect=AssertionError('must reject before allocation'))
    monkeypatch.setattr(stages.shared,'prepare_stage',provision)
    with pytest.raises(ValueError):
        asyncio.run(stages.prepare_stage(tmp_path/'dev','D2.1','development',case/'public'))
    provision.assert_not_called()


def test_preparation_uses_new_runtime_and_d2_source_policy(case,tmp_path,monkeypatch):
    backend=object();seen={}
    async def provision(root,role,public,**kwargs):
        Path(root).mkdir();seen.update(kwargs)
        return backend,{'allocation':{'submission_format':'d1-blend-scene-v1'},'ready':True}
    monkeypatch.setattr(stages.shared,'prepare_stage',provision)
    returned,report=asyncio.run(stages.prepare_stage(tmp_path/'stage','D2.1','development',case/'public',active_seconds=31))
    assert returned is backend
    assert seen['public_task_id']=='D2.1'
    assert seen['development_source_policy']=='d2'
    assert seen['require_interface_parity'] is False
    assert 'judge.py' not in seen['runtime_override']
    assert report['allocation']['submission_format']=='d2.1-direct-reconstruction-v2'
    assert report['allocation']['active_seconds']==31
    assert json.loads((tmp_path/'stage/setup.json').read_text())==report


@pytest.mark.parametrize('cleanup',[True,False])
def test_stage_collects_only_after_process_cleanup_and_always_closes(tmp_path,monkeypatch,cleanup):
    submission=tmp_path/'source';submission.mkdir()
    # Static inspection must never execute this source on the controller.
    (submission/'reconstruction.json').write_text('{}')
    (submission/'summary.md').write_text('Offline lifecycle fixture.\n')
    seal_package(submission,'D2.1')
    backend=Mock();backend.clean=True
    backend.close=AsyncMock(return_value=True)
    backend.collect_development_records=AsyncMock(return_value={'files':0})
    async def collect(destination, **kwargs):
        destination.mkdir()
        (destination/'report.json').write_text('{}')
        return {'files':1}
    backend.collect_directory=AsyncMock(side_effect=collect)
    async def prepare(root,*args,**kwargs):
        Path(root).mkdir();return backend,{'ready':True}
    monkeypatch.setattr(stages,'prepare_stage',prepare)
    timer=Mock();timer.report.return_value={'active_seconds':1}
    monkeypatch.setattr(stages.shared,'run_active',AsyncMock(return_value=({'exit_code':0,'cleanup_confirmed':cleanup},timer)))
    monkeypatch.setattr(stages.shared,'final_resources',AsyncMock(return_value={}))
    action=stages.judge_capture(tmp_path/'judge','D2.1',submission,tmp_path/'private',tmp_path/'public')
    if cleanup:
        report=asyncio.run(action)
        assert report['status']=='evaluated'
        backend.collect_directory.assert_awaited_once()
        assert backend.collect_directory.call_args.kwargs['source']=='results'
    else:
        with pytest.raises(RuntimeError,match='cleanup'):asyncio.run(action)
        backend.collect_directory.assert_not_called()
    backend.close.assert_awaited_once()
    timer.cleaned.assert_called_once()
    assert (tmp_path/'judge/report.json').is_file()


def test_removed_build_stage_cannot_be_provisioned(tmp_path):
    with pytest.raises(ValueError, match='stage'):
        stages.runtime_files('D2.4', 'build')
    with pytest.raises(ValueError, match='build stage'):
        stages.allocation_disclosure('D2.4', 'build')
    with pytest.raises(ValueError, match='build stage'):
        asyncio.run(stages.build_submission(tmp_path, 'D2.4', tmp_path, tmp_path))
