"""Explicit per-Pod creation and scheduling clocks; never resource authority.

Each logical Pod gets its own cumulative creation and wait allowances. Queue
fallback reuses that Pod's counters. Paired Pods start waiting on their own UID
confirmation, not when a later Pod is created. The parent receives a conservative
sum envelope; overlapping waits are not double-charged to either Pod.
"""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import time
import uuid

_AUTO_SINK = object()
_CURRENT = ContextVar('caesrbench_allocation_timing', default=None)


def validate_split(create_seconds, queue_seconds):
    if type(create_seconds) is not int or not 0 < create_seconds <= 900:
        raise ValueError('pod_create_seconds must be an integer in 1..900')
    if type(queue_seconds) is not int or not 0 < queue_seconds <= 86400:
        raise ValueError('Split queue_seconds must be an integer in 1..86400')


class AllocationTiming:
    def __init__(self, create_seconds, queue_seconds, *, clock=time.monotonic, phase_sink=None):
        validate_split(create_seconds, queue_seconds)
        self.limits = dict(create=create_seconds, wait=queue_seconds)
        self.clock = clock
        self.started = self.updated = clock()
        self.states = {'entry': 'create'}
        self.used = {'entry': dict(create=0.0, wait=0.0)}
        self.timer = self.attempt_timer = None
        self.attempt_wait_limits = None
        self.closed = False
        self.events = []
        self.allocation_id = uuid.uuid4().hex
        self.phase_sink = phase_sink

    @property
    def overall_end(self):
        return self.started + len(self.states) * sum(self.limits.values())

    def _tick(self):
        now = self.clock()
        if now < self.updated:
            raise RuntimeError('Allocation clock moved backwards')
        elapsed = now - self.updated
        for unit, phase in self.states.items():
            if phase in self.limits:
                self.used[unit][phase] += elapsed
        self.updated = now
        return now

    def check(self):
        if self.closed:
            raise RuntimeError('Allocation clock is closed')
        now = self._tick()
        for unit, used in self.used.items():
            for phase, limit in self.limits.items():
                if used[phase] >= limit:
                    raise TimeoutError('Pod allocation ' + phase + ' allowance exhausted: ' + unit)
        if now >= self.overall_end:
            raise TimeoutError('Pod allocation overall allowance exhausted')
        return now

    def remaining(self, phase, unit=None):
        self.check()
        values = [self.used[unit]] if unit is not None else self.used.values()
        return min(self.limits[phase]-used[phase] for used in values)

    def _reschedule(self):
        now = self.check()
        end = self.overall_end
        attempt_end = end
        for unit, phase in self.states.items():
            if phase in self.limits:
                end = min(end, now+self.limits[phase]-self.used[unit][phase])
            if phase == 'wait' and self.attempt_wait_limits is not None:
                attempt_end = min(attempt_end, now+self.attempt_wait_limits[unit]-self.used[unit]['wait'])
        if self.timer is not None:
            self.timer.reschedule(end)
        if self.attempt_timer is not None:
            self.attempt_timer.reschedule(min(end, attempt_end))

    def begin_units(self, units):
        self.check()
        if (set(self.states) != {'entry'} or not 1 <= len(units) <= 16
                or len(set(units)) != len(units)):
            raise RuntimeError('Allocation units must be bound once')
        preflight = self.used['entry']['create']
        self.states = {unit: 'pending' for unit in units}
        # Common preflight is charged to each Pod; it cannot disappear when the
        # first native transport finally knows the paired topology.
        self.used = {unit: dict(create=preflight, wait=0.0) for unit in units}
        self._reschedule()
        self.publish()

    def phase(self, unit, phase):
        self.check()
        if unit not in self.states or phase not in ('create', 'wait', 'scheduled', 'cleanup'):
            raise RuntimeError('Unknown allocation phase or unit')
        self.states[unit] = phase
        if len(self.events) >= 128:
            raise RuntimeError('Allocation phase evidence bound exceeded')
        self.events.append(dict(unit=unit, phase=phase, elapsed=self.updated-self.started))
        self._reschedule()
        self.publish()

    def snapshot(self):
        if not self.closed:self._tick()
        return dict(schema='caesrbench-allocation-phase-v1',allocation_id=self.allocation_id,
            started_monotonic=self.started,observed_monotonic=self.updated,
            pod_create_seconds=self.limits['create'],queue_seconds=self.limits['wait'],
            overall_end=self.overall_end,closed=self.closed,
            units={unit:dict(phase=phase,creation_elapsed_seconds=self.used[unit]['create'],
                wait_elapsed_seconds=self.used[unit]['wait'],phase_deadline_monotonic=(
                    self.updated+self.limits[phase]-self.used[unit][phase] if phase in self.limits else None))
                for unit,phase in self.states.items()})

    def publish(self):
        if self.phase_sink is not None:self.phase_sink(self.snapshot())

    def receipt(self):
        if not self.closed:
            self._tick()
        return dict(schema='caesrbench-allocation-timing-v1',
            pod_create_seconds=self.limits['create'], queue_seconds=self.limits['wait'],
            elapsed_seconds=self.updated-self.started, units={unit:dict(phase=self.states[unit],
                creation_elapsed_seconds=used['create'], wait_elapsed_seconds=used['wait'])
                for unit,used in self.used.items()}, events=list(self.events),
            cumulative_across_attempts=True, independent_per_pod=True)

    @asynccontextmanager
    async def attempt(self, wait_seconds):
        self.check()
        if self.attempt_timer is not None or wait_seconds <= 0:
            raise RuntimeError('Queue attempt clock cannot overlap or renew')
        self.attempt_wait_limits = {unit:min(self.limits['wait'],used['wait']+wait_seconds)
                                    for unit,used in self.used.items()}
        try:
            async with asyncio.timeout(None) as timer:
                self.attempt_timer = timer
                self._reschedule()
                yield
        finally:
            self.attempt_timer = None
            self.attempt_wait_limits = None

    def check_wait_attempt(self, unit):
        self.check()
        if (self.attempt_wait_limits is None
                or self.used[unit]['wait'] >= self.attempt_wait_limits[unit]):
            raise TimeoutError('Queue attempt waiting allowance exhausted')


