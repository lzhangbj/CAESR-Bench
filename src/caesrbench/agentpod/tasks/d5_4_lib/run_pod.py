"""D5.4 library build host driver: one fresh offline CPU Pod through run_stages.

usage: PYTHONPATH=src python3 -B run_pod.py <p1|p2> <run_dir> [json overrides]
p1: trusted reference (stock MuJoCo 3.3.7 service stack + private model).
p2: the D5.4 agent runtime (learner rootfs, NO stock MuJoCo) + the library builds + P1 data;
    comparison (P2) and extraction attempts (P3) as steps of one stage."""
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod.tasks.spec import Material, Resources

OD = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d54f'
PUB = site_config.C2_LOOP / 'r25/D5/d54-pkg-v7/publication'
ROOTFS = PUB / 'runtime/learner/rootfs'
DEPS = PUB / 'runtime/support/dependencies'
PUBLIC = PUB / 'public/public'
ORDER_ID = __import__('os').environ.get('D54_ORDER_ID', 'c2-d54f')
LIBS = '/rt/opt/lib:/rt/lib/x86_64-linux-gnu:/rt/usr/lib/x86_64-linux-gnu'
LOADER = ['/rt/lib64/ld-linux-x86-64.so.2', '--library-path', LIBS, '/rt/opt/python/bin/python', '-B']
BASE_ENV = ['PYTHONHOME=/rt/opt/python', f'LD_LIBRARY_PATH={LIBS}', 'PATH=/rt/opt/python/bin:/usr/bin:/bin',
            'PYTHONDONTWRITEBYTECODE=1', 'PYTHONNOUSERSITE=1', 'OPENBLAS_NUM_THREADS=1',
            'OMP_NUM_THREADS=1', 'LANG=C.UTF-8']


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def tree_manifest(root):
    root = Path(root)
    return {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}


def p1_stage(over):
    cfg = {'out': '/work/output', 'model': '/opt/d54model/scene.xml', 'public': '/public',
           'tmp': '/work/tmp/p1', 'launcher': LOADER, 'demo_steps_a': 300, 'demo_steps_b': 200,
           'n_random': 2000, 'n_penetration': 200, 'service_calls': 3000, 'timing_calls': 2000}
    cfg.update(over)
    mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(DEPS, '/opt/d54deps', kind='tree', name='deps',
                         manifest=json.loads((DEPS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(OD / 'inputs/code', '/opt/d54code', name='code', manifest=tree_manifest(OD / 'inputs/code')),
            Material.dir(OD / 'inputs/model', '/opt/d54model', name='model', manifest=tree_manifest(OD / 'inputs/model')),
            Material.dir(PUBLIC, '/public', kind='tree', name='public'),
            Material.dir(OD / 'pod', '/opt/d54f', name='scripts', manifest=tree_manifest(OD / 'pod'))]
    argv = (['/usr/bin/env'] + BASE_ENV + ['PYTHONPATH=/opt/d54deps:/opt/d54code:/opt/d54f'] + LOADER
            + ['/opt/d54f/p1_reference.py', json.dumps(cfg, sort_keys=True, separators=(',', ':'))])
    res = Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0)
    st = ec.Stage('p1', argv=argv, materials=mats, resources=res, seconds=float(over.get('seconds', 840)),
                  outputs=['p1.json', 'model.mjb', 'log.npz', 'invalid.json', 'contact.npz'],
                  output_suffixes=('.json', '.npz', '.mjb'), allow_failure=True,
                  output_max_bytes=2 << 30)
    return st, cfg, mats


def p2_stage(over):
    variants = over.get('variants', ['v1'])
    lib_root = OD / 'stage-p2' / 'lib'
    data_root = OD / 'stage-p2' / 'data'
    cfg = {'out': '/work/output/res', 'data': '/opt/d54data', 'libs': {v: f'/opt/d54lib/{v}' for v in variants},
           'primary': variants[0], 'timing_calls': 2000, 'rootfs': '/rt', 'attack': over.get('attack', True),
           'attack_lib': '/opt/d54lib/attack/libd54attack.so', 'hook_variant': over.get('hook_variant')}
    cfg.update({k: v for k, v in over.items() if k not in ('variants', 'seconds', 'node', 'compare_seconds',
                                                         'attack_seconds')})
    mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(lib_root, '/opt/d54lib', name='lib', manifest=tree_manifest(lib_root)),
            Material.dir(data_root, '/opt/d54data', name='data', manifest=tree_manifest(data_root)),
            Material.dir(OD / 'pod', '/opt/d54f', name='scripts', manifest=tree_manifest(OD / 'pod'))]
    cj = json.dumps(cfg, sort_keys=True, separators=(',', ':'))
    pyenv = ['/usr/bin/env'] + BASE_ENV + ['PYTHONPATH=/opt/d54f']
    steps = [ec.Step('compare', pyenv + LOADER + ['/opt/d54f/p2_compare.py', cj], seconds=float(over.get('compare_seconds', 600)),
                     allow_failure=True)]
    if cfg['attack']:
        steps.append(ec.Step('attack', pyenv + LOADER + ['/opt/d54f/p3_attack.py', cj],
                             seconds=float(over.get('attack_seconds', 240)), allow_failure=True))
    res = Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                    node_selector={'kubernetes.io/hostname': over['node']} if over.get('node') else None)
    st = ec.Stage('p2', steps=steps, materials=mats, resources=res,
                  outputs=['res/'], output_suffixes=('.json', '.npz'),
                  allow_failure=True, output_max_bytes=1 << 30, create_output_root=True)
    return st, cfg, mats


