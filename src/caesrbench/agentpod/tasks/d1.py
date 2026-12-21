"""D1 task family: D1.1, D1.2, D1.4.

Sources: the kept published C1 packages under ``.cache/harbor/<name>/published`` (public case
files under ``package/release/cases/<task>/public``, development runtime with its warmup
script, post runtime with the build/judge warmup scripts, the private references and private
scorer sources). Their ``verified.json`` holds the bound ``static_config`` (TaskBinding,
profile, source evidence) that the old controller used.

Development: Blender 4.5.3 runtime, ``/public`` with the agent-in-Pod overrides of
``tasks/overrides/<task>/``; D1.4 also sees the six generic SMPL-X files at ``/stage/models``
and ``/stage/model-licenses`` exactly as the old guest did. Submit-time validation is the old
static chain (``d1_artifact.validate_submission`` -> ``d1.validate_submission``), which never
opens the ``.blend``.

Evaluation: two fresh offline Pods, exactly the old guest layout of
``d1_artifact.static_mounts(binding, stage)`` (every file hash-checked against the binding):
``build`` (public data and the validated submission only, no references) opens the scene with
the unchanged ``d1_stage.py``/``d1_entry.py`` and writes ``capture.json`` (+ textures);
``judge`` (holds the references) re-reads the capture from ``/stage/capture``, renders and scores
in the Pod; only ``report.json`` is copied out and decoded with the old consumer
``d1.decode_score_report``.
"""
from __future__ import annotations

import copy
import functools
import json
import os
import shlex
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec, mount_name, sha256_file

REPO = Path(__file__).resolve().parents[4]
from caesrbench.agentpod.tasks.c1_paths import CACHE    # fixed workspace path, not this code's location
OVERRIDES = Path(__file__).resolve().parent / 'overrides'
SMPLX_DIR = 'package/release/source/private_data/d1_dependencies/smplx'
SUBMISSION_MAX_BYTES = 512 * 1024 ** 2
CASE = 'selected_scene'
METRIC = 'category_scoring.score'

# Same name and text the old scientific runtime wrote to /usr/bin in the D1 guest root
# (src/caesrbench/runtime/probes/scientific_runtime.py:80-83).
SCENE_LAUNCHER = ('caesrbench-scene',
                  '#!/usr/bin/python3\nimport runpy,sys\nsys.path.insert(0,"/public/interface")\n'
                  'runpy.run_path("/public/interface/scene_tool.py",run_name="__main__")\n')
RUNTIME_NOTE = ('Blender 4.5.3 is at /opt/blender/blender, Python 3.10 packages are in /opt/vendor and the '
                'public tools are under /public/interface; all are preinstalled and read-only. '
                'One H100 GPU is available.')
WARMUP_CMD = ('mkdir -p /work/cuda-cache && /opt/blender/blender --background --factory-startup '
              '--disable-autoexec --python-exit-code 2 --python /work/.wb-warmup/warmup_blender.py')
# d1_artifact.py:366-372 with the d1_stage.py entry of d1_adapter.py:85 (threads = stage cpu_limit 4)
STAGE_ARGV = ('/opt/blender/blender', '--background', '--factory-startup', '--disable-autoexec', '-t', '4',
              '--python-exit-code', '2', '--python', '/stage/runtime/d1_stage.py', '--')
GUEST_ROOTS = ('/public', '/stage/runtime', '/stage/private', '/stage/models', '/stage/model-licenses')
CONTEXT = 'd1-context.json'                     # /stage/runtime/d1-context.json (d1_adapter.py:24)
BUILD_OUTPUT_SUFFIXES = ('.json', '.png')       # host check of the build's copied-out results/
BUILD_OUTPUT_MAX_BYTES = 1 << 30

# Evaluation switches (read only here, on the controller host; never put into a Pod's environment).
# WB_C1_D14_PERSON_PATCH=<patch name>: D1.4 only; the judge_score runtime tree gets the code patch of
#   that name (c1_d14_person_patch.PATCHES: d14-person-geometry-v1 -> tasks/c1_d14_person_patch.json,
#   d14-person-geometry-v2 -> tasks/c1_d14_person_patch_v2.json; unknown name: refused before anything
#   starts). Absent or empty: no change at all (the driver c1_official sets its default).
# WB_C1_REJUDGE_BUILD=<abs build results dir> + WB_C1_REJUDGE_BODY_SHA256=<sha256 of accepted
#   bodies.json>: D1.4 only; judge-only evaluation of the build output of an earlier evaluation
#   (see D1Evaluation.rejudge_inputs). Both absent or empty: no change at all.
PERSON_PATCH_ENV = 'WB_C1_D14_PERSON_PATCH'
REJUDGE_BUILD_ENV = 'WB_C1_REJUDGE_BUILD'
REJUDGE_BODY_ENV = 'WB_C1_REJUDGE_BODY_SHA256'


