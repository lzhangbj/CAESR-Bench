"""D4 task family (D4.1, D4.2, D4.3, D4.4, D4.5).

Sources: the prepared trees under ``LOOP`` (read-only). Evaluation: the shared C2 chain
(:class:`tasks.c2_stages.InvocationsEvaluation`) replaying the recorded ``invocations.json``
of the old accepted run as the plan template, per case an execution Pod (16 CPU, 32 GiB,
1 H100, 64 GiB workspace; 1200 s for D4.1/4.2/4.5, 180 s for D4.3/4.4) and a CPU-only judge
Pod. Development fields are filled with what is certain; **development has not been run**
(see ``notes``).
"""
from __future__ import annotations

import sys as _sys

# C2 task code imports checker modules from read-only package trees. Never let this
# process write __pycache__ there, whoever runs it and with whatever flags.
_sys.dont_write_bytecode = True

import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks.c2_stages import InvocationsEvaluation, aggregate_d4, decode_d4
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

LOOP = site_config.C2_LOOP
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
_RUN = 'launch-work/prepared/run'
_SHARED_CPU = (('python', '/opt/python', 'rootfs/opt/python'), ('lib', '/opt/lib', 'rootfs/opt/lib'),
               ('share', '/opt/share', 'rootfs/opt/share'))
# D4.4's dedicated GPU runtime (CUDA + Taichi); rootfs/trusted (the old gVisor wrapper) is not mounted.
_GPU44 = (('python', '/opt/python', 'rootfs/opt/python'), ('lib', '/opt/lib', 'rootfs/opt/lib'),
          ('cuda', '/opt/cuda', 'rootfs/opt/cuda'), ('packages', '/opt/packages', 'rootfs/opt/packages'))
_VENDOR = ('vendor', '/opt/vendor', 'controller')
ENTRYPOINTS = {'contract': 'public/contract.json', 'package_check': 'public/c2_submission.py'}
_GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
_ALL_SUBMISSION_PATHS = ('/stage/submission', '/submission', '/work/submission')


def _corpus(package: Path) -> dict:
    """``metadata/corpus.json`` verified against the binding's private file hash."""
    binding = json.loads((package / 'binding.json').read_bytes())
    want = {f['path']: f['sha256'] for f in binding['private_files']}['metadata/corpus.json']
    from caesrbench.agentpod.evaluate_common import sha256_file
    if sha256_file(package / 'metadata/corpus.json') != want:
        raise ValueError('D4 corpus.json differs from the binding')
    return json.loads((package / 'metadata/corpus.json').read_bytes())


def _evaluation(task_id: str, base: Path, sources: dict, manifest: str, *, runtime_mounts: dict,
                submission_paths: tuple, dispatch_schema: str | None = None, notes: dict, **kw) -> InvocationsEvaluation:
    package = base / sources['package']

    def decode(task, report, case, record):
        return decode_d4(_corpus(package), dispatch_schema)(task, report, case, record)

    def aggregate(task, reports):
        return aggregate_d4(_corpus(package))(task, reports)

    return InvocationsEvaluation(
        task_id=task_id, base=base, sources=sources, runtime_manifest_sha256=manifest,
        runtime_mounts=runtime_mounts, submission_paths={'execution': submission_paths},
        entrypoints=ENTRYPOINTS, decode=decode, aggregate=aggregate, report_name='report.json',
        stage_gpu={'judge': 0},          # profile judge algorithm_device CPU; judge code has no GPU import
        stage_container_env={'execution': dict(_GPU_ENV)},
        precreate_output=(),             # the old worker never created the output root (D6 only)
        notes=notes, **kw)


def _std_sources(run: str = _RUN, verifier: str = 'trials/development/verifier/artifact') -> dict:
    return {'package': 'prepared/publication/package', 'runtime': 'prepared/publication/post-runtime',
            'static_input': 'prepared/static-input.json', 'invocations': f'{run}/{verifier}/invocations.json',
            'old_cases': f'{run}/{verifier}', 'old_accepted': f'{run}/accepted'}


