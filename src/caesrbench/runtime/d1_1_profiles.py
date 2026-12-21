"""Candidate D1.1 stage allocations; not a live-run qualification certificate.

Each role needs its own fresh pod and CUDA cache. Active budgets exclude trusted
provisioning and generic warmup. A command cap does not implement the cumulative
stage clock: the controller must independently enforce that clock.
"""

from dataclasses import dataclass

from caesrbench.runtime.execution_profiles import ExecutionProfile


@dataclass(frozen=True)
class StageAllocation:
    role: str
    active_seconds: float
    execution: ExecutionProfile
    snapshot_bytes: int = 512 * 1024**2
    submission_format: str | None = None

    def disclosure(self) -> dict:
        return {
            'role': self.role,
            **({'submission_format': self.submission_format,
                'purpose': 'scene_preparation' if self.role == 'build' else self.role,
                **({'executes_submission_program': False} if self.role != 'development' else {})
               } if self.submission_format else {}),
            'active_seconds': self.active_seconds,
            'execution': self.execution.to_dict(),
            'qualification': 'pending',
            'storage_enforcement': 'kubernetes_ephemeral_storage_eviction_not_hard_quota',
            'shared_memory_accounting': 'included_in_pod_ram',
            'cuda_cache_accounting': 'included_in_workspace',
            'readonly_runtime_storage_mib': self.execution.runtime_storage_mib,
            'runtime_storage_accounting': 'separate_infrastructure_emptydir_outside_workspace_allowance',
            'snapshot_storage_accounting': f'trusted_snapshot_up_to_{self.snapshot_bytes//1024**2}_MiB_plus_compressed_copy_share_workspace',
            'gpu_allocation': ('one_whole_device_no_fractional_vram_quota' if self.execution.gpu_count == 1 else 'whole_devices_no_fractional_vram_quota'),
            'setup_counts_as_active_time': False,
        }


def stage_allocation(role: str, *, active_seconds: float | None = None) -> StageAllocation:
    """Select the approved defaults, allowing independently configured deadlines.

    Working files may grow to the whole stage workspace allowance. Submission and capture each
    have distinct source and internal-workspace limits.
    GPU count alone does not select H100; node admission/identity must verify it.
    """
    defaults = {'development': (8, 32768, 6000),
                'build': (4, 16384, 300), 'judge': (4, 16384, 1200)}
    if role not in defaults:
        raise ValueError('role must be development, build or judge')
    cores, workspace, seconds = defaults[role]
    seconds = seconds if active_seconds is None else active_seconds
    profile = ExecutionProfile(cpu_cores=cores, memory_mib=32768,
        workspace_mib=workspace, workspace_medium='Disk', gpu_count=1,
        command_wall_seconds=seconds, guest_processes=256, guest_open_files=1024,
        guest_file_bytes=workspace*1024**2,
        guest_shm_mib=1024, cuda_cache_mib=4096,
        runtime_storage_mib=8192)
    return StageAllocation(role, seconds, profile,
        snapshot_bytes=(512*1024**2 if role == "development" else workspace*1024**2),
        submission_format="d1-blend-scene-v1")
