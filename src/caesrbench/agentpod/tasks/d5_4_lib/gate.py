"""D5.4 component library gate: ONE command, mandatory for every rebuild or image change.

Replays the full reference call log (20,864 calls recorded from the current component service)
through the library + wrapper in ONE fresh offline CPU Pod (uid 1000, D5.4 agent runtime, no
network) via agentpod run_stages, and requires byte-identical outputs for every call that has
outputs and identical ok/error status for every call. The wrapper's start-up self-test and the
`d54support.py --selftest` command also run in the Pod. Writes <run-dir>/gate-result.json and exits
non-zero on any difference or infrastructure failure.

usage (from the repo root, host Python with the agentpod code on PYTHONPATH):
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -B <recipe>/gate.py \
      --library <dir with libd54support.so, d54support.py, selftest.json> \
      --dataset <dir with log.npz, invalid.json> --run-dir <new dir> --order-id <id> \
      [--runtime <learner rootfs>] [--build-info <dir with cflags.txt, ldflags.txt>]
"""
import argparse
import asyncio
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod.tasks.spec import Material, Resources

RECIPE = Path(__file__).resolve().parent
PASS_CONDITION = (
    'PASS iff ALL of: (1) every one of the reference calls is replayed; (2) for every call where the current '
    'service returned outputs, the library returns outputs whose float64 bytes are identical, field by field; '
    '(3) for every call, the status (outputs / error) is identical; (4) for every call that the current '
    'service path refuses, the exception a SupportClient caller observes is identical in type and message '
    'text (client-side JSON refusals and service-side ValueError("invalid support request")); accepted '
    'differences: none; (5) (1)-(4) also hold for a second replay in the same process and for a replay '
    'under the Pod system loader; (6) the wrapper start-up self-test and `d54support.py --selftest` pass; '
    '(7) the runtime contains no stock MuJoCo; (8) all Pods and PVCs are confirmed deleted.')
