"""D11 target worker clock and target Pod deadline with the load-slot allowance.

Model-free, no Pods, no cluster (a failing ``kubectl`` is first on PATH while the module runs).
The target worker starts before the agent Pod is ready; the agent Pod may wait a
load-slot allowance for its materials, so the worker's ``--seconds`` covers the session, the
slack, the agent Pod's start wait and that allowance, and the target Pod's deadline covers its
setup plus the worker's clock. The clock check before the session is unchanged.
unittest; temporary directories go to TMPDIR.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod import load_slots, runner
from caesrbench.agentpod.tasks import c4_host, c4_release, c4_target, d11

ENV = load_slots.ENV_WAIT


def _env(value=None):
    """Environment without (value None) or with the load-slot allowance variable."""
    env = {k: v for k, v in os.environ.items() if k != ENV}
    if value is not None:
        env[ENV] = str(value)
    return mock.patch.dict(os.environ, env, clear=True)


def _run(seconds=3600.0, start=1800.0, deadline=10 ** 6, tmp=None):
    return SimpleNamespace(seconds=seconds, start_timeout_sec=start, active_deadline_seconds=deadline,
                           run_dir=tmp, run_id='r1', order_id='o1', kube=None, uids={},
                           log=lambda *a, **k: None, phase=lambda name: _Null(),
                           queue_allowance_sec=None, queue_group=None)


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class WorkerSecondsTests(unittest.TestCase):
    def test_explicit_allowance(self):
        self.assertEqual(c4_target.worker_seconds(3600, 7200, start_wait_sec=1800), 3600 + 1800 + 1800 + 7200)
        self.assertEqual(c4_target.worker_seconds(3600, 1, start_wait_sec=0), 3600 + 1800 + 1)
        self.assertEqual(c4_target.worker_seconds(1200, 100, start_wait_sec=10, agent_loads=2), 1200 + 1800 + 10 + 200)
        with _env(1000):      # an explicit value wins over the environment
            self.assertEqual(c4_target.worker_seconds(3600, 50), 3600 + 1800 + 50)

    def test_default_allowance_and_environment(self):
        with _env():
            self.assertEqual(c4_target.worker_seconds(3600), 3600 + 1800 + load_slots.DEFAULT_WAIT_SEC)
        with _env(1000):
            self.assertEqual(c4_target.worker_seconds(3600, start_wait_sec=1800), 3600 + 1800 + 1800 + 1000)
        with _env('nope'), self.assertRaises(load_slots.LoadSlotError):
            c4_target.worker_seconds(3600)

    def test_observed_cell_now_fits(self):
        """Observed in practice: the agent Pod's load waited 2405 s for a slot; the old clock (session + 1800)
        had 3210 s left at the clock start. With the allowance the worker outlasts a full start
        wait plus a full load-slot wait before the session."""
        with _env():
            plan = c4_target.clock_plan(_run())
        self.assertEqual(plan['worker_seconds'], 14400.0)
        self.assertGreaterEqual(plan['worker_seconds'] - 3210 - 2405, 3600)   # old shortfall, now covered
        used = plan['start_wait_sec'] + plan['load_slot_wait_allowance_sec']
        self.assertGreaterEqual(plan['worker_seconds'] - used, 3600 + c4_target.WORKER_SLACK_SEC)


class PodDeadlineTests(unittest.TestCase):
    def companion_deadline(self, seconds=3600, start=1800, queue=1):
        class _T:
            warmup_timeout_sec = 1200
        comp = c4_target.C4TargetCompanion('D11.1')
        return runner.lifetime_limits(_T(), seconds, start, [comp], queue_allowance_sec=queue)

    def test_runner_deadline_covers_setup_and_worker(self):
        for value in (None, 1, 1000, 7200, 20000):
            with self.subTest(allowance=value), _env(value):
                limits = self.companion_deadline()
                plan = c4_target.clock_plan(_run(deadline=limits['companion_pod_deadline_sec']))
                self.assertEqual(plan['load_slot_wait_allowance_sec'], limits['load_slot_wait_allowance_sec'])
                self.assertGreaterEqual(plan['pod_deadline_sec'], plan['setup_sec'] + plan['worker_seconds'])
                self.assertGreaterEqual(plan['pod_deadline_sec'], limits['companion_pod_deadline_sec'])

    def test_short_deadline_is_extended(self):
        plan = c4_target.clock_plan(_run(deadline=100), load_slot_allowance_sec=500)
        self.assertTrue(plan['pod_deadline_extended'])
        self.assertEqual(plan['pod_deadline_sec'], int(plan['setup_sec'] + plan['worker_seconds']))
        long = c4_target.clock_plan(_run(deadline=10 ** 6), load_slot_allowance_sec=500)
        self.assertFalse(long['pod_deadline_extended'])
        self.assertEqual(long['pod_deadline_sec'], 10 ** 6)


class StartUsesPlanTests(unittest.TestCase):
    """``start`` puts the planned clock into the worker info and the deadline into the Pod start."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-c4slack-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def start(self, allowance_env, deadline):
        prep = self.tmp / 'prep'
        prep.mkdir(exist_ok=True)
        files = {k: prep / k for k in ('private_target', 'snapshot', 'worker')}
        for p in files.values():
            p.write_bytes(b'x')
        out = {**{k: str(p) for k, p in files.items()}, 'worker_sha256': hashlib.sha256(b'x').hexdigest(),
               'private_target_sha256': '', 'snapshot_sha256': '', 'worker_relative': 'w.py',
               'private_cases_sha256': '', 'public_sha256': ''}
        seen = {}

        async def fake_pod(**kw):
            seen.update(kw)
            raise RuntimeError('no Pods in unit tests')
        run_dir = self.tmp / f'run-{len(list(self.tmp.iterdir()))}'
        c = c4_target.C4TargetCompanion('D11.1')
        with _env(allowance_env), \
                mock.patch.object(c4_release, 'release', lambda t: SimpleNamespace(root=self.tmp)), \
                mock.patch.object(c4_host, 'run_entry', lambda *a, **k: dict(out)), \
                mock.patch.object(d11, 'base_materials', lambda *a, **k: []), \
                mock.patch.object(d11, 'prepare_runtime', lambda *a, **k: []), \
                mock.patch.object(d11, 'check_material_sources', lambda *a, **k: None), \
                mock.patch.object(c4_target, 'start_offline_pod', fake_pod):
            with self.assertRaisesRegex(RuntimeError, 'no Pods'):
                asyncio.run(c.start(_run(deadline=deadline, tmp=run_dir)))
        return c, seen

    def test_worker_and_pod_follow_the_configured_allowance(self):
        for value, want in ((None, 3600 + 1800 + 1800 + load_slots.DEFAULT_WAIT_SEC), (900, 3600 + 1800 + 1800 + 900)):
            with self.subTest(allowance=value):
                c, seen = self.start(value, 10 ** 6)
                self.assertEqual(c.info['worker_seconds'], want)
                self.assertEqual(c.info['worker_clock']['worker_seconds'], want)
                self.assertEqual(seen['active_deadline_seconds'], 10 ** 6)
                self.assertEqual(seen['load_slot_wait_sec'], want - 3600 - 1800 - 1800)
                self.assertNotIn('worker_seconds', json.dumps(seen, default=str))

    def test_short_run_deadline_extended_for_the_target_pod(self):
        c, seen = self.start(900, 1000)
        plan = c.info['worker_clock']
        self.assertTrue(plan['pod_deadline_extended'])
        self.assertEqual(seen['active_deadline_seconds'], plan['pod_deadline_sec'])
        self.assertGreaterEqual(seen['active_deadline_seconds'], plan['setup_sec'] + c.info['worker_seconds'])

    def test_worker_command_carries_the_planned_seconds(self):
        """``_setup_target`` starts the worker with ``info['worker_seconds']`` (set by ``start``)."""
        self.assertIn("--seconds {seconds:.3f}", Path(c4_target.__file__).read_text())
        self.assertIn("seconds = self.info['worker_seconds']", Path(c4_target.__file__).read_text())


