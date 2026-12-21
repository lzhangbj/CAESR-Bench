"""D6.5: development TaskSpec and evaluation with the trusted solver in its own Pod.

Sources (read-only): the prepared loop tree ``LOOP`` -- package ``r4/D6/D6.5/inputs/package``
(binding/profile in ``r4/D6/D6.5/static-config.json``), the recorded plan template
``r11/D6/post5/.../invocations.json``, the post runtime manifest (guest environment) and the
frozen controller installation ``r11/D6/post5/install`` (the old judge's ``/opt/vendor``), the
old accepted artifact ``r7/D6/attempt4/.../accepted`` -- and the original D6.5 numerical runtime
``releases/c2-release-20261105-r2/assets/runtimes/D6.5`` of the main tree (Python 3.12.7 Anaconda,
NumPy 1.26.4, SciPy 1.13.1; ``runtime.json`` sha256 ``301a6705...``), mounted at ``/runtime``.

Development: the agent Pod gets ``/runtime``, ``/public`` (with text overrides) and launchers
``python3``/``python`` in ``/opt/caesrbench/runtime/bin`` that export the old guest environment
(post-runtime manifest ``guest.environment`` without HOME/TMPDIR: PYTHONHOME=/runtime,
PYTHONPATH=/public, LD_LIBRARY_PATH=/runtime/lib, one thread per numerical library) and exec
``/runtime/bin/python``. The public solver runs in-process with the agent's ``material.py``.

Evaluation (:class:`D65Evaluation`), per case:

1. two fresh Pods with the execution row's resources, both by the public
   ``evaluate_common.start_offline_pod`` (+ ``pod_ip``): first the **solver Pod** (runtime, the
   row's static ``/public`` + ``/package`` inputs, ``/opt/d65`` = ``d6_5_guest.py`` + the
   unchanged pinned ``d65_material_guest.py``/``d65_material_protocol.py``; never the
   submission; empty egress; it LISTENS on TCP 7000), then the **execution Pod** (the same plus
   the submission at ``/work/submission``; its egress list is exactly ``(solver IP, 7000)``; it
   CONNECTS). A start retry on another node happens inside ``start_offline_pod``, so the solver
   address is read only after the solver Pod's final start; the solver Pod is never recreated
   once the execution Pod exists: its name, UID and IP are re-read after the execution Pod is
   ready and any change is an infrastructure error (no stale address can be used);
2. the host starts the solver role (case limit 1200 s from the execution row, host-enforced;
   the solver's own deadline is 5 s shorter so it can record a material failure) and the
   material role, waits for the solver, stops the material, copies ``/work/output/result/``
   (trajectory.npz, checkpoint.json, run.json) out of the solver Pod only, deletes both Pods and
   confirms Pods and PVCs gone by UID;
3. the host builds the execution record (``c2_stages.execution_record``: exit 0 + capture =
   completed, else candidate_failed with ``Submission execution failed``, as
   ``d65_timeout_backend.py:38-51``); a solver setup error (identity checks before any
   material call) is an infrastructure error, never a candidate failure; so is any problem
   with the solver's own capture after its exit 0 (missing, refused or rejected), since the
   solver Pod is trusted;
4. the judge Pod (CPU) runs the judge row's argv with the old judge environment
   (``PYTHONPATH=/opt/vendor:/public``, ``c2_cpu_transport.py:261-262``) on the host-validated
   ``trajectory.npz`` (``/upstream/result/trajectory.npz``, the old capture); the report is
   re-read, decoded (``c2_d6.decode`` = ``D6ArtifactAdapter._decode_row``: candidate_failed ->
   zero tails, ``d6_artifact.py:322-337``) and compared with the old per-case report.

``CAESRBENCH_D65_PROBE=1`` (negative checks): after the material connected, the execution Pod
tries other targets and a second connection to the solver port and lists its listening
sockets; then both roles are stopped and no judge runs.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import stat
import time
import traceback
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import evaluate_common as ecm
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import nodes as node_exclusion
from caesrbench.agentpod import podspec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import (Phases, PodStartFailed, Stage, check_output_files, copy_out,
                                             load_report, run_limited, run_stages, sha256_file, stop_pod,
                                             _utc, _write)
from caesrbench.agentpod.tasks.c2_d6 import D6InvocationsEvaluation, accepted_literals, decode, submission_receipt_values
from caesrbench.agentpod.tasks.c2_stages import (PodGauge, accepted_paths, execution_record, holding, inventory,
                                                 resolve_parallel, resolve_template, stage_input, stage_receipts,
                                                 tree_bytes)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

TASK = 'D6.5'
LOOP = site_config.C2_LOOP
REPO = Path(__file__).resolve().parents[4]
RUNTIME = site_config.ORIGINAL_CHECKOUT / 'releases/c2-release-20261105-r2/assets/runtimes/D6.5'
RUNTIME_MANIFEST_SHA256 = '41e082290f02afbd143ec28fd8418ec62f4fe62c4a5c80e3e6671c634ebc0b04'  # d65_native_runtime
POST = 'r11/D6/post5'
VERIFIER = f'{POST}/prepared/run/trials/artifact/verifier/artifact'
# Old build records (post5: plan template, post-runtime manifest, frozen controller installation and its
# manifest): below site_config.C2_BUILD_RECORDS (default: LOOP); absolute, so ``base / source`` keeps them.
BUILD = site_config.C2_BUILD_RECORDS
SOURCES = {'package': 'r4/D6/D6.5/inputs/package', 'runtime': str(RUNTIME),
           'static_input': 'r4/D6/D6.5/static-config.json', 'invocations': str(BUILD / VERIFIER / 'invocations.json'),
           'old_cases': str(BUILD / VERIFIER), 'old_accepted': 'r7/D6/attempt4/prepared/run/accepted',
           'post_manifest': str(BUILD / POST / 'post-runtime/manifest.json'),
           'vendor': str(BUILD / POST / 'install/src/caesrbench'),
           'vendor_manifest': str(BUILD / POST / 'fixed-install-manifest.json')}
POST_MANIFEST_SHA256 = 'b761d41aa86a5737fa29501581800a5346e7a7944a717843e758216f4da5c7e2'
VENDOR_MANIFEST_SHA256 = 'a895f7e927206677aef656bc43b4e8b3e844e7c0d969e4cd27edd6792e331056'
RUNTIME_TARGET = '/runtime'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
GUEST_DIR = '/opt/d65'
GUEST = Path(__file__).resolve().with_name('d6_5_guest.py')
HELPERS = {'d65_material_guest.py': 'dd8a4457d5a1b0dedddf3cd496bd39f414a4c4a0b901b6f800b985c66fcd5f97',
           'd65_material_protocol.py': 'fea33b1df0dfa94bc096c0085eb4974ed939656835696c3f967879778637b6cf'}
HELPER_SRC = REPO / 'src/caesrbench/harbor'
PORT = 7000
HARNESS_OWNED = ('HOME', 'TMPDIR')
JUDGE_PYTHONPATH = '/opt/vendor:/public'          # c2_cpu_transport.py:261-262
ROLE_FILE_KIB = 1 << 20                           # old role rlimit FSIZE 1 GiB (d65_cpu_inner.role_spec)
OPEN_FILES = 1024                                 # old role rlimit NOFILE
SOLVER_MARGIN_SEC = 5.0                           # solver deadline before the host's case limit
MATERIAL_STOP_SEC = 15.0
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / TASK
OVERRIDE_FILES = ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json',
                  'contract.json', 'task_contract.json')   # old-harness statements
# files that state the metric scale (tasks/c2_scales.py D6 entries; written by
# scripts/update_d6_scale_texts.py). Development /public only; the evaluation execution Pod keeps the frozen files.
SCALE_TEXT_OVERRIDES = ('METRIC.md', 'metric_config.json')
OVERRIDE_FILES = OVERRIDE_FILES + tuple(n for n in SCALE_TEXT_OVERRIDES if n not in OVERRIDE_FILES)
# Public solver override: the frozen file differs only in
# line 13, where the four unused keyword parameters of Equilibrium.__init__ are removed. Delivered to the
# development /public and to both evaluation Pods that run the solver (solver Pod and execution Pod), the same
# bytes; the judge keeps the frozen package. Task-local expected hashes: the binding's public file list must
# still pin the frozen file (SOLVER_BASE_SHA256) and the override must have exactly SOLVER_OVERRIDE_SHA256;
# every other public file keeps the binding's own hash check.
SOLVER_REL = 'caesrbench/tasks/d6_5_permanent/equilibrium.py'
SOLVER_BASE_SHA256 = '8c9ef527280e3b1fb6419a4d0c43458ecf6221cbd62d0531edc8c6a08e3e150b'
SOLVER_OVERRIDE_SHA256 = 'ae3b82f3d4faefa2ac3e3bfc1d07e05bb039eaeaf1a2208534740e40bd38ea34'
SOLVER_OVERRIDE = OVERRIDES / SOLVER_REL
# ---- case sets. ``v2``: the public case files
# carry designer parameters only (``control_schema`` "d6.5-control-program-v2"); the v2 runner computes unloading
# forces (the material's own grip-band reaction), re-grip start shapes and probe anchors from the current solved
# state at run time. Served as overrides of /public (runner + 18 case files) in development and in BOTH evaluation
# Pods (same bytes); the judge keeps the frozen package except the private references of C1-C6, which are replaced
# by new reference runs (D/N references are reproduced by the v2 runner). ``v1``: today's frozen case files and
# runner, bit for bit (``CAESRBENCH_D65_CASES=v1``). The v2 store is outside the repository (private references).
CASE_SET_ENV = 'CAESRBENCH_D65_CASES'
CASE_SETS = ('v3', 'v2', 'v1')              # first = default
PROGRAM_SETS = ('v2', 'v3')                 # case sets served with the v2 runner (control programs)
WORKSPACE = site_config.WORKSPACE
CASES_V2 = WORKSPACE / '.cache/harbor/agentpod/c2-d65cases/cases-v2'
CASES_V2_MANIFEST_SHA256 = 'dfa34b2bee43d699f8783540ab7f5d87dbffd8f493b541f76c561b533d6b0d30'
# v3 (the default): v2 with the load-2 maps of D4, N2, C2, C4, C6 rounded to
# 2 decimals (their exact values had been fitted by the designer against the reference law); new references for
# N2, C2, C4, C6 (C1, C3, C5 = the v2 ones, D/N others = the frozen ones).
CASES_V3 = WORKSPACE / '.cache/harbor/agentpod/c2-d65cases/cases-v3'
CASES_V3_MANIFEST_SHA256 = '878f867159520be43f82ebffba585e096182ac2358a2dc8f3516c90672da89a4'
STORES = {'v2': (CASES_V2, CASES_V2_MANIFEST_SHA256), 'v3': (CASES_V3, CASES_V3_MANIFEST_SHA256)}
RUNNER_REL = 'caesrbench/tasks/d6_5_permanent/runner.py'
RUNNER_V1_SHA256 = 'b8a6e35bd9c815dee5d342d8939ad040b27120284bcc5f2d92c6d39994eac6e7'     # frozen (G.RUNNER)
RUNNER_V2 = OVERRIDES / 'cases-v2' / RUNNER_REL
RUNNER_V2_SHA256 = '614cfe3292ffbd964035e18dba5b98ba1e7fb5215db93d7bf37e5f1dff91f45b'
V2_CONTROL_SCHEMA = 'd6.5-control-program-v2'
V2_MANIFEST_REL = 'inputs.json'               # /public file manifest (hashes of the delivered files)
# the manifest file per case set: v3 = the gen_manifest output of the default delivery, v2 = its frozen copy
MANIFEST_FILES = {'v3': OVERRIDES / V2_MANIFEST_REL, 'v2': OVERRIDES / 'cases-v2' / V2_MANIFEST_REL}
V2_PRIVATE_PREFIX = 'releases/c2-release-20261105-r2/tasks/D6.5/release-r2/private/'   # judge /package paths
COMPARISON_DROPPED = {'ran': False, 'reason': 'old-report comparison not used for the v2/v3 case sets'}
PROBE_ENV = 'CAESRBENCH_D65_PROBE'
_GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
_DEV_ENV = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
            'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
            'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}


# --------------------------------------------------------------------------- runtime and environment
def runtime_manifest(root: Path = RUNTIME) -> dict:
    """``{rel: sha256}`` of the original runtime (``runtime.json`` files, identity checked)."""
    p = Path(root) / 'runtime.json'
    if sha256_file(p) != RUNTIME_MANIFEST_SHA256:
        raise ValueError('D6.5 runtime.json identity changed')
    return dict(json.loads(p.read_bytes())['files'])


def verify_runtime(root: Path = RUNTIME, *, hash_files: bool = True) -> dict:
    """Every regular file under ``root`` is ``runtime.json`` or listed with its sha256; no links,
    special files or missing entries."""
    files = runtime_manifest(root)
    seen, total = set(), 0
    for dirpath, dirs, names in os.walk(root):
        for n in [*dirs, *names]:
            p = Path(dirpath) / n
            rel = p.relative_to(root).as_posix()
            st = p.lstat()
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f'D6.5 runtime link or special file: {rel}')
            if rel == 'runtime.json':
                continue
            if rel not in files or (hash_files and sha256_file(p) != files[rel]):
                raise ValueError(f'D6.5 runtime file drift: {rel}')
            seen.add(rel)
            total += st.st_size
    if seen != set(files):
        raise ValueError(f'D6.5 runtime files missing: {sorted(set(files) - seen)[:5]}')
    return {'root': str(root), 'runtime_json_sha256': RUNTIME_MANIFEST_SHA256, 'files': len(seen), 'bytes': total,
            'hashed': hash_files}


def guest_environment(base: Path = LOOP) -> dict:
    """The post-runtime manifest's ``guest.environment`` (= ``d65_native_runtime.ENVIRONMENT``)."""
    from caesrbench.harbor.d65_native_runtime import ENVIRONMENT
    p = Path(base) / SOURCES['post_manifest']
    if sha256_file(p) != POST_MANIFEST_SHA256:
        raise ValueError('D6.5 post-runtime manifest identity changed')
    guest = json.loads(p.read_bytes())['guest']
    if guest['python'] != RUNTIME_TARGET + '/bin/python' or guest['environment'] != ENVIRONMENT:
        raise ValueError('unexpected D6.5 guest python or environment')
    return dict(guest['environment'])