_CPU_NOTES = {'judge_gpu': 'old judge Pod held an unused H100; CPU-only here',
              'capture_check': 'old in-guest nlink==1 check replaced by host copy-out + check_output_files'}


# --- execution /public overrides (D4.1, D4.3, D4.4, D4.5; one mechanism) --
# The evaluation's execution Pod gets the SAME override files (same bytes) as the development /public:
# the task's development OVERRIDE_FILES map. Each override must replace a file staged in the execution
# row's /public material; the record keeps ``public_overrides`` (base and override sha256 per file). The
# judge row is never touched: the judge keeps the frozen package. D4.2: scale texts only (below).
class PublicOverridesMixin:
    """``stage_materials`` of an evaluation dataclass with a ``public_overrides`` field
    (``{path under /public: host file}``)."""

    def stage_materials(self, row: dict, sdir: Path, store: Path, **kw) -> tuple[list, dict]:
        mats, rec = super().stage_materials(row, sdir, store, **kw)
        if row['stage_id'] != 'execution' or not self.public_overrides:
            return mats, rec
        mats, rec['public_overrides'] = override_public_material(mats, self.public_overrides)
        return mats, rec


def override_public_material(mats: list, overrides: dict) -> tuple[list, dict]:
    """``mats`` with the one ``/public`` material carrying ``overrides`` (each a regular host file that
    replaces a regular file already staged there), and that material's override record."""
    idx = [i for i, m in enumerate(mats) if m.target == '/public']
    if len(idx) != 1:
        raise ValueError(f'execution: expected one /public material, found {len(idx)}')
    base = mats[idx[0]]
    staged = [Path(s.path) for s in base.sources if s.kind in ('dir', 'tree')]
    for rel, src in sorted(overrides.items()):
        src = Path(src)
        if src.is_symlink() or not src.is_file():
            raise ValueError(f'public override {rel} is not a regular file')
        if not any((d / rel).is_file() and not (d / rel).is_symlink() for d in staged):
            raise ValueError(f'public override {rel} replaces no staged /public file')
    new = Material(base.target, base.sources, name=base.name, aliases=base.aliases, manifest=base.manifest,
                   overrides={**base.overrides, **overrides})
    mats = list(mats)
    mats[idx[0]] = new
    return mats, new.override_record()


@dataclass(frozen=True)
class PublicOverrideEvaluation(PublicOverridesMixin, InvocationsEvaluation):
    """:class:`InvocationsEvaluation` whose execution ``/public`` carries ``public_overrides``."""
    public_overrides: dict = field(default_factory=dict)


_OVERRIDE_CLASSES = {InvocationsEvaluation: PublicOverrideEvaluation}


# D4.2 was ruled "not changed" for hiding; only its metric-scale texts changed. Its execution
# Pod gets exactly the development override files whose scale fragments carry the new scales (the files
# update_d4_scale_texts.py edits for D4.2), nothing else. They are the same files and bytes as in development.
D42_EXECUTION_SCALE_TEXTS = ('TASK.md', 'TASK_DETAILS.md', 'contract.json', 'TAIL_METRIC.md', 'tail_metric.json')


def public_override_map(task_id: str) -> dict:
    """The execution ``/public`` override map of ``task_id``: the development override map (``d4_dev_a`` for
    D4.1/D4.3, ``d4_dev_b`` for D4.4/D4.5); for D4.2 only :data:`D42_EXECUTION_SCALE_TEXTS` of it.
    ``{name under /public: host file}``."""
    from caesrbench.agentpod.tasks import d4_dev_a, d4_dev_b
    if task_id in ('D4.1', 'D4.3'):
        root, files = d4_dev_a.OVERRIDES, d4_dev_a.OVERRIDE_FILES[task_id]
    elif task_id == 'D4.2':
        missing = set(D42_EXECUTION_SCALE_TEXTS) - set(d4_dev_a.OVERRIDE_FILES[task_id])
        if missing:
            raise ValueError(f'D4.2 execution scale texts not in the development delivery list: {sorted(missing)}')
        root, files = d4_dev_a.OVERRIDES, D42_EXECUTION_SCALE_TEXTS
    elif task_id in ('D4.4', 'D4.5'):
        root, files = d4_dev_b.OVERRIDES_ROOT, d4_dev_b.OVERRIDE_FILES[task_id]
    else:
        raise KeyError(f'{task_id}: no execution /public overrides')
    return {n: root / task_id / n for n in files}


