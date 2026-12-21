"""Test helper (not a test module): keep C3 unit tests structurally off the cluster.

``enter()`` replaces this process's ``PATH`` with one private temporary directory that holds only
symbolic links to the external tools the C3 test modules need (:data:`TOOLS`, each resolved to its
real path and refused if it resolves to ``kubectl``), so ``shutil.which('kubectl') is None`` while
it is active. ``leave()`` restores the ``PATH`` saved by the matching ``enter()`` and removes that
private directory (and only it). Calls nest: each ``enter()`` pushes the ``PATH`` it found, each
``leave()`` pops it, so several modules loaded in one ``python -m unittest a b c`` process restore
correctly. Use from ``setUpModule``/``tearDownModule``.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

# External commands used by the C3 test modules and the code they exercise (git/tar for source
# snapshots, sh and coreutils for the start-up/preflight scripts run locally, openssl for TLS
# material). Missing tools are skipped (a test needing one then fails visibly).
TOOLS = ('git', 'tar', 'sh', 'bash', 'openssl', 'env', 'mkdir', 'cat', 'head', 'tail', 'timeout', 'rm',
         'ls', 'echo', 'sleep', 'printf', 'cp', 'mv', 'chmod', 'date', 'sed', 'grep', 'tr', 'wc', 'du',
         'touch', 'test', 'true', 'false', 'id', 'kill', 'ps', 'sort', 'uniq', 'cut', 'dirname',
         'basename', 'readlink', 'stat', 'sha256sum', 'gzip', 'find', 'xargs', 'python3')

_STACK: list = []


def _is_kubectl(path: str) -> bool:
    return Path(path).name.startswith('kubectl') or Path(os.path.realpath(path)).name.startswith('kubectl')


def enter(tools=TOOLS) -> Path:
    """Switch PATH to a fresh private directory of tool links; returns that directory."""
    old = os.environ.get('PATH')
    tmp = tempfile.TemporaryDirectory(prefix='c3-offline-path-')
    bin_dir = Path(tmp.name)
    for tool in tools:
        found = shutil.which(tool, path=old)
        if not found:
            continue
        if _is_kubectl(found):
            tmp.cleanup()
            raise RuntimeError(f'{tool} resolves to kubectl ({found})')
        (bin_dir / tool).symlink_to(os.path.realpath(found))
    _STACK.append((old, tmp))
    os.environ['PATH'] = str(bin_dir)
    if shutil.which('kubectl') is not None:          # cannot happen; checked anyway
        leave()
        raise RuntimeError('kubectl still on PATH')
    return bin_dir


def leave() -> None:
    """Undo the most recent ``enter()``: restore its PATH and remove its private directory."""
    old, tmp = _STACK.pop()
    if old is None:
        os.environ.pop('PATH', None)
    else:
        os.environ['PATH'] = old
    tmp.cleanup()


def active_dir() -> str | None:
    """The private directory of the innermost active ``enter()`` (None when none)."""
    return _STACK[-1][1].name if _STACK else None
