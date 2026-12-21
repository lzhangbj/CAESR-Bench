"""Network front end of a C4 hidden-target Pod (D11; D12 will extend it).

Runs inside the trusted target Pod next to the unmodified ``target_worker.py``,
which polls a file mailbox in ``work_dir``: it reads ``request.json`` and writes
``response.json`` = ``{request_id, request_digest, reply}``. This server turns
one HTTP request into one mailbox exchange and does the checks the old host
relay did (bounded JSON object, string ``request_id``, canonical sorted-key
encoding, one request in flight, deadline gate and ``remaining_s`` clamp,
bounded response read, worker exit / ``target_closed.json`` /
``infrastructure_failure.json`` detection).

* ``POST /<public_token>/rpc``: body = one JSON request; answer = HTTP 200 with
  the worker's ``reply`` object (what the public ``client.Client`` decodes).
  A request failing the checks is answered here and never forwarded.
* ``POST /control/<op>`` with header ``X-WB-Control: <control_token>``, loopback
  peers only: ``status``, ``set_deadline`` ``{"remaining_s": float}`` (once, or
  earlier), ``close``. Anything else, or a wrong token: 404, no detail.

The deadline never touches a wall clock: node clocks may differ by tens of
seconds, so ``set_deadline`` stores ``time.monotonic() + remaining_s`` and every
"time left" comes from this process's monotonic clock.

Usage: ``python3 c4_target_front.py serve --config CFG`` and
``python3 c4_target_front.py control --config CFG <op> [json]``.
Standard library only; one file; Python >= 3.10.
"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import math
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULTS = dict(host='0.0.0.0', port=7443, work_dir='/work', request_max_bytes=1_000_000,
                response_max_bytes=16 * 1024 ** 2, check_digest=True, log_dir='.', worker_pid_file=None,
                read_timeout_s=30.0, poll_s=0.02)
CONTROL_MAX_BYTES = 65536
MAX_REQUEST_ID = 128


def load_config(path):
    with open(path, 'rb') as stream:
        cfg = dict(DEFAULTS, **json.loads(stream.read(CONTROL_MAX_BYTES)))
    for key in ('public_token', 'control_token'):
        if not isinstance(cfg.get(key), str) or len(cfg[key]) < 16 or '/' in cfg[key]:
            raise ValueError(f'{key}: string of at least 16 characters without "/" required')
    if cfg['public_token'] == cfg['control_token']:
        raise ValueError('public and control tokens must differ')
    return cfg


def _reject_constant(name):
    raise ValueError(f'{name} is not valid JSON')


def canonical_request(body, max_bytes):
    """Return ``(request, canonical bytes, None)`` or ``(None, None, reason)``.

    Same parse and encoding as the old relay: ``json.loads`` (NaN/Infinity
    refused; a repeated key keeps its last value, as before) and
    ``json.dumps(request, sort_keys=True, allow_nan=False)``, which is also how
    the worker computes ``request_digest``. Keys are never added or renamed.
    """
    if len(body) > max_bytes:
        return None, None, 'request too large'
    try:
        request = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        return None, None, 'malformed json'
    if not isinstance(request, dict):
        return None, None, 'request must be a JSON object'
    rid = request.get('request_id')
    if not isinstance(rid, str) or not 1 <= len(rid) <= MAX_REQUEST_ID:
        return None, None, 'request_id must be a string of 1-128 characters'
    if not isinstance(request.get('op'), str):
        return None, None, 'op must be a string'
    try:
        data = json.dumps(request, sort_keys=True, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        return None, None, 'request not encodable'
    if len(data) > max_bytes:
        return None, None, 'request too large'
    return request, data, None


def is_loopback(host):
    try:
        addr = ipaddress.ip_address(str(host).split('%')[0])
    except ValueError:
        return False
    return bool(getattr(addr, 'ipv4_mapped', None) and addr.ipv4_mapped.is_loopback) or addr.is_loopback


def _identity(path):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def read_bounded_json(path, max_bytes):
    """Parsed JSON of a regular file (no links) or None if absent/incomplete; ValueError if too large."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError('response is not a regular file')
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError('response too large')
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return None


