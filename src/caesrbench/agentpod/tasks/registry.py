"""Task id -> :class:`TaskSpec`, importing ``tasks/<family>.py`` lazily (``D2.3`` -> ``tasks/d2.py``)."""
from __future__ import annotations

import importlib
import re
from pathlib import Path

from caesrbench.agentpod.tasks.spec import TaskSpec

_ID = re.compile(r'D([0-9]+)\.([0-9]+)')
TASKS_DIR = Path(__file__).resolve().parent


class UnknownTask(LookupError):
    pass


def family_module(task_id: str) -> str:
    m = _ID.fullmatch(str(task_id))
    if not m:
        raise UnknownTask(f'bad task id {task_id!r} (expected e.g. D2.3)')
    return f'd{int(m.group(1))}'


def get_task(task_id: str) -> TaskSpec:
    fam = family_module(task_id)
    path = TASKS_DIR / f'{fam}.py'
    try:
        module = importlib.import_module(f'caesrbench.agentpod.tasks.{fam}')
    except ModuleNotFoundError as exc:
        if exc.name != f'caesrbench.agentpod.tasks.{fam}':
            raise
        raise UnknownTask(f'no task family file for {task_id}: add {path} with '
                          f'TASKS = {{{task_id!r}: <factory returning TaskSpec>}}') from None
    tasks = getattr(module, 'TASKS', None)
    if not isinstance(tasks, dict) or task_id not in tasks:
        known = sorted(tasks) if isinstance(tasks, dict) else []
        raise UnknownTask(f'{task_id} is not in TASKS of {path} (known: {known}); add a factory there')
    spec = tasks[task_id]()
    if not isinstance(spec, TaskSpec) or spec.task_id != task_id:
        raise TypeError(f'{path}: TASKS[{task_id!r}] must return a TaskSpec with task_id {task_id!r}')
    return spec


def known_tasks() -> list[str]:
    """Task ids of every family file present (imports them)."""
    out = []
    for p in sorted(TASKS_DIR.glob('d[0-9]*.py')):
        module = importlib.import_module(f'caesrbench.agentpod.tasks.{p.stem}')
        out += sorted(getattr(module, 'TASKS', {}))
    return out
