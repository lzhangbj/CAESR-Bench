"""Model-free D8 checks run by the fake agent inside the agent Pod, for any D8 task.

``python3 /opt/caesrbench/cli/fake/c3_fake_demo.py`` -- the task-independent version of
``c3/demo_agent.py demo``: runs the task's own ``/public/sdk_example.py`` (one step), a batch of
10 copies of its action, a ``get_time``; writes /work/submission from ``export_actions``; checks
``/public/public_check.py`` on it (valid) and on a broken copy (invalid); checks that the private
simulator operations are refused. Writes /work/c3_fake_demo.json, prints one JSON summary and
exits non-zero when any expectation failed. Uses only what an agent has (/public, the endpoint
file, its own network).
"""
import json
import os
import runpy
import shutil
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, '/public')

OUT = '/work/c3_fake_demo.json'
SUB = '/work/submission'
BAD = '/work/bad_submission'


def _deadline_left():
    with open('/work/.caesrbench/deadline.json') as fh:
        d = json.load(fh)
    if 'deadline_epoch' in d:
        return d['deadline_epoch'] - time.time()
    return datetime.fromisoformat(d['deadline_utc'].replace('Z', '+00:00')).timestamp() - time.time()


def _public_check(path):
    p = subprocess.run([sys.executable, '/public/public_check.py', path], capture_output=True, text=True,
                       timeout=300)
    try:
        out = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {'unparsed_stdout': p.stdout[-500:]}
    return {'exit': p.returncode, 'stderr': p.stderr[-300:], **out}


def demo():
    import c3_rpc
    res, failed = {'time_pairs': []}, []

    def expect(ok, what):
        if not ok:
            failed.append(what)

    # 1. the task's own SDK example (observe + one step); it defines `client` and `action`
    g = runpy.run_path('/public/sdk_example.py')
    client, action = g.get('client'), g.get('action')
    expect(client is not None and action is not None, 'sdk_example defines client and action')
    if client is None or action is None:
        res['failed'] = failed
        return res, failed
    res['example_reply'] = {k: g['reply'].get(k) for k in ('ok', 'requested_actions', 'executed_actions')
                            } if isinstance(g.get('reply'), dict) else None

    # 2. a batch of 10 and get_time; time_left_s against the deadline file
    r = client.execute([action] * 10, include_images=False)
    res['execute_10'] = {k: r.get(k) for k in ('ok', 'requested_actions', 'executed_actions', 'time_left_s')}
    expect(r.get('ok') is True, 'execute a batch of 10 actions')
    for name, reply in (('execute_10', r), ('get_time', client.get_time())):
        if reply.get('time_left_s') is not None:
            res['time_pairs'].append([name, reply['time_left_s'], round(_deadline_left(), 3)])
    expect(len(res['time_pairs']) == 2, 'time_left_s in simulator replies')
    res['time_left_minus_deadline_json_s'] = [round(a - b, 3) for _, a, b in res['time_pairs']]

    # 3. submission from the exported rows (as demo_agent.py)
    exported = client.export_actions()
    res['exported_rows'] = len(exported['actions'])
    expect(res['exported_rows'] >= 1, 'export_actions returns rows')
    os.makedirs(SUB, exist_ok=True)
    with open('/work/public_task.json', 'w') as fh:
        json.dump(client.task, fh)
    with open(SUB + '/actions.json', 'w') as fh:
        json.dump({'control_dt_s': exported['control_dt_s'], 'columns': exported['columns'],
                   'actions': exported['actions']}, fh)
    with open(SUB + '/submission.json', 'w') as fh:
        json.dump({'schema_version': 'c3-plan-v2', 'profile': client.task['profile'], 'actions': 'actions.json'}, fh)

    # 4. public_check: valid on the submission, invalid on a broken copy
    res['public_check_good'] = good = _public_check(SUB)
    expect(good.get('exit') == 0 and good.get('valid') is True and good.get('rows') == res['exported_rows'],
           'public_check accepts the submission')
    if os.path.isdir(BAD):
        shutil.rmtree(BAD)
    shutil.copytree(SUB, BAD)
    with open(BAD + '/actions.json') as fh:
        plan = json.load(fh)
    plan['actions'][0] = plan['actions'][0][:-1]          # one row too short
    with open(BAD + '/actions.json', 'w') as fh:
        json.dump(plan, fh)
    res['public_check_bad'] = bad = _public_check(BAD)
    expect(bad.get('exit') == 1 and bad.get('valid') is False, 'public_check rejects the broken copy')

    # 5. private control operations from the agent Pod: all refused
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
    res['failed'] = failed
    return res, failed


def main():
    try:
        res, failed = demo()
    except Exception as exc:  # noqa: BLE001
        res, failed = {'exception': '%s: %s' % (type(exc).__name__, str(exc)[:500])}, ['exception']
        res['failed'] = failed
    res['ok'] = not failed
    with open(OUT, 'w') as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print(json.dumps(res, sort_keys=True))
    return 0 if res['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
