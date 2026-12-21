"""D12 rehearsal-target front end: rehearsal sessions on a standing target Pod.

Runs inside the trusted D12 development target Pod next to :mod:`c4_target_front` (imported
from the same directory) and the release's unmodified ``target_worker.py``. The Pod holds no
hidden case: every session runs the worker on the original public parameters or on parameters
the agent chose, exactly as the old ``test_submission`` rehearsal did.

Public endpoints (same public token as ``/rpc``; JSON bodies, answers HTTP 200 with JSON):

* ``POST /<token>/session/open`` ``{"parameters": {...}|null, "seconds": int|null}``: one
  session at a time; ``seconds`` an int in 1..1200 (default 1200), effective = min(seconds,
  development seconds left); ``parameters`` null (the task's original public parameters) or
  exactly the three public keys with finite real values accepted by the task's public check
  (the release's ``d12_protocol.validate_parameters`` re-expressed with public modules: the
  ``params`` subcommand below, run under the runtime Python). Clears the mailbox, writes
  ``private_target.json`` = ``json.dumps(parameters)`` (as the old host's
  ``CaseSession.prepare``), starts the worker with ``--seconds <effective>`` (the session clock
  starts here; cold start is charged to the session) and answers once ``target_ready.json``
  exists: ``{"ok": true, "session": n, "seconds": effective, "parameters": {...}}``.
* ``POST /<token>/rpc``: as in D11, only while a session is open (else ``no_session``);
  ``remaining_s`` capped by min(session, development) seconds left.
* ``POST /<token>/session/status`` and ``.../session/close``: ``close`` ends the session the way
  the old host ended a case for that task (:data:`DRAIN`), stops the worker, reads the target
  ledger and answers the filtered feedback (allowlist :data:`FEEDBACK_KEYS`, never a score).
  A session whose worker ended by itself, or whose time is up, becomes ``closed`` on the next
  ``status``/``close`` with the same feedback. Session files then move to
  ``<sessions_dir>/<n>/``; the mailbox is clean for the next session.
* ``POST /control/<op>`` (loopback + control token): ``status``, ``set_deadline``
  ``{"remaining_s"}`` (development deadline, may only move earlier), ``close`` (closes any open
  session, refuses new ones).

Case mode (config ``"mode": "case"``; one hidden evaluation case per target Pod):
the public ``session/*`` endpoints answer 404, the public token reaches ``/rpc`` only. Control
``open_case`` (loopback + control token, once only) reads ``case_file`` (default
``<work_dir>/private_case.json``, the host's ``private_target.json`` of that case), writes its
bytes unchanged to ``private_target.json`` and starts the worker with ``--seconds case_seconds``
(1200; the case clock starts here, cold start charged, as ``CaseSession.start``). It answers once
``target_ready.json`` exists, except for D12.2, whose old host started the program without waiting
(``wait_ready=False``): then it answers right after the worker started and requests queue in the
mailbox. Control ``close`` ends the case with the development drain rules (:data:`DRAIN`; D12.2
first waits for readiness while the case clock runs, as HT:279-286) and answers ``finalized`` plus
the full session ``record`` (ledger included; the host is trusted). Case parameters are never put
into a reply or a log row. Invalid public requests are logged with their ``reason`` and whether the
old file relay would have refused them as a program protocol error (``relay_protocol``).

Usage: ``python3 -I c4_target_session.py serve|control --config CFG ...`` (stdlib only) and,
under the task's runtime Python, ``python3 -I -B c4_target_session.py params --src SRC
--module M --task T`` (stdin ``{"parameters": ...}``; prints ``WB_PARAMS=<json>``).
"""
import argparse
import hashlib
import hmac
import json
import math
import os
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c4_target_front as base  # noqa: E402  (same directory; stdlib only)

MODULES = {'D12.1': 'd12_1_balance', 'D12.2': 'd12_2_humanoid', 'D12.3': 'd12_3_quadruped',
           'D12.4': 'd12_4_panel', 'D12.5': 'd12_5_tray_ball'}
# How the old host ended a case after the program (release harbor/c4_d12_session.py
# CaseSession.execute and harbor/tasks/c4_d12.py): D12.1 none; D12.2 'lock' (drain the accepted
# operation); D12.3/D12.5 'stop' (finish the in-flight RPC, accept no new one); D12.4 drain and
# a host-sent ``finish`` when the target is not final yet.
DRAIN = {'D12.1': 'none', 'D12.2': 'lock', 'D12.3': 'stop', 'D12.4': 'finish', 'D12.5': 'stop'}
LEDGER = {'D12.1': 'private_cost.json', 'D12.2': 'private_cost.json', 'D12.3': 'private_accounting.json',
          'D12.4': 'private_cost.json', 'D12.5': 'private_accounting.json'}