class TargetFront:
    """Mailbox bridge, clock and counters; independent of HTTP for testing."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.work = cfg['work_dir']
        self.deadline = None
        self.closed = False
        self.counters = {}
        self._lock = threading.Lock()        # the only serialisation: one request at the worker
        self._state = threading.Lock()       # counters, deadline, log
        self._last = None                    # (canonical bytes, response identity before forwarding, reply)
        os.makedirs(cfg['log_dir'], exist_ok=True)
        self.log_path = os.path.join(cfg['log_dir'], 'interactions.jsonl')

    # --- clock and health ------------------------------------------------------
    def seconds_left(self):
        """Seconds to the deadline on this process's monotonic clock (None until set)."""
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())

    def _file(self, name):
        return os.path.join(self.work, name)

    def worker_alive(self):
        pid_file = self.cfg.get('worker_pid_file')
        if not pid_file:
            return True
        try:
            with open(pid_file, 'rb') as stream:
                pid = int(stream.read(64).strip())
            os.kill(pid, 0)
        except PermissionError:
            return True
        except (OSError, ValueError):
            return False
        try:
            with open(f'/proc/{pid}/stat', 'rb') as stream:
                return stream.read().rsplit(b')', 1)[1].split()[0] != b'Z'
        except (OSError, IndexError):
            return True

    def health_error(self):
        if os.path.lexists(self._file('infrastructure_failure.json')):
            return 'infrastructure_failure'
        if self.closed or os.path.lexists(self._file('target_closed.json')) or not self.worker_alive():
            return 'target_closed'
        return None

    def clamp(self, reply):
        """Return ``(reply, before, after, left)``: top-level ``remaining_s`` capped by the
        deadline; ``left`` is the front's seconds left used for the cap (None until set)."""
        left = self.seconds_left()
        if not isinstance(reply, dict) or 'remaining_s' not in reply:
            return reply, None, None, left
        before = reply['remaining_s']
        if left is None or isinstance(before, bool) or not isinstance(before, (int, float)):
            return reply, before, before, left
        reply = dict(reply, remaining_s=max(0, min(before, int(left))))
        return reply, before, reply['remaining_s'], left

    # --- public request -----------------------------------------------------------
    def handle(self, body):
        """Return the reply object for one public request body (bytes)."""
        began = time.time()
        entry = dict(time=round(began, 3), request_bytes=len(body), request_sha256=hashlib.sha256(body).hexdigest())
        request, data, reason = canonical_request(body, self.cfg['request_max_bytes'])
        if request is not None:
            entry.update(request_id=request['request_id'][:64], op=request['op'][:64])
        if reason is not None:
            reply, outcome = dict(ok=False, error='invalid_request', detail=reason), 'invalid_request'
        else:
            try:
                reply, outcome = self._bridge(data)
            except OSError:
                reply, outcome = dict(ok=False, error='infrastructure_failure'), 'front_error'
        if outcome in ('forwarded', 'replayed'):     # what the target answered (no bodies)
            got_ok = reply.get('ok') if isinstance(reply, dict) else None
            got_error = reply.get('error') if isinstance(reply, dict) else None
            entry.update(reply_ok=got_ok if isinstance(got_ok, bool) else None,
                         reply_error=got_error[:64] if isinstance(got_error, str) else None)
        reply, before, after, left = self.clamp(reply)
        encoded = json.dumps(reply, allow_nan=False).encode()
        entry.update(outcome=outcome, response_bytes=len(encoded), wait_s=round(time.time() - began, 3),
                     remaining_s_before=before, remaining_s_after=after,
                     seconds_left=None if left is None else round(left, 3))
        self._record(entry)
        return encoded

    def _bridge(self, data):
        if self.seconds_left() == 0:
            return dict(ok=False, error='deadline_passed', remaining_s=0), 'deadline_passed'
        with self._lock:
            if self.seconds_left() == 0:
                return dict(ok=False, error='deadline_passed', remaining_s=0), 'deadline_passed'
            if self.closed:
                return dict(ok=False, error='target_closed'), 'target_closed'
            if self._last is not None and self._last[0] == data and self._last[2] is not None:
                return self._last[2], 'replayed'     # the worker ignores a repeated identical request file
            error = self.health_error()
            if error:
                return dict(ok=False, error=error), error
            if self._last is not None and self._last[0] == data:
                before = self._last[1]               # forwarded already, answer still pending: wait again
            else:
                before = _identity(self._file('response.json'))
                temp = self._file('request.json.front-tmp')
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                os.replace(temp, self._file('request.json'))
                self._last = (data, before, None)
            return self._await(data, before)

    def _await(self, data, before):
        rid = json.loads(data)['request_id']
        digest = hashlib.sha256(data).hexdigest()
        path = self._file('response.json')
        while True:
            if self.seconds_left() == 0:
                return dict(ok=False, error='deadline_passed', remaining_s=0), 'deadline_passed'
            if _identity(path) != before:
                try:
                    packet = read_bounded_json(path, self.cfg['response_max_bytes'])
                except ValueError:
                    return dict(ok=False, error='infrastructure_failure'), 'response_invalid'
                if (isinstance(packet, dict) and packet.get('request_id') == rid and 'reply' in packet
                        and (not self.cfg['check_digest'] or packet.get('request_digest') == digest)):
                    self._last = (data, before, packet['reply'])
                    return packet['reply'], 'forwarded'
            error = self.health_error()
            if error:
                return dict(ok=False, error=error), error
            time.sleep(self.cfg['poll_s'])

    def _record(self, entry):
        line = json.dumps(entry, allow_nan=False, sort_keys=True) + '\n'
        with self._state:
            self.counters[entry['outcome']] = self.counters.get(entry['outcome'], 0) + 1
            try:
                with open(self.log_path, 'a', encoding='utf-8') as stream:
                    stream.write(line)
            except OSError:
                self.counters['log_errors'] = self.counters.get('log_errors', 0) + 1

    # --- control ----------------------------------------------------------------------
    def control(self, op, args):
        """Return ``(http status, reply)`` for one loopback control operation."""
        if op == 'status':
            with self._state:
                counters = dict(self.counters)
            return 200, dict(ok=True, ready=os.path.lexists(self._file('target_ready.json')),
                             worker_alive=self.worker_alive(), closed=self.closed,
                             target_closed=os.path.lexists(self._file('target_closed.json')),
                             infrastructure_failure=os.path.lexists(self._file('infrastructure_failure.json')),
                             deadline_set=self.deadline is not None, seconds_left=self.seconds_left(),
                             counters=counters)
        if op == 'set_deadline':
            value = args.get('remaining_s') if isinstance(args, dict) else None
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                    or value < 0):
                return 400, dict(ok=False, error='remaining_s must be a finite number >= 0')
            with self._state:
                deadline = time.monotonic() + float(value)
                if self.deadline is not None and deadline > self.deadline:
                    return 409, dict(ok=False, error='deadline may only move earlier', seconds_left=self.seconds_left())
                self.deadline = deadline
            return 200, dict(ok=True, seconds_left=self.seconds_left())
        if op == 'close':
            self.closed = True
            return 200, dict(ok=True, closed=True)
        # D12: the "session" operation will be added here (not implemented for D11).
        return 404, None


