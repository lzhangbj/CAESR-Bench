"""D2 task family: D2.1-D2.5 (reference: D2.3; one evaluation class for all five).

Sources: the kept published C1 packages under ``.cache/harbor/<name>/published`` (public case
files, development runtime with its warmup script, post runtime, package runtime with
``judge.py``, private references). Nothing is copied: materials point at them. ``/public`` in
development carries the agent-in-Pod overrides of ``tasks/overrides/<task>/`` (TASK.md,
budget.json, interface notes); evaluation sees the ORIGINAL public directory.
"""
from __future__ import annotations

import json
import shutil
import struct
import time
import traceback
import zlib
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed   # CUDA seed

REPO = Path(__file__).resolve().parents[4]
from caesrbench.agentpod.tasks.c1_paths import CACHE    # fixed workspace path, not this code's location
D23_PUBLISHED = CACHE / 'd23-podharness-r13-prepare-v1/published'
OVERRIDES = Path(__file__).resolve().parent / 'overrides'

RUNTIME_NOTE = ('Blender 4.5.3 in /opt/blender, Python packages and the `caesrbench-reconstruction` tool '
                'are preinstalled and read-only. One H100 GPU is available.')
WARMUP_CMD = ('mkdir -p /work/cuda-cache && /opt/blender/blender --background --factory-startup '
              '--disable-autoexec --python-exit-code 2 --python /work/.wb-warmup/warmup_blender.py')


@dataclass(frozen=True)
class D2Row:
    """Per-task values (task table)."""
    published: Path
    dev_memory: str
    judge_memory: str
    judge_seconds: int
    eval_assets: str          # directory under published/ holding runtime_manifest.json + assets/


ROWS = {
    'D2.1': D2Row(CACHE / 'd21-public-runtime-r8-prepare-v1/published', '32Gi', '32Gi', 1200, 'runtime'),
    'D2.2': D2Row(CACHE / 'd22-mcp-timeout-r7-prepare-v1/published', '32Gi', '32Gi', 1200, 'post-runtime'),
    'D2.3': D2Row(D23_PUBLISHED, '64Gi', '64Gi', 1800, 'post-runtime'),
    'D2.4': D2Row(CACHE / 'd24-exitrace-r11-prepare-v1/published', '64Gi', '64Gi', 1800, 'post-runtime'),
    'D2.5': D2Row(CACHE / 'd25-exitrace-r11-prepare-v1/published', '64Gi', '64Gi', 1800, 'post-runtime'),
}


def override_files(task_id: str) -> dict:
    """``{relative path: file}`` for every file under ``tasks/overrides/<task_id>/``."""
    root = OVERRIDES / task_id
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*')) if p.is_file()}


def blender_materials(task_id: str, public_dir: Path, runtime_root: Path, overrides: dict | None = None) -> list:
    """Blender 4.5.3 (+ wheels), vendor wheels, /public of a published C1 runtime; each archive
    and wheel carries its sha256 (the asset file name) as manifest. ``overrides`` go on /public."""
    out = []
    for m in rl.blender_static_mounts(task_id, public_dir, runtime_root):
        files = {str(s.path): Path(s.path).name for s in m.sources if s.kind in ('tar.xz', 'wheel')}
        out.append(Material.from_mount(m, manifest=files or None,
                                       overrides=overrides if m.target == '/public' else None))
    return out


def _mib(qty: str) -> int:
    return int(qty[:-2]) * (1024 if qty.endswith('Gi') else 1)


def _dev_spec(task_id: str, published: Path, memory: str, *, validate, evaluation, notes: str) -> TaskSpec:
    """Development spec shared by all D2 tasks (8 CPU, 1 H100, 64Gi workspace, Blender runtime)."""
    public = published / 'package/cases' / task_id / 'public'
    runtime = published / 'runtime'
    resources = Resources(cpu='8', memory=memory, workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size='9216Mi')   # runtime volume 8192 MiB + 1024

    def prepare_materials(host_dir: Path) -> list:
        res = json.loads((public / 'budget.json').read_text())['stages']['development']['resources']
        if (int(res['cpu_limit']) != int(resources.cpu) or res['memory_limit_mib'] != _mib(resources.memory)
                or res['gpu_count'] != resources.gpu):
            raise ValueError(f'{task_id} budget.json development resources differ from the spec')
        rl.prepare_host_files(task_id, runtime, host_dir)          # libSM/libICE + caesrbench-reconstruction
        return [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=True)]

    return TaskSpec(
        task_id=task_id,
        materials=blender_materials(task_id, public, runtime, override_files(task_id)) + seed_materials(),
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=validate,
        evaluation=evaluation,
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes=notes,
    )


