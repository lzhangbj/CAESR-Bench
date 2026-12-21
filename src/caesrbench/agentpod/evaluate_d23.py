"""D2.3 post-acceptance evaluation without the nested gVisor guest.

The old independent post job ran one ``judge`` stage: ``runtime/judge.py`` in the
gVisor guest of a GPU Pod, with the accepted submission, the public case files,
the private references and the scorer side by side. Inside it, the scorer
(``evaluate_supported``) renders the submitted scene with Blender/CUDA through
``reconstruction_render.render_states`` and compares the pixels with the private
photographs, masks and landmarks.

Default (``mode='pod'``; for D2.x the submission is pure data):

* the host copies the frozen submission (no links, bounded), checks file types,
  JSON, PNG structure and runs the existing D2 acceptance validator;
* one fresh **scoring Pod** (``AgentPodEnvironment``: uid 1000, no capabilities, no
  service-account token, *empty* egress list) gets the old guest layout re-loaded
  from our own sources (Blender, cp310 wheels, /public, /stage/runtime,
  /stage/private, /stage/submission, all read-only) and runs the unchanged
  ``python3 /stage/runtime/judge.py`` (no agent code is executed);
* only ``/work/results/report.json`` is copied out (bounded, no links) and
  re-checked on the host with the existing D2 consumer ``score_case_report``.

Alternative ``mode='split'`` (built first; keeps references off any Pod):

* **capture Pod** (``AgentPodEnvironment``: uid 1000, no capabilities, no
  service-account token, *empty* egress list). Materials are re-loaded from our
  own published sources (Blender 4.5.3 + wheels, system libraries, the renderer
  modules ``caesrbench.domains``/``perception`` of the package runtime). It never
  receives private references, the scorer, or agent code: only the render jobs
  that the trusted scorer derived from the submission (validated mesh scene JSON,
  camera, size) and the unchanged constant Blender worker of the package.
* **host judge**: the package's ``runtime/judge.py`` (paths re-pointed, nothing
  else changed) runs under ``/usr/bin/python3.10 -I`` with the same cp310 wheels
  the guest had. ``render_states`` finds Blender through ``CAESRBENCH_BLENDER``;
  that points at a small shim which forwards each Blender call to the capture
  Pod and brings the PNGs and the receipt back as untrusted data (bounded,
  regular files only, no links, PNG/JSON/text only).

Generic parts (``start_offline_pod``, ``stop_pod``, ``compare_reports``, now in
:mod:`evaluate_common`; ``RenderBridge``, ``rewrite_paths``) are task-independent; D2.3 specifics are
the paths, the mounts and the judge entry.

    PYTHONPATH=src python3 -m caesrbench.agentpod.evaluate_d23 \\
        --submission <accepted/artifact> --run-dir .cache/harbor/agentpod/<batch>/<run> \\
        --old-report <old report.json> [--mode split]
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from pathlib import Path

from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import (RUN_LABEL, Phases, PodStartFailed, _utc, _write,  # noqa: F401
                                                all_created_confirmed, compare_reports, copy_tree_bounded,
                                                sha256_file, start_offline_pod, stop_pod)
from caesrbench.agentpod.backend import get_backend
from caesrbench.agentpod.backend_common import PodBackend

TASK_ID = 'D2.3'
REPO = Path(__file__).resolve().parents[3]
DEFAULT_PUBLISHED = REPO / '.cache/harbor/d23-podharness-r13-prepare-v1/published'
H100_SELECTOR = {'nvidia.com/gpu.product': 'NVIDIA-H100-80GB-HBM3'}
HOST_PYTHON = '/usr/bin/python3.10'          # guest had Ubuntu python 3.10.12
POD_RENDER_ROOT = '/work/render'
POD_RENDERER = '/opt/caesrbench/renderer'    # package_root argument of the Blender worker
SUBMISSION_MAX_BYTES = 512 << 20             # D2 acceptance limit
PNG_MAX_BYTES = 64 << 20
RECEIPT_MAX_BYTES = 64 << 10
LOG_MAX_BYTES = 8 << 20
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
_RID = re.compile(r'[0-9a-f]{16}')

# Literal paths of runtime/judge.py (guest layout) and what they become on the host.
JUDGE_LITERALS = ('"/stage/runtime"', '"/stage/submission"', '"/public/scene_contract.json"',
                  '"/public"', '"/stage/private"', '"/work/case"', '"/work/results/report.json"')

# Blender stand-in for render_states: forwards one call to the capture Pod via a spool dir.
BLENDER_SHIM = r'''#!/usr/bin/python3 -I
import json, os, pathlib, sys, time, uuid
a = sys.argv[1:]
fixed = ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python']
if len(a) != 11 or a[:6] != fixed or a[7] != '--':
    print('caesrbench shim: unsupported blender invocation'); sys.exit(2)
spool = pathlib.Path(os.environ['WB_RENDER_SPOOL'])
rid = uuid.uuid4().hex[:16]
req = {'id': rid, 'worker': a[6], 'jobs': a[8], 'package_root': a[9], 'receipt': a[10],
       'omp_num_threads': os.environ.get('OMP_NUM_THREADS', '')}
tmp = spool / 'req' / (rid + '.tmp')
tmp.write_text(json.dumps(req)); tmp.rename(spool / 'req' / (rid + '.json'))
resp = spool / 'resp' / (rid + '.json')
while not resp.exists():
    time.sleep(0.2)
r = json.loads(resp.read_text())
sys.stdout.write(r.get('log', '')); sys.stdout.flush()
sys.exit(int(r['rc']))
'''

# Host interpreter bootstrap: vendor wheels first, then run the (re-pointed) judge as __main__.
JUDGE_BOOTSTRAP = r'''
import sys
vendor, judge = sys.argv[1], sys.argv[2]
sys.path.insert(0, vendor)
sys.argv = [judge]
src = open(judge, 'rb').read()
exec(compile(src, judge, 'exec'), {'__name__': '__main__', '__file__': judge})
'''


# --------------------------------------------------------------------------- pure helpers
def rewrite_paths(source: bytes, mapping: dict[str, str]) -> bytes:
    """Replace each quoted literal path exactly once (refuse if the script changed)."""
    text = source.decode()
    for literal, target in mapping.items():
        if text.count(literal) != 1:
            raise ValueError(f'judge literal {literal} occurs {text.count(literal)} times')
        text = text.replace(literal, json.dumps(str(target)))
    return text.encode()


def worker_literal(render_source: Path) -> bytes:
    """The constant Blender worker (``WORKER``) of ``reconstruction_render.py``, without importing it."""
    tree = ast.parse(Path(render_source).read_bytes())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'WORKER'
                                                for t in node.targets):
            return node.value.value.encode()
    raise ValueError('WORKER not found in ' + str(render_source))


def check_render_outputs(out_dir: Path, n_jobs: int) -> dict:
    """Validate what came back from the capture Pod (already extracted without links)."""
    allowed = {f'{i}.png' for i in range(n_jobs)} | {'receipt.json', 'render.log'}
    found = {}
    for p in Path(out_dir).rglob('*'):
        rel = p.relative_to(out_dir).as_posix()
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f'unexpected entry {rel}')
        if p.is_dir():
            raise ValueError(f'unexpected directory {rel}')
        if rel not in allowed:
            raise ValueError(f'unexpected file {rel}')
        size = p.stat().st_size
        limit = PNG_MAX_BYTES if rel.endswith('.png') else (
            RECEIPT_MAX_BYTES if rel == 'receipt.json' else LOG_MAX_BYTES)
        if size > limit:
            raise ValueError(f'{rel}: {size} bytes > {limit}')
        if rel.endswith('.png'):
            with open(p, 'rb') as f:
                if f.read(8) != PNG_MAGIC:
                    raise ValueError(f'{rel} is not a PNG')
        if rel == 'receipt.json':
            json.loads(p.read_text())   # must be JSON
        found[rel] = {'bytes': size, 'sha256': sha256_file(p)}
    return found


# --------------------------------------------------------------------------- Pod helpers
class RenderBridge:
    """Serves Blender calls of the host judge on the capture Pod (one at a time)."""

    def __init__(self, env, spool: Path, worker: bytes, ph: Phases, *, pod_renderer: str = POD_RENDERER,
                 pod_root: str = POD_RENDER_ROOT, blender: str = '/opt/blender/blender',
                 render_timeout_sec: float = 3600):
        self.env, self.spool, self.worker, self.ph = env, Path(spool), worker, ph
        self.pod_renderer, self.render_timeout_sec = pod_renderer, render_timeout_sec
        self.pod_root, self.blender = pod_root, blender
        for d in ('req', 'resp', 'out'):
            (self.spool / d).mkdir(parents=True, exist_ok=True)
        self.records: list[dict] = []

    def shim(self) -> Path:
        path = self.spool / 'blender'
        path.write_text(BLENDER_SHIM)
        path.chmod(0o755)
        return path

    def _respond(self, rid: str, rc: int, log: str):
        tmp = self.spool / 'resp' / f'{rid}.tmp'
        tmp.write_text(json.dumps({'rc': rc, 'log': log[-(1 << 20):]}))
        tmp.rename(self.spool / 'resp' / f'{rid}.json')

    async def handle(self, req_path: Path):
        t = time.monotonic()
        req = json.loads(req_path.read_text())
        rid = req.get('id', '')
        if not _RID.fullmatch(rid):
            raise ValueError('bad request id')
        rec = {'id': rid, 'utc': _utc()}
        try:
            rc, log = await self._render(req, rec)
        except Exception as exc:  # noqa: BLE001 - the judge sees a failed Blender run
            rc, log = 97, f'caesrbench render bridge error: {type(exc).__name__}: {exc}'
            rec['error'] = log[:1000]
        rec.update(rc=rc, seconds=round(time.monotonic() - t, 3))
        self.records.append(rec)
        self.ph.log('render', **rec)
        self._respond(rid, rc, log)

    async def _render(self, req: dict, rec: dict):
        host_dir = Path(req['jobs']).parent
        if Path(req['worker']).read_bytes() != self.worker:
            raise ValueError('Blender worker differs from the package constant')
        if Path(req['receipt']).parent != host_dir or Path(req['worker']).parent != host_dir:
            raise ValueError('unexpected render paths')
        jobs = json.loads(Path(req['jobs']).read_bytes())
        pod_dir = f'{self.pod_root}/{req["id"]}'
        for i, job in enumerate(jobs['jobs']):
            if Path(job['output']) != host_dir / f'{i}.png':
                raise ValueError('unexpected render output path')
            job['output'] = f'{pod_dir}/{i}.png'
        n = len(jobs['jobs'])
        data = json.dumps(jobs, allow_nan=False).encode()
        rec.update(jobs=n, jobs_bytes=len(data), jobs_sha256=hashlib.sha256(data).hexdigest())
        await self.env.put_file_bytes(f'{pod_dir}/jobs.json', data)
        await self.env.put_file_bytes(f'{pod_dir}/worker.py', self.worker)
        omp = req.get('omp_num_threads') or ''
        if not omp.isdigit():
            raise ValueError('bad OMP_NUM_THREADS')
        cmd = (f'cd {pod_dir} && {self.blender} --background --factory-startup --disable-autoexec '
               f'--python-exit-code 1 --python worker.py -- jobs.json {self.pod_renderer} receipt.json '
               f'> render.log 2>&1; rc=$?; rm -f jobs.json worker.py; exit $rc')
        t = time.monotonic()
        res = await self.env.exec(cmd, env={'OMP_NUM_THREADS': omp, 'PYTHONNOUSERSITE': '1'},
                                  timeout_sec=int(self.render_timeout_sec))
        rec['pod_seconds'] = round(time.monotonic() - t, 3)
        out = self.spool / 'out' / req['id']
        await self.env.download_dir(pod_dir, out)
        await self.env.exec(f'rm -rf {pod_dir}', timeout_sec=120)
        rec['outputs'] = check_render_outputs(out, n)
        log = (out / 'render.log').read_text(errors='replace') if (out / 'render.log').exists() else ''
        if res.return_code == 0:
            for i in range(n):
                src = out / f'{i}.png'
                if src.exists():
                    shutil.copyfile(src, host_dir / f'{i}.png')
            if (out / 'receipt.json').exists():
                shutil.copyfile(out / 'receipt.json', req['receipt'])
        return res.return_code, log

    async def serve(self, proc: asyncio.subprocess.Process):
        done = set()
        while True:
            for p in sorted((self.spool / 'req').glob('*.json')):
                if p.name not in done:
                    done.add(p.name)
                    await self.handle(p)
            if proc.returncode is not None:
                return
            try:
                await asyncio.wait_for(proc.wait(), 0.3)
            except asyncio.TimeoutError:
                pass


# --------------------------------------------------------------------------- D2.3
def prepare_vendor(runtime_root: Path, dest: Path) -> list[dict]:
    """Unpack the cp310 wheels of the judge runtime exactly as the guest installer did."""
    m = json.loads((runtime_root / 'runtime_manifest.json').read_bytes())
    rows = []
    marker = dest / '.complete.json'
    wheels = sorted((sha, row['urls'][0].rsplit('/', 1)[-1]) for sha, row in m['assets'].items()
                    if row['role'] == 'cp310')
    if marker.exists() and json.loads(marker.read_text()) == [list(w) for w in wheels]:
        return [{'sha256': s, 'wheel': w, 'reused': True} for s, w in wheels]
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for sha, name in wheels:
        data = (runtime_root / 'assets' / sha).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError('wheel digest mismatch ' + name)
        subprocess.run([HOST_PYTHON, '-I', '-c', rl.WHEEL_UNPACK, str(dest)], input=data, check=True)
        rows.append({'sha256': sha, 'wheel': name})
    marker.write_text(json.dumps([list(w) for w in wheels]))
    return rows


def capture_mounts(published: Path, host_dir: Path) -> tuple[list, rl.RuntimeLayout]:
    """Blender + system libraries from the runtime layout (judge runtime), plus the renderer modules only."""
    runtime_root = published / 'post-runtime'
    rl.prepare_host_files(TASK_ID, runtime_root, host_dir)
    layout = rl.runtime_layout(TASK_ID, package_root=published / 'package', runtime_root=runtime_root,
                               host_dir=host_dir, verify=True)
    renderer = host_dir / 'renderer'
    src = published / 'package/runtime/caesrbench'
    (renderer / 'caesrbench').mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src / '__init__.py', renderer / 'caesrbench/__init__.py')
    for sub in ('domains', 'perception'):
        shutil.copytree(src / sub, renderer / 'caesrbench' / sub, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__'))
    mounts = [m for m in layout.mounts if m.name in ('blender', 'lib')]
    mounts.append(rl.Mount('renderer', POD_RENDERER, True, (rl.Source('dir', renderer),)))
    return mounts, layout


def scoring_mounts(published: Path, host_dir: Path, submission: Path) -> tuple[list, rl.RuntimeLayout]:
    """Single scoring Pod: the guest layout of the old judge stage, re-loaded from our sources.

    /opt/blender, /opt/vendor (+ python3.10 dist-packages alias), /public and the
    system libraries come from the runtime layout of the judge runtime; /stage/runtime,
    /stage/private and /stage/submission (the host-validated copy) are added read-only.
    """
    runtime_root = published / 'post-runtime'
    rl.prepare_host_files(TASK_ID, runtime_root, host_dir)
    layout = rl.runtime_layout(TASK_ID, package_root=published / 'package', runtime_root=runtime_root,
                               host_dir=host_dir, verify=True)
    case = published / 'package/cases' / TASK_ID
    mounts = [m for m in layout.mounts if m.name in ('blender', 'vendor', 'public', 'lib')]
    mounts += [rl.Mount('stage-runtime', '/stage/runtime', True, (rl.Source('dir', published / 'package/runtime'),)),
               rl.Mount('stage-private', '/stage/private', True, (rl.Source('dir', case / 'private'),)),
               rl.Mount('stage-submission', '/stage/submission', True, (rl.Source('dir', submission),))]
    return mounts, layout


# --------------------------------------------------------------------------- host checks
SUBMISSION_SUFFIXES = {'.json', '.png', '.md', '.txt'}     # content-checked; other types are opaque
FILE_MAX_BYTES = 512 << 20
PNG_MAX_SIDE = 8192
REPORT_MAX_BYTES = 16 << 20


def check_png(path: Path, max_side: int = PNG_MAX_SIDE) -> dict:
    """Structural PNG check without a decoder: signature, IHDR bounds, chunk CRCs, IEND,
    and an IDAT stream that inflates to at most the size its header allows."""
    import struct
    import zlib
    data = Path(path).read_bytes()
    if data[:8] != PNG_MAGIC:
        raise ValueError(f'{path.name}: not a PNG')
    pos, chunks, idat = 8, [], zlib.decompressobj()
    width = height = None
    limit = inflated = 0
    while pos + 12 <= len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if len(body) != n or pos + 12 + n > len(data):
            raise ValueError(f'{path.name}: truncated chunk')
        if struct.unpack('>I', data[pos + 8 + n:pos + 12 + n])[0] != zlib.crc32(kind + body):
            raise ValueError(f'{path.name}: chunk CRC mismatch')
        if not chunks and kind != b'IHDR':
            raise ValueError(f'{path.name}: IHDR must come first')
        if kind == b'IHDR':
            width, height, depth, color = struct.unpack('>IIBB', body[:10])
            if not (0 < width <= max_side and 0 < height <= max_side) or depth not in (1, 2, 4, 8, 16):
                raise ValueError(f'{path.name}: IHDR out of bounds')
            limit = height * (1 + width * 8 * max(1, depth // 8))   # generous: 8 bytes/pixel
        elif kind == b'IDAT':
            inflated += len(idat.decompress(body, limit + 1 - inflated))
            if inflated > limit:
                raise ValueError(f'{path.name}: image data larger than its header allows')
        chunks.append(kind)
        pos += 12 + n
        if kind == b'IEND':
            break
    if not chunks or chunks[-1] != b'IEND' or b'IDAT' not in chunks:
        raise ValueError(f'{path.name}: missing IDAT/IEND')
    return {'width': width, 'height': height}


def prevalidate_submission(root: Path, task_id: str = TASK_ID) -> dict:
    """Host gate before anything enters the scoring Pod (copy already link-free and bounded),
    same rules as ``tasks.d2.prevalidate_d2``: regular files/directories only, executable bits
    stripped (``0644``), per-file bound, ``.json`` parses, ``.png`` passes :func:`check_png`,
    ``.md``/``.txt`` are UTF-8; any other file is OPAQUE data (size bound only, listed under
    ``opaque``). Then the existing D2 acceptance validator (``inspect_package``: paths, byte
    limits, manifest hashes)."""
    root = Path(root)
    rows, opaque = {}, {}
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f'{rel}: not a regular file or directory')
        if p.is_dir():
            continue
        p.chmod(0o644)
        size = p.stat().st_size
        if size > FILE_MAX_BYTES:
            raise ValueError(f'{rel}: {size} bytes')
        row, suffix = {'bytes': size}, p.suffix.lower()
        if suffix == '.json':
            json.loads(p.read_bytes())
        elif suffix == '.png':
            row.update(check_png(p))
        elif suffix in SUBMISSION_SUFFIXES:
            p.read_bytes().decode('utf-8')
        else:
            opaque[rel] = size
        rows[rel] = row
    from caesrbench.runtime import d2_reconstruction_submission as validator
    result = validator.inspect_package(root, task_id)
    return {'files': rows, 'opaque': opaque, 'inspect_package_files': len(result['files'])}


def check_report(path: Path, task_id: str = TASK_ID) -> dict:
    """Re-check the copied-out report on the host and convert it with the existing D2 consumer."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > REPORT_MAX_BYTES:
        raise ValueError('report.json missing, linked or too large')
    report = json.loads(path.read_bytes(), parse_constant=lambda c: (_ for _ in ()).throw(
        ValueError('non-finite number in report')))
    if not isinstance(report, dict):
        raise ValueError('report is not an object')
    if report.get('status') != 'invalid_submission':
        score = report.get('overall_score')
        if report.get('task_id') != task_id:
            raise ValueError('report task_id mismatch')
        if score is not None and not (isinstance(score, (int, float)) and 0 <= score <= 100):
            raise ValueError('overall_score out of range')
    from caesrbench.harbor.tasks.d2 import score_case_report
    case = score_case_report(task_id, report, cleanup_confirmed=True,
                             evidence=[{'report_sha256': sha256_file(path)}])
    return {'report': report, 'case_report': case.data}


