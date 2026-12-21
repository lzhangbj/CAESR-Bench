"""Model-free D7 (online, single live episode) checks run by the fake agent in the agent Pod.

``python3 /opt/caesrbench/cli/fake/c3_fake_online.py MODE`` with MODE ``finish``, ``steps`` or ``idle``.
Common part: run the task's own ``/public/sdk_example.py`` with ``exec`` so its globals survive an
exception (reported as ``example_exception``, not a failure); client: its ``client`` (``c`` in D7.5),
else ``Client()``; action: its ``action``/``a`` (D7.5), else the ``client.action(**{...})`` literal of
its source (D7.1-D7.4), else a hold-position action from the first observation; then ``get_time`` (``time_left_s`` against
``/work/.caesrbench/deadline.json``), three single steps with that action, and the refusal of the
private simulator operations. Then:

* ``finish``: ``client.finish()``, print the reply's keys, then wait up to 180 s printing a line every
  10 s: the harness is expected to end the session within seconds (the episode has ended); still
  running after 180 s means the automatic end did not happen -> exit 3;
* ``steps``: return 0 (the fake-agent script then runs ``caesrbench-finish``);
* ``idle``: sleep 3600 s (the deadline ends the session).

Writes /work/c3_fake_online.json and prints one JSON summary. Uses only what an agent has.
"""
import ast
import json
import sys
import time
from datetime import datetime

sys.path.insert(0, '/public')

OUT = '/work/c3_fake_online.json'
EXAMPLE = '/public/sdk_example.py'


def _deadline_left():
    with open('/work/.caesrbench/deadline.json') as fh:
        d = json.load(fh)
    if 'deadline_epoch' in d:
        return d['deadline_epoch'] - time.time()
    return datetime.fromisoformat(d['deadline_utc'].replace('Z', '+00:00')).timestamp() - time.time()


def _example_action_literal(path=EXAMPLE):
    """The dict literal of ``<client>.action(**{...})`` in the example source, or None."""
    with open(path) as fh:
        tree = ast.parse(fh.read())
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'action'
                and len(node.keywords) == 1 and node.keywords[0].arg is None):
            return ast.literal_eval(node.keywords[0].value)
    return None


def _save(res):
    with open(OUT, 'w') as fh:
        json.dump(res, fh, indent=1, sort_keys=True, default=str)


def _brief(reply):
    if not isinstance(reply, dict):
        return {'type': type(reply).__name__}
    err = reply.get('error')
    return {'ok': reply.get('ok'), 'error': err.get('code') if isinstance(err, dict) else err,
            'time_left_s': reply.get('time_left_s'), 'control_ticks': reply.get('control_ticks'),
            'terminal': reply.get('terminal') is not None}


def run_example(path=EXAMPLE):
    """Run the task's example; keep its globals even when it raises (D7.1's packaged example reads
    ``obs["budget"]``, which the D7.1 gateway removes). Returns (globals, exception text or None)."""
    with open(path) as fh:
        src = fh.read()
    ns = {'__name__': '__main__', '__file__': path}
    try:
        exec(compile(src, path, 'exec'), ns)
    except Exception as exc:  # noqa: BLE001 - reported, not fatal
        return ns, '%s: %s' % (type(exc).__name__, str(exc)[:300])
    return ns, None


def _hold_action(client, ns):
    """A hold-position action from the first observation, where the interface publishes the applied
    targets in action order (D7.2 ``applied_target_rad``, D7.5 ``applied_target``); else None."""
    from c3_client import observation_from
    obs = ns.get('obs') or ns.get('o')
    if not isinstance(obs, dict):
        obs = observation_from(client.observe())
    for key in ('applied_target', 'applied_target_rad'):
        row = obs.get(key)
        if row is not None and len(row) == client.spec.action_size:
            return client.spec.action_dict([float(x) for x in row])
    return None


def client_and_action(ns, path=EXAMPLE):
    """(client, action, action source): ``ns['action']`` / ``ns['a']``, then the literal of
    ``client.action(**{...})`` in the example source, then a hold-position action."""
    client = ns.get('client') or ns.get('c')
    if client is None:
        from c3_client import Client
        client = Client()
    action = ns.get('action') or ns.get('a')
    if action is not None:
        return client, action, 'example_global'
    literal = _example_action_literal(path)
    if literal is not None:
        return client, client.action(**literal), 'example_literal'
    hold = _hold_action(client, ns)
    return client, hold, 'hold_position' if hold is not None else None


def common(res, expect):
    import c3_rpc
    ns, exc = run_example()
    if exc is not None:
        res['example_exception'] = exc
    client, action, source = client_and_action(ns)
    res['action_source'] = source
    expect(client is not None, 'a client')
    expect(action is not None, 'an action')
    if client is None or action is None:
        return None

    t = client.get_time()
    res['get_time'] = _brief(t)
    expect(t.get('ok') is True, 'get_time answers')
    if t.get('time_left_s') is not None:
        res['time_left_minus_deadline_json_s'] = round(t['time_left_s'] - _deadline_left(), 3)
    expect(t.get('time_left_s') is not None, 'time_left_s in the get_time reply')

    res['steps'] = []
    for _ in range(3):
        r = client.step(action)
        res['steps'].append(_brief(r))
        expect(r.get('ok') is True, 'step accepted')
        if r.get('terminal') is not None:
            break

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
    expect(all(v != 'ACCEPTED' for v in priv.values()), 'private operations refused')
    return client


def main(argv):
    mode = argv[0] if argv else ''
    if mode not in ('finish', 'steps', 'idle'):
        print('usage: c3_fake_online.py finish|steps|idle', file=sys.stderr)
        return 2
    res, failed = {'mode': mode}, []

    def expect(ok, what):
        if not ok:
            failed.append(what)
    try:
        client = common(res, expect)
        if client is not None and mode == 'finish':
            r = client.finish()
            res['finish_reply_keys'] = sorted(r) if isinstance(r, dict) else None
            res['finish'] = _brief(r)
            expect(isinstance(r, dict) and r.get('ok') is True, 'finish accepted')
    except Exception as exc:  # noqa: BLE001
        res['exception'] = '%s: %s' % (type(exc).__name__, str(exc)[:500])
        failed.append('exception')
    res['failed'] = failed
    res['ok'] = not failed
    _save(res)
    print(json.dumps(res, sort_keys=True, default=str), flush=True)
    if failed:
        return 1
    if mode == 'finish':
        print('finish keys: %s' % res.get('finish_reply_keys'), flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 180:
            time.sleep(10)
            print('still running %.0f s after finish(); the session should have ended' % (time.monotonic() - t0),
                  flush=True)
        res['automatic_end'] = False
        _save(res)
        return 3
    if mode == 'idle':
        time.sleep(3600)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