def env_words(environment: dict, **override) -> str:
    env = {**environment, **override}
    return ' '.join(f'{k}={shlex.quote(env[k])}' for k in sorted(env))


def role_command(environment: dict, role: str, cfg: dict) -> str:
    """Pod command of one evaluation role: old role rlimits (NOFILE 1024, no core, FSIZE 1 GiB;
    NPROC 128 dropped), the exact guest environment, the runtime Python on ``d6_5_guest.py``."""
    return ('[ -n "${BASH_VERSION:-}" ] || exit 90; '
            f'ulimit -n {OPEN_FILES} && ulimit -c 0 && ulimit -f {ROLE_FILE_KIB} || exit 91; '
            'cd /work || exit 93; '
            f'exec env -i {env_words(environment)} {RUNTIME_TARGET}/bin/python -B {GUEST_DIR}/d6_5_guest.py '
            f'{role} ' + shlex.quote(json.dumps(cfg, sort_keys=True, separators=(',', ':'))))


def judge_command(argv, environment: dict, *, file_kib: int) -> str:
    """The judge row's argv (``python3`` = /runtime/bin/python3 by the guest PATH) with the old
    judge environment: guest environment, ``PYTHONPATH=/opt/vendor:/public``."""
    if not argv or argv[0] != 'python3':
        raise ValueError(f'D6.5 judge row runs python3 only, not {argv[:1]}')
    return ('[ -n "${BASH_VERSION:-}" ] || exit 90; '
            f'ulimit -n {OPEN_FILES} && ulimit -c 0 && ulimit -f {int(file_kib)} || exit 91; '
            'cd /work || exit 93; '
            f'exec env -i {env_words(environment, PYTHONPATH=JUDGE_PYTHONPATH)} '
            + ' '.join(shlex.quote(a) for a in argv))


