"""D3 task family: D3.3 and D3.5.

Development: the Blender 4.5.3 runtime of a published C1 development runtime, vendor wheels
(cp310, including ``python_fcl``) and ``/public`` with the agent-in-Pod overrides of
``tasks/overrides/<task>/``; no launcher. Submit-time validation is the old static check
(``D3ArtifactAdapter.validate_submission``): the package's own
``public/interface/blender_submission.py::inspect_package`` in an isolated host interpreter;
the ``.blend`` is never opened on the host.

Evaluation: the old two stages, each in a fresh offline Pod (``run_stages``):

* ``capture`` (old ``capture_native``): Blender opens the validated submission with scripts
  disabled and writes the capture; no private data, no references. Guest paths as the old
  gVisor guest (``/stage/submission``, ``/stage/runtime/capture_native.json``,
  ``/inputs/{public,runtime}/...``). The capture output directory is moved to
  ``/work/out/capture_native`` after Blender exits (the old worker requires that its output
  directory does not exist yet, and its job file lands next to it).
* ``judge``: ``d3_numeric.py`` with the references; it opens no ``.blend`` and runs no agent
  code. The capture is mounted at ``/stage/capture/capture_native`` through ``Stage.inputs``.

The report is decoded on the host with the old consumer (``harbor.tasks.d3.source_case_report``).
Configs are generated on the host as the old adapter's data plan resolved them (canonical JSON
plus newline); ``accepted_files`` is the file list of the validated host copy.

Judge stage time limit: :data:`JUDGE_SECONDS` per task. D3.3 keeps the frozen 1800 s; D3.5 has 5400 s
by default (D3.4 likewise in ``tasks/d3_separate.py``). For D3.5 only, the
controller environment of the evaluation process may raise it for one cell with ``WB_C1_JUDGE_SECONDS``
(set only by ``c1_official --judge-seconds``): absent or empty -> the default; otherwise a decimal integer
``n`` with ``5400 < n <= 7200`` (:data:`JUDGE_SECONDS_MAX`), or :meth:`D3NativeEvaluation.evaluate` raises
``ValueError`` before anything is written or started, and ``run.json`` records ``judge_seconds_override:
{'default': 5400, 'used': n, 'source': 'WB_C1_JUDGE_SECONDS'}``. Only the judge stage's ``seconds`` changes;
the variable is never passed into a Pod. D3.3 ignores the variable. An evaluation at the default writes
no ``judge_seconds_override``.

Later entries: D3.4 (same stages plus a host-side package re-check) and D3.1/D3.2 (three
stages) fit as further :class:`D3Row` values with their own stage builders.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed

REPO = Path(__file__).resolve().parents[4]
from caesrbench.agentpod.tasks.c1_paths import CACHE    # fixed workspace path, not this code's location
REC = site_config.PUBLICATION_RECOVERY
OVERRIDES = Path(__file__).resolve().parent / 'overrides'
MIB, GIB = 1 << 20, 1 << 30

RUNTIME_NOTE = ('Blender 4.5.3 is at /opt/blender/blender, /usr/bin/python3 (3.10) has its packages in '
                '/opt/vendor and the public tools are under /public/interface; all are preinstalled and '
                'read-only. One H100 GPU is available.')
WARMUP_CMD = ('mkdir -p /work/cuda-cache && /opt/blender/blender --background --factory-startup '
              '--disable-autoexec --python-exit-code 2 --python /work/.wb-warmup/warmup_blender.py')

# Old guest paths (c1_native.d3_paths, artifact.static_mounts, d3_adapter.post_submit_stages).
SUBMISSION = '/stage/submission'
CAPTURE_CONFIG = '/stage/runtime/capture_native.json'
JUDGE_CONFIG = '/stage/runtime/judge.json'
CAPTURE_DIR = '/stage/capture/capture_native'
RESULTS = '/work/results'
RUNTIME_SRC = '/inputs/runtime/release/source/src'
OUT_ROOT = '/work/out'
REPORT = 'results/report.json'

# Judge stage time limit per task (module text) and the per-cell override.
JUDGE_SECONDS = {'D3.3': 1800, 'D3.5': 5400}
JUDGE_SECONDS_MAX = 7200
JUDGE_SECONDS_ENV = 'WB_C1_JUDGE_SECONDS'
JUDGE_OVERRIDE_TASKS = ('D3.5',)       # tasks of this module whose judge limit the variable may raise


def judge_seconds_from_env(default: int, maximum: int = JUDGE_SECONDS_MAX, env: str = JUDGE_SECONDS_ENV) -> int | None:
    """``env`` of this process: None when absent or empty/whitespace, else the integer ``n`` with
    ``default < n <= maximum`` (ValueError for anything else)."""
    raw = os.environ.get(env)
    if raw is None or not raw.strip():
        return None
    text = raw.strip()
    if not re.fullmatch(r'[0-9]+', text):
        raise ValueError(f'{env}={raw!r} is not a decimal integer')
    n = int(text)
    if not default < n <= maximum:
        raise ValueError(f'{env}={n} is outside {default} < n <= {maximum}')
    return n


@dataclass(frozen=True)
class D3Row:
    """Per-task sources (D3 task table)."""
    public: Path              # development /public (original files; overrides added on top)
    dev_runtime: Path         # development runtime (runtime_manifest.json + assets/ + stages/)
    eval_published: Path      # evaluation package: package/{public,release,adapter}, runtime/
    submission_max: int       # submission byte limit

    @property
    def package(self) -> Path:
        return self.eval_published / 'package'

    @property
    def eval_runtime(self) -> Path:
        return self.eval_published / 'runtime'


ROWS = {
    'D3.3': D3Row(CACHE / 'd33-exitrace-r17-prepare-v1/published/package/public',
                  REC / 'prepared/D3/D3.3-r1/development-runtime',
                  CACHE / 'd33-exitrace-r17-prepare-v1/published', 512 * MIB),
    'D3.5': D3Row(CACHE / 'd35-exitrace-r17-prepare-v1/published/package/public',
                  CACHE / 'd35-exitrace-r17-prepare-v1/published/runtime',
                  CACHE / 'd35-exitrace-r17-post-prepare-v1/published', 4 * GIB),
}


def override_files(task_id: str) -> dict:
    """``{relative path: file}`` for every file under ``tasks/overrides/<task_id>/``."""
    root = OVERRIDES / task_id
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*')) if p.is_file()}


def blender_materials(task_id: str, public_dir: Path, runtime_root: Path, overrides: dict | None = None) -> list:
    """Blender 4.5.3 (+ cp311 wheels), cp310 vendor wheels and /public; archives and wheels carry
    their sha256 (the asset file name) as manifest; ``overrides`` go on /public."""
    out = []
    for m in rl.blender_static_mounts(task_id, public_dir, runtime_root):
        files = {str(s.path): Path(s.path).name for s in m.sources if s.kind in ('tar.xz', 'wheel')}
        out.append(Material.from_mount(m, manifest=files or None,
                                       overrides=overrides if m.target == '/public' else None))
    return out


def _mib(qty: str) -> int:
    return int(qty[:-2]) * (1024 if qty.endswith('Gi') else 1)


# --------------------------------------------------------------------------- validation
_VALIDATOR = '''import json,runpy,sys
sys.path.insert(0,sys.argv[1])
validator=runpy.run_path(sys.argv[2])['inspect_package']
try:
 r=validator(sys.argv[3])
except (ValueError,OSError,KeyError,TypeError) as e:
 print(json.dumps(dict(valid=False,reason=str(e))))
else:
 print(json.dumps(dict(valid=True,receipt=r)))
'''


def inspect_submission(public_dir: Path, path) -> dict:
    """The old submit-time check (``d3_adapter.py:243-266``): the package's
    ``interface/blender_submission.py::inspect_package`` under ``python -I -S -B`` with an empty
    environment and a 120 s limit. Returns ``{'valid': bool, 'reason'|'receipt': ...}``; raises
    only for harness faults (validator crash or timeout)."""
    public_dir = Path(public_dir)
    proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', _VALIDATOR, str(public_dir / 'interface'),
                           str(public_dir / 'interface/blender_submission.py'), str(Path(path).absolute())],
                          text=True, capture_output=True, env={}, cwd=public_dir, timeout=120)
    if proc.returncode:
        raise RuntimeError('D3 validator dependency/implementation failure: ' + proc.stderr[-2000:])
    return json.loads(proc.stdout)


def validate_d3(public_dir: Path, path) -> tuple[bool, str]:
    result = inspect_submission(public_dir, path)
    if not result['valid']:
        return False, str(result['reason'])
    files = result['receipt']['files']
    return True, f'package accepted: {len(files)} files ({", ".join(sorted(files))})'


# --------------------------------------------------------------------------- science inputs/configs
def canonical(value) -> bytes:
    """``harbor.schema.canonical_bytes`` + newline: the bytes the old resolver wrote per config."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode() + b'\n'


