"""Portable resource requests and nested guest limits for one execution pod.

Profiles request whole GPUs, never VRAM fractions. Kubernetes owns aggregate
CPU/memory allocation; guest rlimits bound processes, descriptors and file size.
Memory-backed workspaces and shared memory consume the pod's RAM budget.
Disk emptyDir size limits are eviction thresholds, not hard filesystem quotas.
Profiles describe requested limits, not proof of their enforcement.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass, fields
import math
from numbers import Real
from typing import Any, Mapping


@dataclass(frozen=True)
class ExecutionProfile:
    cpu_cores: int = 2
    memory_mib: int = 4096
    workspace_mib: int = 2048
    gpu_count: int = 0
    command_wall_seconds: float = 60
    guest_processes: int = 64
    guest_open_files: int = 128
    guest_file_bytes: int = 16 * 1024 * 1024
    workspace_medium: str = 'Memory'
    guest_shm_mib: int = 0
    cuda_cache_mib: int = 0
    runtime_storage_mib: int = 0
    guest_tmp_mib: int = 0

    def __post_init__(self) -> None:
        bounds = {
            'cpu_cores': (1, 32),
            'memory_mib': (256, 128 * 1024),
            'workspace_mib': (64, 128 * 1024),
            'gpu_count': (0, 2),
            'guest_processes': (16, 256),
            'guest_open_files': (64, 4096),
            'guest_file_bytes': (1024 * 1024, 128 * 1024 ** 3),
            'guest_shm_mib': (0, 4096),
            'cuda_cache_mib': (0, 4096),
            'runtime_storage_mib': (0, 128 * 1024),
            'guest_tmp_mib': (0, 128 * 1024),
        }
        for name, (minimum, maximum) in bounds.items():
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f'{name} must be an integer in [{minimum}, {maximum}]')
        seconds = self.command_wall_seconds
        if (isinstance(seconds, bool) or not isinstance(seconds, Real)
                or not math.isfinite(seconds) or not 0 < seconds <= 86400):
            raise ValueError('command_wall_seconds must be finite and in (0, 86400]')
        if type(self.workspace_medium) is not str or self.workspace_medium not in ('Memory', 'Disk'):
            raise ValueError('workspace_medium must be Memory or Disk')
        if self.workspace_medium == 'Memory' and self.workspace_mib > self.memory_mib:
            raise ValueError('memory-backed workspace must not exceed memory_mib')
        if self.guest_shm_mib > self.memory_mib:
            raise ValueError('shared memory must not exceed memory_mib')
        if self.guest_tmp_mib > self.memory_mib:
            raise ValueError('temporary tmpfs must not exceed memory_mib')
        if self.cuda_cache_mib and (not self.gpu_count or self.cuda_cache_mib > self.workspace_mib):
            raise ValueError('CUDA cache requires a GPU and must fit inside the workspace')
        if self.guest_file_bytes > self.workspace_mib * 1024 ** 2:
            raise ValueError('guest_file_bytes must not exceed workspace capacity')

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> 'ExecutionProfile':
        if not isinstance(value, Mapping):
            raise ValueError('execution profile must be a mapping')
        unknown = set(value) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError('unknown execution profile fields: ' + ', '.join(map(str, unknown)))
        return cls(**dict(value))

    def apply_profile(self, pod: dict[str, Any]) -> dict[str, Any]:
        """Return a changed pod manifest; reject ambiguous container/workspace layouts.

        The template has one execution container and a memory-backed workspace.
        The profile explicitly selects memory or disk backing. Ephemeral storage
        includes disk workspace, container logs and writable layers; it is not a
        dedicated hard disk allocation. Existing non-profile resources stay intact.
        """
        result = deepcopy(pod)
        spec = result.get('spec', {})
        containers = spec.get('containers', [])
        workspaces = [volume for volume in spec.get('volumes', [])
                      if volume.get('name') == 'workspace']
        if len(containers) != 1 or len(workspaces) != 1:
            raise ValueError('profile requires one execution container and one workspace')
        workspace = workspaces[0].get('emptyDir')
        if not isinstance(workspace, dict) or workspace.get('medium') != 'Memory':
            raise ValueError('profile requires a memory-backed workspace emptyDir')
        workspace['medium'] = 'Memory' if self.workspace_medium == 'Memory' else ''
        workspace['sizeLimit'] = f'{self.workspace_mib}Mi'
        if (any(v.get('name')=='runtime' for v in spec.get('volumes', []))
                or any(v.get('name')=='runtime' or v.get('mountPath')=='/runtime'
                       for v in containers[0].get('volumeMounts', []))
                or any(e.get('name')=='CAESRBENCH_RUNTIME_VOLUME'
                       for e in containers[0].get('env', []))):
            raise ValueError('runtime volume/profile configuration collision')
        if self.runtime_storage_mib:
            spec['volumes'].append({'name':'runtime','emptyDir':{
                'medium':'','sizeLimit':f'{self.runtime_storage_mib}Mi'}})
            containers[0].setdefault('volumeMounts',[]).append({'name':'runtime','mountPath':'/runtime'})
            containers[0].setdefault('env',[]).append({'name':'CAESRBENCH_RUNTIME_VOLUME','value':'1'})
        resources = containers[0].setdefault('resources', {})
        for kind in ('requests', 'limits'):
            budget = resources.setdefault(kind, {})
            budget.update(cpu=str(self.cpu_cores), memory=f'{self.memory_mib}Mi',
                          **{'ephemeral-storage': f'{self.workspace_mib+self.runtime_storage_mib}Mi'})
            if self.gpu_count:
                budget['nvidia.com/gpu'] = str(self.gpu_count)
            else:
                budget.pop('nvidia.com/gpu', None)
        return result


def apply_profile(pod: dict[str, Any], profile: ExecutionProfile) -> dict[str, Any]:
    """Functional equivalent of ``profile.apply_profile(pod)``."""
    if not isinstance(profile, ExecutionProfile):
        raise ValueError('validated ExecutionProfile required')
    return profile.apply_profile(pod)
