"""Model-free tests for the C4 D11 target front end and the network FileClient.

Loopback only. A fake worker thread plays ``target_worker.py`` (same mailbox
files, same packet format and ``request_digest`` rule). The replacement
``FileClient`` of each task runs under that release's own interpreter with the
task module copied to a temp dir and the override placed on top.
"""
import base64
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
from caesrbench import site_config
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

REPO = Path(__file__).resolve().parents[2]
FRONT_PATH = REPO / 'src/caesrbench/agentpod/tasks/c4_target_front.py'
OVERRIDES = REPO / 'src/caesrbench/agentpod/tasks/overrides'
RELEASES = site_config.C4_DEFAULT_RELEASES
MODULES = {'D11.1': 'd11_1_inspection_lamp', 'D11.2': 'd11_2_insertion', 'D11.3': 'd11_3_bottle_task',
           'D11.4': 'd11_4_surface_craft_v2', 'D11.5': 'd11_5_rigid_object'}
PUBLIC = 'p' * 40
CONTROL = 'c' * 40

_spec = importlib.util.spec_from_file_location('c4_target_front_under_test', FRONT_PATH)
front_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(front_mod)


def tiny_png():
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = b''.join(b'\x00' + bytes([255, 0, 0] * 2) for _ in range(2))
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 2, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
    return base64.b64encode(png).decode('ascii')


PNG = tiny_png()


class FakeWorker(threading.Thread):
    """Mailbox loop of target_worker.py: skip identical raw bytes, oversized, non-JSON and non-dict requests."""

    def __init__(self, work, *, delay=0.0, silent=False, remaining=1000, bad_digest=False, refuse=None):
        super().__init__(daemon=True)
        self.work, self.delay, self.silent, self.remaining, self.bad_digest = Path(work), delay, silent, remaining, bad_digest
        self.refuse = refuse or {}      # op -> error string answered with ok=false (the target's own refusal)
        self.forwards = []
        self.stop = threading.Event()

    def run(self):
        (self.work / 'target_ready.json').write_text(json.dumps({'ready': True, 'mode': 'rgb_only'}))
        last = None
        while not self.stop.is_set():
            try:
                raw = (self.work / 'request.json').read_bytes()
            except FileNotFoundError:
                time.sleep(.01)
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if digest == last:
                time.sleep(.01)
                continue
            last = digest
            if len(raw) > 1_000_000:
                continue
            try:
                request = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(request, dict):
                continue
            self.forwards.append(raw)
            if self.silent:
                continue
            time.sleep(self.delay)
            reply = dict(ok=True, op=request.get('op'), echo_keys=sorted(request), remaining_s=self.remaining,
                         episode=0, observation=dict(tick=len(self.forwards), cameras=dict(
                             overview=dict(rgb=dict(encoding='png/base64', data=PNG), tick=0, time_s=0.0))))
            if request.get('op') in self.refuse:
                reply = dict(ok=False, error=self.refuse[request['op']], remaining_s=self.remaining)
            request_digest = hashlib.sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode()).hexdigest()
            if self.bad_digest:
                request_digest = '0' * 64
            packet = json.dumps(dict(request_id=request.get('request_id'), request_digest=request_digest, reply=reply))
            temp = self.work / 'response.tmp'
            temp.write_bytes(packet.encode())
            temp.replace(self.work / 'response.json')