def science_inputs(task_id: str, package: Path):
    """``(contract, schedule or None, queries)`` exactly as ``D3ArtifactAdapter._science_inputs``."""
    public = package / 'public'
    spec = json.loads((public / 'scene_contract.json').read_text())
    if task_id == 'D3.5':
        code = ('import json,sys; sys.path.insert(0,sys.argv[1]); '
                'from caesrbench.tasks.d3_construction.horse_contract import queries; '
                'print(json.dumps(queries(json.load(open(sys.argv[2]))),allow_nan=False))')
        proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(package / 'release/source/src'),
                               str(public / 'scene_contract.json')],
                              capture_output=True, text=True, env={}, cwd=package, timeout=30, check=True)
        return spec, None, json.loads(proc.stdout)
    from caesrbench.harbor.c1_public import validate_d3_schedule
    receipt = json.loads((package / 'public_binding.json').read_text())
    schedule = validate_d3_schedule(public, spec, component=receipt.get('d31_component_validator'))
    return spec, schedule, schedule['queries']


def stage_configs(task_id: str, package: Path, accepted_files: list) -> dict:
    """``{'capture_native': {...}, 'judge': {...}}`` as the old data plan resolved them
    (``d3_adapter.py:333-372``); ``accepted_files`` = ``[{path, sha256}]`` sorted by path."""
    spec, schedule, queries = science_inputs(task_id, package)
    job = dict(contract=spec, queries=queries, cameras=spec['cameras'], render=True)
    if schedule is not None:
        job['evaluation_schedule'] = schedule
    capture = dict(accepted_files=accepted_files, job=job, submission=SUBMISSION, output=RESULTS)
    judge = dict(accepted_files=accepted_files, samples=1024, contract=spec,
                 task_metrics={} if schedule is None else dict(evaluation_schedule=schedule),
                 visual_review=None, canonical_rig_required=spec['canonical_rig'] is not None,
                 contract_sha256=hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest())
    return {'capture_native': capture, 'judge': judge}


