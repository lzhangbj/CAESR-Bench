"""Explicit D6 execution revision; shared providers must opt in after qualification.

This does not change historical catalogs or authorize a runtime. The resource
account is per stage, including both guests where present, never per guest.
"""
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, TaskProfile

REVISION = 'harbor-d6-execution-20261109-v1'
GIB = 1024**3
TASKS = tuple(f'D6.{i}' for i in range(1, 6))


def execution_resources(task):
    if task not in TASKS:
        raise ContractError('Expected a D6 task')
    gpu = int(task == 'D6.1')
    return dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                memory_limit_mib=32768, gpu_count=gpu,
                gpu_types=['H100 80GB'] if gpu else [],
                workspace_mib=65536, runtime_mib=24576)


def execution_limits(task):
    execution_resources(task)
    limits = dict(workspace_bytes=64*GIB, runtime_bytes=24*GIB,
                  submission_bytes=5*GIB, aggregate_memory_bytes=32*GIB)
    if task in ('D6.2', 'D6.3', 'D6.5'):
        limits.update(scratch_file_bytes=GIB, scratch_entries=20000,
                      descendant_processes=128)
    if task == 'D6.5':
        limits['material_state_bytes'] = 8*1024**2
    return limits


def selected_profile(task):
    resources = execution_resources(task)
    original = load_profiles(revision='round2')[task]
    data = original.data
    execution = next(s for s in data['stages'] if s['stage_id'] == 'execution')
    data['execution_resource_parent_sha256'] = original.sha256
    data['execution_resource_revision'] = REVISION
    execution['resources'] = resources
    execution['resource_semantics'] = dict(
        cpu='16 CPUs from assigned affinity; aggregate stage quota requires validation',
        memory='32 GiB aggregate stage cgroup; sampled RSS is not equivalent to cgroup usage',
        workspace='64 GiB total including submission copies, tmp, caches, output and archives',
        runtime='24 GiB independent runtime volume; no extra writable workspace',
        guests='solver and material share the stage totals; no duplicate per-guest allowance')
    execution['execution_limits'] = execution_limits(task)
    execution['unresolved'] = [
        'New resource policy requires shared provider/worker identity and actual quota qualification.']
    return TaskProfile.from_dict(data)


def sampled_limit_reason(task, *, workspace_bytes, runtime_bytes, rss_bytes,
                         scratch_file_bytes=0, scratch_entries=0, descendants=0):
    """Policy decision on trusted aggregate samples, not a filesystem monitor.

    Callers must count every writable mount and retained submission copy once
    in workspace_bytes (max of apparent and allocated usage). Scratch-only
    counters exclude read-only submissions. Descendants exclude launch parents
    and are not interchangeable with cgroup pids.max (which counts threads).
    """
    limits = execution_limits(task)
    samples = dict(workspace_bytes=workspace_bytes, runtime_bytes=runtime_bytes,
                   aggregate_memory_bytes=rss_bytes, scratch_file_bytes=scratch_file_bytes,
                   scratch_entries=scratch_entries, descendant_processes=descendants)
    if any(type(v) is not int or v < 0 for v in samples.values()):
        raise ContractError('Resource samples must be nonnegative integer counts')
    for name, value in samples.items():
        if name in limits and value > limits[name]:
            return name
    return None


def public_execution_notice(task):
    execution_resources(task)
    device = '1 H100 80GB GPU' if task == 'D6.1' else 'no GPU; final submissions cannot depend on CUDA'
    return (
        f'{task} execution: 16 CPU, 32 GiB RAM, {device}; 64 GiB total workspace '
        '(including submission copies, temporary files, caches, outputs and archives), '
        '24 GiB separate runtime. Submission remains at most 5 GiB within workspace. '
        'Development: 3600 s with GPU; execution: 1200 s per case; judge: 600 s per case. '
        'One frozen submission covers all 12 cases. '
        + ('Two case chains.' if task == 'D6.1' else 'One case chain.')
        + (' Scratch retains 1 GiB per file, 20000 entries and 128 descendant processes '
           '(excluding launch parents); these do not limit read-only submission file counts.'
           if task in ('D6.2', 'D6.3', 'D6.5') else '')
        + (' Public review instances retain controls, history RGB and frame mappings. '
           'Material state retains the 8 MiB encode_state/JSON limit; accepted substeps '
           'commit, failed control frames roll back entirely, checkpoints retain original semantics.'
           if task == 'D6.5' else '')
    )
