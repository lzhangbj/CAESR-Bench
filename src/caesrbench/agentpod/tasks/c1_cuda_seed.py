"""Precompiled Cycles CUDA kernel cache for the C1 GPU warmups.

Blender 4.5.3 ships no H100 kernels, so the first Cycles CUDA render in a fresh Pod makes the
driver compile them into ``CUDA_CACHE_PATH`` (``/work/cuda-cache``), about 330-430 s. The seed
is the content of that directory after one successful warmup (only what the driver compiled for
this Blender and this GPU model and driver; no task content) plus ``receipt.json``:

    {"kind": "generic-blender-cuda-compiled-kernels", "blender": "4.5.3", "gpu_product": ...,
     "driver": ..., "files": {rel: {"sha256", "bytes"}}, "inventory_sha256", "made_utc",
     "made_by", "node"}

Host directory: ``<c1_paths.CACHE>/agentpod/cuda-seed/blender-4.5.3`` (``cache/`` + receipt),
``CAESRBENCH_AGENTPOD_CUDA_SEED`` overrides it. It is delivered read-only at
``/opt/caesrbench/cuda-seed``; :data:`SEED_SNIPPET` (prefixed to a warmup command by
:func:`with_seed`) copies the files into the cache only when the receipt matches every GPU of
the Pod, its driver and Blender 4.5.3, verifying each sha256, and prints one line
``WB_CUDA_SEED=<json>``. It never fails the warmup: on any problem the normal compile happens.
Without a seed directory the tasks get no material and the snippet reports ``seeded: false``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from caesrbench.agentpod.tasks.c1_paths import CACHE
from caesrbench.agentpod.tasks.spec import Material

ENV_SEED = 'CAESRBENCH_AGENTPOD_CUDA_SEED'
KIND = 'generic-blender-cuda-compiled-kernels'
BLENDER = '4.5.3'
TARGET = '/opt/caesrbench/cuda-seed'


def seed_path() -> Path:
    """Where the seed is expected (it may not exist)."""
    override = os.environ.get(ENV_SEED)
    return Path(override) if override else CACHE / 'agentpod/cuda-seed' / f'blender-{BLENDER}'


def _receipt(d: Path) -> dict | None:
    try:
        r = json.loads((d / 'receipt.json').read_text())
    except (OSError, ValueError):
        return None
    if (not isinstance(r, dict) or r.get('kind') != KIND or r.get('blender') != BLENDER
            or not isinstance(r.get('files'), dict) or not r['files']):
        return None
    return r


def seed_dir() -> Path | None:
    """The seed directory if it exists and its ``receipt.json`` is readable and of the right kind."""
    d = seed_path()
    return d if d.is_dir() and _receipt(d) is not None else None


def seed_materials() -> list:
    """``[Material at /opt/caesrbench/cuda-seed]`` with a manifest from the receipt, or ``[]``."""
    d = seed_dir()
    if d is None:
        return []
    files = _receipt(d)['files']
    return [Material.dir(d, TARGET, manifest={f'cache/{rel}': row['sha256'] for rel, row in sorted(files.items())})]


# Standard library only; runs with the Pod image's python3 in isolated mode. Always exits 0 and
# prints exactly one WB_CUDA_SEED line (the shell fallback prints it if python3 cannot run).
_PY = r'''
import hashlib, json, os, subprocess, sys
SEED = os.environ.get('WB_CUDA_SEED_DIR', '/opt/caesrbench/cuda-seed')
out = {'seeded': False, 'files': 0, 'why': None, 'gpu_product': None, 'driver': None}
placed = []
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()
try:
    rp = os.path.join(SEED, 'receipt.json')
    if not os.path.isfile(rp):
        raise RuntimeError('no seed receipt at ' + rp)
    r = json.load(open(rp))
    out['gpu_product'], out['driver'] = r.get('gpu_product'), r.get('driver')
    out['inventory_sha256'] = r.get('inventory_sha256')
    if r.get('kind') != 'generic-blender-cuda-compiled-kernels':
        raise RuntimeError('receipt kind %r' % r.get('kind'))
    if r.get('blender') != '4.5.3':
        raise RuntimeError('receipt blender %r is not 4.5.3' % r.get('blender'))
    q = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'],
                       capture_output=True, text=True, timeout=60)
    gpus = [tuple(x.strip() for x in l.split(',')) for l in q.stdout.splitlines() if l.strip()]
    if q.returncode or not gpus:
        raise RuntimeError('nvidia-smi rc=%d, %d GPUs' % (q.returncode, len(gpus)))
    want = (r.get('gpu_product'), r.get('driver'))
    bad = sorted(set(g for g in gpus if g != want))
    if bad:
        raise RuntimeError('GPU/driver %s differ from the receipt %s' % (bad, list(want)))
    files = r.get('files')
    if not isinstance(files, dict) or not files:
        raise RuntimeError('receipt lists no files')
    cache = os.environ.get('CUDA_CACHE_PATH') or '/work/cuda-cache'
    for rel, row in sorted(files.items()):
        parts = rel.split('/')
        if rel.startswith('/') or any(p in ('', '.', '..') for p in parts):
            raise RuntimeError('bad path in receipt: ' + rel)
        if sha(os.path.join(SEED, 'cache', rel)) != row['sha256']:
            raise RuntimeError('seed file differs from its receipt: ' + rel)
    for rel, row in sorted(files.items()):
        dst = os.path.join(cache, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + '.wb-seed-tmp'
        with open(os.path.join(SEED, 'cache', rel), 'rb') as s, open(tmp, 'wb') as d:
            for b in iter(lambda: s.read(1 << 20), b''):
                d.write(b)
        placed.append(tmp)
        if sha(tmp) != row['sha256']:
            raise RuntimeError('copied file differs from its receipt: ' + rel)
        os.replace(tmp, dst)
        placed[-1] = dst
    out.update(seeded=True, files=len(files))
except BaseException as e:
    for p in placed:
        try:
            os.remove(p)
        except OSError:
            pass
    out['why'] = ('%s: %s' % (type(e).__name__, e))[:600]
print('WB_CUDA_SEED=' + json.dumps(out, sort_keys=True), flush=True)
sys.exit(0)
'''

SEED_SNIPPET = (
    'WB_PY=/usr/bin/python3; [ -x "$WB_PY" ] || WB_PY=python3\n'
    '"$WB_PY" -I - <<\'WB_CUDA_SEED_PY\' || echo \'WB_CUDA_SEED={"seeded": false, "files": 0, '
    '"why": "seed step could not run", "gpu_product": null, "driver": null}\'\n'
    + _PY.strip('\n') + '\nWB_CUDA_SEED_PY\n'
)


def with_seed(warmup_cmd: str) -> str:
    """:data:`SEED_SNIPPET` then ``warmup_cmd``; the exit code is ``warmup_cmd``'s."""
    return SEED_SNIPPET + warmup_cmd