def validate_d2(task_id: str, published: Path, path) -> tuple[bool, str]:
    """Existing D2 acceptance (as ``tasks_d23.D23Task.validate``) on the host copy of /work/submission."""
    from caesrbench.harbor.tasks.d2 import VALIDATOR_FILES, file_hash
    from caesrbench.runtime import d2_reconstruction_submission as validator
    src = Path(validator.__file__).resolve().parents[1]           # .../src/caesrbench
    bound = Path(published) / 'package/runtime/caesrbench'        # validator bound in the package
    for name in VALIDATOR_FILES:
        rel = Path(name).relative_to('src/caesrbench')
        if file_hash(src / rel) != file_hash(bound / rel):
            raise RuntimeError(f'installed D2 validator differs from the bound source: {rel}')
    try:
        result = validator.inspect_package(Path(path), task_id)
    except (ValueError, OSError, RecursionError) as exc:
        return False, str(exc)
    return True, f'{task_id} package accepted: {len(result["files"])} files'


class SubmissionContentError(ValueError):
    """``prevalidate_d2`` refused the CONTENT the agent submitted (size, JSON, PNG, UTF-8, or the
    D2 acceptance): the candidate's failure (``invalid_submission``), not a harness error."""


def prevalidate_d2(root, task_id: str) -> dict:
    """Host gate on the bounded, link-free host copy before it enters the scoring Pod.

    Every entry is a regular file or directory (no links); executable bits are stripped
    (``0644``: the judge executes nothing from the package); per-file bound
    ``evaluate_d23.FILE_MAX_BYTES``; ``.json`` parses, ``.png`` passes ``check_png``,
    ``.md``/``.txt`` are UTF-8; any other file (e.g. the agent's source files, which the
    acceptance allows) is OPAQUE data: size bound only, listed under ``opaque``. Then the
    existing D2 acceptance (``inspect_package``) must accept the copy.

    Content failures raise :class:`SubmissionContentError`; a link or non-regular entry (which
    the copy-out never produces) raises a plain ``ValueError``."""
    from caesrbench.agentpod import evaluate_d23 as e23
    from caesrbench.runtime import d2_reconstruction_submission as validator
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
        if size > e23.FILE_MAX_BYTES:
            raise SubmissionContentError(f'{rel}: {size} bytes')
        row, suffix = {'bytes': size}, p.suffix.lower()
        try:
            if suffix == '.json':
                json.loads(p.read_bytes())
            elif suffix == '.png':
                row.update(e23.check_png(p))
            elif suffix in ('.md', '.txt'):
                p.read_bytes().decode('utf-8')
            else:
                opaque[rel] = size
        except (ValueError, struct.error, zlib.error) as exc:   # JSON/UTF-8 decode, check_png (truncated data)
            raise SubmissionContentError(f'{rel}: {type(exc).__name__}: {exc}') from exc
        rows[rel] = row
    try:
        result = validator.inspect_package(root, task_id)
    except (ValueError, OSError, RecursionError) as exc:      # as validate_d2: a rejection
        raise SubmissionContentError(f'inspect_package: {exc}') from exc
    return {'files': rows, 'opaque': opaque, 'inspect_package_files': len(result['files'])}


# --------------------------------------------------------------------------- D2.1, D2.2, D2.4, D2.5
class _Decided(Exception):
    """Internal: the outcome is decided before any stage (host content rejection)."""


SUBMISSION_MOUNT = '/stage/submission'
# ``-I``: isolated mode (no script/cwd dir, no PYTHON* env, no user site), so no file of the
# submission can shadow a module; judge.py puts /stage/runtime on sys.path itself and the vendor
# wheels are installed in the image's dist-packages.
JUDGE_ARGV = ['/usr/bin/python3', '-I', '/stage/runtime/judge.py']