def post(url, body, headers=None, timeout=30):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=body, method='POST', headers=headers or {})
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class FrontCase(unittest.TestCase):
    def start(self, worker=None, pid_alive=True, **cfg):
        self.tmp = tempfile.TemporaryDirectory(prefix='c4front-')
        root = Path(self.tmp.name)
        self.work = root / 'work'
        self.work.mkdir()
        pid_file = root / 'worker.pid'
        if pid_alive:
            pid_file.write_text(str(os.getpid()))
        config = dict(task_id='D11.2', host='127.0.0.1', port=0, public_token=PUBLIC, control_token=CONTROL,
                      work_dir=str(self.work), log_dir=str(root / 'log'), worker_pid_file=str(pid_file), poll_s=0.01)
        config.update(cfg)
        cfg_path = root / 'front.json'
        cfg_path.write_text(json.dumps(config))
        self.front = front_mod.TargetFront(front_mod.load_config(cfg_path))
        self.server = front_mod.make_server(self.front)
        self.port = self.server.server_address[1]
        config['port'] = self.port
        cfg_path.write_text(json.dumps(config))
        self.cfg_path = cfg_path
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs=dict(poll_interval=.05), daemon=True)
        self.thread.start()
        self.worker = worker(self.work) if worker else FakeWorker(self.work)
        self.worker.start()
        self.url = f'http://127.0.0.1:{self.port}/{PUBLIC}/rpc'
        self._stopped = False
        self.addCleanup(self.stop)

    def stop(self):
        if getattr(self, '_stopped', True):
            return
        self._stopped = True
        self.worker.stop.set()
        self.worker.join(5)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.tmp.cleanup()

    def rpc(self, request, **kw):
        body = request if isinstance(request, bytes) else json.dumps(request).encode()
        status, raw = post(self.url, body, **kw)
        return status, (json.loads(raw) if raw else None)

    def control(self, op, args=None, token=CONTROL):
        status, raw = post(f'http://127.0.0.1:{self.port}/control/{op}', json.dumps(args or {}).encode(),
                           {'X-WB-Control': token})
        return status, (json.loads(raw) if raw else None)

    def log(self):
        return [json.loads(line) for line in (Path(self.front.log_path).read_text().splitlines())]


