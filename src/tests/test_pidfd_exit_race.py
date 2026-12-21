import errno
import unittest
from unittest.mock import patch

from caesrbench.runtime import cpu_isolation as runtime


class PidfdExitRaceTests(unittest.TestCase):
    def test_open_einval_only_tolerated_after_confirmed_exit(self):
        for exited in (True, False):
            with self.subTest(exited=exited), patch.object(runtime, 'pidfd_open', side_effect=OSError(errno.EINVAL,'race')), patch.object(runtime, 'owned_process_exited', return_value=exited):
                if exited:
                    self.assertFalse(runtime.kill_owned(123,456))
                else:
                    with self.assertRaises(OSError): runtime.kill_owned(123,456)

    def test_signal_einval_rechecks_and_closes_descriptor(self):
        with patch.object(runtime, 'pidfd_open', return_value=99), patch.object(runtime, 'process_table', return_value={123:(1,456,'S')}), patch.object(runtime,'pidfd_kill',side_effect=OSError(errno.EINVAL,'race')), patch.object(runtime,'owned_process_exited',return_value=True), patch.object(runtime.os,'close') as close:
            self.assertFalse(runtime.kill_owned(123,456))
            close.assert_called_once_with(99)

    def test_missing_stat_is_exit_but_permission_failure_is_not(self):
        with patch.object(runtime.Path,'read_text',side_effect=FileNotFoundError):
            self.assertTrue(runtime.owned_process_exited(123,456))
        with patch.object(runtime.Path,'read_text',side_effect=PermissionError):
            with self.assertRaises(PermissionError): runtime.owned_process_exited(123,456)

    def test_alive_zombie_and_reused_identity(self):
        for state, start, exited in [('S',456,False),('Z',456,True),('S',789,True)]:
            fields=[state]+['0']*18+[str(start)]
            with patch.object(runtime.Path,'read_text',return_value='123 (fixture) '+' '.join(fields)):
                self.assertEqual(runtime.owned_process_exited(123,456),exited)
