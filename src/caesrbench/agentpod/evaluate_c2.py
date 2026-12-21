"""Ordinary C2 post-acceptance evaluation without the nested gVisor guest.

Class-A C2 tasks (EVAL_AUDIT.md) submit a *program*. The old independent post job ran,
per case, an ``execution`` stage (the candidate program in a gVisor guest of a CPU Pod)
and a ``judge`` stage (the trusted scorer in another guest). Both stages were fully
described by the old job's ``invocations.json`` (schema ``harbor-artifact-invocations-v1``):
argv, every static input with its sha256 and guest path, the accepted-submission and
upstream-capture inputs, config templates and expected outputs. This module replays
exactly those rows in plain Pods:

1. host prevalidation: bounded, link-free copy of the frozen submission; bytes and
   entry kinds against ``acceptance.json``; the task's own package inspection
   (``c2_common/submission.check`` with the public contract's policy);
2. per case, a fresh **execution Pod** (``AgentPodEnvironment``: uid 1000, no
   capabilities, empty egress list, the stage's CPU/memory profile): runtime tree,
   public files, the row's static inputs (only this case's controls), the frozen
   submission, all read-only; the unchanged argv runs under the unchanged
   ``ordinary-exec`` launcher with the guest's command environment; the per-case
   limit is enforced from the host; leftover processes are killed and counted; the
   declared outputs are checked (regular, single link, no linked parent) and copied
   out bounded; the Pod is deleted and confirmed gone by UID;
3. a fresh **scoring Pod** of the same class receives the runtime, the trusted
   controller tree, the judge row's static inputs (reference data), the resolved
   judge config and only the copied-out outputs (never a submission file); the
   unchanged judge argv runs; the report is copied out and re-checked on the host
   (bounds, finite numbers, task/case identity, the task's own report decoder);
4. comparison with the old per-case report.

Task specifics are data (``TASKS``): which runtime subtrees mount where, which
runtime is used by which stage, the judge device, the report decoder. D6.4 is the
first entry; other ordinary C2 tasks with the same pipeline need a new entry.

    PYTHONPATH=src python3 -m caesrbench.agentpod.evaluate_c2 --task D6.4 \\
        --run-dir .cache/harbor/agentpod/s4c/<run> [--cases N01_x,N02_x,N03_y]
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import (RUN_LABEL, Phases, PodStartFailed, all_created_confirmed,
                                             compare_reports, copy_tree_bounded, sha256_file,
                                             start_offline_pod, stop_pod, _utc, _write)
from caesrbench.agentpod.backend import get_backend
from caesrbench.agentpod.backend_common import PodBackend

C2_TREE = site_config.C2_LOOP
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
INVOCATIONS_SCHEMA = 'harbor-artifact-invocations-v1'
# Guest command environment of the old ordinary-C2 worker (session_worker.execute).
GUEST_ENV = (('PATH', '/work/venv/bin:/usr/bin'), ('HOME', '/work'), ('TMPDIR', '/tmp'),
             ('PYTHONPATH', '/opt/vendor'), ('PYTHONDONTWRITEBYTECODE', '1'), ('PIP_NO_INDEX', '1'),
             ('PIP_DISABLE_PIP_VERSION_CHECK', '1'), ('LANG', 'C.UTF-8'), ('CUDA_CACHE_DISABLE', '1'))
GUEST_SHM_MIB = 256              # c2_ordinary_runtime.execution_profile
GUEST_OPEN_FILES = 1024          # c1_native_runtime.stage_profile
GUEST_PROCESSES = 256
OUTPUT_MAX_BYTES = 1 << 30       # operational bound (old: transfer protection 8 GiB, no capture bound)
REPORT_MAX_BYTES = 16 << 20
LOG_KEEP_BYTES = 1 << 20
_CASE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


# --------------------------------------------------------------------------- task data
@dataclass(frozen=True)
class C2Task:
    """Everything task-specific. Paths of ``sources`` are relative to ``base``."""
    task_id: str
    base: Path                                  # prepared task directory
    sources: dict                               # name -> relative path
    runtime_manifest_sha256: str
    # (subdir, container path, source dir relative to the runtime bundle); per stage
    runtime_mounts: dict
    judge_gpu: int = 0
    judge_gpu_reason: str = ''
    precreate_output: tuple = ('execution',)    # stages whose output_root the old worker created
    decoder: str = 'd6'                         # host consumer of the judge report
    report_name: str = 'native.json'
    notes: dict = field(default_factory=dict)

    def path(self, name: str) -> Path:
        return self.base / self.sources[name]


_D64_RUN = 'tmp/launch-work/prepared/run'
_SHARED_CPU = (('python', '/opt/python', 'rootfs/opt/python'), ('lib', '/opt/lib', 'rootfs/opt/lib'))
TASKS = {
    'D6.4': C2Task(
        task_id='D6.4', base=C2_TREE / 'r22/D6/d64-prepared',
        sources={'package': 'publication/package', 'runtime': 'publication/post',
                 'static_input': 'static-input.json',
                 'accepted': f'{_D64_RUN}/accepted',
                 'invocations': f'{_D64_RUN}/trials/development/verifier/artifact/invocations.json',
                 'old_cases': f'{_D64_RUN}/trials/development/verifier/artifact'},
        runtime_manifest_sha256='19a1c628405b36db40a8f7fe5ddd8fe5ebdae792bad8939f9d03346ce99902f9',
        # Old INSTALL copied rootfs/ to the guest root; D6.4 bound /opt/share to opt/d64-extra
        # (c2_ordinary_backend: mounts['/opt/share']='_extra'); the judge got controller/ at /opt/vendor.
        runtime_mounts={
            'execution': (*_SHARED_CPU, ('share', '/opt/share', 'rootfs/opt/d64-extra')),
            'judge': (*_SHARED_CPU, ('share', '/opt/share', 'rootfs/opt/d64-extra'),
                      ('vendor', '/opt/vendor', 'controller'))},
        judge_gpu=0, judge_gpu_reason='profile judge.algorithm_device == CPU (d6.py); old Pod held an unused H100',
    ),
}


# --------------------------------------------------------------------------- pure helpers
def plan_rows(invocations: dict, cases) -> dict:
    """``{case: {'execution': row, 'judge': row}}`` from the old job's invocations.json."""
    if invocations.get('schema') != INVOCATIONS_SCHEMA:
        raise ValueError('unexpected invocations schema')
    out: dict = {}
    for row in invocations['rows']:
        out.setdefault(row['case_id'], {})[row['stage_id']] = row
    missing = [c for c in cases if set(out.get(c, {})) != {'execution', 'judge'}]
    if missing:
        raise ValueError(f'no execution+judge rows for {missing}')
    return {c: out[c] for c in cases}


