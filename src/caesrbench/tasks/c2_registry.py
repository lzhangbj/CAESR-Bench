"""Trusted task registrations for the shared C2 execution families.

Candidate documents never select Python modules or grant support capabilities.
"""
from importlib import import_module
from pathlib import Path

_REGISTRATIONS = {
    'c2_visual': {
        'D4.1': 'd4_common', 'D4.2': 'd4_common', 'D4.5': 'd4_common',
        'D5.0': 'd5_common', 'D5.1': 'd5_common', 'D6.1': 'd6_common',
    },
    'c2_common': {
        'D4.1': 'd4_common', 'D5.0': 'd5_common', 'D5.1': 'd5_common', 'D6.1': 'd6_common',
    },
}

_CORPUS_OWNERS = {f'D{family}.{task}': f'd{family}_common'
                  for family in (4, 5, 6) for task in range(1, 6)}


def corpus_policy_for(task_id, version):
    try:
        owner = _CORPUS_OWNERS[task_id]
    except (KeyError, TypeError):
        raise ValueError('Unknown task for versioned C2 corpus') from None
    return import_module('caesrbench.tasks.' + owner + '.c2_policy').corpus_policy(task_id, version)


def policy_for(task_id, execution_family):
    try:
        owner = _REGISTRATIONS[execution_family][task_id]
    except (KeyError, TypeError):
        raise ValueError('Unknown task for C2 execution family') from None
    return import_module('caesrbench.tasks.' + owner + '.c2_policy').policy(task_id, execution_family)


def policy_sources(root):
    """Bind registry and every registered policy, including lazy imports."""
    root = Path(root)
    owners = sorted({owner for tasks in _REGISTRATIONS.values() for owner in tasks.values()})
    return [root / 'src/caesrbench/tasks/c2_registry.py',
            *(root / 'src/caesrbench/tasks' / owner / name for owner in owners
              for name in ('__init__.py', 'c2_policy.py'))]
