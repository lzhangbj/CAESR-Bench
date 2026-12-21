"""Trusted outer controller of the c3-policy-v2 protocol for the wave-1 policy tasks (D9.x) on Pods.

Runs in the agent Pod outside the gVisor guest, started like the proxy (`PairedSession.start_proxy`
with this module), one process per case. It owns the case: it resets the simulator through the TLS
gateway, waits for the public bridge (`c3_common/policy_bridge.py`, a guest command that launched the policy
process), exchanges `init` and `act` messages through the file mailbox the bridge watches, forwards
every accepted action to the gateway and ends the episode. The limits (init, per-callback, lifetime)
are enforced here; a late, malformed or crashed policy is a protocol fault that ends the case where
it stands, and the case is scored as it stands (C3 Section 3.5). The simulator never sees policy
code; the guest never sees this file, the TLS keys or any held-out layout: the only case data that
crosses into the agent Pod is the public case file the gateway returns on reset (name, goal, family
table), which the policy is contractually given on `init`.

Faults and limits follow `policy_runner.PolicyProcess`; the shared bridge implements the mailbox protocol.
"""
import argparse
import json
import os
from pathlib import Path
import re
import time
import uuid

from caesrbench.tasks.c3_common.session import TLSClient, _read_file, _write_file
from caesrbench.tasks.c3_common.transport import encode, decode

COMMAND_STATE = Path('/workspace/session/command-state.json')
REPLY_BYTES = 16384


class PolicyFault(RuntimeError):
    def __init__(self, message, *, kind='policy_protocol_error', stderr='', exit_code=None):
        super().__init__(message)
        self.kind, self.stderr, self.exit_code = kind, stderr[-8192:], exit_code


class PolicyStopped(Exception):
    pass


class SimulatorFailure(RuntimeError):
    pass


def _strict_object(raw):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError('duplicate JSON key')
            out[key] = value
        return out
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > REPLY_BYTES or not raw.endswith(b'\n') or raw.count(b'\n') != 1:
        raise PolicyFault('expected one bounded JSON line')
    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
    except ValueError as exc:
        raise PolicyFault('malformed policy reply: %s' % exc)
    if not isinstance(value, dict):
        raise PolicyFault('policy reply must be an object')
    return value


class Mailbox:
    """File mailbox shared with the public bridge in the guest (policy-ready, policy-request.bin,
    policy-response.json, policy-close), plus the trusted supervisor's cancel marker."""

    def __init__(self, root, command_state=COMMAND_STATE):
        root = Path(root)
        root.mkdir(mode=0o777, exist_ok=True)
        if root.is_symlink():
            raise ValueError('linked mailbox')
        root.chmod(0o777)
        self.fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.command_state = Path(command_state)
        self.command_id = None
        self.cancel_requested = False
        self.closed = False
        self.stop_file = None

    def capture_command(self):
        try:
            state = json.loads(self.command_state.read_text())
        except (FileNotFoundError, ValueError):
            return False
        identifier = state.get('id')
        if not isinstance(identifier, str) or not re.fullmatch('[0-9a-f]{32}', identifier) or state.get('status') not in ('running', 'starting'):
            return False
        if self.command_id and self.command_id != identifier:
            raise RuntimeError('policy command identity changed')
        self.command_id = identifier
        return True

    def wait_ready(self, deadline):
        while time.monotonic() < deadline:
            if self.stop_file and Path(self.stop_file).exists():raise PolicyStopped('user_stop')
            self.capture_command()
            try:
                _read_file(self.fd, 'policy-ready', 64)
                os.unlink('policy-ready', dir_fd=self.fd)
                return
            except FileNotFoundError:
                time.sleep(.005)
        raise PolicyFault('policy guest failed to launch within the initialization limit', kind='policy_timeout')

    def request(self, payload, timeout_s):
        token = uuid.uuid4().hex
        _write_file(self.fd, 'policy-request.bin', encode({'token': token, 'payload': payload}))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.stop_file and Path(self.stop_file).exists():raise PolicyStopped('user_stop')
            try:
                raw = _read_file(self.fd, 'policy-response.json', REPLY_BYTES + 4096)
            except FileNotFoundError:
                time.sleep(.001)
                continue
            os.unlink('policy-response.json', dir_fd=self.fd)
            envelope = json.loads(raw)
            if envelope.get('token') != token:
                raise PolicyFault('unsolicited policy response')
            if 'fault' in envelope:
                fault = envelope['fault'] or {}
                raise PolicyFault(str(fault.get('message', 'policy protocol error'))[:1000],
                                  kind='policy_crash' if fault.get('kind') == 'policy_crash' else 'policy_protocol_error',
                                  stderr=str(fault.get('stderr', '')), exit_code=fault.get('exit_code'))
            return _strict_object(str(envelope.get('response', '')).encode())
        raise PolicyFault('policy reply late (> %.1f s)' % timeout_s, kind='policy_timeout')

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            _write_file(self.fd, 'policy-close', b'closed')
        except OSError:
            pass
        finally:
            # A hostile guest can alter its bridge. Cancel through the trusted supervisor as well; it kills
            # the entire gVisor process tree of the command.
            try:
                state = json.loads(self.command_state.read_text())
            except (FileNotFoundError, ValueError):
                state = {}
            if self.command_id and state.get('id') == self.command_id and state.get('status') in ('running', 'starting'):
                (self.command_state.parent / ('cancel-' + self.command_id)).touch(exist_ok=True)
                self.cancel_requested = True
            os.close(self.fd)