def corpus_order(binding: dict, invocations: dict) -> list:
    """The task's own case order (``binding.case_ids``, i.e. corpus order); the
    invocation rows are sorted by name and must cover the same cases."""
    cases = list(binding['case_ids'])
    if {r['case_id'] for r in invocations['rows']} != set(cases):
        raise ValueError('invocations do not cover the bound cases')
    return cases


def static_groups(row: dict) -> dict:
    """Group static inputs by top-level guest directory: ``{'/public': {rel: (src, sha)}}``.

    Every static input must be listed in ``row['inputs']`` with its sha256."""
    shas = {f['path']: f['sha256'] for f in row['inputs']}
    groups: dict = {}
    for item in row['data_plan']['inputs']:
        if item['source'] != 'static':
            continue
        gp = item['guest_path']
        parts = gp.split('/')
        if not gp.startswith('/') or len(parts) < 3 or '..' in parts or '' in parts[1:]:
            raise ValueError(f'bad guest path {gp}')
        top = '/' + parts[1]
        if top in ('/work', '/opt', '/tmp', '/proc', '/dev', '/stage', '/upstream'):
            raise ValueError(f'static input {gp} collides with a reserved path')
        if item['path'] not in shas:
            raise ValueError(f'static input {item["path"]} has no sha256')
        groups.setdefault(top, {})['/'.join(parts[2:])] = (item['path'], shas[item['path']])
    if {p for g in groups.values() for p, _ in g.values()} != set(shas):
        raise ValueError('inputs and data plan disagree')
    return groups


def special_inputs(row: dict) -> dict:
    """Non-static inputs: ``{'accepted': guest_path}`` / ``{'stage': (guest_path, stage, allow_missing)}``."""
    out = {}
    for item in row['data_plan']['inputs']:
        if item['source'] == 'accepted':
            out['accepted'] = item['guest_path']
        elif item['source'] == 'stage':
            out['stage'] = (item['guest_path'], item['stage_id'], item['allow_missing_on_candidate_failure'])
        elif item['source'] != 'static':
            raise ValueError(f'unknown input source {item["source"]}')
    return out


def resolve_template(node, accepted: dict, stages: dict):
    """Resolve a data-plan ConfigFile template (literal / object / receipt_value)."""
    kind = node.get('type')
    if kind == 'literal':
        return node['value']
    if kind == 'object':
        return {k: resolve_template(v, accepted, stages) for k, v in node['value'].items()}
    if kind == 'receipt_value':
        value = accepted if node['source'] == 'accepted' else stages[node['stage_id']]
        for key in node['key']:
            value = value[key]
        return value
    raise ValueError(f'unknown template node {kind}')


