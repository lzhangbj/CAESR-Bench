"""Bound scheduler waiting separately from operational startup and active time."""
import asyncio
from contextlib import asynccontextmanager
import time


class QueueBudget:
    """Count the union of Pod readiness waits, including setup retries."""
    def __init__(self, seconds, *, clock=time.monotonic):
        self.limit = seconds
        self.clock = clock
        self.waiting = set()
        self.began = None
        self.spent = 0.
        self.changed = None

    @property
    def elapsed(self):
        return self.spent + (self.clock()-self.began if self.began is not None else 0.)

    def observe(self, sandbox, waiting):
        if waiting:
            if sandbox in self.waiting:
                return
            if not self.waiting:
                self.began = self.clock()
            self.waiting.add(sandbox)
        else:
            self.waiting.discard(sandbox)
            if not self.waiting and self.began is not None:
                self.spent += self.clock()-self.began
                self.began = None
        if self.changed is not None:
            self.changed()

    def attach(self, sandbox):
        sandbox.queue_observer = self.observe


@asynccontextmanager
async def startup_timeout(session, seconds):
    """Pause setup watchdogs only while an owned Pod is waiting for readiness.

    The asyncio timer remains available to replay's activation gate, which
    disables it before scored execution. Active execution has its own deadline.
    """
    budget = getattr(session, 'queue_budget', None)
    if budget is None:
        budget = session.queue_budget = QueueBudget(getattr(session, '_startup_queue_seconds', 86400))
    started = time.monotonic()
    initial_queue = budget.elapsed
    base_deadline = session.startup_deadline
    async with asyncio.timeout(None) as timer:
        session.timeout = timer

        def refresh():
            now = time.monotonic()
            queued = budget.elapsed-initial_queue
            session.startup_deadline = base_deadline+queued
            if session.activation_attempted or timer.expired():
                return
            if budget.waiting:
                remaining = budget.limit-budget.elapsed
            else:
                remaining = min(seconds-(now-started-queued), session.startup_deadline-now)
            timer.reschedule(asyncio.get_running_loop().time()+max(0., remaining))

        budget.changed = refresh
        for role in ('agent', 'simulator'):
            sandbox = getattr(session, role, None)
            if sandbox is not None:
                budget.attach(sandbox)
        refresh()
        try:
            yield timer
        finally:
            session.startup_deadline = base_deadline+budget.elapsed-initial_queue
            budget.changed = None
            if hasattr(session, 'report'):
                session.report['queue_wait_seconds'] = budget.elapsed
                session.report['queue_limit_seconds'] = budget.limit
