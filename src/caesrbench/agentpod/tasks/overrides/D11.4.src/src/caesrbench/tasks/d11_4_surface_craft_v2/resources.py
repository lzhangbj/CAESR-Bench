"""Equal per-unit resources for development, private simulation and judging."""
DEVELOPMENT_SECONDS = 6000


def resource_contract():
    return dict(version='d114-execution-v2', cpu_vcpu=16, ram_gib=32, gpu_count=1,
        gpu_product='NVIDIA-H100-80GB-HBM3', gpu_vram_gib=80, gpu_allocation='exclusive',
        writable_workspace_gib=64, runtime_staging_gib=24, processes=256,
        open_files_per_process=1024, concurrent_units=2,
        roles=['development_with_local_simulation', 'trusted_target_simulation', 'numeric_judging'],
        children='Local simulators and renderers share their parent unit quota',
        concurrency='One development and one target unit; numeric judging follows their shutdown',
        storage_enforcement='Monitored termination and emptyDir eviction thresholds; not synchronous filesystem hard quotas',
        development_wall_seconds=DEVELOPMENT_SECONDS,
        clock='One deadline includes initialization, computation, simulation, rendering, transfer, reset and submission; never renewed',
        gpu_cpu_fallback=False)


def response_slot(operation, actions=0):
    """Post-compute limit; successful responses publish immediately."""
    return 60.0

# Complete responses publish immediately; the request limit is not a minimum wait.
RESPONSE_RELEASE = 'immediate-v1'

RESPONSE_COMPUTE_POLICY = 'request-60s-v1'

# Hidden target policy; local original-world gateways retain reset.
TARGET_RESET_POLICY = 'disabled-v1'
