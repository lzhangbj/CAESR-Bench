"""Wall-clock policy for new D6.1–D6.5 runs (2026-10-31)."""
import time

DEVELOPMENT_SECONDS = 6000
TOOL_SECONDS = None  # Development tools share the original remaining deadline.
EVALUATION_SECONDS = 2400
SCORING_SECONDS = 600
PACKAGING_SECONDS = None  # No independent finalization quota.


class DevelopmentDeadline:
    """A single clock includes inference, tools, packaging and submission freezing."""

    def __init__(self, *, clock=None, seconds=DEVELOPMENT_SECONDS):
        if type(seconds) is not int or not 1 <= seconds <= DEVELOPMENT_SECONDS:
            raise ValueError('Development seconds must be 1..6000')
        self.clock = clock or time.monotonic
        self.end = self.clock() + seconds

    def remaining(self, cap=None):
        seconds = self.end - self.clock()
        if seconds <= 0:
            raise TimeoutError('development_deadline')
        if cap is not None:
            import math
            if type(cap) not in (int,float) or not math.isfinite(cap) or cap<=0:
                raise ValueError('Tool timeout must be a positive finite number')
        return seconds if cap is None else min(cap, seconds)

    def check(self):
        self.remaining()


def public_budget():
    return dict(development_seconds=DEVELOPMENT_SECONDS, per_tool_seconds=TOOL_SECONDS,
                evaluation_seconds_per_case=EVALUATION_SECONDS,
                scoring_seconds_per_case=SCORING_SECONDS,
                packaging_seconds=PACKAGING_SECONDS,
                packaging_in_development=True, model_request_limit=None,
                cumulative_model_seconds=None,
                policy='d6-deadline-only-20261102', model_output_token_limit=None,
                tool_time_policy='Requested duration capped by remaining development deadline',
                finalization_time_policy='Original remaining development deadline; no separate quota')


def validate_public_budget(public):
    """Old frozen instructions cannot silently accompany a new controller."""
    import json
    from pathlib import Path
    path = Path(public) / 'budget.json'
    if not path.is_file():
        raise ValueError('New D6 public budget.json required; rebuild and qualify a fresh package')
    actual = json.loads(path.read_text())
    for key, value in public_budget().items():
        if actual.get(key) != value or key not in actual:
            raise ValueError('Stale D6 public budget: ' + key)
    return actual