# --------------------------------------------------------------------------- orchestration
async def _warmup(env, published: Path, run_dir: Path) -> dict:
    """Same Blender/CUDA warmup the old judge Pod ran before its clock (kernel compile)."""
    script = (published / 'post-runtime/warmup_blender.py').read_bytes()
    await env.put_file_bytes('/work/.wb-warmup/warmup_blender.py', script)
    res = await env.exec('mkdir -p /work/cuda-cache && /opt/blender/blender --background '
                         '--factory-startup --disable-autoexec --python-exit-code 2 --python '
                         '/work/.wb-warmup/warmup_blender.py; rc=$?; rm -rf /work/.wb-warmup; exit $rc',
                         timeout_sec=1200)
    (run_dir / 'warmup.log').write_text(((res.stdout or '') + '\n--- stderr\n' + (res.stderr or ''))[-200000:])
    gpu = [l for l in (res.stdout or '').splitlines() if l.startswith('CAESRBENCH_GPU_RESULT=')]
    if res.return_code != 0 or not gpu:
        raise RuntimeError(f'warmup failed rc={res.return_code}; see warmup.log')
    g = json.loads(gpu[-1].split('=', 1)[1])
    out = {k: g.get(k) for k in ('blender', 'cold_render_seconds', 'warm_render_seconds')}
    out['devices'] = [d['name'] for d in g.get('devices', []) if d.get('type') == 'CUDA']
    return out


