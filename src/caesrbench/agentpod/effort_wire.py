"""Model-free effort/model wire check of the pinned agent CLIs.

For each scored model (``routes.MODELS``) the route's CLI is launched with the route's own
``cli_adapters`` launch (argv, settings, env; effort ``high``) and a dummy key, inside a fresh
loopback-only network namespace (``unshare -rn``), against a local stub model API that records
every request and answers with a minimal completion. Per model the result shows the model id and
effort field on the wire, what the CLI's own record shows (:func:`conformance.observed_model_effort`)
and PASS only when every main-conversation request on the wire carries the requested model and
effort ``high``. The real key file is never read.

Deviations from the in-Pod launch, all needed to reach the stub and recorded in the result:
paths (bundle, ``/logs/agent``, HOME) mapped to a local work directory; no proxy variables and no
``BASH_ENV`` reminder hook; base URL pointed at the stub (Claude ``ANTHROPIC_BASE_URL``, Codex
``-c openai_base_url=...`` after ``exec``, Gemini ``GOOGLE_GEMINI_BASE_URL``, OpenCode
``provider.<p>.options.baseURL`` in ``OPENCODE_CONFIG_CONTENT``).

This file is also the in-namespace runner and the stub (stdlib only):
``python3 -I effort_wire.py --inner SPEC`` / ``--stub ADDR PORT LOG READY``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DUMMY_KEY = 'dummy-effort-wire-not-a-credential'
STUB_ADDR, STUB_PORT = '127.0.0.2', 18431      # 127.0.0.2: Gemini's activity log skips "127.0.0.1" URLs
WANT_EFFORT = 'high'                            # default level
SECRET_HEADERS = {'authorization', 'x-api-key', 'x-goog-api-key', 'api-key', 'cookie'}
MAX_BODY = 8 << 20
INSTRUCTION = 'Reply with the single word done. Do not run any tool.\n'
CLI_TIMEOUT = 240


# =================================================================== stub (in the namespace)

def _sse(events):
    out = []
    for name, data in events:
        if name:
            out.append(f'event: {name}\n')
        out.append(f'data: {data if isinstance(data, str) else json.dumps(data)}\n\n')
    return ''.join(out).encode()


def _responses_events(model, n):
    rid = f'resp_stub{n}'
    usage = {'input_tokens': 10, 'input_tokens_details': {'cached_tokens': 0}, 'output_tokens': 1,
             'output_tokens_details': {'reasoning_tokens': 0}, 'total_tokens': 11}
    item = {'type': 'message', 'role': 'assistant', 'id': f'msg_{n}', 'status': 'completed',
            'content': [{'type': 'output_text', 'text': 'done', 'annotations': []}]}
    return [('response.created', {'type': 'response.created', 'response': {'id': rid, 'model': model}}),
            ('response.output_item.added', {'type': 'response.output_item.added', 'output_index': 0, 'item': item}),
            ('response.output_item.done', {'type': 'response.output_item.done', 'output_index': 0, 'item': item}),
            ('response.completed', {'type': 'response.completed', 'response': {
                'id': rid, 'model': model, 'status': 'completed', 'output': [item], 'usage': usage}})]


def run_stub(addr, port, log, ready):
    counter = [0]

    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def _record(self, body, transport='http'):
            try:
                parsed = json.loads(body) if body else None
            except ValueError:
                parsed = {'_raw': body[:2000].decode('utf-8', 'replace')}
            counter[0] += 1
            rec = {'n': counter[0], 'transport': transport, 'method': self.command, 'path': self.path,
                   'headers': {k.lower(): ('<present>' if k.lower() in SECRET_HEADERS else v)
                               for k, v in self.headers.items()}, 'body': parsed}
            with open(log, 'a') as fh:
                fh.write(json.dumps(rec) + '\n')
            return parsed if isinstance(parsed, dict) else {}

        def _send(self, code, ctype, data):
            self.send_response(code)
            self.send_header('content-type', ctype)
            self.send_header('content-length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        # ---- minimal websocket (Codex Responses transport)
        def _ws_frame(self, text):
            data = text.encode()
            n = len(data)
            head = bytes([0x81]) + (bytes([n]) if n < 126 else
                                    bytes([126]) + n.to_bytes(2, 'big') if n < 65536 else
                                    bytes([127]) + n.to_bytes(8, 'big'))
            self.wfile.write(head + data)
            self.wfile.flush()

        def _ws_read(self):
            h = self.rfile.read(2)
            if len(h) < 2:
                return None, None
            op, n = h[0] & 0x0f, h[1] & 0x7f
            if n == 126:
                n = int.from_bytes(self.rfile.read(2), 'big')
            elif n == 127:
                n = int.from_bytes(self.rfile.read(8), 'big')
            mask = self.rfile.read(4) if h[1] & 0x80 else b'\0\0\0\0'
            data = bytearray(self.rfile.read(n))
            for i in range(len(data)):
                data[i] ^= mask[i % 4]
            return op, bytes(data)

        def _websocket(self):
            key = self.headers.get('sec-websocket-key', '')
            acc = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            self.send_response(101)
            self.send_header('upgrade', 'websocket')
            self.send_header('connection', 'Upgrade')
            self.send_header('sec-websocket-accept', acc.decode())
            self.end_headers()
            self.wfile.flush()
            self.close_connection = True
            while True:
                op, data = self._ws_read()
                if op is None or op == 8:
                    return
                if op == 9:                                   # ping -> pong
                    self.wfile.write(bytes([0x8a, len(data)]) + data)
                    continue
                if op not in (1, 2):
                    continue
                req = self._record(data, transport='websocket')
                if req.get('type') == 'response.create':
                    for _, ev in _responses_events(req.get('model'), counter[0]):
                        self._ws_frame(json.dumps(ev))

        def do_GET(self):
            if self.headers.get('upgrade', '').lower() == 'websocket':
                return self._websocket()
            self._record(b'')
            if self.path.split('?')[0].rstrip('/').endswith('/models'):
                return self._send(200, 'application/json', b'{"data":[],"models":[]}')
            self._send(404, 'application/json', b'{"error":{"message":"stub: not found"}}')

        def do_POST(self):
            n = int(self.headers.get('content-length') or 0)
            req = self._record(self.rfile.read(min(n, MAX_BODY)))
            p = self.path.split('?')[0]
            model = req.get('model')
            if p.endswith('/count_tokens'):
                return self._send(200, 'application/json', b'{"input_tokens":10}')
            if p.endswith('/messages'):
                msg = {'id': f'msg_stub{counter[0]}', 'type': 'message', 'role': 'assistant', 'model': model,
                       'content': [], 'stop_reason': None, 'stop_sequence': None,
                       'usage': {'input_tokens': 10, 'output_tokens': 1}}
                if not req.get('stream'):
                    msg.update(content=[{'type': 'text', 'text': 'done'}], stop_reason='end_turn')
                    return self._send(200, 'application/json', json.dumps(msg).encode())
                return self._send(200, 'text/event-stream', _sse([
                    ('message_start', {'type': 'message_start', 'message': msg}),
                    ('content_block_start', {'type': 'content_block_start', 'index': 0,
                                             'content_block': {'type': 'text', 'text': ''}}),
                    ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                             'delta': {'type': 'text_delta', 'text': 'done'}}),
                    ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
                    ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn',
                                       'stop_sequence': None}, 'usage': {'output_tokens': 1}}),
                    ('message_stop', {'type': 'message_stop'})]))
            if p.endswith('/responses'):
                return self._send(200, 'text/event-stream', _sse(_responses_events(model, counter[0])))
            if p.endswith('/chat/completions'):
                base = {'id': f'chatcmpl-stub{counter[0]}', 'created': 0, 'model': model}
                usage = {'prompt_tokens': 10, 'completion_tokens': 1, 'total_tokens': 11}
                if not req.get('stream'):
                    return self._send(200, 'application/json', json.dumps(base | {
                        'object': 'chat.completion', 'usage': usage, 'choices': [{
                            'index': 0, 'finish_reason': 'stop',
                            'message': {'role': 'assistant', 'content': 'done'}}]}).encode())
                ch = base | {'object': 'chat.completion.chunk'}
                return self._send(200, 'text/event-stream', _sse([
                    (None, ch | {'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'done'},
                                              'finish_reason': None}]}),
                    (None, ch | {'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': usage}),
                    (None, '[DONE]')]))
            if ':countTokens' in p:
                return self._send(200, 'application/json', b'{"totalTokens":10}')
            if ':streamGenerateContent' in p or ':generateContent' in p:
                gm = p.rsplit('/', 1)[-1].split(':')[0]
                text = 'done' if ':stream' in p else '{"reasoning":"stub","next_speaker":"user"}'
                resp = {'candidates': [{'content': {'role': 'model', 'parts': [{'text': text}]},
                                        'finishReason': 'STOP', 'index': 0}],
                        'usageMetadata': {'promptTokenCount': 10, 'candidatesTokenCount': 1, 'totalTokenCount': 11},
                        'modelVersion': gm, 'responseId': f'stub{counter[0]}'}
                if ':stream' in p:
                    return self._send(200, 'text/event-stream', _sse([(None, resp)]))
                return self._send(200, 'application/json', json.dumps(resp).encode())
            self._send(404, 'application/json', b'{"error":{"message":"stub: not found"}}')

    srv = ThreadingHTTPServer((addr, port), H)
    srv.daemon_threads = True
    with open(ready, 'w') as fh:
        fh.write('ready\n')
    srv.serve_forever()


# ======================================================== in-namespace runner

def namespace_problem() -> str | None:
    """None when this network namespace has only ``lo`` and no route leaving it."""
    links = subprocess.run(['ip', '-o', 'link'], capture_output=True, text=True, check=True).stdout
    names = [ln.split(':')[1].strip().split('@')[0] for ln in links.splitlines() if ln.strip()]
    routes = subprocess.run(['ip', 'route', 'show', 'table', 'all'], capture_output=True, text=True).stdout
    routes6 = subprocess.run(['ip', '-6', 'route', 'show', 'table', 'all'], capture_output=True, text=True).stdout
    bad = [r for r in (routes + routes6).splitlines()
           if r.strip() and ' dev lo' not in r and not r.startswith(('local ', 'broadcast ', 'anycast ', 'multicast '))]
    if names != ['lo'] or bad:
        return f'interfaces {names}, non-loopback routes {bad}'
    return None


def run_inner(spec_path) -> int:
    spec = json.load(open(spec_path))
    subprocess.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    prob = namespace_problem()
    if prob:
        print(json.dumps({'refused': prob}))
        return 3
    d = spec['dir']
    ready = os.path.join(d, 'stub.ready')
    stub = subprocess.Popen([sys.executable, '-I', os.path.abspath(__file__), '--stub', spec['addr'],
                             str(spec['port']), os.path.join(d, 'wire.jsonl'), ready])
    try:
        for _ in range(200):
            if os.path.exists(ready):
                break
            time.sleep(0.05)
        res = {}
        for name, argv, timeout in (('version', spec['version_argv'], 60), ('run', spec['argv'], spec['timeout'])):
            with open(os.path.join(d, f'{name}.stdout'), 'wb') as out, \
                    open(os.path.join(d, f'{name}.stderr'), 'wb') as err:
                t0 = time.monotonic()
                try:
                    rc = subprocess.run(argv, env=spec['env'], cwd=spec['cwd'], stdout=out, stderr=err,
                                        stdin=subprocess.DEVNULL, timeout=timeout).returncode
                except subprocess.TimeoutExpired:
                    rc = 'timeout'
                res[name] = {'rc': rc, 'seconds': round(time.monotonic() - t0, 1)}
        print(json.dumps(res))
        return 0
    finally:
        stub.terminate()
        stub.wait()


# =============================================================== host side

def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def build_spec(entry, work, bundle_dir, effort=WANT_EFFORT) -> dict:
    """The route's launch for ``entry`` (a ``routes.ModelEntry``), mapped to ``work`` and aimed at the stub."""
    from caesrbench.agentpod import routes
    route = routes.ROUTES[entry.route]
    logs, home = work / 'logs', work / 'work/home'
    for p in (logs, home):
        p.mkdir(parents=True, exist_ok=True)
    instr = work / 'instruction.md'
    instr.write_text(INSTRUCTION)
    extra = {}
    if entry.route == 'gemini':
        (work / 'public').mkdir(exist_ok=True)
        # diagnostic: the CLI's record; read dirs mapped like the other in-Pod paths
        extra = {'activity_log': True, 'read_dirs': (str(work / 'public'),)}
    launch = route.launcher(api_key=DUMMY_KEY, proxy_url='http://127.0.0.9:9', instruction_path=str(instr),
                            model=entry.model, reasoning_effort=effort, cli_dir=str(bundle_dir),
                            logs_dir=str(logs), home=str(home), **extra)
    env = dict(launch.agent_env)
    deviations = ['paths mapped to the local work directory', 'proxy variables and BASH_ENV removed']
    for k in ('HTTPS_PROXY', 'https_proxy', 'BASH_ENV', 'SSL_CERT_FILE', 'NODE_EXTRA_CA_CERTS'):
        env.pop(k, None)
    base = f'http://{STUB_ADDR}:{STUB_PORT}'
    argv = list(launch.agent_argv)
    if entry.route == 'claude':
        env['ANTHROPIC_BASE_URL'] = base
        deviations.append('env ANTHROPIC_BASE_URL=<stub>')
    elif entry.route == 'codex':
        i = argv.index('exec')
        argv[i + 1:i + 1] = ['-c', f'openai_base_url="{base}/v1"']
        deviations.append('argv -c openai_base_url="<stub>/v1" after exec')
    elif entry.route == 'gemini':
        env['GOOGLE_GEMINI_BASE_URL'] = base
        deviations.append('env GOOGLE_GEMINI_BASE_URL=<stub>')
        deviations.append('read_dirs mapped to <work>/public (in the Pod: GEMINI_READ_DIRS)')
        deviations.append('diagnostic activity_log=True (GEMINI_CLI_ACTIVITY_LOG_TARGET; adds header '
                          'x-activity-request-id) so the CLI record can be read')
    elif entry.route == 'opencode':
        cfg = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        prov = entry.model.partition('/')[0]
        cfg['provider'][prov].setdefault('options', {})['baseURL'] = base + '/v1'
        env['OPENCODE_CONFIG_CONTENT'] = json.dumps(cfg, sort_keys=True)
        deviations.append(f'OPENCODE_CONFIG_CONTENT provider.{prov}.options.baseURL=<stub>/v1')
    env['TMPDIR'] = str(work / 'work/tmp')
    (work / 'work/tmp').mkdir(parents=True, exist_ok=True)
    manifest = json.loads((bundle_dir / 'bundle.json').read_text())
    return {'dir': str(work), 'addr': STUB_ADDR, 'port': STUB_PORT, 'argv': argv, 'env': env,
            'cwd': str(work / 'work'), 'timeout': CLI_TIMEOUT,
            'version_argv': [str(bundle_dir / manifest['entry']), '--version'],
            'deviations': deviations, 'effort_via': launch.effort_via}