class RefusalUnchangedTests(unittest.TestCase):
    """``before_clock`` still refuses a worker with less time left than the session."""

    def test_refusal(self):
        class Env:
            def __init__(self, rem):
                self.rem, self.files = rem, {}

            async def put_file_bytes(self, path, data, mode=0o644):
                self.files[path] = data

            async def exec(self, command, **kw):
                probe = {'ok': True, 'uid': 1000, 'remaining_s': self.rem, 'network_client': True}
                return SimpleNamespace(stdout='WB_SDK_PROBE=' + json.dumps(probe) + '\n', stderr='', return_code=0)

        async def done():
            return None
        with tempfile.TemporaryDirectory(prefix='test-c4slack-') as d:
            for rem, ok in ((3600, True), (14000, True), (3599.5, False), (3210, False), (None, False)):
                with self.subTest(remaining=rem):
                    c = c4_target.C4TargetCompanion('D11.1')
                    c.dir = Path(d)
                    c.run = _run(seconds=3600)

                    async def go():
                        c._setup = asyncio.ensure_future(done())
                        return await c.before_clock(Env(rem))
                    if ok:
                        self.assertEqual(asyncio.run(go())['agent_sdk_probe']['remaining_s'], rem)
                    else:
                        with self.assertRaisesRegex(RuntimeError, r'target worker clock \(.* s left\) is shorter '
                                                    r'than the session \(3600 s\); refusing to start the clock'):
                            asyncio.run(go())


# Unit tests never reach the cluster: while this module's tests run, the first kubectl on PATH is
# a script that only fails, for this process and every child.
_NO_CLUSTER = {}


def setUpModule():
    d = Path(tempfile.mkdtemp(prefix='c4-no-cluster-'))
    (d / 'kubectl').write_text('#!/bin/sh\necho "unit tests never reach the cluster" >&2\nexit 97\n')
    (d / 'kubectl').chmod(0o755)
    _NO_CLUSTER.update(dir=d, path=os.environ.get('PATH', ''))
    os.environ['PATH'] = f'{d}{os.pathsep}{_NO_CLUSTER["path"]}'


def tearDownModule():
    import shutil
    if _NO_CLUSTER:
        os.environ['PATH'] = _NO_CLUSTER['path']
        shutil.rmtree(_NO_CLUSTER['dir'], ignore_errors=True)
        _NO_CLUSTER.clear()


if __name__ == '__main__':
    unittest.main()
