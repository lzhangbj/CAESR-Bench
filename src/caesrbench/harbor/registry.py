"""Load the versioned, fully expanded migration target catalog."""
from importlib.resources import files
import json
from pathlib import Path

from . import SCHEMA_VERSION
from .schema import ContractError, TaskProfile


def load_profiles(path: Path | None = None, *, revision: str = 'first-batch') -> dict[str, TaskProfile]:
    """Select a catalog explicitly; old preparation bindings retain their hashes.

    round2 is a new snapshot, not a silent rewrite of previously bound profiles.
    A caller using an explicit path must not also choose a named revision.
    """
    catalogs = {'first-batch': 'task_profiles.json', 'round2': 'task_profiles_round2.json',
                'round7': 'task_profiles_round7.json'}
    if revision not in catalogs or (path is not None and revision != 'first-batch'):
        raise ContractError('Unknown or ambiguous catalog revision')
    if path is None:
        catalog = files('caesrbench.harbor').joinpath('data/' + catalogs[revision])
        if not catalog.is_file():  # a distribution may omit catalogs only the legacy harness reads
            raise ContractError(f'Catalog revision {revision!r} is not part of this distribution')
        text = catalog.read_text()
    else:
        text = Path(path).read_text()
    raw = json.loads(text)
    if raw.get('schema_version') != SCHEMA_VERSION:
        raise ContractError('Unsupported catalog version')
    result = {}
    for item in raw.get('tasks', []):
        task = TaskProfile.from_dict(item)
        if task.task_id in result:
            raise ContractError(f'Duplicate task {task.task_id}')
        result[task.task_id] = task
    expected = {f'D{d}.{i}' for d in range(1, 10) for i in range(1, 6)}
    if set(result) != expected:
        raise ContractError(f'Catalog coverage mismatch; missing={sorted(expected-set(result))}, extra={sorted(set(result)-expected)}')
    return result
