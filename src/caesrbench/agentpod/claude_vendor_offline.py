"""Offline check of Claude Code on a vendor's Anthropic-compatible endpoint.

The route's own launch (``cli_adapters.claude_code_launch`` for a model of
``CLAUDE_VENDOR_ENDPOINTS``, dummy key) runs inside a fresh user + network + mount namespace
(``unshare -rnm``) that has only loopback. In that namespace:

* a stub Anthropic Messages API on 127.0.0.1 answers every request (the endpoint's base-URL path
  kept, host replaced) and records the request (headers without secret values, body);
* a recording proxy is ``HTTPS_PROXY`` (as the Pod's egress proxy) and refuses everything: every
  ``CONNECT`` target is a host the CLI tried;
* ``/etc/resolv.conf`` is bind-mounted to a recording DNS server that answers NXDOMAIN: every name
  the CLI resolved itself (not through the proxy);
* ``strace -f -e trace=connect`` (when present) lists every socket connect.

A scenario (list of per-request answers: ``tool`` a Bash tool call, ``ok`` a text answer,
``429``/``500``/``529``/``401``/``402``/``403`` an error) drives the stub; the launch then runs again
with its ``resume`` argv. The real key file is never read. Deviations from the Pod launch:
paths mapped to the work directory, the base URL's host (``127.0.0.1:<port>``), no BASH_ENV hook.

This file is also the in-namespace runner and its servers (stdlib only):
``python3 -I claude_vendor_offline.py --inner SPEC``.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DUMMY_KEY = 'dummy-s30-offline-not-a-credential'
STUB_PORT, PROXY_PORT = 18531, 18532
SECRET_HEADERS = {'authorization', 'x-api-key', 'cookie', 'proxy-authorization'}
MAX_BODY = 16 << 20
INSTRUCTION = ('Run the shell command `echo wb-offline-tool` with your Bash tool, then reply with the single '
               'word done.\n')
STEP_TIMEOUT = 240
# Scenario answers that are tool calls: a Bash command, and a sub-agent of the built-in type whose
# default model is an alias (Explore: "haiku"), to see which model the sub-agent's requests name.
TOOL_CALLS = {
    'tool': ('Bash', {'command': 'echo wb-offline-tool', 'description': 'echo'}),
    'agent': ('Agent', {'description': 'look around', 'prompt': 'List the files in the current directory.',
                        'subagent_type': 'Explore'}),
}
def _err(typ, msg, **extra):
    return {'type': 'error', 'error': {'type': typ, **extra, 'message': msg}}


# answer -> (HTTP status, body, retry-after header or None)
ERRORS = {
    '401': (401, _err('authentication_error', 'invalid x-api-key'), None),
    '402': (402, _err('billing_error', 'insufficient balance'), None),
    '403': (403, _err('permission_error', 'forbidden'), None),
    '429': (429, _err('rate_limit_error', 'rate limit exceeded'), '1'),
    '429-noretryafter': (429, _err('rate_limit_error', 'rate limit exceeded'), None),
    # Z.ai (Zhipu) account without balance: status 429, body as seen from api.z.ai/api/anthropic
    # (request id replaced); the same code is also returned with Chinese wording.
    '429-zai-balance': (429, {**_err('rate_limit_error', '[1113][Insufficient balance or no resource package. '
                                     'Please recharge.][req-0000]', code='1113'), 'request_id': 'req-0000'}, None),
    '429-zai-balance-zh': (429, _err('rate_limit_error', '余额不足或无可用资源包,请充值。', code='1113'), None),
    '500': (500, _err('api_error', 'internal server error'), None),
    '529': (529, _err('overloaded_error', 'overloaded'), '1'),
}


# ============================================================ servers (in the namespace)

def _sse(events):
    return ''.join(f'event: {n}\ndata: {json.dumps(d)}\n\n' for n, d in events).encode()


def _message_events(n, model, kind, thinking, calls=TOOL_CALLS, input_tokens=100):
    msg = {'id': f'msg_s30_{n}', 'type': 'message', 'role': 'assistant', 'model': model, 'content': [],
           'stop_reason': None, 'stop_sequence': None,
           'usage': {'input_tokens': input_tokens, 'output_tokens': 1, 'cache_read_input_tokens': 40,
                     'cache_creation_input_tokens': 0}}
    ev = [('message_start', {'type': 'message_start', 'message': msg})]
    i = 0
    if thinking:
        ev += [('content_block_start', {'type': 'content_block_start', 'index': i,
                                        'content_block': {'type': 'thinking', 'thinking': '', 'signature': ''}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                        'delta': {'type': 'thinking_delta', 'thinking': 'stub thinking'}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                        'delta': {'type': 'signature_delta', 'signature': 'stubsig'}}),
               ('content_block_stop', {'type': 'content_block_stop', 'index': i})]
        i += 1
    if kind in calls:
        name, args = calls[kind]
        ev += [('content_block_start', {'type': 'content_block_start', 'index': i, 'content_block': {
                    'type': 'tool_use', 'id': f'toolu_s30_{n}', 'name': name, 'input': {}}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': i, 'delta': {
                    'type': 'input_json_delta', 'partial_json': json.dumps(args)}}),
               ('content_block_stop', {'type': 'content_block_stop', 'index': i})]
        stop = 'tool_use'
    else:
        ev += [('content_block_start', {'type': 'content_block_start', 'index': i,
                                        'content_block': {'type': 'text', 'text': ''}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': i,
                                        'delta': {'type': 'text_delta', 'text': 'done'}}),
               ('content_block_stop', {'type': 'content_block_stop', 'index': i})]
        stop = 'end_turn'
    ev += [('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None},
                              'usage': {'output_tokens': 7}}),
           ('message_stop', {'type': 'message_stop'})]
    return ev


def _is_compaction(body) -> bool:
    """True for the CLI's conversation-summary request (its last user message asks for a summary)."""
    msgs = (body or {}).get('messages') if isinstance(body, dict) else None
    if not msgs:
        return False
    last = msgs[-1]
    content = last.get('content')
    text = content if isinstance(content, str) else ' '.join(
        c.get('text', '') for c in content or [] if isinstance(c, dict) and c.get('type') == 'text')
    return last.get('role') == 'user' and 'summary' in text.lower() and 'conversation' in text.lower()


