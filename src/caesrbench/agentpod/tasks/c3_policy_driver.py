"""Trusted D9 case driver for the agent-in-Pod evaluation.

Runs in the trusted **simulator Pod** with the service environment (the prepared runtime's
``caesrbench.tasks.c3_common`` on ``PYTHONPATH``), started detached by the host before the
case clock:

    <loader> python c3_policy_driver.py --config /workspace/session/c3-private/driver.json

1. Reads the config, takes the policy options the pre-Harbor way, from the task module at run
   time (``wave1_policy.py:117-119``: ``POLICY_TERMINAL_NOTIFICATION``,
   ``FAULT_DISQUALIFIES_SUCCESS``, ``SPEC.batch_max_actions`` when
   ``POLICY_ALLOW_BATCHED_ACTIONS``, set by ``d9_shared.configure``; D9.2's
   ``validate_observation_options`` on the frozen manifest's ``observation``), writes
   ``driver-ready.json`` and waits for the host's ``driver-go.json`` (the activated case
   deadline on this Pod's monotonic clock).
2. A faithful port of ``harbor.c3_modes.run_original_policy_case`` without the Harbor session
   object: optional ``configure_observation``, ``__reset_case`` once with the configured case,
   then the original ``wave1_policy_outer.run_case`` (``shared_d9=True``, the prepared reset
   response, the 60 s / 10 s / 1200 s limits, ``case_deadline``), with actions refused after
   the deadline. Simulator calls go to the original ``session server`` over loopback TLS as
   the controller (``harbor.c3_native_policy.NativePolicySession.call``); the policy is reached
   through :class:`NetMailbox`, a TCP version of ``wave1_policy_outer.Mailbox`` talking to
   ``c3_policy_bridge.py`` in the policy Pod.
3. Writes the report atomically (``case.json``; an infrastructure failure is a report with
   ``status='infrastructure_error'``, never a score) and prints one ``WB_POLICY_DRIVER=`` line
   with its sha256 and size.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import socket
import struct
import sys
import time
import traceback
import uuid
from pathlib import Path

from caesrbench.tasks.c3_common.transport import decode, encode
from caesrbench.tasks.c3_common.wave1_policy_outer import (REPLY_BYTES, PolicyFault, PolicyStopped,
                                                          SimulatorFailure, _strict_object)

READY_BYTES = 4096
REPLY_FRAME_BYTES = REPLY_BYTES + 4096
ALLOWED_OPS = ('configure_observation', 'observe', 'step', 'execute', 'end_episode', 'get_time')
LIMITS = dict(lifetime_s=1200, init_s=60, callback_s=10)


class _Late(Exception):
    pass


class _Lost(Exception):
    pass


class NetMailbox:
    """``wave1_policy_outer.Mailbox`` over one TCP connection to the policy bridge.

    Every read and write has a deadline; misbehaviour on the policy side raises only
    :class:`PolicyFault` (or :class:`PolicyStopped` for a stop file), never hangs."""

    def __init__(self, host: str, port: int, *, clock=time.monotonic, sleep=time.sleep):
        self.host, self.port = host, int(port)
        self.clock, self.sleep = clock, sleep
        self.sock = None
        self.broken = False
        self.closed = False
        self.cancel_requested = False
        self.stop_file = None
        self.events: list = []

    # ------------------------------------------------------------------ low level
    def _stop_check(self):
        if self.stop_file and Path(self.stop_file).exists():
            raise PolicyStopped('user_stop')

    def _recv_exact(self, count: int, deadline: float) -> bytes:
        buf = bytearray()
        while len(buf) < count:
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise _Late()
            self.sock.settimeout(min(remaining, 1.0))
            try:
                block = self.sock.recv(count - len(buf))
            except socket.timeout:
                self._stop_check()
                continue
            except OSError as exc:
                raise _Lost(str(exc)) from None
            if not block:
                raise _Lost('connection closed')
            buf.extend(block)
        return bytes(buf)

    def _recv_frame(self, deadline: float, limit: int):
        (length,) = struct.unpack('!I', self._recv_exact(4, deadline))
        if length == 0 or length > limit:
            self.broken = True
            raise PolicyFault('policy bridge frame of %d bytes outside 1..%d' % (length, limit))
        body = self._recv_exact(length, deadline)
        try:
            value = decode(body)
        except (ValueError, TypeError, RecursionError) as exc:
            self.broken = True
            raise PolicyFault('undecodable policy bridge frame: %s' % str(exc)[:200])
        if not isinstance(value, dict):
            self.broken = True
            raise PolicyFault('policy bridge frame must be an object')
        return value

    # ------------------------------------------------------------------ Mailbox interface
    def wait_ready(self, deadline: float) -> None:
        attempts = 0
        while self.sock is None:
            self._stop_check()
            remaining = deadline - self.clock()
            if remaining <= 0:
                self.events.append({'event': 'connect_failed', 'attempts': attempts})
                raise PolicyFault('policy guest failed to launch within the initialization limit',
                                  kind='policy_timeout')
            attempts += 1
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=min(2.0, remaining))
            except OSError:
                self.sleep(min(0.05, max(0.0, deadline - self.clock())))
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.events.append({'event': 'connected', 'attempts': attempts, 't': self.clock()})
        try:
            hello = self._recv_frame(deadline, READY_BYTES)
        except _Late:
            self.broken = True
            raise PolicyFault('policy guest failed to launch within the initialization limit',
                              kind='policy_timeout') from None
        except _Lost as exc:
            self.broken = True
            raise PolicyFault('policy bridge connection lost before ready: %s' % exc, kind='policy_crash') from None
        if hello != {'kind': 'ready'}:
            self.broken = True
            raise PolicyFault('unexpected policy bridge greeting')
        self.events.append({'event': 'ready', 't': self.clock()})

    def request(self, payload: dict, timeout_s: float) -> dict:
        self._stop_check()
        if self.sock is None or self.broken or self.closed:
            raise PolicyFault('policy bridge connection unavailable', kind='policy_crash')
        token = uuid.uuid4().hex
        deadline = self.clock() + float(timeout_s)
        frame = encode({'kind': 'request', 'token': token, 'payload': payload})
        try:
            self.sock.settimeout(max(0.001, deadline - self.clock()))
            self.sock.sendall(struct.pack('!I', len(frame)) + frame)
        except socket.timeout:
            self.broken = True
            raise PolicyFault('policy reply late (> %.1f s)' % timeout_s, kind='policy_timeout') from None
        except OSError as exc:
            self.broken = True
            raise PolicyFault('policy bridge connection lost: %s' % exc, kind='policy_crash') from None
        try:
            envelope = self._recv_frame(deadline, REPLY_FRAME_BYTES)
        except _Late:
            self.broken = True
            raise PolicyFault('policy reply late (> %.1f s)' % timeout_s, kind='policy_timeout') from None
        except _Lost as exc:
            self.broken = True
            raise PolicyFault('policy bridge connection lost: %s' % exc, kind='policy_crash') from None
        if envelope.get('token') != token:
            self.broken = True
            raise PolicyFault('unsolicited policy response')
        if 'fault' in envelope:
            self.broken = True
            fault = envelope['fault'] if isinstance(envelope['fault'], dict) else {}
            code = fault.get('exit_code')
            raise PolicyFault(str(fault.get('message', 'policy protocol error'))[:1000],
                              kind='policy_crash' if fault.get('kind') == 'policy_crash' else 'policy_protocol_error',
                              stderr=str(fault.get('stderr', '')),
                              exit_code=code if type(code) is int else None)
        response = envelope.get('response', '')
        return _strict_object(str(response).encode())

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.events.append({'event': 'close', 't': self.clock()})
        if self.sock is None:
            return
        try:
            frame = encode({'kind': 'close'})
            self.sock.settimeout(1.0)
            self.sock.sendall(struct.pack('!I', len(frame)) + frame)
            self.cancel_requested = True
        except OSError:
            pass
        finally:
            try:
                self.sock.close()
            except OSError:
                pass


# ---------------------------------------------------------------------- simulator channel
class SimulatorChannel:
    """Controller calls to the original server on loopback TLS (``NativePolicySession.call``)."""

    def __init__(self, config: dict, *, deadline: float, clock=time.monotonic, client=None):
        from caesrbench.tasks.c3_common.session import TLSClient
        self.config, self.deadline, self.clock = config, deadline, clock
        self.client = client or TLSClient(dict(host=config['server_host'], port=config['server_port'],
                                               tls_dir=config['tls_dir'], session_id=config['session_id']))
        self.reset_used = False
        self.calls: dict = {}
        self.failure = None   # the first simulator_failure: the request and the (filtered) reply

    def remaining(self) -> float:
        return max(0.0, self.deadline - self.clock())

    def _send(self, request: dict, seconds: float) -> dict:
        client = self.client
        if getattr(client, 'stream', None) is None and hasattr(client, 'context'):
            raw = socket.create_connection((self.config['server_host'], self.config['server_port']),
                                           timeout=min(30.0, seconds))
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client.stream = client.context.wrap_socket(raw, server_hostname='caesrbench-sim')
        if getattr(client, 'stream', None) is not None:
            client.stream.settimeout(seconds)
        return client.call(request)

    def __call__(self, op: str, **fields) -> dict:
        terminal = op == 'end_episode'
        if op == '__reset_case':
            if self.reset_used or fields.get('case') != self.config['case']:
                raise SimulatorFailure('Final case can initialize exactly once, with its configured case')
            self.reset_used = True
        elif op not in ALLOWED_OPS:
            raise SimulatorFailure('Unsupported policy simulator operation %r' % op)
        seconds = 30.0 if terminal else min(120.0, self.remaining())
        if seconds <= 0:
            raise SimulatorFailure('Simulator call %s after the case deadline' % op)
        if op in ('step', 'execute'):
            # The action of these two operations is the policy's reply. A value the transport cannot
            # encode (a non-finite number such as the JSON literal 1e400, the reserved key
            # ``__array__``, nesting beyond the bound, an oversize frame) is the policy's invalid
            # action, not a transport failure: answer as the gateway answers an invalid action, so
            # that the outer loop records a policy fault and the case is scored at its last completed
            # action. Nothing is sent to the simulator.
            try:
                encode({k: fields[k] for k in ('action', 'actions') if k in fields})
            except (ValueError, TypeError, RecursionError) as exc:
                self.unencodable_actions = getattr(self, 'unencodable_actions', 0) + 1
                return {'ok': False, 'error': {'code': 'invalid_action',
                                               'message': 'action cannot be encoded for the simulator: %s' % exc}}
        request = dict(op=op, request_id=uuid.uuid4().hex, session_id=self.config['session_id'],
                       protocol_version=self.config['protocol_version'],
                       contract_sha256=self.config['contract_sha256'], **fields)
        self.calls[op] = self.calls.get(op, 0) + 1
        try:
            response = self._send(request, seconds)
        except (OSError, EOFError, ValueError) as exc:
            raise SimulatorFailure('simulator transport failed: %s: %s' % (type(exc).__name__, exc)) from exc
        if not isinstance(response, dict):
            raise SimulatorFailure('simulator response is not an object')
        if (response.get('error') or {}).get('code') == 'simulator_failure':
            if self.failure is None:
                self.failure = {'op': op, **{k: fields[k] for k in ('episode_id', 'expected_tick', 'action',
                                                                     'actions', 'run_remaining') if k in fields},
                                'error': response.get('error'),
                                'requested_actions': response.get('requested_actions'),
                                'executed_actions': response.get('executed_actions')}
            raise SimulatorFailure((response['error'].get('message') or 'simulator failure')[:500])
        return response

    def close(self):
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------- options and case
def policy_options(profile: str, manifest_observation) -> dict:
    """Policy options from the task module at run time (pre-Harbor ``wave1_policy.py:117-120``)."""
    from caesrbench.tasks.c3_common import wave1_profiles
    module = wave1_profiles.task_module(profile)
    options = dict(
        terminal_notification=bool(getattr(module, 'POLICY_TERMINAL_NOTIFICATION', False)),
        fault_disqualifies_success=bool(getattr(module, 'FAULT_DISQUALIFIES_SUCCESS', False)),
        batch_max_actions=(int(module.SPEC.batch_max_actions)
                           if getattr(module, 'POLICY_ALLOW_BATCHED_ACTIONS', False) else 1))
    observation = None
    if hasattr(module, 'validate_observation_options'):
        observation = module.validate_observation_options(manifest_observation or {})
    return {'options': options, 'observation_options': observation,
            'shared_d9': bool(wave1_profiles.shared_d9(profile))}


def run_policy_case(call, mailbox, *, case: str, started: float, deadline: float, options: dict,
                    observation_options, feedback_config, seed: int = 0, clock=time.monotonic) -> dict:
    """``harbor.c3_modes.run_original_policy_case`` without the Harbor session object."""
    from caesrbench.tasks.c3_common.wave1_policy_outer import run_case
    if not (math.isfinite(deadline) and math.isfinite(started)
            and 0 < deadline - started <= LIMITS['lifetime_s'] and started + LIMITS['lifetime_s'] >= deadline):
        raise ValueError('The case clock must be the original 1200 s')
    if clock() >= deadline:
        raise TimeoutError('Policy case expired before reset')
    if observation_options is not None:
        configured = call('configure_observation', **observation_options)
        if not configured.get('ok'):
            raise SimulatorFailure('Observation configuration refused')
    prepared = call('__reset_case', case=case)
    if clock() >= deadline:
        raise TimeoutError('Policy reset/first frame exhausted the case deadline')
    init_window = min(60.0, deadline - clock())
    elapsed = clock() - started
    stopped, ended = [], []

    def observed_call(op, **fields):
        if op in ('step', 'execute') and clock() >= deadline:
            raise SimulatorFailure('Policy action attempted after the case deadline')
        response = call(op, **fields)
        if op == 'end_episode':
            ended.append(response)
        return response

    class ObservedMailbox:
        def __getattr__(self, name):
            return getattr(mailbox, name)

        def __setattr__(self, name, value):
            setattr(mailbox, name, value)

        def close(self):
            began = clock()
            mailbox.close()
            stopped.append((began, clock()))

    report = run_case(observed_call, ObservedMailbox(), case=case, limits=dict(LIMITS), started=started,
                      clock=clock, shared_d9=True, prepared_response=prepared, case_deadline=deadline,
                      seed=seed, feedback_config=feedback_config, **options)
    report['harbor_case_clock'] = dict(init_limit_seconds=60, effective_init_seconds=init_window,
                                       callback_limit_seconds=10, case_seconds=LIMITS['lifetime_s'],
                                       reset_first_frame_seconds=elapsed)
    report['driver_close'] = [{'began': a - started, 'ended': b - started} for a, b in stopped]
    report['end_episode_calls'] = len(ended)
    report['completed_after_deadline'] = clock() >= deadline
    return report


def _write_atomic(path: Path, value: dict) -> bytes:
    raw = (json.dumps(value, indent=2, allow_nan=False, default=str) + '\n').encode()
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    return raw


def _wait_go(path: Path, timeout: float) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            return json.loads(path.read_text())
        except (FileNotFoundError, ValueError):
            time.sleep(0.02)
    raise TimeoutError(f'{path.name} not written within {timeout:.0f}s')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text())
    report_path = Path(config['report'])
    report: dict = {'schema': 'c3-wave1-policy-case-v1', 'case': config['case'], 'status': 'starting',
                    'callbacks': 0, 'model_calls': 0}
    t0 = time.monotonic()
    channel = mailbox = None
    try:
        prepared = policy_options(config['profile'], config.get('manifest_observation'))
        _write_atomic(Path(config['ready']), {'pid': os.getpid(), 'monotonic': time.monotonic(), **prepared})
        go = _wait_go(Path(config['go']), float(config.get('go_timeout', 1800)))
        deadline = float(go['deadline_monotonic'])
        started = deadline - LIMITS['lifetime_s']
        while started + LIMITS['lifetime_s'] < deadline:   # float rounding: never shorten the case
            started = math.nextafter(started, math.inf)
        report['driver'] = {'options': prepared, 'go': go, 'go_received_monotonic': time.monotonic(),
                            'started_monotonic': started}
        if not prepared['shared_d9']:
            raise ValueError('not a shared-D9 profile')
        channel = SimulatorChannel(config, deadline=deadline)
        mailbox = NetMailbox(config['policy_host'], config['policy_port'])
        report = run_policy_case(channel, mailbox, case=config['case'], started=started, deadline=deadline,
                                 options=prepared['options'], observation_options=prepared['observation_options'],
                                 feedback_config=config.get('feedback_config'), seed=int(config.get('seed', 0)))
        report['driver'] = {'options': prepared, 'go': go, 'started_monotonic': started}
    except Exception as exc:  # SimulatorFailure, TimeoutError, anything unexpected: never a score
        report.update(status='infrastructure_error', error=f'{type(exc).__name__}: {exc}'[:2000],
                      traceback=traceback.format_exc()[-4000:])
    finally:
        if mailbox is not None:
            try:
                mailbox.close()
            except Exception:  # noqa: BLE001
                pass
            report['mailbox_events'] = mailbox.events
            report['trusted_supervisor_cancel_requested'] = mailbox.cancel_requested
        if channel is not None:
            channel.close()
            report['simulator_rpc_timing'] = getattr(channel.client, 'timing', None)
            report['simulator_calls'] = channel.calls
            if channel.failure is not None:
                report['simulator_failure_request'] = channel.failure
        report['elapsed_total_s'] = time.monotonic() - t0
        raw = _write_atomic(report_path, report)
        print('WB_POLICY_DRIVER=' + json.dumps({'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                                                'status': report.get('status')}), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