def _pod_kwargs(layout) -> dict:
    """Old judge stage resources (4 CPU, 64 GiB, 1 H100) and the runtime layout's container environment."""
    return dict(cpu='4', memory='64Gi', workspace_size='64Gi', ephemeral_storage='4Gi', gpu_count=1,
                node_selector=dict(H100_SELECTOR),
                env={k: v for k, v in layout.env.items() if k not in ('HOME', 'TMPDIR')},
                memory_mounts=dict(layout.memory_mounts), container_env=dict(layout.container_env))


async def _run_pod_mode(ctx: dict) -> Path:
    """Single scoring Pod: unchanged ``python3 /stage/runtime/judge.py``; report copied out."""
    run_dir, published, ph = ctx['run_dir'], ctx['published'], ctx['ph']
    with ph.phase('prepare_mounts'):
        mounts, layout = scoring_mounts(published, run_dir / 'host', run_dir / 'inputs/submission')
        _write(run_dir / 'materials.json', mat.inventory(mounts))
    with ph.phase('pod_start'):
        ctx['env'] = await start_offline_pod(
            name=f'{podspec.NAME_PREFIX}{ctx["run_id"]}-judge', order_id=ctx['order_id'], run_id=ctx['run_id'],
            mounts=mounts, materials_size='4Gi', kube=ctx['kube'], ph=ph, uids=ctx['uids'],
            start_timeout_sec=ctx['start_timeout_sec'], env_holder=ctx['holder'], **_pod_kwargs(layout))
    env = ctx['env']
    ctx['overview']['pod'] = {'name': env.pod_name, 'uid': env.pod_uid, 'pvcs': dict(env.pvc_uids)}
    with ph.phase('warmup'):
        ctx['overview']['warmup'] = await _warmup(env, published, run_dir)
    with ph.phase('judge'):
        res = await env.exec('mkdir -p /work/results && /usr/bin/python3 /stage/runtime/judge.py',
                             cwd='/work', timeout_sec=int(ctx['judge_timeout_sec']))
        (run_dir / 'judge.stdout').write_text(res.stdout or '')
        (run_dir / 'judge.stderr').write_text(res.stderr or '')
        ctx['overview']['judge_rc'] = res.return_code
        if res.return_code != 0:
            raise RuntimeError(f'judge exited {res.return_code}; see judge.stderr')
    with ph.phase('copy_out'):
        out = run_dir / 'outputs'
        got = await env.download_dir('/work/results', out)
        names = sorted(p.relative_to(out).as_posix() for p in out.rglob('*'))
        if names != ['report.json'] or got.get('skipped'):
            raise ValueError(f'unexpected outputs {names} skipped={got.get("skipped")}')
    return out / 'report.json'