def with_public_overrides(ev):
    """``ev`` (any :class:`InvocationsEvaluation` dataclass; its own class is kept as the base) rebuilt
    with the task's development override map as ``public_overrides``."""
    base = type(ev)
    cls = _OVERRIDE_CLASSES.get(base)
    if cls is None:
        cls = dataclass(frozen=True)(type(f'PublicOverride{base.__name__}', (PublicOverridesMixin, base), {
            '__module__': __name__, '__annotations__': {'public_overrides': 'dict'},
            'public_overrides': field(default_factory=dict)}))
        _OVERRIDE_CLASSES[base] = cls
    return cls(**{f.name: getattr(ev, f.name) for f in fields(ev)},
               public_overrides=public_override_map(ev.task_id))


def d41_evaluation(base: Path = LOOP / 'r25/D4/d41') -> InvocationsEvaluation:
    # Old INSTALL copied rootfs/ onto the guest root; the judge also had controller/ at /opt/vendor.
    ev = _evaluation('D4.1', base, _std_sources(),
                     'b94c5226f37df460b47b1b82fbaf094f56020a41e937bb43f894e9ff69a8ea6c',
                     runtime_mounts={'execution': _SHARED_CPU, 'judge': (*_SHARED_CPU, _VENDOR)},
                     submission_paths=('/stage/submission',), notes=dict(_CPU_NOTES))
    return with_public_overrides(ev)


def d42_evaluation(base: Path = LOOP / 'r25/D4/d42', truth: str | None = None) -> InvocationsEvaluation:
    ev = _evaluation('D4.2', base, _std_sources(),
                     '0c9d28c572ea512b0c37ff77edd7efd0f9c8a0e50bbf554728bf53039572cba3',
                     runtime_mounts={'execution': _SHARED_CPU, 'judge': (*_SHARED_CPU, _VENDOR)},
                     submission_paths=('/stage/submission',), notes=dict(_CPU_NOTES))
    ev = with_public_overrides(ev)        # scale texts only (D42_EXECUTION_SCALE_TEXTS)
    if d42_truth_source(truth) == 'v1':
        return ev                         # the frozen reference, unchanged
    over = {**ev.public_overrides, **{n: d4_dev_a_overrides() / n for n in D42_DEMO_TEXTS}}
    return D42TruthEvaluation(**{f.name: getattr(ev, f.name) for f in fields(ev)
                                 if f.name not in ('notes', 'public_overrides')},
                              public_overrides=over,
                              notes={**ev.notes, 'truth_frame': D42_TRUTH_FRAME, 'public_demos': D42_DEMOS_NOTE})


def d4_dev_a_overrides() -> Path:
    from caesrbench.agentpod.tasks import d4_dev_a
    return d4_dev_a.OVERRIDES / 'D4.2'


# --- D4.2 demonstrations are videos only ---------------
# The demonstrations' numeric reservoir pressure records (demos/*/pressure.npz) are no longer served: development
# /public is a copy of the frozen projection without them (D42_PUBLIC_V2, verified against the projection's own
# manifest by :func:`d42_public_v2`), the execution row of the v2 evaluation drops them from its static inputs, and
# the texts/index files that presented them are overrides (development and execution get the same bytes). The
# frozen package, the judge and the v1 evaluation are unchanged.
D42_PUBLIC_V2 = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d42truth/public-v2'
D42_DEMO_TEXTS = ('INPUT_CONTRACT.md', 'inputs.json', 'observations.json', 'scene.json')
D42_DEMOS_NOTE = ('c2-d42truth-v2: demonstrations are videos only; demos/*/pressure.npz not served in development '
                  'or execution; evaluations before are not comparable')


