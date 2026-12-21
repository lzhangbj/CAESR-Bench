"""Model-free tests for the effort wire check (no CLI is launched here)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from caesrbench.agentpod import effort_wire as ew
from caesrbench.agentpod import routes

FW = 'fireworks-ai/accounts/fireworks/models/'


def wire(path: Path, recs):
    path.write_text(''.join(json.dumps(r) + '\n' for r in recs))


def post(path, body, transport='http'):
    return {'n': 1, 'transport': transport, 'method': 'POST', 'path': path, 'headers': {}, 'body': body}


class WireParseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-ew-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def parse(self, slug, recs):
        wire(self.tmp / 'w.jsonl', recs)
        return ew.wire_requests(routes.MODELS[slug], self.tmp / 'w.jsonl')

    def test_claude(self):
        main, side = self.parse('claude-opus-5.5', [
            post('/v1/messages?beta=true', {'model': 'claude-opus-5-5', 'output_config': {'effort': 'high'}}),
            post('/v1/messages/count_tokens', {'model': 'x'})])
        self.assertEqual([(m['model'], m['effort']) for m in main], [('claude-opus-5-5', 'high')])   # count_tokens is not a request
        self.assertEqual(side, [])

    def test_codex_http_and_websocket(self):
        main, _ = self.parse('gpt-6.1-sol', [
            post('/v1/responses', {'type': 'response.create', 'model': 'gpt-6.1-sol', 'reasoning': {'effort': 'high'}},
                 'websocket'),
            post('/v1/responses', {'model': 'gpt-6.1-sol', 'reasoning': {'effort': 'medium'}}),
            {'n': 3, 'method': 'GET', 'path': '/v1/models', 'headers': {}, 'body': None}])
        self.assertEqual([(m['effort'], m['transport']) for m in main], [('high', 'websocket'), ('medium', 'http')])

    def test_gemini_side_and_level(self):
        body = {'generationConfig': {'thinkingConfig': {'thinkingLevel': 'HIGH'}}}
        main, side = self.parse('gemini-4-carbon', [
            post('/v1beta/models/gemini-4-carbon:streamGenerateContent?alt=sse', body),
            post('/v1beta/models/gemini-3.8-flash-lite:generateContent', {}),
            post('/v1beta/models/gemini-4-carbon:countTokens', {})])
        self.assertEqual([(m['model'], m['effort']) for m in main], [('gemini-4-carbon', 'high')])
        self.assertEqual([(m['model'], m['effort']) for m in side], [('gemini-3.8-flash-lite', None)])

    def test_opencode_title_is_side(self):
        main, side = self.parse('kimi-k3', [
            post('/v1/chat/completions', {'model': 'accounts/fireworks/models/kimi-k3', 'reasoning_effort': 'low'}),
            post('/v1/chat/completions', {'model': 'accounts/fireworks/models/kimi-k3', 'reasoning_effort': 'high',
                                          'tools': [{}]})])
        self.assertEqual([(m['model'], m['effort']) for m in main], [(FW + 'kimi-k3', 'high')])
        self.assertEqual([m['effort'] for m in side], ['low'])


class SpecTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-ew-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_spec_per_route_dummy_key_never_reads_key_file(self):
        orig = routes.read_api_key
        routes.read_api_key = lambda *a, **k: (_ for _ in ()).throw(AssertionError('key file read'))
        try:
            for slug in ('claude-opus-5.5', 'gpt-6.1-sol', 'gemini-4-carbon', 'kimi-k3.1-pro'):
                e = routes.MODELS[slug]
                b = self.tmp / 'b' / e.route
                (b / 'bin').mkdir(parents=True, exist_ok=True)
                (b / 'bundle.json').write_text(json.dumps({'entry': f'bin/{e.route}', 'version': 'x'}))
                spec = ew.build_spec(e, self.tmp / slug, b)
                blob = json.dumps(spec)
                self.assertIn(ew.DUMMY_KEY, blob)
                self.assertNotIn('HTTPS_PROXY', spec['env'])
                self.assertIn('127.0.0.2', blob)
                if e.route == 'codex':
                    i = spec['argv'].index('exec')
                    self.assertEqual(spec['argv'][i + 1:i + 3], ['-c', 'openai_base_url="http://127.0.0.2:18431/v1"'])
                    self.assertIn('model_reasoning_effort=high', spec['argv'])
                if e.route == 'claude':
                    self.assertEqual(spec['argv'][spec['argv'].index('--effort') + 1], 'high')
                if e.route == 'opencode':
                    self.assertEqual(spec['argv'][spec['argv'].index('--variant') + 1], 'high')
                if e.route == 'gemini':
                    self.assertIn('runtime-gemini-4-carbon-high', ' '.join(spec['argv']))
        finally:
            routes.read_api_key = orig

    @unittest.skipUnless(shutil.which('ip'), 'no ip tool')
    def test_host_namespace_is_refused(self):
        links = subprocess.run(['ip', '-o', 'link'], capture_output=True, text=True).stdout
        if len(links.splitlines()) < 2:
            self.skipTest('host has only loopback')
        self.assertIsNotNone(ew.namespace_problem())


class EffortAllowlistTests(unittest.TestCase):
    """Per route/model effort levels, refused before launch (and before the key is read)."""

    def test_levels(self):
        sup = routes.supported_efforts
        for slug in ('claude-opus-5.5', 'claude-fable-5.2', 'claude-fable-5.1'):
            e = routes.MODELS[slug]
            self.assertEqual(sup(e.route, e.model), ('low', 'medium', 'high', 'xhigh', 'max'))
        for slug in ('gpt-6.1-sol', 'gpt-6-astra', 'gpt-5.6-sol'):
            self.assertEqual(sup('codex', routes.MODELS[slug].model), ('low', 'medium', 'high', 'xhigh', 'max'))
        for slug in ('gemini-4-carbon', 'gemini-4-argon', 'gemini-3.8-flash'):
            self.assertEqual(sup('gemini', routes.MODELS[slug].model), ('low', 'high'))
        self.assertEqual(sup('opencode', FW + 'kimi-k3'), ('low', 'medium', 'high', 'max'))
        self.assertEqual(sup('opencode', FW + 'glm-5p3-flash'), ('low', 'high', 'max'))
        self.assertEqual(sup('opencode', FW + 'some-unlisted'), ('high',))
        self.assertEqual(sup('codex', 'gpt-unlisted'), ('low', 'medium', 'high', 'xhigh'))
        for e in routes.MODELS.values():           # high is supported everywhere (the default)
            self.assertIn(routes.DEFAULT_EFFORT, sup(e.route, e.model))
        self.assertNotIn('ultra', routes.EFFORTS)

    def test_refusal_lists_supported(self):
        with self.assertRaises(ValueError) as cm:
            routes.check_effort('gemini', 'gemini-4-carbon', 'max')
        self.assertIn('supported: low, high', str(cm.exception))
        with self.assertRaises(ValueError):
            routes.check_effort('opencode', FW + 'deepseek-v4p1-flash', 'medium')
        with self.assertRaises(ValueError):
            routes.check_effort('codex', 'gpt-6.1-sol', 'ultra')
        routes.check_effort('claude', 'claude-opus-5-5', 'max')
        routes.check_effort('claude', 'claude-opus-5-5', None)

    def test_real_agent_spec_refuses_before_reading_key(self):
        orig = routes.read_api_key
        routes.read_api_key = lambda *a, **k: (_ for _ in ()).throw(AssertionError('key file read'))
        try:
            with self.assertRaises(ValueError) as cm:
                routes.real_agent_spec('gemini', model='gemini-4-carbon', effort='medium',
                                       credential_file=Path('/nonexistent'))
            self.assertIn('supported', str(cm.exception))
        finally:
            routes.read_api_key = orig

    def test_not_supported_is_not_launched(self):
        row = ew.check_one(routes.MODELS['gemini-4-carbon'], Path('/nonexistent-work'), Path('/nonexistent'), 'max')
        self.assertEqual((row['result'], row['supported_efforts']), ('NOT-SUPPORTED', ['low', 'high']))


class StubTests(unittest.TestCase):
    """The stub on a free 127.0.0.1 port (local only): HTTP and the Codex websocket transport."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-ew-'))
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        self.port = s.getsockname()[1]
        s.close()
        self.log, ready = self.tmp / 'wire.jsonl', self.tmp / 'ready'
        self.proc = subprocess.Popen([sys.executable, '-I', ew.__file__, '--stub', '127.0.0.1', str(self.port),
                                      str(self.log), str(ready)])
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.05)

    def tearDown(self):
        self.proc.terminate()
        self.proc.wait()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_http_and_websocket(self):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}/v1/messages', method='POST',
                                     data=json.dumps({'model': 'm', 'stream': True,
                                                      'output_config': {'effort': 'high'}}).encode(),
                                     headers={'x-api-key': 'dummy-key', 'content-type': 'application/json'})
        body = urllib.request.urlopen(req, timeout=10).read().decode()
        self.assertIn('message_stop', body)
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as c:
            key = base64.b64encode(os.urandom(16)).decode()
            c.sendall((f'GET /v1/responses HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                       f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
            payload = json.dumps({'type': 'response.create', 'model': 'gpt-x', 'reasoning': {'effort': 'high'}}).encode()
            mask = b'\1\2\3\4'
            c.sendall(bytes([0x81, 0x80 | 126]) + len(payload).to_bytes(2, 'big') + mask
                      + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
            got = b''
            while b'response.completed' not in got:
                chunk = c.recv(65536)
                if not chunk:
                    break
                got += chunk
            self.assertIn(b'101', got.split(b'\r\n', 1)[0])
            self.assertIn(b'response.completed', got)
        recs = [json.loads(x) for x in self.log.read_text().splitlines()]
        self.assertEqual(recs[0]['headers']['x-api-key'], '<present>')
        self.assertEqual(recs[1]['transport'], 'websocket')
        self.assertEqual(recs[1]['body']['reasoning']['effort'], 'high')


if __name__ == '__main__':
    unittest.main()
