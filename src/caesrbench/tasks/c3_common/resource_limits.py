"""C3 resource envelope consumed by public metadata and actual Pod allocation."""
CPU_CORES = 8
AGENT_RAM_GIB = 32
SIMULATOR_RAM_GIB = 16
GPU_COUNT = 1
GPU_MODEL = 'NVIDIA H100 80GB HBM3'
WORKSPACE_GIB = 10
RUNTIME_STAGING_GIB = 20
GUEST_PROCESSES = 256
GUEST_OPEN_FILES = 1024
GUEST_FILE_BYTES = 1024**3
GUEST_SHM_MIB = 256


def metadata():
    return dict(cpu=CPU_CORES, ram_gib=AGENT_RAM_GIB, gpu_count=GPU_COUNT,
        gpu_model=GPU_MODEL, workspace_gib=WORKSPACE_GIB, runtime_staging_gib=RUNTIME_STAGING_GIB,
        concurrent_episodes=1,
        guest=dict(processes=GUEST_PROCESSES, open_files=GUEST_OPEN_FILES,
                   file_bytes=GUEST_FILE_BYTES, tmp_mib=0, shm_mib=GUEST_SHM_MIB),
        simulator=dict(cpu=CPU_CORES, ram_gib=SIMULATOR_RAM_GIB, gpu_count=GPU_COUNT,
            gpu_model=GPU_MODEL, scratch_gib=WORKSPACE_GIB, runtime_staging_gib=RUNTIME_STAGING_GIB,
            renderer='Blender 4.5.3 LTS EEVEE through the bridge; GPU reserved for rendering'))
