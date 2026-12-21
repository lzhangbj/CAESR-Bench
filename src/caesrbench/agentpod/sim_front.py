"""Network front end of a standing C3 simulator Pod.

Runs inside the trusted simulator Pod next to the unchanged C3 simulator
(``caesrbench.tasks.c3_common.session server``, mutual TLS on loopback). The
agent Pod reaches this front end directly by Pod IP on one TCP port; there is
no mailbox and no trusted process in the agent Pod.

Wire format (both directions): 4-byte big-endian length + a
``c3_common.transport`` frame. The first client frame of every connection is
``{"hello": "c3-net-v1", "token": ...}``:

* the per-run *public* token (given to the agent with its task materials) opens
  an ``agent`` connection: only public operations; ``__*`` operations and the
  private keys ``session_id`` / ``harbor_activation`` are refused;
* the *controller* token (never leaves the simulator Pod and the host) opens a
  ``controller`` connection, and only from loopback (the host reaches it with
  ``kubectl exec ... sim_front.py control``): every operation, plus the
  front-local ``__front_deadline`` / ``__front_status``. ``__front_deadline``
  takes ``seconds`` (the session's remaining seconds, computed by the controller
  on its own clock when it sends) and optionally ``deadline_epoch`` (the session's
  deadline, recorded only); the old shape with ``deadline_epoch`` alone (converted
  with this Pod's wall clock) is still accepted. The front keeps the deadline on
  its monotonic clock (``deadline_monotonic``), so ``time_left_s``, the
  ``deadline_passed`` refusal and ``__front_status`` never depend on the
  simulator Pod's wall clock.

Each connection has its own thread; requests to the single simulator channel
are serialized by one lock, so an open (idle) agent connection never blocks a
control message. Every reply is ``{"request_id": ..., "response": {...,
"time_left_s": ...}}``. Every request is appended to ``interactions.jsonl`` on
the simulator side (the hello token is never recorded).

Standard library only at import time; the Pod-side entry points import the
simulator's own ``transport`` and ``session.TLSClient``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import socket
import struct
import sys
import threading
import time
import uuid

PROTOCOL = 'c3-net-v1'
FRONT_OPS = ('__front_deadline', '__front_status')
PRIVATE_KEYS = ('session_id', 'harbor_activation', 'token', 'hello')
MAX_REQUEST_ID = 128
HELLO_MAX_BYTES = 4096
DEADLINE_GRACE_S = 5.0


# ----------------------------------------------------------------------------- pure checks
def _token_ok(given, expected) -> bool:
    return (isinstance(given, str) and isinstance(expected, str) and len(expected) >= 32
            and hmac.compare_digest(given.encode(), expected.encode()))


def is_loopback(peer) -> bool:
    try:
        addr = ipaddress.ip_address(str(peer[0] if isinstance(peer, tuple) else peer).split('%')[0])
    except ValueError:
        return False
    if getattr(addr, 'ipv4_mapped', None):
        addr = addr.ipv4_mapped
    return addr.is_loopback


def check_hello(frame, *, public_token: str, control_token: str, loopback: bool):
    """Return ``(role, error)``; ``role`` is ``agent``, ``controller`` or None."""
    if not isinstance(frame, dict) or frame.get('hello') != PROTOCOL or set(frame) != {'hello', 'token'}:
        return None, {'code': 'protocol', 'message': 'Expected {"hello": "%s", "token": ...}' % PROTOCOL}
    token = frame['token']
    if _token_ok(token, control_token):
        if loopback:
            return 'controller', None
        return None, {'code': 'unauthorized', 'message': 'Invalid token'}
    if _token_ok(token, public_token):
        return 'agent', None
    return None, {'code': 'unauthorized', 'message': 'Invalid token'}


def check_request(request, role: str):
    """Return an error dict, or None when ``request`` may be handled for ``role``."""
    if (not isinstance(request, dict) or not isinstance(request.get('request_id'), str)
            or not 0 < len(request['request_id']) <= MAX_REQUEST_ID):
        return {'code': 'request_format', 'message': 'Bounded request ID required'}
    op = request.get('op')
    if not isinstance(op, str) or not op:
        return {'code': 'request_format', 'message': 'Operation name required'}
    if role == 'controller':
        return None
    if role != 'agent':
        return {'code': 'unauthorized', 'message': 'Unknown role'}
    if op.startswith('__') or any(k in request for k in PRIVATE_KEYS):
        return {'code': 'forbidden', 'message': 'Private control operation'}
    return None


# ----------------------------------------------------------------------------- framing
def _read_exact(sock, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        block = sock.recv(count - len(buf))
        if not block:
            raise EOFError('connection closed')
        buf.extend(block)
    return bytes(buf)


def read_frame(sock, limit: int) -> bytes:
    """One length-prefixed frame of at most ``limit`` bytes (raises ValueError beyond)."""
    (length,) = struct.unpack('!I', _read_exact(sock, 4))
    if not 0 < length <= limit:
        raise ValueError('frame bound')
    return _read_exact(sock, length)


def write_frame(sock, payload: bytes) -> None:
    sock.sendall(struct.pack('!I', len(payload)) + payload)


# ----------------------------------------------------------------------------- front end
class Front:
    """Connection handling and policy. ``backend.call(request) -> dict`` is the
    simulator channel (``session.TLSClient`` in the Pod, a fake in tests)."""

    def __init__(self, config: dict, backend, *, encode, decode, clock=time.monotonic,
                 visible=None, wall=time.time):
        self.config = config
        self.backend = backend
        self.encode, self.decode = encode, decode
        self.clock = clock
        self.wall = wall
        self.deadline_epoch = None
        self.visible = visible
        self.public_token = config['public_token']
        self.control_token = config['control_token']
        if not (_token_ok(self.public_token, self.public_token) and _token_ok(self.control_token, self.control_token)):
            raise ValueError('tokens of at least 32 characters required')
        if hmac.compare_digest(self.public_token.encode(), self.control_token.encode()):
            raise ValueError('public and controller tokens must differ')
        self.request_max = min(1 << 20, max(65536, int(config.get('request_max_bytes', 65536))))
        self.max_agent_connections = int(config.get('max_agent_connections', 8))
        self.idle_timeout = float(config.get('idle_timeout_s', 900))
        self.record_path = config.get('record')
        self.deadline = None
        self.backend_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.connections = {'agent': 0, 'controller': 0}
        self.counts = {'agent': 0, 'controller': 0, 'refused_hello': 0, 'refused_request': 0}
        self.stopping = threading.Event()

    # ---- clock
    def time_left(self):
        if self.deadline is None:
            return None
        return round(max(0.0, self.deadline - self.clock()), 3)

    def session_time(self, response: dict) -> dict:
        """Agent ``get_time``: once the session deadline is set, the simulator's own
        (longer, original 3600 s) development clock is replaced by the session's, so
        every time value the agent sees is the session deadline."""
        if self.deadline is None or response.get('ok') is False:
            return response
        out = {k: v for k, v in response.items()
               if k not in ('total_seconds', 'elapsed_seconds', 'deadline_monotonic')}
        out['remaining_seconds'] = self.time_left()
        return out

    # ---- record
    def record(self, row: dict) -> None:
        if not self.record_path:
            return
        line = json.dumps(row, sort_keys=True, default=str, allow_nan=False) + '\n'
        with self.state_lock:
            with open(self.record_path, 'a') as fh:
                fh.write(line)

    @staticmethod
    def _request_record(request) -> dict:
        try:
            raw = json.dumps(request, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return {'request_unserialisable': True}
        if len(raw) <= 65536:
            return {'request': request}
        return {'request_sha256': hashlib.sha256(raw.encode()).hexdigest(), 'request_bytes': len(raw)}

    # ---- request handling (no socket I/O)
    def _front_op(self, request) -> dict:
        op = request['op']
        if op == '__front_deadline':
            epoch, seconds = request.get('deadline_epoch'), request.get('seconds')
            if epoch is not None and type(epoch) not in (int, float):
                return {'ok': False, 'error': {'code': 'request_format', 'message': 'deadline_epoch must be a number'}}
            source = 'seconds'
            if seconds is None and epoch is not None:      # old shape: this Pod's wall clock converts it
                seconds, source = float(epoch) - self.wall(), 'deadline_epoch'
            if type(seconds) not in (int, float) or not 0 < seconds <= 7 * 24 * 3600:
                return {'ok': False, 'error': {'code': 'request_format', 'message': 'seconds required'}}
            now = self.clock()
            self.deadline = now + float(seconds)
            self.deadline_epoch = float(epoch) if epoch is not None else self.wall() + float(seconds)
            return {'ok': True, 'deadline_set': True, 'deadline_epoch': self.deadline_epoch,
                    'set_with_seconds_left': round(float(seconds), 3), 'deadline_source': source,
                    'deadline_monotonic': round(self.deadline, 3), 'set_at_monotonic': round(now, 3)}
        with self.state_lock:
            return {'ok': True, 'connections': dict(self.connections), 'counts': dict(self.counts),
                    'deadline_set': self.deadline is not None, 'deadline_epoch': self.deadline_epoch,
                    'deadline_monotonic': None if self.deadline is None else round(self.deadline, 3),
                    'now_monotonic': round(self.clock(), 3)}

    def handle(self, role: str, request) -> dict:
        """Return the response dict for one request (``time_left_s`` added)."""
        began = time.perf_counter()
        error = check_request(request, role)
        waited = 0.0
        if error is not None:
            response = {'ok': False, 'error': error}
            if role == 'agent':
                with self.state_lock:
                    self.counts['refused_request'] += 1
        elif role == 'controller' and request['op'] in FRONT_OPS:
            response = self._front_op(request)
        elif role == 'agent' and self.deadline is not None and self.clock() > self.deadline + DEADLINE_GRACE_S:
            response = {'ok': False, 'error': {'code': 'deadline_passed', 'message': 'Development time is over'}}
        else:
            t = time.perf_counter()
            with self.backend_lock:
                waited = time.perf_counter() - t
                try:
                    response = self.backend.call(request)
                except Exception as exc:  # noqa: BLE001 - reported to the caller, service continues
                    response = {'ok': False, 'error': {'code': 'simulator_unavailable',
                                                       'message': type(exc).__name__}}
            if role == 'agent' and self.visible is not None and isinstance(response, dict):
                response = self.visible(response)
            if role == 'agent' and request.get('op') == 'get_time' and isinstance(response, dict):
                response.setdefault('front_time_left_s', self.time_left())
                response = self.session_time(response)
        if not isinstance(response, dict):
            response = {'ok': False, 'error': {'code': 'simulator_failure', 'message': 'non-dict response'}}
        response['time_left_s'] = self.time_left()
        with self.state_lock:
            self.counts[role] = self.counts.get(role, 0) + 1
        req_id = request.get('request_id') if isinstance(request, dict) else None
        err = response.get('error') if isinstance(response.get('error'), dict) else None
        self.record({'utc': time.time(), 'role': role, 'op': request.get('op') if isinstance(request, dict) else None,
                     'request_id': req_id, 'ok': response.get('ok'), 'error': err.get('code') if err else None,
                     'ms': round((time.perf_counter() - began) * 1000, 3), 'lock_wait_ms': round(waited * 1000, 3),
                     'time_left_s': response['time_left_s'], 'mono': round(self.clock(), 3),
                     **(self._request_record(request) if role == 'agent' else {})})
        return response

    # ---- sockets
    def _reply(self, sock, request_id, response) -> int:
        payload = self.encode({'request_id': request_id if isinstance(request_id, str) else '',
                               'response': response})
        write_frame(sock, payload)
        return len(payload)

    def serve_connection(self, sock, peer) -> None:
        conn = uuid.uuid4().hex[:8]
        role = None
        try:
            sock.settimeout(10)
            try:
                hello = self.decode(read_frame(sock, HELLO_MAX_BYTES))
            except Exception:  # noqa: BLE001
                hello = None
            role, error = check_hello(hello, public_token=self.public_token,
                                      control_token=self.control_token, loopback=is_loopback(peer))
            if role == 'agent':
                with self.state_lock:
                    if self.connections['agent'] >= self.max_agent_connections:
                        role, error = None, {'code': 'too_many_connections', 'message': 'Connection limit'}
                    else:
                        self.connections['agent'] += 1
            elif role == 'controller':
                with self.state_lock:
                    self.connections['controller'] += 1
            if role is None:
                with self.state_lock:
                    self.counts['refused_hello'] += 1
                self.record({'utc': time.time(), 'event': 'hello_refused', 'conn': conn,
                             'peer': str(peer[0]) if isinstance(peer, tuple) else str(peer),
                             'error': error['code']})
                self._reply(sock, '', {'ok': False, 'error': error, 'time_left_s': self.time_left()})
                return
            self.record({'utc': time.time(), 'event': 'connected', 'conn': conn, 'role': role,
                         'peer': str(peer[0]) if isinstance(peer, tuple) else str(peer)})
            self._reply(sock, '', {'ok': True, 'role': role, 'protocol': PROTOCOL,
                                   'time_left_s': self.time_left()})
            sock.settimeout(self.idle_timeout)
            while not self.stopping.is_set():
                try:
                    raw = read_frame(sock, self.request_max + 8)
                except ValueError:
                    self._reply(sock, '', {'ok': False, 'error': {'code': 'request_format',
                                'message': 'Request frame exceeds %d bytes' % self.request_max},
                                'time_left_s': self.time_left()})
                    return
                try:
                    request = self.decode(raw)
                except Exception:  # noqa: BLE001
                    request = None
                response = self.handle(role, request)
                self._reply(sock, request.get('request_id') if isinstance(request, dict) else '', response)
        except (OSError, EOFError):
            pass
        finally:
            if role in ('agent', 'controller'):
                with self.state_lock:
                    self.connections[role] -= 1
                self.record({'utc': time.time(), 'event': 'disconnected', 'conn': conn, 'role': role})
            try:
                sock.close()
            except OSError:
                pass

    def serve(self, listener) -> None:
        listener.settimeout(1.0)
        while not self.stopping.is_set():
            try:
                sock, peer = listener.accept()
            except (TimeoutError, socket.timeout):
                continue
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self.serve_connection, args=(sock, peer), daemon=True).start()


# ----------------------------------------------------------------------------- client side
def client_exchange(host, port, token, requests, *, encode, decode, timeout=120.0):
    """Open one connection, say hello, send ``requests``; return ``[hello_reply, *replies]``."""
    sock = socket.create_connection((host, int(port)), timeout=timeout)
    try:
        write_frame(sock, encode({'hello': PROTOCOL, 'token': token}))
        out = [decode(read_frame(sock, 64 << 20))]
        if not out[0]['response'].get('ok'):
            return out
        for request in requests:
            write_frame(sock, encode(request))
            out.append(decode(read_frame(sock, 64 << 20)))
        return out
    finally:
        sock.close()


# ----------------------------------------------------------------------------- Pod entry points
def _load_config(path):
    with open(path) as fh:
        return json.load(fh)


def _serve(config_path) -> int:
    from caesrbench.tasks.c3_common.session import TLSClient
    from caesrbench.tasks.c3_common.transport import encode, decode
    config = _load_config(config_path)
    visible = None
    if config.get('shared_d9'):
        from caesrbench.tasks.c3_common.d9_feedback import visible as _visible
        visible = lambda value: _visible(value, config.get('feedback_config'))  # noqa: E731
    backend = TLSClient({'tls_dir': config['tls_dir'], 'host': '127.0.0.1',
                         'port': int(config.get('backend_port', 9443)), 'session_id': config['session_id']})
    front = Front(config, backend, encode=encode, decode=decode, visible=visible)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('0.0.0.0', int(config['port'])))
    listener.listen(64)
    with open(config['ready'], 'w') as fh:
        fh.write(json.dumps({'pid': os.getpid(), 'port': int(config['port'])}))
    print('front listening on', config['port'], flush=True)
    try:
        front.serve(listener)
    finally:
        listener.close()
        backend.close()
    return 0


def _control(config_path, request_json, timeout) -> int:
    """Controller message over loopback; prints the base64 response frame."""
    from caesrbench.tasks.c3_common.transport import encode, decode
    config = _load_config(config_path)
    request = json.loads(request_json)
    request.setdefault('request_id', uuid.uuid4().hex)
    replies = client_exchange('127.0.0.1', config['port'], config['control_token'], [request],
                              encode=encode, decode=decode, timeout=timeout)
    if len(replies) != 2:
        print(json.dumps({'hello_refused': replies[0]['response'].get('error')}), file=sys.stderr)
        return 3
    sys.stdout.write(base64.b64encode(encode(replies[1]['response'])).decode() + '\n')
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='C3 simulator network front end')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('serve')
    s.add_argument('--config', required=True)
    c = sub.add_parser('control')
    c.add_argument('--config', required=True)
    c.add_argument('--request', required=True)
    c.add_argument('--timeout', type=float, default=120)
    args = ap.parse_args(argv)
    if args.cmd == 'serve':
        return _serve(args.config)
    return _control(args.config, args.request, args.timeout)


if __name__ == '__main__':
    sys.exit(main())
