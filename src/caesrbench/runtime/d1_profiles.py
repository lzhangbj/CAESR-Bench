"""Task-specific direct Blender scene engineering profiles."""
from caesrbench.runtime.d1_1_profiles import stage_allocation as _allocation
TASKS=('D1.2','D1.3','D1.4','D1.5')
def profile_id(task_id):
    if task_id not in TASKS:raise ValueError('Unknown static reconstruction task')
    if task_id=='D1.2':return 'd1.2-blend-v3-engineering'
    if task_id=='D1.3':return 'd1.3-scannetpp-fullscene-blend-v8-16x4-resources'
    if task_id=='D1.5':return 'd1.5-native-forest-blend-v7-16x4-90m-resources'
    return task_id.lower()+'-blend-v2-engineering'
def stage_allocation(task_id,role,*,active_seconds=None):
    profile_id(task_id)
    if task_id=='D1.3' and role=='judge' and active_seconds is None:
        active_seconds=2400
    if task_id=='D1.5' and role=='judge' and active_seconds is None:
        active_seconds=5400
    allocation = _allocation(role,active_seconds=active_seconds)
    from dataclasses import replace
    if task_id in ('D1.3', 'D1.5'):
        # Larger native-scene artifacts apply to preparation as well. CPU/RAM/GPU
        # increases are the authorized development and judge allocations only.
        allocation = replace(allocation, snapshot_bytes=(4*1024**3 if role == 'development' else allocation.snapshot_bytes))
        if role in ('development', 'judge'):
            allocation = replace(allocation, execution=replace(allocation.execution,
                cpu_cores=16, memory_mib=128*1024, gpu_count=2))
        elif task_id=='D1.5':
            allocation = replace(allocation, execution=replace(allocation.execution, memory_mib=65536))
    return allocation
