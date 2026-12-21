"""Shared C1/C2/C3 wall-clock policy. Notices never extend the deadline."""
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
        return 'The development deadline has expired. No development, repairs or new submissions are permitted; no additional time is granted.'
    message = f'Development time remaining: {remaining:.1f} seconds. Deadline unchanged.'
    if remaining <= FINALIZATION_SECONDS:
        message += (' Prioritize packaging, short validation and explicit submit; leave time for repairs. public_check is not submit.'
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
        return max(0., self.deadline - self.clock())

    def take_due(self, remaining=None):
        remaining = self.remaining() if remaining is None else remaining
        elapsed = self.seconds - remaining
        due = [offset for offset in self.offsets if offset <= elapsed and offset not in self.sent]
        self.sent.update(due)
        return due

    def initial_message(self):
        message = (f'Development budget {self.seconds:g} seconds; fixed monotonic deadline {self.deadline:.3f}. '
                   'Reminders every 20 minutes and at 10 minutes remaining; query get_time anytime. '
                   'Retries and context compaction do not reset the budget. ')
        return message + ('Use the final 10 minutes for packaging, short validation and explicit submit; a prose summary or public_check is not submission.'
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
        return dict(total_seconds=self.seconds, elapsed_seconds=max(0., self.seconds - remaining),
                    remaining_seconds=remaining, deadline_monotonic=self.deadline)
