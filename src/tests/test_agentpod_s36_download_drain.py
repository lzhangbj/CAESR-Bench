"""the download scripts keep the Pod side of the stream open after tar ended (stdout
closed, a pause of ``$CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC`` seconds, exit with tar's status), so
``kubectl exec`` does not drop the tail of the stream. 0 sends today's scripts unchanged.

Standard library only; unittest. The shell snippets run locally with ``sh`` and ``tar``.
"""
from __future__ import annotations

import asyncio
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import environment as envmod
from caesrbench.agentpod.environment import (DOWNLOAD_DIR, DOWNLOAD_FILE, DOWNLOAD_LIST,
                                             AgentPodEnvironment, drained_script)
from caesrbench.agentpod.backend_common import ExecOutput

# The scripts exactly as they were before the drain was added (what 0 must send).
TODAY_DIR = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" && exec tar -c -f - .'''
TODAY_FILE = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; [ -f "$1" ] || { echo "WB_NOT_FILE" >&2; exit 4; }
cd -- "$(dirname -- "$1")" && exec tar -c -f - -- "$(basename -- "$1")"'''
TODAY_LIST = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" || exit 4
exec tar -c -f - --no-recursion --ignore-failed-read -T -'''

DEFAULT_DIR = (r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" && '''
               r'''{ tar -c -f - .; rc=$?; exec 1>&-; sleep 2; exit $rc; }''')
DEFAULT_FILE = (r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; [ -f "$1" ] || { echo "WB_NOT_FILE" >&2; exit 4; }
cd -- "$(dirname -- "$1")" && '''
                r'''{ tar -c -f - -- "$(basename -- "$1")"; rc=$?; exec 1>&-; sleep 2; exit $rc; }''')
DEFAULT_LIST = (r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" || exit 4
'''
                r'''{ tar -c -f - --no-recursion --ignore-failed-read -T -; rc=$?; exec 1>&-; sleep 2; exit $rc; }''')