def d42_removed_public(rel: str) -> bool:
    """A path under /public that D4.2 no longer serves (a demonstration's numeric pressure record)."""
    parts = rel.split('/')
    return len(parts) == 3 and parts[0] == 'demos' and parts[2] == 'pressure.npz'


def d42_public_v2(root: Path = D42_PUBLIC_V2) -> tuple[Path, dict]:
    """``(tree, manifest)``: the development /public base without pressure records, verified: exactly the frozen
    projection's files minus :func:`d42_removed_public`, each sha256-equal to the projection manifest, no link."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    public = public_dir('D4.2')
    projection = json.loads((public.parent.parent / 'public-projection.json').read_bytes())['files']
    want = {k: v['sha256'] for k, v in projection.items() if not d42_removed_public(k)}
    if len(want) == len(projection):
        raise ValueError('D4.2 projection lists no pressure record (unexpected frozen projection)')
    root = Path(root)
    have = {}
    for p in root.rglob('*'):
        if p.is_symlink():
            raise ValueError(f'link in the D4.2 public tree: {p}')
        if p.is_file():
            have[p.relative_to(root).as_posix()] = p
    if set(have) != set(want):
        raise ValueError(f'D4.2 public tree differs from the projection: {sorted(set(have) ^ set(want))[:5]}')
    for rel, digest in want.items():
        if sha256_file(have[rel]) != digest:
            raise ValueError(f'D4.2 public tree file {rel} differs from the projection')
    return root, want


# --- D4.2 reference frame -------------------------------
# The frozen truth.npz stores position_m as a displacement from the reset pose (a re-finalization of the
# frozen data dropped "+ center"), while the public contract, the starter and the videos use absolute world
# position. 'v2' (default) serves the judge Pod a
# private reference store whose position_m is the frozen one plus structure.json center (every other array
# unchanged), pinned by the sha256 of its MANIFEST.json; 'v1' = the frozen reference (reproduces old results).
# CAESRBENCH_D42_TRUTH=v1|v2. Trusted side only: the execution Pod, the texts and the judge code are unchanged.
D42_TRUTH_ENV = 'CAESRBENCH_D42_TRUTH'
D42_TRUTH_V2 = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d42truth/cases-v2'
D42_TRUTH_V2_MANIFEST_SHA256 = 'c47e85aa96ac27db93482053efba51f8821c887697cfb1e868d850b174402f13'
D42_TRUTH_FRAME = ('c2-d42truth-v2: reference position in absolute world coordinates (center added), matching '
                   'INPUT_CONTRACT.md; evaluations before are not comparable')


def d42_truth_source(value: str | None = None) -> str:
    """The selected D4.2 reference: ``value``, else ``$CAESRBENCH_D42_TRUTH``, else ``v2``."""
    s = value if value is not None else os.environ.get(D42_TRUTH_ENV, 'v2')
    if s not in ('v1', 'v2'):
        raise ValueError(f'{D42_TRUTH_ENV} must be v1 or v2, not {s!r}')
    return s


def load_d42_truth_v2(root: Path = D42_TRUTH_V2, manifest_sha: str | None = None) -> dict:
    """The v2 store, verified: MANIFEST.json sha256 (pinned), no link, no unlisted file, every listed file
    sha256-equal. Returns ``{'manifest', 'manifest_sha256', 'files': {case: (host path, sha256, frozen sha256)}}``."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    root = Path(root)
    want = manifest_sha or D42_TRUTH_V2_MANIFEST_SHA256
    m = root / 'MANIFEST.json'
    if m.is_symlink() or not m.is_file():
        raise ValueError(f'D4.2 reference store v2 missing: {m}')
    if sha256_file(m) != want:
        raise ValueError('D4.2 reference store v2 MANIFEST.json differs from the pinned sha256')
    man = json.loads(m.read_bytes())
    seen = set()
    for p in root.rglob('*'):
        if p.is_symlink():
            raise ValueError(f'link in the D4.2 reference store: {p}')
        if p.is_file() and p != m:
            seen.add(p.relative_to(root).as_posix())
    if seen != set(man['files']) or set(man['files']) != {f'{c}/truth.npz' for c in man['cases']}:
        raise ValueError('D4.2 reference store differs from its manifest')
    files = {}
    for c in man['cases']:
        rel = f'{c}/truth.npz'
        if sha256_file(root / rel) != man['files'][rel]:
            raise ValueError(f'D4.2 reference {rel} differs from its manifest')
        files[c] = (root / rel, man['files'][rel], man['source_files'][rel]['sha256'])
    return {'manifest': man, 'manifest_sha256': want, 'files': files}


