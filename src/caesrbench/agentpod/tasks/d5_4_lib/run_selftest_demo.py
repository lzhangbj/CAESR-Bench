"""Pod: wrapper self-test passes with the final library and fails with build v1 (sincos)."""
import asyncio, json, sys, hashlib
from pathlib import Path
from caesrbench import site_config
from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod.tasks.spec import Material, Resources
OD = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d54f'
ROOTFS = site_config.C2_LOOP / 'r25/D5/d54-pkg-v7/publication/runtime/learner/rootfs'
sys.path.insert(0, str(OD / 'recipe'))
from gate import ENV, LOADER, manifest
S = OD / 'stage-selftest'
mats = [Material.dir(ROOTFS, '/rt', kind='tree', name='rootfs', manifest=json.loads((ROOTFS / 'runtime_manifest.json').read_text())['files']),
        Material.dir(S, '/opt/d54st', name='st', manifest=manifest(S))]
steps = [ec.Step('final', ENV + LOADER + ['/opt/d54st/final/d54support.py', '--selftest', '--library', '/opt/d54st/final/libd54support.so'], seconds=120, allow_failure=True),
         ec.Step('sincos', ENV + LOADER + ['/opt/d54st/v1/d54support.py', '--selftest', '--library', '/opt/d54st/v1/libd54support.so'], seconds=120, allow_failure=True),
         ec.Step('import', ENV + LOADER + ['/opt/d54st/probe/import_check.py'], seconds=120, allow_failure=True)]
st = ec.Stage('selftest', steps=steps, materials=mats, resources=Resources(cpu='2', memory='8Gi', workspace='4Gi', ephemeral_storage='4Gi', gpu=0),
              outputs=[], allow_failure=True)
out = asyncio.run(ec.run_stages([st], Path(sys.argv[1]), order_id='c2-d54f'))
rec = {s['name']: {'exit_code': s.get('exit_code'), 'stdout': (s.get('stdout_tail') or '')[-1500:], 'stderr': (s.get('stderr_tail') or '')[-500:]}
       for s in out['stages']['selftest']['steps']}
summary = {'cleanup_all_gone': out.get('cleanup_all_gone'), 'steps': rec}
(Path(sys.argv[1]) / 'selftest-demo.json').write_text(json.dumps(summary, indent=1))
print(json.dumps(summary, indent=1))
