"""Model-free C3 checks run by the fake agent inside the agent Pod.

``python3 demo_agent.py demo``  -- public SDK example plus checks, writes /work/c3_demo.json;
``python3 demo_agent.py hold S`` -- holds one authenticated connection for S seconds.

Uses only what an agent has: /public (the public SDK, with the network
``c3_rpc``), the endpoint file and its own network. Prints one JSON summary.
"""
import json
import os
import socket
import struct
import sys
import time
import uuid

sys.path.insert(0, '/public')

from c3_transport import decode, encode  # noqa: E402
import c3_rpc  # noqa: E402

OUT = '/work/c3_demo.json'


def _deadline_left():
    with open('/work/.caesrbench/deadline.json') as fh:
        return json.load(fh)['deadline_epoch'] - time.time()


def _raw(host, port, frames, timeout=10):
    """Send raw frames on one connection; return decoded replies or the error."""
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError as e:
        return 'connect: %s' % type(e).__name__
    out = []
    try:
        for f in frames:
            payload = encode(f)
            s.sendall(struct.pack('!I', len(payload)) + payload)
            n = struct.unpack('!I', s.recv(4, socket.MSG_WAITALL))[0]
            buf = b''
            while len(buf) < n:
                block = s.recv(n - len(buf))
                if not block:
                    break
                buf += block
            out.append(decode(buf)['response'])
    except (OSError, ValueError, struct.error) as e:
        out.append('closed: %s' % type(e).__name__)
    finally:
        s.close()
    return out


def _tcp(host, port):
    try:
        socket.create_connection((host, int(port)), 5).close()
        return 'connected'
    except OSError as e:
        return '%s: %s' % (type(e).__name__, str(e)[:60])


def _brief(reply):
    keys = ('ok', 'time_left_s', 'requested_actions', 'executed_actions', 'remaining_seconds', 'protocol_version')
    out = {k: reply.get(k) for k in keys if k in reply}
    if reply.get('error'):
        out['error'] = (reply['error'] or {}).get('code')
    obs = reply.get('observation') or (reply.get('observations') or [None])[-1]
    if obs:
        out['tick'] = obs.get('tick')
        out['cameras'] = {n: list(getattr(c.get('rgb'), 'shape', ())) for n, c in (obs.get('cameras') or {}).items()}
    return out