SESSION_MAX_SECONDS = 1200
FEEDBACK_KEYS = ('ok', 'session', 'state', 'ended_by', 'actions', 'resets', 'cost', 'wall_seconds', 'seconds')
ENDED_BY = ('finish', 'deadline', 'closed_by_agent', 'closed_by_harness', 'target_failure')
# Worker files kept per session (moved to <sessions_dir>/<n>/), then every mailbox file removed.
KEEP = ('private_target.json', 'private_cost.json', 'private_accounting.json', 'private_timings.json',
        'infrastructure_failure.json', 'target_ready.json', 'target_closed.json')
MAILBOX = KEEP + ('request.json', 'request.json.front-tmp', 'response.json', 'response.tmp', 'private_cost.tmp',
                  'private_accounting.tmp', 'private_timings.tmp', 'infrastructure_failure.tmp', 'target_ready.tmp',
                  'target_closed.tmp')
SESSION_DEFAULTS = dict(max_sessions=None, sessions_dir=None, worker_argv=None, param_argv=None,
                        param_timeout_s=180.0, stop_grace_s=10.0, drain_cap_s=330.0, harness_drain_cap_s=60.0,
                        worker_log_tail=256 * 1024, ledger_max_bytes=1 << 20,
                        mode=None, case_file=None, case_seconds=SESSION_MAX_SECONDS)
BODY_MAX = base.CONTROL_MAX_BYTES
RELAY_RPC_BYTES = 1_000_000          # release harbor/c4_d12_session.py:33 RPC_BYTES


def relay_protocol_error(body):
    """Whether the old file relay refused this request as a program protocol error (release
    harbor/c4_d12_session.py READ_* scripts and ``target_call``: bounded JSON object with a string
    ``request_id`` that re-encodes without NaN/Infinity). A request it forwarded (e.g. a bad
    ``op`` or a long ``request_id``) got a gateway error reply instead."""
    if len(body) > RELAY_RPC_BYTES:
        return True
    try:
        value = json.loads(body)
        if not isinstance(value, dict) or not isinstance(value.get('request_id'), str):
            return True
        data = json.dumps(value, sort_keys=True, allow_nan=False).encode()
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        return True
    return len(data) > RELAY_RPC_BYTES


def load_config(path):
    cfg = base.load_config(path)
    for key, value in SESSION_DEFAULTS.items():
        cfg.setdefault(key, value)
    if cfg.get('task_id') not in DRAIN:
        raise ValueError('task_id must be one of ' + ', '.join(DRAIN))
    for key in ('worker_argv', 'param_argv'):
        if not isinstance(cfg[key], list) or not cfg[key] or not all(isinstance(a, str) for a in cfg[key]):
            raise ValueError(key + ': non-empty list of strings required')
    m = cfg['max_sessions']
    if m is not None and (type(m) is not int or m < 1):
        raise ValueError('max_sessions: null or an integer >= 1')
    if cfg['sessions_dir'] is None:
        cfg['sessions_dir'] = os.path.join(cfg['work_dir'], 'sessions')
    if cfg['mode'] not in (None, 'case'):
        raise ValueError('mode: null or "case"')
    if cfg['mode'] == 'case':
        if cfg['case_file'] is None:
            cfg['case_file'] = os.path.join(cfg['work_dir'], 'private_case.json')
        s = cfg['case_seconds']
        if type(s) is not int or not 1 <= s <= SESSION_MAX_SECONDS:
            raise ValueError(f'case_seconds: integer in 1..{SESSION_MAX_SECONDS}')
    return cfg


def _int(value):
    return value if type(value) is int else None


def _number(value):
    return value if (type(value) in (int, float) and math.isfinite(value)) else None