def strip_stage(over):
    cfg = {'out': '/work/output', 'model': '/opt/d54model/scene.xml', 'public': '/public', 'data': '/opt/d54data'}
    mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(DEPS, '/opt/d54deps', kind='tree', name='deps',
                         manifest=json.loads((DEPS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(OD / 'inputs/code', '/opt/d54code', name='code', manifest=tree_manifest(OD / 'inputs/code')),
            Material.dir(OD / 'inputs/model', '/opt/d54model', name='model', manifest=tree_manifest(OD / 'inputs/model')),
            Material.dir(PUBLIC, '/public', kind='tree', name='public'),
            Material.dir(OD / 'stage-p2/data', '/opt/d54data', name='data', manifest=tree_manifest(OD / 'stage-p2/data')),
            Material.dir(OD / 'pod', '/opt/d54f', name='scripts', manifest=tree_manifest(OD / 'pod'))]
    argv = (['/usr/bin/env'] + BASE_ENV + ['PYTHONPATH=/opt/d54deps:/opt/d54code:/opt/d54f'] + LOADER
            + ['/opt/d54f/p1_strip.py', json.dumps(cfg, sort_keys=True, separators=(',', ':'))])
    res = Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0)
    st = ec.Stage('strip', argv=argv, materials=mats, resources=res, seconds=840.0,
                  outputs=['strip.json', 'model_stripped.mjb', 'probe.npz', 'probe_names.json'],
                  output_suffixes=('.json', '.npz', '.mjb'), allow_failure=True, output_max_bytes=2 << 30)
    return st, cfg, mats


def strip2_stage(over):
    cfg = {'out': '/work/output', 'model': '/opt/d54model/scene.xml', 'public': '/public', 'data': '/opt/d54data',
           'r1_mjb': '/opt/d54r1/model_stripped.mjb'}
    mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(DEPS, '/opt/d54deps', kind='tree', name='deps',
                         manifest=json.loads((DEPS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(OD / 'inputs/model', '/opt/d54model', name='model', manifest=tree_manifest(OD / 'inputs/model')),
            Material.dir(PUBLIC, '/public', kind='tree', name='public'),
            Material.dir(OD / 'stage-p2/data', '/opt/d54data', name='data', manifest=tree_manifest(OD / 'stage-p2/data')),
            Material.dir(OD / 'stage-r2/r1', '/opt/d54r1', name='r1', manifest=tree_manifest(OD / 'stage-r2/r1')),
            Material.dir(OD / 'recipe/pod', '/opt/d54f', name='scripts', manifest=tree_manifest(OD / 'recipe/pod'))]
    argv = (['/usr/bin/env'] + BASE_ENV + ['PYTHONPATH=/opt/d54deps:/opt/d54f'] + LOADER
            + ['/opt/d54f/p1_strip_r2.py', json.dumps(cfg, sort_keys=True, separators=(',', ':'))])
    res = Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0)
    st = ec.Stage('strip2', argv=argv, materials=mats, resources=res, seconds=840.0,
                  outputs=['strip_r2.json', 'model_stripped_r2.mjb', 'probe_r2.npz'],
                  output_suffixes=('.json', '.npz', '.mjb'), allow_failure=True, output_max_bytes=2 << 30)
    return st, cfg, mats


def strip3_stage(over):
    """r3: run from this recipe directory; inputs from over['r2_dir'] (holding model_stripped_r2.mjb)."""
    recipe = Path(__file__).resolve().parent
    cfg = {'out': '/work/output', 'data': '/opt/d54data', 'r2_mjb': '/opt/d54r2/model_stripped_r2.mjb'}
    r2dir = Path(over['r2_dir'])
    mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs',
                         manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(DEPS, '/opt/d54deps', kind='tree', name='deps',
                         manifest=json.loads((DEPS / 'runtime_manifest.json').read_text())['files']),
            Material.dir(OD / 'stage-p2/data', '/opt/d54data', name='data', manifest=tree_manifest(OD / 'stage-p2/data')),
            Material.dir(r2dir, '/opt/d54r2', name='r2', manifest=tree_manifest(r2dir)),
            Material.dir(recipe / 'pod', '/opt/d54f', name='scripts', manifest=tree_manifest(recipe / 'pod'))]
    argv = (['/usr/bin/env'] + BASE_ENV + ['PYTHONPATH=/opt/d54deps:/opt/d54f'] + LOADER
            + ['/opt/d54f/p1_strip_r3.py', json.dumps(cfg, sort_keys=True, separators=(',', ':'))])
    res = Resources(cpu='4', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0)
    st = ec.Stage('strip3', argv=argv, materials=mats, resources=res, seconds=840.0,
                  outputs=['strip_r3.json', 'model_stripped_r3.mjb'],
                  output_suffixes=('.json', '.mjb'), allow_failure=True, output_max_bytes=2 << 30)
    return st, cfg, mats


def main():
    which, run_dir = sys.argv[1], Path(sys.argv[2]).resolve()
    over = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
    st, cfg, mats = {'p1': p1_stage, 'p2': p2_stage, 'strip': strip_stage, 'strip2': strip2_stage, 'strip3': strip3_stage}[which](over)
    problems = {m.name: m.check()[:5] for m in mats}
    if any(problems.values()):
        raise SystemExit(f'material check failed: {problems}')
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'driver.json').write_text(json.dumps(
        {'which': which, 'cfg': cfg, 'material_check': problems,
         'pod_scripts': {p.name: sha(p) for p in sorted((OD / 'pod').glob('*')) if p.is_file()}},
        indent=1, sort_keys=True))
    out = asyncio.run(ec.run_stages([st], run_dir, order_id=ORDER_ID))
    print(json.dumps({k: out.get(k) for k in ('ok', 'error', 'cleanup_all_gone', 'seconds_used', 'outputs',
                                               'timings')}, indent=1, default=str))


if __name__ == '__main__':
    main()
