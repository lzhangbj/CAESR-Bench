"""One public resource/time contract for development, target and judging."""
VERSION = 'd113-execution-v4'
DEVELOPMENT_SECONDS = 6000


def resource_contract():
    return dict(version=VERSION, cpu_vcpu=16, ram_gib=32, gpu_count=1,
        gpu_product='NVIDIA-H100-80GB-HBM3', gpu_vram_gib=80, gpu_allocation='exclusive',
        writable_workspace_gib=64, runtime_staging_gib=24, processes=256,
        open_files_per_process=1024, shared_memory_mib=256, concurrent_units=2,
        roles=['development_with_local_simulation','trusted_target_simulation','numeric_judging'],
        children='Child simulators and renderers share the parent unit entitlement',
        concurrency='One development plus one target unit; judging follows development',
        storage_enforcement='Monitored termination and emptyDir eviction thresholds; not synchronous filesystem hard quotas',
        development_wall_seconds=DEVELOPMENT_SECONDS,
        clock='One deadline includes initialization, computation, simulation, RGB, transfer, reset and submission; no renewal',
        gpu_cpu_fallback=False)

# One-minute request ceiling; retained constants describe the public formula.
TRANSPORT_MIN_SECONDS = 60.0
TRANSPORT_BASE_SECONDS = 60.0
TRANSPORT_ACTION_SECONDS = 0.0

def response_slot(operation, actions=0):
    """Post-compute limit; successful responses publish immediately."""
    return 60.0

# Complete responses publish immediately; the request limit is not a minimum wait.
RESPONSE_RELEASE = 'immediate-v1'

RESPONSE_COMPUTE_POLICY = 'request-60s-v1'

# Hidden target policy; local original-world gateways retain reset.
TARGET_RESET_POLICY = 'disabled-v1'