class SessionFront(base.TargetFront):
    """D11 bridge + one rehearsal session at a time (worker owned by this process)."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.task = cfg['task_id']
        self.state = 'idle'              # idle | opening | open | closing
        self.session = None              # the current session (dict) while opening/open/closing
        self.sessions = []               # feedback of every finished session
        self.session_counters = {}
        self._op = threading.Lock()      # open / close / settle are mutually exclusive
        self.case_mode = cfg.get('mode') == 'case'
        self.case_opened = False
        self.last_record = None
        self._why = threading.local()    # case mode: reason of an invalid public request
        os.makedirs(cfg['sessions_dir'], exist_ok=True)

    # --- case mode: invalid-request reasons in the log ---------------------------------------
    def handle(self, body):
        if not self.case_mode:
            return super().handle(body)
        _, _, reason = base.canonical_request(body, self.cfg['request_max_bytes'])
        self._why.value = None if reason is None else (reason, relay_protocol_error(body))
        try:
            return super().handle(body)
        finally:
            self._why.value = None

    # --- clocks ------------------------------------------------------------------------
    def dev_left(self):
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())

    def seconds_left(self):
        """min(session, development) seconds left while a session exists; else development."""
        dev = self.dev_left()
        s = self.session
        if s is None:
            return dev
        left = max(0.0, s['deadline'] - time.monotonic())
        return left if dev is None else min(left, dev)

    # --- worker ------------------------------------------------------------------------
    def worker_alive(self):
        s = self.session
        return s is not None and s.get('proc') is not None and s['exit'] is None

    def health_error(self):
        if os.path.lexists(self._file('infrastructure_failure.json')):
            return 'infrastructure_failure'
        if self.closed or os.path.lexists(self._file('target_closed.json')) or not self.worker_alive():
            return 'target_closed'
        return None

    def _start_worker(self, s):
        log = open(s['log'], 'wb')
        try:
            argv = list(self.cfg['worker_argv']) + ['--seconds', '%.3f' % s['seconds']]
            s['proc'] = subprocess.Popen(argv, cwd=self.work, stdin=subprocess.DEVNULL, stdout=log,
                                         stderr=subprocess.STDOUT, start_new_session=True)
        finally:
            log.close()
        s['exited'] = threading.Event()

        def monitor():
            rc = s['proc'].wait()
            s['exit'] = dict(rc=rc, at=time.monotonic())
            s['exited'].set()
        threading.Thread(target=monitor, daemon=True).start()

    def _signal_group(self, s, sig):
        try:
            os.killpg(s['proc'].pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def _stop_worker(self, s):
        """End the worker and its process group (TERM, grace, KILL); record how."""
        if s.get('proc') is None:
            return 'not_started'
        how = 'exited'
        if s['exit'] is None:
            self._signal_group(s, signal.SIGTERM)
            how = 'terminated'
            if not s['exited'].wait(self.cfg['stop_grace_s']):
                self._signal_group(s, signal.SIGKILL)
                how = 'killed'
                s['exited'].wait(30)
        self._signal_group(s, signal.SIGKILL)      # leftovers of the group (render helpers)
        return how if s['exit'] is not None else 'unconfirmed'

    # --- public RPC ----------------------------------------------------------------------
    def _bridge(self, data):
        if self.closed:
            return dict(ok=False, error='target_closed'), 'target_closed'
        if self.state != 'open' or self.session is None:
            return dict(ok=False, error='no_session'), 'no_session'
        if self.seconds_left() == 0:
            return dict(ok=False, error='deadline_passed', remaining_s=0), 'deadline_passed'
        with self._lock:
            if self.state != 'open' or self.session is None:
                return dict(ok=False, error='no_session'), 'no_session'
            if self.seconds_left() == 0:
                return dict(ok=False, error='deadline_passed', remaining_s=0), 'deadline_passed'
            if self._last is not None and self._last[0] == data and self._last[2] is not None:
                return self._last[2], 'replayed'
            error = self.health_error()
            if error:
                return dict(ok=False, error=error), error
            if self._last is not None and self._last[0] == data:
                before = self._last[1]
            else:
                before = self._send(data)
                self._last = (data, before, None)
            return self._await(data, before)

    def _send(self, data):
        before = base._identity(self._file('response.json'))
        temp = self._file('request.json.front-tmp')
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.replace(temp, self._file('request.json'))
        return before

    def _record(self, entry):
        s = self.session
        if 'kind' not in entry:
            entry['session'] = None if s is None else s['n']
            why = getattr(self._why, 'value', None) if self.case_mode else None
            if why is not None and entry.get('outcome') == 'invalid_request':
                entry['reason'], entry['relay_protocol'] = why[0][:64], bool(why[1])
        super()._record(entry)

    def _record_session(self, op, reply, began, **extra):
        row = dict(time=round(began, 3), kind='session', op=op, outcome='ok' if reply.get('ok') else
                   str(reply.get('error', 'error'))[:64], session=reply.get('session'),
                   wait_s=round(time.time() - began, 3), **extra)
        line = json.dumps(row, allow_nan=False, sort_keys=True, default=str) + '\n'
        with self._state:
            key = f'{op}:{row["outcome"]}'
            self.session_counters[key] = self.session_counters.get(key, 0) + 1
            try:
                with open(self.log_path, 'a', encoding='utf-8') as stream:
                    stream.write(line)
            except OSError:
                self.counters['log_errors'] = self.counters.get('log_errors', 0) + 1

    # --- parameters ---------------------------------------------------------------------
    def check_parameters(self, parameters):
        """``(ok, parameters | reason, infrastructure)`` from the ``params`` helper."""
        try:
            out = subprocess.run(self.cfg['param_argv'], input=json.dumps({'parameters': parameters}).encode(),
                                 capture_output=True, timeout=self.cfg['param_timeout_s'], cwd=self.cfg['log_dir'])
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, 'parameter check could not run: ' + type(exc).__name__, True
        result = None
        for line in out.stdout.decode(errors='replace').splitlines():
            if line.startswith('WB_PARAMS='):
                try:
                    result = json.loads(line[len('WB_PARAMS='):])
                except ValueError:
                    result = None
        if not isinstance(result, dict) or out.returncode != 0:
            return False, 'parameter check failed (exit %s)' % out.returncode, True
        if result.get('infrastructure'):
            return False, str(result.get('reason'))[:300], True
        if result.get('ok') is True and isinstance(result.get('parameters'), dict):
            return True, result['parameters'], False
        return False, str(result.get('reason') or 'invalid parameters')[:500], False

    # --- session operations -------------------------------------------------------------
    def session_op(self, op, args):
        began = time.time()
        if op == 'open':
            reply, extra = self._open(args)
        elif op in ('status', 'close'):
            reply, extra = self._status_or_close(op), {}
        else:
            return None
        self._record_session('session_' + op, reply, began, **extra)
        return reply

    def _open(self, args):
        extra = {}
        if not self._op.acquire(blocking=False):
            return dict(ok=False, error='session_busy'), extra
        try:
            if self.closed:
                return dict(ok=False, error='target_closed'), extra
            self._settle()
            if self.session is not None:
                return dict(ok=False, error='session_open', session=self.session['n'],
                            detail='a session is open; close it first'), extra
            dev = self.dev_left()
            if dev is None:
                return dict(ok=False, error='deadline_not_set'), extra
            m = self.cfg['max_sessions']
            if m is not None and len(self.sessions) >= m:
                return dict(ok=False, error='max_sessions', detail=f'at most {m} sessions'), extra
            if not isinstance(args, dict) or set(args) - {'parameters', 'seconds'}:
                return dict(ok=False, error='invalid_request',
                            detail='body: {"parameters": object or null, "seconds": integer or null}'), extra
            seconds = args.get('seconds')
            seconds = SESSION_MAX_SECONDS if seconds is None else seconds
            extra['seconds_requested'] = seconds
            if type(seconds) is not int or not 1 <= seconds <= SESSION_MAX_SECONDS:
                return dict(ok=False, error='invalid_seconds',
                            detail=f'seconds must be an integer in 1..{SESSION_MAX_SECONDS}'), extra
            effective = min(seconds, int(dev))
            if effective < 1:
                return dict(ok=False, error='deadline_passed', detail='the development deadline has passed'), extra
            parameters = args.get('parameters')
            extra['parameters'] = parameters
            if parameters is not None and not isinstance(parameters, dict):
                return dict(ok=False, error='invalid_parameters',
                            detail='parameters must be a JSON object or null'), extra
            ok, value, infra = self.check_parameters(parameters)
            if not ok:
                return dict(ok=False, error='parameter_check_failed' if infra else 'invalid_parameters',
                            detail=value), extra
            return self._start_session(value, effective, seconds), extra
        finally:
            self._op.release()

    def _start_session(self, parameters, effective, requested, *, raw=None, wait_ready=True):
        """``raw`` (case mode): the exact ``private_target.json`` bytes; ``parameters`` is then not kept.
        ``wait_ready=False`` (case mode, D12.2): answer as soon as the worker started."""
        n = len(self.sessions) + 1
        self.state = 'opening'
        s = dict(n=n, seconds=effective, requested=requested, parameters=None if raw is not None else parameters,
                 exit=None, proc=None, log=os.path.join(self.cfg['log_dir'], f'worker-{n}.log'))
        with self._lock:
            self._last = None
            self._clear_mailbox()
            fd = os.open(self._file('private_target.json'), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(json.dumps(parameters).encode() if raw is None else raw)
            s['t0'] = time.monotonic()                 # the session clock starts with the worker
            s['deadline'] = s['t0'] + effective
            s['started_epoch'] = time.time()
            self.session = s
            try:
                self._start_worker(s)
            except OSError as exc:
                s['start_error'] = type(exc).__name__
                return dict(self._finalize('target_failure', drain=False, holding_lock=True), ok=False,
                            error='target_failure')
            if not wait_ready:
                self.state = 'open'
                return dict(ok=True, session=n, seconds=effective, ready=False)
            while not os.path.lexists(self._file('target_ready.json')):
                if s['exit'] is not None:
                    return dict(self._finalize('target_failure', drain=False, holding_lock=True), ok=False,
                            error='target_failure')
                if self.seconds_left() == 0:
                    return dict(self._finalize('deadline', drain=False, holding_lock=True), ok=False,
                                error='deadline_passed')
                time.sleep(self.cfg['poll_s'])
            s['ready_s'] = round(time.monotonic() - s['t0'], 3)
            self.state = 'open'
        if raw is not None:
            return dict(ok=True, session=n, seconds=effective, ready=True, ready_s=s['ready_s'])
        return dict(ok=True, session=n, seconds=effective, parameters=parameters)

    def _clear_mailbox(self):
        for name in MAILBOX:
            path = self._file(name)
            if os.path.lexists(path):
                os.unlink(path)

    def _self_ended(self):
        """``ended_by`` when the open session ended without a close request, else None."""
        s = self.session
        if self.state != 'open' or s is None:
            return None
        if s['exit'] is not None:
            if (s['exit']['rc'] != 0 or os.path.lexists(self._file('infrastructure_failure.json'))
                    or not os.path.lexists(self._file('target_closed.json'))):
                return 'target_failure'
            dev_end = None if self.deadline is None else self.deadline
            if s['exit']['at'] >= s['deadline'] - 1.0 or (dev_end is not None and s['exit']['at'] >= dev_end - 1.0):
                return 'deadline'
            return 'finish'
        if self.seconds_left() == 0:
            return 'deadline'
        return None

    def _settle(self):
        """Finalize an open session that ended by itself; return its feedback (or None)."""
        ended = self._self_ended()
        return None if ended is None else self._finalize(ended, drain=False)

    def _status_or_close(self, op):
        if not self._op.acquire(blocking=False):
            s = self.session
            if op == 'close':
                return dict(ok=False, error='session_busy')
            return dict(ok=True, state=self.state, session=None if s is None else s['n'])
        try:
            done = self._settle()
            if done is not None:
                return done
            s = self.session
            if op == 'close':
                if s is None or self.state != 'open':
                    return dict(ok=False, error='no_session')
                return self._finalize('closed_by_agent', drain=True)
            if s is not None and self.state == 'open':
                return dict(ok=True, state='open', session=s['n'], seconds=s['seconds'],
                            seconds_left=round(self.seconds_left(), 3), parameters=s['parameters'],
                            sessions_used=len(self.sessions) + 1, max_sessions=self.cfg['max_sessions'])
            dev = self.dev_left()
            return dict(ok=True, state='idle', session=None, sessions_used=len(self.sessions),
                        max_sessions=self.cfg['max_sessions'],
                        development_seconds_left=None if dev is None else round(dev, 3),
                        last=self.sessions[-1] if self.sessions else None)
        finally:
            self._op.release()

    def _finalize(self, ended_by, *, drain, cap=None, holding_lock=False):
        """End the current session (``ended_by`` in :data:`ENDED_BY`), move its files, return the
        filtered feedback. Called with ``self._op`` held (and, from open, ``self._lock``)."""
        s = self.session
        self.state = 'closing'
        detail = dict(ended_by_requested=ended_by, drain=DRAIN[self.task] if drain else None)
        cap = self.cfg['drain_cap_s'] if cap is None else cap
        owned = holding_lock
        locked = owned
        if drain and s['exit'] is None and DRAIN[self.task] != 'none' and not owned:
            # finish the in-flight RPC (if any) before freezing the ledger; no new one starts
            locked = self._lock.acquire(timeout=max(1.0, min(self.seconds_left() + 5.0, cap)))
            detail['in_flight_drained'] = locked
            if locked and DRAIN[self.task] == 'finish' and s['exit'] is None and self.seconds_left() > 0 \
                    and not os.path.lexists(self._file('target_closed.json')):
                detail['host_finish'] = self._host_finish()
                if not detail['host_finish'].get('accepted'):
                    ended_by = 'target_failure'
                elif not s['exited'].wait(min(30.0, max(1.0, self.seconds_left()))):
                    detail['host_finish']['worker_exit_wait'] = 'timeout'
        detail['worker_stop'] = self._stop_worker(s)
        if not locked:
            locked = self._lock.acquire(timeout=30)
            detail['lock_after_stop'] = locked
        try:
            fb = self._collect(s, ended_by, detail)
        finally:
            if locked and not owned:
                self._lock.release()
        return fb

    def _host_finish(self):
        """D12.4: the old host's own ``finish`` op through the mailbox (release c4_d12.D124Ops)."""
        request = dict(op='finish', request_id=uuid.uuid4().hex)
        data = json.dumps(request, sort_keys=True, allow_nan=False).encode()
        try:
            reply, outcome = self._await(data, self._send(data))
        except OSError as exc:
            return dict(accepted=False, outcome='front_error', error=type(exc).__name__)
        ok = isinstance(reply, dict) and (reply.get('finished') is True or reply.get('error') == 'session_closed')
        return dict(accepted=bool(ok), outcome=outcome,
                    finished=reply.get('finished') if isinstance(reply, dict) else None,
                    error=reply.get('error') if isinstance(reply, dict) else None)

    def _collect(self, s, ended_by, detail):
        end = s['exit']['at'] if (s['exit'] is not None and ended_by in ('finish', 'deadline', 'target_failure')
                                   and detail.get('worker_stop') == 'exited') else time.monotonic()
        try:
            ledger = base.read_bounded_json(self._file(LEDGER[self.task]), self.cfg['ledger_max_bytes'])
        except ValueError:
            ledger = None
        if not isinstance(ledger, dict):
            ledger = None
        failure = os.path.lexists(self._file('infrastructure_failure.json'))
        if (failure or ledger is None) and ended_by != 'target_failure':
            detail['ended_by_changed'] = dict(was=ended_by, infrastructure_failure=failure, ledger=ledger is not None)
            ended_by = 'target_failure'
        fb = dict(ok=True, session=s['n'], state='closed', ended_by=ended_by,
                  actions=_int((ledger or {}).get('actions')), resets=_int((ledger or {}).get('resets')),
                  wall_seconds=round(max(0.0, end - s['t0']), 3), seconds=s['seconds'])
        if self.task == 'D12.2':
            fb['cost'] = _number((ledger or {}).get('cost'))
        fb = {k: fb[k] for k in FEEDBACK_KEYS if k in fb}
        directory = os.path.join(self.cfg['sessions_dir'], str(s['n']))
        os.makedirs(directory, exist_ok=False)
        ready_reached = os.path.lexists(self._file('target_ready.json'))
        moved = []
        for name in KEEP:
            if os.path.lexists(self._file(name)):
                os.replace(self._file(name), os.path.join(directory, name))
                moved.append(name)
        self._clear_mailbox()
        tail = None
        try:
            with open(s['log'], 'rb') as stream:
                size = os.fstat(stream.fileno()).st_size
                stream.seek(max(0, size - self.cfg['worker_log_tail']))
                data = stream.read(self.cfg['worker_log_tail'])
            with open(os.path.join(directory, 'worker.log.tail'), 'wb') as out:
                out.write(data)
            tail = dict(bytes=size, copied=len(data))
            os.unlink(s['log'])
        except OSError as exc:
            tail = dict(error=type(exc).__name__)
        record = dict(session=s['n'], seconds=s['seconds'], seconds_requested=s['requested'],
                      parameters=s['parameters'], ended_by=ended_by, started_epoch=s.get('started_epoch'),
                      ready_s=s.get('ready_s'), wall_seconds=fb['wall_seconds'],
                      worker_exit=None if s['exit'] is None else dict(rc=s['exit']['rc'],
                                                                      at_s=round(s['exit']['at'] - s['t0'], 3)),
                      start_error=s.get('start_error'), detail=detail, moved=moved, worker_log=tail,
                      ledger=ledger, infrastructure_failure=failure)
        if self.case_mode:
            record.update(mode='case', ready_reached=ready_reached, ready_seen_s=s.get('ready_seen_s'),
                          started_monotonic=s.get('t0'), deadline_monotonic=s.get('deadline'))
            self.last_record = record
        for name, value in (('feedback.json', fb), ('session.json', record)):
            with open(os.path.join(directory, name), 'w', encoding='utf-8') as out:
                json.dump(value, out, indent=1, sort_keys=True, default=str)
        self.sessions.append(fb)
        self._last = None
        self.session = None
        self.state = 'idle'
        return dict(fb)

    # --- case mode ------------------------------------------------------------------------
    def _read_case(self):
        """The bytes of ``case_file`` (regular file, no link, bounded) and that they are a JSON object."""
        fd = os.open(self.cfg['case_file'], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('case file is not a regular file')
            raw = stream.read(BODY_MAX + 1)
        if len(raw) > BODY_MAX:
            raise ValueError('case file too large')
        if not isinstance(json.loads(raw, parse_constant=base._reject_constant), dict):
            raise ValueError('case file is not a JSON object')
        return raw

    def open_case(self):
        began = time.time()
        if not self._op.acquire(timeout=30):
            return 409, dict(ok=False, error='session_busy')
        try:
            if self.case_opened:
                return 409, dict(ok=False, error='case_already_opened')
            if self.closed:
                return 409, dict(ok=False, error='target_closed')
            self.case_opened = True
            try:
                raw = self._read_case()
            except (OSError, ValueError) as exc:
                return 200, dict(ok=False, error='case_file_invalid', detail=type(exc).__name__)
            seconds = self.cfg['case_seconds']
            reply = self._start_session(None, seconds, seconds, raw=raw, wait_ready=self.task != 'D12.2')
        finally:
            self._op.release()
        self._record_session('control_open_case', reply, began)
        return 200, reply

    def _wait_ready_d122(self):
        """HT:279-286: before the ledger is read, wait (on the case clock) for ``target_ready.json``."""
        s = self.session
        if s is None or s.get('ready_s') is not None:
            return
        while not os.path.lexists(self._file('target_ready.json')):
            if s['exit'] is not None or self.seconds_left() == 0:
                return
            time.sleep(self.cfg['poll_s'])
        s['ready_seen_s'] = round(time.monotonic() - s['t0'], 3)

    def close_case(self):
        # ``closed`` is set after the drain: the D12.4 host ``finish`` must still reach the worker
        # (``health_error`` answers ``target_closed`` once it is set). New requests are refused
        # during the drain anyway: ``_finalize`` leaves the ``open`` state first.
        began = time.time()
        if not self._op.acquire(timeout=900):
            self.closed = True
            return 200, dict(ok=True, closed=True, finalized=None, record=None, error='session_busy')
        try:
            if self.task == 'D12.2' and self.state == 'open':
                self._wait_ready_d122()
            fb = self._settle()
            if fb is None and self.session is not None and self.state == 'open':
                fb = self._finalize('closed_by_harness', drain=True, cap=self.cfg['harness_drain_cap_s'])
        finally:
            self.closed = True
            self._op.release()
        if fb is not None:
            self._record_session('control_close', fb, began)
        return 200, dict(ok=True, closed=True, finalized=fb, record=self.last_record, sessions=len(self.sessions))

    # --- control --------------------------------------------------------------------------
    def control(self, op, args):
        if self.case_mode and op == 'open_case':
            return self.open_case()
        if self.case_mode and op == 'close':
            return self.close_case()
        if op == 'status':
            with self._state:
                counters = dict(self.counters)
                session_counters = dict(self.session_counters)
            s = self.session
            dev = self.dev_left()
            return 200, dict(ok=True, ready=True, worker_alive=self.worker_alive(), closed=self.closed,
                             target_closed=os.path.lexists(self._file('target_closed.json')),
                             infrastructure_failure=os.path.lexists(self._file('infrastructure_failure.json')),
                             deadline_set=self.deadline is not None, seconds_left=dev, counters=counters,
                             session_counters=session_counters, state=self.state,
                             session=None if s is None else s['n'], sessions=len(self.sessions),
                             ended_by=[f['ended_by'] for f in self.sessions], max_sessions=self.cfg['max_sessions'],
                             **({'mode': 'case', 'case_opened': self.case_opened,
                                 'target_ready': os.path.lexists(self._file('target_ready.json'))}
                                if self.case_mode else {}))
        if op == 'set_deadline':
            value = args.get('remaining_s') if isinstance(args, dict) else None
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                    or value < 0):
                return 400, dict(ok=False, error='remaining_s must be a finite number >= 0')
            with self._state:
                deadline = time.monotonic() + float(value)
                if self.deadline is not None and deadline > self.deadline:
                    return 409, dict(ok=False, error='deadline may only move earlier', seconds_left=self.dev_left())
                self.deadline = deadline
            return 200, dict(ok=True, seconds_left=self.dev_left())
        if op == 'close':
            # as in close_case: ``closed`` is set after the drain, so that the D12.4
            # host ``finish`` still reaches the worker; ``_finalize`` leaves the ``open`` state first.
            began = time.time()
            if not self._op.acquire(timeout=900):
                self.closed = True
                return 200, dict(ok=True, closed=True, finalized=None, error='session_busy')
            try:
                fb = self._settle()
                if fb is None and self.session is not None and self.state == 'open':
                    fb = self._finalize('closed_by_harness', drain=True, cap=self.cfg['harness_drain_cap_s'])
            finally:
                self.closed = True
                self._op.release()
            if fb is not None:
                self._record_session('control_close', fb, began)
            return 200, dict(ok=True, closed=True, finalized=fb, sessions=len(self.sessions))
        return 404, None