def wire_requests(entry, wire_path):
    """(main, side) wire requests as dicts {model, effort, field, transport, path}."""
    main, side = [], []
    try:
        lines = open(wire_path).read().splitlines()
    except OSError:
        lines = []
    for ln in lines:
        r = json.loads(ln)
        b = r.get('body') if isinstance(r.get('body'), dict) else {}
        path = r.get('path', '')
        p = path.split('?')[0]
        rec = None
        if entry.route == 'claude' and p.endswith('/messages') and r['method'] == 'POST':
            rec = {'model': b.get('model'), 'effort': (b.get('output_config') or {}).get('effort'),
                   'field': 'output_config.effort'}
        elif entry.route == 'codex' and (b.get('type') == 'response.create' or
                                         (p.endswith('/responses') and r['method'] == 'POST')):
            rec = {'model': b.get('model'), 'effort': (b.get('reasoning') or {}).get('effort'),
                   'field': 'reasoning.effort'}
        elif entry.route == 'gemini' and ('GenerateContent' in p or 'generateContent' in p):
            tc = (b.get('generationConfig') or {}).get('thinkingConfig') or {}
            lvl = tc.get('thinkingLevel')
            rec = {'model': p.rsplit('/', 1)[-1].split(':')[0], 'effort': lvl.lower() if isinstance(lvl, str) else None,
                   'field': 'generationConfig.thinkingConfig.thinkingLevel', 'side': ':streamGenerateContent' not in p}
        elif entry.route == 'opencode' and p.endswith('/chat/completions'):
            prov = entry.model.partition('/')[0]
            rec = {'model': f'{prov}/{b.get("model")}', 'effort': b.get('reasoning_effort'),
                   'field': 'reasoning_effort', 'side': not b.get('tools')}   # title call: no tools
        if rec is None:
            continue
        rec.update(transport=r.get('transport', 'http'), path=path)
        (side if rec.pop('side', False) else main).append(rec)
    return main, side


