"""D12.1-D12.5 development phase on the agent-in-Pod harness. Model-free, no cluster.

Loopback only. A fake worker script plays ``target_worker.py`` (same mailbox, packet format,
``request_digest`` rule, ledgers, ``target_ready``/``target_closed``); the session front
:mod:`c4_target_session` spawns it as it spawns the real one. Release-dependent tests (parameter
check equality, ``FileClient`` overrides, ``submission_runner``, ``public-check``, ``validate``,
specs) need the published C4 releases and are skipped without them. Release code runs only
through ``c4_host``/``c4_entry.py`` or under the release interpreter with ``-I -B`` on copies of
the public package. ``CAESRBENCH_C4_ENTRY`` (tests only) points :mod:`c4_host` at another
``c4_entry.py``. unittest (this host has no pytest); runs under pytest too.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import json
import os
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_host, c4_release  # noqa: E402

if os.environ.get('CAESRBENCH_C4_ENTRY'):
    c4_host.ENTRY = Path(os.environ['CAESRBENCH_C4_ENTRY']).resolve()

REPO = Path(__file__).resolve().parents[2]
TASKS_DIR = REPO / 'src/caesrbench/agentpod/tasks'
SESSION_PATH = TASKS_DIR / 'c4_target_session.py'
FRONT_PATH = TASKS_DIR / 'c4_target_front.py'
OVERRIDES = TASKS_DIR / 'overrides'
TASKS = ('D12.1', 'D12.2', 'D12.3', 'D12.4', 'D12.5')
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
PUBLIC = 'p' * 40
CONTROL = 'c' * 40
MIB = 1024 ** 2

_spec = importlib.util.spec_from_file_location('c4_target_session_under_test', SESSION_PATH)
sess_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sess_mod)


def tiny_png():
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = b''.join(b'\x00' + bytes([255, 0, 0] * 2) for _ in range(2))
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 2, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
    return base64.b64encode(png).decode('ascii')


PNG = tiny_png()

FAKE_WORKER = r'''
import argparse, hashlib, json, os, sys, time
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--seconds', type=float, required=True)
p.add_argument('--task', required=True)
p.add_argument('--mode', default='normal')
p.add_argument('--delay', type=float, default=0.0)
a = p.parse_args()
root = Path.cwd()
start = time.monotonic()
deadline = start + a.seconds
params = json.loads((root / 'private_target.json').read_bytes())
NOTES = root.parent / 'fake_worker.jsonl'
PNG = %(png)r


def note(**kw):
    with open(NOTES, 'a') as f:
        f.write(json.dumps(kw) + '\n')


def atomic(name, value):
    t = root / (name.rsplit('.', 1)[0] + '.tmp')
    t.write_text(json.dumps(value))
    t.replace(root / name)


note(event='start', seconds=a.seconds, parameters=params, cwd=str(root))
if params.get('mode') == 'no_ready':
    sys.exit(3)
actions = resets = 0
accounting = a.task in ('D12.3', 'D12.5')


def ledger():
    d = dict(actions=actions, resets=resets)
    if accounting:
        d.update(remaining_s=max(0.0, deadline - time.monotonic()), failed=False,
                 deadline_expired=time.monotonic() >= deadline, original_deadline=deadline, model_calls=0)
    if a.task == 'D12.2':
        d['cost'] = actions + resets
    if a.mode == 'extra':
        d.update(score=97.5, judgment={'score': 97.5}, truth={'secret': 'TRUTH-MARKER'}, parameters=params)
    atomic('private_accounting.json' if accounting else 'private_cost.json', d)


ledger()
atomic('private_timings.json', dict(cold_start_s=0.01, requests=[], model_calls=0))
time.sleep(0.05)
atomic('target_ready.json', dict(ready=True, mode='rgb_only'))
last, final = None, False
while time.monotonic() < deadline and not final:
    try:
        raw = (root / 'request.json').read_bytes()
    except FileNotFoundError:
        time.sleep(.01)
        continue
    digest = hashlib.sha256(raw).hexdigest()
    if digest == last:
        time.sleep(.01)
        continue
    last = digest
    try:
        request = json.loads(raw)
        if not isinstance(request, dict):
            continue
        request_digest = hashlib.sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode()).hexdigest()
    except ValueError:
        continue
    op = request.get('op')
    note(event='request', op=op, request_id=request.get('request_id'))
    if params.get('crash'):
        atomic('infrastructure_failure.json', dict(reason='simulator_or_observation_failure'))
        sys.exit(1)
    if a.delay:
        time.sleep(a.delay)
    if op == 'reset':
        reply = dict(ok=False, error='reset_disabled')
    elif op == 'finish':
        final = True
        reply = dict(ok=True, finished=True)
    else:
        if op == 'step':
            actions += 1
        elif op == 'execute':
            actions += len(request.get('actions') or [])
        reply = dict(ok=True, op=op, echo_keys=sorted(request), episode=0,
                     observation=dict(tick=actions, time_s=actions * .04,
                                      cameras=dict(ego=dict(rgb=dict(encoding='png/base64', data=PNG), tick=actions))))
    reply.update(remaining_s=max(0, int(deadline - time.monotonic())), total_actions=actions, resets=resets)
    if a.task == 'D12.2':
        reply['cost'] = actions + resets
    ledger()
    packet = json.dumps(dict(request_id=request.get('request_id'), request_digest=request_digest, reply=reply))
    (root / 'response.tmp').write_text(packet)
    (root / 'response.tmp').replace(root / 'response.json')
atomic('target_closed.json', dict(closed=True))
note(event='closed')
''' % dict(png=PNG)

FAKE_PARAMS = r'''
import json, sys
p = json.loads(sys.stdin.read())['parameters']
if p is None:
    p = {'a': 1.0, 'b': 2.0, 'c': 3.0}
if 'bad' in p:
    out = dict(ok=False, reason='Parameter outside public range: bad')
else:
    out = dict(ok=True, parameters=p)
print('WB_PARAMS=' + json.dumps(out))
'''


def post(url, body, headers=None, timeout=60):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=body, method='POST', headers=headers or {})
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class FrontCase(unittest.TestCase):
    """A session front on loopback with the fake worker (and, by default, the fake parameter check)."""

    def start(self, task='D12.1', mode='normal', delay=0.0, param_argv=None, **cfg):
        self.tmp = tempfile.TemporaryDirectory(prefix='c4d12front-')
        self.root = Path(self.tmp.name)
        self.work = self.root / 'work'
        self.work.mkdir()
        (self.root / 'fake_worker.py').write_text(FAKE_WORKER)
        (self.root / 'fake_params.py').write_text(FAKE_PARAMS)
        config = dict(task_id=task, host='127.0.0.1', port=0, public_token=PUBLIC, control_token=CONTROL,
                      work_dir=str(self.work), log_dir=str(self.root / 'front'), poll_s=0.01, stop_grace_s=2.0,
                      worker_argv=[sys.executable, '-I', '-B', str(self.root / 'fake_worker.py'), '--task', task,
                                   '--mode', mode, '--delay', str(delay)],
                      param_argv=param_argv or [sys.executable, '-I', '-B', str(self.root / 'fake_params.py')])
        config.update(cfg)
        os.makedirs(config['log_dir'], exist_ok=True)
        cfg_path = self.root / 'front.json'
        cfg_path.write_text(json.dumps(config))
        self.front = sess_mod.SessionFront(sess_mod.load_config(cfg_path))
        self.server = sess_mod.make_server(self.front)
        self.port = self.server.server_address[1]
        config['port'] = self.port
        cfg_path.write_text(json.dumps(config))
        self.cfg_path = cfg_path
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs=dict(poll_interval=.05), daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.port}/{PUBLIC}'
        self.url = self.base + '/rpc'
        self._stopped = False
        self.addCleanup(self.stop)

    def stop(self):
        if getattr(self, '_stopped', True):
            return
        self._stopped = True
        try:
            self.control('close')
        finally:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(5)
            self.tmp.cleanup()

    def rpc(self, request, **kw):
        body = request if isinstance(request, bytes) else json.dumps(request).encode()
        status, raw = post(self.url, body, **kw)
        return status, (json.loads(raw) if raw else None)

    def session(self, op, body=None, token=PUBLIC):
        status, raw = post(f'http://127.0.0.1:{self.port}/{token}/session/{op}',
                           b'' if body is None else json.dumps(body).encode())
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def control(self, op, args=None, token=CONTROL):
        status, raw = post(f'http://127.0.0.1:{self.port}/control/{op}', json.dumps(args or {}).encode(),
                           {'X-WB-Control': token})
        return status, (json.loads(raw) if raw else None)

    def deadline(self, seconds=600):
        self.assertEqual(self.control('set_deadline', {'remaining_s': seconds})[0], 200)

    def log(self):
        return [json.loads(line) for line in Path(self.front.log_path).read_text().splitlines()]

    def notes(self):
        path = self.root / 'fake_worker.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class TestSessionFront(FrontCase):
    def test_open_status_close_flow(self):
        self.start()
        self.deadline()
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'x'})[1], {'ok': False, 'error': 'no_session'})
        st = self.session('status')
        self.assertEqual((st['ok'], st['state'], st['session'], st['sessions_used']), (True, 'idle', None, 0))
        opened = self.session('open', {'parameters': None, 'seconds': 30})
        self.assertEqual(opened, {'ok': True, 'session': 1, 'seconds': 30, 'parameters': {'a': 1.0, 'b': 2.0, 'c': 3.0}})
        self.assertEqual(json.loads((self.root / 'fake_worker.jsonl').read_text().splitlines()[0])['seconds'], 30.0)
        again = self.session('open', {'seconds': 10})
        self.assertEqual((again['ok'], again['error']), (False, 'session_open'))
        st = self.session('status')
        self.assertEqual((st['state'], st['session'], st['seconds']), ('open', 1, 30))
        self.assertLessEqual(st['seconds_left'], 30)
        status, reply = self.rpc({'op': 'observe', 'request_id': 'r1'})
        self.assertTrue(reply['ok'])
        self.assertLessEqual(reply['remaining_s'], 30)
        self.assertTrue(self.rpc({'op': 'execute', 'request_id': 'r2', 'actions': [[0, 0]] * 3})[1]['ok'])
        self.assertEqual(self.rpc({'op': 'reset', 'request_id': 'r3'})[1]['error'], 'reset_disabled')
        fb = self.session('close')
        self.assertEqual(set(fb), {'ok', 'session', 'state', 'ended_by', 'actions', 'resets', 'wall_seconds', 'seconds'})
        self.assertEqual((fb['ok'], fb['session'], fb['state'], fb['ended_by'], fb['actions'], fb['resets'], fb['seconds']),
                         (True, 1, 'closed', 'closed_by_agent', 3, 0, 30))
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'y'})[1]['error'], 'no_session')
        self.assertEqual(self.session('close'), {'ok': False, 'error': 'no_session'})
        d = self.work / 'sessions' / '1'
        names = sorted(p.name for p in d.iterdir())
        for n in ('feedback.json', 'session.json', 'private_target.json', 'private_cost.json', 'target_ready.json',
                  'private_timings.json', 'worker.log.tail'):
            self.assertIn(n, names)
        self.assertEqual(json.loads((d / 'private_target.json').read_text()), {'a': 1.0, 'b': 2.0, 'c': 3.0})
        self.assertEqual(stat.S_IMODE((d / 'private_target.json').stat().st_mode), 0o600)
        self.assertEqual(json.loads((d / 'feedback.json').read_text()), fb)
        left = sorted(p.name for p in self.work.iterdir())
        self.assertEqual(left, ['sessions'])           # mailbox clean
        st = self.session('status')
        self.assertEqual((st['state'], st['last']), ('idle', fb))
        self.assertFalse(self.front.worker_alive())

    def test_one_session_at_a_time_and_max_sessions(self):
        self.start(max_sessions=2)
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 20})['ok'])
        self.assertEqual(self.session('open', {'seconds': 20})['error'], 'session_open')
        self.assertTrue(self.session('close')['ok'])
        self.assertTrue(self.session('open', {'seconds': 20})['ok'])
        self.assertEqual(self.session('close')['session'], 2)
        r = self.session('open', {'seconds': 20})
        self.assertEqual((r['ok'], r['error']), (False, 'max_sessions'))
        self.assertEqual(self.control('status')[1]['sessions'], 2)

    def test_seconds_bounds_and_deadline_clamp(self):
        self.start()
        self.assertEqual(self.session('open', {})['error'], 'deadline_not_set')
        self.deadline(600)
        for bad in (0, 1201, -5, '5', True, 2.5, [5]):
            r = self.session('open', {'seconds': bad})
            self.assertEqual((r['ok'], r['error']), (False, 'invalid_seconds'), bad)
        for bad in ({'parameters': [1, 2]}, {'parameters': 'x'}, {'nonsense': 1}):
            r = self.session('open', bad)
            self.assertFalse(r['ok'], bad)
        self.assertEqual(self.session('open', {'parameters': {'bad': 1}})['detail'],
                         'Parameter outside public range: bad')
        r = self.session('open', {'parameters': {'bad': 1}})
        self.assertEqual(r['error'], 'invalid_parameters')
        self.assertEqual(self.notes(), [])             # nothing started for refused opens
        self.control('set_deadline', {'remaining_s': 4.5})
        r = self.session('open', {})                   # default 1200, clamped to the development time left
        self.assertTrue(r['ok'])
        self.assertEqual(r['seconds'], 4)
        status, reply = self.rpc({'op': 'get_time', 'request_id': 'g'})
        self.assertLessEqual(reply['remaining_s'], 4)
        self.session('close')
        self.control('set_deadline', {'remaining_s': 0.5})
        self.assertEqual(self.session('open', {})['error'], 'deadline_passed')

    def test_feedback_allowlist_hides_planted_ledger_keys(self):
        for task in ('D12.2', 'D12.3'):
            with self.subTest(task=task):
                self.start(task=task, mode='extra')
                self.deadline()
                self.assertTrue(self.session('open', {'seconds': 30})['ok'])
                self.rpc({'op': 'step', 'request_id': 's1', 'action': [0], 'episode': 0, 'expected_tick': 0})
                status, raw = post(self.base + '/session/close', b'{}')
                text = raw.decode()
                fb = json.loads(raw)
                for word in ('score', 'judgment', 'TRUTH-MARKER', 'truth', 'remaining_s', 'original_deadline'):
                    self.assertNotIn(word, text)
                want = {'ok', 'session', 'state', 'ended_by', 'actions', 'resets', 'wall_seconds', 'seconds'}
                if task == 'D12.2':
                    want.add('cost')
                    self.assertEqual(fb['cost'], 1)
                self.assertEqual(set(fb), want)
                self.assertEqual(fb['actions'], 1)
                self.assertNotIn('score', json.dumps(self.session('status')))
                ledger = 'private_cost.json' if task == 'D12.2' else 'private_accounting.json'
                self.assertIn('score', (self.work / 'sessions/1' / ledger).read_text())   # kept target-side only
                self.stop()

    def test_sessions_do_not_share_caches_or_ledgers(self):
        self.start()
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 30})['ok'])
        req = {'op': 'execute', 'request_id': 'same', 'actions': [[0, 0]] * 2, 'episode': 0, 'expected_tick': 0}
        first = self.rpc(req)[1]
        self.assertEqual(self.rpc(req)[1], first)       # replay within the session
        self.assertEqual(self.session('close')['actions'], 2)
        self.assertTrue(self.session('open', {'parameters': {'a': 2.0, 'b': 2.0, 'c': 2.0}, 'seconds': 30})['ok'])
        second = self.rpc(req)[1]
        self.assertEqual(second['total_actions'], 2)    # forwarded to the new worker, not replayed
        fb = self.session('close')
        self.assertEqual((fb['session'], fb['actions']), (2, 2))
        outcomes = [r['outcome'] for r in self.log() if r.get('kind') != 'session']
        self.assertEqual(outcomes, ['forwarded', 'replayed', 'forwarded'])
        self.assertEqual([n['event'] for n in self.notes()].count('start'), 2)
        self.assertEqual(json.loads((self.work / 'sessions/2/private_target.json').read_text()),
                         {'a': 2.0, 'b': 2.0, 'c': 2.0})

    def test_deadline_and_finish_end_session(self):
        self.start()
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 2})['ok'])
        time.sleep(2.3)
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'late'})[1]['error'], 'deadline_passed')
        fb = self.session('status')
        self.assertEqual((fb['state'], fb['ended_by'], fb['session']), ('closed', 'deadline', 1))
        self.assertEqual(self.session('status')['state'], 'idle')
        self.assertTrue(self.session('open', {'seconds': 30})['ok'])
        self.assertTrue(self.rpc({'op': 'finish', 'request_id': 'f'})[1]['finished'])
        time.sleep(0.3)
        fb = self.session('close')
        self.assertEqual((fb['state'], fb['ended_by'], fb['session']), ('closed', 'finish', 2))
        self.assertLess(fb['wall_seconds'], 5)

    def test_development_deadline_ends_open_session(self):
        self.start()
        self.deadline(600)
        self.assertTrue(self.session('open', {'seconds': 600})['ok'])
        self.control('set_deadline', {'remaining_s': 0.5})
        time.sleep(0.7)
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'd'})[1]['error'], 'deadline_passed')
        fb = self.session('status')
        self.assertEqual((fb['state'], fb['ended_by']), ('closed', 'deadline'))
        self.assertFalse(self.front.worker_alive())

    def test_target_failure_does_not_block_next_session(self):
        self.start()
        self.deadline()
        r = self.session('open', {'parameters': {'mode': 'no_ready'}, 'seconds': 20})
        self.assertEqual((r['ok'], r['error'], r['ended_by']), (False, 'target_failure', 'target_failure'))
        self.assertTrue(self.session('open', {'parameters': {'crash': 1}, 'seconds': 20})['ok'])
        reply = self.rpc({'op': 'observe', 'request_id': 'o'})[1]
        self.assertIn(reply['error'], ('infrastructure_failure', 'target_closed'))
        fb = self.session('close')
        self.assertEqual((fb['session'], fb['ended_by']), (2, 'target_failure'))
        self.assertTrue((self.work / 'sessions/2/infrastructure_failure.json').exists())
        self.assertTrue(self.session('open', {'seconds': 20})['ok'])
        self.assertTrue(self.rpc({'op': 'observe', 'request_id': 'o'})[1]['ok'])
        self.assertEqual(self.session('close')['ended_by'], 'closed_by_agent')

    def test_d124_close_sends_host_finish_and_d123_drains(self):
        self.start(task='D12.4')
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 30})['ok'])
        self.rpc({'op': 'observe', 'request_id': 'o'})
        fb = self.session('close')
        self.assertEqual(fb['ended_by'], 'closed_by_agent')
        self.assertEqual([n.get('op') for n in self.notes() if n['event'] == 'request'], ['observe', 'finish'])
        detail = json.loads((self.work / 'sessions/1/session.json').read_text())['detail']
        self.assertTrue(detail['host_finish']['accepted'])
        self.assertTrue((self.work / 'sessions/1/target_closed.json').exists())
        self.stop()
        # D12.3: close while a request is in flight waits for it (drain 'stop'); D12.1 does not
        for task, drained in (('D12.3', True), ('D12.1', False)):
            with self.subTest(task=task):
                self.start(task=task, delay=1.0)
                self.deadline()
                self.assertTrue(self.session('open', {'seconds': 30})['ok'])
                result = {}
                t = threading.Thread(target=lambda: result.update(r=self.rpc(
                    {'op': 'step', 'request_id': 's', 'action': [0], 'episode': 0, 'expected_tick': 0})[1]))
                t.start()
                time.sleep(0.3)
                fb = self.session('close')
                t.join(10)
                self.assertEqual(fb['actions'], 1 if drained else 0)
                self.assertEqual(bool(result['r'].get('ok')), drained)
                self.stop()

    def test_control_close_ends_session_and_refuses_new(self):
        self.start()
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 30})['ok'])
        status, reply = self.control('close')
        self.assertEqual(status, 200)
        self.assertEqual(reply['finalized']['ended_by'], 'closed_by_harness')
        self.assertEqual(self.session('open', {})['error'], 'target_closed')
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'z'})[1]['error'], 'target_closed')
        st = self.control('status')[1]
        self.assertEqual((st['closed'], st['sessions'], st['ended_by']), (True, 1, ['closed_by_harness']))

    def test_d124_control_close_open_session_is_closed_by_harness(self):
        # the host ``finish`` reaches the worker before ``closed`` is set
        self.start(task='D12.4')
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 30})['ok'])
        self.assertTrue(self.rpc({'op': 'observe', 'request_id': 'o'})[1]['ok'])
        self.assertTrue(self.rpc({'op': 'execute', 'request_id': 'e', 'actions': [[0, 0]] * 2})[1]['ok'])
        status, reply = self.control('close')
        self.assertEqual(status, 200)
        fb = reply['finalized']
        self.assertEqual((fb['session'], fb['ended_by'], fb['actions']), (1, 'closed_by_harness', 2))
        self.assertEqual([n.get('op') for n in self.notes() if n['event'] == 'request'],
                         ['observe', 'execute', 'finish'])
        record = json.loads((self.work / 'sessions/1/session.json').read_text())
        self.assertEqual(record['ended_by'], 'closed_by_harness')
        self.assertIsInstance(record['ledger'], dict)
        self.assertTrue(record['detail']['host_finish']['accepted'])
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'z'})[1]['error'], 'target_closed')
        self.assertEqual(self.session('open', {})['error'], 'target_closed')
        self.assertEqual(self.control('status')[1]['ended_by'], ['closed_by_harness'])

    def test_tokens_paths_and_control(self):
        self.start()
        for path in (f'/{"x" * 40}/session/open', f'/{CONTROL}/session/status', f'/{PUBLIC}/session/nope',
                     f'/{PUBLIC}/session/', '/session/open', f'/{PUBLIC}/session/open/x'):
            self.assertEqual(post(f'http://127.0.0.1:{self.port}{path}', b'{}'), (404, b''), path)
        self.assertEqual(self.control('status', token=PUBLIC), (404, None))
        original = sess_mod.base.is_loopback
        sess_mod.base.is_loopback = lambda host: False
        try:
            self.assertEqual(self.control('status'), (404, None))
        finally:
            sess_mod.base.is_loopback = original
        status, raw = post(self.base + '/session/open', b'{"seconds": NaN}')
        self.assertEqual(json.loads(raw)['error'], 'invalid_request')
        st = self.control('status')[1]
        self.assertEqual((st['state'], st['deadline_set'], st['ready']), ('idle', False, True))
        env = {'PATH': '/usr/bin:/bin', 'HTTP_PROXY': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9'}
        out = subprocess.run([sys.executable, '-I', '-B', str(SESSION_PATH), 'control', '--config', str(self.cfg_path),
                              '--timeout', '20', 'set_deadline', json.dumps({'remaining_s': 100})],
                             capture_output=True, env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)['status'], 200)
        self.assertEqual(self.control('set_deadline', {'remaining_s': 500})[0], 409)

    def test_log_rows_have_no_bodies(self):
        self.start()
        self.deadline()
        self.session('open', {'parameters': {'a': 0.5, 'b': 1.5, 'c': 2.5}, 'seconds': 30})
        self.rpc({'op': 'observe', 'request_id': 'r1', 'secret_marker': 'MARKER-XYZ'})
        self.session('status')
        self.session('close')
        text = Path(self.front.log_path).read_text()
        self.assertNotIn('MARKER-XYZ', text)
        self.assertNotIn(PNG, text)
        self.assertNotIn(PUBLIC, text)
        rows = self.log()
        rpc = [r for r in rows if r.get('kind') != 'session']
        self.assertEqual([(r['op'], r['outcome'], r['session']) for r in rpc], [('observe', 'forwarded', 1)])
        from caesrbench.agentpod.tasks import c4_target_d12
        stats = c4_target_d12.log_stats(rows)
        self.assertEqual(stats['unexpected_keys'], [])
        self.assertEqual(stats['session_ops'], {'session_open:ok': 1, 'session_status:ok': 1, 'session_close:ok': 1})
        opened = [r for r in rows if r.get('op') == 'session_open'][0]
        self.assertEqual(opened['parameters'], {'a': 0.5, 'b': 1.5, 'c': 2.5})


# --------------------------------------------------------------------------- release-dependent
def public_copy(task: str, dest: Path, *, overrides=True) -> Path:
    """Copy of the release public package (src, check_submission.py, field_contract.json) with the
    task's override ``file_client.py`` on top; returns the copy's root."""
    from caesrbench.agentpod.tasks import d12
    src = c4_release.release(task).public
    root = dest / 'public'
    shutil.copytree(src / 'src', root / 'src', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in ('check_submission.py', 'field_contract.json'):
        shutil.copyfile(src / name, root / name)
    if overrides:
        shutil.copyfile(OVERRIDES / task / d12.CLIENT_PATHS[task], root / d12.CLIENT_PATHS[task])
    return root


def release_python(task: str) -> Path:
    return c4_release.release(task).python


def run_release(task, argv, *, env=None, input=None, cwd=None, timeout=300):
    base_env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': tempfile.gettempdir(),
                'LANG': 'C.UTF-8'}
    base_env.update(env or {})
    return subprocess.run([str(release_python(task)), '-I', '-B', *argv], capture_output=True, env=base_env,
                          input=input, cwd=cwd, timeout=timeout)


def heredoc(text: str, tag: str) -> str:
    return text.split(f"<<'{tag}'\n", 1)[1].rsplit(f'\n{tag}\n', 1)[0]


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestParameterCheck(unittest.TestCase):
    """The session front's parameter helper equals the release's validate_parameters."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12p-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def cases(self, original):
        keys = list(original)
        k0 = keys[0]
        out = [None, dict(original), {k: v * 1.02 for k, v in original.items()},
               {k: v * 0.97 for k, v in original.items()}, dict(reversed(list(original.items())))]
        for value in ('1', True, None, float('nan'), float('inf'), 10 ** 400, -1.0, 0, 1e308, [1.0]):
            out.append(dict(original, **{k0: value}))
        out += [{k: original[k] for k in keys[:2]}, dict(original, extra=1.0), {}, [1, 2, 3]]
        big = dict(original)
        big[keys[-1]] = original[keys[-1]] * 50
        out.append(big)
        return out

    def test_helper_equals_release_validate_parameters(self):
        table = {}
        for task in TASKS:
            with self.subTest(task=task):
                rel = c4_release.release(task)
                base = self.tmp / task
                base.mkdir()
                info = c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': task,
                                                           'parameters_list': [None]}, base / 'info', timeout=300)
                original = info['original']
                cases = self.cases(original)
                expected = c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': task,
                                                               'parameters_list': cases},
                                             base / 'expected', timeout=300)['outcomes']
                pub = public_copy(task, base)
                front = base / 'front'
                front.mkdir()
                shutil.copyfile(SESSION_PATH, front / SESSION_PATH.name)
                shutil.copyfile(FRONT_PATH, front / FRONT_PATH.name)
                got = []
                for case in cases:
                    r = run_release(task, [str(front / SESSION_PATH.name), 'params', '--src', str(pub / 'src'),
                                           '--task', task], input=json.dumps({'parameters': case}).encode())
                    self.assertEqual(r.returncode, 0, r.stderr.decode()[-2000:])
                    line = [l for l in r.stdout.decode().splitlines() if l.startswith('WB_PARAMS=')][-1]
                    got.append(json.loads(line[len('WB_PARAMS='):]))
                for case, want, have in zip(cases, expected, got):
                    self.assertNotIn('infrastructure', have, have)
                    self.assertEqual(have['ok'], want['ok'], (case, want, have))
                    if want['ok']:
                        self.assertEqual(have['parameters'], want['parameters'])
                        # c4_host passes JSON with sorted keys; the helper keeps the caller's order
                        self.assertEqual(list(have['parameters']), list(case) if isinstance(case, dict) else
                                         [f['binding']['key'] for f in json.loads((pub / 'field_contract.json').read_text())['fields']])
                    else:
                        self.assertEqual(have['reason'], want['reason'], case)
                self.assertTrue(got[0]['ok'] and got[0]['parameters'] == original)
                # original_parameters order = the contract's field order (out.json sorts keys)
                fields = json.loads((pub / 'field_contract.json').read_text())['fields']
                self.assertEqual(list(got[0]['parameters']), [f['binding']['key'] for f in fields])
                self.assertEqual(info['worker_relative'], __import__(
                    'caesrbench.agentpod.tasks.d12', fromlist=['WORKERS']).WORKERS[task])
                table[task] = [w['ok'] for w in expected]
        print('\nD12 parameter outcomes (release == helper):', json.dumps(table))