class TestFront(FrontCase):
    def test_forward_extra_keys_and_canonical_bytes(self):
        self.start()
        request = {'op': 'observe', 'request_id': 'r1', 'zeta': [1, 2.5], 'alpha': {'b': 1, 'a': 'é'}}
        status, reply = self.rpc(request)
        self.assertEqual(status, 200)
        self.assertEqual(reply['echo_keys'], ['alpha', 'op', 'request_id', 'zeta'])
        self.assertEqual(self.worker.forwards, [json.dumps(request, sort_keys=True, allow_nan=False).encode()])
        self.assertEqual(reply['observation']['cameras']['overview']['rgb']['data'], PNG)

    def test_replay_identical_request(self):
        self.start()
        request = {'op': 'observe', 'request_id': 'r1'}
        first = self.rpc(request)[1]
        second = self.rpc(request)[1]
        self.assertEqual(first, second)
        self.assertEqual(len(self.worker.forwards), 1)
        self.assertEqual([e['outcome'] for e in self.log()], ['forwarded', 'replayed'])
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r2'})[0], 200)
        self.assertEqual(len(self.worker.forwards), 2)

    def test_tokens_and_paths(self):
        self.start()
        good = json.dumps({'op': 'observe', 'request_id': 'r1'}).encode()
        for path in ('/' + 'x' * 40 + '/rpc', '/rpc', f'/{PUBLIC}/rpc/', f'/{CONTROL}/rpc', f'/{PUBLIC}/rpc?a=1'):
            status, raw = post(f'http://127.0.0.1:{self.port}{path}', good)
            self.assertEqual((status, raw), (404, b''), path)
        self.assertEqual(self.control('status', token=PUBLIC), (404, None))
        self.assertEqual(self.control('status', token='')[0], 404)
        self.assertEqual(self.control('nonsense')[0], 404)
        status, reply = self.control('status')
        self.assertEqual(status, 200)
        self.assertTrue(reply['ready'] and reply['worker_alive'])
        self.assertIsNone(reply['seconds_left'])
        self.assertFalse(reply['deadline_set'])
        self.assertNotIn('deadline_epoch', reply)
        self.assertEqual(self.worker.forwards, [])

    def test_control_refused_from_non_loopback_peer(self):
        self.start()
        original = front_mod.is_loopback
        front_mod.is_loopback = lambda host: False
        try:
            self.assertEqual(self.control('status'), (404, None))
        finally:
            front_mod.is_loopback = original
        self.assertFalse(front_mod.is_loopback('192.0.2.123'))
        self.assertTrue(front_mod.is_loopback('127.0.0.1') and front_mod.is_loopback('::ffff:127.0.0.1'))

    def test_control_cli_over_loopback(self):
        self.start()
        env = {'PATH': '/usr/bin:/bin', 'HTTP_PROXY': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9'}
        out = subprocess.run(['python3', '-I', '-B', str(FRONT_PATH), 'control', '--config', str(self.cfg_path),
                              'set_deadline', json.dumps({'remaining_s': 100})],
                             capture_output=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)['status'], 200)
        self.assertIsNotNone(self.front.deadline)

    def test_invalid_requests_not_forwarded(self):
        self.start(request_max_bytes=2000)
        cases = [(b'[1, 2]', 'object'), (b'"x"', 'object'), (b'{"op": "observe"', 'malformed'),
                 (b'{"op": "observe", "request_id": NaN}', 'malformed'),
                 (b'{"op": "observe", "request_id": "r", "x": Infinity}', 'malformed'),
                 (json.dumps({'op': 'observe'}).encode(), 'request_id'),
                 (json.dumps({'op': 'observe', 'request_id': 5}).encode(), 'request_id'),
                 (json.dumps({'op': 'observe', 'request_id': ''}).encode(), 'request_id'),
                 (json.dumps({'op': 'observe', 'request_id': 'r' * 129}).encode(), 'request_id'),
                 (json.dumps({'request_id': 'r1'}).encode(), 'op'),
                 (json.dumps({'op': ['observe'], 'request_id': 'r1'}).encode(), 'op'),
                 (json.dumps({'op': 'observe', 'request_id': 'r1', 'x': 'é' * 600}, ensure_ascii=False).encode(),
                  'too large'),
                 (b'\xff\xfe', 'malformed'), (b'[' * 1990, 'malformed')]
        for body, word in cases:
            status, reply = self.rpc(body)
            self.assertEqual(status, 200, body[:40])
            self.assertEqual(reply['ok'], False)
            self.assertEqual(reply['error'], 'invalid_request')
            self.assertIn(word, reply['detail'], body[:40])
        self.assertEqual(post(self.url, b'x' * 2001)[0], 413)
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        connection.putrequest('POST', f'/{PUBLIC}/rpc')
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 411)
        connection.close()
        time.sleep(.1)
        self.assertEqual(self.worker.forwards, [])
        self.assertFalse((self.work / 'request.json').exists())

    def test_deadline_clamp_and_moves(self):
        self.start()
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'a'})[1]['remaining_s'], 1000)
        status, reply = self.control('set_deadline', {'remaining_s': 50})
        self.assertEqual(status, 200)
        self.assertTrue(49 < reply['seconds_left'] <= 50)
        self.assertLessEqual(self.rpc({'op': 'get_time', 'request_id': 'b'})[1]['remaining_s'], 50)
        self.assertEqual(self.control('set_deadline', {'remaining_s': 500})[0], 409)
        self.assertEqual(self.control('set_deadline', {'remaining_s': 'soon'})[0], 400)
        self.assertEqual(self.control('set_deadline', {'remaining_s': -1})[0], 400)
        self.assertEqual(self.control('set_deadline', {'deadline_epoch': time.time() + 1})[0], 400)
        status, reply = self.control('status')
        self.assertTrue(reply['deadline_set'] and 0 < reply['seconds_left'] <= 50)
        self.assertEqual(self.control('set_deadline', {'remaining_s': 0.3})[0], 200)
        time.sleep(.4)
        status, reply = self.rpc({'op': 'get_time', 'request_id': 'c'})
        self.assertEqual(reply, {'ok': False, 'error': 'deadline_passed', 'remaining_s': 0})
        self.assertEqual(len(self.worker.forwards), 2)
        entry = self.log()[1]
        self.assertEqual((entry['remaining_s_before'], entry['outcome']), (1000, 'forwarded'))
        self.assertLessEqual(entry['remaining_s_after'], 50)
        self.assertLessEqual(entry['remaining_s_after'], entry['seconds_left'])
        self.assertIsNone(self.log()[0]['seconds_left'])

    def test_deadline_ignores_wall_clock(self):
        self.start()
        self.assertEqual(self.control('set_deadline', {'remaining_s': 30})[0], 200)
        original = front_mod.time.time
        front_mod.time.time = lambda: original() + 3600      # a node clock far ahead
        try:
            self.assertGreater(self.rpc({'op': 'get_time', 'request_id': 'w'})[1]['remaining_s'], 25)
        finally:
            front_mod.time.time = original

    def test_silent_worker_returns_at_deadline(self):
        self.start(worker=lambda w: FakeWorker(w, silent=True))
        self.front.deadline = time.monotonic() + 1.0
        began = time.monotonic()
        status, reply = self.rpc({'op': 'observe', 'request_id': 'r1'})
        self.assertEqual(reply['error'], 'deadline_passed')
        self.assertLess(time.monotonic() - began, 2.5)
        self.assertGreaterEqual(time.monotonic() - began, 0.9)

    def test_stale_response_with_same_id_is_not_taken(self):
        self.start(worker=lambda w: FakeWorker(w, silent=True), check_digest=False)
        request = {'op': 'observe', 'request_id': 'r1'}
        (self.work / 'response.json').write_text(json.dumps(dict(request_id='r1', request_digest='x', reply={'ok': 1})))
        self.front.deadline = time.monotonic() + 0.5
        self.assertEqual(self.rpc(request)[1]['error'], 'deadline_passed')

    def test_digest_check(self):
        self.start(worker=lambda w: FakeWorker(w, bad_digest=True), check_digest=False)
        self.assertTrue(self.rpc({'op': 'observe', 'request_id': 'r1'})[1]['ok'])
        self.stop()
        self.start(worker=lambda w: FakeWorker(w, bad_digest=True))
        self.front.deadline = time.monotonic() + 0.5
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r1'})[1]['error'], 'deadline_passed')

    def test_worker_gone_and_closed(self):
        self.start(pid_alive=False)
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r1'})[1], {'ok': False, 'error': 'target_closed'})
        self.assertEqual(self.worker.forwards, [])
        self.stop()
        self.start()
        self.assertTrue(self.rpc({'op': 'finish', 'request_id': 'f'})[1]['ok'])
        (self.work / 'target_closed.json').write_text('{"closed": true}')
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r2'})[1]['error'], 'target_closed')
        self.assertTrue(self.rpc({'op': 'finish', 'request_id': 'f'})[1]['ok'])  # replay of the last answer
        self.assertEqual(self.control('close'), (200, {'ok': True, 'closed': True}))
        self.assertEqual(self.rpc({'op': 'finish', 'request_id': 'f'})[1]['error'], 'target_closed')
        self.assertEqual(self.control('status')[1]['counters']['target_closed'], 2)

    def test_worker_dies_while_waiting(self):
        self.start(worker=lambda w: FakeWorker(w, silent=True))
        pid_file = Path(self.front.cfg['worker_pid_file'])
        threading.Timer(.3, pid_file.unlink).start()
        began = time.monotonic()
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r1'})[1]['error'], 'target_closed')
        self.assertLess(time.monotonic() - began, 2)

    def test_infrastructure_failure(self):
        self.start(worker=lambda w: FakeWorker(w, silent=True))
        threading.Timer(.3, lambda: (self.work / 'infrastructure_failure.json').write_text('{}')).start()
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r1'})[1],
                         {'ok': False, 'error': 'infrastructure_failure'})
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r2'})[1]['error'], 'infrastructure_failure')
        self.assertEqual(len(self.worker.forwards), 1)

    def test_concurrent_clients_serialised_and_stalled_client(self):
        self.start(worker=lambda w: FakeWorker(w, delay=.3), read_timeout_s=5)
        stalled = socket.create_connection(('127.0.0.1', self.port))
        stalled.sendall(b'POST /' + PUBLIC.encode() + b'/rpc HTTP/1.1\r\nContent-Length: 50\r\n\r\n{"op"')
        results = {}

        def call(rid):
            results[rid] = self.rpc({'op': 'observe', 'request_id': rid})[1]
        began = time.monotonic()
        threads = [threading.Thread(target=call, args=(rid,)) for rid in ('a', 'b')]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        elapsed = time.monotonic() - began
        stalled.close()
        self.assertGreaterEqual(elapsed, 0.55)
        self.assertLess(elapsed, 3)
        self.assertEqual(len(self.worker.forwards), 2)
        ticks = sorted(r['observation']['tick'] for r in results.values())
        self.assertEqual(ticks, [1, 2])
        for rid in ('a', 'b'):
            self.assertTrue(results[rid]['ok'])

    def test_log_has_no_bodies(self):
        self.start()
        self.rpc({'op': 'observe', 'request_id': 'r1', 'secret_marker': 'MARKER-XYZ'})
        self.rpc(b'[1]')
        text = Path(self.front.log_path).read_text()
        self.assertNotIn('MARKER-XYZ', text)
        self.assertNotIn(PNG, text)
        self.assertNotIn(PUBLIC, text)
        entries = self.log()
        self.assertEqual([e['outcome'] for e in entries], ['forwarded', 'invalid_request'])
        self.assertEqual(set(entries[0]), {'time', 'request_id', 'op', 'request_bytes', 'request_sha256', 'outcome',
                                           'response_bytes', 'wait_s', 'remaining_s_before', 'remaining_s_after',
                                           'seconds_left', 'reply_ok', 'reply_error'})
        self.assertEqual((entries[0]['reply_ok'], entries[0]['reply_error']), (True, None))
        self.assertNotIn('reply_ok', entries[1])

    def test_log_reply_ok_and_error(self):
        # a request the target itself refused is visible in the log (no bodies)
        long_error = 'e' * 100
        self.start(worker=lambda work: FakeWorker(work, refuse={'reset': 'reset_disabled', 'odd': long_error}))
        self.rpc({'op': 'reset', 'request_id': 'r1'})
        self.rpc({'op': 'reset', 'request_id': 'r1'})
        self.rpc({'op': 'odd', 'request_id': 'r2'})
        self.rpc({'op': 'observe', 'request_id': 'r3'})
        rows = [(e['outcome'], e['reply_ok'], e['reply_error']) for e in self.log()]
        self.assertEqual(rows, [('forwarded', False, 'reset_disabled'), ('replayed', False, 'reset_disabled'),
                                ('forwarded', False, 'e' * 64), ('forwarded', True, None)])