DEFAULT_RUNTIME = site_config.C2_LOOP / 'r25/D5/d54-pkg-v7/publication/runtime/learner/rootfs'
LIBS = '/rt/opt/lib:/rt/lib/x86_64-linux-gnu:/rt/usr/lib/x86_64-linux-gnu'
LOADER = ['/rt/lib64/ld-linux-x86-64.so.2', '--library-path', LIBS, '/rt/opt/python/bin/python', '-B']
ENV = ['/usr/bin/env', 'PYTHONHOME=/rt/opt/python', f'LD_LIBRARY_PATH={LIBS}', 'PATH=/rt/opt/python/bin:/usr/bin:/bin',
       'PYTHONDONTWRITEBYTECODE=1', 'PYTHONNOUSERSITE=1', 'OPENBLAS_NUM_THREADS=1', 'OMP_NUM_THREADS=1',
       'LANG=C.UTF-8', 'PYTHONPATH=/opt/d54f']


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def manifest(root):
    root = Path(root)
    return {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--library', required=True)
    ap.add_argument('--dataset', required=True)
    ap.add_argument('--run-dir', required=True)
    ap.add_argument('--order-id', required=True)
    ap.add_argument('--runtime', default=str(DEFAULT_RUNTIME))
    ap.add_argument('--build-info')
    ap.add_argument('--seconds', type=float, default=840)
    a = ap.parse_args()
    run_dir = Path(a.run_dir).resolve()
    if run_dir.exists():
        sys.exit(f'run dir {run_dir} exists')
    libdir, data, rootfs = Path(a.library).resolve(), Path(a.dataset).resolve(), Path(a.runtime).resolve()
    stage = run_dir / 'stage-lib' / 'lib'
    stage.mkdir(parents=True)
    for n in ('libd54support.so', 'd54support.py', 'selftest.json'):
        shutil.copyfile(libdir / n, stage / n)
    inputs = {n: sha(stage / n) for n in sorted(manifest(stage))}
    inputs.update({f'dataset/{n}': sha(data / n) for n in ('log.npz', 'invalid.json')})
    mats = [Material.dir(rootfs, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((rootfs / 'runtime_manifest.json').read_text())['files']),
            Material.dir(run_dir / 'stage-lib', '/opt/d54lib', name='lib', manifest=manifest(run_dir / 'stage-lib')),
            Material.dir(data, '/opt/d54data', name='data', manifest=manifest(data)),
            Material.dir(RECIPE / 'pod', '/opt/d54f', name='scripts', manifest=manifest(RECIPE / 'pod'))]
    problems = {m.name: m.check()[:5] for m in mats}
    if any(problems.values()):
        sys.exit(f'material check failed: {problems}')
    cfg = {'out': '/work/output/res', 'data': '/opt/d54data', 'libs': {'lib': '/opt/d54lib/lib'}, 'primary': 'lib',
           'timing_calls': 2000, 'rootfs': '/rt', 'attack': False}
    cj = json.dumps(cfg, sort_keys=True, separators=(',', ':'))
    steps = [ec.Step('selftest', ENV + LOADER + ['/opt/d54lib/lib/d54support.py', '--selftest',
                                                 '--library', '/opt/d54lib/lib/libd54support.so'],
                     seconds=120, allow_failure=True),
             ec.Step('replay', ENV + LOADER + ['/opt/d54f/p2_compare.py', cj], seconds=a.seconds - 120,
                     allow_failure=True)]
    st = ec.Stage('gate', steps=steps, materials=mats,
                  resources=Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0),
                  outputs=['res/'], output_suffixes=('.json', '.npz'), allow_failure=True, output_max_bytes=1 << 30)
    out = asyncio.run(ec.run_stages([st], run_dir, order_id=a.order_id))
    res_dir = Path(out.get('outputs', {}).get('gate', run_dir / 'missing')) / 'res'
    p2 = json.loads((res_dir / 'p2.json').read_text()) if (res_dir / 'p2.json').exists() else {}
    p2s = json.loads((res_dir / 'p2_sysloader.json').read_text()) if (res_dir / 'p2_sysloader.json').exists() else {}
    stage_rec = out.get('stages', {}).get('gate', {})
    steps_rec = {s.get('name'): s for s in stage_rec.get('steps', []) or []}
    selftest_line = (steps_rec.get('selftest', {}).get('stdout_tail') or '').strip().splitlines()[-1:] or ['']
    try:
        selftest = json.loads(selftest_line[0])
    except ValueError:
        selftest = {'ok': False, 'raw': selftest_line[0][:500]}
    v = p2.get('variants', {}).get('lib', {})
    allsum = v.get('summary', {}).get('all', {})
    sysv = p2s.get('variants', {}).get('lib', {}).get('summary', {}).get('all', {})
    calls = p2.get('log', {}).get('calls')
    checks = {
        'pods_cleaned_up': bool(out.get('cleanup_all_gone')),
        'replay_ran': bool(p2.get('done')) and 'error' not in v,
        'all_calls_replayed': allsum.get('calls') == calls and calls is not None,
        'outputs_byte_identical': allsum.get('outputs_differ') == 0 and allsum.get('outputs_compared', 0) > 0,
        'status_identical': allsum.get('status_mismatch') == 0,
        'error_observable_identical': allsum.get('reason_mismatch') == 0
                                      and sysv.get('reason_mismatch') == 0
                                      and v.get('second_replay_all', {}).get('reason_mismatch') == 0,
        'second_replay_identical': v.get('second_replay_all', {}).get('outputs_differ') == 0
                                   and v.get('second_replay_all', {}).get('status_mismatch') == 0,
        'system_loader_identical': sysv.get('outputs_differ') == 0 and sysv.get('status_mismatch') == 0
                                   and sysv.get('calls') == calls,
        'selftest_command_ok': bool(selftest.get('ok')),
        'no_stock_mujoco_in_runtime': p2.get('runtime_scan', {}).get('find_spec_mujoco') is False
                                      and not p2.get('runtime_scan', {}).get('files_with_mj_symbols'),
    }
    build = {}
    if a.build_info:
        for n in ('cflags.txt', 'ldflags.txt'):
            f = Path(a.build_info) / n
            if f.exists():
                build[n] = f.read_text().split()
    observable_diffs = v.get('error_status_pairs', {}).get('_observable_differences', [])
    result = {'schema': 'd54support-gate-2', 'pass_condition': PASS_CONDITION, 'accepted_differences': [],
              'observable_error_differences': observable_diffs[:50], 'date_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
              'verdict': 'PASS' if all(checks.values()) else 'FAIL', 'checks': checks,
              'library_sha256': inputs['libd54support.so'], 'inputs_sha256': inputs,
              'counts': {'calls': calls, 'outputs_compared': allsum.get('outputs_compared'),
                         'outputs_differ': allsum.get('outputs_differ'), 'status_mismatch': allsum.get('status_mismatch'),
                         'error_observable_mismatch': allsum.get('reason_mismatch'),
                         'system_loader': {k: sysv.get(k) for k in ('calls', 'outputs_differ', 'status_mismatch',
                                                                    'reason_mismatch')}},
              'first_difference': v.get('first_difference'), 'error': v.get('error'),
              'cpu_model': p2.get('env', {}).get('cpu_model'), 'cpu_flags': p2.get('env', {}).get('cpu_flags_relevant'),
              'glibc': p2.get('env', {}).get('glibc'), 'runtime_libs': p2.get('env', {}).get('libs'),
              'python': p2.get('env', {}).get('python'), 'uid': p2.get('env', {}).get('uid'),
              'selftest': selftest, 'timing_wrapper': v.get('timing_wrapper'), 'build_flags': build,
              'run': {k: out.get(k) for k in ('ok', 'error', 'cleanup_all_gone', 'seconds_used', 'run_id')},
              'evidence': str(run_dir)}
    (run_dir / 'gate-result.json').write_text(json.dumps(result, indent=1, sort_keys=True, default=str))
    print(json.dumps({'verdict': result['verdict'], 'checks': checks, 'counts': result['counts']}))
    return 0 if result['verdict'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
