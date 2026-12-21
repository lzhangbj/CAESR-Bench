"""D3.4 (separate-package variant) for the agent-in-Pod harness.

Development: as D3.3/D3.5 in :mod:`tasks.d3` (Blender 4.5.3, cp310 vendor wheels incl. fcl,
``/public`` with ``tasks/overrides/D3.4/``, no launcher). Submit-time validation is the old
static check: the package's ``public/interface/blender_submission.py::inspect_package``, which
for D3.4 is ``inspect_package_separate`` with the submission policy; the ``.blend`` is never
opened on the host.

Evaluation (one case), rule: a Pod that opens the agent's ``.blend`` holds no references and
nothing computed in it is trusted.

0. Host: bounded copy of the submission, validation (rejected -> ``invalid_submission``).
1. ``capture`` (old ``capture_native``), fresh offline Pod without private data. The configs
   are the old adapter's own plan (``D3ArtifactAdapter.post_submit_stages`` ->
   ``plan_d34_separate_stages``), rendered on the host exactly as the old resolver did. The
   packaged capture refuses a separate job without the trusted context, and the legacy job
   form would switch to the contract's 256 MiB package cap instead of the policy's 512 MiB,
   so the context is delivered as before. The sidecar the Pod writes is copied out and ignored.
2. Host :func:`check_capture_binding` (authoritative replacement of the sidecar):
   ``inspect_package_separate`` on the validated host copy with the context's pinned bytes
   (packaged runtime source, isolated interpreter), then the ``capture.json`` fields of
   ``d3_capture_job.write_capture_sidecar``. A failure ends the case as the old judge's
   ``verify_capture_sidecar`` failure did: the judge stage failed, so no score
   (``ok: false``, error ``capture_binding_failed``).
3. ``judge``: fresh offline Pod with the references, no agent code and no ``.blend``; config
   without ``separate_capture`` (the judge then skips only the sidecar; package-hash match and
   the 256 MiB parse cap stay in ``d3_numeric.py``).
4. Host: report decoded with the old consumer (``harbor.tasks.d3.source_case_report``).

Judge time limit: :data:`JUDGE_SECONDS` = 5400 s by default (for D3.4 and
D3.5; the frozen package and older commits had 1800 s). Per-cell override (introduced for the cell
D3.4 x glm-5.3-flash, whose judge stage twice ran into the old 1800 s limit): the controller environment of the evaluation process may hold ``WB_C1_JUDGE_SECONDS``.
Absent or empty (whitespace only) -> the default, and ``run.json`` has no ``judge_seconds_override``.
Otherwise it must be a decimal integer ``n`` with ``5400 < n <= 7200`` (:data:`JUDGE_SECONDS_MAX`), or
:meth:`D34Evaluation.evaluate` raises ``ValueError`` before anything is written or started. Only the judge
stage's ``seconds`` changes (capture 1200 s and all resources unchanged), and ``run.json`` records
``judge_seconds_override: {'default': 5400, 'used': n, 'source': 'WB_C1_JUDGE_SECONDS'}``. The variable is
read only here (and, for D3.5, in ``tasks/d3.py``) and is never passed into a Pod; it is set only by
``c1_official --judge-seconds`` (see that module).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks.d3 import (CACHE, GIB, MIB, OUT_ROOT, OVERRIDES, REC, REPORT, RESULTS,
                                          RUNTIME_NOTE, RUNTIME_SRC, WARMUP_CMD, D3Row, accepted_files_of,
                                          blender_materials, canonical, inspect_submission, judge_seconds_from_env,
                                          override_files)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed   # CUDA seed

TASK = 'D3.4'
ROW = D3Row(CACHE / 'd34-exitrace-r15-prepare-v1/published/package/public',
            REC / 'prepared/D3/D3.4-r1/development-runtime',      # only the runtime from r1
            CACHE / 'd34-exitrace-r15-prepare-v1/published', 512 * MIB)
SUBMISSION = '/stage/submission'
CONFIG_DIR = '/stage/runtime'
CAPTURE_IN = '/stage/capture'                       # judge: host-validated capture stage outputs
CAPTURE_OUT = 'capture_native'                      # /work/results moved to /work/out/capture_native
JUDGE_CAPTURE = f'{CAPTURE_IN}/{CAPTURE_OUT}/capture'
ADAPTER_FILES = {'capture': ('d3_capture.py', 'requirements.json'),
                 'judge': ('d3_capture.py', 'd3_numeric.py', 'requirements.json')}
BINDING_SCHEMA = 'agentpod-d34-capture-binding-v1'
ACCEPTANCE_SCHEMA = 'agentpod-d34-acceptance-v1'
# Judge stage time limit (formerly 1800) and its per-cell override (module text).
JUDGE_SECONDS = 5400
JUDGE_SECONDS_MAX = 7200
JUDGE_SECONDS_ENV = 'WB_C1_JUDGE_SECONDS'
CAPTURE_JSON_MAX = 4 * MIB                          # d3_capture_job.write_capture_sidecar bound


def judge_seconds_override() -> int | None:
    """``WB_C1_JUDGE_SECONDS`` of this process: None when absent or empty/whitespace, else the integer
    ``n`` with ``JUDGE_SECONDS < n <= JUDGE_SECONDS_MAX`` (ValueError for anything else)."""
    return judge_seconds_from_env(JUDGE_SECONDS, JUDGE_SECONDS_MAX, JUDGE_SECONDS_ENV)


def _jeq(a, b) -> bool:
    """Exact JSON equality (distinguishes bool/int/float, like ``d3_submission_policy._exact``)."""
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def _stage_dir(host_dir: Path, name: str, files: dict) -> Path:
    d = Path(host_dir) / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for n, v in files.items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(v, (bytes, bytearray)):
            (d / n).write_bytes(v)
        else:
            shutil.copyfile(v, d / n)
    return d


# --------------------------------------------------------------------------- validation
def validate_d34(public_dir: Path, path) -> tuple[bool, str]:
    """The old D3.4 submit-time check (``d3_adapter.py:243-266``, separate policy variant)."""
    result = inspect_submission(Path(public_dir).resolve(), Path(path).resolve())
    if not result['valid']:
        return False, str(result['reason'])
    files = result['receipt']['files']
    return True, f'package accepted: {len(files)} files ({", ".join(sorted(files))})'


# --------------------------------------------------------------------------- old plan on the host
def same_package_root(frozen, package: Path) -> bool:
    """``static_config.package_root`` (an absolute path written where the package was prepared) names
    ``package``: their last three components (``<preparation>/published/package``) are equal. The
    comparison does not depend on where the installation lives."""
    frozen, package = Path(str(frozen)), Path(os.path.abspath(package))
    return frozen.is_absolute() and '..' not in frozen.parts and frozen.parts[-3:] == package.parts[-3:]


def installation(row: D3Row = ROW):
    """``(binding, profile, adapter)`` of the published installation, as the old provider built
    them (``d3_publication.validate_static`` + ``c1_native.d3_paths``)."""
    from caesrbench.harbor.c1_native import d3_paths
    from caesrbench.harbor.schema import TaskBinding, TaskProfile
    from caesrbench.harbor.tasks.d3_adapter import D3ArtifactAdapter
    from caesrbench.harbor.tasks.d3_artifact import PreparedD3
    static = json.loads((row.eval_published / 'verified.json').read_text())['static_config']
    if not same_package_root(static['package_root'], row.package):
        raise ValueError('D3.4 static config names another package root')
    binding, profile = TaskBinding.from_dict(static['binding']), TaskProfile.from_dict(static['profile'])
    binding.validate_identity(profile)
    if binding.task_id != TASK:
        raise ValueError('D3.4 installation required')
    adapter = D3ArtifactAdapter(PreparedD3(row.package, binding, profile), guest_paths=d3_paths(TASK))
    return binding, profile, adapter


def acceptance_for(binding, profile, accepted_files: list) -> dict:
    """The acceptance mapping the old plan consumes: identity plus the accepted file list (the
    in-Pod check reads only ``task_id``, ``profile_sha256``, ``binding_sha256`` and ``files``)."""
    return {'schema_version': ACCEPTANCE_SCHEMA, 'task_id': TASK, 'profile_sha256': profile.sha256,
            'binding_sha256': binding.sha256, 'files': list(accepted_files)}


def old_plan(accepted_files: list, row: D3Row = ROW) -> dict:
    """The old adapter's two stage invocations with every config rendered as the shared
    resolver wrote it (``canonical_bytes(...) + newline``). Returns ``{'acceptance', 'binding',
    'profile', 'stages': {stage: {'argv', 'configs': {guest path: bytes}, 'static':
    [(package path, guest path, sha256)], 'template': judge template}}}``."""
    from caesrbench.harbor.artifact_data import _template
    binding, profile, adapter = installation(row)
    acceptance = acceptance_for(binding, profile, accepted_files)
    plans = adapter.post_submit_stages(binding, acceptance)
    shas = {f.path: f.sha256 for f in (*binding.public_files, *binding.private_files, *binding.runtime_files)}
    receipts = {('accepted', None): acceptance}
    out = {'acceptance': acceptance, 'binding': binding, 'profile': profile, 'stages': {}}
    for pl in plans:
        data = pl.data_plan
        inputs = {i.name: SimpleNamespace(guest_path=i.guest_path) for i in data.inputs}
        configs, templates = {}, {}
        for c in data.configs:
            templates[c.guest_path] = c.template
            if pl.stage_id == 'judge':
                continue            # the judge config is rendered without ``separate_capture`` below
            configs[c.guest_path] = canonical(_template(c.template, inputs=inputs, receipts=receipts))
        rec = {'argv': list(pl.argv), 'configs': configs,
               'static': [(i.path, i.guest_path, shas[i.path]) for i in data.inputs if i.source == 'static'],
               'dynamic': [(i.name, i.source, i.path, i.guest_path) for i in data.inputs if i.source != 'static']}
        if pl.stage_id == 'judge':
            judge_path = f'{CONFIG_DIR}/judge.json'
            template = dict(templates[judge_path])
            if 'separate_capture' not in template:
                raise ValueError('old D3.4 judge template has no separate_capture key')
            template.pop('separate_capture')
            rec['configs'] = {judge_path: canonical(_template(template, inputs=inputs, receipts=receipts))}
        out['stages'][pl.stage_id] = rec
    return out


def trusted_pins(cap_configs: dict, row: D3Row = ROW) -> dict:
    """The bytes the old context pinned: trusted source and profile (as delivered to the capture
    Pod) and the package's policy, contract and schedule files."""
    base = f'{CONFIG_DIR}/capture_native.json.separate.'
    public = row.package / 'public'
    return {'trusted_source': cap_configs[base + 'trusted_source.json'],
            'profile': cap_configs[base + 'profile.json'],
            'policy': (public / 'submission_policy.json').read_bytes(),
            'contract': (public / 'scene_contract.json').read_bytes(),
            'schedule': (public / 'evaluation_schedule.json').read_bytes()}