@dataclass(frozen=True)
class D42TruthEvaluation(PublicOverrideEvaluation):
    """D4.2 with the v2 reference: the judge row's ``private/cases/<case>/truth.npz`` input is served from the
    v2 store (same guest path; the row's sha256 becomes the v2 file's; the blob enters the content store from
    the v2 file, sha256-checked). Everything else is :class:`PublicOverrideEvaluation` unchanged."""
    truth_root: Path = D42_TRUTH_V2
    truth_manifest_sha256: str = D42_TRUTH_V2_MANIFEST_SHA256

    def stage_materials(self, row: dict, sdir: Path, store: Path, **kw) -> tuple[list, dict]:
        swap = dropped = None
        if row['stage_id'] == 'judge':
            row, swap = self.v2_judge_row(row, store)
        elif row['stage_id'] == 'execution':
            row, dropped = self.v2_execution_row(row)
        mats, rec = super().stage_materials(row, sdir, store, **kw)
        if swap is not None:
            rec['truth_frame'] = swap
        if dropped is not None:
            rec['public_demos'] = {'marker': D42_DEMOS_NOTE, 'dropped': dropped}
        return mats, rec

    @staticmethod
    def v2_execution_row(row: dict) -> tuple[dict, list]:
        """The execution row without the static /public inputs :func:`d42_removed_public` names."""
        import copy
        new = copy.deepcopy(row)
        drop = sorted(f['path'] for f in row['inputs']
                      if f['path'].startswith('public/') and d42_removed_public(f['path'][len('public/'):]))
        if not drop:
            raise ValueError('D4.2 execution row carries no demonstration pressure record (unexpected plan)')
        new['inputs'] = [f for f in new['inputs'] if f['path'] not in drop]
        new['data_plan']['inputs'] = [i for i in new['data_plan']['inputs']
                                      if not (i['source'] == 'static' and i['path'] in drop)]
        return new, drop

    def v2_judge_row(self, row: dict, store: Path) -> tuple[dict, dict]:
        import copy
        import shutil
        from caesrbench.agentpod.evaluate_common import sha256_file
        v2 = load_d42_truth_v2(self.truth_root, self.truth_manifest_sha256)
        case = row['case_id']
        rel = f'private/cases/{case}/truth.npz'
        truths = [f for f in row['inputs'] if f['path'].endswith('/truth.npz')]
        if [f['path'] for f in truths] != [rel] or case not in v2['files']:
            raise ValueError(f'D4.2 judge row of {case}: expected exactly its own truth.npz input')
        src, sha, frozen_sha = v2['files'][case]
        if truths[0]['sha256'] != frozen_sha:
            raise ValueError(f'D4.2 {rel}: the plan row is not the frozen reference the v2 file was made from')
        new = copy.deepcopy(row)
        for f in new['inputs']:
            if f['path'] == rel:
                f['sha256'] = sha
        Path(store).mkdir(parents=True, exist_ok=True)
        blob = Path(store) / sha
        if not blob.exists():
            tmp = Path(store) / (sha + '.v2tmp')
            shutil.copyfile(src, tmp, follow_symlinks=False)
            if sha256_file(tmp) != sha:
                tmp.unlink()
                raise ValueError(f'D4.2 reference {src} changed while staging')
            os.chmod(tmp, 0o444)
            tmp.rename(blob)
        return new, {'marker': D42_TRUTH_FRAME, 'path': rel, 'frozen_sha256': frozen_sha, 'served_sha256': sha,
                     'store': str(self.truth_root), 'manifest_sha256': v2['manifest_sha256']}