async def _run_split_mode(ctx: dict) -> Path:
    """Capture Pod without references (Blender only) + host judge; see module docstring."""
    run_dir, published, ph = ctx['run_dir'], ctx['published'], ctx['ph']
    package = published / 'package'
    case = package / 'cases' / TASK_ID
    with ph.phase('prepare_mounts'):
        judge_src = (package / 'runtime/judge.py').read_bytes()
        work = run_dir / 'judge'
        (work / 'tmp').mkdir(parents=True)
        mapping = dict(zip(JUDGE_LITERALS, (
            package / 'runtime', run_dir / 'inputs/submission', case / 'public/scene_contract.json',
            case / 'public', case / 'private', work / 'case', work / 'results/report.json')))
        (work / 'judge.py').write_bytes(rewrite_paths(judge_src, mapping))
        vendor = Path(ctx['vendor_cache'] or run_dir / 'host/vendor-cp310')
        ctx['overview']['vendor'] = prepare_vendor(published / 'post-runtime', vendor)
        mounts, layout = capture_mounts(published, run_dir / 'host')
        worker = worker_literal(package / 'runtime/caesrbench/domains/reconstruction_render.py')
        ctx['overview']['judge_paths'] = mapping
        _write(run_dir / 'materials.json', mat.inventory(mounts))
    with ph.phase('pod_start'):
        kw = _pod_kwargs(layout)
        kw.update(memory='32Gi', workspace_size='16Gi')
        ctx['env'] = await start_offline_pod(
            name=f'{podspec.NAME_PREFIX}{ctx["run_id"]}-capture', order_id=ctx['order_id'], run_id=ctx['run_id'],
            mounts=mounts, materials_size='3Gi', kube=ctx['kube'], ph=ph, uids=ctx['uids'],
            start_timeout_sec=ctx['start_timeout_sec'], env_holder=ctx['holder'], **kw)
    env = ctx['env']
    ctx['overview']['pod'] = {'name': env.pod_name, 'uid': env.pod_uid, 'pvcs': dict(env.pvc_uids)}
    with ph.phase('warmup'):
        ctx['overview']['warmup'] = await _warmup(env, published, run_dir)
    with ph.phase('judge'):
        bridge = RenderBridge(env, run_dir / 'bridge', worker, ph)
        jenv = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'TMPDIR': str(work / 'tmp'),
                'HOME': str(work / 'tmp'), 'PYTHONDONTWRITEBYTECODE': '1',
                'CAESRBENCH_BLENDER': str(bridge.shim()), 'WB_RENDER_SPOOL': str(bridge.spool),
                'OMP_NUM_THREADS': '4', 'OPENBLAS_NUM_THREADS': '4', 'MKL_NUM_THREADS': '4'}
        boot = work / 'bootstrap.py'
        boot.write_text(JUDGE_BOOTSTRAP)
        with open(work / 'stdout.log', 'wb') as so, open(work / 'stderr.log', 'wb') as se:
            proc = await asyncio.create_subprocess_exec(
                HOST_PYTHON, '-I', '-B', str(boot), str(vendor), str(work / 'judge.py'),
                cwd=str(work / 'tmp'), env=jenv, stdin=subprocess.DEVNULL, stdout=so, stderr=se)
            try:
                await asyncio.wait_for(bridge.serve(proc), ctx['judge_timeout_sec'])
            except BaseException:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                raise
        ctx['overview']['judge_rc'] = proc.returncode
        ctx['overview']['renders'] = [{k: r.get(k) for k in ('jobs', 'rc', 'seconds', 'pod_seconds', 'error')}
                                      for r in bridge.records]
        if proc.returncode != 0:
            raise RuntimeError(f'judge exited {proc.returncode}; see judge/stderr.log')
    return work / 'results/report.json'