def observed(entry, work, effort=WANT_EFFORT):
    """The CLI's own record (conformance.observed_model_effort) of this run."""
    import shutil
    from caesrbench.agentpod.conformance import observed_model_effort
    ev = work / 'evidence'
    if ev.exists():
        shutil.rmtree(ev)
    shutil.copytree(work / 'logs', ev / 'agent_logs', symlinks=True)
    (ev / 'run.json').write_text(json.dumps({'agent': entry.route, 'agent_info': {
        'cli': entry.route, 'model': entry.model, 'requested': {'model': entry.model, 'effort': effort}}}))
    o = observed_model_effort(ev)
    shutil.rmtree(ev)
    return {k: o[k] for k in ('status', 'models', 'efforts', 'turns', 'reason', 'other_models')}


def check_one(entry, work_root, bundle_root, effort=WANT_EFFORT):
    """One model at one effort level. A level the route's CLI does not define for the model
    (``routes.supported_efforts``) is not launched: result ``NOT-SUPPORTED``."""
    from caesrbench.agentpod import routes
    base = {'slug': entry.slug, 'route': entry.route, 'model': entry.model, 'requested_effort': effort}
    supported = routes.supported_efforts(entry.route, entry.model)
    if effort not in supported:
        return base | {'result': 'NOT-SUPPORTED', 'supported_efforts': list(supported)}
    work = work_root / f'{entry.slug}--{effort}'
    if work.exists():
        raise FileExistsError(f'{work} exists')
    work.mkdir(parents=True)
    bundle_dir = bundle_root / routes.ROUTES[entry.route].bundle
    spec = build_spec(entry, work, bundle_dir, effort)
    (work / 'spec.json').write_text(json.dumps(spec, indent=1))
    p = subprocess.run(['unshare', '-rn', sys.executable, '-I', os.path.abspath(__file__), '--inner',
                        str(work / 'spec.json')], capture_output=True, text=True, timeout=CLI_TIMEOUT + 120)
    try:
        inner = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        inner = {'error': (p.stdout + p.stderr)[-500:]}
    main, side = wire_requests(entry, work / 'wire.jsonl')
    ok_main = [m for m in main if m['model'] == entry.model and m['effort'] == effort]
    passed = bool(main) and len(ok_main) == len(main) and 'refused' not in inner
    try:
        version = (work / 'version.stdout').read_text().strip()
    except OSError:
        version = None
    return base | {
        'result': 'PASS' if passed else 'FAIL', 'supported_efforts': list(supported),
        'cli_version_out': version, 'inner': inner,
        'wire_main': sorted({(m['model'], m['field'], m['effort'], m['transport']) for m in main}, key=str),
        'wire_main_requests': len(main),
        'wire_side': sorted({(m['model'], m['field'], m['effort'], m['transport']) for m in side}, key=str),
        'cli_record': observed(entry, work, effort), 'effort_via': spec['effort_via'],
        'deviations': spec['deviations']}