def make_server(front):
    """:func:`c4_target_front.make_server` plus the public ``session/<op>`` routes."""
    cfg = front.cfg
    rpc_path = f'/{cfg["public_token"]}/rpc'.encode()
    session_prefix = f'/{cfg["public_token"]}/session/'.encode()
    control_token = cfg['control_token'].encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = cfg['read_timeout_s']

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

        def _json(self, body):
            if not body.strip():
                return True, {}
            try:
                return True, json.loads(body, parse_constant=base._reject_constant)
            except (ValueError, UnicodeError, RecursionError):
                return False, None

        def do_POST(self):
            try:
                path = self.path.encode('utf-8', 'surrogateescape')
                if hmac.compare_digest(path, rpc_path):
                    body = self._body(cfg['request_max_bytes'])
                    if body is not None:
                        self._send(200, front.handle(body))
                elif front.case_mode and path.startswith(session_prefix):
                    self._send(404)                    # case mode: no public session endpoints
                elif path.startswith(session_prefix) and hmac.compare_digest(path[:len(session_prefix)],
                                                                             session_prefix):
                    op = path[len(session_prefix):].decode('ascii', 'replace')
                    if op not in ('open', 'status', 'close'):
                        self._send(404)
                        return
                    body = self._body(BODY_MAX)
                    if body is None:
                        return
                    ok, args = self._json(body)
                    reply = front.session_op(op, args) if ok else dict(ok=False, error='invalid_request',
                                                                         detail='malformed json')
                    self._send(200, json.dumps(reply, allow_nan=False, default=str).encode())
                elif path.startswith(b'/control/') and base.is_loopback(self.client_address[0]) and \
                        hmac.compare_digest(self.headers.get('X-WB-Control', '').encode('utf-8', 'surrogateescape'),
                                            control_token):
                    body = self._body(BODY_MAX)
                    if body is None:
                        return
                    ok, args = self._json(body)
                    if not ok:
                        self._send(400)
                        return
                    code, reply = front.control(self.path[len('/control/'):], args)
                    self._send(code, b'' if reply is None else json.dumps(reply, default=str).encode())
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


