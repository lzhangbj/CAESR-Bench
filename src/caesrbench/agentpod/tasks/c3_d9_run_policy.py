#!/usr/bin/env python3
"""Development trial runs of a D9 policy program (delivered as /public/run_policy.py).

A script the agent runs itself, in its own container, against the standing development
simulator. It returns no score and sees exactly what the agent sees when it drives the
simulator by hand (the simulator front end filters every reply).

    python3 /public/run_policy.py run   [DIR=/work/submission] [--case dev_k] [--max-steps N]
    python3 /public/run_policy.py start [DIR=/work/submission] [--case dev_k] [--max-steps N]
    python3 /public/run_policy.py status
    python3 /public/run_policy.py stop

``run`` waits and prints one JSON result; ``start`` runs the same thing detached (state under
/work/.run_policy/) and returns at once; ``status`` prints running/finished, steps so far and,
when finished, the result; ``stop`` stops the run and its policy process. One run at a time:
``run``/``start`` while a run is active are refused. Each run starts a new policy process
(``DIR/submission.json`` ``command``, ``/submission/`` mapped to DIR) with an empty working
directory, on the current episode state, or after ``reset(case=dev_k)`` with ``--case``.

Protocol and limits are those of final evaluation (``c3_common/wave1_policy_outer.run_case``
with ``current_state=True`` plus ``c3_common/policy_bridge.py``): ``init`` with the public
case file (reply exactly ``{"ready": true}``), ``act`` with the observation (camera arrays as
``.npy`` descriptors), reply ``{"action": {...}}``, ``{"action": [..]}`` (a batch of 1..
``batch_max_actions``) or ``{"stop": true}``; one JSON line of at most 16 KiB per reply; init
60 s, callback 10 s, policy lifetime 1200 s (``budget.json`` ``policy_limits``), also bounded
by the development deadline; the terminal notification (``{"op": "terminal", ...}``, ack
``{"ack": true}``) after a non-fault stop; ``end_episode`` (in development a report, not a
freeze). Only public simulator operations are used (observe, reset, step, execute,
end_episode, get_time); a ``__`` operation is never sent.

Task options and where they are published:
- batch cap: ``interface.json`` / ``contract.json`` ``batch_max_actions``;
- batches allowed and the terminal notification: published only as prose (INTERFACE.md:
  "returns one action, a list bounded by interface.json.batch_max_actions, or None. Optional
  on_terminal(observation,result,stop_reason) is notification only"); not machine-readable in
  any public file. The values below are what every D9 task module sets through
  ``d9_shared.configure`` (``POLICY_ALLOW_BATCHED_ACTIONS=True``,
  ``POLICY_TERMINAL_NOTIFICATION=True``), which the evaluation driver reads at run time.

Module search path: the policy process gets the evaluation's module search
path, not the agent's. ``python``/``python3`` resolve, for the policy process and its children
only, to launchers in ``RUN/bin`` (first on its ``PATH``) of the same form as the evaluation's
``/opt/caesrbench/policy/bin/python{,3}`` (``c3_policy_eval.launcher``) with ``PYTHONPATH``
``/public/sdk:/public:RUN/work:DIR`` (the evaluation's ``/work`` is the policy Pod's empty working
directory, its ``/submission`` the submission); the agent's ``/work`` is not on it. Inherited
``PYTHON*`` variables are dropped (the evaluation's policy process has only ``PYTHONHOME`` and
``PYTHONPATH``, both from its launcher), ``HOME`` is ``RUN/work/home`` (the evaluation's
``/work/home``, empty) and ``PYTHONDONTWRITEBYTECODE=1`` is kept (DIR is writable here, read-only
in evaluation). The result records ``pythonpath``; a ``command`` that names
``/opt/caesrbench/runtime/`` (the development container's launchers, absent from the
evaluation's policy Pod) runs as written with a ``warnings`` entry.

Result statuses: ``stopped`` (the policy returned stop), ``world_terminal``, ``policy_fault``
(``fault.kind``: ``policy_timeout``, ``policy_crash``, ``policy_protocol_error``; with the
policy's stderr tail), ``max_steps``, ``user_stop``, ``deadline`` (development deadline),
``simulator_error`` (a simulator reply that is not a policy matter, e.g. the episode changed
under the run because something else acted; the run is not meaningful then).
Standard library plus numpy and the public SDK in this directory; no other imports.
"""
import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STATE = Path(os.environ.get('WB_RUN_POLICY_STATE', '/work/.run_policy'))
REPLY_BYTES = 16384
STDERR_TAIL = 8192
STDERR_LOG_BYTES = 1 << 20
DEFAULT_LIMITS = {'init_s': 60.0, 'callback_s': 10.0, 'lifetime_s': 1200.0}
BATCHES_ALLOWED = True           # d9_shared.configure: POLICY_ALLOW_BATCHED_ACTIONS (prose in INTERFACE.md)
TERMINAL_NOTIFICATION = True     # d9_shared.configure: POLICY_TERMINAL_NOTIFICATION (prose in INTERFACE.md)
NORMAL = ('stopped', 'world_terminal', 'policy_fault', 'max_steps', 'user_stop', 'deadline')
# The policy process's interpreter: the development launcher's PYTHONHOME and
# LD_LIBRARY_PATH (tasks_c3.PYTHON_WRAPPER), exec of the same interpreter. The two WB_RUN_POLICY_*
# variables exist only so that unit tests can substitute a host Python; the defaults are these.
INTERPRETER = os.environ.get('WB_RUN_POLICY_INTERPRETER') or '/opt/python/bin/python'
PYTHONHOME = os.environ.get('WB_RUN_POLICY_PYTHONHOME') or '/opt/python'
LD_LIBRARY_PATH = '/opt/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu'
LAUNCHER_NAMES = ('python', 'python3')     # c3_policy_eval.policy_mounts: /opt/caesrbench/policy/bin/<name>
DEV_ONLY_PREFIX = '/opt/caesrbench/runtime/'     # mounted in the development container only