@dataclass(frozen=True)
class D1Row:
    """Per-task values (D1 task table)."""
    published: Path
    launcher: tuple | None
    smplx: bool
    materials_size: str


ROWS = {
    'D1.1': D1Row(CACHE / 'd11-output-dir-r8-post-prepare-v1/published', SCENE_LAUNCHER, False, '9216Mi'),
    'D1.2': D1Row(CACHE / 'd12-public-runtime-r8-prepare-v1/published', None, False, '9216Mi'),
    'D1.4': D1Row(CACHE / 'd14-exitrace-r11-prepare-v1/published', None, True, '10240Mi'),
}


# --------------------------------------------------------------------------- bound package data
@functools.lru_cache(maxsize=None)
def static_config(published: Path) -> dict:
    """The bound ``static_config`` (binding, profile, source evidence) of a published package."""
    return json.loads((Path(published) / 'verified.json').read_bytes())['static_config']


def binding(task_id: str, published: Path | None = None):
    from caesrbench.harbor.schema import TaskBinding
    b = TaskBinding.from_dict(static_config(published or ROWS[task_id].published)['binding'])
    if b.task_id != task_id:
        raise ValueError(f'{published}: binding is for {b.task_id}, not {task_id}')
    return b


def public_dir(task_id: str, published: Path) -> Path:
    return Path(published) / 'package/release/cases' / task_id / 'public'


def override_files(task_id: str) -> dict:
    """``{relative path: file}`` for every file under ``tasks/overrides/<task_id>/``."""
    root = OVERRIDES / task_id
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*')) if p.is_file()}


def smplx_files(task_id: str, published: Path) -> dict:
    """The six development dependencies (``d1_development.dependency_map``):
    ``{guest path: (host file, sha256)}``; empty for every task but D1.4."""
    from caesrbench.harbor.tasks.d1_development import dependency_map
    pkg = Path(published) / 'package'
    return {'/' + target: (pkg / row['path'], row['sha256'])
            for target, row in dependency_map(binding(task_id, published)).items()}


def blender_materials(task_id: str, public: Path, runtime_root: Path, overrides: dict | None = None) -> list:
    """Blender 4.5.3 (+ wheels), vendor wheels, /public of a published C1 runtime; each archive
    and wheel carries its sha256 (the asset file name) as manifest. ``overrides`` go on /public."""
    out = []
    for m in rl.blender_static_mounts(task_id, public, runtime_root):
        files = {str(s.path): Path(s.path).name for s in m.sources if s.kind in ('tar.xz', 'wheel')}
        out.append(Material.from_mount(m, manifest=files or None,
                                       overrides=overrides if m.target == '/public' else None))
    return out


def _check_budget(task_id: str, public: Path, stage: str, cpu: int, memory_mib: int, gpu: int) -> None:
    res = json.loads((public / 'budget.json').read_text())['stages'][stage]['resources']
    if (int(res['cpu_limit']), int(res['memory_limit_mib']), int(res['gpu_count'])) != (cpu, memory_mib, gpu):
        raise ValueError(f'{task_id} budget.json {stage} resources differ from the spec: {res}')


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


# --------------------------------------------------------------------------- validation
def validate_d1(task_id: str, published: Path, path) -> tuple[bool, str]:
    """Old submit-time check on the host copy: ``D1Adapter.validate_submission`` ->
    ``d1_artifact.validate_submission`` (binding boundaries) -> ``d1.validate_submission``
    (validator sources hash-checked against the bound source evidence, then the static
    ``inspect_package``). Raises only for harness faults (binding/source drift)."""
    from caesrbench.harbor.schema import TaskProfile
    from caesrbench.harbor.tasks import d1 as old, d1_artifact
    cfg = static_config(published)
    current, bound = old._task(task_id).data, TaskProfile.from_dict(cfg['profile']).data
    if (current['profile'], current['limits']['submission_bytes']) != (
            bound['profile'], bound['limits']['submission_bytes']):
        raise RuntimeError(f'{task_id}: installed D1 profile differs from the bound profile')
    result = d1_artifact.validate_submission(binding(task_id, published), Path(path),
                                             evidence=cfg['source_evidence'])
    if result.valid:
        return True, f'{task_id} package accepted: {len(result.files)} files'
    return False, '; '.join(result.reasons) or 'rejected'


