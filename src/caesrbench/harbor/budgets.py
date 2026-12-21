"""Separate clocks for new migration profiles; historical runners are unchanged."""
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import time

from caesrbench.runtime.agent_time import AgentTimeBudget
from . import AGENT_SECONDS, CASE_EXECUTION_CAP_SECONDS
from .schema import ContractError, positive


_CUMULATIVE_JUDGES = ('judge_inspect', 'judge_align', 'judge_render', 'judge_score')


def cumulative_activity_scope(profile, stage_id: str) -> bool:
    """Only the original D1 multi-part judge charges activity cumulatively.

    Other shared scopes, especially development and D5/D8/D9 execution, retain
    their one fixed wall deadline. This is not an adapter-selected clock mode.
    """
    task_id = profile.data['task_id']
    if task_id not in ('D1.3', 'D1.5') or stage_id not in _CUMULATIVE_JUDGES:
        return False
    rows = [s for s in profile.stages if s.data['budget_scope'] == 'judge']
    limit = 2400 if task_id == 'D1.3' else 5400
    if (tuple(s.stage_id for s in rows) != _CUMULATIVE_JUDGES
            or any(s.data['kind'] != 'judge' or s.data['active_seconds'] != limit
                   or s.data.get('shared_scope_limit_seconds', limit) != limit for s in rows)):
        raise ContractError('Original cumulative D1 judge shape or total limit changed')
    return True


@dataclass(frozen=True)
class CumulativeActivityBudget:
    """Immutable remaining allowance resumed only from a verified predecessor.

    Each execute gets a bounded child deadline at readiness. Non-activity gaps
    never alter consumed_seconds; a failed/late execute still charges its time.
    """
    scope_sha256: str
    limit_seconds: float
    consumed_seconds: float = 0.

    def __post_init__(self):
        positive(self.limit_seconds, 'cumulative activity limit')
        if (not isinstance(self.scope_sha256, str) or len(self.scope_sha256) != 64
                or any(c not in '0123456789abcdef' for c in self.scope_sha256)
                or type(self.consumed_seconds) not in (int, float)
                or not math.isfinite(self.consumed_seconds) or self.consumed_seconds < 0):
            raise ContractError('Invalid cumulative activity identity or consumption')

    @property
    def remaining_seconds(self):
        return max(0., self.limit_seconds - self.consumed_seconds)

    @classmethod
    def resume(cls, scope_sha256, limit_seconds, predecessor):
        row = predecessor.get('activity_budget')
        if not isinstance(row, dict):
            raise ContractError('Cumulative activity predecessor ledger missing')
        numbers = ('limit_seconds', 'consumed_before_seconds', 'charged_seconds',
                   'consumed_seconds', 'remaining_seconds')
        if any(type(row.get(k)) not in (int, float) or not math.isfinite(row[k]) or row[k] < 0 for k in numbers):
            raise ContractError('Invalid cumulative activity predecessor counters')
        if (row.get('schema') != 'harbor-cumulative-activity-v1'
                or row.get('scope_sha256') != scope_sha256 or row['limit_seconds'] != limit_seconds
                or row['consumed_seconds'] != row['consumed_before_seconds'] + row['charged_seconds']
                or row['remaining_seconds'] != max(0., limit_seconds - row['consumed_seconds'])
                or row.get('stage_id') != predecessor.get('stage_id')
                or row['charged_seconds'] != predecessor['finished_monotonic'] - predecessor['started_monotonic']):
            raise ContractError('Cumulative activity predecessor identity or accounting changed')
        return cls(scope_sha256, limit_seconds, row['consumed_seconds'])

    def record(self, *, stage_id, previous_receipt_sha256, started, finished):
        if not math.isfinite(started) or not math.isfinite(finished) or finished < started:
            raise ContractError('Cumulative activity clock moved backwards')
        charged = finished - started
        consumed = self.consumed_seconds + charged
        return dict(schema='harbor-cumulative-activity-v1', scope_sha256=self.scope_sha256,
            stage_id=stage_id, previous_receipt_sha256=previous_receipt_sha256,
            limit_seconds=self.limit_seconds, consumed_before_seconds=self.consumed_seconds,
            charged_seconds=charged, consumed_seconds=consumed,
            remaining_seconds=max(0., self.limit_seconds - consumed))


def execution_seconds(original_seconds: int) -> int:
    positive(original_seconds, 'original_seconds', integer=True)
    return min(original_seconds, CASE_EXECUTION_CAP_SECONDS)


@dataclass(frozen=True)
class Deadline:
    end: float

    def __post_init__(self):
        if not math.isfinite(self.end):
            raise ContractError('Finite deadline required')

    @classmethod
    def start(cls, seconds: float, *, now: float):
        positive(seconds, 'seconds')
        if not math.isfinite(now):
            raise ContractError('Finite monotonic time required')
        return cls(now + seconds)

    def remaining(self, *, now: float) -> float:
        if not math.isfinite(now):
            raise ContractError('Finite query time required')
        return max(0., self.end - now)

    def child_limit(self, seconds: float, *, now: float) -> float:
        positive(seconds, 'child limit')
        return min(seconds, self.remaining(now=now))


def development_clock(*, clock=None, wall_clock=None, submission=True):
    """Called once at readiness, never from a retry/compaction handler.

    AgentTimeBudget supplies the existing 20/40/50 minute notice behavior. UTC
    is recorded for receipts; monotonic values never cross machine boundaries.
    """
    clock = clock or time.monotonic
    wall_clock = wall_clock or time.time
    budget = AgentTimeBudget(AGENT_SECONDS, clock=clock, submission=submission)
    utc_deadline = datetime.fromtimestamp(wall_clock() + budget.remaining(), timezone.utc).isoformat()
    return budget, {'development_seconds': AGENT_SECONDS, 'deadline_utc': utc_deadline,
                    'deadline_monotonic': budget.deadline}
