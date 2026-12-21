"""Task-owned corpus declarations shared by both C2 execution families."""
def validate_declared(value):
    declared=value.get('case_contract')
    if declared is None:return False
    cases=value['cases']
    if declared.get('task_id')!=value['task_id'] or type(declared.get('case_count')) is not int or declared['case_count']<=0:
        raise ValueError('Invalid task-owned case contract')
    if not isinstance(cases,list) or len(cases)!=declared['case_count'] or len(set(cases))!=len(cases):
        raise ValueError('Invalid declared case count')
    groups=declared.get('groups',{})
    if groups:
        if not isinstance(groups,dict) or any(not isinstance(g,list) or not g for g in groups.values()):raise ValueError('Invalid declared groups')
        flat=[c for group in groups.values() for c in group]
        actual_groups = value.get('case_groups')
        if value.get('corpus_version') is not None:
            actual_groups = value.get('case_groups', value.get('case_splits'))
        if len(flat)!=len(set(flat)) or set(flat)!=set(cases) or actual_groups!=groups:
            raise ValueError('Declared groups must partition the complete corpus')
    return True


from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class CasePolicy:
    legacy_counts: tuple[int, ...]
    grouped_count: int | None = None
    group_sizes: tuple[tuple[str, int], ...] = ()
    split_sizes: tuple[tuple[str, int], ...] = ()
    observations: str = 'multiview_video_only'
    allowed_physics: frozenset[str] = frozenset()
    startup_demo: bool = False
    public_audit: Callable | None = None
    identity_source_dirs: tuple[str, ...] = ()


def _partition(groups, sizes, cases):
    expected = dict(sizes)
    if (not isinstance(groups, dict) or set(groups) != set(expected) or
            any(not isinstance(groups[name], list) or len(groups[name]) != size
                for name, size in expected.items())):
        raise ValueError('Task-owned corpus group sizes differ')
    flat = [case for members in groups.values() for case in members]
    if len(flat) != len(set(flat)) or set(flat) != set(cases):
        raise ValueError('Case groups must partition the complete corpus')


def validate_policy(value, policy, execution_family):
    """Shared structure validation; task-specific choices come from trusted policy."""
    from .corpus import validate_config
    core_corpus = validate_config(value)
    declared = validate_declared(value)
    cases = value['cases']
    if not declared and not core_corpus:
        counts = policy.legacy_counts
        if execution_family == 'c2_common' and value.get('case_splits') is not None:
            if not policy.split_sizes:
                raise ValueError('This task does not support legacy corpus splits')
            counts = (sum(size for _, size in policy.split_sizes),)
            _partition(value['case_splits'], policy.split_sizes, cases)
        if not isinstance(cases, list) or len(cases) not in counts or len(cases) != len(set(cases)):
            raise ValueError('Invalid held-out case count or duplicate cases')
        if execution_family == 'c2_visual' and len(cases) == policy.grouped_count:
            _partition(value.get('case_groups'), policy.group_sizes, cases)
    return declared or core_corpus


def validate_capabilities(value, policy, execution_family):
    declared = value.get('case_contract') is not None
    if execution_family == 'c2_visual':
        expected = value['case_contract']['observations'] if declared else policy.observations
        if value.get('public_observations') != expected:
            raise ValueError('Visual-only or task-owned public observation contract required')
    else:
        physics = value.get('allowed_physics_modules', [])
        if (not isinstance(physics, list) or any(not isinstance(name, str) for name in physics) or
                len(set(physics)) != len(physics) or not set(physics) <= policy.allowed_physics):
            raise ValueError('Invalid task-scoped retained mechanics modules')
        if 'startup_check_demo' in value:
            from .contract import relative
            demo = relative(value['startup_check_demo'])
            if '/' in demo or not policy.startup_demo:
                raise ValueError('Startup check is not supported by this task policy')
