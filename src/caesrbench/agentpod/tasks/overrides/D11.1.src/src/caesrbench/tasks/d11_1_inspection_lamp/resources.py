"""Versioned public entitlement and time constants (no target data)."""
VERSION = 'd111-execution-v1'
DEVELOPMENT_SECONDS = 6000


def resource_contract():
    return dict(version=VERSION, cpu_vcpu=16, ram_gib=32, gpu_count=1,
        gpu_product='NVIDIA-H100-80GB-HBM3', gpu_vram_gib=80, gpu_allocation='exclusive',
        writable_workspace_gib=64, runtime_staging_gib=24,
        processes=256, open_files_per_process=1024,
        children='All child simulators/renderers share the execution unit quota',
        roles=['development_with_local_simulation','trusted_target_simulation','numeric_judging'],
        concurrent_units=2,
        concurrency='One development unit plus one isolated target unit; judging follows development',
        storage_enforcement='Monitored termination and emptyDir eviction thresholds; not synchronous filesystem hard quotas',
        development_wall_seconds=DEVELOPMENT_SECONDS,
        clock='One fixed deadline includes code, simulation, rendering, transfers, reset and submission; no renewal',
        gpu_cpu_fallback=False)

# Publish complete responses immediately; response_slot retains its numeric
# values as compute limits (not minimum latency) for compatibility.
RESPONSE_RELEASE = 'immediate-v1'

# Hidden target policy; local original-world gateways retain reset.
TARGET_RESET_POLICY = 'disabled-v1'
