"""Session-owned deadline notices; timers never call an agent or extend a budget.

The controller must enforce ``deadline_monotonic`` on executions independently
of notification delivery. Keep one instance across retries in a session.
"""

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import math
import threading
import time
from typing import Callable, Protocol

from .agent_time import AgentTimeBudget, DEFAULT_AGENT_SECONDS, FINALIZATION_SECONDS, reminder_message


class CancelHandle(Protocol):
    def cancel(self) -> None: ...


def _call_later(delay: float, callback: Callable[[], None]) -> CancelHandle:
    timer = threading.Timer(delay, callback)
    timer.daemon = True
    timer.start()
    return timer


@dataclass(frozen=True)
class DeadlineNotice:
    kind: str
    scheduled_at_utc: str
    delivered_at_utc: str
    scheduled_at_monotonic: float
    delivered_at_monotonic: float
    deadline_utc: str
    remaining_seconds: float
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


class DeadlineNotifications:
    """Start once when evidence is released; freeze when submission is frozen.

    ``call_later(delay, callback)`` is injectable for deterministic tests. The
    callback marks a warning pending independently of model/tool completion.
    ``take_warning`` delivers it at the next safe agent-message boundary and
    records the actual remaining time, not a fictitious extra 10 minutes.
    UTC is display/audit information only; enforcement uses monotonic time.
    """

    FINALIZATION_SECONDS = FINALIZATION_SECONDS

    def __init__(self, development_seconds: float = DEFAULT_AGENT_SECONDS, *,
                 monotonic: Callable[[], float] = time.monotonic,
                 utc_now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 call_later: Callable[[float, Callable[[], None]], CancelHandle] = _call_later):
        if (isinstance(development_seconds, bool)
                or not isinstance(development_seconds, (int, float))
                or not math.isfinite(development_seconds) or development_seconds <= 0):
            raise ValueError("development_seconds must be a finite positive number")
        self.development_seconds = float(development_seconds)
        self._clock = monotonic
        self._utc_now = utc_now
        self._call_later = call_later
        self._lock = threading.RLock()
        self._started = False
        self._frozen = False
        self._pending = False
        self._timer = None

    def _utc(self) -> datetime:
        value = self._utc_now()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("utc_now must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("deadline notifications have not started")

    def start(self) -> DeadlineNotice:
        with self._lock:
            if self._started:
                raise RuntimeError("session deadline cannot be reset")
            start_utc = self._utc()
            deadline_utc = start_utc + timedelta(seconds=self.development_seconds)
            self._start_utc = start_utc
            self._start = self._clock()
            self.deadline_monotonic = self._start + self.development_seconds
            self.deadline_utc = deadline_utc.isoformat()
            self._schedule = AgentTimeBudget(self.development_seconds,
                deadline=self.deadline_monotonic, clock=self._clock)
            self._started = True
            initial = DeadlineNotice(
                "initial_deadline", start_utc.isoformat(), start_utc.isoformat(),
                self._start, self._start, self.deadline_utc, self.development_seconds,
                f"Submission deadline: {self.deadline_utc}. " + self._schedule.initial_message())
            self._schedule_next()
            return initial

    def _schedule_next(self):
        remaining = [offset for offset in self._schedule.offsets if offset not in self._schedule.sent]
        if remaining and not self._frozen:
            self._timer = self._call_later(max(0., self._start + remaining[0] - self._clock()), self._mark_pending)

    def _mark_pending(self) -> None:
        with self._lock:
            if not self._frozen:
                self._pending = True

    def remaining_seconds(self) -> float:
        self._require_started()
        return max(0.0, self.deadline_monotonic - self._clock())

    @property
    def expired(self) -> bool:
        return self.remaining_seconds() == 0

    @property
    def warning_pending(self) -> bool:
        """Whether the independent timer has queued an undelivered notice."""
        with self._lock:
            self._require_started()
            return self._pending

    def take_warning(self) -> DeadlineNotice | None:
        with self._lock:
            self._require_started()
            now = self._clock()
            if self._frozen:
                return None
            remaining = max(0., self.deadline_monotonic - now)
            due = self._schedule.take_due(remaining)
            if not due:
                return None
            delivered_utc = self._utc()
            scheduled_at = self._start + due[-1]
            scheduled_utc = self._start_utc + timedelta(seconds=due[-1])
            self._pending = False
            if self._timer is not None:
                self._timer.cancel()
            self._schedule_next()
            kind = 'finalization_warning' if remaining <= self.FINALIZATION_SECONDS else 'time_remaining'
            return DeadlineNotice(kind, scheduled_utc.isoformat(), delivered_utc.isoformat(),
                                  scheduled_at, now, self.deadline_utc, remaining,
                                  reminder_message(remaining))

    def freeze(self) -> None:
        """Idempotently stop pending notices after submission freeze or shutdown."""
        with self._lock:
            self._require_started()
            self._frozen = True
            self._pending = False
            if self._timer is not None:
                self._timer.cancel()
