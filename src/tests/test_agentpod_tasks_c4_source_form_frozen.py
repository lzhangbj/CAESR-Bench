"""The files delivered to the agent in the submit-source form of D10.1-D11.5 are frozen (since that form
became the official form): three models must see byte-identical files.

The manifest ``src/caesrbench/agentpod/tasks/c4_source_form_frozen.json`` lists, per task, the sha256 of
every file under ``overrides/<TASK>.src*/`` (path relative to the tasks directory; ``__pycache__`` is
ignored), and the sha256 of the ten adapter modules ``c4_source_trial_d1NN.py``, ``c4_source_trial.py``
and ``c4_source_trial.json``. Regenerate it only deliberately:

    PYTHONPATH=src python3 -B -m tests.test_agentpod_tasks_c4_source_form_frozen --write

Standard library only; unittest.
"""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

TASKS_DIR = Path(__file__).resolve().parents[1] / 'caesrbench' / 'agentpod' / 'tasks'
MANIFEST = TASKS_DIR / 'c4_source_form_frozen.json'
SCHEMA = 'caesrbench-agentpod/c4-source-form-frozen/1'
TASKS = tuple(f'D{f}.{n}' for f in (10, 11) for n in range(1, 6))
MODULES = ('c4_source_trial.py', 'c4_source_trial.json',
           *(f'c4_source_trial_d{t.replace("D", "").replace(".", "")}.py' for t in TASKS))
MESSAGE = ('the files delivered to the agent in the submit-source form are frozen; '
           'changing them needs a deliberate decision and a new manifest')


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_manifest(tasks_dir: Path = TASKS_DIR) -> dict:
    """The manifest computed from the files as they are now."""
    tasks = {}
    for task in TASKS:
        files = {}
        for d in sorted((tasks_dir / 'overrides').glob(f'{task}.src*')):
            if not d.is_dir():
                continue
            for f in sorted(d.rglob('*')):
                if '__pycache__' in f.relative_to(d).parts or f.is_dir():
                    continue
                files[f.relative_to(tasks_dir).as_posix()] = _sha256(f)
        tasks[task] = files
    return {'schema': SCHEMA,
            'decision': 'submit-source form official for D10.1-D11.5; delivered files frozen',
            'tasks': tasks,
            'modules': {m: _sha256(tasks_dir / m) for m in MODULES}}


def write_manifest(tasks_dir: Path = TASKS_DIR, path: Path = MANIFEST) -> dict:
    data = build_manifest(tasks_dir)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    return data


def differences(recorded: dict, actual: dict) -> list:
    out = []
    for section in ('tasks', 'modules'):
        rec, act = recorded.get(section) or {}, actual.get(section) or {}
        groups = ([(t, rec.get(t) or {}, act.get(t) or {}) for t in sorted(set(rec) | set(act))]
                  if section == 'tasks' else [(None, rec, act)])
        for label, r, a in groups:
            for k in sorted(set(r) | set(a)):
                where = f'{label}: {k}' if label else k
                if k not in a:
                    out.append(f'removed {where}')
                elif k not in r:
                    out.append(f'added {where}')
                elif r[k] != a[k]:
                    out.append(f'changed {where}')
    return out


class Frozen(unittest.TestCase):
    def test_manifest_matches_the_delivered_files(self):
        recorded = json.loads(MANIFEST.read_text())
        self.assertEqual(recorded.get('schema'), SCHEMA)
        self.assertEqual(sorted(recorded['tasks']), sorted(TASKS))
        diff = differences(recorded, build_manifest())
        if diff:
            self.fail(MESSAGE + ':\n  ' + '\n  '.join(diff))

    def test_every_task_has_delivered_files(self):
        recorded = json.loads(MANIFEST.read_text())
        for task in TASKS:
            self.assertTrue(any(k.startswith(f'overrides/{task}.src/') for k in recorded['tasks'][task]), task)
        self.assertEqual(sorted(recorded['modules']), sorted(MODULES))

    def test_differences_reports_added_removed_and_changed(self):
        base = {'tasks': {'D10.1': {'a': '1', 'b': '2'}}, 'modules': {'m': '1'}}
        now = {'tasks': {'D10.1': {'a': '1', 'b': '3', 'c': '4'}}, 'modules': {}}
        self.assertEqual(differences(base, now), ['changed D10.1: b', 'added D10.1: c', 'removed m'])
        self.assertEqual(differences(base, base), [])


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        d = write_manifest()
        print(f'wrote {MANIFEST}: {sum(len(v) for v in d["tasks"].values())} override files, '
              f'{len(d["modules"])} modules')
    else:
        unittest.main()
