"""Local clock of an SDK Client object. It is not the session deadline: the session deadline is
stated in the session preface and reported by the caesrbench-time command.

Agent-in-Pod override of the release file: only the notice texts differ (the release texts spoke
of a 6000-second development budget, reminders every 20 minutes and the tools get_time and
public_check of the old harness). Values, classes and behaviour are unchanged."""
import math
import time

DEFAULT_AGENT_SECONDS = 6000
REMINDER_INTERVAL_SECONDS = 1200
FINALIZATION_SECONDS = 600
TIME_POLICY = 'periodic-20m-final-10m-v1'


def reminder_offsets(seconds):
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Agent budget must be finite and positive')
    offsets = list(range(REMINDER_INTERVAL_SECONDS, math.ceil(seconds), REMINDER_INTERVAL_SECONDS))
    if seconds > FINALIZATION_SECONDS:
        offsets.append(seconds - FINALIZATION_SECONDS)
    return sorted(set(offsets))


def reminder_message(remaining, *, submission=True):
    if remaining <= 0:
        return ('The local clock of this Client object has expired. It is separate from the session deadline, '
                'which is unchanged (see caesrbench-time).')
    message = (f'Local Client clock: {remaining:.1f} seconds left on this Client object. The session deadline '
               'is separate and unchanged (see caesrbench-time).')
    if remaining <= FINALIZATION_SECONDS:
        message += (' public-check is not a submission; submit with caesrbench-submit.'
                    if submission else ' Continue the live task and required hold; follow its completion rules. No submission artifact is required.')
    return message


class AgentTimeBudget:
    """Poll at safe interaction boundaries; merge missed thresholds into one notice."""
    def __init__(self, seconds=DEFAULT_AGENT_SECONDS, *, deadline=None, clock=None, submission=True):
        self.offsets = reminder_offsets(seconds)
        self.seconds = seconds
        self.clock = clock or time.monotonic
        self.deadline = self.clock() + seconds if deadline is None else deadline
        if not math.isfinite(self.deadline):
            raise ValueError('Finite monotonic deadline required')
        self.submission = submission
        self.sent = set()
        self.announced = False

    def remaining(self):
        return max(0.0, self.deadline - self.clock())

    def take_due(self, remaining=None):
        remaining = self.remaining() if remaining is None else remaining
        elapsed = self.seconds - remaining
        due = [offset for offset in self.offsets if offset <= elapsed and offset not in self.sent]
        self.sent.update(due)
        return due

    def initial_message(self):
        message = (f'This Client object keeps its own local clock ({self.seconds:g} seconds from its creation); '
                   'it is not the session deadline. The session deadline is stated in the session preface and '
                   'caesrbench-time reports the time left. ')
        return message + ('A prose summary or public-check is not a submission; submit with caesrbench-submit.'
                          if self.submission else 'Continue the live task and follow its completion rules. No submission artifact is required.')

    def context(self):
        notices = []
        if not self.announced:
            notices.append(self.initial_message())
            self.announced = True
        remaining = self.remaining()
        if self.take_due(remaining):
            notices.append(reminder_message(remaining, submission=self.submission))
        return dict(notices=notices, periodic_time_only=True, time_notice_owner='controller',
                    time_policy=TIME_POLICY, development_seconds=self.seconds,
                    deadline_monotonic=self.deadline, remaining_seconds=remaining)

    def query(self):
        remaining = self.remaining()
        return dict(total_seconds=self.seconds, elapsed_seconds=max(0.0, self.seconds - remaining),
                    remaining_seconds=remaining, deadline_monotonic=self.deadline)