def accepted_files_of(sha_by_rel: dict) -> list:
    return [{'path': p, 'sha256': s} for p, s in sorted(sha_by_rel.items())]


def _stage_dir(host_dir: Path, name: str, files: dict) -> Path:
    """``host_dir/name`` holding ``{file name: bytes or host file}``."""
    d = Path(host_dir) / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for n, v in files.items():
        if isinstance(v, (bytes, bytearray)):
            (d / n).write_bytes(v)
        else:
            shutil.copyfile(v, d / n)
    return d


# --------------------------------------------------------------------------- evaluation
@dataclass
class D3NativeEvaluation:
    """D3.3/D3.5: ``capture`` then ``judge`` (old ``capture_native`` and ``judge``), one fresh
    offline Pod each; report decoded on the host with the old consumer. ``capture_gpu``: GPUs
    of the capture Pod (0: CPU Cycles as the contracts require; 1 adds the package's capture
    GPU warmup as the stage warmup)."""
    task_id: str
    row: D3Row
    capture_gpu: int = 0

    def judge_override(self) -> int | None:
        """The per-cell judge limit from ``WB_C1_JUDGE_SECONDS`` (D3.5 only; None: the default)."""
        if self.task_id not in JUDGE_OVERRIDE_TASKS:
            return None
        return judge_seconds_from_env(JUDGE_SECONDS[self.task_id])

    def judge_seconds(self) -> int:
        return self.judge_override() or JUDGE_SECONDS[self.task_id]

    def stages(self, submission: Path, host_dir: Path, accepted_files: list | None = None) -> list:
        from caesrbench.agentpod.evaluate_common import Stage, sha256_file
        tid, row, pkg = self.task_id, self.row, self.row.package
        host_dir = Path(host_dir)
        submission = Path(submission)
        if accepted_files is None:
            accepted_files = accepted_files_of({p.relative_to(submission).as_posix(): sha256_file(p)
                                                for p in sorted(submission.rglob('*')) if p.is_file()})
        sub_bytes = sum(p.stat().st_size for p in submission.rglob('*') if p.is_file())
        configs = stage_configs(tid, pkg, accepted_files)
        static = [m for m in rl.blender_static_mounts(tid, pkg / 'public', row.eval_runtime, verify=True)
                  if m.target != '/public']
        rl.prepare_host_files(tid, row.eval_runtime, host_dir / 'rt', launcher=None)
        libs = rl.blender_host_mounts(host_dir / 'rt', launcher=False)
        vendor = [m for m in static if m.target == '/opt/vendor']
        public = Material.dir(pkg / 'public', '/inputs/public/public')
        release_src = Material('/inputs/runtime/release', (rl.Source('dir', pkg / 'release/source', 'source'),))
        env = {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}

        # -- capture: no private data, no references
        cap_adapter = _stage_dir(host_dir, 'capture-adapter', {
            'd3_capture.py': pkg / 'adapter/d3_capture.py', 'requirements.json': pkg / 'adapter/requirements.json'})
        cap_cfg = _stage_dir(host_dir, 'capture-config', {'capture_native.json': canonical(configs['capture_native'])})
        capture_materials = [
            *[Material.from_mount(m) for m in (*static, *libs)], public, release_src,
            Material.dir(cap_adapter, '/inputs/runtime/adapter'),
            Material.dir(cap_cfg, '/stage/runtime'),
            Material.dir(submission, SUBMISSION),
        ]
        blender = ['/opt/blender/blender', '--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', '/inputs/runtime/adapter/d3_capture.py', '--',
                   '--runtime', RUNTIME_SRC, '--config', CAPTURE_CONFIG]
        capture_cmd = ('mkdir -p /work/cuda-cache && ' + ' '.join(blender) + '; rc=$?; '
                       f'if [ -d {RESULTS} ]; then mv {RESULTS} {OUT_ROOT}/capture_native; fi; exit $rc')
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
            seconds=1200, outputs=['capture_native/'], output_root=OUT_ROOT, env=env, cwd='/work',
            output_suffixes=('.json', '.npz', '.png'), output_max_bytes=4 * GIB, materials_size=cap_size, **warm)

        # -- judge: references, numeric only
        judge_adapter = _stage_dir(host_dir, 'judge-adapter', {
            n: pkg / 'adapter' / n for n in ('d3_capture.py', 'd3_numeric.py', 'requirements.json')})
        judge_cfg = _stage_dir(host_dir, 'judge-config', {'judge.json': canonical(configs['judge'])})
        private_meta = _stage_dir(host_dir, 'private-release', {
            n: pkg / 'release' / n for n in ('inventory.json', 'reference-binding.json', 'task-selection.json')})
        private = Material('/inputs/private/release', (rl.Source('dir', private_meta),
                                                       rl.Source('dir', pkg / 'release/cases', 'cases')))
        reference = f'/inputs/private/release/cases/{tid}/private/reference_capture'
        judge_materials = [*[Material.from_mount(m) for m in vendor], public, release_src, private,
                           Material.dir(judge_adapter, '/inputs/runtime/adapter'),
                           Material.dir(judge_cfg, '/stage/runtime')]
        judge = Stage(
            name='judge',
            argv=['/usr/bin/python3', '-I', '-B', '/inputs/runtime/adapter/d3_numeric.py', '--runtime', RUNTIME_SRC,
                  '--config', JUDGE_CONFIG, '--capture', CAPTURE_DIR, '--reference', reference,
                  '--output', f'{RESULTS}/{REPORT}'],
            materials=judge_materials,
            resources=Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=0,
                                memory_mounts={'/dev/shm': 1024}, materials_size='8Gi'),
            seconds=self.judge_seconds(), outputs=[REPORT], output_root=RESULTS, inputs={'capture': '/stage/capture'},
            env=env, cwd='/work', output_suffixes=('.json',), output_max_bytes=16 * MIB, materials_size='8Gi')
        return [capture, judge]

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.evaluate_common import (_utc, _write, copy_tree_bounded, load_report,
                                                         run_stages, sha256_file)
        from caesrbench.harbor.tasks.d3 import source_case_report
        from caesrbench.agentpod.tasks import c1_outcomes as co
        tid, row = self.task_id, self.row
        decided = None
        if cases not in (None, [], [tid]):
            raise ValueError(f'{tid} has one case ({tid})')
        judge_override = self.judge_override()         # ValueError here: nothing written, nothing started
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': tid, 'case': tid, 'start_utc': _utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'status': None, 'capture_gpu': int(self.capture_gpu),
                          'published': str(row.eval_published)}
        if judge_override is not None:
            overview['judge_seconds_override'] = {'default': JUDGE_SECONDS[tid], 'used': judge_override,
                                                  'source': JUDGE_SECONDS_ENV}

        def finish(raw: dict, status: str, cleanup) -> None:
            case = source_case_report(tid, raw, stage_status=status, cleanup_confirmed=cleanup, evidence=[]).data
            _write(run_dir / 'case_report.json', case)
            overview.update(status=case['status'], score=case['scores']['c1_score']['value'], ok=True)
            if case['status'] == 'incomplete':          # run.json status stays evaluated
                overview['score_status'] = 'incomplete'

        try:
            copy = run_dir / 'inputs/submission'
            files = copy_tree_bounded(Path(submission_dir), copy, row.submission_max)
            check = inspect_submission(row.package / 'public', copy)
            accepted = accepted_files_of(files)
            _write(run_dir / 'inputs.json', {
                'submission_source': str(Path(submission_dir).resolve()), 'submission_sha256': files,
                'validation': check, 'accepted_files': accepted, 'published': str(row.eval_published),
                'adapter_sha256': {n: sha256_file(row.package / 'adapter' / n)
                                   for n in ('d3_capture.py', 'd3_numeric.py', 'requirements.json')}})
            if not check['valid']:
                decided = co.validation_rejected(check['reason'])
                overview['reason'] = str(check['reason'])
                finish({'status': 'invalid_submission', 'reason': str(check['reason'])}, 'invalid_submission', True)
            else:
                receipt_files = {k: (v['sha256'] if isinstance(v, dict) else v)
                                 for k, v in check['receipt']['files'].items()}
                if receipt_files != files:
                    raise RuntimeError('validator receipt differs from the host copy hashes')
                stages = self.stages(copy, run_dir / 'host', accepted)
                res = await run_stages(stages, run_dir, order_id=order_id, kube=kube)
                overview['stages'] = res
                overview['cleanup_all_gone'] = res['cleanup_all_gone']
                st = res['stages']
                overview['stage_seconds'] = {k: (v.get('run') or {}).get('seconds') for k, v in st.items()}
                overview['warmup_seconds'] = {k: (v.get('warmup') or {}).get('seconds') for k, v in st.items()}
                cap = st.get('capture') or {}
                from caesrbench.agentpod.tasks.c1_outcomes import terminal, untrusted_output_rejected
                rejected = None if res['ok'] else untrusted_output_rejected(res, 'capture')   # capture: untrusted
                if not res['ok'] and cap.get('reason') in ('command_failed', 'time_limit'):
                    # The old harness recorded a failed capture as candidate_failed, which its
                    # consumer turned into invalid_submission (no score); the judge is not run.
                    decided = co.stage_command_failed('capture', cap)
                    overview['reason'] = f'capture {cap["reason"]} (exit {cap["run"]["exit_code"]})'
                    finish({'status': 'invalid_submission', 'reason': overview['reason']}, 'invalid_submission',
                           res['cleanup_all_gone'])
                elif rejected:
                    decided = co.output_rejected('capture', rejected)
                    overview['controller_terminal'] = terminal('capture', rejected)
                    overview['reason'] = rejected
                    finish({'status': 'invalid_submission', 'reason': rejected,
                            'controller_terminal': overview['controller_terminal']}, 'invalid_submission',
                           res['cleanup_all_gone'])
                    overview['ok'] = bool(res['cleanup_all_gone'])
                elif not res['ok']:
                    raise RuntimeError(f'evaluation stages failed: {res.get("error")}')
                else:
                    report_path = Path(res['outputs']['judge']) / REPORT
                    raw = load_report(report_path)
                    shutil.copyfile(report_path, run_dir / 'report.json')
                    overview['report_sha256'] = sha256_file(run_dir / 'report.json')
                    if raw.get('status') == 'invalid_submission':
                        status = 'invalid_submission'
                    elif raw.get('evaluation_status') == 'incomplete':
                        status = 'incomplete'
                    else:
                        status = 'evaluated'
                    finish(raw, status, res['cleanup_all_gone'])
                    decided = (co.scorer_declared_invalid('judge', raw) if status == 'invalid_submission'
                               else co.outcome('evaluated'))
        except BaseException as exc:  # noqa: BLE001 - recorded; run_stages already cleaned up
            overview['ok'] = False
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        overview.update(co.final_outcome(overview, decided))
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'run.json', overview)
        return overview