# --------------------------------------------------------------------------- host capture binding
_INSPECT = r'''import json,sys
sys.path.insert(0,sys.argv[1])
from caesrbench.harbor.d3_submission_policy import TrustedSource
from caesrbench.harbor.schema import TaskProfile
from caesrbench.domains.construction_artifact import inspect_package_separate
p={k:open(v,'rb').read() for k,v in json.loads(sys.argv[3]).items()}
try:
 native,_,binding=inspect_package_separate(sys.argv[2],trusted=TrustedSource(**json.loads(p['trusted_source'])),
  profile=TaskProfile.from_dict(json.loads(p['profile'])),policy_bytes=p['policy'],contract_bytes=p['contract'],
  schedule_bytes=p['schedule'])
except Exception as e:
 print(json.dumps(dict(ok=False,reason=type(e).__name__+': '+str(e))))
else:
 print(json.dumps(dict(ok=True,native=native,binding=binding)))
'''


def inspect_separate(submission: Path, pins: dict, runtime_src: Path, work_dir: Path) -> dict:
    """``inspect_package_separate`` of the packaged runtime source in an isolated interpreter
    (stdlib only, empty environment, 120 s), on the host copy; reads hashes only."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for k, v in pins.items():
        (work_dir / f'pin-{k}.json').write_bytes(v)
        files[k] = str((work_dir / f'pin-{k}.json').resolve())
    proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', _INSPECT, str(Path(runtime_src).resolve()),
                           str(Path(submission).resolve()), json.dumps(files)],
                          text=True, capture_output=True, env={}, cwd=work_dir, timeout=120)
    if proc.returncode:
        raise RuntimeError('D3.4 host inspection failure: ' + proc.stderr[-2000:])
    return json.loads(proc.stdout)


def check_capture_binding(submission_copy, capture_dir, *, pins: dict, accepted_files: list,
                          runtime_src: Path | None = None, work_dir: Path | None = None) -> dict:
    """Authoritative host replacement of the capture sidecar. ``capture_dir``: the copied-out
    capture directory holding ``capture.json``. Returns ``{'passed': bool, 'problems': [...],
    ...}``; never raises for a candidate-side mismatch."""
    runtime_src = Path(runtime_src or ROW.package / 'release/source/src')
    work_dir = Path(work_dir or Path(capture_dir).parent / '.binding-pins')
    problems: list = []
    res = {'schema': BINDING_SCHEMA, 'task_id': TASK, 'passed': False, 'problems': problems}
    insp = inspect_separate(Path(submission_copy), pins, runtime_src, work_dir)
    if not insp['ok']:
        problems.append('host inspect_package_separate rejected the submission: ' + insp['reason'])
        return res
    native, binding = insp['native'], insp['binding']
    res.update(native_receipt=native, submission_binding=binding)
    files = {r['path']: r['sha256'] for r in accepted_files}
    if len(files) != len(accepted_files) or files != {k: v['sha256'] for k, v in native['files'].items()}:
        problems.append('host inspection differs from the accepted file list')
    contract = json.loads(pins['contract'])
    p = Path(capture_dir) / 'capture.json'
    if p.is_symlink() or not p.is_file() or p.stat().st_size > CAPTURE_JSON_MAX:
        problems.append('capture.json missing, linked or larger than 4 MiB')
        return res
    try:
        capture = json.loads(p.read_bytes(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except ValueError as exc:
        problems.append(f'capture.json is not strict JSON: {exc}')
        return res
    if not isinstance(capture, dict):
        problems.append('capture.json is not an object')
        return res
    from caesrbench.agentpod.evaluate_common import sha256_file
    res['capture_json_sha256'] = sha256_file(p)
    required = dict(version='d3-native-samples-v2', task_id=TASK, package=native,
                    contract_sha256=binding['science_contract_sha256'],
                    evaluation_schedule_sha256=binding['evaluation_schedule_sha256'],
                    render_policy=contract['render'], blender='4.5.3 LTS', benchmark_eligible=False)
    for k, v in required.items():
        if not _jeq(capture.get(k), v):
            problems.append(f'capture.json {k} differs from the host value')
    res['checked_fields'] = sorted(required)
    res['passed'] = not problems
    return res


# --------------------------------------------------------------------------- evaluation
def _dir_files(material: Material) -> dict:
    """``{container path: host file}`` of a material's dir/tree sources."""
    out = {}
    for s in material.sources:
        if s.kind not in ('dir', 'tree'):
            continue
        base = material.target + (f'/{s.into}' if s.into else '')
        for p in Path(s.path).rglob('*'):
            if p.is_file() and not p.is_symlink():
                out[f'{base}/{p.relative_to(s.path).as_posix()}'] = p
    return out