class PolicyFault(RuntimeError):
    def __init__(self, message, *, kind='policy_protocol_error', stderr='', exit_code=None):
        super().__init__(message)
        self.kind, self.stderr, self.exit_code = kind, stderr[-STDERR_TAIL:], exit_code


class PolicyStopped(Exception):
    pass


class SimulatorError(RuntimeError):
    pass


class Deadline(Exception):
    pass


# ------------------------------------------------------------------------------------ public files
def options(public=HERE):
    interface = json.loads((Path(public) / 'interface.json').read_text())
    limits = dict(DEFAULT_LIMITS)
    try:
        published = json.loads((Path(public) / 'budget.json').read_text()).get('policy_limits') or {}
        limits.update({k: float(published[k]) for k in DEFAULT_LIMITS if k in published})
    except (OSError, ValueError):
        pass
    cap = int(interface.get('batch_max_actions') or 1)
    return {'batch_max_actions': cap if BATCHES_ALLOWED else 1, 'terminal_notification': TERMINAL_NOTIFICATION,
            'limits': limits}


def read_command(directory):
    directory = Path(directory).resolve()
    meta = json.loads((directory / 'submission.json').read_text())
    cmd = meta.get('command') if isinstance(meta, dict) else None
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and c for c in cmd):
        raise ValueError('submission.json needs a command list (see submission_example.json)')
    return [str(directory) + c[len('/submission'):] if c == '/submission' or c.startswith('/submission/') else c
            for c in cmd]


def trial_pythonpath(work, submission, public=HERE):
    """The evaluation launcher's ``/public/sdk:/public:/work:/submission`` mapped to this trial:
    its ``/work`` is the trial's empty working directory, its ``/submission`` the trial's DIR. (The
    evaluation launcher also lists ``/work/submission``, which in the policy Pod is an empty
    directory under the empty ``/work``: here that is ``RUN/work/submission``, never created.)"""
    paths = [str(Path(public) / 'sdk'), str(Path(public)), str(work), str(submission)]
    for p in paths:
        if ':' in p:
            raise ValueError('a path on the policy module search path contains ":": %s' % p)
    return paths


