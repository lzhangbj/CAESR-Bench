"""D6.5 evaluation roles INSIDE the two evaluation Pods; delivered at /opt/d65.

Runs under the D6.5 runtime (``/runtime/bin/python -B /opt/d65/d6_5_guest.py ROLE CONFIG_JSON``)
next to the unchanged old helpers ``d65_material_guest.py`` / ``d65_material_protocol.py``
(sha256 pinned below and checked here). The framing (8-byte length + JSON) and the protocol
(schema ``harbor-d65-material-rpc-v2``) are those files' code, unchanged: this module only
gives them a TCP connection instead of the old anonymous pipes.

* ``solver`` (trusted solver Pod, never holds the submission): listens on one TCP port,
  accepts exactly ONE connection and only from the execution Pod's IP (other peers are closed
  and recorded; the listener is closed after the accept, so any later connection is refused),
  then runs the hash-pinned public runner with the material proxy exactly as
  ``d65_material_guest.main`` (solver branch) did. Each material call's socket timeout is the
  remaining case time. A dead, closed, reset or silent material ends the run with a non-zero
  exit (124 when the case time ran out), as a dead material process ended the old solver
  guest (``d65_cpu_inner.py``). One JSON record line ``WB_D65_SOLVER=...`` on stdout (the
  runner's own prints go to stderr, as in the old guest).
* ``material`` (untrusted execution Pod): loads the submission with the original adapter,
  CONNECTS to the solver (its only allowed egress) and serves material calls with the unchanged
  ``serve`` loop. Opens no listening socket and writes no outputs.
* ``probe`` (execution Pod, negative checks only): TCP connection attempts to the given
  targets and the Pod's listening TCP sockets (``/proc/net/tcp*``); ``WB_D65_PROBE=...``.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import sys
import time
from pathlib import Path

try:                                     # in the Pod: the helper files next to this one
    import d65_material_guest as G
    import d65_material_protocol as P
except ImportError:                      # host unit tests: the repository's copies
    from caesrbench.harbor import d65_material_guest as G
    from caesrbench.harbor import d65_material_protocol as P

GUEST_SHA256 = 'dd8a4457d5a1b0dedddf3cd496bd39f414a4c4a0b901b6f800b985c66fcd5f97'
PROTOCOL_SHA256 = 'fea33b1df0dfa94bc096c0085eb4974ed939656835696c3f967879778637b6cf'
PORT = 7000
# the v2 runner (control programs; same bytes as tasks/d6_5.RUNNER_V2_SHA256), accepted
# only when the host's solver config names it.
RUNNER_V2_SHA256 = '614cfe3292ffbd964035e18dba5b98ba1e7fb5215db93d7bf37e5f1dff91f45b'
SCHEMA = 'caesrbench-agentpod/d65-role/1'
EXIT_TIMEOUT = 124
EXIT_FAILED = 1
EXIT_INFRA = 3                            # solver setup failed before any material call
_MAX_TEXT = 500


class CaseTimeout(TimeoutError):
    """The case time ran out (no connection yet, or before a material call)."""


def _sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def helper_identity() -> dict:
    """The unchanged old helpers, or an error."""
    got = {'d65_material_guest.py': _sha(G.__file__), 'd65_material_protocol.py': _sha(P.__file__)}
    if got != {'d65_material_guest.py': GUEST_SHA256, 'd65_material_protocol.py': PROTOCOL_SHA256}:
        raise P.ProtocolError('D65 material helper bytes changed')
    return got


def _text(exc: BaseException) -> str:
    return f'{type(exc).__name__}: {exc}'[:_MAX_TEXT]


def failure_kind(exc: BaseException) -> str:
    """``timeout`` / ``reset`` / ``eof`` / ``protocol`` / ``other`` of a transport failure."""
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
        return 'reset'
    if isinstance(exc, P.ProtocolError):
        return 'eof' if 'closed' in str(exc) else 'protocol'
    return 'other'


def _tune(sock: socket.socket) -> None:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)      # ~88 ms per small call without it
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


# --------------------------------------------------------------------------- transport
class DeadlineTransport(G.PipeTransport):
    """The unchanged ``PipeTransport`` (framing, sequence and error mapping) over one TCP
    connection; per call the socket timeout is the remaining case time. Counts calls and
    time per operation and keeps the first transport failure."""

    def __init__(self, sock: socket.socket, deadline: float):
        super().__init__(sock.makefile('rb'), sock.makefile('wb'))
        self.sock, self.deadline = sock, float(deadline)
        self.calls: dict = {}
        self.call_seconds: dict = {}
        self.failure: dict | None = None

    def _call(self, operation, argument):
        left = self.deadline - time.monotonic()
        t = time.perf_counter()
        try:
            if left <= 0:
                raise CaseTimeout('case time limit reached before a material call')
            self.sock.settimeout(left)
            return super()._call(operation, argument)
        except (OSError, P.ProtocolError) as exc:   # transport-level (material errors arrive as replies)
            if self.failure is None:
                self.failure = {'kind': failure_kind(exc), 'operation': operation,
                                'call': sum(self.calls.values()) + 1, 'error': _text(exc)}
            raise
        finally:
            self.calls[operation] = self.calls.get(operation, 0) + 1
            self.call_seconds[operation] = self.call_seconds.get(operation, 0.0) + time.perf_counter() - t

    def close(self) -> None:
        for f in (self.reader, self.writer):
            try:
                f.close()
            except OSError:
                pass
        self.sock.close()


def make_listener(port: int, host: str = '0.0.0.0') -> socket.socket:
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind((host, int(port)))
    ls.listen(1)
    return ls


def accept_one(listener: socket.socket, peer_ip: str, deadline: float) -> tuple[socket.socket, dict]:
    """Accept exactly one connection from ``peer_ip`` before ``deadline``; connections from any
    other address are closed at once and recorded. The listener is closed afterwards (also on
    failure), so every later connection attempt is refused."""
    want = ipaddress.ip_address(peer_ip)
    rejected: list = []
    t0 = time.monotonic()
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise CaseTimeout('no material connection before the case time limit')
            listener.settimeout(left)
            conn, addr = listener.accept()
            if ipaddress.ip_address(addr[0]) != want:
                if len(rejected) < 20:
                    rejected.append(addr[0])
                conn.close()
                continue
            break
    finally:
        listener.close()
    _tune(conn)
    return conn, {'peer': addr[0], 'rejected_peers': rejected, 'wait_seconds': round(time.monotonic() - t0, 3)}


def connect_retry(host: str, port: int, deadline: float, interval: float = 0.2) -> tuple[socket.socket, dict]:
    """Connect to the solver, retrying while it does not listen yet."""
    t0, attempts = time.monotonic(), 0
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise CaseTimeout('could not reach the solver before the case time limit')
        attempts += 1
        try:
            sock = socket.create_connection((host, int(port)), timeout=min(5.0, left))
            break
        except (ConnectionRefusedError, socket.timeout):
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
    _tune(sock)
    return sock, {'attempts': attempts, 'seconds': round(time.monotonic() - t0, 3)}


# --------------------------------------------------------------------------- roles
def _emit(channel, prefix: str, rec: dict) -> None:
    channel.write((prefix + json.dumps(rec, sort_keys=True, default=str) + '\n').encode())
    channel.flush()


def _private_stdout():
    """Keep the real stdout for the record line; everything printed goes to stderr (as the old
    guest, whose stdout was the protocol pipe)."""
    channel = os.fdopen(os.dup(sys.stdout.fileno()), 'wb', buffering=0)
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return channel


def run_solver(cfg: dict, *, listener: socket.socket | None = None, runner=None, adapter=None,
               check_identity: bool = True) -> tuple[int, dict]:
    """The trusted solver. ``cfg``: ``seconds`` (case time from now), ``peer_ip``, ``port``,
    ``inputs``, ``out``, optional ``state_dir`` (``accepted.json`` is written there after the
    accept). ``listener``/``runner``/``adapter``/``check_identity`` exist for unit tests."""
    t0 = time.monotonic()
    deadline = t0 + float(cfg['seconds'])
    rec: dict = {'schema': SCHEMA, 'role': 'solver', 'status': None, 'phase': 'setup', 'material_failure': None}
    transport = None
    code = EXIT_FAILED
    try:
        if check_identity:
            rec['helpers'] = helper_identity()
        if adapter is None:
            from caesrbench.tasks.d6_5_permanent import adapter
        if runner is None:
            from caesrbench.tasks.d6_5_permanent import runner
        if check_identity:
            if _sha(adapter.__file__) != G.ADAPTER:
                raise P.ProtocolError('Original D65 adapter source changed')
            expected = cfg.get('runner_sha256', G.RUNNER)       # v2 case set: the pinned v2 runner
            if expected not in (G.RUNNER, RUNNER_V2_SHA256) or _sha(runner.__file__) != expected:
                raise P.ProtocolError('Original D65 runner source changed')
            sub = Path('/work/submission')       # the Pod image creates it; it must stay empty here
            if sub.is_symlink() or (sub.exists() and (not sub.is_dir() or any(sub.iterdir()))):
                raise P.ProtocolError('Candidate files exposed in trusted solver Pod')
        if listener is None:
            listener = make_listener(int(cfg.get('port', PORT)))
        rec['phase'] = 'connect'
        sock, rec['connection'] = accept_one(listener, cfg['peer_ip'], deadline)
        if cfg.get('state_dir'):
            d = Path(cfg['state_dir'])
            d.mkdir(parents=True, exist_ok=True)
            (d / 'accepted.json').write_text(json.dumps(rec['connection']))
        rec['phase'] = 'solve'
        transport = DeadlineTransport(sock, deadline)
        proxy = P.MaterialProxy(adapter, transport)
        runner.Environment = P.isolated_environment(adapter)
        runner.json = P.json_boundary(runner.json)
        runner.load_material = lambda ignored_path: proxy
        t1 = time.monotonic()
        try:
            runner.run(cfg['inputs'], '/unmounted/material.py', cfg['out'])
        finally:
            rec['solve_seconds'] = round(time.monotonic() - t1, 3)
        rec['status'] = 'finished'
        code = 0
    except BaseException as exc:  # noqa: BLE001 - recorded; exit code says what happened
        rec['error'] = _text(exc)
        failure = transport.failure if transport is not None else None
        if rec['phase'] == 'setup':
            rec['status'] = 'setup_error'                    # infrastructure, never the candidate
            code = EXIT_INFRA
        elif failure is not None or isinstance(exc, TimeoutError):     # incl. no connection in time
            rec['status'] = 'material_failure'
            rec['material_failure'] = failure or {'kind': failure_kind(exc), 'operation': None, 'call': 0,
                                                  'error': _text(exc)}
            code = EXIT_TIMEOUT if rec['material_failure']['kind'] == 'timeout' else EXIT_FAILED
        else:
            rec['status'] = 'failed'                         # e.g. material ValueError, equilibrium failure
            code = EXIT_FAILED
    finally:
        if transport is not None:
            rec['calls'] = dict(sorted(transport.calls.items()))
            rec['rpcs'] = sum(transport.calls.values())
            rec['call_seconds'] = {k: round(v, 3) for k, v in sorted(transport.call_seconds.items())}
            transport.close()
        elif listener is not None:
            listener.close()
        rec['exit_code'] = code
        rec['seconds'] = round(time.monotonic() - t0, 3)
    return code, rec


def run_material(cfg: dict, *, adapter=None, check_identity: bool = True) -> tuple[int, dict]:
    """The untrusted material server. ``cfg``: ``host``, ``port``, ``seconds``, ``material``."""
    t0 = time.monotonic()
    deadline = t0 + float(cfg['seconds'])
    rec: dict = {'schema': SCHEMA, 'role': 'material', 'status': None}
    sock = None
    code = EXIT_FAILED
    try:
        if check_identity:
            helper_identity()
        if adapter is None:
            from caesrbench.tasks.d6_5_permanent import adapter
        if check_identity and _sha(adapter.__file__) != G.ADAPTER:
            raise P.ProtocolError('Original D65 adapter source changed')
        if set(cfg) - {'host', 'port', 'seconds', 'material'}:
            raise P.ProtocolError('Material role must not receive trusted case/output paths')
        material = adapter.load_material(cfg['material'])
        sock, rec['connection'] = connect_retry(cfg['host'], cfg['port'], deadline)
        sock.settimeout(max(0.001, deadline - time.monotonic()))
        G.serve(P.MaterialService(adapter, material), sock.makefile('rb'), sock.makefile('wb'))
    except P.ProtocolError as exc:
        rec['end'] = _text(exc)
        # the solver closing the connection after its last call is the normal end
        code = 0 if 'connection' in rec and 'closed' in str(exc) else EXIT_FAILED
        rec['status'] = 'closed' if code == 0 else 'failed'
    except BaseException as exc:  # noqa: BLE001
        rec['end'] = _text(exc)
        rec['status'] = 'failed'
    finally:
        if sock is not None:
            sock.close()
        rec['exit_code'] = code
        rec['seconds'] = round(time.monotonic() - t0, 3)
    return code, rec


def listening_ports() -> list:
    """Local ports in state LISTEN (``0A``) from /proc/net/tcp and tcp6."""
    out = []
    for name in ('/proc/net/tcp', '/proc/net/tcp6'):
        try:
            lines = Path(name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            if len(f) > 3 and f[3] == '0A':
                out.append(int(f[1].rsplit(':', 1)[1], 16))
    return sorted(set(out))


def run_probe(cfg: dict) -> tuple[int, dict]:
    """``cfg``: ``targets`` = [[host, port, label], ...]. Every attempt is reported."""
    res = {}
    for host, port, label in cfg['targets']:
        try:
            s = socket.create_connection((host, int(port)), timeout=5)
            s.close()
            res[label] = 'connected'
        except OSError as exc:
            res[label] = type(exc).__name__
    rec = {'schema': SCHEMA, 'role': 'probe', 'targets': res, 'listening_tcp_ports': listening_ports(),
           'all_refused': all(v != 'connected' for v in res.values())}
    return 0, rec


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    role, cfg = argv[0], json.loads(argv[1])
    channel = _private_stdout()
    if role == 'solver':
        code, rec = run_solver(cfg)
    elif role == 'material':
        code, rec = run_material(cfg)
    elif role == 'probe':
        code, rec = run_probe(cfg)
    else:
        raise SystemExit(f'unknown role {role!r}')
    _emit(channel, f'WB_D65_{role.upper()}=', rec)
    return code


if __name__ == '__main__':
    _code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_code)           # no interpreter teardown after the record (handle destructors)