# --------------------------------------------------------------------------- parameter helper
def check_parameters(task, src, parameters):
    """The release's ``d12_protocol.original_parameters`` / ``validate_parameters`` on the public
    package: field keys and originals from the public ``field_contract.json`` of the task module
    (the file the release's ``task_contract`` reads), then the task's public check
    (``validate`` for D12.2/D12.4, ``properties`` otherwise)."""
    import importlib
    try:
        from caesrbench.tasks.c4_common.field_contract import load_contract
        module_name = MODULES[task]
        module = importlib.import_module('caesrbench.tasks.' + module_name + '.parameters')
        contract = load_contract(os.path.join(src, 'caesrbench/tasks', module_name, 'field_contract.json'))
        fields = list(contract.fields.values())
        check = getattr(module, {'D12.2': 'validate', 'D12.4': 'validate'}.get(task, 'properties'))
    except Exception as exc:  # noqa: BLE001 - the helper itself is broken: infrastructure
        return dict(ok=False, infrastructure=True, reason=f'{type(exc).__name__}: {exc}'[:300])
    try:
        if parameters is None:
            parameters = {f['binding']['key']: f['original'] for f in fields}
        if not isinstance(parameters, dict) or set(parameters) != {f['binding']['key'] for f in fields}:
            raise ValueError('Specify exactly the three public parameter keys')
        if any(type(v) not in (int, float) or abs(v) > 1e308 or not math.isfinite(v) for v in parameters.values()):
            raise ValueError('Parameters must be finite real numbers')
        check(parameters)
    except Exception as exc:  # noqa: BLE001 - a refusal, with the task's own message
        return dict(ok=False, reason=str(exc)[:500] or type(exc).__name__, error_type=type(exc).__name__)
    return dict(ok=True, parameters=dict(parameters))


