"""Mock-only output/deadline/cleanup tests; never launch or signal a process."""

from collections import deque
from itertools import count
import errno
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from caesrbench.runtime import cpu_isolation as runtime


class FakeSelector:
    def __init__(self, events=()):
        self.events = deque(events)
        self.mapping = {}
        self.next_data = b""
        self.closed = False

    def register(self, pipe, _events, name):
        self.mapping[name] = SimpleNamespace(fileobj=pipe, data=name)

    def get_map(self):
        return self.mapping

    def select(self, _timeout):
        if not self.mapping:
            return []
        name, self.next_data = self.events.popleft() if self.events else (next(iter(self.mapping)), b"")
        return [(self.mapping[name], 1)]

    def unregister(self, pipe):
        for name, key in list(self.mapping.items()):
            if key.fileobj is pipe:
                self.mapping.pop(name)

    def close(self):
        self.closed = True
        self.mapping.clear()


class RunCaseCleanupTests(unittest.TestCase):
    def setUp(self):
        self.clock_ticks = count()
        self.clock = self.enterContext(patch.object(runtime.time, "monotonic", side_effect=lambda: next(self.clock_ticks) / 100))
        self.enterContext(patch.object(runtime.time, "sleep"))
        self.enterContext(patch.object(runtime.os, "geteuid", return_value=1000))
        self.enterContext(patch.object(runtime.os, "getegid", return_value=1000))
        self.enterContext(patch.object(runtime.os, "sched_getaffinity", return_value={0, 1, 2}))
        self.enterContext(patch.object(runtime.os, "set_blocking"))
        self.mkdir = self.enterContext(patch.object(Path, "mkdir"))
        self.enterContext(patch.object(Path, "iterdir", side_effect=lambda: iter(())))
        self.enterContext(patch.object(Path, "exists", return_value=False))
        self.write = self.enterContext(patch.object(Path, "write_text"))
        self.enterContext(patch.object(runtime, "startup_command", return_value=["runsc", "/hello"]))
        self.process = Mock(pid=123, returncode=0)
        self.process.stdout.fileno.return_value = 10
        self.process.stderr.fileno.return_value = 11
        self.process.wait.return_value = 0
        self.popen = self.enterContext(patch.object(runtime.subprocess, "Popen", return_value=self.process))
        self.table = self.enterContext(patch.object(runtime, "process_table", return_value={123: (1, 456, "S")}))
        self.survivors = self.enterContext(patch.object(runtime, "surviving_processes", return_value={}))
        self.kill = self.enterContext(patch.object(runtime, "kill_owned", return_value=True))
        self.selector = FakeSelector()
        self.selector_factory = self.enterContext(patch.object(runtime.selectors, "DefaultSelector", side_effect=lambda: self.selector))
        self.read = self.enterContext(patch.object(runtime.os, "read", side_effect=lambda _fd, _limit: self.selector.next_data))

    def run_case(self, **options):
        return runtime.run_case(Path("/approved/runsc"), Path("/approved/case"),
                                Path("/approved/root"), ["fixed-mode"], **options)

    def assert_closed(self):
        self.assertTrue(self.selector.closed)
        self.process.stdout.close.assert_called_once_with()
        self.process.stderr.close.assert_called_once_with()

    def test_preset_cancel_never_creates_directory_or_process(self):
        cancelled = threading.Event()
        cancelled.set()
        result = self.run_case(cancel_event=cancelled)
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(result["launched"])
        self.assertFalse(result["process_identity_captured"])
        self.assertFalse(result["cleanup_confirmed"])
        self.popen.assert_not_called()
        self.mkdir.assert_not_called()
        self.kill.assert_not_called()
        self.write.assert_not_called()

    def test_normal_case_has_nonvacuous_identity_and_cleanup_evidence(self):
        result = self.run_case()
        self.assertTrue(result["launched"])
        self.assertTrue(result["process_identity_captured"])
        self.assertTrue(result["cleanup_confirmed"])
        self.assertEqual(result["tracked_host_processes"], 1)
        self.assertEqual(result["cleanup_errors"], [])
        self.assertEqual(result["execution_wall_limit_seconds"], 12)
        self.assertEqual(result["cleanup_allowance_seconds"], 5)
        self.assert_closed()

    def test_missing_initial_root_identity_never_confirms_cleanup(self):
        self.table.return_value = {}
        result = self.run_case()
        self.assertFalse(result["process_identity_captured"])
        self.assertFalse(result["cleanup_confirmed"])
        self.assertTrue(result["pipe_eof"])
        self.assertEqual(result["surviving_host_processes"], [])
        self.kill.assert_not_called()
        self.assert_closed()

    def test_initial_tracking_exception_is_not_silently_empty_success(self):
        self.table.side_effect = [PermissionError("unavailable"), {}, {}, {}]
        result = self.run_case()
        self.assertFalse(result["cleanup_confirmed"])
        self.assertIn("capture:PermissionError", result["cleanup_errors"])
        self.assert_closed()

    def test_combined_output_exact_limit_is_allowed(self):
        self.selector = FakeSelector([("stdout", b"a" * 4096)] * 8 + [("stderr", b"b" * 4096)] * 8)
        result = self.run_case()
        self.assertEqual(result["status"], "finished")
        self.assertEqual(len(result["stdout"]) + len(result["stderr"]), 65536)
        self.assertTrue(result["cleanup_confirmed"])
        self.assert_closed()

    def test_combined_output_one_byte_over_limit_stops_and_caps_retention(self):
        self.selector = FakeSelector([("stdout", b"a" * 4096)] * 8 + [("stderr", b"b" * 4096)] * 8 + [("stderr", b"!")])
        result = self.run_case()
        self.assertEqual(result["status"], "output_limit")
        self.assertEqual(len(result["stdout"]) + len(result["stderr"]), 65536)
        self.assertTrue(result["cleanup_confirmed"])
        self.assert_closed()

    def test_signal_failure_still_reaps_closes_and_reports_unconfirmed(self):
        self.survivors.side_effect = [{123: 456}, {}, {}]
        self.kill.side_effect = PermissionError("denied")
        result = self.run_case()
        self.assertFalse(result["cleanup_confirmed"])
        self.assertIn("signal:PermissionError", result["cleanup_errors"])
        self.kill.assert_called_once_with(123, 456)
        self.assertGreaterEqual(self.process.wait.call_count, 2)
        self.assert_closed()

    def test_signal_oserror_records_errno_without_relaxing_cleanup(self):
        self.survivors.side_effect = [{123: 456}, {}, {}]
        self.kill.side_effect = OSError(errno.EINVAL, "mock pidfd failure")
        result = self.run_case()
        self.assertEqual(result["cleanup_errors"], ["signal:OSError"])
        self.assertEqual(result["cleanup_error_details"], [
            {"phase": "signal", "type": "OSError", "errno": errno.EINVAL, "pid": 123}])
        self.assertFalse(result["cleanup_confirmed"])
        self.assert_closed()

    def test_reap_timeout_still_closes_and_records_cleanup_fault(self):
        self.process.wait.side_effect = [0, subprocess.TimeoutExpired("mock", 3)]
        result = self.run_case()
        self.assertFalse(result["cleanup_confirmed"])
        self.assertIn("reap:TimeoutExpired", result["cleanup_errors"])
        self.assert_closed()

    def test_execution_wait_error_still_returns_diagnostic_and_closes(self):
        self.process.wait.side_effect = [subprocess.TimeoutExpired("mock", 1), 0]
        result = self.run_case()
        self.assertEqual(result["status"], "infrastructure_error")
        self.assertFalse(result["cleanup_confirmed"])
        self.assertIn("execute:TimeoutExpired", result["cleanup_errors"])
        self.assert_closed()

    def test_unreaped_process_cannot_confirm_cleanup_even_with_empty_scan(self):
        self.process.returncode = None
        result = self.run_case()
        self.assertFalse(result["cleanup_confirmed"])
        self.assert_closed()

    def test_wallclock_starts_before_process_launch(self):
        def launch(*_args, **_kwargs):
            # Simulate startup consuming the execution wall allowance; no sleep.
            self.clock_ticks = count(1500)
            return self.process
        self.popen.side_effect = launch
        result = self.run_case()
        self.assertEqual(result["status"], "timeout")
        self.assertGreaterEqual(result["elapsed_seconds"], 15)
        self.assertTrue(result["cleanup_confirmed"])
        self.assert_closed()

    def test_observer_gets_copy_of_captured_identities(self):
        observed = []
        def observer(identities):
            observed.append(dict(identities))
            identities.clear()
        result = self.run_case(observer=observer)
        self.assertTrue(observed)
        self.assertTrue(all(snapshot == {123: 456} for snapshot in observed))
        self.assertEqual(result["tracked_host_processes"], 1)
        self.assertTrue(result["cleanup_confirmed"])

    def test_observer_fault_becomes_infrastructure_error_with_cleanup(self):
        observer = Mock(side_effect=RuntimeError("readonly observer failed"))
        result = self.run_case(observer=observer)
        self.assertEqual(result["status"], "infrastructure_error")
        self.assertFalse(result["cleanup_confirmed"])
        self.assertIn("execute:RuntimeError", result["cleanup_errors"])
        self.assert_closed()


if __name__ == "__main__":
    unittest.main()