CLIENT_SCRIPT = r'''
import importlib.util, inspect, json, os, sys
pkg, module_name, original, extra, closed = sys.argv[1:6]
sys.path.insert(0, pkg)
fc = __import__(module_name, fromlist=['FileClient'])
assert fc.__file__.startswith(pkg), fc.__file__
package = module_name.rsplit('.', 1)[0]
spec = importlib.util.spec_from_file_location(package + '._original_file_client', original)
orig = importlib.util.module_from_spec(spec); spec.loader.exec_module(orig)
names = lambda cls: sorted(n for n in vars(cls) if not n.startswith('_'))
out = dict(methods=names(fc.FileClient), original_methods=names(orig.FileClient),
           signature=str(inspect.signature(fc.FileClient.__init__)),
           original_signature=str(inspect.signature(orig.FileClient.__init__)),
           attributes=sorted(vars(fc.FileClient('/nonexistent'))), original_attributes=sorted(vars(orig.FileClient('/nonexistent'))))
client = fc.FileClient('/nonexistent-dir', timeout=20)
first = client.observe()
out['rgb_shape'] = list(first['observation']['cameras']['ego']['rgb'].shape)
out['step_keys'] = client.step([0.0, 0.0])['echo_keys']
out['episode_tick'] = [client.episode, client.tick]
out['execute_total'] = client.execute([[0.0, 0.0]] * 2)['total_actions']
out['time'] = client.get_time()['remaining_s']
out['reset'] = client.reset().get('error')
if hasattr(client, 'retry_last'):
    out['retry_last'] = client.retry_last().get('error')
for name in extra.split(','):
    if name:
        out[name] = client.call(name)['op']
try:
    client.call('observe', blob='x' * 1_000_001)
except ValueError as exc:
    out['too_large'] = str(exc)
os.environ['CAESRBENCH_SIM_ENDPOINT'] = closed
try:
    fc.FileClient(timeout=1).observe()
except TimeoutError as exc:
    out['timeout'] = str(exc)
print(json.dumps(out))
'''


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestReleaseSide(FrontCase):
    def endpoint(self):
        (self.root / 'endpoint.json').write_text(json.dumps({'url': self.url}))
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            closed_port = probe.getsockname()[1]
        (self.root / 'closed.json').write_text(json.dumps({'url': f'http://127.0.0.1:{closed_port}/{PUBLIC}/rpc'}))
        return {'CAESRBENCH_SIM_ENDPOINT': str(self.root / 'endpoint.json'), 'HTTP_PROXY': 'http://127.0.0.1:9',
                'http_proxy': 'http://127.0.0.1:9', 'NO_PROXY': ''}

    def run_client(self, task):
        from caesrbench.agentpod.tasks import d12
        self.start(task=task)
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 60})['ok'])
        pub = public_copy(task, self.root)
        original = c4_release.release(task).public / d12.CLIENT_PATHS[task]
        extra = {'D12.2': ''}.get(task, 'time_left,end_episode')
        r = run_release(task, ['-c', CLIENT_SCRIPT, str(pub / 'src'), d12.CLIENT_MODULES[task], str(original), extra,
                               str(self.root / 'closed.json')], env=self.endpoint(), timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-3000:])
        out = json.loads(r.stdout)
        self.assertEqual(out['methods'], out['original_methods'])
        self.assertEqual(out['signature'], out['original_signature'])
        self.assertEqual(set(out['attributes']) - {'_opener'}, set(out['original_attributes']))
        self.assertEqual(out['rgb_shape'], [2, 2, 3])
        self.assertEqual(out['step_keys'], ['action', 'episode', 'expected_tick', 'op', 'request_id'])
        self.assertEqual(out['episode_tick'], [0, 1])
        self.assertEqual(out['execute_total'], 3)
        self.assertLessEqual(out['time'], 60)
        self.assertEqual(out['reset'], 'reset_disabled')
        if 'retry_last' in out:
            self.assertEqual(out['retry_last'], 'reset_disabled')    # same request id: replayed answer
        for name in filter(None, extra.split(',')):
            self.assertEqual(out[name], name)
        self.assertEqual(out['too_large'], 'Request too large')
        self.assertEqual(out['timeout'], 'Target response deadline; retry the same request_id, never a new action id')
        self.assertEqual(self.session('close')['actions'], 3)
        if task in ('D12.3', 'D12.4'):
            self.assertIn('replayed', [r['outcome'] for r in self.log() if r.get('kind') != 'session'])

    def test_file_client_d12_1(self):
        self.run_client('D12.1')

    def test_file_client_d12_2(self):
        self.run_client('D12.2')

    def test_file_client_d12_3(self):
        self.run_client('D12.3')

    def test_file_client_d12_4(self):
        self.run_client('D12.4')

    def test_file_client_d12_5(self):
        self.run_client('D12.5')

    ESTIMATOR = ('def estimate(original_world, ticket, client):\n'
                 '    obs = client.observe()\n'
                 '    client.execute([[0.0, 0.0]] * 2)\n'
                 '    assert obs["observation"]["cameras"]["ego"]["rgb"].shape == (2, 2, 3)\n'
                 '    return [{"element": t["element"], "change_type": t["change_type"], "field": t["field"],\n'
                 '             "estimate": t["original"]} for t in ticket]\n')

    def test_submission_runner_directory_task(self):
        """D12.1: the public runner (``/work`` and ``/public`` literals pointed at temp copies)
        loads ``estimator.py`` and talks to the fake target through the override client."""
        self.start(task='D12.1')
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 60})['ok'])
        pub = public_copy('D12.1', self.root)
        prog = self.root / 'agent_work'
        (prog / 'submission').mkdir(parents=True)
        (prog / 'submission' / 'estimator.py').write_text(self.ESTIMATOR)
        runner = pub / 'src/caesrbench/tasks/d12_common/submission_runner.py'
        text = runner.read_text()
        for old, new in (("'/work/submission'", repr(str(prog / 'submission'))),
                         ("'/work/result.tmp'", repr(str(prog / 'result.tmp'))),
                         ("'/work/result.json'", repr(str(prog / 'result.json'))), ("'/public'", repr(str(pub)))):
            self.assertIn(old, text)
            text = text.replace(old, new)
        runner.write_text(text)
        t = time.monotonic()
        r = run_release('D12.1', ['-c', 'import runpy, sys; sys.path.insert(0, sys.argv[1]); '
                                         'sys.argv = ["submission_runner", "--task", "D12.1"]; '
                                         'runpy.run_module("caesrbench.tasks.d12_common.submission_runner", '
                                         'run_name="__main__")', str(pub / 'src')], env=self.endpoint(), cwd=prog)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-3000:])
        result = json.loads((prog / 'result.json').read_text())
        self.assertEqual(len(result), 3)
        chk = run_release('D12.1', [str(pub / 'check_submission.py'), str(prog / 'result.json')])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        fb = self.session('close')
        self.assertEqual(fb['actions'], 2)
        print(f'\nD12.1 runner against the fake target: {time.monotonic() - t:.2f} s')

    def test_submission_runner_zip_task(self):
        """D12.3: the runner's ZIP branch is ``program.main --archive``; run it with ``--work`` and
        ``--original`` pointed at temp copies, through the override client."""
        self.start(task='D12.3')
        self.deadline()
        self.assertTrue(self.session('open', {'seconds': 60})['ok'])
        pub = public_copy('D12.3', self.root)
        prog = self.root / 'agent_work'
        prog.mkdir()
        with zipfile.ZipFile(prog / 'estimator.zip', 'w') as z:
            z.writestr('estimator.py', self.ESTIMATOR.replace('[[0.0, 0.0]] * 2', '[[0.0] * 12] * 2'))
        r = run_release('D12.3', ['-c', 'import runpy, sys; sys.path.insert(0, sys.argv[1]); '
                                         'sys.argv = ["program"] + sys.argv[2:]; '
                                         'runpy.run_module("caesrbench.tasks.d12_3_quadruped.program", '
                                         'run_name="__main__")', str(pub / 'src'), '--archive',
                                  str(prog / 'estimator.zip'), '--work', str(prog), '--original', str(pub)],
                        env=self.endpoint(), cwd=prog)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-3000:])
        self.assertTrue(json.loads(r.stdout.decode().splitlines()[-1])['format_valid'])
        self.assertEqual(len(json.loads((prog / 'diagnosis.json').read_text())), 3)
        self.assertEqual(self.session('close')['actions'], 2)

    def test_target_session_command(self):
        from caesrbench.agentpod.tasks import d12
        self.start(task='D12.1')
        self.deadline()
        script = self.root / 'target_session.py'
        script.write_text(heredoc(d12.launchers('D12.1')['target-session'], 'WB_TARGET_SESSION'))
        env = self.endpoint()

        def ts(*args):
            r = run_release('D12.1', [str(script), *args], env=env, timeout=120)
            return r.returncode, json.loads(r.stdout.decode().strip().splitlines()[-1])
        rc, out = ts('status')
        self.assertEqual((rc, out['state']), (0, 'idle'))
        rc, out = ts('open', '--parameters', '{"a": 1, "b": 2, "c": 3}', '--seconds', '30')
        self.assertEqual((rc, out['ok'], out['seconds'], out['parameters']), (0, True, 30, {'a': 1, 'b': 2, 'c': 3}))
        rc, out = ts('open')
        self.assertEqual((rc, out['error']), (1, 'session_open'))
        rc, out = ts('close')
        self.assertEqual((rc, out['state'], out['ended_by']), (0, 'closed', 'closed_by_agent'))
        rc, out = ts('open', '--parameters', '{"a": NaN}')
        self.assertEqual((rc, out['error']), (1, 'invalid_parameters'))
        rc, out = ts('open', '--parameters', '{"bad": 1}')
        self.assertEqual((rc, out['error'], out['detail']), (1, 'invalid_parameters', 'Parameter outside public range: bad'))
        rc, out = ts('close')
        self.assertEqual((rc, out['error']), (1, 'no_session'))
        env['CAESRBENCH_SIM_ENDPOINT'] = str(self.root / 'closed.json')
        rc, out = ts('status')
        self.assertEqual((rc, out['error']), (1, 'unreachable'))


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestPackaging(unittest.TestCase):
    """public-check (in-container script) and validate (host, release code) on every form."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12v-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def sub(self, name):
        d = self.tmp / name / 'submission'
        d.mkdir(parents=True)
        return d

    def zip_sub(self, name, entries):
        d = self.sub(name)
        with zipfile.ZipFile(d / 'estimator.zip', 'w', zipfile.ZIP_DEFLATED) as z:
            for n, data in entries:
                z.writestr(n, data)
        return d

    def validate(self, task, path):
        from caesrbench.agentpod.tasks import d12
        return d12.validate_d12(task, path, evidence_dir=self.tmp / 'evidence' / task)

    def public_check(self, task, path):
        from caesrbench.agentpod.tasks import d12
        pub = self.tmp / 'pub' / task
        if not pub.exists():
            pub.mkdir(parents=True)
            public_copy(task, pub)
        text = heredoc(d12.launchers(task)['public-check'], 'WB_PUBLIC_CHECK')
        text = text.replace("'/work/submission'", repr(str(path))).replace("'/public/src'", repr(str(pub / 'public/src')))
        r = run_release(task, ['-c', text])
        lines = r.stdout.decode().splitlines()
        self.assertEqual(lines[-1], 'program packaging only; no correctness feedback')
        out = json.loads(lines[-2])
        self.assertEqual(r.returncode, 0 if out['valid'] else 1)
        return out

    def check_both(self, task, path, ok, reason_part=None):
        valid, reason = self.validate(task, path)
        pc = self.public_check(task, path)
        self.assertEqual(valid, ok, reason)
        self.assertEqual(pc['valid'], ok, pc)
        if reason_part is not None:
            self.assertIn(reason_part, reason)
            self.assertIn(reason_part, pc['errors'][0])
        return reason, pc

    def test_directory_forms(self):
        from caesrbench.agentpod.tasks import d12
        for task in ('D12.1', 'D12.4', 'D12.2'):
            with self.subTest(task=task):
                good = self.sub(f'{task}-good')
                (good / 'estimator.py').write_text('def estimate(o, t, c):\n    raise SystemExit("never run")\n')
                (good / 'lib').mkdir()
                (good / 'lib' / 'data.bin').write_bytes(b'\0' * 100)
                reason, _ = self.check_both(task, good, True)
                self.assertEqual(reason, d12.ACCEPTED)
                missing = self.sub(f'{task}-missing')
                (missing / 'other.py').write_text('x = 1\n')
                self.check_both(task, missing, False, 'estimator.py')
                link = self.sub(f'{task}-link')
                (link / 'estimator.py').write_text('x = 1\n')
                (link / 'alias.py').symlink_to(link / 'estimator.py')
                self.check_both(task, link, False, 'links')
        big = self.sub('D12.1-big')
        (big / 'estimator.py').write_text('x = 1\n')
        with open(big / 'weights.bin', 'wb') as f:          # sparse: nothing is written
            f.truncate(256 * MIB + 1)
        self.check_both('D12.1', big, False, 'too large')
        hard = self.sub('D12.2-hard')
        (hard / 'estimator.py').write_text('x = 1\n')
        os.link(hard / 'estimator.py', hard / 'copy.py')
        self.check_both('D12.2', hard, False, 'No links or special submission files')
        many = self.sub('D12.2-many')
        (many / 'estimator.py').write_text('x = 1\n')
        for i in range(10000):
            (many / f'f{i}').write_bytes(b'')
        self.check_both('D12.2', many, False, 'Submission size limit')

    def test_zip_forms(self):
        est = b'def estimate(o, t, c):\n    raise SystemExit("never run")\n'
        for task in ('D12.3', 'D12.5'):
            with self.subTest(task=task):
                good = self.zip_sub(f'{task}-good', [('estimator.py', est), ('pkg/util.py', b'x = 1\n')])
                (good / 'notes.txt').write_text('ignored')
                self.check_both(task, good, True)
                self.check_both(task, self.zip_sub(f'{task}-noest', [('main.py', est)]), False, 'estimator.py required')
                self.check_both(task, self.zip_sub(f'{task}-dotdot', [('estimator.py', est), ('../evil.py', b'x')]),
                                False, 'Unsafe or duplicate archive path')
                self.check_both(task, self.zip_sub(f'{task}-bomb', [('estimator.py', est), ('zeros.bin', b'\0' * (65 * MIB))]),
                                False, 'Expanded archive too large')
                notzip = self.sub(f'{task}-notzip')
                (notzip / 'estimator.zip').write_bytes(b'not a zip at all')
                self.check_both(task, notzip, False, 'Invalid estimator.zip')
                _, pc = self.check_both(task, self.sub(f'{task}-empty'), False)
                self.assertEqual(pc['errors'], ['/work/submission/estimator.zip is missing'])
        big = self.sub('D12.3-big')
        with open(big / 'estimator.zip', 'wb') as f:
            f.truncate(32 * MIB + 1)
        valid, reason = self.validate('D12.3', big)
        self.assertFalse(valid)
        self.assertIn('exceeds', reason)

    def test_validate_never_runs_code_and_leaves_no_copy(self):
        sub = self.sub('D12.1-marker')
        marker = self.tmp / 'RAN'
        (sub / 'estimator.py').write_text(f'open({str(marker)!r}, "w").write("x")\n')
        ok, _ = self.validate('D12.1', sub)
        self.assertTrue(ok)
        self.assertFalse(marker.exists())
        calls = list((self.tmp / 'evidence' / 'D12.1').glob('call-*/call'))
        self.assertEqual(len(calls), 1)
        self.assertFalse((calls[0] / 'program-check').exists())
        out = json.loads((calls[0] / 'out.json').read_text())
        self.assertEqual((out['ok'], out['kind'], out['files']), (True, 'directory', 1))


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestSpecs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12s-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_specs_build_and_check(self):
        from caesrbench.agentpod.tasks import d10, d12
        for task in TASKS:
            with self.subTest(task=task):
                spec = d12.TASKS[task]()
                self.assertEqual(spec.instruction_path, d12.OVERRIDES / task / 'TASK.md')
                if not Path(spec.instruction_path).is_file():     # task documents absent: use a stand-in
                    stand_in = self.tmp / f'{task}-TASK.md'
                    stand_in.write_text('stand-in\n')
                    spec.instruction_path = stand_in
                check = spec.check()
                self.assertTrue(check['ok'], check['problems'][:5])
                self.assertEqual({m.target for m in spec.materials},
                                 {'/public', '/opt/python', '/opt/blender', '/opt/caesrbench/cuda-seed'})
                r = spec.dev_resources
                self.assertEqual((r.gpu, r.cpu, r.memory, r.workspace, r.materials_size), (1, '16', '32Gi', '64Gi', '8Gi'))
                from caesrbench.agentpod.tasks.c4_d12_eval import D12Evaluation    # D12 evaluation
                self.assertEqual((spec.dev_seconds, spec.warmup_argv[-1]), (3600, task))
                self.assertIsInstance(spec.evaluation, D12Evaluation)
                self.assertEqual(spec.evaluation.task_id, task)
                self.assertIn('c4-d12e', spec.notes)
                self.assertTrue(spec.runtime_note.startswith(d10.RUNTIME_NOTE.split(' The command public-check')[0]))
                self.assertIn('The command public-check checks the packaging of your program; it gives no '
                              'correctness feedback. The command target-session opens a rehearsal session on the '
                              'standing test target.', spec.runtime_note)
                self.assertNotIn('format of your submission file', spec.runtime_note)
                comps = spec.companions(SimpleNamespace(run_dir=self.tmp, seconds=1200))
                self.assertEqual([c.name for c in comps], ['c4-rehearsal-target'])
                public = spec.materials[0]
                rec = public.override_record()[d12.CLIENT_PATHS[task]]
                self.assertIsNotNone(rec['base_sha256'], 'the override must replace the original file')
                self.assertNotEqual(rec['base_sha256'], rec['override_sha256'])
                gen = spec.prepare_materials(self.tmp / task)
                archive = ['archive-syntax-check'] if task in ('D12.3', 'D12.5') else []
                self.assertEqual(sorted(p.name for p in (self.tmp / task / 'bin').iterdir()),
                                 [*archive, 'public-check', 'python', 'python3', 'target-session'])
                # the submit-time Python checks each task declares
                self.assertEqual(spec.submission_python and (spec.submission_python['interpreter'],
                                                             spec.submission_python['files'],
                                                             spec.submission_python['warn_files']),
                                 {'D12.1': ('/opt/caesrbench/runtime/bin/python3', ['**/*.py'], []),
                                  'D12.4': ('/opt/caesrbench/runtime/bin/python3', ['**/*.py'], []),
                                  'D12.2': ('/opt/caesrbench/runtime/bin/python3', ['*.py'], ['**/*.py'])}.get(task))
                self.assertEqual([c['argv'] for c in spec.submission_check or []],
                                 [['/opt/caesrbench/runtime/bin/archive-syntax-check']] if archive else [])
                self.assertEqual('archive-syntax-check' in spec.runtime_note, bool(archive))
                self.assertFalse(spec.keep_submission_bytecode)
                text = (self.tmp / task / 'bin' / 'public-check').read_text()
                self.assertIn(repr(d12.FORMS[task]), text)
                self.assertTrue(all(os.access(self.tmp / task / 'bin' / n, os.X_OK) for n in ('public-check', 'target-session')))
                self.assertEqual(len(gen), 2)

    def test_links_and_special_files_rejected(self):
        """The copy of /work/submission leaves out links, hard-link copies and special files; D12
        refuses such a submission (as the old harness did), also through the generic run entry."""
        from caesrbench.agentpod.run import SpecTask
        from caesrbench.agentpod.tasks import d12
        for task in TASKS:
            with self.subTest(task=task):
                spec = d12.TASKS[task]()
                self.assertIs(spec.reject_skipped, True)
                self.assertIs(SpecTask(spec, self.tmp / task).reject_skipped, True)

    def test_no_private_source_anywhere(self):
        from caesrbench.agentpod.tasks import d11, d12
        for task in TASKS:
            with self.subTest(task=task):
                rel = c4_release.release(task)
                spec = d12.TASKS[task]()
                generated = spec.prepare_materials(self.tmp / task)
                target = [*d11.base_materials(rel, overrides=None),
                          *d12.prepare_runtime(self.tmp / f'{task}-t', task, names=('python', 'python3'))]
                self.assertEqual(target[0].overrides, {})
                for m in [*spec.materials, *generated, *target]:
                    for p in [Path(s.path) for s in m.sources] + [Path(x) for x in m.overrides.values()]:
                        for bad in ('private', 'controller', 'src', 'doc', 'scripts'):
                            self.assertFalse(p.resolve().is_relative_to(rel.root / bad), (m.target, p))
                        self.assertFalse(p.resolve().is_relative_to(d10_legacy()))
                for p in d12.override_files(task).values():
                    self.assertTrue(p.resolve().is_relative_to(OVERRIDES / task))
                # the only release files uploaded outside materials: the worker (scripts/, not private/)
                self.assertTrue((rel.root / d12.WORKERS[task]).resolve().is_relative_to(rel.root / 'scripts'))
        rel = c4_release.release('D12.1')
        with self.assertRaises(AssertionError):
            d11.check_material_sources(rel, [d11.Material.dir(rel.root / 'private', '/x')])


def d10_legacy():
    from caesrbench.agentpod.tasks import d10
    return d10.LEGACY


# --------------------------------------------------------------------------- companion, no cluster
class FakeEnv:
    def __init__(self, replies):
        self.replies, self.commands, self.files = list(replies), [], {}

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        for match, out in self.replies:
            if match in command:
                return SimpleNamespace(stdout=out(command) if callable(out) else out, stderr='', return_code=0)
        return SimpleNamespace(stdout='', stderr='', return_code=0)

    async def put_file_bytes(self, path, data, mode=0o644):
        self.files[path] = (data, mode)


class TestCompanionHostSide(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12c-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def companion(self, task='D12.1'):
        from caesrbench.agentpod.tasks import c4_target_d12
        c = c4_target_d12.C4RehearsalCompanion(task, SimpleNamespace(run_dir=self.tmp, seconds=1200))
        c.dir = Path(tempfile.mkdtemp(prefix='c4_target-', dir=self.tmp))
        c.ph = c4_target_d12.Phases(c.dir)
        c.run = SimpleNamespace(seconds=1200, log=lambda *a, **k: None, phase=lambda name: c.ph.phase(name))
        return c

    def test_config_accepted_by_front_and_tokens(self):
        from caesrbench.agentpod.tasks import c4_target, c4_target_d12
        for task in TASKS:
            c = self.companion(task)
            cfg = c4_target_d12.session_config(task, c.public_token, c.control_token)
            path = self.tmp / f'{task}.json'
            path.write_text(json.dumps(cfg))
            loaded = sess_mod.load_config(path)
            self.assertEqual((loaded['task_id'], loaded['max_sessions'], loaded['sessions_dir']),
                             (task, None, '/work/sessions'))
            self.assertEqual(loaded['param_argv'][-2:], ['--task', task])
            self.assertEqual(c.secret_values(), [c.control_token])
            ep = c4_target.endpoint('192.0.2.1', c.public_token)
            self.assertNotIn(c.control_token, json.dumps(ep))
        with self.assertRaises(ValueError):
            c4_target_d12.C4RehearsalCompanion('D11.1')

    def test_before_clock_probe(self):
        good = {'uid': 1000, 'status_rc': 0, 'status': {'ok': True, 'state': 'idle', 'session': None},
                'sdk': {'ok': False, 'error': 'no_session'}, 'network_client': True}
        for probe, ok in ((good, True), (dict(good, sdk={'ok': True}), False),
                          (dict(good, status={'ok': True, 'state': 'open', 'session': 1}), False),
                          (dict(good, uid=0), False)):
            with self.subTest(probe=probe):
                c = self.companion('D12.4')

                async def done():
                    return None

                async def go():
                    c._setup = asyncio.ensure_future(done())
                    env = FakeEnv([('c4_d12_probe.py', 'WB_D12_PROBE=' + json.dumps(probe) + '\n')])
                    out = await c.before_clock(env)
                    self.assertIn('caesrbench.tasks.d12_common.file_client', env.commands[0])
                    return out
                if ok:
                    self.assertEqual(asyncio.run(go())['agent_probe']['uid'], 1000)
                else:
                    with self.assertRaises(RuntimeError):
                        asyncio.run(go())

    def test_control_uses_session_front_and_long_close(self):
        c = self.companion()
        c.env = FakeEnv([(' close', json.dumps({'status': 200, 'reply': {'ok': True, 'closed': True,
                                                                          'finalized': {'ended_by': 'x', 'score': 1}}})
                          + '\n')])
        seen = {}
        orig = c.env.exec

        async def spy(command, **kw):
            seen['timeout'] = kw.get('timeout_sec')
            return await orig(command, **kw)
        c.env.exec = spy
        out = asyncio.run(c.control('close', timeout=60))
        self.assertTrue(out['reply']['closed'])
        self.assertGreaterEqual(seen['timeout'], 900)
        self.assertIn('/work/.front/c4_target_session.py control --config /work/.front/config.json', c.env.commands[0])
        self.assertNotIn('score', json.dumps(c.info['control_log']))
        self.assertNotIn(c.control_token, ''.join(c.env.commands))

    def test_evidence_sessions_and_allowlist(self):
        c = self.companion()
        files = c.dir / 'files'
        for n, fb in ((1, {'ok': True, 'session': 1, 'state': 'closed', 'ended_by': 'closed_by_agent', 'actions': 3,
                           'resets': 0, 'wall_seconds': 9.0, 'seconds': 300}),
                      (2, {'ok': True, 'session': 2, 'state': 'closed', 'ended_by': 'deadline', 'actions': 0,
                           'resets': 0, 'wall_seconds': 120.0, 'seconds': 120})):
            (files / 'sessions' / str(n)).mkdir(parents=True)
            (files / 'sessions' / str(n) / 'feedback.json').write_text(json.dumps(fb))
        (files / '.collect').mkdir(parents=True)
        rows = [{'time': 1.0, 'op': 'observe', 'outcome': 'forwarded', 'session': 1, 'remaining_s_after': 10,
                 'seconds_left': 20.0},
                {'time': 2.0, 'kind': 'session', 'op': 'session_open', 'outcome': 'ok', 'session': 1, 'wait_s': 1,
                 'parameters': None, 'seconds_requested': 300}]
        (files / '.collect' / 'interactions.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        c.env, c.deadline_set_at = object(), 1.0
        c.info['status_at_stop'] = {'ready': True}
        ev = c.evidence()
        self.assertEqual(ev['session_ended_by'], ['closed_by_agent', 'deadline'])
        self.assertTrue(ev['target_valid'])
        self.assertEqual(ev['interactions']['session_ops'], {'session_open:ok': 1})
        json.dumps(ev, sort_keys=True, default=str)
        (files / 'sessions' / '2' / 'feedback.json').write_text(json.dumps({'ok': True, 'score': 50}))
        ev = c.evidence()
        self.assertEqual(ev['feedback_unexpected_keys'], ['score'])
        self.assertFalse(ev['target_valid'])

    def test_stop_without_start_is_clean(self):
        from caesrbench.agentpod.tasks import c4_target_d12
        c = c4_target_d12.C4RehearsalCompanion('D12.2')
        self.assertEqual(asyncio.run(c.stop(ended_by='finish'))['all_gone'], True)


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



class TestTaskTextFixes(unittest.TestCase):
    """Two statements in the D12 task texts that were wrong."""

    def test_wording(self):
        from caesrbench.agentpod.tasks import d12
        for task in d12.MODULES:
            text = (d12.OVERRIDES / task / 'TASK.md').read_text()
            # every hidden change exceeds the precision scale (minimum = max(2 x scale, 0.15 x range)),
            # so the scale is never the normalization: the text no longer calls it a floor that matters
            self.assertNotIn('normalization floors', text, task)
            self.assertIn('it is never reached in this task', text, task)
            self.assertIn('d12_protocol.json', text, task)
            # "All three parameters change in every case" (section 1) v. "including unchanged values"
            self.assertNotIn('unchanged values', text, task)
            self.assertIn('change in every case', text, task)

    @unittest.skipUnless(HAVE_RELEASES, 'published C4 releases not present')
    def test_reply_and_rehearsal_wording(self):
        """The delivered texts (development and program Pod) no longer say that no
        hidden-world client is available, and INTERFACE.md says the client calls return the whole reply."""
        from caesrbench.agentpod.tasks import c4_delivery_check, c4_public_manifest, d11, d12
        for task in d12.MODULES:
            public = c4_release.release(task).public
            dev = c4_delivery_check.delivered_files(public, d11.override_files(task))
            prog = c4_delivery_check.delivered_files(public, c4_public_manifest.program_overrides(task))
            for files in (dev, prog):
                for name in ('TASK.md', 'instruction_config.json'):
                    text = files[name].read_text()
                    self.assertNotIn('no hidden-world observations or client', text, (task, name))
                    self.assertNotIn('No hidden client is available during development', text, (task, name))
                    self.assertIn('rehearsal sessions (`target-session`, see INTERFACE.md)', text, (task, name))
                interface = files['INTERFACE.md'].read_text()
                self.assertIn('the whole reply (a dict), not an image array', interface, task)
                self.assertIn("reply['observation']['cameras']", interface, task)

if __name__ == '__main__':
    unittest.main()