def launcher_script(task_id: str, rootfs: Path, cpu_cores: int, *, runtime_bin: str = RUNTIME_BIN) -> str:
    """The old ``/usr/bin/ordinary-exec``, generated by the unchanged installer code
    (``c2_ordinary_install.INSTALL``), with ``runtime_bin`` put before ``/usr/bin`` on PATH
    (the guest's ``/usr/bin`` launchers are not in the Pod image)."""
    from caesrbench.harbor.c2_ordinary_install import INSTALL
    start, end = INSTALL.index("task=m['task_id']"), INSTALL.index("p=root/'usr/bin/ordinary-exec'")
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'profile.json').write_text(json.dumps({'cpu_cores': cpu_cores}))
        ns = {'json': json, 'pathlib': __import__('pathlib'), 'root': Path(rootfs), 'm': {'task_id': task_id},
              'base': Path(tmp)}
        exec(compile(INSTALL[start:end], 'c2_ordinary_install.INSTALL', 'exec'), ns)
    script = ns['script']
    old = 'export PATH=/public:/usr/bin:'
    if script.count(old) != 1:
        raise ValueError('launcher PATH changed')
    return script.replace(old, f'export PATH=/public:{runtime_bin}:/usr/bin:')


def guest_launchers(rootfs: Path) -> dict:
    """Shell-script launchers of the guest ``/usr/bin`` (e.g. ``python3`` -> /opt/python)."""
    out = {}
    for p in sorted((Path(rootfs) / 'usr/bin').iterdir()):
        if p.is_file() and not p.is_symlink():
            head = p.open('rb').read(2)
            if head == b'#!':
                out[p.name] = p.read_bytes()
    return out


def command_line(argv, *, file_kib: int, output_root: str | None) -> str:
    """Pod command: guest rlimits, clean guest environment, unchanged argv under ordinary-exec."""
    env = ' '.join(f'{k}={shlex.quote(v)}' for k, v in GUEST_ENV)
    pre = f'mkdir {shlex.quote(output_root)} || exit 92; ' if output_root else ''
    return ('[ -n "${BASH_VERSION:-}" ] || exit 90; '
            f'ulimit -n {GUEST_OPEN_FILES} && ulimit -c 0 && ulimit -f {file_kib} || exit 91; '
            f'{pre}cd /work || exit 93; '
            f'exec env -i {env} CAESRBENCH_GUEST_PROCESSES={GUEST_PROCESSES} '
            f'{RUNTIME_BIN}/ordinary-exec ' + ' '.join(shlex.quote(a) for a in argv))


# Inside the Pod after the command (as uid 1000): one line per declared output.
CAPTURE_CHECK = r'''
root="$1"; shift
for n in "$@"; do
  p="$root/$n"
  if [ -L "$p" ]; then echo "LINKED $n"; continue; fi
  if [ ! -e "$p" ]; then echo "MISSING $n"; continue; fi
  real=$(realpath -- "$p" 2>/dev/null)
  if [ "$real" != "$p" ]; then echo "LINKED $n"; continue; fi
  echo "STAT $n $(stat -c '%F|%h|%s' -- "$p")"
done
'''


def capture_check_command(root: str, names) -> str:
    return 'sh -c ' + shlex.quote(CAPTURE_CHECK) + ' wb ' + ' '.join(shlex.quote(x) for x in [root, *names])


def judge_capture_verdict(lines: str, names) -> tuple[bool, str, dict]:
    """Old ``move_capture`` legality: each declared name a regular file with one link."""
    sizes = {}
    rows = {}
    for line in lines.splitlines():
        parts = line.split(' ', 2)
        if len(parts) >= 2 and parts[0] in ('MISSING', 'LINKED', 'STAT'):
            rows[parts[1]] = parts
    for n in names:
        parts = rows.get(n)
        if parts is None:
            return False, f'no check result for {n}', sizes
        if parts[0] != 'STAT' or len(parts) != 3:
            return False, f'{parts[0].lower()} capture {n}', sizes
        kind, links, size = parts[2].rsplit('|', 2)
        if kind not in ('regular file', 'regular empty file') or links != '1':
            return False, 'Nonregular capture', sizes
        sizes[n] = int(size)
    return True, '', sizes


def check_report_bytes(path: Path, task_id: str, case: str, max_bytes: int = REPORT_MAX_BYTES) -> dict:
    """Bounds, strict JSON with finite numbers only, object, task/case identity."""
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > max_bytes:
        raise ValueError('report missing, linked or too large')

    def bad(c):
        raise ValueError(f'non-finite number {c} in report')
    row = json.loads(p.read_bytes(), parse_constant=bad)
    if not isinstance(row, dict):
        raise ValueError('report is not an object')

    def walk(o):
        if isinstance(o, float) and not math.isfinite(o):
            raise ValueError('non-finite number in report')
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(row)
    if row.get('task_id') != task_id or row.get('case', row.get('case_id')) != case:
        raise ValueError('report task/case identity mismatch')
    return row


def decode_d6(task_id: str, case: str, row: dict, execution_status: str, evidence: list) -> dict:
    """The existing D6 consumer (``D6ArtifactAdapter._decode_row``)."""
    from types import SimpleNamespace
    from caesrbench.harbor.tasks.d6_artifact import D6ArtifactAdapter
    return D6ArtifactAdapter._decode_row(SimpleNamespace(task_id=task_id), case, row, execution_status,
                                         evidence=evidence).data