CLIENT_SCRIPT = r'''
import importlib.util, inspect, json, os, sys
pkg, module, original, extra, port_closed = sys.argv[1:6]
sys.path.insert(0, pkg)
fc = __import__('caesrbench.tasks.%s.file_client' % module, fromlist=['FileClient'])
assert fc.__file__.startswith(pkg), fc.__file__
spec = importlib.util.spec_from_file_location('caesrbench.tasks.%s._original_file_client' % module, original)
orig = importlib.util.module_from_spec(spec); spec.loader.exec_module(orig)
names = lambda cls: sorted(n for n in vars(cls) if not n.startswith('_'))
out = dict(methods=names(fc.FileClient), original_methods=names(orig.FileClient),
           signature=str(inspect.signature(fc.FileClient.__init__)),
           original_signature=str(inspect.signature(orig.FileClient.__init__)))
client = fc.FileClient('/nonexistent-dir', timeout=20)
first = client.observe()
out['rgb_shape'] = list(first['observation']['cameras']['overview']['rgb'].shape)
out['episode_tick'] = [client.episode, client.tick]
out['step_keys'] = client.step([0.0, 0.0])['echo_keys']
out['time'] = client.get_time()['remaining_s']
for name in extra.split(','):
    if name:
        out[name] = client.call(name)['op']
try:
    client.call('observe', blob='x' * 1_000_001)
except ValueError as exc:
    out['too_large'] = str(exc)
os.environ['CAESRBENCH_SIM_ENDPOINT'] = port_closed
try:
    fc.FileClient(timeout=1).observe()
except TimeoutError as exc:
    out['timeout'] = str(exc)
print(json.dumps(out))
'''