def d43_evaluation(base: Path = LOOP) -> InvocationsEvaluation:
    """Evaluation-only R25 run (d43b) of the R18 accepted submission; per-case cloth route."""
    run = 'r25/D4/d43b/launch-work/prepared/run'
    ev = _evaluation('D4.3', base,
                     {'package': 'r25/D4/d43b/prepared/publication/package',
                      'runtime': 'r25/D4/d43b/prepared/publication/post-runtime',
                      'static_input': 'r25/D4/d43b/prepared/static-input.json',
                      'invocations': f'{run}/evaluation/invocations.json', 'old_cases': f'{run}/evaluation',
                      'old_accepted': 'r18/D4/run/accepted'},
                     '506375927f8d04c13d3be2c1a4f159165a1ce72e2a0bcf1acae975a0a2ca22aa',
                     runtime_mounts={'execution': _SHARED_CPU, 'judge': (*_SHARED_CPU, _VENDOR)},
                     submission_paths=_ALL_SUBMISSION_PATHS, dispatch_schema='d43-per-case-v1',
                     notes={**_CPU_NOTES, 'upstream': 'prediction.npz hard-linked into the /stage tree at '
                            '/stage/score_inputs/<case>/prediction.npz (one file next to truth.npz and job.json)'})
    return with_public_overrides(ev)


def d45_evaluation(base: Path = LOOP / 'r24/D4') -> InvocationsEvaluation:
    ev = _evaluation('D4.5', base, _std_sources(),
                     '953f708bf72dba10725cd8038c3504dbc4839d1a15910db2ecc9f6d26fd209f9',
                     runtime_mounts={'execution': _SHARED_CPU, 'judge': (*_SHARED_CPU, _VENDOR)},
                     submission_paths=_ALL_SUBMISSION_PATHS,
                     notes={**_CPU_NOTES, 'judge_gpu': 'TASK_DETAILS.md:61 scoring without GPU; numpy scorer',
                            'withheld': 'dissipation form and coefficients withheld: the execution /public gets the '
                            'development overrides (assembly.json joint_damping "<withheld>" and the texts)'})
    return with_public_overrides(ev)


D44_FRAMES = 193
D44_FRAME_MAX_BYTES = 32 << 20        # H/tasks/d4_artifact.py:170-172


def d44_evaluation(base: Path = LOOP / 'r25/D4/d44') -> InvocationsEvaluation:
    # the execution /public gets the development override set (shared mechanism above)
    return with_public_overrides(_d44_evaluation(base))


def _d44_evaluation(base: Path) -> InvocationsEvaluation:
    return _evaluation('D4.4', base, _std_sources(run='launch-work2/prepared/run'),
                       'afeb21db19dcbc1a1dfbfacb674b0ed43af4794cfa864de1d6b3f879efaad26e',
                       runtime_mounts={'execution': _GPU44, 'judge': (*_GPU44, _VENDOR)},
                       submission_paths=_ALL_SUBMISSION_PATHS,
                       output_max_bytes=D44_FRAMES * D44_FRAME_MAX_BYTES + (1 << 20),   # frames + manifest.json
                       output_suffixes=('.json', '.npz'),
                       driver_alias=('execution',),
                       notes={**_CPU_NOTES,
                              'wrapper_removed': 'the old worker (c2_ordinary_worker.py:128-131) ran the execution '
                              'row as ordinary-exec /usr/bin/python3 -I -S /trusted/gvisor_exec.py 128 <argv>; here '
                              'ordinary-exec <argv>: no NO_NEW_PRIVS+task seccomp filter (Pod RuntimeDefault '
                              'instead), no 128-process kill(-1) rule, no 30000-entry / 512 MiB scratch polling '
                              '(storage bounded by the fixed-size workspace volume)',
                              'driver': '/opt/driver/libcuda.so -> /usr/lib/x86_64-linux-gnu/libcuda.so.1 (Taichi '
                              'dlopens libcuda.so; the old guest had a libcuda.so copy of the assigned driver)',
                              'judge_gpu': 'judge imports numpy/scipy only (profile algorithm_device CPU)'})