# --------------------------------------------------------------------------- specs
def d3_task(task_id: str) -> TaskSpec:
    row = ROWS[task_id]
    resources = Resources(cpu='8', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size='9216Mi')

    def prepare_materials(host_dir: Path) -> list:
        res = json.loads((row.public / 'budget.json').read_text())['stages']['development']['resources']
        if (int(res['cpu_limit']) != int(resources.cpu) or res['memory_limit_mib'] != _mib(resources.memory)
                or res['gpu_count'] != resources.gpu or res['workspace_mib'] != _mib(resources.workspace)):
            raise ValueError(f'{task_id} budget.json development resources differ from the spec')
        rl.prepare_host_files(task_id, row.dev_runtime, host_dir, launcher=None)   # libSM/libICE only
        return [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=False)]

    return TaskSpec(
        task_id=task_id,
        materials=blender_materials(task_id, row.public, row.dev_runtime, override_files(task_id)) + seed_materials(),
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': row.dev_runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=lambda path: validate_d3(row.public, path),
        evaluation=D3NativeEvaluation(task_id, row),
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes=NOTES[task_id],
    )


NOTES = {
    'D3.3': 'Spec, validation and stage list unit-tested only; not run on the cluster.',
    'D3.5': ('Development (fake agent, old package accepted) and evaluation of the old accepted '
             'submission verified on the cluster: report byte-identical, 80.0635 (capture_gpu 0 and 1).'),
}

TASKS = {t: (lambda t=t: d3_task(t)) for t in ROWS}



def _lazy(module: str, name: str):
    """Factory living in another C1 family file, imported only when the task is asked for."""
    def factory():
        import importlib
        return getattr(importlib.import_module(f'caesrbench.agentpod.tasks.{module}'), name)()
    return factory


# D3.4: tasks/d3_separate.py; D3.1, D3.2: tasks/d3_component.py.
TASKS.update({'D3.4': _lazy('d3_separate', 'd34'),
              'D3.1': _lazy('d3_component', 'd31'), 'D3.2': _lazy('d3_component', 'd32')})