DECODERS = {'d6': decode_d6}


# --------------------------------------------------------------------------- host preparation
def verify_runtime(runtime_root: Path, expected_manifest: str, subtrees) -> dict:
    """Manifest identity, then every file under the mounted subtrees: sha256, size, mode, no extras."""
    manifest_path = Path(runtime_root) / 'runtime_manifest.json'
    if sha256_file(manifest_path) != expected_manifest:
        raise ValueError('runtime manifest identity changed')
    files = json.loads(manifest_path.read_bytes())['files']
    out = {}
    for rel in subtrees:
        root = Path(runtime_root) / rel
        expected = {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')}
        seen, total = set(), 0
        for dirpath, dirs, names in os.walk(root):
            for d in dirs:
                if (Path(dirpath) / d).is_symlink():
                    raise ValueError(f'link in runtime {dirpath}/{d}')
            for n in names:
                p = Path(dirpath) / n
                r = p.relative_to(root).as_posix()
                row = expected.get(r)
                st = p.lstat()
                if row is None or not stat.S_ISREG(st.st_mode) or st.st_size != row['bytes'] \
                        or st.st_mode & 0o777 != row['mode'] or sha256_file(p) != row['sha256']:
                    raise ValueError(f'runtime file drift: {rel}/{r}')
                seen.add(r)
                total += st.st_size
        if seen != set(expected):
            raise ValueError(f'runtime files missing under {rel}: {sorted(set(expected) - seen)[:5]}')
        out[rel] = {'files': len(seen), 'bytes': total}
    return out


def stage_static(groups: dict, package_root: Path, store: Path, dest: Path) -> dict:
    """Materialise each static group as a directory: content-addressed copy in ``store``
    (sha256 verified on copy), hard-linked into ``dest/<group>/<rel>``."""
    store.mkdir(parents=True, exist_ok=True)
    out = {}
    for top, files in sorted(groups.items()):
        gdir = dest / top.strip('/')
        total = 0
        for rel, (src_rel, sha) in sorted(files.items()):
            src = Path(package_root) / src_rel
            if src.is_symlink() or not src.is_file():
                raise ValueError(f'static input {src_rel} is not a regular file')
            blob = store / sha
            if not blob.exists():
                tmp = store / (sha + '.tmp')
                shutil.copyfile(src, tmp, follow_symlinks=False)
                if sha256_file(tmp) != sha:
                    tmp.unlink()
                    raise ValueError(f'static input {src_rel} differs from its recorded sha256')
                os.chmod(tmp, 0o444)
                tmp.rename(blob)
            target = gdir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(blob, target)
            total += blob.stat().st_size
        out[top] = {'files': len(files), 'bytes': total}
    return out


def package_check(path: Path, package_root: Path, entrypoints: dict):
    """The task's own package inspection (``c2_common/submission.check`` with the public
    contract's policy). Returns ``(contract, result)``; raises when the package is refused."""
    contract = json.loads((Path(package_root) / entrypoints['contract']).read_bytes())
    spec = importlib.util.spec_from_file_location('_wb_c2_package_check', Path(package_root) / entrypoints['package_check'])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return contract, module.check(Path(path), **contract['submission']['check_policy'])


def prevalidate(accepted_dir: Path, dest: Path, package_root: Path, entrypoints: dict) -> dict:
    """Bounded link-free copy; bytes and kinds against acceptance.json; package inspection."""
    acceptance = json.loads((accepted_dir / 'acceptance.json').read_bytes())
    files = copy_tree_bounded(accepted_dir / 'artifact', dest, acceptance['limits']['max_bytes'])
    expected = {f['path']: f['sha256'] for f in acceptance['files']}
    if files != expected:
        raise ValueError('frozen submission differs from acceptance.json')
    for rel, meta in acceptance.get('entry_metadata', {}).items():
        p = Path(accepted_dir / 'artifact' / rel)
        if meta.get('kind') != 'file' or p.stat().st_mode & 0o111 != meta.get('executable_bits', 0):
            raise ValueError(f'{rel}: entry kind/executable bits differ from acceptance')
    contract, result = package_check(Path(dest), package_root, entrypoints)
    return {'files': files, 'acceptance_sha256': sha256_file(accepted_dir / 'acceptance.json'),
            'check_policy': contract['submission']['check_policy'],
            'package_check': {k: v for k, v in result.items() if k in ('command', 'kind', 'bytes', 'files')}
            if isinstance(result, dict) else str(result)}


def stage_resources(profile: dict, stage: str) -> dict:
    s = next(x for x in profile['stages'] if x['stage_id'] == stage)
    r = s['resources']
    return {'cpu': r['cpu_limit'], 'memory_mib': r['memory_limit_mib'], 'workspace_mib': r['workspace_mib'],
            'gpu': r['gpu_count'], 'seconds': s['active_seconds']}


def _gi(nbytes: int) -> str:
    return f'{max(2, math.ceil(nbytes * 1.15 / (1 << 30)) + 1)}Gi'


# --------------------------------------------------------------------------- one case
class Evaluation:
    def __init__(self, task: C2Task, run_dir: Path, *, order_id: str, kube: PodBackend, max_pods: int = 3,
                 start_timeout_sec: float = 1800):
        self.task, self.run_dir, self.order_id, self.kube = task, Path(run_dir), order_id, kube
        self.rid = uuid.uuid4().hex[:6]
        self.ph = Phases(self.run_dir)
        self.uids: dict = {}
        self.slots = asyncio.Semaphore(max_pods)
        self.start_timeout_sec = start_timeout_sec
        self.cleanups: list = []

    def runtime_sources(self, stage: str):
        root = self.task.path('runtime')
        return [rl.Mount(n, t, True, (rl.Source('dir', root / rel),)) for n, t, rel in self.task.runtime_mounts[stage]]

    async def pod(self, *, label: str, mounts, res: dict, stage: str, env_holder: dict | None = None):
        name = f'{podspec.NAME_PREFIX}{self.order_id}-{self.rid}-{label}'
        inv = mat.inventory(mounts)
        _write(self.run_dir / f'{name}.materials.json', inv)
        size = sum(r['bytes'] for r in inv)
        kw = dict(cpu=str(res['cpu']), memory=f'{res["memory_mib"]}Mi', workspace_size=f'{res["workspace_mib"]}Mi',
                  ephemeral_storage='4Gi', gpu_count=res['gpu'], env={},
                  memory_mounts={'/dev/shm': GUEST_SHM_MIB})
        with self.ph.phase(f'pod_start:{label}'):
            env = await start_offline_pod(
                name=name, order_id=self.order_id, run_id=f'{self.rid}-{label}', mounts=mounts,
                materials_size=_gi(size), kube=self.kube, ph=self.ph, uids=self.uids,
                start_timeout_sec=self.start_timeout_sec,
                active_deadline_seconds=int(self.start_timeout_sec + res['seconds'] + 1800),
                env_holder=env_holder, **kw)
        return env, size

    async def stop(self, env, label: str) -> dict:
        with self.ph.phase(f'teardown:{label}'):
            out = await stop_pod(env, self.kube, f'{self.rid}-{label}')
        self.cleanups.append({'label': label, **out})
        return out

    async def run_stage(self, *, case: str, stage: str, row: dict, extra_mounts, label: str, record: dict):
        """Fresh Pod, unchanged argv, kill leftovers, declared outputs copied out. Returns host dir."""
        task, run_dir = self.task, self.run_dir
        res = stage_resources(self.static_input['profile'], stage)
        if stage == 'judge':
            res['gpu'] = task.judge_gpu
        mounts = [*self.runtime_sources(stage), self.bin_mounts[stage], *extra_mounts]
        rec = record.setdefault(stage, {'resources': res})
        env = None
        holder: dict = {}
        async with self.slots:
            try:
                try:
                    env, size = await self.pod(label=label, mounts=mounts, res=res, stage=stage, env_holder=holder)
                except PodStartFailed as exc:   # the created Pod/PVCs still go through stop()
                    rec.update(exc.record())
                    raise
                finally:
                    env = env if env is not None else holder.get('env')
                rec.update(pod=env.pod_name, uid=env.pod_uid, pvcs=dict(env.pvc_uids), materials_bytes=size)
                if stage == 'execution' and case == self.cases[0]:
                    rec['probe'] = await self.probe(env)
                root = row['data_plan']['output_root']
                file_kib = res['workspace_mib'] * 1024    # guest RLIMIT_FSIZE = workspace bytes
                cmd = command_line(row['argv'], file_kib=file_kib,
                                   output_root=root if stage in task.precreate_output else None)
                rec['command'] = cmd
                t = time.monotonic()
                with self.ph.phase(f'{stage}:{case}'):
                    result = await env.exec(cmd, cwd='/work', timeout_sec=int(res['seconds']))
                rec.update(seconds=round(time.monotonic() - t, 3), exit_code=result.return_code,
                           timed_out=result.return_code == 124 and 'timed out after' in (result.stderr or ''))
                for which in ('stdout', 'stderr'):
                    text = getattr(result, which) or ''
                    (run_dir / 'cases' / case / f'{stage}.{which}').write_text(text[-LOG_KEEP_BYTES:])
                rec['leftover_processes_after_kill'] = await env.kill_all()
                names = list(row['expected_outputs'])
                chk = await env.exec(capture_check_command(root, names), timeout_sec=120)
                ok, reason, sizes = judge_capture_verdict(chk.stdout or '', names)
                rec['capture_check'] = {'ok': ok, 'reason': reason, 'sizes': sizes}
                out_dir = run_dir / 'cases' / case / f'{stage}-outputs'
                out_dir.mkdir(parents=True)
                if result.return_code == 0 and ok:
                    if sum(sizes.values()) > OUTPUT_MAX_BYTES:
                        raise RuntimeError(f'{stage} outputs exceed the operational bound {OUTPUT_MAX_BYTES}')
                    env.max_transfer_bytes = OUTPUT_MAX_BYTES
                    for n in names:
                        got = await env.download_file(f'{root}/{n}', out_dir / n)
                        if got['bytes'] != sizes[n] or (out_dir / n).is_symlink():
                            raise RuntimeError(f'{n}: copied size differs from the checked size')
                    rec['outputs'] = {n: {'bytes': sizes[n], 'sha256': sha256_file(out_dir / n)} for n in names}
                if stage == 'execution':
                    rec['status'] = 'completed' if result.return_code == 0 and ok else 'candidate_failed'
                elif result.return_code != 0 or not ok:
                    raise RuntimeError(f'judge failed rc={result.return_code} capture={reason}')
                return out_dir
            finally:
                rec['cleanup'] = (await self.stop(env, label))['all_gone'] if env is not None else None

    async def probe(self, env) -> dict:
        """Runtime facts of the plain Pod (glibc, launchers on PATH, CPUs), outside the timed window."""
        names = ' '.join(shlex.quote(n) for n in self.guest_bin_names)
        cmd = ('ldd --version 2>&1 | head -1; nproc; grep -E "Cpus_allowed_list|Mems_allowed_list" /proc/self/status; '
               f'export PATH=/public:{RUNTIME_BIN}:/usr/bin:/bin:/opt/python/bin; '
               f'for b in {names}; do printf "BIN %s %s\\n" "$b" "$(command -v "$b" || echo MISSING)"; done; '
               'ulimit -a; ls -la /opt/lib | grep -ci cuda; /opt/python/bin/python -c "import sys;print(sys.version)"')
        res = await env.exec(cmd, cwd='/work', timeout_sec=120)
        lines = (res.stdout or '').splitlines()
        return {'rc': res.return_code, 'lines': lines[:200],
                'missing_launchers': [l.split()[1] for l in lines if l.startswith('BIN ') and l.endswith(' MISSING')]}

    async def case(self, idx: int, case: str, rows: dict) -> dict:
        task, run_dir = self.task, self.run_dir
        cdir = run_dir / 'cases' / case
        cdir.mkdir(parents=True)
        rec: dict = {'case': case, 'ok': False}
        try:
            # ---- execution: runtime + static (public, this case's controls) + frozen submission
            ex = rows['execution']
            sp = special_inputs(ex)
            if 'stage' in sp or set(sp) != {'accepted'}:
                raise ValueError('execution row must take exactly the accepted submission')
            groups = static_groups(ex)
            hdir = run_dir / 'host' / case / 'execution'
            rec['execution_static'] = stage_static(groups, task.path('package'), run_dir / 'host/store', hdir)
            mounts = [rl.Mount(top.strip('/'), top, True, (rl.Source('dir', hdir / top.strip('/')),)) for top in groups]
            mounts.append(rl.Mount('submission', sp['accepted'], True, (rl.Source('dir', run_dir / 'inputs/submission'),)))
            out = await self.run_stage(case=case, stage='execution', row=ex, extra_mounts=mounts,
                                       label=f'{idx}x', record=rec)
            status = rec['execution']['status']
            # ---- scoring: runtime + controller + static (reference) + config + copied-out outputs only
            ju = rows['judge']
            sp = special_inputs(ju)
            if 'accepted' in sp:
                raise ValueError('judge row must never receive the submission')
            up_path, up_stage, allow_missing = sp['stage']
            if up_stage != 'execution' or (status != 'completed' and not allow_missing):
                raise ValueError('judge upstream contract not met')
            groups = static_groups(ju)
            hdir = run_dir / 'host' / case / 'judge'
            rec['judge_static'] = stage_static(groups, task.path('package'), run_dir / 'host/store', hdir)
            upstream = hdir / '_upstream'
            upstream.mkdir()
            if status == 'completed':
                for n in ex['expected_outputs']:
                    (upstream / n).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(out / n, upstream / n)
                    os.chmod(upstream / n, 0o444)
            stage_dir = hdir / '_config'
            stage_receipts = {'execution': {'status': status}}
            configs = {}
            for cfg in ju['data_plan']['configs']:
                value = resolve_template(cfg['template'], self.acceptance, stage_receipts)
                configs[cfg['guest_path']] = value
            tops = {gp.split('/')[1] for gp in configs}
            if len(tops) > 1:
                raise ValueError('configs must share one top-level directory')
            for gp, value in configs.items():
                p = stage_dir / '/'.join(gp.split('/')[2:])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(value))
            rec['judge_config'] = configs
            mounts = [rl.Mount(top.strip('/'), top, True, (rl.Source('dir', hdir / top.strip('/')),)) for top in groups]
            mounts.append(rl.Mount('upstream', up_path, True, (rl.Source('dir', upstream),)))
            if configs:
                top = '/' + tops.pop()
                mounts.append(rl.Mount('stage', top, True, (rl.Source('dir', stage_dir),)))
            jout = await self.run_stage(case=case, stage='judge', row=ju, extra_mounts=mounts,
                                        label=f'{idx}j', record=rec)
            # ---- host re-check and the task's own consumer
            with self.ph.phase(f'host_check:{case}'):
                report = jout / task.report_name
                row = check_report_bytes(report, task.task_id, case)
                decoded = DECODERS[task.decoder](task.task_id, case, row, status,
                                                 [{'report_sha256': sha256_file(report)}])
            shutil.copyfile(report, cdir / task.report_name)
            _write(cdir / 'case_report.json', decoded)
            rec.update(report_sha256=sha256_file(report), status=decoded['status'],
                       scores={k: v['value'] for k, v in decoded['scores'].items()},
                       score_percent=row.get('score_percent'), ok=True)
            rec['comparison'] = self.compare(case, row)
        except BaseException as exc:  # noqa: BLE001 - recorded, run continues with other cases
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            if getattr(exc, 'reason', None):
                rec['reason'] = exc.reason
            self.ph.log('case_error', case=case, error=rec['error'], tb=traceback.format_exc()[-4000:])
        _write(cdir / 'case.json', rec)
        return rec

    def compare(self, case: str, row: dict) -> dict:
        old_dir = self.task.path('old_cases') / case
        old_report = old_dir / 'judge/outputs' / self.task.report_name
        out: dict = {'old_record': str(old_report) if old_report.exists() else None}
        ex_receipt = old_dir / 'execution/receipt.json'
        if ex_receipt.exists():
            r = json.loads(ex_receipt.read_bytes())
            out['old_execution'] = {'status': r.get('status'), 'outputs': r.get('outputs'),
                                    'error_type': r.get('error_type'),
                                    'elapsed_seconds': ((r.get('execution_evidence') or {}).get('native') or {}).get('elapsed_seconds')}
        if not old_report.exists():
            return out
        old = json.loads(old_report.read_bytes())
        diffs = compare_reports(old, row)
        _write(self.run_dir / 'cases' / case / 'comparison.json', {'old_report': str(old_report), 'differences': diffs})
        new_sha = sha256_file(self.run_dir / 'cases' / case / self.task.report_name)
        out.update(old_sha256=sha256_file(old_report), byte_identical=sha256_file(old_report) == new_sha,
                   differing_leaves=len(diffs), max_abs=max((d.get('abs', 0) for d in diffs), default=0.0),
                   old_score=old.get('score_percent'), new_score=row.get('score_percent'),
                   old_tails={k: old.get(k) for k in old if k.startswith('score_tail_')},
                   new_tails={k: row.get(k) for k in row if k.startswith('score_tail_')})
        return out

    async def run(self, cases) -> dict:
        task, run_dir, ph = self.task, self.run_dir, self.ph
        overview: dict = {'task': task.task_id, 'run_id': self.rid, 'order_id': self.order_id, 'start_utc': _utc(),
                          'cases': list(cases), 'ok': False}
        self.cases = list(cases)
        try:
            with ph.phase('host_prepare'):
                self.static_input = json.loads(task.path('static_input').read_bytes())
                binding = self.static_input['binding']
                self.acceptance = json.loads((task.path('accepted') / 'acceptance.json').read_bytes())
                invocations = json.loads(task.path('invocations').read_bytes())
                if invocations['accepted_receipt_sha256'] != sha256_file(task.path('accepted') / 'acceptance.json'):
                    raise ValueError('invocations belong to another accepted submission')
                if invocations['binding_sha256'] != self.acceptance['binding_sha256']:
                    raise ValueError('invocations belong to another binding')
                rows = plan_rows(invocations, cases)
                overview['prevalidation'] = prevalidate(task.path('accepted'), run_dir / 'inputs/submission',
                                                        task.path('package'), binding['entrypoints'])
                subtrees = sorted({rel for m in task.runtime_mounts.values() for _, _, rel in m})
                overview['runtime'] = verify_runtime(task.path('runtime'), task.runtime_manifest_sha256, subtrees)
                rootfs = task.path('runtime') / 'rootfs'
                launchers = guest_launchers(rootfs)
                self.bin_mounts, overview['launchers'] = {}, {}
                for stage in ('execution', 'judge'):
                    bindir = run_dir / 'host/runtime-bin' / stage
                    bindir.mkdir(parents=True)
                    for n, data in launchers.items():
                        (bindir / n).write_bytes(data)
                        (bindir / n).chmod(0o755)
                    # the old installer read cpu_cores from the stage's own profile.json
                    cores = stage_resources(self.static_input['profile'], stage)['cpu']
                    (bindir / 'ordinary-exec').write_text(launcher_script(task.task_id, rootfs, cores))
                    (bindir / 'ordinary-exec').chmod(0o755)
                    self.bin_mounts[stage] = rl.Mount('rtbin', RUNTIME_BIN, True, (rl.Source('dir', bindir),))
                    overview['launchers'][stage] = {n: sha256_file(bindir / n) for n in sorted(os.listdir(bindir))}
                self.guest_bin_names = sorted(p.name for p in (rootfs / 'usr/bin').iterdir())
                _write(run_dir / 'inputs.json', {'task': task.task_id, 'sources': {k: str(task.path(k)) for k in task.sources},
                                                 'invocations_sha256': sha256_file(task.path('invocations')),
                                                 'judge_gpu': task.judge_gpu, 'judge_gpu_reason': task.judge_gpu_reason,
                                                 **{k: overview[k] for k in ('prevalidation', 'runtime', 'launchers')}})
            results = await asyncio.gather(*(self.case(i, c, rows[c]) for i, c in enumerate(cases)))
            overview['results'] = {r['case']: r for r in results}
            overview['ok'] = all(r['ok'] for r in results)
        except BaseException as exc:  # noqa: BLE001
            overview['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            ph.log('run_error', error=overview['error'], tb=traceback.format_exc()[-4000:])
        finally:
            # Leftovers of this evaluation only (its run labels), so concurrent runs of the
            # same task do not count.
            runs = sorted(f'{self.rid}-{c["label"]}' for c in self.cleanups)
            left = await asyncio.to_thread(self.kube.run, ['get', 'pods,pvc', '-l', f'{RUN_LABEL} in ({",".join(runs)})',
                                                           '-o', 'name']) if runs else None
            overview['cleanup'] = {'per_pod_all_gone': all(c['all_gone'] for c in self.cleanups),
                                   'created_confirmed_by_uid': all_created_confirmed(self.uids, self.cleanups),
                                   'pods': len(self.cleanups),
                                   'left_by_run_label': (left.stdout.decode().split() if left.returncode == 0 else None)
                                   if left is not None else []}
            overview['cleanup_all_gone'] = (overview['cleanup']['per_pod_all_gone']
                                            and overview['cleanup']['created_confirmed_by_uid']
                                            and overview['cleanup']['left_by_run_label'] == [])
            _write(run_dir / 'cleanup.json', self.cleanups)
            _write(run_dir / 'uids.json', self.uids)
        overview['timings'] = ph.timings
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - ph.t0, 3)
        _write(run_dir / 'run.json', overview)
        ph.log('run_end', ok=overview['ok'], all_gone=overview['cleanup_all_gone'])
        return overview


