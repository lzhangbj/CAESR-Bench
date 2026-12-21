"""Trusted fixed-sample development driver. Submission code runs only in Pods."""
from __future__ import annotations
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs

import asyncio
import inspect
from pathlib import Path
import shutil
import time

from .adapters import ValidationResult
from .development import scripted_development
from .schema import ContractError, FileIdentity, canonical_bytes


def static_submission(root):
    from caesrbench.tasks.c2_visual.contract import validate_submission
    result = validate_submission(root)
    return ValidationResult(True, (), tuple(FileIdentity(p, h) for p, h in result['files'].items()))


class D41DevelopmentBackend:
    def __init__(self, prepared, directory, controls, *, sandbox_factory=None, launch_check=None):
        self.prepared, self.directory, self.controls = prepared, Path(directory), controls
        self.sandbox_factory, self.launch_check = sandbox_factory, launch_check
        self.sandbox = None

    @property
    def setup_deadline(self):
        return self.sandbox.setup_deadline if self.sandbox else None

    async def allocate(self):
        if self.sandbox_factory is None and not callable(self.launch_check):
            raise ContractError('Native diagnostic development requires explicit launch authorization')
        if self.launch_check:
            authorization = self.launch_check()
            if inspect.isawaitable(authorization): authorization = await authorization
            if authorization is False:
                raise ContractError('Diagnostic development launch check denied')
        self.prepared.verify()
        self.directory.mkdir(parents=True, exist_ok=False)
        if self.sandbox_factory is None:
            from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
            factory = C2ClusterSandbox
        else:
            factory = self.sandbox_factory
        resources = {**self.prepared.contract['execution']['stage_resources']['development'],
                     'flexible_resources': True}
        self.sandbox = factory(self.directory/'backend', role='development', resources=resources,
                               phase_seconds=3600, queue_seconds=self.controls.queue_seconds)
        cache = self.directory/'cache'
        cache.mkdir()
        self.sandbox.controller_cache_root = self.sandbox.dependency_cache_root = cache
        return await self.sandbox.prepare_allocation(setup_seconds=self.controls.setup_seconds,
            training_pool=True, cleanup_seconds=self.controls.cleanup_seconds,
            transfer_seconds=self.controls.transfer_seconds, **allocation_timing_kwargs(self.controls))

    async def setup(self):
        return await self.sandbox.prepare_cluster(self.prepared.runtime, self.prepared.public,
                                                   setup_seconds=self.controls.setup_seconds)

    async def close(self):
        if self.sandbox is None:
            return dict(cleanup_confirmed=True, allocated=False)
        return dict(cleanup_confirmed=await self.sandbox.close() is True,
                    stage_id='development', backend='C2ClusterSandbox')


async def develop_sample(*, prepared, binding, profile, plan, sample, output,
                         sandbox_factory=None, launch_check=None, expected_files=None):
    """Copy an approved fixed sample in the guest, collect, explicitly accept, release.

    No simulator or submitted entrypoint is run during scripted development.
    The original D4 static checker inspects the collected snapshot on the host.
    """
    sample, output = Path(sample), Path(output)
    expected = static_submission(sample)
    if expected_files is not None and {f.path:f.sha256 for f in expected.files} != expected_files:
        raise ContractError('Fixed sample differs from approved plan before development')
    controls = plan.limits.control_limits()
    backend = D41DevelopmentBackend(prepared, output/'development_backend', controls,
                                   sandbox_factory=sandbox_factory, launch_check=launch_check)

    async def driver(session, backend):
        (output/'development_clock.json').write_bytes(canonical_bytes(session.start_receipt))
        print(canonical_bytes(dict(event='development_started', **session.start_receipt,
                                  notices=session.initial_notice)).decode(), flush=True)
        async def notices():
            while True:
                await asyncio.sleep(1)
                value = session.notices()
                if value: print(canonical_bytes(dict(event='development_notice', notices=value)).decode(), flush=True)
        notifier = asyncio.create_task(notices())
        try:
            for f in expected.files: f.verify(sample)
            # No private input, manifest or controller credential is transferred.
            await backend.sandbox.put_directory(sample, '/runtime/stage/fixture',
                max_bytes=prepared.contract['limits']['submission_bytes'], submission=True)
            copy = ("from pathlib import Path; import shutil; p=Path('/work/submission'); "
                    "assert not p.is_symlink(); "
                    "assert not p.exists() or not any(p.iterdir()); "
                    "shutil.copytree('/stage/fixture',p,dirs_exist_ok=True)")
            execution = await backend.sandbox.execute(['python3', '-c', copy], session.budget.remaining())
            if (execution.get('exit_code') != 0 or execution.get('cleanup_confirmed') is not True
                    or execution.get('error')):
                raise ContractError('Scripted development writer did not terminate cleanly')
            transfer_end = time.monotonic() + min(controls.transfer_seconds, session.budget.remaining())
            async with asyncio.timeout(max(.001, transfer_end-time.monotonic())):
                collected = output/'collected_submission'
                await backend.sandbox.get_directory('/workspace/session/work/submission', collected,
                    max_bytes=prepared.contract['limits']['submission_bytes'], submission=True)
                actual = static_submission(collected)
                if actual.files != expected.files:
                    raise ContractError('Guest collection differs from approved fixed sample')
                if time.monotonic() >= transfer_end:
                    raise TimeoutError('Development collection protection exceeded')
                session.submit(collected, output/'accepted', writer_quiescence=lambda: True,
                    validator=static_submission, max_bytes=prepared.contract['limits']['submission_bytes'],
                    max_entries=None, protection=controls.transfer)
        finally:
            notifier.cancel()
            await asyncio.gather(notifier, return_exceptions=True)

    session, released = await scripted_development(binding=binding, profile=profile,
        backend=backend, driver=driver, controls=controls, diagnostic_plan=plan)
    (output/'development_release.json').write_bytes(canonical_bytes(dict(
        binding_sha256=released.binding_sha256, accepted_root=str(session.accepted.directory.resolve()),
        accepted_receipt_sha256=released.accepted_receipt_sha256, cleanup=released.cleanup,
        diagnostic_plan_sha256=plan.sha256)))
    # Retain acceptance and audit; large cached runtimes have no further consumer.
    shutil.rmtree(output/'development_backend/cache', ignore_errors=True)
    shutil.rmtree(output/'collected_submission', ignore_errors=True)
    return session.accepted, released