def check_static_coverage(materials: list, static: list) -> list:
    """Every static input of the old plan is delivered at its old guest path with its bound
    sha256. Returns problems (empty: fine)."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    have = {}
    for m in materials:
        have.update(_dir_files(m))
    bad = []
    for rel, guest, sha in static:
        host = have.get(guest)
        if host is None:
            bad.append(f'{guest} ({rel}) not delivered')
        elif sha256_file(host) != sha:
            bad.append(f'{guest} ({rel}) sha256 differs from the binding')
    return bad


@dataclass
class D34Evaluation:
    """``capture`` -> host :func:`check_capture_binding` -> ``judge``. ``capture_gpu``: GPUs of
    the capture Pod (0: CPU Cycles as the contract requires; 1 adds the package's capture GPU
    warmup as the stage warmup)."""
    row: D3Row = ROW
    capture_gpu: int = 0

    def stages(self, submission: Path, host_dir: Path, accepted_files: list | None = None,
               plan: dict | None = None, capture_outputs: Path | None = None) -> list:
        """``[capture, judge]`` from host directories (no cluster). The two run in separate
        ``run_stages`` calls with the host capture-binding check between them, so the judge
        gets the host-validated capture outputs (``capture_outputs``, default
        ``<host_dir>/../outputs/capture``, where ``run_stages`` puts them) as a material."""
        from caesrbench.agentpod.evaluate_common import Stage, sha256_file
        row, pkg = self.row, self.row.package
        host_dir, submission = Path(host_dir), Path(submission)
        if accepted_files is None:
            accepted_files = accepted_files_of({p.relative_to(submission).as_posix(): sha256_file(p)
                                                for p in sorted(submission.rglob('*')) if p.is_file()})
        plan = plan or old_plan(accepted_files, row)
        cap_plan, judge_plan = plan['stages']['capture_native'], plan['stages']['judge']
        if [d[3] for d in cap_plan['dynamic']] != [SUBMISSION]:
            raise ValueError('old capture plan has unexpected dynamic inputs')
        sub_bytes = sum(p.stat().st_size for p in submission.rglob('*') if p.is_file())
        static = [m for m in rl.blender_static_mounts(TASK, pkg / 'public', row.eval_runtime, verify=True)
                  if m.target != '/public']
        rl.prepare_host_files(TASK, row.eval_runtime, host_dir / 'rt', launcher=None)
        libs = rl.blender_host_mounts(host_dir / 'rt', launcher=False)
        vendor = [m for m in static if m.target == '/opt/vendor']
        public = Material.dir(pkg / 'public', '/inputs/public/public')
        release_src = Material('/inputs/runtime/release', (rl.Source('dir', pkg / 'release/source', 'source'),))
        env = {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}

        # -- capture: no private data, no references; context delivered as the old plan pinned it
        cap_adapter = Material.dir(_stage_dir(host_dir, 'capture-adapter', {
            n: pkg / 'adapter' / n for n in ADAPTER_FILES['capture']}), '/inputs/runtime/adapter')
        cfg_files = {}
        for guest, data in cap_plan['configs'].items():
            if not guest.startswith(CONFIG_DIR + '/') or '/' in guest[len(CONFIG_DIR) + 1:]:
                raise ValueError(f'unexpected old config path {guest}')
            cfg_files[guest[len(CONFIG_DIR) + 1:]] = data
        cap_cfg = Material.dir(_stage_dir(host_dir, 'capture-config', cfg_files), CONFIG_DIR)
        cap_static = [public, release_src, cap_adapter]
        bad = check_static_coverage(cap_static, cap_plan['static'])
        if bad:
            raise ValueError('capture static inputs: ' + '; '.join(bad[:5]))
        capture_materials = [*[Material.from_mount(m) for m in (*static, *libs)], *cap_static, cap_cfg,
                             # tree keeps the 0444 modes of the host copy (V2 context requires them)
                             Material.dir(submission, SUBMISSION, kind='tree')]
        blender = ' '.join(cap_plan['argv'])
        capture_cmd = ('mkdir -p /work/cuda-cache && ' + blender + '; rc=$?; '
                       f'if [ -d {RESULTS} ]; then mv {RESULTS} {OUT_ROOT}/{CAPTURE_OUT}; fi; exit $rc')
        cap_size = f'{math.ceil((6 * GIB + 1.15 * sub_bytes) / GIB)}Gi'
        warm = {}
        if self.capture_gpu:
            capture_materials += seed_materials()
            warm = dict(warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
                        warmup_files={'warmup_blender.py': row.eval_runtime / 'stages/capture_native/warmup_blender.py'},
                        warmup_timeout_sec=1200)
        capture = Stage(
            name='capture', argv=['sh', '-c', capture_cmd], materials=capture_materials,
            resources=Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi',
                                gpu=int(self.capture_gpu), memory_mounts={'/dev/shm': 1024},
                                container_env=dict(rl.BLENDER_CONTAINER_ENV), materials_size=cap_size),
            seconds=1200, outputs=[f'{CAPTURE_OUT}/'], output_root=OUT_ROOT, env=env, cwd='/work',
            output_suffixes=('.json', '.npz', '.png'), output_max_bytes=4 * GIB, materials_size=cap_size, **warm)

        # -- judge: references, numeric only; no context, no sidecar
        judge_adapter = Material.dir(_stage_dir(host_dir, 'judge-adapter', {
            n: pkg / 'adapter' / n for n in ADAPTER_FILES['judge']}), '/inputs/runtime/adapter')
        judge_cfg = Material.dir(_stage_dir(host_dir, 'judge-config', {
            g[len(CONFIG_DIR) + 1:]: b for g, b in judge_plan['configs'].items()}), CONFIG_DIR)
        private_meta = _stage_dir(host_dir, 'private-release', {
            n: pkg / 'release' / n for n in ('inventory.json', 'reference-binding.json', 'task-selection.json')})
        private = Material('/inputs/private/release', (rl.Source('dir', private_meta),
                                                       rl.Source('dir', pkg / 'release/cases', 'cases')))
        judge_static = [public, release_src, private, judge_adapter]
        bad = check_static_coverage(judge_static, judge_plan['static'])
        if bad:
            raise ValueError('judge static inputs: ' + '; '.join(bad[:5]))
        argv = list(judge_plan['argv'])
        i = argv.index('--capture')
        argv[i + 1] = JUDGE_CAPTURE
        capture_outputs = Path(capture_outputs or host_dir.parent / 'outputs' / 'capture')
        judge_seconds = judge_seconds_override() or JUDGE_SECONDS
        judge = Stage(
            name='judge', argv=argv, materials=[*[Material.from_mount(m) for m in vendor], *judge_static, judge_cfg,
                                                Material.dir(capture_outputs, CAPTURE_IN)],
            resources=Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=0,
                                memory_mounts={'/dev/shm': 1024}, materials_size='8Gi'),
            seconds=judge_seconds, outputs=[REPORT], output_root=RESULTS,
            env=env, cwd='/work', output_suffixes=('.json',), output_max_bytes=16 * MIB, materials_size='8Gi')
        return [capture, judge]

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.evaluate_common import (_utc, _write, copy_tree_bounded, load_report,
                                                         run_stages, sha256_file)
        from caesrbench.harbor.tasks.d3 import source_case_report
        from caesrbench.agentpod.tasks import c1_outcomes as co
        row = self.row
        decided = None
        if cases not in (None, [], [TASK]):
            raise ValueError(f'{TASK} has one case ({TASK})')
        judge_override = judge_seconds_override()      # ValueError here: nothing written, nothing started
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': TASK, 'case': TASK, 'start_utc': _utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'status': None, 'capture_gpu': int(self.capture_gpu),
                          'published': str(row.eval_published), 'capture_variant': 'trusted-context',
                          'judge_variant': 'no-separate_capture', 'capture_binding': None}
        if judge_override is not None:
            overview['judge_seconds_override'] = {'default': JUDGE_SECONDS, 'used': judge_override,
                                                  'source': JUDGE_SECONDS_ENV}

        def finish(raw: dict, status: str, cleanup) -> None:
            case = source_case_report(TASK, raw, stage_status=status, cleanup_confirmed=cleanup, evidence=[]).data
            _write(run_dir / 'case_report.json', case)
            overview.update(status=case['status'], score=case['scores']['c1_score']['value'], ok=True)
            if case['status'] == 'incomplete':          # run.json status stays evaluated
                overview['score_status'] = 'incomplete'

        try:
            copy = run_dir / 'inputs/submission'
            files = copy_tree_bounded(Path(submission_dir), copy, row.submission_max)
            check = inspect_submission(row.package.resolve() / 'public', copy.resolve())
            accepted = accepted_files_of(files)
            _write(run_dir / 'inputs.json', {
                'submission_source': str(Path(submission_dir).resolve()), 'submission_sha256': files,
                'validation': check, 'accepted_files': accepted, 'published': str(row.eval_published),
                'adapter_sha256': {n: sha256_file(row.package / 'adapter' / n) for n in ADAPTER_FILES['judge']}})
            if not check['valid']:
                decided = co.validation_rejected(check['reason'])
                overview['reason'] = str(check['reason'])
                finish({'status': 'invalid_submission', 'reason': str(check['reason'])}, 'invalid_submission', True)
            else:
                if check['receipt']['files'] != files:
                    raise RuntimeError('validator receipt differs from the host copy hashes')
                plan = old_plan(accepted, row)
                cap_cfg = plan['stages']['capture_native']['configs']
                _write(run_dir / 'plan.json', {
                    'acceptance': plan['acceptance'],
                    'capture_argv': plan['stages']['capture_native']['argv'],
                    'judge_argv_old': plan['stages']['judge']['argv'],
                    'config_sha256': {g: __import__('hashlib').sha256(b).hexdigest()
                                      for st in plan['stages'].values() for g, b in st['configs'].items()}})
                stages = self.stages(copy, run_dir / 'host', accepted, plan=plan)
                pins = trusted_pins(cap_cfg, row)
                res = await run_stages(stages[:1], run_dir, order_id=order_id, kube=kube)
                overview['stages'] = {'capture': res}
                cleanup = res['cleanup_all_gone']
                st = dict(res['stages'])
                cap = st.get('capture') or {}
                from caesrbench.agentpod.tasks.c1_outcomes import terminal, untrusted_output_rejected
                rejected = None if res['ok'] else untrusted_output_rejected(res, 'capture')   # capture: untrusted
                if not res['ok'] and cap.get('reason') in ('command_failed', 'time_limit'):
                    # Old harness: candidate_failed capture -> invalid_submission, judge not run.
                    decided = co.stage_command_failed('capture', cap)
                    overview['reason'] = f'capture {cap["reason"]} (exit {cap["run"]["exit_code"]})'
                    finish({'status': 'invalid_submission', 'reason': overview['reason']}, 'invalid_submission', cleanup)
                elif rejected:
                    decided = co.output_rejected('capture', rejected)
                    overview['controller_terminal'] = terminal('capture', rejected)
                    overview['reason'] = rejected
                    finish({'status': 'invalid_submission', 'reason': rejected,
                            'controller_terminal': overview['controller_terminal']}, 'invalid_submission', cleanup)
                    overview['ok'] = bool(cleanup)
                elif not res['ok']:
                    raise RuntimeError(f'capture stage failed: {res.get("error")}')
                else:
                    cap_dir = Path(res['outputs']['capture']) / CAPTURE_OUT / 'capture'
                    binding = check_capture_binding(copy, cap_dir, pins=pins, accepted_files=accepted,
                                                    work_dir=run_dir / 'host' / 'binding-pins')
                    sidecar = Path(res['outputs']['capture']) / CAPTURE_OUT / 'capture.submission-binding.json'
                    binding['pod_sidecar'] = {'present': sidecar.is_file(), 'used': False,
                                              'sha256': sha256_file(sidecar) if sidecar.is_file() else None}
                    _write(run_dir / 'capture_binding.json', binding)
                    overview['capture_binding'] = {'passed': binding['passed'], 'problems': binding['problems']}
                    if not binding['passed']:
                        # Old judge: verify_capture_sidecar raised -> judge failed -> no score.
                        overview['error'] = 'capture_binding_failed: ' + '; '.join(binding['problems'])[:1500]
                    else:
                        jres = await run_stages(stages[1:], run_dir / 'judge-run', order_id=order_id, kube=kube)
                        overview['stages']['judge'] = jres
                        cleanup = cleanup and jres['cleanup_all_gone']
                        st.update(jres['stages'])
                        if not jres['ok']:
                            raise RuntimeError(f'judge stage failed: {jres.get("error")}')
                        report_path = Path(jres['outputs']['judge']) / REPORT
                        raw = load_report(report_path)
                        shutil.copyfile(report_path, run_dir / 'report.json')
                        overview['report_sha256'] = sha256_file(run_dir / 'report.json')
                        if raw.get('status') == 'invalid_submission':
                            status = 'invalid_submission'
                        elif raw.get('evaluation_status') == 'incomplete':
                            status = 'incomplete'
                        else:
                            status = 'evaluated'
                        finish(raw, status, cleanup)
                        decided = (co.scorer_declared_invalid('judge', raw) if status == 'invalid_submission'
                                   else co.outcome('evaluated'))
                overview['cleanup_all_gone'] = cleanup
                overview['stage_seconds'] = {k: (v.get('run') or {}).get('seconds') for k, v in st.items()}
                overview['warmup_seconds'] = {k: (v.get('warmup') or {}).get('seconds') for k, v in st.items()}
        except BaseException as exc:  # noqa: BLE001 - recorded; run_stages already cleaned up
            overview['ok'] = False
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        if overview.get('error'):
            overview['ok'] = False
        overview.update(co.final_outcome(overview, decided))
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'run.json', overview)
        return overview


# --------------------------------------------------------------------------- spec
def d34() -> TaskSpec:
    row = ROW
    resources = Resources(cpu='8', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size='9216Mi')

    def prepare_materials(host_dir: Path) -> list:
        from caesrbench.agentpod.tasks.d3 import _mib
        res = json.loads((row.public / 'budget.json').read_text())['stages']['development']['resources']
        if (int(res['cpu_limit']) != int(resources.cpu) or res['memory_limit_mib'] != _mib(resources.memory)
                or res['gpu_count'] != resources.gpu or res['workspace_mib'] != _mib(resources.workspace)):
            raise ValueError(f'{TASK} budget.json development resources differ from the spec')
        rl.prepare_host_files(TASK, row.dev_runtime, host_dir, launcher=None)   # libSM/libICE only
        return [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=False)]

    return TaskSpec(
        task_id=TASK,
        materials=blender_materials(TASK, row.public, row.dev_runtime, override_files(TASK)) + seed_materials(),
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / TASK / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': row.dev_runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=lambda path: validate_d34(row.public, path),
        evaluation=D34Evaluation(row),
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes='Unit-tested; see the module docstring.',
    )


TASKS_SEPARATE = {TASK: d34}