def run_case(call, mailbox, *, case, limits, public_root='/public', seed=0, clock=time.monotonic, started=None, fault_disqualifies_success=False, batch_max_actions=1, current_state=False, max_steps=None, terminal_notification=False, observation_options=None, feedback_config=None, shared_d9=False, prepared_response=None, case_deadline=None):
    """Drive one case. `call(op, **fields)` reaches the gateway; `mailbox` reaches the policy. Returns the
    case report (status, terminal, fault, callbacks, timing). Raises SimulatorFailure for infrastructure
    faults, which are never scores."""
    from .d9_feedback import visible, result, FeedbackConfig
    visibility=FeedbackConfig.parse(feedback_config)
    public_observation=lambda value: visible(value,visibility) if shared_d9 else value
    public_terminal=lambda value: result(value,visibility) if shared_d9 and value is not None else value
    started = clock() if started is None else started
    init_deadline = started + float(limits['init_s'])
    lifetime_deadline = started + float(limits['lifetime_s'])
    if case_deadline is not None:
        import math
        if not math.isfinite(case_deadline) or case_deadline>lifetime_deadline or case_deadline<=started:
            raise ValueError('Explicit case deadline must stay within the original case lifetime')
        lifetime_deadline=case_deadline
    callback_s = float(limits['callback_s'])
    report = {'schema': 'c3-wave1-policy-case-v1', 'case': case, 'status': 'starting', 'callbacks': 0, 'model_calls': 0,
              'limits': {'init_s': limits['init_s'], 'callback_s': callback_s, 'lifetime_s': limits['lifetime_s']},
              'initialization_budget_includes_bridge_startup': True}
    if terminal_notification:report['terminal_notification_delivered']=False
    callbacks = []
    terminal = None
    episode = None
    observation = None
    try:
        # The episode exists before the policy is awaited, so a policy that never launches, or faults during
        # init, still leaves a case that is scored where it stands (tick 0).
        if prepared_response is not None and (current_state or not shared_d9):
            raise SimulatorFailure('Prepared cases require a fresh shared-D9 final evaluation')
        if prepared_response is None and observation_options is not None:
            configured=call('configure_observation',**observation_options)
            if not configured.get('ok'):raise SimulatorFailure('Observation configuration refused')
        response = prepared_response if prepared_response is not None else (call('observe') if current_state else call('__reset_case' if shared_d9 else 'reset', case=case))
        if not response.get('ok'):
            code = (response.get('error') or {}).get('code')
            if code == 'development_budget':
                report['status'] = 'development_budget'
                return report
            raise SimulatorFailure('reset refused: %s' % json.dumps(response.get('error')))
        case_file = response.get('case_file')
        if shared_d9 and not current_state:
            # Both live final reset and prepared responses must carry the actual
            # public task inputs. Never substitute the trusted private case ID.
            # Check before observing/awaiting the policy so finally only cleans up.
            if not isinstance(case_file, dict) or not case_file:
                raise SimulatorFailure('Final shared-D9 public case descriptor is missing or invalid')
        else:
            case_file = case_file or {'name': case}
        observation = response['observation']
        episode = observation['episode_id']
        start_tick=observation['tick'];report['start_tick']=start_tick
        report['from_initial_state']=start_tick==0
        if case_deadline is not None:
            init_deadline=min(clock()+float(limits['init_s']),lifetime_deadline)
        mailbox.wait_ready(init_deadline)
        remaining = min(init_deadline, lifetime_deadline) - clock()
        if remaining <= 0:
            raise PolicyFault('initialization deadline expired', kind='policy_timeout')
        reply = mailbox.request({'op': 'init', 'public_root': public_root, 'case': case_file, 'seed': seed}, remaining)
        if case_deadline is not None and clock()>=init_deadline:
            raise PolicyFault('initialization deadline expired', kind='policy_timeout')
        if reply != {'ready': True}:
            raise PolicyFault('init must answer exactly {"ready": true}')
        report['initialization_s'] = clock() - started
        while True:
            if max_steps is not None and observation['tick']-start_tick>=max_steps:
                report['status']='max_steps';break
            remaining = lifetime_deadline - clock()
            if remaining <= 0:
                raise PolicyFault('policy lifetime exhausted', kind='policy_timeout')
            began = clock()
            reply = mailbox.request({'op': 'act', 'observation': public_observation(observation)}, min(callback_s, remaining))
            callbacks.append(clock() - began)
            report['callbacks'] = len(callbacks)
            if callbacks[-1] > callback_s or (case_deadline is not None and clock()>=min(began+callback_s,lifetime_deadline)):
                raise PolicyFault('policy reply late (> %.1f s)' % callback_s, kind='policy_timeout')
            if reply.get('stop') is True:
                report['status'] = 'stopped'
                break
            if set(reply) != {'action'}:
                raise PolicyFault('act must answer {"action": ...} or {"stop": true}')
            action = reply['action']
            batched = isinstance(action, list)
            if batched:
                if batch_max_actions <= 1 or not 1 <= len(action) <= batch_max_actions:
                    raise PolicyFault('invalid action batch length or batching unsupported')
                response = call('execute', episode_id=observation['episode_id'], expected_tick=observation['tick'], actions=action, **({'run_remaining':max_steps-(observation['tick']-start_tick)} if max_steps is not None else {}))
            else:
                response = call('step', episode_id=observation['episode_id'], expected_tick=observation['tick'], action=action)
            if not response.get('ok'):
                error = response.get('error') or {}
                if error.get('code') == 'invalid_action':
                    raise PolicyFault('invalid action: %s' % error.get('message'))
                if error.get('code') in ('episode_terminal','stage_timeout') and response.get('terminal') is not None:
                    terminal = response['terminal']
                    report['status'] = 'development_deadline' if error.get('code')=='stage_timeout' else 'world_terminal'
                    break
                raise SimulatorFailure('step refused: %s' % json.dumps(error))
            if response.get('observation') is not None:observation=response['observation']
            if response.get('terminal') is not None:
                terminal = response['terminal']
                report['status'] = 'world_terminal'
                break
            observation = response.get('observation') or response['observations'][-1]
    except PolicyStopped:
        report['status']='user_stop'
    except PolicyFault as exc:
        report['status'] = 'policy_fault'
        report['fault'] = {'kind': exc.kind, 'message': str(exc), 'stderr': exc.stderr, 'exit_code': exc.exit_code}
    finally:
        if terminal_notification and observation is not None and report.get('status') not in ('policy_fault','starting'):
            # A notification cannot issue actions or extend the deadline. A failed
            # acknowledgement is reported separately, without changing physics.
            if report.get('status')=='user_stop' and hasattr(mailbox,'stop_file'):mailbox.stop_file=None
            remaining=min(callback_s,lifetime_deadline-clock())
            if remaining>0:
                try:
                    if terminal is None:
                        final_response=call('end_episode');terminal=final_response.get('terminal')
                    ack=mailbox.request({'op':'terminal','observation':public_observation(observation),'result':public_terminal(terminal),'stop_reason':report['status']},remaining)
                    report['terminal_notification_delivered']=ack=={'ack':True}
                except (PolicyFault,PolicyStopped,Exception) as exc:
                    report['terminal_notification_delivered']=False;report['terminal_notification_error']=str(exc)
            else:report['terminal_notification_delivered']=False
        mailbox.close()          # kill the guest first; a slow policy must not extend the episode
        report['elapsed_policy_s'] = clock() - started
        if callbacks:
            values = sorted(callbacks)
            report['callback_seconds'] = {'count': len(values), 'p50': values[len(values) // 2],
                                          'p95': values[min(len(values) - 1, int(.95 * len(values)))], 'max': values[-1]}
    if episode is not None:
        ended = call('end_episode')
        if not ended.get('ok') and ended.get('terminal') is None:
            raise SimulatorFailure('end_episode refused: %s' % json.dumps(ended.get('error')))
        report['terminal'] = terminal if terminal is not None else ended['terminal']
        report['executed_steps']=report['terminal']['tick']-report.get('start_tick',0)
        if current_state:report['terminal']['run_stop_reason']=report['status']
        if fault_disqualifies_success and report.get('fault'):
            report['terminal']=dict(report['terminal'])
            report['terminal'].update(success=False,success_score=0.,efficiency_score=0.,score=float(report['terminal'].get('completion_score',0.)))
    return report


def prepare_case(config):
    """Trusted final-case setup, completed before any policy guest is launched."""
    if not config.get('shared_d9') or config.get('development_test') or config.get('current_state'):
        raise ValueError('Case preparation is restricted to fresh shared-D9 final evaluation')
    path = Path(config['prepared_case_path'])
    if path.exists():
        raise FileExistsError(path)
    started = time.monotonic()
    client = TLSClient(config)
    try:
        options = config.get('observation_options')
        if options is not None:
            configured = client.call(dict(op='configure_observation', request_id=uuid.uuid4().hex, **options))
            if not configured.get('ok'):
                raise SimulatorFailure('Observation configuration refused')
        response = client.call(dict(op='__reset_case', case=config['case'], request_id=uuid.uuid4().hex))
        if not response.get('ok') or response.get('observation', {}).get('tick') != 0:
            raise SimulatorFailure('Final case preparation did not return an initial state')
        value = dict(case=config['case'], response=response, preparation_s=time.monotonic()-started,
                     simulator_rpc_timing=client.timing)
        with path.open('xb') as stream:
            path.chmod(0o600)
            stream.write(encode(value))
        return dict(status='prepared', case=config['case'], preparation_s=value['preparation_s'])
    finally:
        client.close()


def run(config):
    prepared = None
    if config.get('prepared_case_path'):
        path = Path(config['prepared_case_path'])
        prepared = decode(path.read_bytes())
        path.unlink()
        if prepared['case'] != config['case']:
            raise ValueError('Prepared case identity differs')
    started = time.monotonic()
    client = TLSClient(config)
    mailbox = Mailbox(config['rpc_dir'])
    mailbox.stop_file=config.get('stop_file')
    report = {'schema': 'c3-wave1-policy-case-v1', 'case': config['case'], 'status': 'starting', 'callbacks': 0, 'model_calls': 0}

    def call(op, **fields):
        try:
            response = client.call({'op': op, 'request_id': uuid.uuid4().hex, **fields})
        except (OSError, EOFError, ValueError) as exc:
            raise SimulatorFailure('simulator transport failed: %s: %s' % (type(exc).__name__, exc)) from exc
        if (response.get('error') or {}).get('code') == 'simulator_failure':
            raise SimulatorFailure(response['error'].get('message', 'simulator failure'))
        return response

    try:
        report = run_case(call, mailbox, case=config['case'], limits=config['limits'], public_root=config.get('public_root', '/public'),
                          seed=int(config.get('seed', 0)), started=started, fault_disqualifies_success=config.get('fault_disqualifies_success',False),
                          batch_max_actions=config.get('policy_batch_max_actions',1),current_state=config.get('current_state',False),max_steps=config.get('max_steps'),observation_options=config.get('observation_options'),terminal_notification=config.get('terminal_notification',False),feedback_config=config.get('feedback_config'),shared_d9=config.get('shared_d9',False),prepared_response=None if prepared is None else prepared['response'])
        if prepared is not None:
            report['trusted_case_preparation'] = {k:prepared[k] for k in ('preparation_s','simulator_rpc_timing')}
    except Exception as exc:
        report.update(status='infrastructure_error', error='%s: %s' % (type(exc).__name__, exc))
    finally:
        try:
            mailbox.close()
        except Exception:
            pass
        client.close()
        report['elapsed_total_s'] = time.monotonic() - started
        report['simulator_rpc_timing'] = client.timing
        report['trusted_supervisor_cancel_requested'] = mailbox.cancel_requested
        out = Path(config['report'])
        out.with_name('rpc-timing-' + uuid.uuid4().hex + '.json').write_text(json.dumps(client.timing))
        temporary = out.with_suffix('.tmp')
        temporary.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
        temporary.replace(out)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--prepare-case', action='store_true')
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if args.prepare_case:
        print(json.dumps(prepare_case(config)))
    else:
        run(config)


if __name__ == '__main__':
    main()
