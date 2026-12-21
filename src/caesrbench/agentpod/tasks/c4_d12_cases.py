"""Which hidden cases a D12 evaluation uses.

The cases published in the frozen releases were picked by farthest-point selection and cluster at
the bounds of the public parameter ranges (a program that only guesses the range bound on the right
side of the original scores 22-37). The frozen releases are not changed. New cases, drawn uniformly
over the public ranges (``c4_entry.py d12_make_cases``), live in a private table OUTSIDE the
release, in the release's own case-file format:

* the tables are private files on the evaluation host (never in git, never in a Pod other than the
  per-case target Pod that receives one case's parameters, exactly as before);
* ``c4_d12_cases.json`` (tracked) pins each table's sha256 and names the directory;
* ``case_table(task)`` returns ``{'path', 'sha256'}`` for the entry script, or ``None`` for the
  release's published cases. Source: the argument, else ``$CAESRBENCH_C4_D12_CASE_SOURCE``, else
  ``table``. ``release`` selects the published cases (the old ones). There is no silent fallback:
  a missing or unpinned table is an error.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from caesrbench import site_config

SOURCE_ENV = 'CAESRBENCH_C4_D12_CASE_SOURCE'
SOURCES = ('table', 'release')
PIN_FILE = Path(__file__).resolve().with_name('c4_d12_cases.json')
WORKSPACE = site_config.WORKSPACE
REPO = Path(__file__).resolve().parents[4]


def workspace() -> Path:
    return WORKSPACE if WORKSPACE.is_dir() else REPO


def source_setting(source: str | None = None) -> str:
    value = source if source is not None else (os.environ.get(SOURCE_ENV) or 'table')
    if value not in SOURCES:
        raise ValueError(f'D12 case source {value!r}: must be one of {SOURCES}')
    return value


def pins() -> dict:
    data = json.loads(PIN_FILE.read_text())
    if data.get('schema') != 'caesrbench-agentpod/c4-d12-case-tables/1':
        raise ValueError(f'{PIN_FILE.name}: unknown schema')
    return data


def case_table(task_id: str, source: str | None = None) -> dict | None:
    """``{'path', 'sha256', 'tag'}`` of the pinned private table, or None for ``release``."""
    if source_setting(source) == 'release':
        return None
    data = pins()
    pin = (data.get('tables') or {}).get(task_id)
    if not isinstance(pin, dict) or not pin.get('sha256') or not pin.get('file'):
        raise ValueError(f'{task_id}: no pinned private case table in {PIN_FILE.name}')
    name = pin['file']
    if '/' in name or name.startswith('.'):
        raise ValueError(f'{task_id}: bad table file name')
    path = workspace() / data['directory'] / name
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f'{task_id}: the private case table {path} is not on this machine')
    return {'path': str(path), 'sha256': pin['sha256'], 'tag': data.get('tag')}
