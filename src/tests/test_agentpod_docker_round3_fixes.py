"""Defects found by the Docker evaluation of 40 tasks and the full agent runs (dt10/dt11); no Docker needed."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from caesrbench.agentpod import cli_bundles

SRC = Path(cli_bundles.__file__).resolve().parents[1]           # .../src/<package>
PKG = SRC.name
REPO = SRC.parents[1]


# A5 ------------------------------------------------------------------------------------------------
def test_verify_without_agent_checks_the_built_bundles(tmp_path, monkeypatch, capsys):
    pins = cli_bundles.load_pins()
    assert {'claude', 'codex'} <= set(pins)
    assert cli_bundles.main(['verify', '--root', str(tmp_path)]) == 1              # nothing built
    err = capsys.readouterr().err
    assert f'python -m {PKG}.agentpod.cli_bundles build' in err and '__main__' not in err
    (tmp_path / pins['claude']['bundle']).mkdir(parents=True)                      # only claude built
    monkeypatch.setattr(cli_bundles, 'verify_dir', lambda b, n, p: {'ok': True, 'problems': [], 'files': 1})
    assert cli_bundles.main(['verify', '--root', str(tmp_path)]) == 0
    rows = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    by = {r['agent']: r for r in rows}
    assert by['claude']['ok'] is True and by['codex']['status'] == 'not_built'
    assert f'{PKG}.agentpod.cli_bundles build --agent codex' in by['codex']['hint']
    monkeypatch.undo()
    # naming an agent that was not built fails, as before
    assert cli_bundles.main(['verify', '--root', str(tmp_path), '--agent', 'codex']) == 1
    res = cli_bundles.verify_dir(tmp_path / 'none', 'codex', pins['codex'])
    assert res['ok'] is False and '__main__' not in res['problems'][0]


# A6 ------------------------------------------------------------------------------------------------
def test_scipy_is_a_controller_dependency():
    """D4.2 combines its cases on the controller with a module that imports scipy."""
    import tomllib
    deps = tomllib.loads((REPO / 'pyproject.toml').read_text())['project']['dependencies']
    assert any(d.startswith('scipy') for d in deps)
    assert 'scipy==1.13.1' in (REPO / 'requirements/constraints-py312.txt').read_text().split()
    text = (SRC / 'tasks/d4_2_pneumatic/evaluate.py').read_text()
    assert 'scipy' in text


# A7 ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('rel,var', [('agentpod/tasks/c2_stages.py', 'overview'), ('agentpod/tasks/d5_2.py', 'ov'),
                                     ('agentpod/tasks/d5_4.py', 'overview'), ('agentpod/tasks/d5_5.py', 'overview'),
                                     ('agentpod/tasks/d6_2.py', 'overview'), ('agentpod/tasks/d6_5.py', 'overview'),
                                     ('agentpod/evaluate_c2.py', 'overview')])
def test_c2_error_after_the_cases_is_not_ok(rel, var):
    """Every C2 evaluation sets `ok` from its cases and then combines them; the handler of an error there must set
    `ok` false (a failed evaluation exited 0 with ok true)."""
    tree = ast.parse((SRC / rel).read_text())
    found = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        sets_ok = any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                                                        and t.value.id == var and getattr(t.slice, 'value', None) == 'ok'
                                                        for t in n.targets)
                      for n in ast.walk(ast.Module(body=node.body, type_ignores=[])))
        if not sets_ok:
            continue
        for h in node.handlers:
            if isinstance(h.type, ast.Name) and h.type.id == 'BaseException':
                first = h.body[0]
                assert isinstance(first, ast.Assign) and isinstance(first.value, ast.Constant)
                assert first.value.value is False and first.targets[0].value.id == var
                found += 1
    assert found >= 1


# A8 ------------------------------------------------------------------------------------------------
def test_case_set_search_skips_a_set_that_is_not_shipped(monkeypatch):
    from caesrbench.agentpod import evaluate_c2 as ec
    from caesrbench.agentpod.tasks import c2_scales as cs
    from caesrbench.agentpod.tasks import d6_2

    class Ev:
        def __init__(self, cases):
            self.cases = cases

        def load(self):
            return {'static_input': {'binding': self.cases}, 'invocations': None}

    def d62_evaluation(cases=None):
        if cases == 'v1':
            raise FileNotFoundError('prepared/provider.json')
        return Ev(['a', 'b', 'c'])
    monkeypatch.setattr(d6_2, 'd62_evaluation', d62_evaluation)
    monkeypatch.setattr(ec, 'corpus_order', lambda binding, invocations: list(binding))
    out = cs.task_corpus('D6.2', ['a', 'c'])
    assert out == {'cases': ['a', 'b', 'c'], 'case_set': 'v2'}
    with pytest.raises(cs.RescaleError):
        cs.task_corpus('D6.2', ['zz'])


def test_d54_case_set_search_without_v1(monkeypatch, tmp_path):
    from caesrbench.agentpod.tasks import c2_scales as cs
    from caesrbench.agentpod.tasks import d5_4
    monkeypatch.setattr(d5_4, 'PUB', tmp_path / 'missing')
    monkeypatch.setattr(d5_4, 'load_cases_v2', lambda: {'corpus': {'cases': ['x', 'y']}})
    assert cs.task_corpus('D5.4', ['y']) == {'cases': ['x', 'y']}


# A9 ------------------------------------------------------------------------------------------------
def test_d64_takes_a_bare_submission_directory(tmp_path):
    from caesrbench.agentpod.tasks import d6
    bare = tmp_path / 'sub'
    bare.mkdir()
    assert d6.accepted_run_submission(bare) == bare.resolve()
    run = tmp_path / 'run'
    (run / 'submissions' / '01-explicit').mkdir(parents=True)
    (run / 'result.json').write_text(json.dumps({'submission': {'valid': True, 'path': 'submissions/02-explicit'}}))
    with pytest.raises(ValueError):                          # inside a run: must be its accepted submission
        d6.accepted_run_submission(run / 'submissions' / '01-explicit')
    with pytest.raises(ValueError):
        d6.accepted_run_submission(run / 'submissions')
    with pytest.raises(ValueError):
        d6.accepted_run_submission(run)


def test_d64_default_is_every_case():
    import inspect
    from caesrbench.agentpod.tasks import d6
    assert ')[:3]' not in inspect.getsource(d6)


# A3 ------------------------------------------------------------------------------------------------
def test_bundle_root_override(tmp_path, monkeypatch):
    from caesrbench.agentpod import routes
    monkeypatch.setenv(f'{PKG.upper()}_AGENTPOD_BUNDLE_ROOT', str(tmp_path))
    assert routes.bundle_root() == tmp_path and cli_bundles.default_root() == tmp_path
    monkeypatch.delenv(f'{PKG.upper()}_AGENTPOD_BUNDLE_ROOT')
    assert routes.bundle_root() == routes.DEFAULT_BUNDLE_ROOT
    if not (REPO / 'scripts/oss').is_dir():         # the public release: next to the code, whatever the workspace
        assert routes.DEFAULT_BUNDLE_ROOT == routes.REPO / '.cache/harbor/agentpod'
