"""D2 engineering allocations; real-data/GPU qualification remains separate."""
from caesrbench.runtime.d1_1_profiles import StageAllocation
from caesrbench.runtime.execution_profiles import ExecutionProfile

TASKS = ('D2.1', 'D2.2', 'D2.3', 'D2.4', 'D2.5')
PUBLIC_BYTES = dict(zip(TASKS, (64, 128, 768, 1024, 2048)))


def profile_id(task_id):
    if task_id not in TASKS:
        raise ValueError('unknown D2 task')
    return task_id.lower() + '-direct-reconstruction-v2'


def stage_allocation(task_id, role, *, active_seconds=None):
    profile_id(task_id)
    large = task_id in TASKS[2:]
    if role == 'development':
        cores, ram, disk, seconds = 8, 65536 if large else 32768, 65536 if large else 32768, 6000
    elif role == 'judge':
        cores, ram, disk, seconds = 4, 65536 if large else 32768, 32768, 1800 if large else 1200
    else:
        raise ValueError('unknown stage')
    seconds = seconds if active_seconds is None else active_seconds
    execution = ExecutionProfile(cpu_cores=cores, memory_mib=ram, workspace_mib=disk,
        gpu_count=1, workspace_medium='Disk', command_wall_seconds=seconds,
        guest_processes=256, guest_open_files=1024, guest_file_bytes=disk*1024**2,
        guest_shm_mib=1024, cuda_cache_mib=4096, runtime_storage_mib=8192)
    return StageAllocation(role, seconds, execution)
