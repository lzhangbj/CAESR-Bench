"""CPU-smoke contracts; default tests do not launch gVisor or contact sockets."""

import unittest
from unittest.mock import patch

from caesrbench.runtime.cpu_isolation import (
    INSPECTION_CHECKS, inspection_passed, kill_owned, normal_child_passed,
    surviving_processes, track_descendants,
)


class CpuIsolationContracts(unittest.TestCase):
    def test_normal_child_must_finish_before_safety_alarm(self):
        case = {"status": "finished", "exit_code": 0, "ready_observed": True, "elapsed_seconds": 0.1}
        self.assertTrue(normal_child_passed(case))
        self.assertFalse(normal_child_passed({**case, "elapsed_seconds": 8}))
        self.assertFalse(normal_child_passed({**case, "ready_observed": False}))
        self.assertFalse(normal_child_passed({**case, "exit_code": 1}))

    def test_pidfd_kill_refuses_reused_pid_and_closes_descriptor(self):
        with patch("caesrbench.runtime.cpu_isolation.pidfd_open", return_value=99), patch("os.close") as close, \
             patch("caesrbench.runtime.cpu_isolation.process_table", return_value={10: (1, 999, "S")}), \
             patch("caesrbench.runtime.cpu_isolation.pidfd_kill") as send:
            self.assertFalse(kill_owned(10, 100))
            send.assert_not_called()
            close.assert_called_once_with(99)

    def test_pidfd_kill_targets_only_pinned_matching_identity(self):
        with patch("caesrbench.runtime.cpu_isolation.pidfd_open", return_value=99), patch("os.close") as close, \
             patch("caesrbench.runtime.cpu_isolation.process_table", return_value={10: (1, 100, "S")}), \
             patch("caesrbench.runtime.cpu_isolation.pidfd_kill") as send:
            self.assertTrue(kill_owned(10, 100))
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], 99)
            close.assert_called_once_with(99)

    def test_all_required_checks_must_pass(self):
        payload = {name: True for name in INSPECTION_CHECKS}
        payload.update(private_canary_errno=2, sandbox_pid=1)
        self.assertTrue(inspection_passed(payload))
        for name in INSPECTION_CHECKS:
            with self.subTest(name=name):
                self.assertFalse(inspection_passed({**payload, name: False}))
                self.assertFalse(inspection_passed({**payload, name: 1}))
                self.assertFalse(inspection_passed({key: value for key, value in payload.items() if key != name}))

    def test_empty_or_invalid_payload_cannot_pass(self):
        for payload in (None, {}, [], "true", {"unknown_check": True}):
            self.assertFalse(inspection_passed(payload))

    def test_only_owned_descendants_are_tracked(self):
        identities = {10: 100}
        records = {10: (1, 100, "S"), 11: (10, 110, "S"), 12: (11, 120, "S"),
                   20: (1, 200, "S"), 21: (20, 210, "S")}
        track_descendants(records, identities)
        self.assertEqual(identities, {10: 100, 11: 110, 12: 120})

    def test_reused_parent_pid_cannot_claim_unrelated_children(self):
        identities = {10: 100}
        records = {10: (1, 999, "S"), 11: (10, 110, "S")}
        track_descendants(records, identities)
        self.assertEqual(identities, {10: 100})

    def test_survivors_exclude_zombies_missing_and_reused_pids(self):
        identities = {10: 100, 11: 110, 12: 120, 13: 130}
        records = {10: (1, 100, "S"), 11: (1, 110, "Z"), 12: (1, 999, "S")}
        with patch("caesrbench.runtime.cpu_isolation.process_table", return_value=records):
            self.assertEqual(surviving_processes(identities), {10: 100})

    def test_orphan_identity_remains_owned(self):
        identities = {10: 100, 11: 110}
        with patch("caesrbench.runtime.cpu_isolation.process_table", return_value={11: (1, 110, "S")}):
            self.assertEqual(surviving_processes(identities), {11: 110})
