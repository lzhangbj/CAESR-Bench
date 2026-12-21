"""Queue waiting cannot consume active/setup budgets or wait indefinitely."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from caesrbench.tasks.c3_common.startup_queue import QueueBudget, startup_timeout


def test_overlapping_pods_and_retries_share_one_queue_budget():
    now = [0.]
    budget = QueueBudget(86400, clock=lambda: now[0])
    budget.observe('agent', True)
    now[0] = 10
    budget.observe('simulator', True)
    now[0] = 20
    budget.observe('agent', False)
    now[0] = 30
    budget.observe('simulator', False)
    assert budget.elapsed == 30
    now[0] = 100
    budget.observe('retry', True)
    now[0] = 110
    budget.observe('retry', False)
    assert budget.elapsed == 40


def state(queue=.5):
    return SimpleNamespace(queue_budget=QueueBudget(queue), startup_deadline=time.monotonic()+.08,
                           activation_attempted=False, report={})


def test_queue_pauses_setup_watchdog_and_preserves_active_budget():
    async def run():
        session = state()
        session.active_deadline = 12345
        original = session.startup_deadline
        async with startup_timeout(session, .08):
            session.queue_budget.observe('pod', True)
            await asyncio.sleep(.12)
            session.queue_budget.observe('pod', False)
            await asyncio.sleep(.01)
        assert session.startup_deadline >= original+.12
        assert session.active_deadline == 12345
        assert session.report['queue_wait_seconds'] >= .12
    asyncio.run(run())


def test_unqueued_setup_still_times_out():
    async def run():
        session = state()
        with pytest.raises(TimeoutError):
            async with startup_timeout(session, .02):
                await asyncio.sleep(1)
    asyncio.run(run())


def test_queue_exhaustion_cancels_and_allows_cleanup():
    async def run():
        session = state(.02)
        cleaned = False
        with pytest.raises(TimeoutError):
            async with startup_timeout(session, .08):
                session.queue_budget.observe('pod', True)
                try:
                    await asyncio.sleep(1)
                finally:
                    session.queue_budget.observe('pod', False)
                    cleaned = True
        assert cleaned
        assert not session.queue_budget.waiting
    asyncio.run(run())


def test_replay_activation_disables_only_startup_timer():
    async def run():
        session = state()
        async with startup_timeout(session, .02) as timer:
            session.activation_attempted = True
            timer.reschedule(None)
            await asyncio.sleep(.04)
    asyncio.run(run())