def d44() -> TaskSpec:
    """D4.4 development + evaluation (tasks/d4_dev_b.py)."""
    from caesrbench.agentpod.tasks import d4_dev_b
    return d4_dev_b.dev_spec('D4.4')


def d45() -> TaskSpec:
    """D4.5 development + evaluation (tasks/d4_dev_b.py)."""
    from caesrbench.agentpod.tasks import d4_dev_b
    return d4_dev_b.dev_spec('D4.5')


EVALUATIONS = {'D4.1': d41_evaluation, 'D4.2': d42_evaluation, 'D4.3': d43_evaluation,
               'D4.4': d44_evaluation, 'D4.5': d45_evaluation}
# Public material the agent saw (old development projection), relative to LOOP.
PUBLIC = {'D4.1': 'r25/D4/d41/launch-work/prepared/run/development-backend/projection/public',
          'D4.2': 'r25/D4/d42/launch-work/prepared/run/development-backend/projection/public',
          'D4.3': 'r18/D4/run/development-backend/projection/public',
          'D4.4': 'r25/D4/d44/launch-work2/prepared/run/development-backend/projection/public',
          'D4.5': 'r24/D4/launch-work/prepared/run/development-backend/projection/public'}


def public_dir(task_id: str) -> Path:
    """The old development projection's ``public`` of ``task_id`` (a record of the old run, below
    ``site_config.C2_BUILD_RECORDS``; default: ``LOOP``)."""
    return site_config.C2_BUILD_RECORDS / PUBLIC[task_id]


_RUNTIME_NOTE = {'D4.4': ('The task runtime (/opt/python with Taichi and NumPy in /opt/packages, /opt/cuda, /opt/lib; '
                          '`python3` on PATH) is preinstalled and read-only. One H100 GPU is available.')}


def _spec(task_id: str) -> TaskSpec:
    if task_id in ('D4.1', 'D4.2', 'D4.3'):       # development specs, tasks/d4_dev_a.py
        from caesrbench.agentpod.tasks import d4_dev_a
        return d4_dev_a.dev_spec(task_id)
    ev = EVALUATIONS[task_id]()
    runtime, package = ev.path('runtime'), ev.path('package')
    profile = json.loads(ev.path('static_input').read_bytes())['profile']
    dev = next(s for s in profile['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']
    public = public_dir(task_id)
    projection = json.loads((public.parent.parent / 'public-projection.json').read_bytes())['files']

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v['sha256'] for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    materials = [runtime_material(n, t, rel) for n, t, rel in ev.runtime_mounts['execution']]
    materials.append(Material.dir(public, '/public', kind='tree', name='public',
                                  manifest={k: v['sha256'] for k, v in projection.items()}))

    def prepare_materials(host_dir: Path) -> list:
        """The guest's /usr/bin shell launchers (``python3`` -> /opt/python) at RUNTIME_BIN."""
        from caesrbench.agentpod import evaluate_c2
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in evaluate_c2.guest_launchers(runtime / 'rootfs').items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        from caesrbench.agentpod import evaluate_c2
        try:
            _, result = evaluate_c2.package_check(Path(path), package, ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        return True, f'{task_id} package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'

    env = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=public / 'TASK.md',
        runtime_note=_RUNTIME_NOTE.get(task_id, (
            'The task runtime (/opt/python with the task packages, /opt/lib; `python3` on PATH) is '
            'preinstalled and read-only. One H100 GPU is available.')),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 1024},
                                container_env=dict(_GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        notes=(f'Evaluation: shared C2 chain (c2_stages). Development NOT YET RUN: waits for '
               f'the C2 launcher pattern (ordinary-exec environment for the agent shell, the '
               f'numerical warmup probe, task text in PREP_{task_id} section 8 still has old-harness wording; '
               f'development materials use the post-runtime, not the separate development runtime). '
               f'--submission is the plain submission directory.'),
    )


def d41() -> TaskSpec:
    return _spec('D4.1')


TASKS = {t: (lambda t=t: _spec(t)) for t in EVALUATIONS}
TASKS.update({'D4.4': d44, 'D4.5': d45})      # development specs, tasks/d4_dev_b.py