def run_all(slugs, work_root, bundle_root, parallel=4, efforts=(WANT_EFFORT,)) -> dict:
    """Every (model, effort) pair; ``efforts=None``: every level any route defines
    (``routes.EFFORTS``), unsupported ones reported as ``NOT-SUPPORTED`` without a launch."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone
    from caesrbench.agentpod import routes
    entries = [routes.MODELS[s] for s in slugs]
    efforts = tuple(efforts or routes.EFFORTS)
    jobs = [(e, f) for e in entries for f in efforts]
    with ThreadPoolExecutor(max_workers=min(parallel, 4)) as pool:
        rows = list(pool.map(lambda j: check_one(j[0], work_root, bundle_root, j[1]), jobs))
    bundles = {}
    for e in entries:
        b = bundle_root / routes.ROUTES[e.route].bundle
        if e.route not in bundles:
            man = json.loads((b / 'bundle.json').read_text())
            bundles[e.route] = {'bundle': b.name, 'bundle_dir': str(b), 'bundle_json_sha256': _sha256(b / 'bundle.json'),
                                'version': man.get('version'),
                                'cli_version_out': next((r.get('cli_version_out') for r in rows
                                                         if r['route'] == e.route and r.get('cli_version_out')), None)}
    return {'check': 'agentpod effort wire check', 'utc': datetime.now(timezone.utc).isoformat(),
            'stub': f'{STUB_ADDR}:{STUB_PORT} in an unshare -rn namespace (loopback only)',
            'key': 'dummy string; api_key.yaml not read', 'efforts': list(efforts),
            'ok': all(r['result'] in ('PASS', 'NOT-SUPPORTED') for r in rows), 'bundles': bundles, 'rows': rows}


if __name__ == '__main__':
    if len(sys.argv) >= 3 and sys.argv[1] == '--inner':
        sys.exit(run_inner(sys.argv[2]))
    if len(sys.argv) == 6 and sys.argv[1] == '--stub':
        run_stub(sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5])
        sys.exit(0)
    sys.exit('use scripts/agentpod_effort_wire_check.py')