# --------------------------------------------------------------------------- development
def _dev_spec(task_id: str, row: D1Row) -> TaskSpec:
    pub = row.published
    public = public_dir(task_id, pub)
    runtime = pub / 'runtime'
    resources = Resources(cpu='8', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size=row.materials_size)
    materials = blender_materials(task_id, public, runtime, override_files(task_id)) + seed_materials()
    smplx = smplx_files(task_id, pub) if row.smplx else {}
    if row.smplx:
        models = {g: v for g, v in smplx.items() if g.startswith('/stage/models/')}
        if len(models) != 3 or len({Path(f).parent for f, _ in models.values()}) != 1:
            raise ValueError('D1.4: expected three SMPL-X models in one directory')
        materials.append(Material.dir(next(iter(models.values()))[0].parent, '/stage/models',
                                      manifest={Path(g).name: sha for g, (_, sha) in models.items()}))

    def prepare_materials(host_dir: Path) -> list:
        _check_budget(task_id, public, 'development', int(resources.cpu), 32768, resources.gpu)
        rl.prepare_host_files(task_id, runtime, host_dir, launcher=row.launcher)
        out = [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=row.launcher is not None)]
        if row.smplx:      # the three licence files sit next to models/ in the source: stage them
            lic = Path(host_dir) / 'model-licenses'
            manifest = {}
            for g, (src, sha) in sorted(smplx.items()):
                if g.startswith('/stage/model-licenses/'):
                    rel = g[len('/stage/model-licenses/'):]
                    if sha256_file(src) != sha:
                        raise ValueError(f'{src}: sha256 differs from the binding')
                    (lic / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, lic / rel)
                    manifest[rel] = sha
            if len(manifest) != 3:
                raise ValueError('D1.4: expected three SMPL-X licence files')
            out.append(Material.dir(lic, '/stage/model-licenses', manifest=manifest))
        return out

    note = RUNTIME_NOTE + (' The SMPL-X model files are in /stage/models.' if row.smplx else '')
    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=note,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=lambda path: validate_d1(task_id, pub, path),
        evaluation=D1Evaluation(task_id, row),
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes=NOTES[task_id],
    )


# --------------------------------------------------------------------------- evaluation
def stage_sources(task_id: str, stage: str, published: Path | None = None) -> dict:
    """``{guest path: package-relative path}`` of the old guest (``d1_artifact.static_mounts``)
    for ``stage`` in (``build``, ``judge_score``)."""
    from caesrbench.harbor.tasks import d1_artifact
    return {g: f.path for g, f in d1_artifact.static_mounts(binding(task_id, published), stage).items()}


def guest_trees(task_id: str, stage: str, published: Path, dest: Path) -> dict:
    """Lay the old guest files of ``stage`` out under ``dest/<mount name>/`` (hard links to the
    package files, copies where linking fails), every file hash-checked against the binding.
    Returns ``{guest root: (host directory, {relative path: sha256})}``."""
    from caesrbench.harbor.tasks import d1_artifact
    pkg = Path(published) / 'package'
    trees: dict = {}
    for guest, f in sorted(d1_artifact.static_mounts(binding(task_id, published), stage).items()):
        root = next((r for r in GUEST_ROOTS if guest.startswith(r + '/')), None)
        if root is None:
            raise ValueError(f'{task_id} {stage}: unexpected guest path {guest}')
        src = pkg / f.path
        if src.is_symlink() or not src.is_file() or sha256_file(src) != f.sha256:
            raise ValueError(f'{task_id} {stage}: {f.path} missing or differs from the binding')
        rel = guest[len(root) + 1:]
        host = Path(dest) / mount_name(root)
        _link_or_copy(src, host / rel)
        trees.setdefault(root, (host, {}))[1][rel] = f.sha256
    return trees


