"""Model-free D9 checks run by the fake agent inside the agent Pod, for any D9 task.

``python3 /opt/caesrbench/cli/fake/c3_fake_policy_demo.py`` -- through the public SDK
(``c3_client.Client`` over the network): ``get_time``; ``observe``; ``reset(case=<second
development case of /public/cases>)``; one ``step`` and one two-action ``execute`` with the
example action of ``/public/sdk_example.py`` (read as data: the literal of its
``client.action(**{...})`` call); ``time_left_s`` against ``/work/.caesrbench/deadline.json``.
Builds /work/submission from the public template files (``policy_template.py`` ->
``policy.py``, ``submission_example.json`` -> ``submission.json``, a ``summary.md`` and a copy
of ``c3_policy_sdk.py`` when the template imports it); checks ``/public/public_check.py`` on it
(valid) and on a broken copy (invalid); runs ``/public/run_policy.py run /work/submission --max-steps 5``
on it; checks that the private simulator operations are
refused. Writes /work/c3_fake_policy_demo.json, prints one JSON summary and exits non-zero when
any expectation failed. Uses only what an agent has (/public, the endpoint file, its network).
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, '/public')

PUBLIC = '/public'
OUT = '/work/c3_fake_policy_demo.json'
SUB = '/work/submission'
BAD = '/work/bad_submission'


def _deadline_left():
    with open('/work/.caesrbench/deadline.json') as fh:
        d = json.load(fh)
    if 'deadline_epoch' in d:
        return d['deadline_epoch'] - time.time()
    return datetime.fromisoformat(d['deadline_utc'].replace('Z', '+00:00')).timestamp() - time.time()


def _public_check(path):
    p = subprocess.run([sys.executable, PUBLIC + '/public_check.py', path], capture_output=True, text=True,
                       timeout=300)
    try:
        out = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {'unparsed_stdout': p.stdout[-500:]}
    return {'exit': p.returncode, 'stderr': p.stderr[-300:], **out}


def example_action_fields(source):
    """The literal keyword dict of the example's ``client.action(**{...})`` call (None when absent)."""
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'action'
                and len(node.keywords) == 1 and node.keywords[0].arg is None):
            return ast.literal_eval(node.keywords[0].value)
    return None


def build_submission(directory, task):
    """/work/submission from the public template files."""
    os.makedirs(directory, exist_ok=True)
    with open(PUBLIC + '/policy_template.py') as fh:
        template = fh.read()
    with open(os.path.join(directory, 'policy.py'), 'w') as fh:
        fh.write(template)
    if 'c3_policy_sdk' in template:
        shutil.copy(PUBLIC + '/c3_policy_sdk.py', os.path.join(directory, 'c3_policy_sdk.py'))
    with open(PUBLIC + '/submission_example.json') as fh:
        meta = json.load(fh)
    meta['profile'] = task['profile']
    meta['command'] = ['python3', '/submission/policy.py']
    with open(os.path.join(directory, 'submission.json'), 'w') as fh:
        json.dump(meta, fh, indent=2)
    with open(os.path.join(directory, 'summary.md'), 'w') as fh:
        fh.write('Fake agent (c3-d9dev): the public policy template, unchanged. Not a solver.\n')
    return sorted(os.listdir(directory))