def current_allocation_timing(controls):
    create = getattr(controls, 'pod_create_seconds', None)
    if create is None:
        return None
    value = _CURRENT.get()
    if (type(value) is not AllocationTiming or value.closed
            or value.limits != dict(create=create, wait=controls.queue_seconds)):
        raise RuntimeError('Explicit split allocation requires its current bound clock')
    value.check()
    return value


@asynccontextmanager
async def allocation_scope(controls, *, clock=time.monotonic, phase_sink=_AUTO_SINK):
    create = getattr(controls, 'pod_create_seconds', None)
    if create is None:
        async with asyncio.timeout(controls.queue_seconds):
            yield None
        return
    if _CURRENT.get() is not None:
        raise RuntimeError('Allocation scope cannot nest or renew its clock')
    if phase_sink is _AUTO_SINK:
        from caesrbench.runtime.allocation_phase import publish_allocation_phase
        phase_sink = publish_allocation_phase
    if not callable(phase_sink):
        raise RuntimeError('Split allocation requires an explicit phase evidence sink')
    value = AllocationTiming(create, controls.queue_seconds, clock=clock,phase_sink=phase_sink)
    token = _CURRENT.set(value)
    try:
        async with asyncio.timeout_at(value.started+create) as timer:
            value.timer = timer
            value.publish()  # Before any backend.allocate synchronous validation.
            yield value
            value.check()
            if 'entry' in value.states or any(phase!='scheduled' for phase in value.states.values()):
                raise RuntimeError('Split allocation returned without authenticated scheduled units')
    finally:
        value._tick()
        value.closed = True
        value.timer = None
        _CURRENT.reset(token)
        # A publication failure while handling cancellation/timeout must not
        # replace the original exception; parent sees the last active deadline.
        import sys
        if sys.exc_info()[0] is None:value.publish()
        else:
            try:value.publish()
            except Exception:pass


def allocation_timing_kwargs(controls):
    """Do not add a new keyword to legacy/custom sandbox call contracts."""
    timing = current_allocation_timing(controls)
    return {} if timing is None else dict(allocation_timing=timing)


@asynccontextmanager
async def allocation_operation(controls, *, clock=time.monotonic):
    """A direct paired entry may own a clock; nested transport reuses it."""
    if getattr(controls, 'pod_create_seconds', None) is not None and _CURRENT.get() is not None:
        yield current_allocation_timing(controls)
    else:
        async with allocation_scope(controls, clock=clock) as value:
            yield value