def context_bytes(task_id: str, stage: str, *, build_status: str | None = None) -> bytes:
    """``/stage/runtime/d1-context.json`` as the old controller rendered it
    (``d1_adapter.with_data_plan`` template, ``artifact_data`` canonical bytes + newline)."""
    from caesrbench.harbor.schema import canonical_bytes
    if stage == 'build':
        value = dict(schema='d1-stage-context-v1', task_id=task_id, stage_id='build',
                     inputs={'payload_0': '/stage/submission'}, predecessor_statuses={})
    elif stage == 'judge_score':
        if build_status not in ('completed', 'candidate_failed'):
            raise ValueError('judge context needs the trusted build status')
        value = dict(schema='d1-stage-context-v1', task_id=task_id, stage_id='judge_score',
                     inputs={'payload_0': '/stage/capture'}, predecessor_statuses={'build': build_status})
    else:
        raise ValueError(f'unknown D1 stage {stage}')
    return canonical_bytes(value) + b'\n'


def decode_report(task_id: str, raw: dict, *, cleanup_confirmed: bool) -> dict:
    """``D1Adapter.decode_result`` for a completed chain (``d1_adapter.py:242-264``)."""
    from caesrbench.harbor.tasks import d1 as old
    if raw.get('task_id', task_id) != task_id:
        raise ValueError('D1 native task mismatch')
    projected = copy.deepcopy(raw)
    projected.pop('cleanup_confirmed', None)
    if task_id == 'D1.1' and projected.get('status') == 'scored':
        projected['status'] = 'evaluated'
    if not cleanup_confirmed:
        return {'status': 'infrastructure_error', 'score': None}
    if raw.get('status') == 'invalid_submission':
        return {'status': 'invalid_submission', 'score': None}
    result = old.decode_score_report(task_id, projected, cleanup_confirmed=True)
    return {'status': result['status'], 'score': result['reward']}