@unittest.skipUnless(RELEASES.is_dir(), 'C4 releases absent')
class TestNetworkFileClient(FrontCase):
    def run_client(self, task):
        rel = RELEASES / task
        python = rel / 'runtime/python/bin/python3.12'
        if not python.is_file():
            self.skipTest(f'{task} release interpreter absent')
        module = MODULES[task]
        source = rel / f'artifacts/c4/current/{task}/public/src/caesrbench/tasks/{module}'
        override = OVERRIDES / task / f'src/caesrbench/tasks/{module}/file_client.py'
        self.start(check_digest=task != 'D11.2', task_id=task)
        root = Path(self.tmp.name)
        pkg = root / 'pkg'
        (pkg / 'caesrbench/tasks').mkdir(parents=True)
        (pkg / 'caesrbench/__init__.py').write_text('')
        (pkg / 'caesrbench/tasks/__init__.py').write_text('')
        shutil.copytree(source, pkg / 'caesrbench/tasks' / module,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copyfile(override, pkg / 'caesrbench/tasks' / module / 'file_client.py')
        (root / 'endpoint.json').write_text(json.dumps({'url': self.url}))
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            closed_port = probe.getsockname()[1]
        (root / 'closed.json').write_text(json.dumps({'url': f'http://127.0.0.1:{closed_port}/{PUBLIC}/rpc'}))
        env = {'CAESRBENCH_SIM_ENDPOINT': str(root / 'endpoint.json'), 'HTTP_PROXY': 'http://127.0.0.1:9',
               'http_proxy': 'http://127.0.0.1:9', 'NO_PROXY': '', 'TMPDIR': str(root)}
        extra = 'time_left,end_episode' if task in ('D11.2', 'D11.3') else ''
        out = subprocess.run([str(python), '-I', '-B', '-c', CLIENT_SCRIPT, str(pkg), module,
                              str(source / 'file_client.py'), extra, str(root / 'closed.json')],
                             capture_output=True, env=env, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr.decode()[-2000:])
        result = json.loads(out.stdout)
        self.assertEqual(result['methods'], result['original_methods'])
        self.assertEqual(result['signature'], result['original_signature'])
        self.assertEqual(result['rgb_shape'], [2, 2, 3])
        self.assertEqual(result['episode_tick'], [0, 1])
        self.assertEqual(result['step_keys'], ['action', 'episode', 'expected_tick', 'op', 'request_id'])
        self.assertEqual(result['time'], 1000)
        for name in filter(None, extra.split(',')):
            self.assertEqual(result[name], name)
        self.assertEqual(result['too_large'], 'Request too large')
        self.assertEqual(result['timeout'],
                         'Target response deadline; retry the same request_id, never a new action id')
        self.assertEqual({e['outcome'] for e in self.log()}, {'forwarded'})
        return result


for _task in MODULES:
    setattr(TestNetworkFileClient, 'test_' + _task.replace('.', '_'),
            lambda self, task=_task: self.run_client(task))


# Unit tests never reach the cluster: while this module's tests run,
# the first kubectl on PATH is a script that only fails, for this process and every child.
_NO_CLUSTER = {}


def _no_cluster_on():
    import os as _os, tempfile as _tempfile
    from pathlib import Path as _Path
    d = _Path(_tempfile.mkdtemp(prefix='c4-no-cluster-'))
    (d / 'kubectl').write_text('#!/bin/sh\necho "unit tests never reach the cluster" >&2\nexit 97\n')
    (d / 'kubectl').chmod(0o755)
    _NO_CLUSTER.update(dir=d, path=_os.environ.get('PATH', ''))
    _os.environ['PATH'] = f'{d}{_os.pathsep}{_NO_CLUSTER["path"]}'


def _no_cluster_off():
    import os as _os, shutil as _shutil
    if _NO_CLUSTER:
        _os.environ['PATH'] = _NO_CLUSTER['path']
        _shutil.rmtree(_NO_CLUSTER['dir'], ignore_errors=True)
        _NO_CLUSTER.clear()


def setUpModule():
    _no_cluster_on()


def tearDownModule():
    _no_cluster_off()


if __name__ == '__main__':
    unittest.main()
