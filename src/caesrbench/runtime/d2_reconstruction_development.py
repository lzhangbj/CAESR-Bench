"""Explicit numeric-scene acceptance for joint reconstruction, without controller execution."""
import asyncio
from pathlib import Path
import time
import uuid

from caesrbench.runtime.d1_1_development import run_development as shared_development
from caesrbench.runtime.d2_profiles import stage_allocation
from caesrbench.runtime.d2_reconstruction_submission import inspect_snapshot


async def run_development(backend, agent, *, task_id, archive, allocation=None,
                          task_description=None, **kwargs):
    archive = Path(archive)
    archive.mkdir(parents=True, exist_ok=True)
    allocation = allocation or stage_allocation(task_id, 'development')

    async def checkpoint(deadline):
        path = archive/('checkpoint-'+uuid.uuid4().hex)
        await asyncio.wait_for(backend.collect_directory(path, source='submission', freeze=False,
            compressed=True, validate_submission=True), max(0, deadline-time.monotonic()))
        return inspect_snapshot(path, task_id)

    async def submit(deadline):
        return await backend.accept_submission(max(0, deadline-time.monotonic()))

    async def transfer(receipt):
        path = archive/('accepted-'+receipt['id'])
        await backend.transfer_submission(receipt, path)
        actual = inspect_snapshot(path, task_id)
        if actual['digest'] != receipt['digest']:
            raise RuntimeError('Accepted reconstruction bytes do not match receipt')
        return actual

    return await shared_development(backend, agent, allocation=allocation,
        checkpoint=checkpoint, submit=submit, transfer_submission=transfer,
        task_description=task_description or (
            'Reconstruct target geometry, appearance and continuous motion from calibrated images '
            'and generic starting templates. Read /public/TASK.md and /public/interface/README.md. '
            'This is an unofficial engineering pilot. Export and package reconstruction.json and '
            'summary.md, then explicitly submit before the controller deadline; a checkpoint '
            'is not a final submission.'), **kwargs)
