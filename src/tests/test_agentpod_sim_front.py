"""Model-free tests for the C3 simulator front end and the network SDK transport."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest

from caesrbench.agentpod import sim_front as sf
from caesrbench.agentpod.c3 import net_rpc
from caesrbench.tasks.c3_common.transport import decode, encode

PUBLIC = 'p' * 40
CONTROL = 'c' * 40


class FakeBackend:
    """Stands in for session.TLSClient: echoes, optionally slow."""

    def __init__(self, delay=0.0):
        self.calls = []
        self.delay = delay
        self.closed = False
        self.reply = None

    def call(self, request):
        self.calls.append(request)
        if self.reply is not None:
            return self.reply(request)
        if request.get('op') == 'slow':
            time.sleep(self.delay)
        if request.get('op') == 'boom':
            raise OSError('backend down')
        obs = {'episode_id': 'e1', 'tick': len(self.calls)}
        return {'ok': True, 'op': request['op'], 'observation': obs}

    def close(self):
        self.closed = True


def make_front(tmp, backend=None, **cfg):
    config = {'public_token': PUBLIC, 'control_token': CONTROL, 'record': os.path.join(tmp, 'rec.jsonl'), **cfg}
    return sf.Front(config, backend or FakeBackend(), encode=encode, decode=decode)


class PureChecks(unittest.TestCase):
    def test_hello(self):
        h = lambda tok, lo=False: sf.check_hello({'hello': sf.PROTOCOL, 'token': tok}, public_token=PUBLIC,
                                                 control_token=CONTROL, loopback=lo)
        self.assertEqual(h(PUBLIC)[0], 'agent')
        self.assertEqual(h(PUBLIC, True)[0], 'agent')
        self.assertEqual(h(CONTROL, True)[0], 'controller')
        self.assertIsNone(h(CONTROL, False)[0])          # controller token from the network: refused
        self.assertIsNone(h('x' * 40)[0])
        self.assertIsNone(h(None)[0])
        self.assertIsNone(h(PUBLIC[:-1])[0])
        for bad in (None, [], {'hello': 'other', 'token': PUBLIC}, {'hello': sf.PROTOCOL},
                    {'hello': sf.PROTOCOL, 'token': PUBLIC, 'role': 'controller'}):
            self.assertIsNone(sf.check_hello(bad, public_token=PUBLIC, control_token=CONTROL, loopback=True)[0])

    def test_loopback(self):
        self.assertTrue(sf.is_loopback(('127.0.0.1', 1)))
        self.assertTrue(sf.is_loopback(('::1', 1, 0, 0)))
        self.assertTrue(sf.is_loopback(('::ffff:127.0.0.1', 1, 0, 0)))
        self.assertFalse(sf.is_loopback(('192.0.2.123', 1)))
        self.assertFalse(sf.is_loopback(('garbage', 1)))

    def test_agent_requests(self):
        ok = {'op': 'observe', 'request_id': 'a'}
        self.assertIsNone(sf.check_request(ok, 'agent'))
        for bad in ({'op': '__terminate', 'request_id': 'a'}, {'op': '__activate', 'request_id': 'a'},
                    {'op': '__front_deadline', 'request_id': 'a', 'seconds': 1},
                    {'op': '__harbor_prepare', 'request_id': 'a'},
                    {**ok, 'session_id': 'x'}, {**ok, 'harbor_activation': {}}, {**ok, 'token': CONTROL}):
            self.assertEqual(sf.check_request(bad, 'agent')['code'], 'forbidden', bad)
        for bad in (None, [], {'op': 'observe'}, {'op': 'observe', 'request_id': ''},
                    {'op': 'observe', 'request_id': 'x' * 129}, {'request_id': 'a'}, {'op': 3, 'request_id': 'a'}):
            self.assertEqual(sf.check_request(bad, 'agent')['code'], 'request_format', bad)
        self.assertIsNone(sf.check_request({'op': '__terminate', 'request_id': 'a'}, 'controller'))
        self.assertEqual(sf.check_request(ok, 'nobody')['code'], 'unauthorized')

    def test_tokens_must_differ_and_be_long(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                sf.Front({'public_token': PUBLIC, 'control_token': PUBLIC}, FakeBackend(), encode=encode, decode=decode)
            with self.assertRaises(ValueError):
                sf.Front({'public_token': 'short', 'control_token': CONTROL}, FakeBackend(), encode=encode, decode=decode)
            make_front(tmp)


class HandleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.now = [100.0]
        self.backend = FakeBackend()
        self.front = make_front(self.tmp, self.backend)
        self.front.clock = lambda: self.now[0]

    def tearDown(self):
        self._tmp.cleanup()

    def test_private_ops_never_reach_backend(self):
        r = self.front.handle('agent', {'op': '__terminate', 'request_id': 'a'})
        self.assertEqual(r['error']['code'], 'forbidden')
        self.assertIn('time_left_s', r)
        self.assertEqual(self.backend.calls, [])
        r = self.front.handle('controller', {'op': '__terminate', 'request_id': 'b'})
        self.assertTrue(r['ok'])
        self.assertEqual(self.backend.calls[0]['op'], '__terminate')

    def test_time_left_and_deadline(self):
        r = self.front.handle('agent', {'op': 'observe', 'request_id': 'a'})
        self.assertIsNone(r['time_left_s'])
        r = self.front.handle('agent', {'op': '__front_deadline', 'request_id': 'd', 'seconds': 60})
        self.assertEqual(r['error']['code'], 'forbidden')
        r = self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'd', 'seconds': 60})
        self.assertTrue(r['ok'])
        self.assertEqual(self.front.handle('agent', {'op': 'observe', 'request_id': 'b'})['time_left_s'], 60.0)
        self.now[0] += 20.5
        self.assertEqual(self.front.handle('agent', {'op': 'observe', 'request_id': 'c'})['time_left_s'], 39.5)
        self.now[0] += 40 + sf.DEADLINE_GRACE_S + 1
        r = self.front.handle('agent', {'op': 'observe', 'request_id': 'e'})
        self.assertEqual((r['error']['code'], r['time_left_s']), ('deadline_passed', 0.0))
        self.assertEqual(len(self.backend.calls), 3)   # a, b, c; e was refused
        # The controller can still reach the simulator after the agent's deadline.
        self.assertTrue(self.front.handle('controller', {'op': '__terminate', 'request_id': 'f'})['ok'])
        bad = self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'g', 'seconds': -1})
        self.assertEqual(bad['error']['code'], 'request_format')

    def test_deadline_from_session_epoch(self):
        self.front.wall = lambda: 1_000_000.0 + self.now[0]
        r = self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'd',
                                             'deadline_epoch': 1_000_000.0 + 100.0 + 1197.35})
        self.assertTrue(r['ok'])
        self.assertEqual(r['set_with_seconds_left'], 1197.35)
        self.assertEqual(self.front.handle('agent', {'op': 'observe', 'request_id': 'a'})['time_left_s'], 1197.35)
        status = self.front.handle('controller', {'op': '__front_status', 'request_id': 's'})
        self.assertEqual(status['deadline_epoch'], 1_000_000.0 + 1297.35)
        self.assertEqual(r['deadline_source'], 'deadline_epoch')     # old message shape
        for bad in ({'deadline_epoch': 'x'}, {'deadline_epoch': 1_000_000.0 + 50.0},
                    {'deadline_epoch': 'x', 'seconds': 5}, {'deadline_epoch': 1_000_000.0 + 2000.0, 'seconds': -5}):
            r = self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'g', **bad})
            self.assertEqual(r['error']['code'], 'request_format', bad)

    def test_deadline_from_remaining_seconds_ignores_pod_wall_clock(self):
        # The simulator Pod's wall clock is 500 s ahead of the host: the old epoch-only shape
        # would lose 500 s; remaining seconds (new shape) keep the session's deadline.
        host_now = 1_000_000.0
        self.front.wall = lambda: host_now + 500.0 + (self.now[0] - 100.0)
        r = self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'd',
                                             'seconds': 1197.35, 'deadline_epoch': host_now + 1197.35})
        self.assertTrue(r['ok'])
        self.assertEqual((r['deadline_source'], r['set_with_seconds_left']), ('seconds', 1197.35))
        self.assertEqual((r['deadline_monotonic'], r['set_at_monotonic']), (1297.35, 100.0))
        self.assertEqual(r['deadline_epoch'], host_now + 1197.35)    # recorded as sent
        self.now[0] += 197.35
        a = self.front.handle('agent', {'op': 'observe', 'request_id': 'a'})
        self.assertEqual(a['time_left_s'], 1000.0)
        status = self.front.handle('controller', {'op': '__front_status', 'request_id': 's'})
        self.assertEqual((status['deadline_monotonic'], status['now_monotonic'], status['time_left_s']),
                         (1297.35, 297.35, 1000.0))
        self.now[0] += 1000 + sf.DEADLINE_GRACE_S + 0.5              # refusal from the monotonic clock
        self.assertEqual(self.front.handle('agent', {'op': 'observe', 'request_id': 'b'})['error']['code'],
                         'deadline_passed')
        with open(self.front.record_path) as fh:
            rows = [json.loads(x) for x in fh]
        agent = [x for x in rows if x.get('role') == 'agent']
        self.assertEqual([x['time_left_s'] + x['mono'] for x in agent if x['time_left_s']], [1297.35])

    def test_get_time_reports_session_deadline(self):
        self.backend.reply = lambda req: {'ok': True, 'remaining_seconds': 3500.0, 'total_seconds': 3600,
                                          'elapsed_seconds': 100.0, 'deadline_monotonic': 9.0,
                                          'protocol_version': 'p'}
        r = self.front.handle('agent', {'op': 'get_time', 'request_id': 'a'})
        self.assertEqual(r['remaining_seconds'], 3500.0)          # no session deadline yet: unchanged
        self.front.handle('controller', {'op': '__front_deadline', 'request_id': 'd', 'seconds': 600})
        self.now[0] += 10
        r = self.front.handle('agent', {'op': 'get_time', 'request_id': 'b'})
        self.assertEqual((r['remaining_seconds'], r['time_left_s'], r['front_time_left_s']), (590.0, 590.0, 590.0))
        self.assertFalse({'total_seconds', 'elapsed_seconds', 'deadline_monotonic'} & set(r))
        self.assertEqual(r['protocol_version'], 'p')
        r = self.front.handle('controller', {'op': 'get_time', 'request_id': 'c'})
        self.assertEqual(r['remaining_seconds'], 3500.0)          # the controller sees the original clock

    def test_backend_failure_is_reported(self):
        r = self.front.handle('agent', {'op': 'boom', 'request_id': 'a'})
        self.assertEqual(r['error']['code'], 'simulator_unavailable')

    def test_record(self):
        self.front.handle('agent', {'op': 'step', 'request_id': 'a', 'action': {'x': [1.0]}})
        self.front.handle('agent', {'op': '__terminate', 'request_id': 'b'})
        rows = [json.loads(l) for l in open(os.path.join(self.tmp, 'rec.jsonl'))]
        self.assertEqual([(r['op'], r['ok'], r['error']) for r in rows],
                         [('step', True, None), ('__terminate', False, 'forbidden')])
        self.assertEqual(rows[0]['request']['action'], {'x': [1.0]})
        self.assertNotIn(PUBLIC, open(os.path.join(self.tmp, 'rec.jsonl')).read())

    def test_visible_filter_applies_to_agent_only(self):
        self.front.visible = lambda v: {k: v[k] for k in v if k != 'observation'}
        self.assertNotIn('observation', self.front.handle('agent', {'op': 'observe', 'request_id': 'a'}))
        self.assertIn('observation', self.front.handle('controller', {'op': 'observe', 'request_id': 'b'}))


class SocketTests(unittest.TestCase):
    """Real TCP on loopback: tokens, concurrency, SDK transport."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.backend = FakeBackend(delay=0.5)
        self.front = make_front(self._tmp.name, self.backend, max_agent_connections=2)
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(16)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.front.serve, args=(self.listener,), daemon=True)
        self.thread.start()
        self.endpoint = {'host': '127.0.0.1', 'port': self.port, 'token': PUBLIC}

    def tearDown(self):
        self.front.stopping.set()
        self.thread.join(5)
        self.listener.close()
        self._tmp.cleanup()

    def x(self, token, requests):
        return sf.client_exchange('127.0.0.1', self.port, token, requests, encode=encode, decode=decode, timeout=10)

    def test_without_or_with_wrong_token_refused(self):
        for tok in ('', 'w' * 40):
            out = self.x(tok, [{'op': 'observe', 'request_id': 'a'}])
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]['response']['error']['code'], 'unauthorized')
        sock = socket.create_connection(('127.0.0.1', self.port), timeout=5)   # raw request, no hello
        sf.write_frame(sock, encode({'op': 'observe', 'request_id': 'a'}))
        reply = decode(sf.read_frame(sock, 1 << 20))
        self.assertEqual(reply['response']['error']['code'], 'protocol')
        sock.close()
        self.assertEqual(self.backend.calls, [])

    def test_agent_and_controller(self):
        out = self.x(PUBLIC, [{'op': 'observe', 'request_id': 'a'}, {'op': '__terminate', 'request_id': 'b'},
                              {'op': 'observe', 'request_id': 'c', 'session_id': 's'}])
        self.assertEqual(out[0]['response']['role'], 'agent')
        self.assertTrue(out[1]['response']['ok'])
        self.assertEqual(out[2]['response']['error']['code'], 'forbidden')
        self.assertEqual(out[3]['response']['error']['code'], 'forbidden')
        out = self.x(CONTROL, [{'op': '__front_status', 'request_id': 'd'}])
        self.assertEqual(out[0]['response']['role'], 'controller')
        self.assertEqual(out[1]['response']['counts']['agent'], 3)

    def test_connection_limit(self):
        held = [socket.create_connection(('127.0.0.1', self.port), timeout=5) for _ in range(2)]
        for s in held:
            sf.write_frame(s, encode({'hello': sf.PROTOCOL, 'token': PUBLIC}))
            self.assertTrue(decode(sf.read_frame(s, 1 << 20))['response']['ok'])
        out = self.x(PUBLIC, [])
        self.assertEqual(out[0]['response']['error']['code'], 'too_many_connections')
        for s in held:
            s.close()

    def test_held_agent_connection_does_not_block_controller(self):
        held = socket.create_connection(('127.0.0.1', self.port), timeout=5)
        sf.write_frame(held, encode({'hello': sf.PROTOCOL, 'token': PUBLIC}))
        decode(sf.read_frame(held, 1 << 20))
        t = time.monotonic()
        out = self.x(CONTROL, [{'op': '__front_status', 'request_id': 'a'}, {'op': '__terminate', 'request_id': 'b'}])
        self.assertLess(time.monotonic() - t, 0.4)
        self.assertEqual(out[1]['response']['connections']['agent'], 1)
        self.assertTrue(out[2]['response']['ok'])
        # A request in flight holds the simulator channel only for its own duration.
        sf.write_frame(held, encode({'op': 'slow', 'request_id': 's'}))
        time.sleep(0.1)
        t = time.monotonic()
        out = self.x(CONTROL, [{'op': '__front_status', 'request_id': 'c'}, {'op': 'observe', 'request_id': 'd'}])
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertEqual(decode(sf.read_frame(held, 1 << 20))['response']['op'], 'slow')
        held.close()

    def test_oversized_request(self):
        out = self.x(PUBLIC, [{'op': 'step', 'request_id': 'a', 'pad': 'x' * 200000}])
        self.assertEqual(out[1]['response']['error']['code'], 'request_format')

    def test_sdk_transport(self):
        c = net_rpc.Client('/work/c3_rpc', timeout=10, endpoint=self.endpoint)
        self.front.deadline = self.front.clock() + 300
        r = c.observe()
        self.assertTrue(r['ok'])
        self.assertEqual((c.episode_id, c.tick), ('e1', 1))
        self.assertGreater(r['time_left_s'], 299)
        self.assertEqual(c.time_left_s, r['time_left_s'])
        r = c.step({'a': [0.0]})
        self.assertEqual(self.backend.calls[-1]['expected_tick'], 1)
        self.assertEqual(c.call('__terminate')['error']['code'], 'forbidden')
        # reconnect after the server dropped the connection
        c._sock.close()
        self.assertTrue(c.observe()['ok'])
        c.close()
        bad = net_rpc.Client(endpoint={**self.endpoint, 'token': 'w' * 40}, timeout=5)
        with self.assertRaises(PermissionError):
            bad.observe()

    def test_sdk_endpoint_file(self):
        path = os.path.join(self._tmp.name, 'endpoint.json')
        with open(path, 'w') as fh:
            json.dump(self.endpoint, fh)
        old = os.environ.get('CAESRBENCH_C3_ENDPOINT')
        os.environ['CAESRBENCH_C3_ENDPOINT'] = path
        try:
            c = net_rpc.Client()
            self.assertTrue(c.observe()['ok'])
            c.close()
        finally:
            if old is None:
                os.environ.pop('CAESRBENCH_C3_ENDPOINT')
            else:
                os.environ['CAESRBENCH_C3_ENDPOINT'] = old

    def test_sdk_unreachable(self):
        c = net_rpc.Client(endpoint={'host': '127.0.0.1', 'port': 1, 'token': PUBLIC}, retries=2, timeout=2)
        with self.assertRaises(net_rpc.SimulatorConnectionError):
            c.observe()

# ---- structurally off the cluster: no kubectl on PATH in this module
try:
    from tests import c3_offline
except ImportError:  # run as a plain script from src/tests
    import c3_offline


def setUpModule():
    c3_offline.enter()


def tearDownModule():
    c3_offline.leave()


class C3OfflineGuard(unittest.TestCase):
    def test_no_kubectl_on_path(self):
        import os as _os
        import shutil as _shutil
        self.assertIsNone(_shutil.which('kubectl'))
        self.assertEqual(_os.environ['PATH'], c3_offline.active_dir())


if __name__ == '__main__':
    unittest.main()
