"""Model-free tests: the proxy's session cutoff and the tightened Pod deadlines."""
import asyncio
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import load_slots, proxy, proxy_pod, runner
import test_agentpod_runner as tr
from test_agentpod_proxy import client_hello, resolver_for


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class CutoffLogicTests(unittest.TestCase):
    def server(self, default=600.0, clock=None, **kw):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        srv = proxy.ProxyServer(('127.0.0.1', 0), ['api.anthropic.com'], str(d / 'access.log'),
                                default_cutoff_seconds=default, clock=clock or Clock(),
                                cutoff_request=str(d / 'cutoff.request'), cutoff_ack=str(d / 'cutoff.ack'), **kw)
        self.addCleanup(srv.server_close)
        return srv, d

    def log(self, d):
        return [json.loads(x) for x in (d / 'access.log').read_text().splitlines()]

    def test_default_cutoff_from_start(self):
        clock = Clock()
        srv, d = self.server(600, clock)
        self.assertEqual(srv.default_cutoff, clock.t + 600)
        self.assertFalse(srv.cutoff_passed())
        clock.t += 599.9
        self.assertFalse(srv.cutoff_passed())
        clock.t += 0.1
        self.assertTrue(srv.cutoff_passed())
        ev = self.log(d)[0]
        self.assertEqual((ev['event'], ev['after_seconds']), ('cutoff_default', 600.0))

    def test_no_default_no_cutoff(self):
        srv, _ = self.server(None)
        self.assertIsNone(srv.cutoff)
        self.assertFalse(srv.cutoff_passed(now=1e12))
        for bad in (0, -5, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                self.server(bad)

    def test_moved_earlier_once_and_never_later(self):
        clock = Clock()
        srv, d = self.server(600, clock)
        ack = srv.set_cutoff(clock.t + 100)
        self.assertEqual(ack['event'], 'cutoff_set')
        self.assertFalse(ack['clamped_to_default'])
        self.assertEqual(srv.cutoff, clock.t + 100)
        again = srv.set_cutoff(clock.t + 50)            # second move refused, even earlier
        self.assertEqual((again['event'], again['reason']), ('cutoff_request_refused', 'cutoff already moved'))
        self.assertEqual(srv.cutoff, clock.t + 100)
        srv2, _ = self.server(600, clock)
        late = srv2.set_cutoff(clock.t + 5000)          # later than the default: clamped
        self.assertTrue(late['clamped_to_default'])
        self.assertEqual(srv2.cutoff, srv2.default_cutoff)
        events = [e['event'] for e in self.log(d)]
        self.assertEqual(events, ['cutoff_default', 'cutoff_set', 'cutoff_request_refused'])

    def test_invalid_request_does_not_move(self):
        srv, _ = self.server(600)
        self.assertEqual(srv.set_cutoff('x')['reason'], 'invalid cutoff')
        self.assertEqual(srv.set_cutoff(float('nan'))['reason'], 'invalid cutoff')
        self.assertEqual(srv.cutoff, srv.default_cutoff)
        self.assertFalse(srv.cutoff_moved)

    def test_request_file_and_ack(self):
        clock = Clock()
        srv, d = self.server(600, clock)
        self.assertIsNone(srv.poll_cutoff_request())     # no file yet
        (d / 'cutoff.request').write_text(json.dumps({'remaining_s': 30, 'written_epoch': clock.t + 1}))
        ack = srv.poll_cutoff_request()
        self.assertEqual(ack['event'], 'cutoff_set')
        self.assertEqual(srv.cutoff, clock.t + 31)
        self.assertEqual(json.loads((d / 'cutoff.ack').read_text())['cutoff_epoch'], round(clock.t + 31, 3))
        self.assertIsNone(srv.poll_cutoff_request())     # handled once
        clock.t += 31
        self.assertTrue(srv.check_cutoff_reached())
        self.assertFalse(srv.check_cutoff_reached())     # logged once
        reached = [e for e in self.log(d) if e['event'] == 'cutoff_reached']
        self.assertEqual(len(reached), 1)
        self.assertTrue(reached[0]['moved_by_controller'])

    def test_garbage_request_refused(self):
        srv, d = self.server(600)
        (d / 'cutoff.request').write_text('not json')
        self.assertEqual(srv.poll_cutoff_request()['event'], 'cutoff_request_refused')

    def test_set_cutoff_script_runs_locally(self):
        """The exec'd helper writes the request once and prints the acknowledgement."""
        import subprocess
        import sys
        srv, d = self.server(600, time.time)
        stop = threading.Event()
        t = threading.Thread(target=srv.watch_cutoff, args=(stop, 0.05), daemon=True)
        t.start()
        self.addCleanup(stop.set)
        argv = [sys.executable, '-I', '-c', proxy_pod.SET_CUTOFF, str(d / 'cutoff.request'),
                str(d / 'cutoff.ack'), '120', '10']
        first = json.loads(subprocess.run(argv, capture_output=True, check=True).stdout)
        self.assertEqual(first['event'], 'cutoff_set')
        self.assertFalse(first['already_requested'])
        self.assertAlmostEqual(srv.cutoff, time.time() + 120, delta=5)
        second = json.loads(subprocess.run(argv[:-2] + ['10', '5'], capture_output=True, check=True).stdout)
        self.assertTrue(second['already_requested'])
        self.assertEqual(second['cutoff_epoch'], first['cutoff_epoch'])  # still the first


class CutoffServerTests(unittest.TestCase):
    """Through a local proxy and an echo remote: refused after the cutoff, tunnels closed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / 'access.log'
        self.echo = socket.create_server(('127.0.0.1', 0))
        threading.Thread(target=self._echo, daemon=True).start()
        addr = self.echo.getsockname()
        self.server = proxy.ProxyServer(('127.0.0.1', 0), ['api.anthropic.com'], str(self.log),
                                        idle_timeout=30, resolver=resolver_for('160.79.104.10'),
                                        connector=lambda a: socket.create_connection(addr, 5),
                                        default_cutoff_seconds=3600)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stop = threading.Event()
        threading.Thread(target=self.server.watch_cutoff, args=(self.stop, 0.05), daemon=True).start()

    def tearDown(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.echo.close()
        self.tmp.cleanup()

    def _echo(self):
        while True:
            try:
                conn, _ = self.echo.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    @staticmethod
    def _serve(conn):
        with conn:
            try:
                while data := conn.recv(65536):
                    conn.sendall(data)
            except OSError:
                pass

    def open_tunnel(self):
        sock = socket.create_connection(self.server.server_address, 5)
        sock.sendall(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n')
        status = b''
        while b'\r\n\r\n' not in status:
            chunk = sock.recv(1)
            if not chunk:
                break
            status += chunk
        return sock, status.split(b'\r\n', 1)[0].decode(), status

    def records(self, pred, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            recs = [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
            got = [r for r in recs if pred(r)]
            if got:
                return got
            time.sleep(0.05)
        self.fail('missing log line')

    def test_before_and_after_cutoff(self):
        sock, status, _ = self.open_tunnel()
        self.assertEqual(status, 'HTTP/1.1 200 Connection Established')
        hello = client_hello('api.anthropic.com')
        sock.sendall(hello)
        sock.settimeout(5)
        got = b''
        while len(got) < len(hello):
            got += sock.recv(65536)
        self.assertEqual(got, hello)                      # the tunnel works before the cutoff
        self.server.set_cutoff(time.time() + 0.3)
        sock.settimeout(5)
        t0 = time.time()
        self.assertEqual(sock.recv(1), b'')               # closed by the proxy at the cutoff
        self.assertLess(time.time() - t0, 4)
        sock.close()
        closed = self.records(lambda r: r.get('reason') == 'allowlisted; closed at cutoff')
        self.assertEqual(closed[0]['decision'], 'allow')
        reached = self.records(lambda r: r.get('event') == 'cutoff_reached')
        self.assertEqual(len(reached), 1)
        sock2, status2, raw = self.open_tunnel()
        sock2.close()
        self.assertTrue(status2.startswith('HTTP/1.1 403'), status2)
        self.assertIn(b'X-CaesrBench-Proxy: session cutoff passed', raw)
        denied = self.records(lambda r: r.get('reason') == proxy.CUTOFF_REASON)
        self.assertEqual((denied[0]['decision'], denied[0]['host']), ('deny', 'api.anthropic.com'))


class ProxyPodTests(unittest.TestCase):
    def test_pod_args_and_deadline(self):
        pod = proxy_pod.build_proxy_pod('s9e', ['api.anthropic.com'], active_deadline_seconds=4321,
                                        default_cutoff_seconds=1234.2)
        self.assertEqual(pod['spec']['activeDeadlineSeconds'], 4321)
        cmd = pod['spec']['containers'][0]['command']
        self.assertEqual(cmd[cmd.index('--default-cutoff-seconds') + 1], '1235')
        self.assertEqual(cmd[cmd.index('--cutoff-request') + 1], proxy_pod.CUTOFF_REQUEST_PATH)
        self.assertTrue(proxy_pod.CUTOFF_REQUEST_PATH.startswith(proxy_pod.RUN_DIR + '/'))
        self.assertEqual(proxy_pod.check_proxy_pod(pod), [])
        with self.assertRaises(ValueError):
            proxy_pod.build_proxy_pod('s9e', ['api.anthropic.com'], default_cutoff_seconds=0)

    def test_set_cutoff_checks_uid(self):
        class K:
            def get_uid(self, name):
                return 'other'
        with self.assertRaises(RuntimeError):
            proxy_pod.set_cutoff('p', 'uid', 10, K())


class _Task(tr._OkTask):
    warmup_timeout_sec = 1200


class _SimLike:
    name = 'simulator'

    def pre_clock_seconds(self, start):
        return 2 * start + 1000


class LifetimeLimitTests(unittest.TestCase):
    def test_generic_numbers(self):
        slot = int(load_slots.slot_wait_allowance_sec())     # one load-slot wait of the agent Pod
        for budget, agent in ((1800, 1800 + 900 + 1200 + 1800 + 1200 + slot),
                              (3600, 1800 + 900 + 1200 + 3600 + 1200 + slot)):
            lim = runner.lifetime_limits(_Task(), budget, 1800)
            self.assertEqual(lim['pre_clock_allowance_sec'], 3900)
            self.assertEqual(lim['agent_pod_deadline_sec'], agent)
            # + the queue allowance (86400) of the agent Pod, which may queue while these run
            self.assertEqual(lim['proxy_pod_deadline_sec'], agent + 86400 + 300)
            self.assertEqual(lim['companion_pod_deadline_sec'], agent + 86400)
            self.assertEqual(lim['proxy_default_cutoff_sec'], 3900 + budget + 300 + 86400 + slot)

    def test_retries_and_companions(self):
        t = _Task()
        t.warmup_retries = 2
        lim = runner.lifetime_limits(t, 600, 1000, [_SimLike(), tr._Comp6g('other')], cutoff_grace_sec=120)
        per = 1000 + 900 + 1200
        self.assertEqual(lim['companion_pre_clock_sec'], {'simulator': 3000.0, 'other': 3200.0})
        self.assertEqual(lim['pre_clock_allowance_sec'], 3 * per + 3000 + 3200)
        slots = 5 * int(load_slots.slot_wait_allowance_sec())   # 3 agent-Pod attempts + 2 companions
        self.assertEqual(lim['load_slot_extension_sec'], slots)
        self.assertEqual(lim['agent_pod_deadline_sec'], 3 * per + 6200 + 600 + 1200 + slots)
        self.assertEqual(lim['proxy_default_cutoff_sec'], 3 * per + 6200 + 600 + 120 + 3 * 86400 + slots)   # agent + 2

    def test_sim_companion_allowance(self):
        from caesrbench.agentpod.sim_companion import SIM_UPLOAD_ALLOWANCE_SEC, SimCompanion
        c = SimCompanion.__new__(SimCompanion)
        c.preflight_timeout, c.startup_timeout_sec = 75, 1500
        self.assertEqual(c.pre_clock_seconds(1800), 3600 + SIM_UPLOAD_ALLOWANCE_SEC + 135 + 1500)
        c.preflight_timeout = None
        self.assertEqual(c.pre_clock_seconds(1800), 1800 + SIM_UPLOAD_ALLOWANCE_SEC + 1500)


class RunnerCutoffTests(unittest.TestCase):
    """The runner sets the cutoff at clock start, records the acknowledgement, sizes the Pods."""
    run_with = tr.RunnerS6gTests.run_with

    def _run(self, set_cutoff, session_extra=None):
        calls = []

        def fake_set(name, uid, remaining, kube, wait=20):
            calls.append((name, uid, remaining, time.time()))
            return set_cutoff(remaining)

        async def session(kw):
            await kw['on_clock_start'](time.time() + 60)
            if session_extra:
                await session_extra()
            return {'exit_reason': 'finish', 'ended_by': 'finish', 'error': None, 'failure': None,
                    'has_submission': False, 'final': None, 'submissions': []}
        with mock.patch.object(runner.pp, 'set_cutoff', fake_set):
            out, run_dir = self.run_with([], session, task=_Task())
        return out, run_dir, calls

    def test_cutoff_set_at_clock_start_and_recorded(self):
        def ack(remaining):
            now = time.time()
            return {'event': 'cutoff_set', 'time': 'x', 'proxy_epoch': now, 'cutoff_epoch': now + remaining,
                    'clamped_to_default': False, 'host_epoch_sent': now, 'host_epoch_answered': now}
        out, run_dir, calls = self._run(ack)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(len(calls), 1)
        name, uid, remaining, _ = calls[0]
        self.assertEqual(uid, 'proxy-uid')
        self.assertAlmostEqual(remaining, 60 + 300, delta=3)
        rec = out['proxy_cutoff']
        self.assertTrue(rec['confirmed'])
        self.assertEqual(rec['grace_s'], 300)
        self.assertLess(abs(rec['applied_minus_requested_s']), 1)
        self.assertIn('requested_utc', rec)
        phases = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()]
        self.assertTrue(any(p['event'] == 'proxy_cutoff' and p['confirmed'] for p in phases))
        spec = json.loads((run_dir / 'agent_pod.json').read_text())
        pspec = json.loads((run_dir / 'proxy_pod.json').read_text())
        want = 1800 + 900 + 1200 + 60 + 1200 + int(load_slots.slot_wait_allowance_sec())   # load-slot wait allowance
        self.assertEqual(spec['spec']['activeDeadlineSeconds'], want)
        self.assertEqual(pspec['spec']['activeDeadlineSeconds'], want + 86400 + 300)     # queue wait + grace
        cmd = pspec['spec']['containers'][0]['command']
        self.assertEqual(cmd[cmd.index('--default-cutoff-seconds') + 1],
                         str(3900 + 60 + 300 + 86400 + int(load_slots.slot_wait_allowance_sec())))
        self.assertEqual(out['lifetime']['agent_pod_deadline_sec'], want)

    def test_unconfirmed_cutoff_is_recorded_not_fatal(self):
        def fail(remaining):
            raise RuntimeError('exec failed')
        with mock.patch.object(runner.asyncio, 'sleep', new=_no_sleep):
            out, _, calls = self._run(fail)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(len(calls), 3)
        self.assertFalse(out['proxy_cutoff']['confirmed'])
        self.assertEqual(len(out['proxy_cutoff']['attempts']), 3)

    def test_pre_clock_guard(self):
        """A pre-clock phase that used up its allowance stops before the clock."""
        started = []

        async def session(kw):
            started.append(1)
            return {}
        real = runner.lifetime_limits

        def tiny(*a, **k):
            lim = real(*a, **k)
            lim['proxy_default_cutoff_sec'] = int(a[1]) + 300 + 10   # 10 s allowance
            return lim
        with mock.patch.object(runner, 'lifetime_limits', tiny):
            out, _ = self.run_with([], session, task=_Task())
        self.assertEqual(started, [])
        self.assertEqual(out['reason'], 'pre_clock_allowance_exceeded')
        self.assertTrue(out['cleanup_all_gone'])


_real_sleep = asyncio.sleep


async def _no_sleep(_s):
    await _real_sleep(0)


if __name__ == '__main__':
    unittest.main()