def run_stub(port, log, scenario_path):
    lock = threading.Lock()
    state = {'n': 0, 'main': 0}
    scenario = json.load(open(scenario_path))
    calls = dict(TOOL_CALLS, **{k: tuple(v) for k, v in (scenario.get('tool_calls') or {}).items()})

    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def _send(self, code, ctype, data, headers=()):
            self.send_response(code)
            self.send_header('content-type', ctype)
            self.send_header('content-length', str(len(data)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _handle(self):
            n = int(self.headers.get('content-length') or 0)
            raw = self.rfile.read(min(n, MAX_BODY)) if n else b''
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                body = {'_raw': raw[:2000].decode('utf-8', 'replace')}
            with lock:
                state['n'] += 1
                k = state['n']
                p = self.path.split('?')[0]
                is_main = self.command == 'POST' and p.endswith('/v1/messages')
                answer, reported, compaction = None, 100, False
                if is_main:
                    # a summarisation request of the CLI's auto-compaction is answered with text
                    # and does not consume the scenario.
                    compaction = _is_compaction(body)
                    if compaction:
                        answer = 'ok'
                    else:
                        seq = scenario.get('answers') or []
                        answer = seq[state['main']] if state['main'] < len(seq) else scenario.get('then', 'ok')
                        sizes = scenario.get('input_tokens') or []
                        reported = (sizes[state['main']] if state['main'] < len(sizes)
                                    else (sizes[-1] if sizes else 100))
                        state['main'] += 1
                rec = {'n': k, 'method': self.command, 'path': self.path, 't': time.time(), 'answer': answer,
                       'reported_input_tokens': reported if is_main and not compaction else None,
                       'compaction': compaction,
                       'headers': {h.lower(): ('<present>' if h.lower() in SECRET_HEADERS else v)
                                   for h, v in self.headers.items()}, 'body': body}
                with open(log, 'a') as fh:
                    fh.write(json.dumps(rec) + '\n')
            if p.endswith('/count_tokens'):
                return self._send(200, 'application/json', b'{"input_tokens":100}')
            if not is_main:
                return self._send(404, 'application/json',
                                  b'{"type":"error","error":{"type":"not_found_error","message":"stub: not found"}}')
            if answer in ERRORS:
                code, err, retry_after = ERRORS[answer]
                hdr = [('retry-after', retry_after)] if retry_after else []
                return self._send(code, 'application/json', json.dumps(err, ensure_ascii=False).encode(), hdr)
            b = body if isinstance(body, dict) else {}
            thinking = (b.get('thinking') or {}).get('type') in ('enabled', 'adaptive')
            kind = answer if answer in calls else 'ok'
            ev = _message_events(k, b.get('model'), kind, thinking, calls, reported)
            if not b.get('stream'):
                content = [{'type': 'text', 'text': 'done'}]
                return self._send(200, 'application/json', json.dumps({
                    'id': f'msg_s30_{k}', 'type': 'message', 'role': 'assistant', 'model': b.get('model'),
                    'content': content, 'stop_reason': 'end_turn', 'stop_sequence': None,
                    'usage': {'input_tokens': 100, 'output_tokens': 1}}).encode())
            return self._send(200, 'text/event-stream', _sse(ev))

        do_POST = do_GET = do_PUT = do_DELETE = do_HEAD = _handle

    srv = ThreadingHTTPServer(('127.0.0.1', port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_proxy(port, log):
    """Records the first line (CONNECT host:port or an absolute-URI request) and answers 403."""

    class P(socketserver.StreamRequestHandler):
        def handle(self):
            line = self.rfile.readline(8192).decode('latin-1').strip()
            while True:
                h = self.rfile.readline(8192)
                if not h or h in (b'\r\n', b'\n'):
                    break
            with open(log, 'a') as fh:
                fh.write(json.dumps({'t': time.time(), 'request': line}) + '\n')
            self.wfile.write(b'HTTP/1.1 403 Forbidden\r\ncontent-length: 0\r\nconnection: close\r\n\r\n')

    class S(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = S(('127.0.0.1', port), P)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _qname(data):
    i, labels = 12, []
    while i < len(data) and data[i]:
        n = data[i]
        labels.append(data[i + 1:i + 1 + n].decode('latin-1'))
        i += 1 + n
    qtype = int.from_bytes(data[i + 1:i + 3], 'big') if i + 3 <= len(data) else None
    return '.'.join(labels), qtype, i + 5


def run_dns(log):
    """UDP and TCP port 53 on 127.0.0.1: record the query name, answer NXDOMAIN."""
    def answer(q):
        name, qtype, end = _qname(q)
        with open(log, 'a') as fh:
            fh.write(json.dumps({'t': time.time(), 'name': name, 'qtype': qtype}) + '\n')
        flags = (0x8180 | 3).to_bytes(2, 'big')          # response, RD, RA, NXDOMAIN
        return q[:2] + flags + q[4:6] + b'\0\0\0\0\0\0' + q[12:end]

    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.bind(('127.0.0.1', 53))

    def udp():
        while True:
            q, addr = u.recvfrom(4096)
            try:
                u.sendto(answer(q), addr)
            except Exception:
                pass

    class T(socketserver.StreamRequestHandler):
        def handle(self):
            n = int.from_bytes(self.rfile.read(2), 'big')
            r = answer(self.rfile.read(n))
            self.wfile.write(len(r).to_bytes(2, 'big') + r)

    class S(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    t = S(('127.0.0.1', 53), T)
    threading.Thread(target=udp, daemon=True).start()
    threading.Thread(target=t.serve_forever, daemon=True).start()


# ====================================================================== inner runner

def _only_loopback() -> str | None:
    links = subprocess.run(['ip', '-o', 'link'], capture_output=True, text=True, check=True).stdout
    names = [ln.split(':')[1].strip().split('@')[0] for ln in links.splitlines() if ln.strip()]
    routes = subprocess.run(['ip', 'route', 'show', 'table', 'all'], capture_output=True, text=True).stdout
    bad = [r for r in routes.splitlines()
           if r.strip() and ' dev lo' not in r and not r.startswith(('local ', 'broadcast ', 'anycast ', 'multicast '))]
    return None if names == ['lo'] and not bad else f'interfaces {names}, routes {bad}'


def run_inner(spec_path) -> int:
    spec = json.load(open(spec_path))
    d = spec['dir']
    subprocess.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    prob = _only_loopback()
    if prob:
        print(json.dumps({'refused': prob}))
        return 3
    resolv = os.path.join(d, 'resolv.conf')
    with open(resolv, 'w') as fh:
        fh.write('nameserver 127.0.0.1\noptions ndots:1 attempts:1 timeout:1\n')
    subprocess.run(['mount', '--bind', resolv, '/etc/resolv.conf'], check=True)
    run_dns(os.path.join(d, 'dns.jsonl'))
    run_proxy(PROXY_PORT, os.path.join(d, 'proxy.jsonl'))
    run_stub(STUB_PORT, os.path.join(d, 'wire.jsonl'), os.path.join(d, 'scenario.json'))
    strace = shutil.which('strace') if spec.get('strace', True) else None
    res = []
    for k, step in enumerate(spec['steps']):
        argv = step['argv']
        if strace:
            argv = [strace, '-f', '-qq', '-e', 'trace=connect', '-o', os.path.join(d, f'connect-{k}.strace')] + argv
        with open(os.path.join(d, f'step-{k}.stdout'), 'wb') as out, \
                open(os.path.join(d, f'step-{k}.stderr'), 'wb') as err:
            t0 = time.monotonic()
            try:
                rc = subprocess.run(argv, env=step['env'], cwd=spec['cwd'], stdout=out, stderr=err,
                                    stdin=subprocess.DEVNULL, timeout=step.get('timeout', STEP_TIMEOUT)).returncode
            except subprocess.TimeoutExpired:
                rc = 'timeout'
        res.append({'step': step['name'], 'rc': rc, 'seconds': round(time.monotonic() - t0, 1)})
    print(json.dumps(res))
    return 0


# ========================================================================= host side

def build_spec(model, work, bundle_dir, effort='high', answers=('tool', 'ok'), then='ok', resume=True,
               extra_env=None, drop_env=(), tool_calls=None, input_tokens=None):
    """Launch (and resume) of ``model`` on its vendor endpoint, mapped to ``work``, aimed at the stub."""
    from caesrbench.agentpod import cli_adapters as ca
    ep = ca.CLAUDE_VENDOR_ENDPOINTS.get(model)
    logs, home = work / 'logs', work / 'work/home'
    for p in (logs, home, work / 'work/tmp'):
        p.mkdir(parents=True, exist_ok=True)
    instr = work / 'instruction.md'
    instr.write_text(INSTRUCTION)
    launch = ca.claude_code_launch(api_key=DUMMY_KEY, proxy_url=f'http://127.0.0.1:{PROXY_PORT}',
                                   instruction_path=str(instr), model=model, reasoning_effort=effort,
                                   cli_dir=str(bundle_dir), logs_dir=str(logs), home=str(home))
    env = dict(launch.agent_env)
    env.pop('BASH_ENV', None)
    path = '/' + ep.base_url.split('://', 1)[1].partition('/')[2] if ep else ''
    env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{STUB_PORT}{path.rstrip("/")}'
    env['TMPDIR'] = str(work / 'work/tmp')
    env.update(extra_env or {})
    for k in drop_env:
        env.pop(k, None)
    (work / 'scenario.json').write_text(json.dumps({'answers': list(answers), 'then': then,
                                                       'tool_calls': tool_calls or {},
                                                       'input_tokens': list(input_tokens or [])}))
    steps = [{'name': 'run', 'argv': launch.agent_argv, 'env': env}]
    if resume:
        steps.append({'name': 'resume', 'argv': launch.resume(1), 'env': env})
    return {'dir': str(work), 'cwd': str(work / 'work'), 'steps': steps, 'model': model,
            'effort_via': launch.effort_via, 'secret_env': list(launch.secret_env),
            'deviations': ['paths mapped to the work directory', 'BASH_ENV removed',
                           f'ANTHROPIC_BASE_URL host -> 127.0.0.1:{STUB_PORT} (path kept)',
                           *([f'extra env {sorted(extra_env)}'] if extra_env else []),
                           *([f'dropped env {sorted(drop_env)}'] if drop_env else [])]}


def _jsonl(path):
    try:
        return [json.loads(x) for x in open(path).read().splitlines() if x.strip()]
    except OSError:
        return []


def summarise(work) -> dict:
    """What the CLI sent and where it tried to go."""
    import re
    wire = _jsonl(work / 'wire.jsonl')
    main = [r for r in wire if r['method'] == 'POST' and r['path'].split('?')[0].endswith('/v1/messages')]
    reqs = []
    for r in main:
        b = r['body'] if isinstance(r['body'], dict) else {}
        reqs.append({'model': b.get('model'), 'max_tokens': b.get('max_tokens'), 'thinking': b.get('thinking'),
                     'output_config': b.get('output_config'), 'stream': b.get('stream'),
                     'tools': [t.get('name') or t.get('type') for t in b.get('tools') or []],
                     'server_tools': [t for t in b.get('tools') or [] if t.get('type') and 'name' in t
                                      and not t.get('input_schema')],
                     'anthropic_beta': r['headers'].get('anthropic-beta'), 'answer': r['answer'],
                     'reported_input_tokens': r.get('reported_input_tokens'), 'compaction': r.get('compaction'),
                     'n_messages': len(b.get('messages') or []),
                     'context_management': b.get('context_management'), 'path': r['path'],
                     'auth_headers': sorted(h for h in r['headers'] if h in SECRET_HEADERS),
                     'other_keys': sorted(set(b) - {'model', 'max_tokens', 'thinking', 'output_config', 'stream',
                                                    'tools', 'messages', 'system', 'metadata'})})
    others = [{'method': r['method'], 'path': r['path']} for r in wire if r not in main]
    connects = set()
    for f in sorted(work.glob('connect-*.strace')):
        for ln in f.read_text(errors='replace').splitlines():
            m = re.search(r'sin6?_addr=inet_pton\([^,]+, "([^"]+)"\)|inet_addr\("([^"]+)"\)', ln)
            port = re.search(r'sin6?_port=htons\((\d+)\)', ln)
            if m:
                connects.add(f'{m.group(1) or m.group(2)}:{port.group(1) if port else "?"}')
    return {'requests': reqs, 'other_stub_requests': others,
            'proxy_requests': sorted({r['request'] for r in _jsonl(work / 'proxy.jsonl')}),
            'dns_names': sorted({r['name'] for r in _jsonl(work / 'dns.jsonl')}),
            'connect_addrs': sorted(connects)}


def check(model, work, bundle_dir, **kw) -> dict:
    if work.exists():
        raise FileExistsError(work)
    work.mkdir(parents=True)
    spec = build_spec(model, work, bundle_dir, **kw)
    (work / 'spec.json').write_text(json.dumps(spec, indent=1))
    src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = subprocess.run(['unshare', '-rnm', sys.executable, '-I', '-B', os.path.abspath(__file__), '--inner',
                        str(work / 'spec.json')], capture_output=True, text=True,
                       timeout=STEP_TIMEOUT * len(spec['steps']) + 120, env={**os.environ, 'PYTHONPATH': src})
    try:
        inner = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        inner = {'error': (p.stdout + p.stderr)[-800:]}
    out = {'model': model, 'inner': inner, 'deviations': spec['deviations'], 'effort_via': spec['effort_via'],
           **summarise(work)}
    (work / 'summary.json').write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--inner':
        sys.exit(run_inner(sys.argv[2]))
    sys.exit('use scripts/agentpod_claude_vendor_offline.py')