def params_main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--task', required=True, choices=sorted(MODULES))
    a = ap.parse_args(argv)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'      # inherited by any child (mujoco's glfw probe)
    sys.dont_write_bytecode = True
    sys.path[:0] = [a.src]
    request = json.loads(sys.stdin.buffer.read(BODY_MAX + 1))
    out = check_parameters(a.task, a.src, request.get('parameters'))
    print('WB_PARAMS=' + json.dumps(out, allow_nan=False, default=str), flush=True)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['params']:
        return params_main(argv[1:])
    parser = argparse.ArgumentParser(description='D12 rehearsal-target front end')
    sub = parser.add_subparsers(dest='command', required=True)
    serve = sub.add_parser('serve')
    serve.add_argument('--config', required=True)
    control = sub.add_parser('control')
    control.add_argument('--config', required=True)
    control.add_argument('op')
    control.add_argument('args', nargs='?', default='{}')
    control.add_argument('--timeout', type=float, default=30)
    a = parser.parse_args(argv)
    if a.command == 'control':
        cfg = base.load_config(a.config)
        code, reply = base.control_call(cfg, a.op, json.loads(a.args), timeout=a.timeout)
        print(json.dumps(dict(status=code, reply=reply)))
        return 0 if code == 200 else 1
    server = make_server(SessionFront(load_config(a.config)))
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