def python_launcher(environment: dict) -> bytes:
    """Development ``python3``/``python``: export the guest environment (HOME/TMPDIR excepted,
    they belong to the harness), exec the runtime Python."""
    lines = ['#!/bin/sh', '# D6.5 runtime launcher: guest.environment of the post-runtime manifest']
    lines += [f'export {k}={shlex.quote(environment[k])}' for k in sorted(environment) if k not in HARNESS_OWNED]
    lines.append(f'exec {RUNTIME_TARGET}/bin/python "$@"')
    return ('\n'.join(lines) + '\n').encode()


def stage_guest_code(dest: Path) -> dict:
    """``dest`` = ``d6_5_guest.py`` + the two unchanged old helpers (sha256 checked); ``{name: sha256}``."""
    dest.mkdir(parents=True, exist_ok=False)
    for name, want in HELPERS.items():
        shutil.copyfile(HELPER_SRC / name, dest / name)
        if sha256_file(dest / name) != want:
            raise ValueError(f'D6.5 helper {name} changed')
    shutil.copyfile(GUEST, dest / 'd6_5_guest.py')
    return {p.name: sha256_file(p) for p in sorted(dest.iterdir())}


def vendor_material(base: Path = LOOP) -> tuple[Material, dict]:
    """The old judge's ``/opt/vendor`` (frozen controller ``src/caesrbench`` of post5)."""
    mp = Path(base) / SOURCES['vendor_manifest']
    if sha256_file(mp) != VENDOR_MANIFEST_SHA256:
        raise ValueError('D6.5 controller manifest identity changed')
    pre = 'src/caesrbench/'
    files = {k[len(pre):]: v for k, v in json.loads(mp.read_bytes())['files'].items() if k.startswith(pre)}
    m = Material.dir(Path(base) / SOURCES['vendor'], '/opt/vendor/caesrbench', name='vendor', manifest=files)
    return m, {'source': str(Path(base) / SOURCES['vendor']), 'manifest_sha256': VENDOR_MANIFEST_SHA256,
               'files': len(files)}


# --------------------------------------------------------------------------- public solver override
def check_solver_override(base_sha256: str, override: Path = SOLVER_OVERRIDE) -> dict:
    """The task-local expected-hash entry for exactly ``SOLVER_REL``: the binding (or plan row) pins the
    frozen file, and the override file has the pinned override hash. Raises otherwise."""
    if base_sha256 != SOLVER_BASE_SHA256:
        raise ValueError(f'D6.5 public {SOLVER_REL}: binding hash {base_sha256} is not the frozen file')
    p = Path(override)
    if p.is_symlink() or not p.is_file() or sha256_file(p) != SOLVER_OVERRIDE_SHA256:
        raise ValueError(f'D6.5 public {SOLVER_REL}: override differs from its expected sha256')
    return {SOLVER_REL: {'base_sha256': base_sha256, 'override_sha256': SOLVER_OVERRIDE_SHA256}}


def delivered_public_manifest(public_manifest: dict, override: Path = SOLVER_OVERRIDE) -> dict:
    """``{rel: sha256}`` of the delivered ``/public`` code and data: the binding's manifest with exactly the
    solver entry replaced by the override's expected hash (after :func:`check_solver_override`)."""
    check_solver_override(public_manifest.get(SOLVER_REL, ''), override)
    return {**public_manifest, SOLVER_REL: SOLVER_OVERRIDE_SHA256}


