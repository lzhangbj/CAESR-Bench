"""D10 warm-up in the agent container, before the clock. Stdlib only.

    /opt/caesrbench/runtime/bin/python3 /work/.wb-warmup/c4_d10_warmup.py D10.N

GPU identity (uuid written to /work/.cache/wb-gpu-uuid), runtime checks (Python 3.12.14 with
numpy/mujoco/PIL, Blender 4.5.3, g++ for D10.5), the prepared CUDA cache when its receipt
matches this GPU and driver, then the old harness's generic 32x32 Cycles CUDA + OIDN render
(``WARMUP`` of the release's ``runtime/d10_cluster.py``) filling /work/cuda-cache.
Prints ``WB_GPU=<json>`` and ``WB_WARMUP=<json>``; exits non-zero on any failure.
"""
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

BLENDER = '/opt/blender/blender'
CACHE = Path('/work/cuda-cache')
SEED = Path('/opt/caesrbench/cuda-seed')
BASE = Path('/work/tmp/d10-warmup')

# Blender Python text of the old WARMUP, unchanged.
CODE = """import bpy,json
assert bpy.app.version==(4,5,3)
s=bpy.context.scene;s.render.engine='CYCLES';s.cycles.samples=8
p=bpy.context.preferences.addons['cycles'].preferences;p.compute_device_type='CUDA';p.get_devices()
for d in p.devices:d.use=d.type=='CUDA'
assert any(d.use for d in p.devices)
s.cycles.device='GPU';s.cycles.use_denoising=True;s.cycles.denoiser='OPENIMAGEDENOISE';s.cycles.denoising_use_gpu=True
s.render.resolution_x=32;s.render.resolution_y=32;s.render.resolution_percentage=100
s.render.threads_mode='FIXED';s.render.threads=4
bpy.ops.render.render()
print('D10_WARMUP_READY',flush=True)
"""


def run(argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, check=True, **kw).stdout


def gpu_identity():
    line = run(['nvidia-smi', '--query-gpu=uuid,name,driver_version', '--format=csv,noheader'],
               timeout=60).strip().splitlines()[0]
    uuid, name, driver = [x.strip() for x in line.split(',')]
    if not uuid.startswith('GPU-'):
        raise RuntimeError('unexpected GPU uuid ' + uuid)
    Path('/work/.cache').mkdir(parents=True, exist_ok=True)
    Path('/work/.cache/wb-gpu-uuid').write_text(uuid + '\n')
    return {'uuid': uuid, 'name': name, 'driver': driver}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def seed_cache(gpu):
    """Copy the prepared cache if its receipt matches this GPU (as ``prepare_delivery`` did)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        receipt = json.loads((SEED / 'receipt.json').read_text())
    except (OSError, ValueError) as exc:
        return {'seeded': False, 'why': f'no readable receipt: {exc}'}
    want = {'kind': 'generic-blender-cuda-compiled-kernels', 'blender': '4.5.3',
            'gpu_product': gpu['name'], 'driver': gpu['driver']}
    got = {k: receipt.get(k) for k in want}
    if got != want:
        return {'seeded': False, 'why': f'receipt {got} does not match {want}'}
    for rel, row in sorted(receipt['files'].items()):
        src, dst = SEED / 'cache' / rel, CACHE / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if sha256(dst) != row['sha256']:
            raise RuntimeError('seed cache file differs from its receipt: ' + rel)
    return {'seeded': True, 'files': len(receipt['files']), 'inventory_sha256': receipt.get('inventory_sha256')}


def main(task):
    gpu = gpu_identity()
    print('WB_GPU=' + json.dumps(gpu), flush=True)
    checks = {}
    if sys.version_info[:3] != (3, 12, 14):
        raise RuntimeError('Python 3.12.14 required, found ' + sys.version)
    import numpy, mujoco, PIL  # noqa: F401,E401
    checks['python'] = {'version': sys.version.split()[0], 'numpy': numpy.__version__,
                        'mujoco': mujoco.__version__, 'PIL': PIL.__version__}
    version = run([BLENDER, '--version'], timeout=120)
    if 'Blender 4.5.3' not in version:
        raise RuntimeError('Blender 4.5.3 required: ' + version[:200])
    checks['blender'] = version.splitlines()[0]
    checks['gxx'] = run(['g++', '--version'], timeout=60).splitlines()[0]
    checks['cuda_seed'] = seed_cache(gpu)
    BASE.mkdir(parents=True)
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(BASE), 'TMPDIR': str(BASE), 'CUDA_VISIBLE_DEVICES': gpu['uuid'],
           'CUDA_CACHE_PATH': str(CACHE), 'CUDA_CACHE_MAXSIZE': str(1024 ** 3), 'OMP_NUM_THREADS': '1',
           'LD_LIBRARY_PATH': '/opt/blender/lib:/opt/caesrbench/runtime/lib:/usr/lib/x86_64-linux-gnu:'
                              '/lib/x86_64-linux-gnu'}
    start = time.monotonic()
    with (BASE / 'log.txt').open('w') as log:
        result = subprocess.run([BLENDER, '-b', '-t', '4', '--python-exit-code', '1', '--python-expr', CODE],
                                env=env, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    tail = (BASE / 'log.txt').read_text(errors='replace')[-4000:]
    if result.returncode or 'D10_WARMUP_READY' not in tail:
        raise RuntimeError('warm-up render failed: ' + tail)
    shutil.rmtree(BASE)
    checks.update(task=task, generic_cuda_oidn_warmup=True, seconds=round(time.monotonic() - start, 3),
                  cache_bytes=sum(p.stat().st_size for p in CACHE.rglob('*') if p.is_file()))
    print('WB_WARMUP=' + json.dumps(checks), flush=True)


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in [f'D{d}.{i}' for d in (10, 11, 12) for i in range(1, 6)]:
        raise SystemExit('usage: c4_d10_warmup.py D10.N|D11.N|D12.N')
    try:
        main(sys.argv[1])
    except Exception as exc:  # noqa: BLE001 - any failure stops the run
        print('WB_WARMUP_FAILED=' + json.dumps(f'{type(exc).__name__}: {exc}'[:4000]), flush=True)
        sys.exit(1)
