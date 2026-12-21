from datetime import datetime, timedelta, timezone
import unittest

from caesrbench.runtime.deadline_notifications import DeadlineNotifications


class FakeTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class DeadlineNotificationTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.utc = datetime(2026, 9, 19, tzinfo=timezone.utc)
        self.timers = []

    def schedule(self, delay, callback):
        timer = FakeTimer(delay, callback)
        self.timers.append(timer)
        return timer

    def make(self, duration):
        return DeadlineNotifications(duration, monotonic=lambda: self.now,
                                     utc_now=lambda: self.utc,
                                     call_later=self.schedule)

    def advance(self, seconds):
        self.now += seconds
        self.utc += timedelta(seconds=seconds)

    def test_100_minute_schedule_and_once_only_delivery(self):
        notices = self.make(6000)
        initial = notices.start()
        self.assertIn("6000 seconds", initial.message)
        self.assertIn("get_time", initial.message)
        self.assertEqual(notices.deadline_monotonic, 6100)
        self.assertEqual(self.timers[0].delay, 1200)
        for offset, remaining in [(1200,4800),(2400,3600),(3600,2400),(4800,1200),(5400,600)]:
            self.advance(100 + offset - self.now)
            self.timers[-1].callback()
            warning = notices.take_warning()
            self.assertEqual(warning.remaining_seconds, remaining)
            self.assertEqual(warning.kind, 'finalization_warning' if remaining==600 else 'time_remaining')
            self.assertIsNone(notices.take_warning())
        self.advance(300)
        self.assertIsNone(notices.take_warning())  # No separate five-minute notice.

    def test_short_sessions_only_announce_actual_budget(self):
        for duration in (.1,60,599,600):
            notices = self.make(duration)
            initial = notices.start()
            self.assertEqual(initial.remaining_seconds,duration)
            self.assertIsNone(notices.take_warning())
        self.assertEqual(self.timers, [])

    def test_delayed_delivery_merges_thresholds_and_records_actual_time(self):
        notices = self.make(6000)
        notices.start()
        self.advance(1200)
        self.timers[0].callback()
        self.assertTrue(notices.warning_pending)
        self.advance(4500)
        warning = notices.take_warning()
        self.assertFalse(notices.warning_pending)
        self.assertEqual(warning.remaining_seconds,300)
        self.assertEqual(warning.scheduled_at_utc,'2026-09-19T01:30:00+00:00')
        self.assertEqual(warning.delivered_at_utc,'2026-09-19T01:35:00+00:00')
        self.assertIn('300.0 seconds',warning.message)
        self.assertIsNone(notices.take_warning())

    def test_timer_delay_does_not_suppress_warning(self):
        notices = self.make(1800)
        notices.start()
        self.advance(1201)
        self.assertEqual(notices.take_warning().remaining_seconds,599)

    def test_expiry_does_not_invite_late_edits(self):
        notices = self.make(1800)
        notices.start()
        self.advance(1900)
        warning = notices.take_warning()
        self.assertTrue(notices.expired)
        self.assertEqual(warning.remaining_seconds,0)
        self.assertIn('No development',warning.message)
        self.assertIn('no additional time',warning.message)

    def test_freeze_cancels_timer_and_prevents_racing_callback(self):
        notices = self.make(1800)
        notices.start()
        notices.freeze()
        notices.freeze()
        self.assertTrue(self.timers[0].cancelled)
        self.advance(1500)
        self.timers[0].callback()
        self.assertIsNone(notices.take_warning())

    def test_no_reset_across_retries(self):
        notices = self.make(1800)
        notices.start()
        self.advance(500)
        with self.assertRaises(RuntimeError):notices.start()
        self.assertEqual(notices.remaining_seconds(),1300)
        self.assertEqual(len(self.timers),1)

    def test_wall_clock_change_does_not_change_budget(self):
        notices = self.make(1800)
        notices.start()
        self.utc += timedelta(days=365)
        self.assertEqual(notices.remaining_seconds(),1800)
        self.advance(1200)
        warning = notices.take_warning()
        self.assertEqual(warning.remaining_seconds,600)
        self.assertEqual(warning.scheduled_at_utc,'2026-09-19T00:20:00+00:00')
        self.assertEqual(warning.deadline_utc,'2026-09-19T00:30:00+00:00')

    def test_invalid_durations_and_unstarted_operations(self):
        for value in (0, -1, True, None, "60", float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.make(value)
        notices = self.make(60)
        for operation in (notices.take_warning, notices.freeze, notices.remaining_seconds):
            with self.assertRaises(RuntimeError):
                operation()

    def test_naive_wall_clock_rejected(self):
        self.utc = datetime(2026, 9, 19)
        with self.assertRaises(ValueError):
            self.make(60).start()


if __name__ == "__main__":
    unittest.main()
