"""Resolve the single C2 release, including thin selectors and movable packages."""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PATH_FIELDS = ('root', 'resolved_root', 'package', 'candidate', 'public',
               'execution_controller', 'maintenance_controller', 'controller',
               'runtime', 'admission', 'readiness', 'corpus_manifest')


def load(path=None):
    path = Path(path or ROOT/'doc/implementation/tasks/C2_CURRENT.json').resolve()
    fallback_root = path.parents[3] if path.name.endswith('CURRENT.json') and len(path.parents) > 3 and path.parents[2].name == 'doc' else ROOT
    seen = set()
    while True:
        if path in seen:
            raise ValueError('Cyclic C2 release selector')
        seen.add(path)
        data = json.loads(path.read_text())
        if data.get('schema') != 'c2-release-selector-1':
            break
        path = (path.parent/data['release']).resolve()
    data = copy.deepcopy(data)
    root = Path(data.get('repository_root', fallback_root))
    if data.get('schema') == 'c2-release-1' and not root.is_absolute():
        root = path.parent/root
    root = root.resolve()
    rows = data.get('tasks', {})
    if isinstance(rows, dict):
        rows = [dict(row, task=key) for key, row in rows.items()]
    for row in rows:
        for key in PATH_FIELDS:
            if row.get(key) and isinstance(row[key], str):
                row[key] = str(root/row[key])
        if row.get('execution_controller'):
            row.setdefault('controller', row['execution_controller'])
        if row.get('package'):
            row.setdefault('candidate', row['package'])
        if row.get('admission'):
            row.setdefault('readiness', row['admission'])
        # Plans use a portable root placeholder, expanded only when consumed.
        def expand(value):
            if isinstance(value, str):
                import sys
                return value.replace('{release_root}', str(root)).replace('{python}', sys.executable)
            if isinstance(value, list):
                return [expand(v) for v in value]
            if isinstance(value, dict):
                return {k: expand(v) for k, v in value.items()}
            return value
        if 'formal_run_plan' in row:
            row['formal_run_plan'] = expand(row['formal_run_plan'])
    data.update(tasks=rows, repository_root=str(root))
    return path, data


def selected(task, path=None):
    _, data = load(path)
    rows = [row for row in data['tasks'] if row.get('task', row.get('task_id')) == task]
    if len(rows) != 1:
        raise ValueError('Release must select exactly one task: '+task)
    return rows[0]


def runtime_path(task, root=None):
    """Resolve only the trusted runtime selected by the release, never submissions."""
    root = Path(root or ROOT).resolve()
    manifest = root/'release.json'
    selector = manifest if manifest.is_file() else root/'doc/implementation/tasks/C2_CURRENT.json'
    manifest, data = load(selector)
    rows = [row for row in data['tasks'] if row.get('task') == task]
    if len(rows) != 1 or not rows[0].get('runtime'):
        raise ValueError('Release must select one runtime for '+task)
    runtime = Path(rows[0]['runtime']).resolve(strict=True)
    boundary = Path(data['repository_root']).resolve()
    if not runtime.is_relative_to(boundary) or not runtime.is_dir():
        raise ValueError('Selected runtime escapes release or is not a directory')
    return runtime


def corpus_root(candidate, relative):
    """Use the nearest distribution boundary, never a containing checkout's data."""
    candidate = Path(candidate).resolve()
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Invalid corpus design binding')
    for parent in (candidate, *candidate.parents):
        if (parent/'release.json').is_file():
            if not (parent/relative).is_file():
                raise ValueError('Current release is missing its corpus design')
            return parent
    roots = [p for p in (candidate, *candidate.parents) if (p/relative).is_file()]
    if len(roots) != 1:
        raise ValueError('Corpus design repository root is ambiguous or unavailable')
    return roots[0]