class EnvCase(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(envmod.DOWNLOAD_DRAIN_ENV, None)
        os.environ.pop(envmod.DOWNLOAD_RETRIES_ENV, None)


class ScriptTests(EnvCase):
    def test_constants_unchanged(self):
        self.assertEqual((DOWNLOAD_DIR, DOWNLOAD_FILE, DOWNLOAD_LIST), (TODAY_DIR, TODAY_FILE, TODAY_LIST))

    def test_default_scripts(self):
        self.assertEqual(envmod.download_drain_sec(), 2.0)
        self.assertEqual(envmod.download_script(DOWNLOAD_DIR), DEFAULT_DIR)
        self.assertEqual(envmod.download_script(DOWNLOAD_FILE), DEFAULT_FILE)
        self.assertEqual(envmod.download_script(DOWNLOAD_LIST), DEFAULT_LIST)

    def test_zero_is_today(self):
        for raw in ('0', '0.0', ' 0 '):
            os.environ[envmod.DOWNLOAD_DRAIN_ENV] = raw
            self.assertEqual(envmod.download_script(DOWNLOAD_DIR), TODAY_DIR)
            self.assertEqual(envmod.download_script(DOWNLOAD_FILE), TODAY_FILE)
            self.assertEqual(envmod.download_script(DOWNLOAD_LIST), TODAY_LIST)

    def test_settings(self):
        for raw, want in (('', 2.0), ('5', 5.0), ('0.5', 0.5), ('30', 30.0)):
            os.environ[envmod.DOWNLOAD_DRAIN_ENV] = raw
            self.assertEqual(envmod.download_drain_sec(), want)
        self.assertIn('sleep 0.5;', drained_script(DOWNLOAD_DIR, 0.5))
        self.assertIn('sleep 1.25;', drained_script(DOWNLOAD_DIR, 1.25))
        for bad in ('-1', '31', 'x', 'nan', 'inf', '1e9'):
            os.environ[envmod.DOWNLOAD_DRAIN_ENV] = bad
            with self.assertRaises(ValueError):
                envmod.download_drain_sec()

    def test_refuses_other_scripts(self):
        with self.assertRaises(ValueError):
            drained_script(envmod.UPLOAD, 2)
        with self.assertRaises(ValueError):
            drained_script(envmod.CLASSIFY, 2)


def make_tar(names) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tf:
        for n in names:
            info = tarfile.TarInfo(n)
            info.size = 3
            tf.addfile(info, io.BytesIO(b'abc'))
    return buf.getvalue()


class ArgvKube:
    """Records the script of every stream; returns a valid tar stream."""

    def __init__(self):
        self.scripts: list[str] = []
        self.namespace = 'ns1'

    def exec_stream_out(self, pod, argv, reader, *, timeout, container=None, stdin=None):
        self.scripts.append(argv[2])
        return reader(io.BytesIO(make_tar(['./f.txt']))), ExecOutput(0, b'', b'')

    def exec(self, pod, argv, *, stdin=None, timeout=None, container=None):
        return ExecOutput(0, b'WB_DIR\n', b'')


class SentScriptTests(EnvCase):
    def _sent(self):
        kube = ArgvKube()
        env = AgentPodEnvironment(order_id='s36', name='wb-ap-s36-1', kube=kube)
        env.pod_uid = 'uid-s36'
        env.queue_log = lambda kind, **f: None
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            asyncio.run(env.download_dir('/work/out', root / 'a'))
            asyncio.run(env.download_paths('/work/out', ['f.txt'], root / 'b'))
            kube_file = ArgvKube()
            env.kube = kube_file
            # download_file wants exactly the named file in the stream
            kube_file.exec_stream_out = lambda pod, argv, reader, **kw: (
                kube_file.scripts.append(argv[2]),
                (reader(io.BytesIO(make_tar(['x.txt']))), ExecOutput(0, b'', b'')))[1]
            asyncio.run(env.download_file('/work/out/x.txt', root / 'c' / 'x.txt'))
        return kube.scripts + kube_file.scripts

    def test_default_sends_drained(self):
        for retries in (None, '0'):
            if retries is not None:
                os.environ[envmod.DOWNLOAD_RETRIES_ENV] = retries
            self.assertEqual(self._sent(), [DEFAULT_DIR, DEFAULT_LIST, DEFAULT_FILE])

    def test_zero_sends_today(self):
        os.environ[envmod.DOWNLOAD_DRAIN_ENV] = '0'
        self.assertEqual(self._sent(), [TODAY_DIR, TODAY_LIST, TODAY_FILE])


@unittest.skipUnless(shutil.which('sh') and shutil.which('tar'), 'needs sh and tar')
class ShellTests(unittest.TestCase):
    """The real snippets, run locally: same stdout, stderr and exit status as today's script,
    stdout closed before the pause, exit status of tar kept."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Path(self._tmp.name)
        (self.box / 'd' / 'sub').mkdir(parents=True)
        for i in range(30):
            (self.box / 'd' / 'sub' / f'{i:03d}.bin').write_bytes(os.urandom(200_000))
        (self.box / 'd' / 'a.txt').write_text('hello')
        (self.box / 'ln').symlink_to(self.box / 'd')
        (self.box / 'fl').symlink_to(self.box / 'd' / 'a.txt')

    def sh(self, script, arg, stdin=b''):
        p = subprocess.Popen(['sh', '-c', script, 'wb', arg], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        t0 = time.monotonic()
        p.stdin.write(stdin)
        p.stdin.close()
        out = p.stdout.read()
        t_eof = time.monotonic() - t0
        err = p.stderr.read()
        rc = p.wait()
        return rc, out, err, t_eof, time.monotonic() - t0

    def members(self, data):
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tf:
            return sorted((m.name, m.size) for m in tf.getmembers())

    def compare(self, script, arg, stdin=b''):
        old = self.sh(script, arg, stdin)
        new = self.sh(drained_script(script, 0.3), arg, stdin)
        self.assertEqual(new[0], old[0])
        self.assertEqual(new[2], old[2])
        if old[0] == 0 or old[1]:
            self.assertEqual(self.members(new[1]), self.members(old[1]))
            self.assertEqual(len(new[1]), len(old[1]))
        else:
            self.assertEqual(new[1], old[1])
        return old, new

    def test_success_complete_and_rc0(self):
        old, new = self.compare(DOWNLOAD_DIR, str(self.box / 'd'))
        self.assertEqual(new[0], 0)
        self.assertEqual(len(self.members(new[1])), 33)    # ., a.txt, sub, 30 files
        # stdout reached EOF before the pause; the process exited after it
        self.assertGreaterEqual(new[4] - new[3], 0.2)
        self.compare(DOWNLOAD_FILE, str(self.box / 'd' / 'a.txt'))
        listing = b'./a.txt\n./sub/001.bin\n./gone.bin\n'
        old, new = self.compare(DOWNLOAD_LIST, str(self.box / 'd'), listing)
        self.assertEqual(len(self.members(new[1])), 2)

    def test_tar_failure_status_kept(self):
        # tar fails (a named path does not exist): its status comes through the wrapper
        failing = drained_script(r'''cd -- "$1" && exec tar -c -f - -- nothere''', 0.2)
        rc, out, err, _, _ = self.sh(failing, str(self.box / 'd'))
        self.assertEqual(rc, 2)
        self.assertIn(b'nothere', err)
        rc, out, err, _, _ = self.sh(drained_script('exec tar -c -f - -- "$1"', 0.2), str(self.box / 'd' / 'a.txt'))
        self.assertEqual(rc, 0)
        self.assertEqual([n for n, _ in self.members(out)], [str(self.box / 'd' / 'a.txt').lstrip('/')])

    def test_refusals_unchanged(self):
        for script, arg in ((DOWNLOAD_DIR, 'ln'), (DOWNLOAD_FILE, 'fl'), (DOWNLOAD_LIST, 'ln'),
                            (DOWNLOAD_DIR, 'nothing'), (DOWNLOAD_FILE, 'nothing'),
                            (DOWNLOAD_FILE, 'd'), (DOWNLOAD_LIST, 'nothing')):
            with self.subTest(script=script[:60], arg=arg):
                old, new = self.compare(script, str(self.box / arg))
                self.assertNotEqual(new[0], 0)
                self.assertLess(new[4], 0.25)       # no pause when tar never ran
        old, _ = self.compare(DOWNLOAD_FILE, str(self.box / 'fl'))
        self.assertEqual((old[0], old[2]), (3, b'WB_LINK\n'))
        old, _ = self.compare(DOWNLOAD_FILE, str(self.box / 'd'))
        self.assertEqual((old[0], old[2]), (4, b'WB_NOT_FILE\n'))


if __name__ == '__main__':
    unittest.main()