async def evaluate_d23(submission: Path, run_dir: Path, *, published: Path = DEFAULT_PUBLISHED,
                       mode: str = 'pod', order_id: str = 's4', kube: PodBackend | None = None,
                       old_report: Path | None = None, vendor_cache: Path | None = None,
                       judge_timeout_sec: float = 1800, start_timeout_sec: float = 1800) -> dict:
    if mode not in ('pod', 'split'):
        raise ValueError('mode must be pod or split')
    run_dir = Path(run_dir).resolve()
    published = Path(published).resolve()
    if (run_dir / 'run.json').exists() or (run_dir / 'phases.jsonl').exists():
        raise FileExistsError(f'{run_dir} already holds a run')
    run_dir.mkdir(parents=True, exist_ok=True)
    run_id = f'{order_id}-{uuid.uuid4().hex[:6]}'
    ph = Phases(run_dir)
    overview: dict = {'run_id': run_id, 'task': TASK_ID, 'mode': mode, 'start_utc': _utc(), 'ok': False}
    ctx = dict(run_dir=run_dir, published=published, ph=ph, kube=kube or get_backend(), uids={}, env=None, holder={},
               run_id=run_id, order_id=order_id, overview=overview, vendor_cache=vendor_cache,
               judge_timeout_sec=judge_timeout_sec, start_timeout_sec=start_timeout_sec)
    try:
        with ph.phase('host_validate'):
            files = copy_tree_bounded(Path(submission), run_dir / 'inputs/submission', SUBMISSION_MAX_BYTES)
            check = prevalidate_submission(run_dir / 'inputs/submission')
            _write(run_dir / 'inputs.json', {
                'submission_source': str(Path(submission).resolve()), 'submission_sha256': files,
                'prevalidation': check, 'published': str(published),
                'judge_py_sha256': sha256_file(published / 'package/runtime/judge.py')})
        report_path = await (_run_pod_mode if mode == 'pod' else _run_split_mode)(ctx)
        with ph.phase('host_check'):
            checked = check_report(report_path)
        shutil.copyfile(report_path, run_dir / 'report.json')
        _write(run_dir / 'case_report.json', checked['case_report'])
        report = checked['report']
        overview.update(score=report.get('overall_score'), report_sha256=sha256_file(run_dir / 'report.json'),
                        ok=True)
    except BaseException as exc:
        overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
        if isinstance(exc, PodStartFailed):
            overview.update(reason=exc.reason, pod_start_failed=exc.record())
        ph.log('run_error', error=overview['error'], tb=traceback.format_exc()[-4000:])
    finally:
        # a Pod whose start failed (or was cancelled) is in the holder, not in ctx['env']
        env, kube, uids = ctx['env'] or ctx['holder'].get('env'), ctx['kube'], ctx['uids']
        with ph.phase('teardown'):
            cleanup = await stop_pod(env, kube, run_id)
        _write(run_dir / 'cleanup.json', cleanup)
        if env is not None:
            uids.setdefault('pvcs', {}).update(env.pvc_uids)
            _write(run_dir / 'env_events.json', env.events)
        _write(run_dir / 'uids.json', uids)
        overview['cleanup_all_gone'] = cleanup['all_gone'] and all_created_confirmed(uids, [cleanup])
    if overview['ok'] and old_report:
        old = json.loads(Path(old_report).read_text())
        diffs = compare_reports(old, report)
        _write(run_dir / 'comparison.json', {'old_report': str(old_report),
                                             'old_sha256': sha256_file(Path(old_report)),
                                             'new_sha256': overview['report_sha256'], 'differences': diffs})
        overview['comparison'] = {'old_score': old.get('overall_score'), 'new_score': report.get('overall_score'),
                                  'byte_identical': sha256_file(Path(old_report)) == overview['report_sha256'],
                                  'differing_leaves': len(diffs),
                                  'max_abs': max((d.get('abs', 0) for d in diffs), default=0.0),
                                  'non_numeric': [d['path'] for d in diffs if 'abs' not in d][:50]}
    overview['timings'] = ph.timings
    overview['end_utc'] = _utc()
    overview['wall_seconds'] = round(time.monotonic() - ph.t0, 3)
    _write(run_dir / 'run.json', overview)
    ph.log('run_end', ok=overview['ok'], all_gone=overview['cleanup_all_gone'])
    return overview


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--submission', type=Path, required=True, help='accepted artifact directory')
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--published', type=Path, default=DEFAULT_PUBLISHED)
    ap.add_argument('--mode', choices=['pod', 'split'], default='pod')
    ap.add_argument('--old-report', type=Path)
    ap.add_argument('--vendor-cache', type=Path)
    ap.add_argument('--order-id', default='s4')
    args = ap.parse_args(argv)
    result = asyncio.run(evaluate_d23(args.submission, args.run_dir, published=args.published, mode=args.mode,
                                      order_id=args.order_id, old_report=args.old_report,
                                      vendor_cache=args.vendor_cache))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