def demo():
    import c3_rpc
    from c3_client import Client
    res, failed = {'time_pairs': []}, []

    def expect(ok, what):
        if not ok:
            failed.append(what)

    client = Client()
    task = client.task
    res['task'] = {k: task.get(k) for k in ('task_id', 'profile', 'mode')}
    expect(task.get('mode') == 'policy', 'task mode is policy')

    def timed(name, reply):
        if isinstance(reply, dict) and reply.get('time_left_s') is not None:
            res['time_pairs'].append([name, reply['time_left_s'], round(_deadline_left(), 3)])
        return reply

    r = timed('get_time', client.get_time())
    res['get_time'] = {k: r.get(k) for k in ('ok', 'remaining_seconds', 'total_seconds', 'time_left_s')}
    expect(r.get('ok') is True, 'get_time')

    r = timed('observe', client.observe(include_images=False))
    res['observe'] = {'ok': r.get('ok'), 'tick': (r.get('observation') or {}).get('tick'),
                      'case_file_keys': sorted(r.get('case_file') or {})}
    expect(r.get('ok') is True, 'observe')

    cases = sorted(n[:-len('.json')] for n in os.listdir(PUBLIC + '/cases') if n.endswith('.json'))
    res['public_cases'] = cases
    expect(len(cases) >= 2, 'at least two public development cases')
    case = cases[1] if len(cases) >= 2 else None
    r = timed('reset', client.reset(case=case))
    res['reset'] = {'case': case, 'ok': r.get('ok'), 'tick': (r.get('observation') or {}).get('tick'),
                    'error': r.get('error')}
    expect(r.get('ok') is True, f'reset(case={case!r})')

    with open(PUBLIC + '/sdk_example.py') as fh:
        fields = example_action_fields(fh.read())
    expect(fields is not None, 'sdk_example shows an example action')
    if fields is not None:
        action = client.action(**fields)
        r = timed('step', client.step(action, include_images=False))
        res['step'] = {k: r.get(k) for k in ('ok', 'requested_actions', 'executed_actions', 'stop_reason', 'error')}
        expect(r.get('ok') is True, 'step with the example action')
        r = timed('execute', client.execute([action, action], include_images=False))
        res['execute_2'] = {k: r.get(k) for k in ('ok', 'requested_actions', 'executed_actions', 'stop_reason',
                                                  'error')}
        expect(r.get('ok') is True, 'execute two example actions')
    r = timed('get_time_2', client.get_time())
    expect(len(res['time_pairs']) >= 3, 'time_left_s in simulator replies')
    res['time_left_minus_deadline_json_s'] = [round(a - b, 3) for _, a, b in res['time_pairs']]
    expect(all(abs(d) < 30 for d in res['time_left_minus_deadline_json_s']),
           'time_left_s agrees with deadline.json within 30 s')

    # submission from the public template files; public_check valid, broken copy invalid
    if os.path.isdir(SUB):
        shutil.rmtree(SUB)
    res['submission_files'] = build_submission(SUB, task)
    res['public_check_good'] = good = _public_check(SUB)
    expect(good.get('exit') == 0 and good.get('valid') is True and good.get('profile') == task['profile'],
           'public_check accepts the template submission')
    if os.path.isdir(BAD):
        shutil.rmtree(BAD)
    shutil.copytree(SUB, BAD)
    os.remove(os.path.join(BAD, 'summary.md'))
    res['public_check_bad'] = bad = _public_check(BAD)
    expect(bad.get('exit') == 1 and bad.get('valid') is False, 'public_check rejects the copy without summary.md')
    shutil.rmtree(BAD)

    # the development trial-run script on the template policy
    p = subprocess.run([sys.executable, PUBLIC + '/run_policy.py', 'run', SUB, '--max-steps', '5'],
                       capture_output=True, text=True, timeout=600)
    try:
        rp = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        rp = {'unparsed_stdout': p.stdout[-500:], 'stderr': p.stderr[-500:]}
    res['run_policy'] = {k: rp.get(k) for k in ('status', 'fault', 'start_tick', 'episode_tick', 'executed_steps',
                                               'callbacks', 'timing', 'terminal', 'terminal_notification_delivered',
                                               'simulator_calls', 'error', 'unparsed_stdout', 'stderr')}
    res['run_policy']['exit'] = p.returncode
    expect(p.returncode == 0 and rp.get('status') in ('stopped', 'max_steps', 'world_terminal'),
           'run_policy.py runs the template policy')
    expect(isinstance(rp.get('terminal'), dict) and 'score' not in rp['terminal'], 'run_policy.py terminal without score')
    expect(rp.get('terminal_notification_delivered') is True, 'run_policy.py terminal notification acknowledged')
    expect(not any(k.startswith('_') for k in (rp.get('simulator_calls') or {})), 'run_policy.py public operations only')
    left = subprocess.run(['sh', '-c', 'ps -eo args | grep -c "[/]work/submission/policy.py"'],
                          capture_output=True, text=True)
    res['run_policy']['leftover_policy_processes'] = left.stdout.strip()
    expect(left.stdout.strip() == '0', 'no policy process left behind')

    # private control operations from the agent Pod: all refused
    raw = c3_rpc.Client()
    priv = {}
    for name, kw in (('__terminate', {'reason': 'agent'}), ('__activate', {}), ('__harbor_prepare', {}),
                     ('__front_deadline', {'seconds': 99999}), ('__reset_case', {'case': cases[0] if cases else 'dev_1'})):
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
        json.dump(res, fh, indent=1, sort_keys=True, default=str)
    print(json.dumps(res, sort_keys=True, default=str))
    return 0 if res['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
