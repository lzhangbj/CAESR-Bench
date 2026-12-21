"""Explicit D5 November 9 budget revision; frozen catalogs remain unchanged.

Stage wrapper limits cover the shared scope. The compiler has its own 600s
subprocess ceiling; it never grants a fresh scope to the following rollout.
"""
from copy import deepcopy

REVISION = 'd5-time-20261109-v1'
DEVELOPMENT_SECONDS = 3600
EXECUTION_SECONDS = 1200
JUDGE_SECONDS = 600
COMPILER_SECONDS = 600


def profiles():
    from .registry import load_profiles
    from .schema import TaskProfile
    result = load_profiles(revision='round2')
    for task in (f'D5.{n}' for n in range(1, 6)):
        row = deepcopy(result[task].data)
        row['profile'] = REVISION
        slots = 2 if task == 'D5.1' else 1
        row['topology']['case_chain_slots'] = slots
        for stage in row['stages']:
            name = stage['stage_id']
            if name in ('development', 'execution', 'judge', 'compile', 'gate_compile', 'gate_rollout'):
                stage['active_seconds'] = (DEVELOPMENT_SECONDS if name == 'development'
                    else JUDGE_SECONDS if name == 'judge' else EXECUTION_SECONDS)
                stage['concurrency'] = 1 if name == 'development' else slots
                if 'shared_scope_limit_seconds' in stage:
                    stage['shared_scope_limit_seconds'] = EXECUTION_SECONDS
            if task == 'D5.4' and 'inner_limits' in stage:
                stage['inner_limits']['learner'].update(wall_seconds=EXECUTION_SECONDS, cpu_seconds=EXECUTION_SECONDS)
            if name in ('compile', 'gate_compile'):
                stage['compiler_subprocess_seconds'] = COMPILER_SECONDS
        result[task] = TaskProfile.from_dict(row)
    return result


def is_current(profile):
    return profile.data['profile'] == REVISION


def verify_prepared_public(public, task):
    """Reject old or altered public budgets before copying a new installation."""
    from .c2_public import PreparedC2Public, verify_public
    from .schema import ContractError
    if task not in {f'D5.{n}' for n in range(1, 6)} or type(public) is not PreparedC2Public:
        raise ContractError('Exact current D5 public package required')
    profile = profiles()[task]
    verify_public(public, profile)
    return profile