def with_solver_override(mats: list, row: dict, override: Path = SOLVER_OVERRIDE) -> tuple[list, dict]:
    """Evaluation: the row's ``/public`` static material plus the solver override (base hash from the
    row's own inputs, override hash pinned). Returns ``(materials, override record)``."""
    shas = {f['path']: f['sha256'] for f in row['inputs']}
    src = [it['path'] for it in row['data_plan']['inputs']
           if it['source'] == 'static' and it['guest_path'] == f'/public/{SOLVER_REL}']
    if len(src) != 1:
        raise ValueError(f'D6.5 row {row.get("stage_id")}: expected one static /public/{SOLVER_REL}')
    check_solver_override(shas[src[0]], override)
    idx = [i for i, m in enumerate(mats) if isinstance(m, Material) and m.target == '/public']
    if len(idx) != 1:
        raise ValueError('D6.5: expected exactly one /public material')
    base = mats[idx[0]]
    out = list(mats)
    out[idx[0]] = replace(base, overrides={**base.overrides, SOLVER_REL: Path(override)})
    record = out[idx[0]].override_record()
    if record[SOLVER_REL]['base_sha256'] != SOLVER_BASE_SHA256:
        raise ValueError(f'D6.5 staged /public/{SOLVER_REL} is not the frozen file')
    return out, record


# --------------------------------------------------------------------------- case sets
def case_set(value: str | None = None) -> str:
    """The selected case set: ``value``, else ``$CAESRBENCH_D65_CASES``, else ``v3``."""
    v = value if value is not None else (os.environ.get(CASE_SET_ENV) or CASE_SETS[0])
    if v not in CASE_SETS:
        raise ValueError(f'{CASE_SET_ENV} must be one of {CASE_SETS}, not {v!r}')
    return v


def store(cases: str) -> tuple[Path, str]:
    """(store root, pinned manifest sha256) of a control-program case set (v2, v3)."""
    if cases not in STORES:
        raise ValueError(f'D6.5: no store for case set {cases!r}')
    return STORES[cases]


def verify_cases(cases: str) -> dict:
    root, sha = store(cases)
    return verify_cases_v2(root, sha)


def verify_cases_v2(root: Path = CASES_V2, expected: str | None = None) -> dict:
    """``manifest.json`` identity, then every listed file's sha256 and no unlisted file."""
    root = Path(root)
    if sha256_file(root / 'manifest.json') != (expected or CASES_V2_MANIFEST_SHA256):
        raise ValueError('D6.5 v2 case set manifest identity changed')
    files = json.loads((root / 'manifest.json').read_bytes())['files']
    seen = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() or p.is_symlink()}
    if seen != set(files) | {'manifest.json'}:
        raise ValueError(f'D6.5 v2 case set has unlisted or missing files: '
                         f'{sorted(seen ^ (set(files) | {"manifest.json"}))[:5]}')
    for rel, sha in files.items():
        p = root / rel
        if p.is_symlink() or sha256_file(p) != sha:
            raise ValueError(f'D6.5 v2 case file changed: {rel}')
    return {'root': str(root), 'manifest_sha256': sha256_file(root / 'manifest.json'), 'files': len(files)}


def check_runner_v2(path: Path = RUNNER_V2) -> None:
    p = Path(path)
    if p.is_symlink() or not p.is_file() or sha256_file(p) != RUNNER_V2_SHA256:
        raise ValueError(f'D6.5 v2 runner {RUNNER_REL} differs from its pinned sha256')


def v2_public_overrides(root: Path = CASES_V2, *, verify: bool = True, cases: str = 'v2') -> dict:
    """``{/public relative path: host file}`` for v2: the v2 runner, the 18 v2 case files and the public file
    manifest ``inputs.json`` listing their hashes (written by gen_manifest.py for the v2 delivery;
    v1 keeps the frozen manifest)."""
    if verify:
        verify_cases_v2(root, store(cases)[1])
    check_runner_v2()
    out = {RUNNER_REL: RUNNER_V2, V2_MANIFEST_REL: MANIFEST_FILES[cases]}
    if cases == 'v2':        # v2 keeps the scale it was evaluated with (table d6r4) in the agent's metric_config
        out['metric_config.json'] = OVERRIDES / 'cases-v2' / 'metric_config.json'
    for c in sorted((Path(root) / 'public/cases').iterdir()):
        out[f'cases/{c.name}/inputs.json'] = c / 'inputs.json'
    return out


def v2_judge_overrides(case: str, root: Path = CASES_V2) -> dict:
    """``{/package relative path: host file}``: the case's new private reference (C1-C6), else nothing."""
    p = Path(root) / 'private' / f'{case}.npz'
    return {V2_PRIVATE_PREFIX + f'{case}.npz': p} if p.is_file() else {}


def with_overrides(mats: list, target: str, extra: dict) -> list:
    """``mats`` with ``extra`` added to the overrides of the single Material at ``target``."""
    idx = [i for i, m in enumerate(mats) if isinstance(m, Material) and m.target == target]
    if len(idx) != 1:
        raise ValueError(f'D6.5: expected exactly one {target} material')
    out = list(mats)
    out[idx[0]] = replace(out[idx[0]], overrides={**out[idx[0]].overrides, **extra})
    return out


# --------------------------------------------------------------------------- evaluation
def parse_record(text: str, prefix: str) -> dict | None:
    """The last ``prefix{json}`` line (untrusted for the material role: bounded, strict JSON)."""
    for line in reversed((text or '').splitlines()):
        if line.startswith(prefix) and len(line) < (1 << 20):
            try:
                v = json.loads(line[len(prefix):], parse_constant=lambda c: None)
            except ValueError:
                return None
            return v if isinstance(v, dict) else None
    return None


