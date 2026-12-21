import base64
import os
import json
import subprocess
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from caesrbench.runtime.cpu_isolation import run_case
from caesrbench.runtime.probes import session_worker as worker


class SessionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name) / 'work'
        self.target = self.work / 'submission'
        self.target.mkdir(parents=True)
        self.work_patch = patch.object(worker, 'WORK', self.work)
        self.work_patch.start()

    def tearDown(self):
        self.work_patch.stop()
        self.tmp.cleanup()

    def encoded(self, files):
        return {name: base64.b64encode(data).decode() for name, data in files.items()}

    def test_trusted_runtime_selector_is_consistent_in_fresh_worker_processes(self):
        for enabled,expected in ((False,'/workspace/session/rootfs'),(True,'/runtime')):
            env=dict(os.environ)
            env.pop('CAESRBENCH_RUNTIME_VOLUME',None)
            if enabled:env['CAESRBENCH_RUNTIME_VOLUME']='1'
            result=subprocess.check_output([sys.executable,'-c',
                'from caesrbench.runtime.probes.session_worker import ROOT; print(ROOT)'],env=env,text=True)
            self.assertEqual(result.strip(),expected)

    def test_initialization_rejects_runtime_profile_environment_mismatch(self):
        import base64,zlib
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)/'session'
            request={'sources':base64.b64encode(zlib.compress(b'{}')).decode(),
                     'profile':{'runtime_storage_mib':8192}}
            with patch.object(worker,'BASE',base),patch.dict(os.environ,{'CAESRBENCH_RUNTIME_VOLUME':'0'}), \
                    patch.object(worker,'install_runtime') as install:
                with self.assertRaisesRegex(ValueError,'runtime storage'):
                    worker.initialize(request)
                install.assert_not_called()

    def test_stage_collect_roundtrip(self):
        files = {'main.py': b'print(1)\n', 'vendor/helper.py': b'def f(): return 1\n',
                 'binary.bin': bytes(range(256))}
        request = {'files': self.encoded(files)}
        self.assertEqual(worker.stage(request), {'status': 'staged'})
        self.assertEqual(worker.collect(), request)

    def test_stage_refuses_overwrite(self):
        (self.target / 'keep').write_bytes(b'original')
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            worker.stage({'files': self.encoded({'keep': b'replacement'})})
        self.assertEqual((self.target / 'keep').read_bytes(), b'original')

    def test_collect_rejects_file_symlink(self):
        outside = Path(self.tmp.name) / 'secret'
        outside.write_bytes(b'private')
        (self.target / 'link').symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'links'):
            worker.collect()

    def test_collect_rejects_directory_symlink(self):
        (self.target / 'link').symlink_to(self.work, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'links'):
            worker.collect()

    def test_collect_rejects_symlink_submission_root(self):
        self.target.rmdir()
        self.target.symlink_to(self.work, target_is_directory=True)
        with self.assertRaises(OSError):
            worker.collect()

    def test_collect_rejects_hardlink_and_special_file(self):
        outside = Path(self.tmp.name) / 'outside'
        outside.write_bytes(b'data')
        link = self.target / 'link'
        os.link(outside, link)
        with self.assertRaisesRegex(ValueError, 'links'):
            worker.collect()
        link.unlink()
        os.mkfifo(self.target / 'fifo')
        with self.assertRaisesRegex(ValueError, 'special files'):
            worker.collect()

    def test_collect_directory_entries_are_bounded_at_1024(self):
        for index in range(1024):
            (self.target / str(index)).mkdir()
        self.assertEqual(worker.collect(), {'files': {}})
        (self.target / 'extra').mkdir()
        with self.assertRaisesRegex(ValueError, 'entry bounds'):
            worker.collect()

    def test_collect_limits_file_count(self):
        for index in range(128):
            (self.target / str(index)).write_bytes(b'')
        self.assertEqual(len(worker.collect()['files']), 128)
        (self.target / 'extra').write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'artifact bounds'):
            worker.collect()

    def test_collect_limits_depth(self):
        nested = self.target
        for _ in range(8):
            nested = nested / 'nested'
            nested.mkdir()
        self.assertEqual(worker.collect(), {'files': {}})
        (nested / 'ninth').mkdir()
        with self.assertRaisesRegex(ValueError, 'excessive nesting'):
            worker.collect()

    def test_collect_rejects_oversized_file(self):
        (self.target / 'large').write_bytes(b'x' * (worker.MAX_BYTES + 1))
        with self.assertRaisesRegex(ValueError, 'artifact bounds'):
            worker.collect()

    def test_collect_rejects_aggregate_size(self):
        (self.target / 'first').write_bytes(b'x' * worker.MAX_BYTES)
        (self.target / 'second').write_bytes(b'x')
        with self.assertRaisesRegex(ValueError, 'artifact bounds'):
            worker.collect()

    def test_stage_rejects_aggregate_size(self):
        request = {'files': self.encoded({'first': b'x' * worker.MAX_BYTES, 'second': b'x'})}
        with self.assertRaisesRegex(ValueError, 'oversized staged artifact'):
            worker.stage(request)

    def test_stage_rejects_unsafe_relative_paths(self):
        for name in ('../escape', '/absolute', 'a/../escape', 'a//b', 'a\\b'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                worker.stage({'files': self.encoded({name: b'bad'})})
        self.assertFalse((self.work / 'escape').exists())

    def test_stage_rejects_invalid_base64(self):
        with self.assertRaises(ValueError):
            worker.stage({'files': {'main.py': '%%%'}})

    def test_run_case_rejects_invalid_wall_limit_before_launch(self):
        directory = self.work / 'case'
        with patch('caesrbench.runtime.cpu_isolation.subprocess.Popen') as popen:
            for seconds in (0, -1, True, None, '1', float('nan'), float('inf'), 86401):
                with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                    run_case(Path('/nonexistent/runsc'), directory, self.work, [], wall_seconds=seconds)
            popen.assert_not_called()
        self.assertFalse(directory.exists())

    def test_run_case_accepts_positive_wall_limits_without_launch_on_precancel(self):
        cancel = threading.Event()
        cancel.set()
        with patch('caesrbench.runtime.cpu_isolation.subprocess.Popen') as popen:
            for seconds in (0.01, 12, 120, 86400):
                result = run_case(Path('/nonexistent/runsc'), self.work / 'case', self.work, [],
                                  wall_seconds=seconds, cancel_event=cancel)
                self.assertFalse(result['launched'])
                self.assertEqual(result['execution_wall_limit_seconds'], seconds)
            popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