def _sh_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def launcher_text(pythonpath, *, interpreter=INTERPRETER, pythonhome=PYTHONHOME, libs=LD_LIBRARY_PATH):
    """Same form as ``c3_policy_eval.launcher`` (the evaluation's policy ``python3``)."""
    return ('#!/bin/sh\n'
            'export PYTHONHOME=%s\n'
            'export PYTHONPATH=%s\n'
            'export LD_LIBRARY_PATH=%s\n'
            'exec %s "$@"\n') % (_sh_quote(pythonhome), _sh_quote(':'.join(pythonpath)), _sh_quote(libs),
                                 _sh_quote(interpreter))


def write_launchers(bin_dir, pythonpath):
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    text = launcher_text(pythonpath)
    for name in LAUNCHER_NAMES:
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)


def policy_env(base, *, bin_dir, pythonpath, home):
    """The policy process's environment: ``base`` without any ``PYTHON*`` variable, then what the
    evaluation's policy process inherits from its launcher (PYTHONHOME, PYTHONPATH, LD_LIBRARY_PATH),
    the trial launchers first on PATH, HOME mapped, and no bytecode writing (DIR is writable here)."""
    env = {k: v for k, v in base.items() if not k.startswith('PYTHON')}
    env['PATH'] = str(bin_dir) + (':' + base['PATH'] if base.get('PATH') else '')
    env.update(PYTHONHOME=PYTHONHOME, PYTHONPATH=':'.join(pythonpath), LD_LIBRARY_PATH=LD_LIBRARY_PATH,
               HOME=str(home), PYTHONDONTWRITEBYTECODE='1')
    return env


def command_warnings(command):
    if any(DEV_ONLY_PREFIX in c or c == DEV_ONLY_PREFIX.rstrip('/') for c in command):
        return ['command names %s, which exists only in your development container: the evaluation\'s policy '
                'machine has no %s, so this entry point fails there. Use "python3" (as in '
                'submission_example.json).' % (DEV_ONLY_PREFIX + '...', DEV_ONLY_PREFIX.rstrip('/'))]
    return []


