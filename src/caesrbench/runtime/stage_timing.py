"""Controller-owned active-stage clock, separate from provisioning and cleanup.

Do not feed guest stdout or guest-writable readiness files into ``start``. The
trusted supervisor calls it after generic setup and before submission work.
This records deadlines; a supervisor must enforce them and terminate processes.
"""

import math
import time
from numbers import Real


class StageClock:
    def __init__(self, active_seconds: float, *, clock=time.monotonic):
        if (isinstance(active_seconds, bool) or not isinstance(active_seconds, Real)
                or not math.isfinite(active_seconds) or not 0 < active_seconds <= 86400):
            raise ValueError('active_seconds must be finite and in (0, 86400]')
        self.active_seconds = active_seconds
        self._clock = clock
        self.created_at = clock()
        self.started_at = None
        self.finished_at = None
        self.cleaned_at = None

    def start(self):
        if self.started_at is not None:
            raise RuntimeError('stage clock cannot be restarted')
        self.started_at = self._clock()

    @property
    def deadline(self):
        if self.started_at is None:
            raise RuntimeError('active stage has not started')
        return self.started_at + self.active_seconds

    def remaining(self):
        if self.finished_at is not None:
            return 0.0
        return max(0.0, self.deadline - self._clock())

    def finish(self):
        if self.started_at is None or self.finished_at is not None:
            raise RuntimeError('finish requires an unfinished active stage')
        self.finished_at = self._clock()

    def cleaned(self):
        if self.finished_at is None or self.cleaned_at is not None:
            raise RuntimeError('cleanup requires a finished, not yet cleaned stage')
        self.cleaned_at = self._clock()

    def report(self):
        now = self._clock()
        active_end = self.finished_at if self.finished_at is not None else now
        return {
            'active_budget_seconds': self.active_seconds,
            'setup_seconds': (self.started_at if self.started_at is not None else now) - self.created_at,
            'active_seconds': None if self.started_at is None else active_end - self.started_at,
            'budget_exhausted': self.started_at is not None and active_end >= self.deadline,
            'cleanup_seconds': None if self.finished_at is None else
                (self.cleaned_at if self.cleaned_at is not None else now) - self.finished_at,
            'cleanup_recorded': self.cleaned_at is not None,
        }
