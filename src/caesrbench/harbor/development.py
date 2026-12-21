"""One ready-to-use development session, with trusted explicit submission.

Native CLI/tool adapters must call this controller; this is not a model loop.
Incoming submission files must have been collected by the trusted backend within
the same development deadline, with writers quiesced before collection.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import time

from .budgets import Deadline, development_clock
from .lifecycle import accept_artifact
from .pipeline import ReleasedDevelopment, prepare_backend, validate_admission
from .schema import ContractError


class DevelopmentSession:
    def __init__(self, binding, profile, *, clock=time.monotonic, wall_clock=time.time,
                 diagnostic_plan=None, _clock_anchor=None):
        validate_admission(binding, profile, diagnostic_plan=diagnostic_plan)
        self.binding, self.profile, self.clock, self.wall_clock = binding, profile, clock, wall_clock
        if _clock_anchor is None:
            self.budget, self.start_receipt = development_clock(clock=clock, wall_clock=wall_clock)
        else:
            from .d54_development_controller import _entry_budget
            self.budget,self.start_receipt=_entry_budget(_clock_anchor,binding,profile,clock,wall_clock)
        self.deadline = Deadline(self.budget.deadline)
        self.accepted = None
        self.closed = False
        self.initial_notice = self.budget.context()['notices']

    def get_time(self):
        return self.budget.query()

    def notices(self):
        return self.budget.context()['notices']

    def submit(self, source: Path, destination: Path, *, writer_quiescence,
               validator, max_bytes, max_entries, protection=None):
        if self.closed or self.accepted is not None:
            raise ContractError('Development closed or submission already accepted')
        self.accepted = accept_artifact(source, destination,
            task_id=self.binding.task_id, profile_sha256=self.profile.sha256,
            binding_sha256=self.binding.sha256, deadline=self.deadline,
            stop_writers=writer_quiescence, validator=validator,
            max_bytes=max_bytes, max_entries=max_entries, protection=protection,
            clock=self.clock, wall_clock=self.wall_clock)
        return self.accepted


async def scripted_development(*, binding, profile, backend, driver, controls,
                               clock=time.monotonic, wall_clock=time.time,
                               diagnostic_plan=None):
    """Supervise a trusted scripted driver; no qualification or native CLI claim.

    backend.prepare() precedes first task visibility. driver(session, backend)
    performs tools/collection and explicit submit; the exact deadline spans all
    those actions. The backend is always closed before an execution release.
    """
    validate_admission(binding, profile, controls, diagnostic_plan)
    session = None
    cleanup = None
    try:
        allocation = await prepare_backend(backend, controls,
            diagnostic=diagnostic_plan is not None, clock=clock)
        session = DevelopmentSession(binding, profile, clock=clock, wall_clock=wall_clock,
                                     diagnostic_plan=diagnostic_plan)
        session.start_receipt['allocation'] = allocation
        async with asyncio.timeout(session.budget.remaining()):
            await driver(session, backend)
        if session.deadline.remaining(now=clock()) <= 0:
            raise TimeoutError('Development driver returned after the original deadline')
        if session.accepted is None:
            raise ContractError('Development ended without explicit accepted submission')
        session.accepted.verify()
    finally:
        if session: session.closed = True
        cleanup_end = clock() + controls.cleanup_seconds
        async with asyncio.timeout(controls.cleanup_seconds):
            cleanup = await backend.close()
        if (not isinstance(cleanup, dict) or cleanup.get('cleanup_confirmed') is not True
                or clock() >= cleanup_end):
            raise ContractError('Development resource cleanup is not confirmed')
    return session, ReleasedDevelopment(binding.sha256, session.accepted.receipt_sha256, cleanup)