def _plain(value):
    """JSON-safe copy (numpy values from the SDK decoder become lists/numbers)."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if hasattr(value, 'tolist'):
        return value.tolist()
    return value


# ------------------------------------------------------------------------------------ policy process
def materialize(observation, directory):
    """``policy_bridge.materialize``: camera arrays -> read-only .npy files and descriptors."""
    import numpy as np
    directory.mkdir(parents=True, exist_ok=True)
    result = {}
    for key, value in observation.items():
        if key == 'cameras':
            result[key] = {}
            for camera, data in value.items():
                result[key][camera] = {}
                for field, array in data.items():
                    if isinstance(array, np.ndarray):
                        path = directory / (camera + '_' + field + '.npy')
                        temporary = directory / ('.sensor-' + uuid.uuid4().hex + '.npy')
                        np.save(temporary, array, allow_pickle=False)
                        temporary.chmod(0o444)
                        temporary.replace(path)
                        result[key][camera][field] = {'path': str(path), 'dtype': str(array.dtype),
                                                      'shape': list(array.shape)}
                    else:
                        result[key][camera][field] = _plain(array)
        else:
            result[key] = _plain(value)
    return result


def strict_object(raw):
    """``wave1_policy_outer._strict_object``."""
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError('duplicate JSON key')
            out[key] = value
        return out
    if len(raw) > REPLY_BYTES or not raw.endswith(b'\n') or raw.count(b'\n') != 1:
        raise PolicyFault('expected one bounded JSON line')

    def constant(v):
        raise ValueError(v)
    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=constant)
    except ValueError as exc:
        raise PolicyFault('malformed policy reply: %s' % exc)
    if not isinstance(value, dict):
        raise PolicyFault('policy reply must be an object')
    return value


class Policy:
    """The policy process and its JSON-line pipes (``policy_bridge.py`` and the outer ``Mailbox``)."""

    def __init__(self, command, *, cwd, observation_dir, stderr_log, stop_file=None, env=None):
        self.observation_dir, self.stop_file = Path(observation_dir), stop_file
        self.stderr_tail = bytearray()
        self.stderr_log = open(stderr_log, 'ab')
        self.stderr_logged = 0
        self.child = subprocess.Popen(command, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, start_new_session=True, bufsize=0, env=env)
        for stream in (self.child.stdin, self.child.stdout, self.child.stderr):
            os.set_blocking(stream.fileno(), False)
        self.pending = b''
        self.outstanding = False

    @property
    def pid(self):
        return self.child.pid

    def _drain_stderr(self):
        for _ in range(16):
            try:
                data = os.read(self.child.stderr.fileno(), 4096)
            except BlockingIOError:
                break
            except OSError:
                break
            if not data:
                break
            self.stderr_tail.extend(data)
            del self.stderr_tail[:-STDERR_TAIL]
            if self.stderr_logged < STDERR_LOG_BYTES:
                part = data[:STDERR_LOG_BYTES - self.stderr_logged]
                self.stderr_log.write(part)
                self.stderr_log.flush()
                self.stderr_logged += len(part)

    def _check_stop(self):
        self._drain_stderr()
        if self.stop_file is not None and Path(self.stop_file).exists():
            raise PolicyStopped('user_stop')

    def _crash(self, message):
        code = self.child.poll()
        if code is None:
            try:
                code = self.child.wait(timeout=.1)
            except subprocess.TimeoutExpired:
                pass
        self._drain_stderr()
        return PolicyFault(message, kind='policy_crash', stderr=self.stderr_text(), exit_code=code)

    def stderr_text(self):
        return bytes(self.stderr_tail).decode('utf-8', errors='replace')

    def request(self, payload, timeout_s):
        deadline = time.monotonic() + timeout_s
        late = PolicyFault('policy reply late (> %.1f s)' % timeout_s, kind='policy_timeout')
        if self.outstanding:     # a request interrupted by stop: its reply is read and discarded first
            self._read_line(deadline, late)
            self.outstanding = False
        if 'observation' in payload:
            payload = dict(payload, observation=materialize(payload['observation'], self.observation_dir))
        try:
            wire = (json.dumps(payload, allow_nan=False) + '\n').encode()
        except ValueError as exc:
            raise SimulatorError('observation not JSON-encodable: %s' % exc)
        view = memoryview(wire)
        while view:
            self._check_stop()
            if time.monotonic() >= deadline:
                raise late
            try:
                count = os.write(self.child.stdin.fileno(), view)
            except BlockingIOError:
                time.sleep(.001)
                continue
            except (BrokenPipeError, OSError):
                raise self._crash('Policy stdin closed')
            view = view[count:]
        self.outstanding = True
        line = self._read_line(deadline, late)
        self.outstanding = False
        return strict_object(line + b'\n')

    def _read_line(self, deadline, late):
        while b'\n' not in self.pending:
            self._check_stop()
            if time.monotonic() >= deadline:
                raise late
            try:
                block = os.read(self.child.stdout.fileno(), REPLY_BYTES + 1 - len(self.pending))
            except BlockingIOError:
                if self.child.poll() is not None:     # exited; a reply it wrote is read first
                    try:
                        block = os.read(self.child.stdout.fileno(), REPLY_BYTES + 1 - len(self.pending))
                    except BlockingIOError:
                        block = b''
                    if not block:
                        raise self._crash('Policy exited')
                else:
                    time.sleep(.001)
                    continue
            if not block:
                raise self._crash('Policy stdout closed')
            self.pending += block
            if len(self.pending) > REPLY_BYTES:
                raise PolicyFault('Policy stdout bound', stderr=self.stderr_text())
        line, self.pending = self.pending.split(b'\n', 1)
        if self.pending:
            raise PolicyFault('Unsolicited extra policy stdout', stderr=self.stderr_text())
        try:
            extra = os.read(self.child.stdout.fileno(), REPLY_BYTES)
        except BlockingIOError:
            extra = b''
        if extra:
            raise PolicyFault('Unsolicited extra policy stdout', stderr=self.stderr_text())
        return line

    def close(self):
        try:
            os.killpg(self.child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        self._drain_stderr()
        for stream in (self.child.stdin, self.child.stdout, self.child.stderr):
            try:
                stream.close()
            except OSError:
                pass
        self.stderr_log.close()


# ------------------------------------------------------------------------------------ one run
class Sim:
    """Public simulator calls through the SDK (identity fields added by ``c3_client``)."""

    def __init__(self, client):
        self.client, self.time_left = client, None
        self.calls = {}

    def __call__(self, op, **fields):
        if op.startswith('_'):
            raise SimulatorError('private operation refused by run_policy.py')
        self.calls[op] = self.calls.get(op, 0) + 1
        try:
            reply = self.client.rpc.call(op, **fields)
        except Exception as exc:  # noqa: BLE001 -- transport/SDK failures are simulator errors
            raise SimulatorError('%s failed: %s: %s' % (op, type(exc).__name__, str(exc)[:300]))
        if not isinstance(reply, dict):
            raise SimulatorError('%s: reply is not an object' % op)
        if isinstance(reply.get('time_left_s'), (int, float)):
            self.time_left = (float(reply['time_left_s']), time.monotonic())
        code = (reply.get('error') or {}).get('code')
        if code in ('deadline_passed', 'development_budget'):
            raise Deadline(code)
        if code == 'simulator_failure':
            raise SimulatorError((reply['error'].get('message') or 'simulator failure')[:500])
        return reply

    def dev_deadline(self):
        if self.time_left is None:
            return float('inf')
        left, at = self.time_left
        return at + left


def run_case(sim, opts, command, run_dir, *, case=None, max_steps=None, stop_file=None, progress=None, env=None):
    """``wave1_policy_outer.run_case(current_state=True)`` over the public SDK; returns the result."""
    limits = opts['limits']
    callback_s = limits['callback_s']
    report = {'status': 'starting', 'case': case, 'max_steps': max_steps, 'command': command, 'callbacks': 0,
              'limits': limits, 'batch_max_actions': opts['batch_max_actions']}
    if opts['terminal_notification']:
        report['terminal_notification_delivered'] = False
    callbacks, terminal, observation, episode, policy = [], None, None, None, None
    started = time.monotonic()

    def lifetime_deadline():
        return min(started + limits['lifetime_s'], sim.dev_deadline())

    def write_progress():
        if progress is not None:
            tick = observation.get('tick') if isinstance(observation, dict) else None
            progress({'state': 'running', 'callbacks': len(callbacks), 'tick': tick,
                      'steps': (tick - report['start_tick']) if tick is not None and 'start_tick' in report else 0,
                      'elapsed_s': round(time.monotonic() - started, 3), 'policy_pid': policy and policy.pid})
    try:
        try:
            if case is not None:
                response = sim('reset', case=case)
                if not response.get('ok'):
                    raise SimulatorError('reset refused: %s' % json.dumps(_plain(response.get('error'))))
                started = time.monotonic()
            response = sim('observe')
            if not response.get('ok'):
                raise SimulatorError('observe refused: %s' % json.dumps(_plain(response.get('error'))))
            case_file = response.get('case_file') or {'name': case}
            observation = response['observation']
            episode = observation['episode_id']
            report['start_tick'] = observation['tick']
            report['from_initial_state'] = observation['tick'] == 0
            init_deadline = started + limits['init_s']
            policy = Policy(command, cwd=run_dir / 'work', observation_dir=run_dir / 'observation',
                            stderr_log=run_dir / 'policy-stderr.log', stop_file=stop_file, env=env)
            write_progress()
            remaining = min(init_deadline, lifetime_deadline()) - time.monotonic()
            if remaining <= 0:
                raise PolicyFault('initialization deadline expired', kind='policy_timeout')
            reply = policy.request({'op': 'init', 'public_root': str(HERE), 'case': _plain(case_file), 'seed': 0},
                                   remaining)
            if reply != {'ready': True}:
                raise PolicyFault('init must answer exactly {"ready": true}')
            report['initialization_s'] = round(time.monotonic() - started, 3)
            while True:
                if max_steps is not None and observation['tick'] - report['start_tick'] >= max_steps:
                    report['status'] = 'max_steps'
                    break
                if sim.dev_deadline() <= time.monotonic():
                    raise Deadline('development deadline')
                remaining = lifetime_deadline() - time.monotonic()
                if remaining <= 0:
                    raise PolicyFault('policy lifetime exhausted', kind='policy_timeout')
                began = time.monotonic()
                reply = policy.request({'op': 'act', 'observation': observation}, min(callback_s, remaining))
                callbacks.append(time.monotonic() - began)
                report['callbacks'] = len(callbacks)
                if callbacks[-1] > callback_s:
                    raise PolicyFault('policy reply late (> %.1f s)' % callback_s, kind='policy_timeout')
                if reply.get('stop') is True:
                    report['status'] = 'stopped'
                    break
                if set(reply) != {'action'}:
                    raise PolicyFault('act must answer {"action": ...} or {"stop": true}')
                action = reply['action']
                guard = dict(episode_id=observation['episode_id'], expected_tick=observation['tick'])
                if isinstance(action, list):
                    if opts['batch_max_actions'] <= 1 or not 1 <= len(action) <= opts['batch_max_actions']:
                        raise PolicyFault('invalid action batch length or batching unsupported')
                    extra = {'run_remaining': max_steps - (observation['tick'] - report['start_tick'])} \
                        if max_steps is not None else {}
                    response = sim('execute', actions=action, **guard, **extra)
                else:
                    response = sim('step', action=action, **guard)
                if not response.get('ok'):
                    error = response.get('error') or {}
                    if error.get('code') == 'invalid_action':
                        raise PolicyFault('invalid action: %s' % error.get('message'))
                    if error.get('code') in ('episode_terminal', 'stage_timeout') and response.get('terminal') is not None:
                        terminal = response['terminal']
                        report['status'] = 'deadline' if error.get('code') == 'stage_timeout' else 'world_terminal'
                        break
                    raise SimulatorError('%s refused: %s' % ('execute' if isinstance(action, list) else 'step',
                                                             json.dumps(_plain(error))))
                if response.get('observation') is not None:
                    observation = response['observation']
                write_progress()
                if response.get('terminal') is not None:
                    terminal = response['terminal']
                    report['status'] = 'deadline' if response.get('stop_reason') == 'stage_timeout' else 'world_terminal'
                    break
                observation = response.get('observation') or response['observations'][-1]
        except PolicyStopped:
            report['status'] = 'user_stop'
        except PolicyFault as exc:
            report['status'] = 'policy_fault'
            report['fault'] = {'kind': exc.kind, 'message': str(exc), 'stderr': exc.stderr or (
                policy.stderr_text() if policy else ''), 'exit_code': exc.exit_code}
        except Deadline as exc:
            report['status'] = 'deadline'
            report['deadline'] = str(exc)
        finally:
            if (opts['terminal_notification'] and policy is not None and observation is not None
                    and report['status'] not in ('policy_fault', 'starting', 'deadline')):
                policy.stop_file = None
                remaining = min(callback_s, lifetime_deadline() - time.monotonic())
                if remaining > 0:
                    try:
                        if terminal is None:
                            terminal = sim('end_episode').get('terminal')
                        ack = policy.request({'op': 'terminal', 'observation': observation, 'result': _plain(terminal),
                                              'stop_reason': report['status']}, remaining)
                        report['terminal_notification_delivered'] = ack == {'ack': True}
                    except Exception as exc:  # noqa: BLE001 -- reported, never changes physics
                        report['terminal_notification_delivered'] = False
                        report['terminal_notification_error'] = str(exc)[:500]
            if policy is not None:
                policy.close()
                report['policy_exit_code'] = policy.child.returncode
        report['elapsed_policy_s'] = round(time.monotonic() - started, 3)
        if callbacks:
            report['timing'] = {'init_s': report.get('initialization_s'), 'callbacks': len(callbacks),
                                'slowest_callback_s': round(max(callbacks), 4),
                                'median_callback_s': round(sorted(callbacks)[len(callbacks) // 2], 4)}
        else:
            report['timing'] = {'init_s': report.get('initialization_s'), 'callbacks': 0}
        if episode is not None and report['status'] != 'deadline':
            ended = sim('end_episode')
            if not ended.get('ok') and ended.get('terminal') is None:
                raise SimulatorError('end_episode refused: %s' % json.dumps(_plain(ended.get('error'))))
            if terminal is None:
                terminal = ended.get('terminal')
    except SimulatorError as exc:
        report['status'] = 'simulator_error'
        report['error'] = str(exc)[:1000]
    except Deadline as exc:
        report['status'] = 'deadline'
        report['deadline'] = str(exc)
    report['terminal'] = _plain(terminal)
    tick = (terminal or {}).get('tick') if isinstance(terminal, dict) else None
    if tick is None and isinstance(observation, dict):
        tick = observation.get('tick')
    report['episode_tick'] = tick
    if tick is not None and 'start_tick' in report:
        report['executed_steps'] = tick - report['start_tick']
    report['simulator_calls'] = sim.calls
    return report


# ------------------------------------------------------------------------------------ commands
def _lock():
    STATE.mkdir(parents=True, exist_ok=True)
    fd = os.open(STATE / 'lock', os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _write(path, value):
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True, default=str) + '\n')
    tmp.replace(path)


def _new_run(args):
    command = read_command(args.dir)
    run_id = time.strftime('%Y%m%dT%H%M%S', time.gmtime()) + '-' + uuid.uuid4().hex[:6]
    run_dir = STATE / 'runs' / run_id
    directory = Path(args.dir).resolve()
    pythonpath = trial_pythonpath(run_dir / 'work', directory)
    (run_dir / 'work' / 'home').mkdir(parents=True)
    write_launchers(run_dir / 'bin', pythonpath)
    config = {'run_id': run_id, 'dir': str(directory), 'command': command, 'case': args.case,
              'max_steps': args.max_steps, 'run_dir': str(run_dir), 'pythonpath': pythonpath,
              'launcher_dir': str(run_dir / 'bin'), 'warnings': command_warnings(command)}
    _write(run_dir / 'config.json', config)
    for w in config['warnings']:
        print('run_policy.py WARNING: ' + w, file=sys.stderr)
    return config


def execute(config):
    """Run one configured trial (the caller holds the lock); writes result.json."""
    from c3_client import Client
    run_dir = Path(config['run_dir'])
    stop_file = run_dir / 'stop'
    env = policy_env(os.environ, bin_dir=config['launcher_dir'], pythonpath=config['pythonpath'],
                     home=run_dir / 'work' / 'home')
    client = Client(public_root=str(HERE))
    try:
        report = run_case(Sim(client), options(), config['command'], run_dir, case=config['case'],
                          max_steps=config['max_steps'], stop_file=stop_file,
                          progress=lambda p: _write(run_dir / 'progress.json', p), env=env)
    finally:
        try:
            client.rpc.close()
        except Exception:  # noqa: BLE001
            pass
    report.update(run_id=config['run_id'], dir=config['dir'], pythonpath=config['pythonpath'],
                  warnings=config['warnings'])
    _write(run_dir / 'result.json', report)
    _write(run_dir / 'progress.json', {'state': 'finished', 'steps': report.get('executed_steps'),
                                       'tick': report.get('episode_tick'), 'callbacks': report.get('callbacks')})
    obs = run_dir / 'observation'
    if obs.is_dir():
        for p in obs.iterdir():
            try:
                p.unlink()
            except OSError:
                pass
    return report


def _current():
    try:
        return json.loads((STATE / 'current.json').read_text())
    except (OSError, ValueError):
        return None


def _running():
    fd = _lock()
    if fd is None:
        return True
    os.close(fd)
    return False


def _refused(reason):
    print(json.dumps({'refused': True, 'reason': reason}))
    return 1


def _sigterm(signum, frame):
    raise SystemExit(128 + signum)


def cmd_run(args):
    fd = _lock()
    if fd is None:
        return _refused('another run_policy.py run is active (python3 /public/run_policy.py status | stop)')
    try:
        signal.signal(signal.SIGTERM, _sigterm)
        config = _new_run(args)
        _write(STATE / 'current.json', dict(config, mode='run', worker_pid=os.getpid()))
        report = execute(config)
    except (OSError, ValueError) as exc:
        return _refused('%s: %s' % (type(exc).__name__, exc))
    finally:
        os.close(fd)
    print(json.dumps(report, sort_keys=True, default=str))
    return 0


def cmd_start(args):
    fd = _lock()
    if fd is None:
        return _refused('another run_policy.py run is active (python3 /public/run_policy.py status | stop)')
    try:
        config = _new_run(args)
        run_dir = Path(config['run_dir'])
        with open(run_dir / 'worker.log', 'ab') as log:
            child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_worker', str(run_dir),
                                      '--lock-fd', str(fd)], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     start_new_session=True, pass_fds=(fd,))
        _write(STATE / 'current.json', dict(config, mode='start', worker_pid=child.pid))
    except (OSError, ValueError) as exc:
        return _refused('%s: %s' % (type(exc).__name__, exc))
    finally:
        os.close(fd)        # the worker keeps the lock until it ends
    print(json.dumps({'started': True, 'run_id': config['run_id'], 'dir': config['dir'], 'case': config['case'],
                      'max_steps': config['max_steps'], 'command': config['command'],
                      'pythonpath': config['pythonpath'], 'warnings': config['warnings']}))
    return 0


def cmd_worker(args):
    signal.signal(signal.SIGTERM, _sigterm)
    run_dir = Path(args.run_dir)
    try:
        execute(json.loads((run_dir / 'config.json').read_text()))
    finally:
        os.close(args.lock_fd)
    return 0


def status():
    cur = _current()
    if cur is None:
        return {'state': 'none'}
    run_dir = Path(cur['run_dir'])
    out = {'run_id': cur['run_id'], 'dir': cur['dir'], 'case': cur['case'], 'max_steps': cur['max_steps']}
    if (run_dir / 'result.json').is_file():
        result = json.loads((run_dir / 'result.json').read_text())
        out.update(state='finished', steps=result.get('executed_steps'), result=result)
        return out
    try:
        progress = json.loads((run_dir / 'progress.json').read_text())
    except (OSError, ValueError):
        progress = {}
    out.update(state='running' if _running() else 'lost', steps=progress.get('steps', 0),
               tick=progress.get('tick'), callbacks=progress.get('callbacks', 0), elapsed_s=progress.get('elapsed_s'))
    return out


def cmd_status(args):
    print(json.dumps(status(), sort_keys=True, default=str))
    return 0


def _kill_group(pid):
    if isinstance(pid, int) and pid > 1:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def cmd_stop(args):
    cur = _current()
    if cur is None or not _running():
        print(json.dumps({'stopped': False, 'reason': 'no active run', **status()}, sort_keys=True, default=str))
        return 0
    run_dir = Path(cur['run_dir'])
    (run_dir / 'stop').write_text('stop')
    # the run ends at its next policy wait, then sends the terminal notification (<= callback limit)
    end = time.monotonic() + DEFAULT_LIMITS['callback_s'] + 20
    while time.monotonic() < end and _running():
        time.sleep(0.1)
    if _running():   # last resort: the worker and the policy process groups
        try:
            progress = json.loads((run_dir / 'progress.json').read_text())
        except (OSError, ValueError):
            progress = {}
        _kill_group(progress.get('policy_pid'))
        if cur.get('mode') == 'start':
            _kill_group(cur.get('worker_pid'))
        else:
            try:
                os.kill(cur.get('worker_pid'), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, TypeError):
                pass
        time.sleep(0.5)
        if not (run_dir / 'result.json').exists():
            _write(run_dir / 'result.json', {'status': 'user_stop', 'run_id': cur['run_id'], 'killed': True,
                                             'terminal': None, 'pythonpath': cur.get('pythonpath'),
                                             'warnings': cur.get('warnings') or []})
    print(json.dumps(dict(status(), stopped=True), sort_keys=True, default=str))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python3 /public/run_policy.py',
                                     description='Development trial run of a D9 policy (no score).')
    sub = parser.add_subparsers(dest='cmd', required=True)
    for name in ('run', 'start'):
        p = sub.add_parser(name)
        p.add_argument('dir', nargs='?', default='/work/submission')
        p.add_argument('--case', default=None, help='reset to this development case first (dev_1, dev_2, dev_3)')
        p.add_argument('--max-steps', type=int, default=None)
    sub.add_parser('status')
    sub.add_parser('stop')
    w = sub.add_parser('_worker')
    w.add_argument('run_dir')
    w.add_argument('--lock-fd', type=int, required=True)
    args = parser.parse_args(argv)
    if getattr(args, 'max_steps', None) is not None and args.max_steps < 1:
        parser.error('--max-steps must be at least 1')
    return {'run': cmd_run, 'start': cmd_start, 'status': cmd_status, 'stop': cmd_stop,
            '_worker': cmd_worker}[args.cmd](args)


if __name__ == '__main__':
    sys.exit(main())