@dataclass(frozen=True)
class D65Evaluation(D6InvocationsEvaluation):
    port: int = PORT
    case_set: str = 'v1'                 # d65_evaluation() selects v2 by default

    def compare(self, case: str, new_report: Path, erec: dict) -> dict:
        if self.case_set in PROGRAM_SETS:
            return dict(COMPARISON_DROPPED)
        return super().compare(case, new_report, erec)

    def guest(self) -> dict:
        return guest_environment(self.base)

    def runtime_mount(self) -> rl.Mount:
        return rl.Mount('runtime', RUNTIME_TARGET, True, (rl.Source('tree', self.path('runtime')),))

    # ------------------------------------------------------------------ two-Pod execution
    async def execute(self, case: str, row: dict, ctx: dict, sdir: Path, *, probe: bool = False) -> dict:
        """Solver Pod + execution Pod for one case. Returns ``{'overview': <run_stages-shaped
        overview of stage 'execution'>, 'solver': record, 'material': record, ...}``."""
        environment = self.guest()
        res, rinfo = self.resources(ctx['profile'], 'execution')
        limit = float(rinfo['seconds'])
        acc = accepted_paths(row)
        if acc != ('/work/submission',) or stage_input(row) is not None:
            raise ValueError('D6.5 execution row must take exactly the submission at /work/submission')
        if row['data_plan']['output_root'] != '/work/output' or row['expected_outputs'] != ['result/trajectory.npz']:
            raise ValueError('unexpected D6.5 execution outputs')
        inputs = ec_original_inputs(row['argv'])
        sdir.mkdir(parents=True, exist_ok=True)
        ph = Phases(sdir)
        rid = uuid.uuid4().hex[:6]
        code = stage_guest_code(sdir / 'host/d65')
        common = [self.runtime_mount(), rl.Mount('d65', GUEST_DIR, True, (rl.Source('dir', sdir / 'host/d65'),))]
        smats, srec = self.stage_materials(row, sdir / 'solver', ctx['store'], configs={}, nested={})
        mmats, mrec = self.stage_materials(row, sdir / 'material', ctx['store'], configs={},
                                           nested={'/work/submission': ctx['submission']})
        smats, srec['solver_override'] = with_solver_override(smats, row)      # same bytes in both Pods
        mmats, mrec['solver_override'] = with_solver_override(mmats, row)
        if self.case_set in PROGRAM_SETS:              # v2 runner + the set's case files, same bytes in both Pods
            extra = v2_public_overrides(store(self.case_set)[0], cases=self.case_set)
            smats, mmats = with_overrides(smats, '/public', extra), with_overrides(mmats, '/public', extra)
            srec['v2_overrides'] = mrec['v2_overrides'] = {k: sha256_file(v) for k, v in sorted(extra.items())}
        smounts = [*common, *ecm._mounts_for(smats, sdir / 'host/solver')]
        mmounts = [*common, *ecm._mounts_for(mmats, sdir / 'host/material')]
        if any(m.target == '/work/submission' for m in smounts):
            raise ValueError('the submission must never reach the solver Pod')
        out: dict = {'guest_code': code, 'solver_materials': srec, 'material_materials': mrec, 'limit': limit,
                     'run_id': rid, 'probe_mode': probe}
        _write(sdir / 'materials.json', {'solver': mat.inventory(smounts), 'material': mat.inventory(mmounts)})
        uids: dict = {}
        envs: dict = {}
        tasks: list = []
        cleanups: list = []
        stage: dict = {'ok': False}
        overview: dict = {'run_id': rid, 'stages': {'execution': stage}, 'outputs': {}}
        try:
            overview['node_exclusion'] = await asyncio.to_thread(node_exclusion.exclusion_details)
        except Exception as exc:  # noqa: BLE001
            overview['node_exclusion'] = {'error': str(exc)[:300]}
        # the solver Pod runs while the material Pod may wait in the queue for quota
        deadline_pod = int(1800 + limit + 1800) + ecm.queue_extension_sec(1) + ecm.load_slot_extension_sec(1)
        group = None               # solver and material follow one queue decision
        if ecm.scheduler_present():     # (queues exist only with a cluster scheduler)
            from caesrbench.agentpod.borrow import QueueGroup
            group = QueueGroup()
        try:
            for role, mounts in (('solver', smounts), ('material', mmounts)):
                holder: dict = {}
                egress = [] if role == 'solver' else [(out['solver_ip'], self.port)]
                try:
                    with ph.phase(f'pod_start:{role}'):
                        envs[role] = await ecm.start_offline_pod(
                            name=f'{podspec.NAME_PREFIX}{ctx["order_id"]}-{rid}-{role[:3]}', order_id=ctx['order_id'],
                            run_id=f'{rid}-{role[:3]}', mounts=mounts, materials_size=ecm.materials_size_for(mounts),
                            kube=ctx['kube'], ph=ph, uids=uids, start_timeout_sec=1800,
                            active_deadline_seconds=deadline_pod, env_holder=holder, egress=egress, env={},
                            queue_group=group, ports=[self.port] if role == 'solver' else (),
                            # the host starts the solver role (its listener) after both Pods are ready
                            late_egress=role == 'material', **res.pod_kwargs())
                except PodStartFailed as exc:
                    stage.update(exc.record(), role=role)
                    raise
                finally:
                    envs.setdefault(role, holder.get('env'))
                ip, node = await ecm.pod_ip(ctx['kube'], envs[role])
                out[f'{role}_ip'], out[f'{role}_node'] = ip, node
                out[f'{role}_pod'] = {'name': envs[role].pod_name, 'uid': envs[role].pod_uid, 'ip': ip, 'node': node,
                                      'egress': [list(e) for e in egress],
                                      'excluded_nodes': node_exclusion.applied(envs[role].pod_spec)}
            senv, menv = envs['solver'], envs['material']
            sip, _ = await ecm.pod_ip(ctx['kube'], senv)       # solver unchanged since the execution Pod's egress
            if (sip, senv.pod_uid) != (out['solver_ip'], out['solver_pod']['uid']):
                raise RuntimeError('solver Pod address or UID changed after the execution Pod was created')
            stage.update(pod=senv.pod_name, uid=senv.pod_uid, material_pod=menv.pod_name, material_uid=menv.pod_uid)
            await senv.exec('mkdir -p /work/output /work/d65', timeout_sec=60)
            scfg = {'seconds': limit - SOLVER_MARGIN_SEC, 'peer_ip': out['material_ip'], 'port': self.port,
                    'inputs': inputs, 'out': '/work/output/result', 'state_dir': '/work/d65'}
            if self.case_set in PROGRAM_SETS:
                scfg['runner_sha256'] = RUNNER_V2_SHA256
            mcfg = {'host': out['solver_ip'], 'port': self.port, 'seconds': limit,
                    'material': '/work/submission/material.py'}
            scmd, mcmd = role_command(environment, 'solver', scfg), role_command(environment, 'material', mcfg)
            out['commands'] = {'solver': scmd, 'material': mcmd}
            logs = sdir / 'logs'
            with ph.phase('run:execution'):
                t0 = time.monotonic()
                solver_task = asyncio.create_task(run_limited(senv, scmd, seconds=limit, log_dir=logs,
                                                              log_name='solver'))
                material_task = asyncio.create_task(run_limited(menv, mcmd, seconds=limit + 60, log_dir=logs,
                                                                log_name='material'))
                tasks += [solver_task, material_task]
                if probe:
                    out['probe'] = await self.negative_probe(senv, menv, out, ph, logs, deadline=t0 + 300)
                    for e in (senv, menv):
                        await e.kill_all()
                done, _ = await asyncio.wait({solver_task, material_task}, return_when=asyncio.FIRST_COMPLETED)
                if solver_task not in done:
                    # The material process ended first (as a dead material guest gave the old solver
                    # pipe EOF): a connected solver fails by itself; one still waiting is stopped.
                    out['material_ended_first'] = True
                    try:
                        await asyncio.wait_for(asyncio.shield(solver_task), MATERIAL_STOP_SEC * 2)
                    except asyncio.TimeoutError:
                        out['solver_killed_by_host'] = await senv.kill_all()
                srun = await solver_task
                out['solver_wall_seconds'] = round(time.monotonic() - t0, 3)
                try:
                    mrun = await asyncio.wait_for(asyncio.shield(material_task), MATERIAL_STOP_SEC)
                except asyncio.TimeoutError:
                    out['material_killed_by_host'] = await menv.kill_all()
                    mrun = await material_task
            out['solver_run'], out['material_run'] = srun, mrun
            out['solver'] = parse_record((logs / 'solver.stdout').read_text(errors='replace'), 'WB_D65_SOLVER=')
            out['material'] = parse_record((logs / 'material.stdout').read_text(errors='replace'), 'WB_D65_MATERIAL=')
            stage['run'] = {k: srun[k] for k in ('exit_code', 'seconds', 'timed_out', 'leftover_processes_after_kill')}
            if (out['solver'] or {}).get('status') == 'setup_error':
                raise RuntimeError(f'solver setup failed: {(out["solver"] or {}).get("error")}')
            out_dir = sdir / 'outputs/execution'
            with ph.phase('copy_out:execution'):
                have = await senv.exec('for n in trajectory.npz run.json checkpoint.json; do '
                                       '[ -f /work/output/result/$n ] && echo WB_HAVE $n; done; true', timeout_sec=60)
                names = {l.split()[1] for l in (have.stdout or '').splitlines() if l.startswith('WB_HAVE ')}
                # trajectory.npz is written by the TRUSTED solver Pod: any copy-out refusal or a missing
                # file after the solver's exit 0 is an infrastructure error;
                # a candidate failure is the solver's non-zero exit.
                if 'trajectory.npz' in names:      # the capture (the old expected output)
                    try:
                        stage['copied'] = await copy_out(senv, '/work/output', ['result/trajectory.npz'], out_dir,
                                                         max_bytes=self.output_max_bytes)
                    except Exception as exc:
                        raise RuntimeError(f'trusted solver capture copy-out failed: {type(exc).__name__}: '
                                           f'{exc}') from exc
                elif srun['exit_code'] == 0:
                    raise RuntimeError('trusted solver exited 0 without result/trajectory.npz')
                evidence = [f'result/{n}' for n in ('run.json', 'checkpoint.json') if n in names]
                if evidence:                        # solver evidence, never given to the judge
                    try:
                        out['evidence_copied'] = await copy_out(senv, '/work/output', evidence, sdir / 'evidence',
                                                                max_bytes=64 << 20)
                    except Exception as exc:  # noqa: BLE001 - evidence only
                        out['evidence_error'] = f'{type(exc).__name__}: {exc}'[:500]
        except BaseException as exc:  # noqa: BLE001 - recorded; cleanup below
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
            for task in tasks:                      # role commands still pending: stop them first
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for role in ('material', 'solver'):
                e = envs.get(role)
                if e is not None:
                    with ph.phase(f'teardown:{role}'):
                        cleanups.append({'role': role, **await stop_pod(e, ctx['kube'], f'{rid}-{role[:3]}')})
            _write(sdir / 'uids.json', uids)
            _write(sdir / 'cleanup.json', cleanups)
        gone = bool(cleanups) and all(c['all_gone'] for c in cleanups) and ecm.all_created_confirmed(uids, cleanups)
        stage['cleanup'] = gone
        overview['cleanup_all_gone'] = gone
        if 'error' not in overview and (sdir / 'outputs/execution').is_dir():
            try:
                stage['outputs'] = check_output_files(sdir / 'outputs/execution', suffixes=('.npz',),
                                                      max_bytes=self.output_max_bytes, max_files=100)
                overview['outputs']['execution'] = str(sdir / 'outputs/execution')
            except (ValueError, RecursionError) as exc:      # trusted solver output: infrastructure
                overview['error'] = f'RuntimeError: trusted solver capture rejected: {exc}'[:2000]
        stage['ok'] = 'error' not in overview and (stage.get('run') or {}).get('exit_code') == 0
        out['overview'] = overview
        out['timings'] = ph.timings
        _write(sdir / 'execution.json', out)
        return out

    async def negative_probe(self, senv, menv, out: dict, ph: Phases, logs: Path, *, deadline: float) -> dict:
        """After the material connected: connection attempts from the execution Pod."""
        rec: dict = {}
        while time.monotonic() < deadline:
            r = await senv.exec('cat /work/d65/accepted.json 2>/dev/null', timeout_sec=30)
            if (r.stdout or '').strip().startswith('{'):
                rec['accepted'] = json.loads(r.stdout)
                break
            await asyncio.sleep(2)
        else:
            rec['error'] = 'the material did not connect in time'
            return rec
        sip = out['solver_ip']
        from caesrbench.agentpod.backend import cluster_service_address
        svc = cluster_service_address()
        cfg = {'targets': [[sip, self.port, f'solver {sip}:{self.port} (second connection)'],
                           [sip, self.port + 1, f'solver {sip}:{self.port + 1}'],
                           [sip, 22, f'solver {sip}:22'],
                           [svc, 443, f'kubernetes {svc}:443'], ['1.1.1.1', 443, '1.1.1.1:443'],
                           ['8.8.8.8', 53, '8.8.8.8:53'], ['169.254.169.254', 80, 'metadata 169.254.169.254:80']]}
        from caesrbench.agentpod.backend import probe_script    # Docker: neutral service target
        cfg = json.loads(probe_script(json.dumps(cfg), getattr(menv, 'kube', None)))
        r = await menv.exec(role_command(self.guest(), 'probe', cfg), timeout_sec=120)
        logs.mkdir(parents=True, exist_ok=True)
        (logs / 'probe.stdout').write_text((r.stdout or '')[-(1 << 20):])
        rec['exit_code'] = r.return_code
        rec['result'] = parse_record(r.stdout, 'WB_D65_PROBE=')
        rec['ok'] = bool(rec['result'] and rec['result'].get('all_refused') and not rec['result'].get('listening_tcp_ports'))
        ph.log('negative_probe', **rec)
        return rec

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        values = submission_receipt_values(ctx['submission'])
        rows = dict(rows, judge=accepted_literals(rows['judge'], values))
        environment = self.guest()
        cdir = ctx['run_dir'] / 'cases' / case
        cdir.mkdir(parents=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False}
        probe = os.environ.get(PROBE_ENV) == '1'
        try:
            xres, _ = self.resources(ctx['profile'], 'execution')
            with holding(ctx, 2, 2 * xres.gpu):              # solver Pod + execution Pod
                ex = await self.execute(case, rows['execution'], ctx, cdir / 'execution', probe=probe)
            ctx['cleanups'].append(ex['overview'].get('cleanup_all_gone'))
            rec['execution_detail'] = {k: ex.get(k) for k in ('solver', 'material', 'solver_wall_seconds',
                                                              'solver_pod', 'material_pod', 'probe', 'timings')}
            if probe:
                rec['probe'] = ex.get('probe')
                rec['ok'] = bool(ex['overview'].get('cleanup_all_gone')) and bool((ex.get('probe') or {}).get('ok'))
                rec['status'] = 'probe_only'
                return rec
            erec = execution_record(case, ex['overview'], ['trajectory.npz'], 'result')
            rec['execution'] = erec
            _write(cdir / 'execution' / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            # ---- judge: the old capture was result/trajectory.npz only
            ju = rows['judge']
            up = stage_input(ju)
            if accepted_paths(ju) or up is None:
                raise ValueError('judge row must take the execution capture and never the submission')
            up_path, up_stage, allow_missing, up_file = up
            if up_stage != 'execution' or up_file or (erec['status'] != 'completed' and not allow_missing):
                raise ValueError('judge upstream contract not met')
            jdir = cdir / 'judge'
            upstream = jdir / 'upstream'
            (upstream / 'result').mkdir(parents=True)
            if erec['status'] == 'completed':
                os.link(Path(ex['overview']['outputs']['execution']) / 'result/trajectory.npz',
                        upstream / 'result/trajectory.npz')
            configs = {c['guest_path']: resolve_template(c['template'], stage_receipts(erec))
                       for c in ju['data_plan']['configs']}
            rec['judge_config'] = configs
            res, rinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.stage_materials(ju, jdir, ctx['store'], configs=configs,
                                                                nested={up_path: upstream})
            if self.case_set in PROGRAM_SETS:          # new private references of the set (judge only)
                jextra = v2_judge_overrides(case, store(self.case_set)[0])
                if jextra:
                    mats = with_overrides(mats, '/package', jextra)
                rec['judge_v2_overrides'] = {k: sha256_file(v) for k, v in jextra.items()}
            jroot = ju['data_plan']['output_root']
            jparent, jname = jroot.rsplit('/', 1)
            cmd = judge_command(ju['argv'], environment, file_kib=rinfo['workspace_mib'] * 1024)
            st = Stage('judge', argv=cmd, materials=[self.runtime_mount(), ctx['vendor'], *mats], resources=res,
                       seconds=rinfo['seconds'], outputs=[f'{jname}/{n}' for n in ju['expected_outputs']],
                       output_root=jparent, output_max_bytes=self.report_max_bytes * 4)
            rec['judge_command'] = cmd
            with holding(ctx, 1, res.gpu):
                jo = await run_stages([st], jdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            report_path = Path(jo['outputs']['judge']) / jname / self.report_name
            report = load_report(report_path, self.report_max_bytes)
            decoded = self.decode(self.task_id, report, case, erec)
            ctx.setdefault('reports', {})[case] = (report, decoded)
            shutil.copyfile(report_path, cdir / self.report_name)
            rec.update(report_sha256=sha256_file(report_path), valid=decoded['valid'], status=decoded['status'],
                       score_percent=decoded['score_percent'], decoded=decoded)
            rec['comparison'] = self.compare(case, cdir / self.report_name, erec)
            rec['ok'] = bool(ex['overview'].get('cleanup_all_gone')) and bool(jo.get('cleanup_all_gone'))
        except BaseException as exc:  # noqa: BLE001 - recorded, next case continues
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
        finally:
            rec['wall_seconds'] = round(time.monotonic() - t0, 3)
            rec['host_bytes'] = tree_bytes(cdir)
            _write(cdir / 'case.json', rec)
        return rec

    # ------------------------------------------------------------------ the TaskSpec contract
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        """As ``InvocationsEvaluation.evaluate`` with the D6.5 runtime check and the vendor tree."""
        from caesrbench.agentpod.backend import get_backend
        parallel = resolve_parallel(parallel_cases)      # refused before anything is created
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': self.task_id, 'order_id': order_id, 'start_utc': _utc(), 'ok': False,
                          'cleanup_all_gone': True, 'score': None, 'submission': str(submission_dir),
                          'probe_mode': os.environ.get(PROBE_ENV) == '1'}
        ctx: dict = {'run_dir': run_dir, 'order_id': order_id, 'kube': kube or get_backend(), 'cleanups': [],
                     'store': run_dir / 'host/store', 'gauge': PodGauge()}
        overview['parallel'] = {'parallel_cases': parallel}
        try:
            loaded = self.load()
            cases = self.cases_for(loaded, cases)
            overview['cases'] = cases
            rows = ec.plan_rows(loaded['invocations'], cases)
            try:
                overview['prevalidation'] = self.prevalidate(Path(submission_dir), run_dir / 'inputs/submission')
            except (ValueError, OSError, RecursionError, UnicodeError) as exc:
                overview['prevalidation'] = {'ok': False, 'reason': f'{type(exc).__name__}: {exc}'[:2000]}
                overview['error'] = 'submission rejected: ' + overview['prevalidation']['reason']
                return self._finish(overview, run_dir, t0)
            overview['prevalidation']['ok'] = True
            ctx['submission'] = run_dir / 'inputs/submission'
            ctx['profile'] = loaded['static_input']['profile']
            overview['runtime'] = verify_runtime(self.path('runtime'))
            vendor, vinfo = vendor_material(self.base)
            problems = vendor.check()
            if problems:
                raise ValueError(f'vendor tree drift: {problems[:3]}')
            ctx['vendor'] = vendor.mount()
            _write(run_dir / 'inputs.json', {
                'task': self.task_id, 'sources': {k: str(self.path(k)) for k in self.sources},
                'invocations_sha256': sha256_file(self.path('invocations')),
                'binding_sha256': loaded['binding_sha256'], 'runtime': overview['runtime'],
                'post_manifest_sha256': POST_MANIFEST_SHA256, 'guest_environment': self.guest(), 'vendor': vinfo,
                'helpers': HELPERS, 'guest_sha256': sha256_file(GUEST), 'prevalidation': overview['prevalidation'],
                'solver_override': {SOLVER_REL: {'base_sha256': SOLVER_BASE_SHA256,
                                                 'override_sha256': SOLVER_OVERRIDE_SHA256}},
                'stage_gpu': self.stage_gpu, 'notes': self.notes, 'case_set': self.case_set,
                'cases_v2': verify_cases(self.case_set) if self.case_set in PROGRAM_SETS else None,
                'runner_sha256': RUNNER_V2_SHA256 if self.case_set in PROGRAM_SETS else RUNNER_V1_SHA256})
            results, overview['parallel'] = await self.run_cases(cases, rows, ctx, parallel)
            overview['results'] = results
            overview['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent',
                                                                 'report_sha256', 'error', 'wall_seconds', 'host_bytes')}
                                       | {'byte_identical_to_old': (r.get('comparison') or {}).get('byte_identical'),
                                          'solve_seconds': ((r.get('execution_detail') or {}).get('solver') or {}).get('solve_seconds'),
                                          'rpcs': ((r.get('execution_detail') or {}).get('solver') or {}).get('rpcs')}
                                       for c, r in results.items()}
            scores = [r.get('score_percent') for r in results.values()]
            overview['ok'] = bool(results) and all(r['ok'] for r in results.values())
            overview['aggregate'] = 'mean'
            overview['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        except BaseException as exc:  # noqa: BLE001
            overview['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(overview, run_dir, t0, ctx['cleanups'])


def ec_original_inputs(argv) -> str:
    """The case's public inputs path from the unchanged execution argv
    (``d65_cpu_inner.original_arguments``)."""
    from caesrbench.harbor.d65_cpu_inner import original_arguments
    return original_arguments(list(argv))


def d65_evaluation(base: Path = LOOP, cases: str | None = None) -> D65Evaluation:
    """``cases``: ``'v3'`` (default, see :func:`case_set`), ``'v2'`` or ``'v1'`` (frozen case files and runner)."""
    chosen = case_set(cases)
    if chosen in PROGRAM_SETS:
        verify_cases(chosen)
        check_runner_v2()
    si = json.loads((Path(base) / SOURCES['static_input']).read_bytes())
    entry = si['binding']['entrypoints']
    return D65Evaluation(
        case_set=chosen,
        task_id=TASK, base=Path(base), sources=dict(SOURCES), runtime_manifest_sha256=RUNTIME_MANIFEST_SHA256,
        runtime_mounts={'execution': (), 'judge': ()},          # runtime_mount() is used instead
        submission_paths={'execution': ('/work/submission',)},
        entrypoints={'contract': entry['contract'], 'package_check': entry['package_check']},
        decode=decode, report_name='native.json', stage_gpu={'judge': 0},
        output_suffixes=('.json', '.npz'),
        notes={'structure': 'per case: solver Pod (trusted, listens TCP 7000, no submission) + execution Pod '
                            '(submission, egress only solver IP:7000, connects); unchanged d65 framing/protocol '
                            'with TCP_NODELAY; then a CPU judge Pod',
               'case_limit': '1200 s (execution row) host-enforced on the solver role, covering connect + solve; '
                             'solver deadline 5 s earlier for its own failure record',
               'resources': 'both execution Pods get the execution row resources (16 CPU, 32 GiB, 64 GiB workspace)',
               'dropped': 'runsc ps process tables, the 128-process limit and NPROC rlimit; '
                          'cleanup = both Pods and PVCs gone by UID',
               'judge_gpu': 'profile judge algorithm_device CPU; the old judge Pod held an unused H100',
               'judge_env': 'guest environment with PYTHONPATH=/opt/vendor:/public; /opt/vendor = post5 install',
               'aggregate': 'per-case decode only; score = mean of the cases run',
               'solver_override': f'/public/{SOLVER_REL} in the solver and execution Pods = the development override '
                                  '(four unused keyword parameters removed); the judge keeps the frozen package',
               'case_set': ('v2: /public runner + 18 case files = control programs, in the solver '
                            'and execution Pods; judge: frozen package, C1-C6 private references replaced'
                            .replace('v2 (', f'{chosen} (') if chosen in PROGRAM_SETS else 'v1: frozen case files and runner')})


# --------------------------------------------------------------------------- development
def d65() -> TaskSpec:
    ev = d65_evaluation()
    v2_extra = (v2_public_overrides(store(ev.case_set)[0], cases=ev.case_set) if ev.case_set in PROGRAM_SETS
                else {})
    package = ev.path('package')
    si = json.loads(ev.path('static_input').read_bytes())
    dev = next(s for s in si['profile']['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    prefix = f'harbor_public/{TASK}/'
    public_manifest = {f['path'][len(prefix):]: f['sha256'] for f in si['binding']['public_files']
                       if f['path'].startswith(prefix)}
    materials = [
        Material.dir(ev.path('runtime'), RUNTIME_TARGET, kind='tree', name='runtime',
                     manifest=runtime_manifest(ev.path('runtime'))),
        Material.dir(package / prefix, '/public', kind='tree', name='public', manifest=public_manifest,
                     overrides={**{n: OVERRIDES / n for n in OVERRIDE_FILES}, SOLVER_REL: SOLVER_OVERRIDE,
                                **v2_extra})]
    check_solver_override(public_manifest.get(SOLVER_REL, ''))

    def prepare_materials(host_dir: Path) -> list:
        """Runtime structure check (check() hashed the files), budget against the profile, launchers."""
        check_solver_override(public_manifest.get(SOLVER_REL, ''))       # again at run time
        verify_runtime(ev.path('runtime'), hash_files=False)
        budget = json.loads((package / prefix / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D6.5 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        py = python_launcher(guest_environment(ev.base))
        for n in ('python3', 'python'):
            (bindir / n).write_bytes(py)
            (bindir / n).chmod(0o755)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        """The task's static package check (``c2_common.submission.check`` with the contract
        policy: no links, <= 5 GiB, material.py + summary.md, ``ast.parse``); never imports it."""
        try:
            _, result = ec.package_check(Path(path), package, ev.entrypoints)
        except (ValueError, OSError, RecursionError, UnicodeError, SyntaxError) as exc:
            return False, str(exc)
        kind = result.get('kind') if isinstance(result, dict) else None
        return True, f'D6.5 package accepted ({kind or "checked"})'

    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id=TASK,
        materials=materials,
        prepare_materials=prepare_materials,
        env=dict(_DEV_ENV),
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12.7 '
                      'from /runtime with NumPy 1.26.4, SciPy 1.13.1 and Pillow, /public on PYTHONPATH and one thread '
                      'per numerical library; it is the interpreter and environment evaluation uses. One H100 GPU is '
                      'allocated, but the task runtime has no GPU framework. `ffmpeg` and `ffprobe` are on PATH.'),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': ec.GUEST_SHM_MIB},
                                container_env=dict(_GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        # material.py and the top level must compile with /runtime's Python 3.12.7 (the
        # evaluation's material-role interpreter); deeper files only warn.
        submission_python={'interpreter': f'{RUNTIME_TARGET}/bin/python', 'files': ['material.py', '*.py'],
                           'warn_files': ['**/*.py']},
        notes=('development = original D6.5 runtime at /runtime, launchers python3/python with the old '
               'guest environment, /public with text overrides; the public solver runs in-process. Evaluation: '
               'tasks/d6_5.D65Evaluation (solver Pod + execution Pod over TCP, then the CPU judge); --submission is '
               'the plain submission directory; CAESRBENCH_D65_PROBE=1 runs the negative network checks only.'),
    )


TASKS = {TASK: d65}