@dataclass
class D1Evaluation:
    """Old ``build`` -> ``judge_score`` chain, one fresh offline Pod per stage (no network)."""
    task_id: str
    row: D1Row

    @property
    def published(self) -> Path:
        return self.row.published

    def _resources(self) -> Resources:
        return Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                         memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                         materials_size=self.row.materials_size)

    def _base(self, stage: str, host: Path, *, person_patch: dict | None = None,
              patch_record: dict | None = None) -> list:
        """Blender/vendor/system libraries of the post runtime and the old guest trees of ``stage``.
        ``person_patch`` (judge_score only): the loaded ``c1_d14_person_patch`` list, applied to the
        laid-out ``/stage/runtime`` tree and its manifest; its record goes into ``patch_record``."""
        tid, pub = self.task_id, self.published
        assets = pub / 'post-runtime'
        static = [m for m in rl.blender_static_mounts(tid, public_dir(tid, pub), assets, verify=True)
                  if m.target != '/public']                     # /public comes from the binding tree
        rl.prepare_host_files(tid, assets, host, launcher=None)
        out = [Material.from_mount(m) for m in (*static, *rl.blender_host_mounts(host, launcher=False))]
        trees = guest_trees(tid, stage, pub, host / 'guest')
        runtime_dir, runtime_manifest = trees['/stage/runtime']
        if person_patch is not None:
            from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
            if stage != pp.STAGE or tid != pp.TASK:
                raise ValueError(f'{person_patch.get("name")} applies to the {pp.TASK} {pp.STAGE} runtime only, '
                                 f'not {tid} {stage}')
            # the tree holds hard links to the frozen package: apply_patch replaces, never writes through
            record = pp.apply_patch(runtime_dir, runtime_manifest, person_patch)
            if patch_record is not None:
                patch_record.update(record)
        body = context_bytes(tid, stage, build_status='completed' if stage == 'judge_score' else None)
        (runtime_dir / CONTEXT).write_bytes(body)
        runtime_manifest[CONTEXT] = sha256_file(runtime_dir / CONTEXT)
        for root, (d, manifest) in sorted(trees.items()):
            out.append(Material.dir(d, root, manifest=dict(manifest)))
        return out

    def _stage_env(self) -> dict:
        return {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}

    def build_output(self, run_dir: Path) -> Path:
        """Host directory of the validated build outputs (``run_stages`` layout of the build run)."""
        return Path(run_dir) / 'build/outputs/build/results'

    def _warm(self, stage: str) -> dict:
        return {'warmup_blender.py': self.published / 'post-runtime/stages' / stage / 'warmup_blender.py'}

    def judge_stage(self, run_dir: Path, capture_dir: Path, body_sha256: str | None, *,
                    person_patch: dict | None = None, patch_record: dict | None = None):
        """The ``judge`` stage reading ``capture_dir`` (a validated build output directory) at
        ``/stage/capture``; ``body_sha256`` is the accepted ``bodies.json`` identity (D1.4 only)."""
        from caesrbench.agentpod.evaluate_common import Stage
        tid = self.task_id
        host = Path(run_dir) / 'host'
        judge_argv = [*STAGE_ARGV, '--task', tid, '--stage', 'judge_score']
        if tid == 'D1.4':               # d1_artifact.py:361-365 (accepted bodies.json identity)
            judge_argv += ['--accepted-body-sha256', body_sha256]
        return Stage(
            name='judge',
            argv=['sh', '-c', 'mkdir -p /work/results && exec ' + shlex.join(judge_argv)],
            materials=[*self._base('judge_score', host / 'judge', person_patch=person_patch,
                                   patch_record=patch_record),
                       Material.dir(capture_dir, '/stage/capture'), *seed_materials()],
            resources=self._resources(), seconds=1200, outputs=['report.json'], output_root='/work/results',
            env=self._stage_env(), cwd='/work', output_suffixes=('.json',), output_max_bytes=16 << 20,
            materials_size=self.row.materials_size, warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
            warmup_files=self._warm('judge_score'), warmup_timeout_sec=1200)

    def stages(self, submission: Path, run_dir: Path, *, person_patch: dict | None = None,
               patch_record: dict | None = None) -> list:
        """``[build, judge]`` for the validated host copy ``submission``. Generated inputs go
        under ``run_dir/host``; the judge reads the build's validated output directory
        (:meth:`build_output`) at ``/stage/capture``. ``person_patch``/``patch_record``: see
        :meth:`_base` (judge runtime only; the build is never patched)."""
        from caesrbench.agentpod.evaluate_common import Stage
        tid, pub = self.task_id, self.published
        public = public_dir(tid, pub)
        _check_budget(tid, public, 'build', 4, 32768, 1)
        _check_budget(tid, public, 'judge_score', 4, 32768, 1)
        host = Path(run_dir) / 'host'
        submission = Path(submission)
        build_argv = [*STAGE_ARGV, '--task', tid, '--stage', 'build']
        body_sha256 = sha256_file(submission / 'bodies.json') if tid == 'D1.4' else None
        warm = self._warm
        build = Stage(
            name='build',
            argv=['sh', '-c', 'mkdir -p /work/results && exec ' + shlex.join(build_argv)],
            materials=[*self._base('build', host / 'build'),
                       # the frozen submission is data: delivered byte for byte, also a
                       # __pycache__ directory its sealed submission.json lists
                       Material('/stage/submission',
                                (rl.Source('dir', Path(submission), keep_pycache=True),)),
                       *seed_materials()],
            resources=self._resources(), seconds=300, outputs=['results/'], output_root='/work',
            env=self._stage_env(), cwd='/work', output_suffixes=BUILD_OUTPUT_SUFFIXES,
            output_max_bytes=BUILD_OUTPUT_MAX_BYTES,
            materials_size=self.row.materials_size, warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
            warmup_files=warm('build'), warmup_timeout_sec=1200)
        judge = self.judge_stage(run_dir, self.build_output(run_dir), body_sha256,
                                 person_patch=person_patch, patch_record=patch_record)
        return [build, judge]

    # ----------------------------------------------------------------------- switches
    def switches(self, run_dir: Path, environ=None) -> dict:
        """Read and check the evaluation switches (module comment at ``PERSON_PATCH_ENV``) before
        anything is written or started. Returns ``{'person_patch': loaded patch list or None,
        'rejudge': rejudge_inputs(...) or None}``; raises ``ValueError`` on any misuse."""
        env = os.environ if environ is None else environ
        out = {'person_patch': None, 'rejudge': None}
        name = env.get(PERSON_PATCH_ENV, '')
        if name:
            from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
            if name not in pp.PATCHES:
                raise ValueError(f'{PERSON_PATCH_ENV}={name!r} is not a known patch name ({", ".join(sorted(pp.PATCHES))})')
            patch = pp.load_patch(name=name)
            if self.task_id != pp.TASK:
                raise ValueError(f'{PERSON_PATCH_ENV} applies to {pp.TASK} only, not {self.task_id}')
            out['person_patch'] = patch
        build, body = env.get(REJUDGE_BUILD_ENV, ''), env.get(REJUDGE_BODY_ENV, '')
        if build or body:
            if self.task_id != 'D1.4':
                raise ValueError(f'{REJUDGE_BUILD_ENV} (judge-only evaluation) applies to D1.4 only, not {self.task_id}')
            if not (build and body):
                raise ValueError(f'{REJUDGE_BUILD_ENV} and {REJUDGE_BODY_ENV} must be set together')
            out['rejudge'] = self.rejudge_inputs(build, body, run_dir)
        return out

    def rejudge_inputs(self, build_results: str, body_sha256: str, run_dir: Path) -> dict:
        """Checks of a judge-only evaluation of ``build_results`` (``build/outputs/build/results``
        of an earlier evaluation ``E`` of this task), all read-only and before anything is written:
        an absolute, symlink-free, existing directory laid out as ``build_output(E)``; ``E/build/
        stages.json`` present (regular file) with a successful build whose recorded ``outputs`` are
        exactly the files now present (same names, sizes and sha256, and the same host check as a
        fresh build output: regular files only, suffixes, size bound, JSON/PNG well-formed) and
        include ``capture.json``; ``body_sha256`` a sha256 that equals what ``E`` recorded for the
        accepted ``bodies.json`` (``E/inputs.json`` ``submission_sha256`` and/or the judge command
        in ``E/judge/stages.json``; at least one must be present); ``E/inputs.json`` ``published``
        (when present) is this task's release; ``run_dir`` is not ``E`` or inside it."""
        import re
        from caesrbench.agentpod.evaluate_common import check_output_files
        from caesrbench.agentpod.tasks.c1_outcomes import missing_files
        tid = self.task_id
        if not os.path.isabs(build_results):
            raise ValueError(f'{REJUDGE_BUILD_ENV} must be an absolute path')
        build = Path(build_results)
        if build.is_symlink() or not build.is_dir():
            raise ValueError(f'{REJUDGE_BUILD_ENV}: {build} is not a directory (or is a symlink)')
        if os.path.realpath(build) != os.path.normpath(build):
            raise ValueError(f'{REJUDGE_BUILD_ENV}: {build} has a symlinked or relative component')
        build = Path(os.path.normpath(build))
        if len(build.parts) < 6:
            raise ValueError(f'{REJUDGE_BUILD_ENV}: {build} is not <evaluation>/build/outputs/build/results')
        original = build.parents[3]
        if self.build_output(original) != build:
            raise ValueError(f'{REJUDGE_BUILD_ENV}: {build} is not <evaluation>/build/outputs/build/results')
        run_dir = Path(run_dir).resolve()
        if run_dir == original or original in run_dir.parents:
            raise ValueError(f'rejudge run directory {run_dir} lies in the original evaluation {original}')
        if not re.fullmatch('[0-9a-f]{64}', body_sha256):
            raise ValueError(f'{REJUDGE_BODY_ENV} must be a sha256 hex digest')

        def regular_json(path: Path, required: bool):
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(f'{path}: not a regular file')
            if not path.is_file():
                if required:
                    raise ValueError(f'{path}: missing (original evaluation record required)')
                return None
            return json.loads(path.read_bytes())

        stages_rec = regular_json(original / 'build/stages.json', True)
        rec = (stages_rec.get('stages') or {}).get('build') if isinstance(stages_rec, dict) else None
        if not isinstance(rec, dict) or stages_rec.get('ok') is not True or rec.get('ok') is not True \
                or not isinstance(rec.get('outputs'), dict) or not rec['outputs']:
            raise ValueError(f'{original}/build/stages.json: no successful build with recorded outputs')
        recorded = {k: {'bytes': v.get('bytes'), 'sha256': v.get('sha256')} for k, v in rec['outputs'].items()
                    if isinstance(v, dict)}
        if len(recorded) != len(rec['outputs']):
            raise ValueError(f'{original}/build/stages.json: malformed outputs record')
        present = check_output_files(build.parent, suffixes=BUILD_OUTPUT_SUFFIXES, max_bytes=BUILD_OUTPUT_MAX_BYTES)
        if present != recorded:
            diff = sorted(set(present) ^ set(recorded)) + sorted(
                k for k in set(present) & set(recorded) if present[k] != recorded[k])
            raise ValueError(f'{build}: files differ from the outputs recorded by the original evaluation: {diff[:20]}')
        gone = missing_files(build, ['capture.json'])
        if gone:
            raise ValueError(f'{build}: {gone}')
        sources = {}
        inputs = regular_json(original / 'inputs.json', False)
        if isinstance(inputs, dict):
            if inputs.get('published') not in (None, str(self.published)):
                raise ValueError(f'{original}/inputs.json: evaluated with another release ({inputs.get("published")})')
            recorded_body = (inputs.get('submission_sha256') or {}).get('bodies.json')
            if recorded_body is not None:
                sources['inputs.json submission_sha256'] = recorded_body
        judge_rec = regular_json(original / 'judge/stages.json', False)
        command = ((((judge_rec or {}).get('stages') or {}).get('judge') or {}).get('run') or {}).get('command') \
            if isinstance(judge_rec, dict) else None
        if isinstance(command, str):
            found = re.findall(r'--accepted-body-sha256 ([0-9a-f]{64})', command)
            if len(found) != 1:
                raise ValueError(f'{original}/judge/stages.json: judge command without one accepted body hash')
            sources['judge/stages.json command'] = found[0]
        if not sources:
            raise ValueError(f'{original}: no recorded accepted bodies.json hash to check {REJUDGE_BODY_ENV} against')
        wrong = {k: v for k, v in sources.items() if v != body_sha256}
        if wrong:
            raise ValueError(f'{REJUDGE_BODY_ENV} differs from the original evaluation record ({sorted(wrong)})')
        return {'build_results': str(build), 'original_eval_dir': str(original), 'files_verified': len(present),
                'body_sha256': body_sha256, 'body_sha256_checked_against': sorted(sources),
                'build_outputs': present}

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        """Evaluate one submission (build -> host check -> judge). Switches (read here only, see
        ``PERSON_PATCH_ENV``): with ``WB_C1_D14_PERSON_PATCH`` the judge runtime is patched and
        ``run.json`` records ``judge_patch``; with ``WB_C1_REJUDGE_BUILD``/``..._BODY_SHA256`` the
        build stage is not run, ``submission_dir`` is IGNORED, the given earlier build output is
        checked (:meth:`rejudge_inputs`) and judged, and ``run.json`` records ``rejudge``."""
        from caesrbench.agentpod.evaluate_common import (_utc, _write, copy_tree_bounded, load_report,
                                                         run_stages, sha256_file as sha)
        from caesrbench.agentpod.tasks.c1_outcomes import missing_files, terminal, untrusted_output_rejected
        from caesrbench.agentpod.tasks import c1_outcomes as co
        tid = self.task_id
        decided = None
        if cases not in (None, [], [CASE], [tid]):
            raise ValueError(f'{tid} has one case ({CASE})')
        switches = self.switches(run_dir)               # raises before anything is written
        person_patch, rejudge = switches['person_patch'], switches['rejudge']
        patch_kw = {} if person_patch is None else {'person_patch': person_patch, 'patch_record': {}}
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': tid, 'case': CASE, 'start_utc': _utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'status': None, 'published': str(self.published), 'stages': {}}
        if rejudge is not None:
            overview['rejudge'] = {k: rejudge[k] for k in ('build_results', 'original_eval_dir', 'files_verified')}
        case = None

        def finish(status, score, raw):
            nonlocal case
            case = {'task_id': tid, 'case_id': CASE, 'status': status, 'metric': METRIC,
                    'scores': {METRIC: {'value': score, 'unit': 'points [0,100]'}},
                    'cleanup_confirmed': overview['cleanup_all_gone'], 'raw_report': raw}
            overview.update(status=status, score=score,
                            ok=overview['cleanup_all_gone'] and status in ('evaluated', 'invalid_submission'))

        def record_patch():
            if person_patch is not None:
                overview['judge_patch'] = dict(patch_kw['patch_record'])

        async def run_judge(judge):
            nonlocal decided
            res = await run_stages([judge], run_dir / 'judge', order_id=order_id, kube=kube)
            overview['stages']['judge'] = res
            overview['cleanup_all_gone'] &= bool(res['cleanup_all_gone'])
            rec = res['stages'].get('judge') or {}
            overview['judge_warmup_seconds'] = (rec.get('warmup') or {}).get('seconds')
            overview['judge_seconds'] = (rec.get('run') or {}).get('seconds')
            if not res['ok']:
                raise RuntimeError(f'judge stage failed: {res.get("error")}')
            report_path = Path(res['outputs']['judge']) / 'report.json'
            raw = load_report(report_path)
            shutil.copyfile(report_path, run_dir / 'report.json')
            overview['report_sha256'] = sha(run_dir / 'report.json')
            out = decode_report(tid, raw, cleanup_confirmed=overview['cleanup_all_gone'])
            finish(out['status'], out['score'], {'report': 'report.json'})
            if out['status'] == 'invalid_submission':
                decided = co.scorer_declared_invalid('judge', raw, 'score report artifact_valid false')
            elif out['status'] == 'infrastructure_error':
                decided = co.outcome('error', co.ERROR_KIND, 'judge: cleanup not confirmed')
            else:                              # evaluated, or incomplete (kept in score_status)
                decided = co.outcome('evaluated')
                if out['status'] != 'evaluated':
                    overview['score_status'] = out['status']
        try:
            if rejudge is not None:            # judge-only: the earlier, re-verified build output
                _write(run_dir / 'inputs.json', {'mode': 'rejudge', 'submission_source': None,
                                                 'published': str(self.published), **rejudge})
                _check_budget(tid, public_dir(tid, self.published), 'judge_score', 4, 32768, 1)
                judge = self.judge_stage(run_dir, Path(rejudge['build_results']), rejudge['body_sha256'],
                                         **patch_kw)
                record_patch()
                await run_judge(judge)
            else:
                sub = run_dir / 'inputs/submission'
                files = copy_tree_bounded(Path(submission_dir), sub, SUBMISSION_MAX_BYTES)
                valid, reason = validate_d1(tid, self.published, sub)
                _write(run_dir / 'inputs.json', {'submission_source': str(Path(submission_dir).resolve()),
                                                 'submission_sha256': files, 'validation': [valid, reason],
                                                 'published': str(self.published)})
                if not valid:                              # the old submit gate would have rejected it
                    decided = co.validation_rejected(reason)
                    finish('invalid_submission', None, {'validation_error': reason})
                else:
                    build, judge = self.stages(sub, run_dir, **patch_kw)
                    record_patch()
                    res = await run_stages([build], run_dir / 'build', order_id=order_id, kube=kube)
                    overview['stages']['build'] = res
                    overview['cleanup_all_gone'] &= bool(res['cleanup_all_gone'])
                    rec = res['stages'].get('build') or {}
                    overview['build_warmup_seconds'] = (rec.get('warmup') or {}).get('seconds')
                    overview['build_seconds'] = (rec.get('run') or {}).get('seconds')
                    # build is untrusted (opens the agent's .blend): rejected outputs are the candidate's
                    rejected = (untrusted_output_rejected(res, 'build') if not res['ok']
                                else missing_files(self.build_output(run_dir), ['capture.json']))
                    if not res['ok'] and rec.get('reason') in ('command_failed', 'time_limit') and rec.get('run'):
                        # c1_native_backend: build exit != 0 -> candidate_failed; d1_stage then
                        # reports invalid_submission without scoring (judge Pod not needed).
                        decided = co.stage_command_failed('build', rec)
                        finish('invalid_submission', None, {'controller_terminal': {
                            'reason': 'build_candidate_failed', 'stage_id': 'build'},
                            'execution_evidence': {k: rec['run'].get(k) for k in
                                                   ('exit_code', 'seconds', 'timed_out', 'stdout_tail')}})
                    elif rejected:
                        decided = co.output_rejected('build', rejected)
                        overview['controller_terminal'] = terminal('build', rejected)
                        finish('invalid_submission', None, {'controller_terminal': overview['controller_terminal']})
                    elif not res['ok']:
                        raise RuntimeError(f'build stage failed: {res.get("error")}')
                    else:
                        await run_judge(judge)
        except BaseException as exc:  # noqa: BLE001 - recorded; run_stages already cleaned up
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
            overview['ok'] = False
        if case is not None:
            _write(run_dir / 'case_report.json', case)
        overview.update(co.final_outcome(overview, decided))
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'run.json', overview)
        return overview


NOTES = {
    'D1.1': 'Spec and stage list unit-tested only; not run on the cluster.',
    'D1.2': ('Cluster-verified: fake-agent development accepted the old submission; evaluation of it '
             '54.069351 vs old 54.069351 (build capture byte-identical).'),
    'D1.4': 'Spec and stage list unit-tested only; not run on the cluster.',
}

TASKS = {t: (lambda t=t: _dev_spec(t, ROWS[t])) for t in ROWS}



def _lazy(module: str, name: str):
    """Factory living in another C1 family file, imported only when the task is asked for."""
    def factory():
        import importlib
        return getattr(importlib.import_module(f'caesrbench.agentpod.tasks.{module}'), name)()
    return factory


# D1.3, D1.5: five-stage evaluation, tasks/d1_native.py.
TASKS.update({'D1.3': _lazy('d1_native', 'd13'), 'D1.5': _lazy('d1_native', 'd15')})
