"""Public C3 client for the interface-v2 tasks. Shipped as c3_client.py; no simulator imports.

Reads interface.json from the public package to validate actions locally (the gateway
re-validates) and to check observation shapes. Works with c3_rpc.Client (file mailbox
to the trusted proxy) or any object with the same `call(op, **fields)` method.
"""
import json
from pathlib import Path

try:
    from c3_rpc import Client as RPCClient
    from c3_interface import spec_from_dict
except ImportError:  # maintainer tree
    from .tools import Client as RPCClient
    from .interface_spec import spec_from_dict

import numpy as np


class SDKError(RuntimeError):
    def __init__(self, reply):
        self.reply = reply
        error = reply.get('error') or {}
        super().__init__(f"{error.get('code', 'sdk_error')}: {error.get('message', 'Request failed')}")


def load_spec(public_root='/public'):
    return spec_from_dict(json.loads((Path(public_root) / 'interface.json').read_text()))


def checked(reply):
    if not reply.get('ok'):
        raise SDKError(reply)
    return reply


def observation_from(reply):
    """Last observation of a checked reply (a terminal reply still returns its observation)."""
    checked(reply)
    value = reply.get('observation')
    if value is None and reply.get('observations'):
        value = reply['observations'][-1]
    if value is None:
        raise ValueError('This operation did not return an observation')
    return value


def rgbd(observation, camera, spec=None):
    """Return (RGB uint8 [h,w,3], optional depth). RGB-only cameras return None for depth.

    Only cameras declaring depth supply depth_m float32 [h,w]. Raises if the
    frame was omitted (batch) or absent; this helper does not create depth.
    """
    cams = observation.get('cameras', {})
    if camera not in cams:
        raise KeyError(f'Unknown camera {camera!r}; available: {sorted(cams)}')
    frame = cams[camera]
    if frame.get('omitted') or 'rgb' not in frame:
        raise LookupError(f'{camera}: no arrays in this observation (frame tick {frame.get("tick")}); call observe() or use a shorter batch')
    rgb, depth = frame['rgb'], frame.get('depth_m')
    if spec is not None:
        c = spec.camera(camera)
        if rgb.shape != (c.height, c.width, 3) or rgb.dtype != np.uint8:
            raise ValueError('RGB must be uint8 [%d,%d,3]' % (c.height, c.width))
        if c.depth and (depth is None or depth.shape != (c.height, c.width) or depth.dtype != np.float32):
            raise ValueError('depth_m must be float32 [%d,%d]' % (c.height, c.width))
    return rgb, depth


class _ContractRPC:
    def __init__(self, rpc, task):
        self._rpc = rpc
        self._verified = False
        self.identity = {key:task[key] for key in ('protocol_version', 'contract_sha256')}
        if self.identity['protocol_version'] != 'c3-runtime-v5':
            raise ValueError('Unsupported C3 protocol version')

    def __getattr__(self, name):
        return getattr(self._rpc, name)

    def _check(self, reply):
        if any(reply.get(key) != expected for key, expected in self.identity.items()):
            raise SDKError(dict(error=dict(code='contract_mismatch',
                message='Simulator response does not match the public package contract.')))
        self._verified = True
        return reply

    def call(self, op, **fields):
        if not self._verified and op not in ('observe', 'get_time'):
            # An old service may ignore identity fields: check without advancing
            # physics before the first action, reset, rewind or finish.
            self._check(self._rpc.call('get_time', **self.identity))
        return self._check(self._rpc.call(op, **fields, **self.identity))


class Client:
    """Validating client. `mode` is read from task.json: online (D7), offline (D8) or policy (D9)."""

    def __init__(self, rpc=None, public_root='/public', rpc_dir='/work/c3_rpc', timeout=120):
        self.public_root = Path(public_root)
        self.spec = load_spec(public_root)
        self.task = json.loads((self.public_root / 'task.json').read_text())
        self.mode = self.task['mode']
        self.rpc = rpc or RPCClient(rpc_dir, timeout, max_request_bytes=max(65536, self.spec.batch_max_actions*2048))
        if 'protocol_version' in self.task:
            self.rpc = _ContractRPC(self.rpc, self.task)

    # -- actions ----------------------------------------------------------------------
    def action(self, **fields):
        """Build and locally validate an action dict, using the fields declared by the task interface."""
        row = self.spec.validate_action(fields)
        return self.spec.action_dict(row) if self.spec.accept_real_action_scalars else fields

    def _wire_action(self, action):
        # Opt-in task support: validate before converting, never coerce strings,
        # booleans or complex values. Only built-in floats cross JSON transport.
        if self.spec.accept_real_action_scalars:
            return self.spec.action_dict(self.spec.validate_action(action))
        return action

    def _local(self, actions):
        try:
            for a in actions:
                self.spec.validate_action(a)
        except (ValueError, KeyError, TypeError) as exc:
            return {'ok': False, 'observation': None, 'observations': [], 'terminal': None,
                    'error': {'code': 'invalid_action', 'message': str(exc), 'source': 'local_validation'}}
        return None

    # -- world operations ---------------------------------------------------------------
    def observe(self, *, include_images=True):
        return self.rpc.call('observe', **({} if include_images else {'include_images': False}))

    def step(self, action, *, include_images=True):
        return self._local([action]) or self.rpc.call('step', action=self._wire_action(action), **({} if include_images else {'include_images': False}))

    def execute(self, actions, *, include_images=True):
        actions = list(actions)
        if not 1 <= len(actions) <= self.spec.batch_max_actions:
            return {'ok': False, 'observation': None, 'observations': [], 'terminal': None,
                    'error': {'code': 'invalid_action', 'message': f'Batch length must be 1–{self.spec.batch_max_actions}', 'source': 'local_validation'}}
        return self._local(actions) or self.rpc.call('execute', actions=[self._wire_action(a) for a in actions], **({} if include_images else {'include_images': False}))

    def reset(self, case=None):
        if self.mode == 'online':
            raise SDKError({'error': {'code': 'forbidden', 'message': 'D7 has one irrevocable episode; no reset'}})
        return self.rpc.call('reset', **({'case': case} if case is not None else {}))

    def end_episode(self):
        if self.mode == 'online':
            raise SDKError({'error': {'code': 'forbidden', 'message': 'D7 episodes end with finish()'}})
        return self.rpc.call('end_episode')

    def finish(self):
        if self.mode != 'online':
            raise SDKError({'error': {'code': 'use_end_episode', 'message': 'End trials with end_episode(); the submit tool freezes the artifact'}})
        return self.rpc.call('finish')

    def export_actions(self, episode_id=None):
        """Executed action rows of the current (or a past) development episode as a plain list of lists."""
        reply = checked(self.rpc.call('export_actions', **({'episode_id': episode_id} if episode_id else {})))
        rows = []
        for chunk in reply['actions']['action_chunks']:
            rows.extend(np.asarray(chunk, dtype=float).reshape(-1, self.spec.action_size).tolist())
        return {'control_dt_s': reply['actions']['control_dt_s'], 'columns': reply['actions']['columns'], 'actions': rows,
                'episode_id': reply['episode_id']}

    def action_dicts(self, rows):
        return [self.spec.action_dict(r) for r in rows]