@dataclass
class D2Evaluation:
    """One fresh offline scoring Pod running the unchanged ``judge.py`` (the ``evaluate_d23``
    pod mode for this task, through :func:`evaluate_common.run_stages`); host gate
    :func:`prevalidate_d2`; report re-checked on the host with the existing D2 consumer."""
    task_id: str
    row: D2Row

    @property
    def published(self) -> Path:
        return self.row.published

    def stages(self, submission: Path, host_dir: Path) -> list:
        """The single ``judge`` stage for the validated host copy ``submission``."""
        from caesrbench.agentpod.evaluate_common import Stage
        pub, tid = self.published, self.task_id
        assets = pub / self.row.eval_assets
        case = pub / 'package/cases' / tid
        static = rl.blender_static_mounts(tid, case / 'public', assets, verify=True)   # /public: original
        rl.prepare_host_files(tid, assets, host_dir, launcher=None)
        mounts = [*static, *rl.blender_host_mounts(host_dir, launcher=False),
                  rl.Mount('stage-runtime', '/stage/runtime', True, (rl.Source('dir', pub / 'package/runtime'),)),
                  rl.Mount('stage-private', '/stage/private', True, (rl.Source('dir', case / 'private'),)),
                  rl.Mount('stage-submission', SUBMISSION_MOUNT, True,
                           # the frozen submission is data: delivered byte for byte, also a
                           # __pycache__ directory its sealed submission.json lists
                           (rl.Source('dir', Path(submission), keep_pycache=True),))]
        resources = Resources(cpu='4', memory=self.row.judge_memory, workspace='64Gi', ephemeral_storage='4Gi',
                              gpu=1, memory_mounts={'/dev/shm': 1024},
                              container_env=dict(rl.BLENDER_CONTAINER_ENV), materials_size='6Gi')
        env = {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}
        # The package (possibly with agent source files) is data: never cwd, never on a search path.
        bad = sorted(k for k, v in env.items() if SUBMISSION_MOUNT in v)
        if bad:
            raise ValueError(f'stage env names {SUBMISSION_MOUNT}: {bad}')
        return [Stage(name='judge', argv=JUDGE_ARGV,
                      materials=[Material.from_mount(m) for m in mounts] + seed_materials(), resources=resources,
                      seconds=self.row.judge_seconds, outputs=['report.json'], output_root='/work/results',
                      env=env, cwd='/work', output_suffixes=('.json',), output_max_bytes=16 << 20,
                      materials_size='6Gi', warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
                      warmup_files={'warmup_blender.py': pub / 'post-runtime/warmup_blender.py'},
                      warmup_timeout_sec=1200)]

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod import evaluate_d23 as e23
        from caesrbench.agentpod.evaluate_common import _utc, _write, copy_tree_bounded, run_stages, sha256_file
        from caesrbench.agentpod.tasks.c1_outcomes import final_outcome, outcome, scorer_declared_invalid, validation_rejected
        tid = self.task_id
        decided = None
        if cases not in (None, [], [tid]):
            raise ValueError(f'{tid} has one case ({tid})')
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': tid, 'case': tid, 'start_utc': _utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'published': str(self.published)}
        try:
            copy = run_dir / 'inputs/submission'
            files = copy_tree_bounded(Path(submission_dir), copy, e23.SUBMISSION_MAX_BYTES)
            inputs = {'submission_source': str(Path(submission_dir).resolve()), 'submission_sha256': files,
                      'published': str(self.published),
                      'judge_py_sha256': sha256_file(self.published / 'package/runtime/judge.py')}
            try:
                check = prevalidate_d2(copy, tid)
            except SubmissionContentError as exc:      # the candidate's content: no Pod is started
                _write(run_dir / 'inputs.json', {**inputs, 'prevalidation': None, 'validation': [False, str(exc)]})
                _write(run_dir / 'case_report.json', {
                    'task_id': tid, 'case_id': tid, 'status': 'invalid_submission', 'cleanup_confirmed': True,
                    'scores': {'overall_score': {'value': None, 'unit': 'points [0,100]'}},
                    'raw_report': {'validation_error': str(exc)}, 'evidence': []})
                decided = validation_rejected(exc)
                overview['ok'] = True
                raise _Decided from None
            _write(run_dir / 'inputs.json', {**inputs, 'prevalidation': check})
            stages = self.stages(copy, run_dir / 'host')
            res = await run_stages(stages, run_dir, order_id=order_id, kube=kube)
            overview['stages'] = res
            overview['cleanup_all_gone'] = res['cleanup_all_gone']
            judge = res['stages'].get('judge') or {}
            overview['warmup_seconds'] = (judge.get('warmup') or {}).get('seconds')
            overview['judge_seconds'] = (judge.get('run') or {}).get('seconds')
            if not res['ok']:
                raise RuntimeError(f'judge stage failed: {res.get("error")}')
            report_path = Path(res['outputs']['judge']) / 'report.json'
            checked = e23.check_report(report_path, tid)
            # judge.py's own invalid_submission report (score 0) is the candidate's, not a harness error
            decided = (scorer_declared_invalid('judge', checked['report'])
                       if checked['report'].get('status') == 'invalid_submission' else outcome('evaluated'))
            shutil.copyfile(report_path, run_dir / 'report.json')
            _write(run_dir / 'case_report.json', checked['case_report'])
            overview.update(score=checked['report'].get('overall_score'),
                            report_sha256=sha256_file(run_dir / 'report.json'), ok=True)
        except _Decided:
            pass
        except BaseException as exc:  # noqa: BLE001 - recorded; run_stages already cleaned up
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        overview.update(final_outcome(overview, decided))
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'run.json', overview)
        return overview


def d2_task(task_id: str) -> TaskSpec:
    row = ROWS[task_id]
    return _dev_spec(task_id, row.published, row.dev_memory,
                     validate=lambda path: validate_d2(task_id, row.published, path),
                     evaluation=D2Evaluation(task_id, row),
                     notes=NOTES[task_id])


NOTES = {
    'D2.1': ('Fake-agent development accepted (overrides, tool, Blender, numpy/scipy/PIL '
             'checked); evaluation of the old accepted submission 74.103385 vs old 74.103381 (13 leaves, max 8.2e-6).'),
    'D2.2': 'c1-d2: spec and stage list unit-tested only; not run on the cluster.',
    'D2.3': ('Reference task: development and evaluation verified. /public overrides '
             'and override TASK.md added (not re-run). c1-d2-fix: evaluation moved to the common D2Evaluation '
             '(prevalidate_d2) and validate_d2; re-verification recorded in .cache/harbor/agentpod/c1-d2-fix/.'),
    'D2.4': 'c1-d2: spec and stage list unit-tested only; not run on the cluster.',
    'D2.5': 'c1-d2: spec and stage list unit-tested only; not run on the cluster.',
}

TASKS = {t: (lambda t=t: d2_task(t)) for t in ROWS}
