"""c4_official.check_ancestor in a history-less export (a private mirror branch): the required commit object does
not exist there, so the snapshot's own tree must hold the shared model table instead (restore drill, 2026-11-15)."""
import subprocess
from pathlib import Path

import pytest

from caesrbench.agentpod.tasks import c4_official as c4


def _git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path: Path, routes_text):
    repo = tmp_path / 'repo'
    (repo / 'src/caesrbench/agentpod').mkdir(parents=True)
    _git(tmp_path, 'init', '-q', str(repo))
    (repo / 'README.md').write_text('export\n')
    if routes_text is not None:
        (repo / 'src/caesrbench/agentpod/routes.py').write_text(routes_text)
    _git(repo, 'add', '-A')
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', 'export')
    return repo, _git(repo, 'rev-parse', 'HEAD')


def test_export_without_history_passes_when_the_model_table_is_in_the_snapshot(tmp_path, monkeypatch):
    repo, head = _repo(tmp_path, 'MODELS = {}\n')
    monkeypatch.setattr(c4, 'WS', repo)
    c4.check_ancestor(head)


@pytest.mark.parametrize('routes_text', [None, 'TABLE = {}\n'])
def test_export_without_history_is_refused_without_the_model_table(tmp_path, monkeypatch, routes_text):
    repo, head = _repo(tmp_path, routes_text)
    monkeypatch.setattr(c4, 'WS', repo)
    with pytest.raises(c4.Refused) as exc:
        c4.check_ancestor(head)
    assert 'history-less export' in str(exc.value)


def test_development_repository_still_uses_ancestry(tmp_path, monkeypatch):
    repo, first = _repo(tmp_path, 'MODELS = {}\n')
    monkeypatch.setattr(c4, 'WS', repo)
    monkeypatch.setattr(c4, 'REQUIRED_ANCESTOR', first[:8])
    c4.check_ancestor(first)                              # the commit itself counts as containing it
    orphan = _git(repo, 'commit-tree', _git(repo, 'rev-parse', 'HEAD^{tree}'), '-m', 'unrelated')
    with pytest.raises(c4.Refused) as exc:
        c4.check_ancestor(orphan)                         # same tree, but the required commit is not an ancestor
    assert 'does not contain' in str(exc.value)