def make_server(front):
    cfg = front.cfg
    rpc_path = f'/{cfg["public_token"]}/rpc'.encode()
    control_token = cfg['control_token'].encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = cfg['read_timeout_s']      # per-connection socket timeout

        def log_message(self, *args):
            pass

        def _send(self, code, body=b''):
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body)

        def _body(self, limit):
            length = self.headers.get('Content-Length')
            if length is None:
                self._send(411)
                return None
            try:
                length = int(length)
            except ValueError:
                length = -1
            if length < 0:
                self._send(400)
                return None
            if length > limit:
                self._send(413)
                return None
            body = self.rfile.read(length)
            if len(body) != length:
                return None
            return body

        def do_POST(self):
            try:
                path = self.path.encode('utf-8', 'surrogateescape')
                if hmac.compare_digest(path, rpc_path):
                    body = self._body(cfg['request_max_bytes'])
                    if body is not None:
                        self._send(200, front.handle(body))
                elif path.startswith(b'/control/') and is_loopback(self.client_address[0]) and hmac.compare_digest(
                        self.headers.get('X-WB-Control', '').encode('utf-8', 'surrogateescape'), control_token):
                    body = self._body(CONTROL_MAX_BYTES)
                    if body is None:
                        return
                    try:
                        args = json.loads(body) if body.strip() else {}
                    except (ValueError, UnicodeError, RecursionError):
                        self._send(400)
                        return
                    code, reply = front.control(self.path[len('/control/'):], args)
                    self._send(code, b'' if reply is None else json.dumps(reply).encode())
                else:
                    self._send(404)
            except (OSError, ValueError):
                self.close_connection = True

        def do_GET(self):
            self._send(404)

        do_PUT = do_DELETE = do_HEAD = do_GET

    server = ThreadingHTTPServer((cfg['host'], cfg['port']), Handler)
    server.daemon_threads = True
    return server


def control_call(cfg, op, args=None, timeout=30):
    """Send one control operation over loopback; return ``(status, reply)``."""
    url = f'http://127.0.0.1:{cfg["port"]}/control/{op}'
    request = urllib.request.Request(url, data=json.dumps(args or {}).encode(), method='POST',
                                     headers={'X-WB-Control': cfg['control_token'], 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b'null')
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, json.loads(raw) if raw else None


def main(argv=None):
    parser = argparse.ArgumentParser(description='C4 hidden-target network front end')
    sub = parser.add_subparsers(dest='command', required=True)
    serve = sub.add_parser('serve')
    serve.add_argument('--config', required=True)
    control = sub.add_parser('control')
    control.add_argument('--config', required=True)
    control.add_argument('op')
    control.add_argument('args', nargs='?', default='{}')
    a = parser.parse_args(argv)
    cfg = load_config(a.config)
    if a.command == 'control':
        code, reply = control_call(cfg, a.op, json.loads(a.args))
        print(json.dumps(dict(status=code, reply=reply)))
        return 0 if code == 200 else 1
    server = make_server(TargetFront(cfg))
    print(json.dumps(dict(listening=server.server_address[:2])), flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
