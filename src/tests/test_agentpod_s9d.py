"""the exclusion list is read from the workspace; evaluate keeps its returned result."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from caesrbench.agentpod import evaluate, nodes


def test_excluded_file_is_the_workspace_file_when_present():
    rel = Path('doc') / 'harbor_migration' / 'agentpod' / 'EXCLUDED_NODES.txt'
    if (nodes.WORKSPACE / rel).is_file():
        assert nodes.EXCLUDED_FILE == nodes.WORKSPACE / rel
    else:
        assert nodes.EXCLUDED_FILE == Path(nodes.__file__).resolve().parents[3] / rel


def test_evaluate_task_saves_the_returned_result(tmp_path, monkeypatch):
    returned = {'ok': True, 'score': 12.5, 'summary': {'cases': 3}, 'path': tmp_path}

    class Evaluation:
        async def evaluate(self, submission, run_dir, cases=None, order_id=None, kube=None):
            run_dir.mkdir(parents=True)
            (run_dir / 'run.json').write_text('{}')
            return returned

    monkeypatch.setattr(evaluate, 'get_task', lambda task_id: SimpleNamespace(evaluation=Evaluation(), notes=''))
    run_dir = tmp_path / 'eval'
    out = asyncio.run(evaluate.evaluate_task('D0.0', tmp_path, run_dir))
    assert out is returned
    saved = json.loads((run_dir / 'evaluation_result.json').read_text())
    assert saved['score'] == 12.5 and saved['summary'] == {'cases': 3} and saved['path'] == str(tmp_path)
    assert not (run_dir / 'evaluation_result.json.tmp').exists()


def test_c2_default_is_every_case_and_first_n_is_explicit(tmp_path, monkeypatch):
    import dataclasses
    import pytest
    from caesrbench.agentpod.tasks import c2_stages, d5_2
    assert c2_stages.InvocationsEvaluation.__dataclass_fields__['default_cases'].default is None
    assert d5_2.D52Evaluation.__dataclass_fields__['default_cases'].default is None
    order = ['c01', 'c02', 'c03']

    @dataclasses.dataclass(frozen=True)
    class Evaluation:
        default_cases: int | None = None

        async def evaluate(self, submission, run_dir, cases=None, order_id=None, kube=None):
            return {'ok': True, 'cases': list(cases) if cases else order[:self.default_cases]}

    monkeypatch.setattr(evaluate, 'get_task', lambda task_id: SimpleNamespace(evaluation=Evaluation(), notes=''))
    run = lambda name, **kw: asyncio.run(evaluate.evaluate_task('D4.1', tmp_path, tmp_path / name, **kw))
    assert run('all')['cases'] == order
    assert run('first', first=1)['cases'] == ['c01'] and run('two', first=2)['cases'] == ['c01', 'c02']
    assert run('named', cases=['c03'])['cases'] == ['c03']
    with pytest.raises(ValueError, match='exclude each other'):
        run('both', cases=['c03'], first=1)
    monkeypatch.setattr(evaluate, 'get_task', lambda task_id: SimpleNamespace(evaluation=object(), notes=''))
    with pytest.raises(ValueError, match='case order'):
        run('none', first=1)


def test_a_failed_save_does_not_change_the_result(tmp_path, capsys):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    evaluate._save_result(blocker, {'ok': True})       # run_dir is a file: the write fails
    assert 'could not write evaluation_result.json' in capsys.readouterr().err
