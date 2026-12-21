"""Fake category command for src/tests/test_agentpod_batch.py (no model, no cluster, no real command).

Honours the batch contract: ``--plan-only`` (``WB_PLAN=`` line; exit 3 for a blocking record or a held
lock), ``--recover-stale``, ``--dev-only``/``--eval-only``, exit codes, a record under ``--records-root``
and a development ``run.json`` with ``after_session.final_metrics.total_cost_usd``. Behaviour per cell
comes from the JSON file named by ``$FAKE_SCENARIO``: ``{"root": DIR, "default": {...}, "cells":
{"<budget>/<task>/<slug>": {...}}}`` with keys dev_gpus, dev_pods, eval_gpus, eval_pods, status, exit,
cost (null: no cost), sleep, stale_eval, recover_exit, node, session (dict written as ``run.json``
``session``, e.g. the provider-error fields; absent: no ``session`` key, as in older runs).
"""
import argparse
import datetime
import fcntl
import json
import os
import sys
import time
from pathlib import Path


def utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def main():
    ap = argparse.ArgumentParser()
    for f in ('--task', '--model-slug', '--budget', '--node', '--records-root', '--commit', '--attempt', '--work-dir'):
        ap.add_argument(f)
    for f in ('--dev-only', '--eval-only', '--plan-only', '--recover-stale'):
        ap.add_argument(f, action='store_true')
    a = ap.parse_args()
    sc = json.loads(Path(os.environ['FAKE_SCENARIO']).read_text())
    key = f'{a.budget}/{a.task}/{a.model_slug}'
    cfg = {'dev_gpus': 1, 'dev_pods': 2, 'eval_gpus': 1, 'eval_pods': 1, 'status': 'scored', 'exit': 0,
           'cost': 1.0, 'sleep': 0.3, 'stale_eval': False, 'recover_exit': 0, 'node': 'node1',
           **sc.get('default', {}), **sc.get('cells', {}).get(key, {})}
    root = Path(sc['root'])
    cdir = root / 'fake' / key.replace('/', '_')
    cdir.mkdir(parents=True, exist_ok=True)
    rpath = Path(a.records_root) / a.budget / a.task / f'{a.model_slug}.json'
    rec = json.loads(rpath.read_text()) if rpath.is_file() else None
    status = rec.get('status') if rec else None
    phase = 'dev' if a.dev_only else 'eval' if a.eval_only else 'all'
    with open(root / 'calls.jsonl', 'a') as fh:
        fh.write(json.dumps({'key': key, 'mode': 'plan' if a.plan_only else 'recover' if a.recover_stale else 'run',
                             'phase': phase, 'commit': a.commit, 'node': a.node, 'time': time.time(),
                             'machine_env': os.environ.get('CAESRBENCH_AGENTPOD_MACHINE'),
                             'work_dir': a.work_dir}) + '\n')
    lock = open(cdir / 'lock', 'a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = False
    except OSError:
        held = True
    stale = bool(cfg['stale_eval']) and not (cdir / 'recovered').exists() and not held
    if a.plan_only:
        wb = {'task': a.task, 'model_slug': a.model_slug, 'budget_seconds': int(a.budget), 'phase': phase,
              'dev': {'gpus': cfg['dev_gpus'], 'pods': cfg['dev_pods']},
              'eval': {'gpus_peak': cfg['eval_gpus'], 'pods_peak': cfg['eval_pods'], 'typical_seconds': 100,
                       'worst_seconds': 300},
              'node': cfg['node'], 'existing_status': status,
              'owner_alive': held if status == 'in_progress' else None,
              'stale_eval': stale if status in ('submitted_eval_pending', 'infra_error') else None}
        print('human line')
        print('WB_PLAN=' + json.dumps(wb))
        blocks = ('scored', 'invalid_submission', 'in_progress') + (() if a.eval_only else ('submitted_eval_pending',))
        return 3 if held or status in blocks else 0
    if held:
        return 3
    if a.recover_stale:
        if cfg['recover_exit'] != 0:
            return cfg['recover_exit']
        if status == 'in_progress':
            rec.update(status='infra_error', updated_utc=utc(), note='stale in_progress: owner process gone')
            rpath.write_text(json.dumps(rec))
        (cdir / 'recovered').write_text('1')
        return 0
    blocks = ('scored', 'invalid_submission', 'in_progress') + (() if a.eval_only else ('submitted_eval_pending',))
    if status in blocks:
        return 3
    rpath.parent.mkdir(parents=True, exist_ok=True)
    dev = cdir / f'attempt-{int(time.time() * 1000)}' / 'dev'
    dev.mkdir(parents=True)
    rec = {'status': 'in_progress', 'started_utc': utc(), 'updated_utc': utc(), 'commit': a.commit,
           'run_dir': str(dev), 'attempt': 1}
    rpath.write_text(json.dumps(rec))
    gp = (max(cfg['dev_gpus'], cfg['eval_gpus']), max(cfg['dev_pods'], cfg['eval_pods']))
    with open(root / 'intervals.jsonl', 'a') as fh:
        fh.write(json.dumps({'key': key, 'ev': 'start', 't': time.time(), 'gpus': gp[0], 'pods': gp[1],
                             'model': a.model_slug}) + '\n')
    print('fake cell running', key, flush=True)
    for _ in range(int(cfg.get('spam', 0)) // 1000):
        print('x' * 999, flush=True)
    time.sleep(cfg['sleep'])
    with open(root / 'intervals.jsonl', 'a') as fh:
        fh.write(json.dumps({'key': key, 'ev': 'end', 't': time.time()}) + '\n')
    run = {}
    if cfg['cost'] is not None:
        run['after_session'] = {'final_metrics': {'total_cost_usd': cfg['cost'], 'extra': {'cost_source': 'fake'}}}
    if cfg.get('session') is not None:          # session fields (provider errors), as the runner writes them
        run['session'] = cfg['session']
    if run:
        (dev / 'run.json').write_text(json.dumps(run))
    final = cfg['status'] if not (a.dev_only and cfg['status'] == 'scored') else 'submitted_eval_pending'
    rec.update(status=final, updated_utc=utc())
    rpath.write_text(json.dumps(rec))
    print('fake cell done', key, final, flush=True)
    return cfg['exit']


if __name__ == '__main__':
    sys.exit(main())