async def evaluate(task_id: str, run_dir: Path, *, cases=None, n_cases: int = 3, order_id: str = 's4c',
                   kube: PodBackend | None = None, max_pods: int = 3, accepted: Path | None = None) -> dict:
    """``accepted``: an accepted-submission directory (``acceptance.json`` + ``artifact/``) used
    instead of the task's recorded one; the old invocations must belong to it (checked)."""
    task = TASKS[task_id]
    if accepted is not None:
        from dataclasses import replace
        task = replace(task, sources={**task.sources, 'accepted': str(Path(accepted).resolve())})
    run_dir = Path(run_dir).resolve()
    if (run_dir / 'run.json').exists() or (run_dir / 'phases.jsonl').exists():
        raise FileExistsError(f'{run_dir} already holds a run')
    run_dir.mkdir(parents=True, exist_ok=True)
    if cases is None:
        cases = corpus_order(json.loads(task.path('static_input').read_bytes())['binding'],
                             json.loads(task.path('invocations').read_bytes()))[:n_cases]
    for c in cases:
        if not _CASE.fullmatch(c):
            raise ValueError(f'bad case id {c!r}')
    ev = Evaluation(task, run_dir, order_id=order_id, kube=kube or get_backend(), max_pods=max_pods)
    return await ev.run(list(cases))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', default='D6.4', choices=sorted(TASKS))
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--cases', help='comma-separated case ids (default: first --n cases in corpus order)')
    ap.add_argument('--n', type=int, default=3)
    ap.add_argument('--order-id', default='s4c')
    ap.add_argument('--max-pods', type=int, default=3)
    args = ap.parse_args(argv)
    cases = args.cases.split(',') if args.cases else None
    result = asyncio.run(evaluate(args.task, args.run_dir, cases=cases, n_cases=args.n, order_id=args.order_id,
                                  max_pods=min(args.max_pods, 3)))
    brief = {k: result.get(k) for k in ('ok', 'cleanup_all_gone', 'error', 'wall_seconds')}
    brief['cases'] = {c: {k: r.get(k) for k in ('ok', 'status', 'score_percent', 'error')}
                      for c, r in (result.get('results') or {}).items()}
    print(json.dumps(brief, indent=2, sort_keys=True, default=str))
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
