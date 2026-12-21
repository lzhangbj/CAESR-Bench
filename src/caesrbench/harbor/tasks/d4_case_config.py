"""D4 two-chain configuration proposal; never an admission or runtime claim.

Shared publication/owners must explicitly consume this new identity. Historical
catalogs and the native batch route remain unchanged. Unresolved dependencies
are retained, so a generated profile is not evidence of qualification.
"""
from caesrbench.harbor.schema import ContractError, TaskProfile

VERSION = 'd4-two-chain-v1'


def case_profile(base):
    if base.task_id not in {f'D4.{i}' for i in range(1, 6)}:
        raise ContractError('D4 profile required')
    data = base.data
    if not {'development', 'execution', 'judge'} <= {s['stage_id'] for s in data['stages']}:
        raise ContractError('Expected the three D4 stage roles')
    data['profile'] = VERSION + '-' + base.task_id.lower()
    data['topology'] = dict(schema=VERSION, case_chain_slots=2, post_pods=24,
                            development_released_before_post=True,
                            execution_released_before_judge=True)
    short = base.task_id in ('D4.3', 'D4.4')
    for stage in data['stages']:
        name = stage['stage_id']
        if name not in ('development', 'execution', 'judge'):
            continue
        for key in ('batch_cases', 'batch_seconds', 'batch_semantics'):
            stage.pop(key, None)
        seconds = dict(development=3600, execution=180 if short else 1200,
                       judge=300 if short else 600)
        stage['active_seconds'] = seconds[name]
        stage['concurrency'] = 1 if name == 'development' else 2
        stage['budget_scope'] = stage['resource_group'] = name
        stage.pop('shared_scope_limit_seconds', None)
        stage['resources'].update(cpu_request=16, cpu_limit=16,
            memory_request_mib=32768, memory_limit_mib=32768,
            gpu_count=1, gpu_types=['H100 80GB'], workspace_mib=65536, runtime_mib=24576)
    # Remove only old topology declarations; scientific/output limits survive.
    for key in ('batch_cases', 'batch_seconds', 'batch_execution_seconds', 'batch_judge_seconds'):
        data.get('limits', {}).pop(key, None)
    return TaskProfile.from_dict(data)


def compile_case_plan(row, source_root, *, implementation_root, profile):
    """New cloth entry never falls back to the legacy batch compiler mode."""
    from .d4_artifact import compile_plan
    if profile.data.get('topology', {}).get('schema') != VERSION:
        raise ContractError('Explicit D4 two-chain profile required')
    return compile_plan(row, source_root, implementation_root=implementation_root,
                        profile=profile, dispatch_schema='d43-per-case-v1')
