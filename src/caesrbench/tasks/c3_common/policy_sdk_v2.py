"""Public policy SDK (c3-policy-v2). Shipped as c3_policy_sdk.py; runs inside the policy process.

Protocol (one JSON object per line on stdin/stdout):
  {"op":"init","public_root":...,"case":{...},"seed":0}  ->  {"ready": true}
  {"op":"act","observation":{...}}                          ->  {"action": {...}} or {"stop": true}
Camera arrays arrive as {"path","dtype","shape"} descriptors of .npy files written by the
evaluator; `load_observation` replaces them with numpy arrays.
"""
import json
import sys

import numpy as np


def load_observation(observation):
    out = dict(observation)
    cams = {}
    for name, frame in observation.get('cameras', {}).items():
        f = dict(frame)
        for key in ('rgb', 'depth_m'):
            d = f.get(key)
            if isinstance(d, dict) and 'path' in d:
                arr = np.load(d['path'], allow_pickle=False)
                if list(arr.shape) != list(d['shape']):
                    raise ValueError('camera array shape mismatch for %s.%s' % (name, key))
                f[key] = arr
        cams[name] = f
    out['cameras'] = cams
    return out


def serve(policy_factory):
    """Run the protocol loop. policy_factory(public_root, case, seed) -> object with act(observation) -> action | None."""
    policy = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        op = msg.get('op')
        if op == 'init':
            policy = policy_factory(msg['public_root'], msg['case'], msg.get('seed', 0))
            sys.stdout.write(json.dumps({'ready': True}) + '\n')
        elif op == 'act':
            if policy is None:
                sys.stdout.write(json.dumps({'stop': True, 'error': 'act before init'}) + '\n')
            else:
                action = policy.act(load_observation(msg['observation']))
                sys.stdout.write(json.dumps({'stop': True} if action is None else {'action': action}, allow_nan=False) + '\n')
        elif op == 'terminal':
            if policy is not None and hasattr(policy, 'on_terminal'):
                policy.on_terminal(load_observation(msg['observation']), msg['result'], msg['stop_reason'])
            sys.stdout.write(json.dumps({'ack': True}) + '\n')
        elif op == 'close':
            break
        else:
            sys.stdout.write(json.dumps({'stop': True, 'error': 'unknown op'}) + '\n')
        sys.stdout.flush()
