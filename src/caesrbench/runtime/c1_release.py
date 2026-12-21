"""Resolve the explicitly selected C1 engineering release, without admission."""
import argparse
import json
import os
from pathlib import Path


def repository_root():
    configured = os.environ.get('CAESRBENCH_RELEASE_ROOT')
    if configured:
        root = Path(configured).expanduser().resolve()
        if not (root / 'doc/implementation/tasks/C1_RELEASE.json').is_file():
            raise ValueError('CAESRBENCH_RELEASE_ROOT has no C1 release registry')
        return root
    for parent in Path(__file__).resolve().parents:
        if (parent / 'doc/implementation/tasks/C1_RELEASE.json').is_file():
            return parent
    raise ValueError('Set CAESRBENCH_RELEASE_ROOT to the extracted C1 release')


def registry():
    return json.loads((repository_root() / 'doc/implementation/tasks/C1_RELEASE.json').read_text())


def case_path(task_id):
    record = next((row for row in registry()['tasks'] if row['task_id'] == task_id), None)
    if record is None:
        raise ValueError('Unknown C1 task: ' + task_id)
    data_root = os.environ.get('CAESRBENCH_CASES')
    path = Path(data_root).expanduser().resolve() / task_id if data_root else repository_root() / record['case_root']
    if not (path / 'public/TASK.md').is_file():
        raise FileNotFoundError(f'{task_id} inputs are not installed. Provision authorized cases and set CAESRBENCH_CASES; expected {path}')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', help='Resolve an installed case; otherwise list release status')
    args = parser.parse_args()
    print(case_path(args.task) if args.task else json.dumps(registry(), indent=2))


if __name__ == '__main__':
    main()
