"""Harbor 0.25.0 environment boundary, with no default execution backend.

Install Harbor separately. A trusted controller must explicitly bind an admitted
transport in the same process. This module does not load credentials, launch a
model, create a Pod, or translate task reports into Harbor rewards.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from importlib.metadata import version
import math
from pathlib import Path
from typing import Callable, Protocol
from uuid import uuid4

from .schema import ContractError

HARBOR_VERSION = '0.25.0'


def require_harbor():
    if version('harbor') != HARBOR_VERSION:
        raise ContractError('This bridge requires Harbor 0.25.0')


require_harbor()
from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.environments.capabilities import EnvironmentCapabilities
from harbor.models.task.config import TaskConfig
from harbor.models.task.task import Task
from harbor.models.trial.config import TrialConfig
from harbor.trial.hooks import TrialEvent
from harbor.trial.trial import Trial

from caesrbench.runtime.agent_time import AgentTimeBudget


class Transport(Protocol):
    """Trusted provider contract. Cancellation must terminate remote commands.

    Factory construction must be side-effect free. start enforces the request's
    resources/network; stop confirms resource release, including partial starts.
    File operations must enforce guest isolation and safe local copy semantics.
    These are provider obligations, not claims established by this adapter.
    """
    async def start(self, *, force_build: bool) -> None: ...
    async def stop(self, *, delete: bool) -> bool: ...
    async def exec(self, command: str, *, cwd, env, timeout_sec, user) -> ExecResult: ...
    async def upload_file(self, source_path: Path, target_path: str) -> None: ...
    async def upload_dir(self, source_dir: Path, target_dir: str) -> None: ...
    async def download_file(self, source_path: str, target_path: Path) -> None: ...
    async def download_dir(self, source_dir: str, target_dir: Path) -> None: ...


@dataclass(frozen=True)
class EnvironmentRequest:
    session_id: str
    environment_name: str
    task_environment: dict
    network_policy: dict


@dataclass(frozen=True)
class _Registration:
    factory: Callable[[EnvironmentRequest], Transport]
    admit: Callable[[EnvironmentRequest], bool]
    capabilities: EnvironmentCapabilities
    setup_seconds: float
    cleanup_seconds: float
    operation_seconds: float


_registrations: ContextVar[dict[str, _Registration]] = ContextVar('harbor_transports', default={})


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ContractError('Finite positive operation budget required')
    return float(value)


@contextmanager
def transport_scope(factory, *, admit, capabilities=None, setup_seconds=1800,
                    cleanup_seconds=300, operation_seconds=600):
    """Bind explicit trusted Python objects; serialized keys alone grant nothing.

    No arbitrary transport import path or host-execution fallback is supported.
    Keep this scope around Trial.create/run. Admission must validate the actual
    request against the controller's immutable task/binding and execution scope.
    """
    if not callable(factory) or not callable(admit):
        raise ContractError('Explicit transport factory and admission required')
    caps = EnvironmentCapabilities.model_validate(capabilities or {})
    if any(getattr(caps, key) for key in ('stream','mounted','docker_compose','dynamic_network_policy','tpus','windows')):
        raise ContractError('Unsupported bridge capability')
    entry = _Registration(factory, admit, caps, _seconds(setup_seconds),
                          _seconds(cleanup_seconds), _seconds(operation_seconds))
    key = uuid4().hex
    token = _registrations.set({**_registrations.get(), key: entry})
    try:
        yield key
    finally:
        _registrations.reset(token)


class CaesrBenchEnvironment(BaseEnvironment):
    """Actual Harbor custom environment, backed only by an admitted transport."""

    def __init__(self, *args, transport_key=None, **kwargs):
        require_harbor()
        self._registration = _registrations.get().get(transport_key)
        if self._registration is None:
            raise ContractError('No live trusted transport scope')
        # Reject before Harbor resolves task environment references from os.environ.
        task_config = kwargs.get('task_env_config') or (args[4] if len(args) > 4 else None)
        if task_config is None or task_config.env or kwargs.get('persistent_env'):
            raise ContractError('Guest credential/environment injection is not supported')
        if kwargs.get('mounts') or any(kwargs.get(k) is not None for k in (
                'override_cpus','override_memory_mb','override_storage_mb','override_gpus','override_tpu')):
            raise ContractError('Resource overrides and host mounts require a new admission')
        self._transport = None
        self._state = 'new'
        self.cleanup_confirmed = False
        self._activity = None
        super().__init__(*args, **kwargs)

    @staticmethod
    def type():
        return 'caesrbench'

    @property
    def capabilities(self):
        return self._registration.capabilities.model_copy(deep=True)

    def _validate_definition(self):
        if not self.environment_dir.is_dir():
            raise ContractError('Harbor environment directory is missing')

    async def start(self, force_build=False):
        if self._state != 'new':
            raise ContractError('Environment start cannot be repeated')
        request = EnvironmentRequest(self.session_id, self.environment_name,
            self.task_env_config.model_dump(mode='json'), self.network_policy.model_dump(mode='json'))
        if self._registration.admit(request) is not True:
            raise ContractError('Transport admission denied')
        self._state = 'starting'
        self._transport = self._registration.factory(request)
        async with asyncio.timeout(self._registration.setup_seconds):
            await self._transport.start(force_build=force_build)
        self._state = 'running'

    async def stop(self, delete=True):
        if self.cleanup_confirmed:
            return
        if not delete:
            raise ContractError('Retaining task resources is not supported')
        if self._transport is not None:
            async with asyncio.timeout(self._registration.cleanup_seconds):
                if await self._transport.stop(delete=True) is not True:
                    raise ContractError('Transport cleanup is unconfirmed')
        self.cleanup_confirmed = True
        self._state = 'closed'

    def begin_activity(self, seconds=3600):
        if self._activity is not None or self._state != 'running':
            raise ContractError('Activity deadline cannot start here or be reset')
        self._activity = AgentTimeBudget(seconds=_seconds(seconds))
        return self._activity.context()

    def get_time(self):
        if self._activity is None:
            raise ContractError('Agent activity has not started')
        return self._activity.query()

    def time_notices(self):
        if self._activity is None:
            raise ContractError('Agent activity has not started')
        return self._activity.context()

    def _ready(self):
        if self._state != 'running':
            raise ContractError('Environment is not running')

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self._ready()
        # Include Harbor's scoped overlays; never silently drop an installed
        # agent's authentication env and pretend the credential boundary is safe.
        if self._merge_env(env):
            raise ContractError('Guest environment injection is not supported')
        limit = self._registration.operation_seconds
        if timeout_sec is not None:
            limit = min(limit, _seconds(timeout_sec))
        if self._activity is not None:
            limit = min(limit, self._activity.remaining())
        if limit <= 0:
            raise TimeoutError('Fixed activity deadline expired')
        async with asyncio.timeout(limit):
            result = await self._transport.exec(command, cwd=cwd, env={},
                timeout_sec=limit, user=self.default_user if user is None else user)
        if not isinstance(result, ExecResult):
            raise ContractError('Transport must return Harbor ExecResult')
        return result

    async def _copy(self, method, source, target):
        self._ready()
        async with asyncio.timeout(self._registration.operation_seconds):
            await getattr(self._transport, method)(source, target)

    async def upload_file(self, source_path, target_path):
        await self._copy('upload_file', Path(source_path), target_path)

    async def upload_dir(self, source_dir, target_dir):
        await self._copy('upload_dir', Path(source_dir), target_dir)

    async def download_file(self, source_path, target_path):
        await self._copy('download_file', source_path, Path(target_path))

    async def download_dir(self, source_dir, target_dir):
        await self._copy('download_dir', source_dir, Path(target_dir))


def export_boundary_task(destination, *, instruction, agent_seconds=3600):
    """Write a Harbor task for interface checks, not an admitted CaesrBench task.

    No tests/reward shim is emitted. Use verifier.disable=True; the task cannot
    masquerade as an officially scored task. Real artifact/verifier export is a
    separate controller integration, consuming accepted and verified receipts.
    """
    require_harbor()
    seconds = _seconds(agent_seconds)
    destination = Path(destination).absolute()
    if destination.exists() or any(p.is_symlink() for p in destination.parents):
        raise ContractError('Task export requires an absent trusted directory')
    config = TaskConfig.model_validate(dict(metadata=dict(caesrbench_boundary_only=True,
        primary_score_allowed=False), agent=dict(timeout_sec=seconds),
        environment=dict(cpus=1,memory_mb=128,storage_mb=64,gpus=0,
                         network_mode='no-network',build_timeout_sec=1800)))
    destination.mkdir(parents=True)
    (destination/'environment').mkdir()
    (destination/'instruction.md').write_text(instruction)
    (destination/'task.toml').write_text(config.model_dump_toml())
    return Task(destination, disable_verification=True)


async def create_boundary_trial(*, task_root, trials_root, trial_name, agent_import_path,
                                transport_key):
    """Use Harbor's real factory and hooks; verifier deliberately remains disabled.

    The agent import path is explicitly supplied by the trusted caller. This
    function supplies no model, credentials, default agent, or backend authority.
    """
    require_harbor()
    config = TrialConfig.model_validate(dict(task=dict(path=str(task_root)),
        trials_dir=str(trials_root), trial_name=trial_name,
        agent=dict(import_path=agent_import_path), verifier=dict(disable=True),
        environment=dict(import_path=CaesrBenchEnvironment.__module__+':CaesrBenchEnvironment',
                         kwargs=dict(transport_key=transport_key))))
    trial = await Trial.create(config)

    async def begin(_event):
        notices = trial.agent_environment.begin_activity(trial.agent_timeout_sec)
        for message in notices['notices']:
            trial.logger.info(message)

    trial.add_hook(TrialEvent.AGENT_START, begin)
    return trial