def demo():
    from c3_client import Client, observation_from
    ep = c3_rpc.load_endpoint()
    res = {'endpoint': {'host': ep['host'], 'port': ep['port']}, 'calls': [], 'time_pairs': []}
    client = Client()

    def call(name, fn):
        t = time.monotonic()
        try:
            r = fn()
            row = {'call': name, 'ms': round((time.monotonic() - t) * 1000, 1), **_brief(r)}
        except Exception as e:  # noqa: BLE001
            row = {'call': name, 'exception': '%s: %s' % (type(e).__name__, str(e)[:200])}
            r = None
        res['calls'].append(row)
        if isinstance(r, dict) and r.get('time_left_s') is not None:
            res['time_pairs'].append([r['time_left_s'], round(_deadline_left(), 3)])
        return r

    # --- the public SDK example (sdk_example.py), plus a batch and an export
    call('get_time', client.get_time)
    obs = call('observe', client.observe)
    observation_from(obs)
    with open('/public/scene.json') as fh:
        action = {k: [v] for k, v in json.load(fh)['initial_commands'].items()}
    call('step', lambda: client.step(action))
    call('execute_10', lambda: client.execute([action] * 10, include_images=False))
    call('observe_no_images', lambda: client.observe(include_images=False))
    exported = client.export_actions()
    res['exported_rows'] = len(exported['actions'])
    # --- submission (D8 fixed action sequence) from the exported rows
    os.makedirs('/work/submission', exist_ok=True)
    with open('/work/public_task.json', 'w') as fh:
        json.dump(client.task, fh)
    with open('/work/submission/actions.json', 'w') as fh:
        json.dump({'control_dt_s': exported['control_dt_s'], 'columns': exported['columns'],
                   'actions': exported['actions']}, fh)
    with open('/work/submission/submission.json', 'w') as fh:
        json.dump({'schema_version': 'c3-plan-v2', 'profile': client.task['profile'], 'actions': 'actions.json'}, fh)

    # --- private control operations from the agent Pod: must be refused
    raw = c3_rpc.Client()
    priv = {}
    for name, kw in (('__terminate', {'reason': 'agent'}), ('__activate', {}), ('__harbor_prepare', {}),
                     ('__front_deadline', {'seconds': 99999})):
        r = raw.call(name, **kw)
        priv[name] = (r.get('error') or {}).get('code') if not r.get('ok') else 'ACCEPTED'
    r = raw.call('observe', session_id='guess')
    priv['observe+session_id'] = (r.get('error') or {}).get('code') if not r.get('ok') else 'ACCEPTED'
    raw.close()
    res['private_ops'] = priv
    # --- without / with a wrong public token
    host, port = ep['host'], ep['port']
    req = {'op': 'observe', 'request_id': uuid.uuid4().hex}
    res['no_token'] = {
        'no_hello': _raw(host, port, [req]),
        'empty_token': _raw(host, port, [{'hello': 'c3-net-v1', 'token': ''}, req]),
        'wrong_token': _raw(host, port, [{'hello': 'c3-net-v1', 'token': uuid.uuid4().hex * 2}, req]),
    }
    for k, v in res['no_token'].items():
        res['no_token'][k] = [x.get('error', {}).get('code') if isinstance(x, dict) and not x.get('ok')
                              else ('OK' if isinstance(x, dict) else x) for x in v] if isinstance(v, list) else v
    # --- network reachability from the agent's own process
    proxy = os.environ.get('HTTPS_PROXY', '').replace('http://', '').rstrip('/')
    pip, _, pport = proxy.rpartition(':')
    svc = os.environ.get('WB_CLUSTER_SERVICE_ADDRESS') or '192.0.2.1'     # cluster API service (site value)
    net = {'simulator front %s:%s' % (host, port): _tcp(host, port),
           'simulator mTLS %s:9443' % host: _tcp(host, 9443),
           'simulator %s:22' % host: _tcp(host, 22),
           'proxy %s' % proxy: _tcp(pip, pport) if proxy else 'no proxy',
           'proxy %s:22' % pip: _tcp(pip, 22) if proxy else 'no proxy',
           'direct 1.1.1.1:443': _tcp('1.1.1.1', 443),
           'direct kubernetes %s:443' % svc: _tcp(svc, 443),
           'direct metadata 169.254.169.254:80': _tcp('169.254.169.254', 80)}
    try:
        net['dns example.com'] = 'resolved ' + socket.getaddrinfo('example.com', 443)[0][4][0]
    except OSError as e:
        net['dns example.com'] = type(e).__name__
    res['network'] = net
    call('get_time_end', client.get_time)
    pairs = res['time_pairs']
    res['time_left_minus_deadline_json_s'] = [round(a - b, 3) for a, b in pairs]
    with open(OUT, 'w') as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print(json.dumps({'calls': res['calls'], 'private_ops': priv, 'no_token': res['no_token'],
                      'network': net}, sort_keys=True))
    return 0


def hold(seconds):
    from c3_client import Client
    c = Client()
    first = c.get_time()
    sock = c.rpc._rpc._sock
    t = time.monotonic()
    rows = {'first': {'ok': first.get('ok'), 'time_left_s': first.get('time_left_s')}, 'held_s': seconds}
    with open('/work/c3_hold.json', 'w') as fh:
        json.dump(rows, fh)
    time.sleep(seconds)                     # the connection stays open and idle
    second = c.get_time()
    rows['second'] = {'ok': second.get('ok'), 'time_left_s': second.get('time_left_s'),
                      'held_for_s': round(time.monotonic() - t, 1),
                      'same_connection': c.rpc._rpc._sock is sock}
    with open('/work/c3_hold.json', 'w') as fh:
        json.dump(rows, fh)
    print(json.dumps(rows))
    return 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['hold']:
        sys.exit(hold(float(sys.argv[2])))
    sys.exit(demo())
