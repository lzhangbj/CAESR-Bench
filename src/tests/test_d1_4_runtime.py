"""D1.4 staged runtime isolation and model/body binding lifecycle tests."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, patch

import pytest

from caesrbench.runtime.d1_stages import judge_capture, runtime_files


def test_judge_runtime_imports_without_repository(tmp_path):
    for name, content in runtime_files('D1.4', 'judge').items():
        path = tmp_path/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    code = (
        "import sys;sys.path.insert(0,sys.argv[1]);"
        "from caesrbench.domains import human_capture,human_schema,smplx_numpy;"
        "from caesrbench.tasks.d1_common import judge,evaluation;"
        "from caesrbench.tasks.d1_4_multi_human import body,evaluation"
    )
    result = subprocess.run([sys.executable, '-I', '-c', code, str(tmp_path)],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.rglob('*.npz'))


@pytest.mark.parametrize('transfer_fails', [False, True])
def test_human_judge_binding_and_cleanup_with_body_failure(tmp_path, transfer_fails):
    backend = AsyncMock()
    backend.clean = True
    backend.close.return_value = True
    backend.collect_development_records.return_value = {}
    scores = dict(status='evaluated_engineering', geometry_diagnostic=.5,
                  body=dict(status='invalid_body_artifact', artifact_success=0,
                            union_geometry_retained=True), official_run=False)

    async def collect(destination, **kwargs):
        if transfer_fails:
            raise RuntimeError('broken judge transfer')
        destination.mkdir(parents=True)
        (destination/'report.json').write_text(json.dumps(scores))
        return {}

    backend.collect_directory.side_effect = collect
    model_dir = tmp_path/'models'
    digest = 'b'*64
    with patch('caesrbench.runtime.d1_human.verify_models', return_value=model_dir) as verify, \
            patch('caesrbench.runtime.d1_1_stages.prepare_stage', new=AsyncMock(return_value=(backend, {}))) as setup, \
            patch('caesrbench.runtime.d1_1_stages.run_active', new=AsyncMock(return_value=({'exit_code': 0, 'cleanup_confirmed': True}, None))), \
            patch('caesrbench.runtime.d1_1_stages.final_resources', new=AsyncMock(return_value={})):
        call = judge_capture(tmp_path/'run', 'D1.4', tmp_path/'capture',
                             tmp_path/'private', tmp_path/'public',
                             model_dir=model_dir, accepted_body_sha256=digest)
        if transfer_fails:
            with pytest.raises(RuntimeError, match='broken judge transfer'):
                asyncio.run(call)
        else:
            report = asyncio.run(call)
            assert report['status'] == 'evaluated'
            assert report['scores']['geometry_diagnostic'] == .5
            assert report['scores']['body']['artifact_success'] == 0
        verify.assert_called_once_with(model_dir)
        inputs = setup.call_args.kwargs['inputs']
        assert inputs == dict(capture=tmp_path/'capture', private=tmp_path/'private', models=model_dir)
        script = setup.call_args.kwargs['runtime_override']['judge.py']
        assert digest.encode() in script and b'--require-body-binding' in script
        backend.close.assert_awaited_once()
    persisted = json.loads((tmp_path/'run/report.json').read_text())
    assert persisted['cleanup_confirmed'] is True
    assert persisted['accepted_body_sha256'] == digest
