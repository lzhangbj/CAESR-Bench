"""D1 native tasks: D1.3 and D1.5.

Sources: the kept published C1 packages ``.cache/harbor/d13-exitrace-r10-prepare-v1/published``
and ``.cache/harbor/d15-exitrace-r11-prepare-v1/published`` (public case files under
``package/release/cases/<task>/public``, development runtime ``runtime``, evaluation runtime
``post-runtime`` with ``stages/<stage>/warmup_blender.py``). Their ``verified.json`` holds the
bound ``static_config`` the old controller used; the guest file layout of every stage comes from
``d1_artifact.static_mounts`` (every file hash-checked, helpers of :mod:`tasks.d1`).

Development: Blender 4.5.3 runtime, two H100s, ``/public`` with the agent-in-Pod overrides of
``tasks/overrides/<task>/``. Submit-time validation is the old static chain (never opens the
``.blend``).

Evaluation: the old five-stage native chain, one fresh offline Pod per stage, the unchanged
``d1_stage.py`` -> ``d1_entry.py`` entry with a ``d1-context.json`` rendered as the old
``d1_adapter.with_data_plan`` did:

=========  ==================  ===============  =====================================
stage      opens a .blend      private data     inputs (read-only)
=========  ==================  ===============  =====================================
build      agent's original    none             /stage/submission (validated copy)
inspect    frozen scene.blend  none             /stage/capture = build output
align      none                references       /stage/capture = inspect output
render     frozen scene.blend  none             /stage/capture = build output,
                                                /stage/query = align output's query/ only
score      none                references       /stage/capture = render output,
                                                /stage/plan = align output, LPIPS weights
=========  ==================  ===============  =====================================

``build`` has its own 300 s; the four judge stages share one budget (D1.3 2400 s, D1.5 5400 s),
carried across the separate :func:`run_stages` calls by this module.
"""
from __future__ import annotations

import json
import shlex
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks import d1 as d1h
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec, sha256_file
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed

REPO = Path(__file__).resolve().parents[4]
from caesrbench.agentpod.tasks.c1_paths import CACHE    # fixed workspace path, not this code's location
OVERRIDES = Path(__file__).resolve().parent / 'overrides'
CASE = 'selected_scene'
METRIC = 'category_scoring.score'
SUBMISSION_MAX_BYTES = 4 * 1024 ** 3            # profile limits.submission_bytes (D1.3, D1.5)
MATERIALS_SIZE = '9216Mi'
RUNTIME_NOTE = ('Blender 4.5.3 is at /opt/blender/blender, Python 3.10 packages are in /opt/vendor and the '
                'public tools are under /public/interface; all are preinstalled and read-only. '
                'Two H100 GPUs are available.')
WARMUP_CMD = d1h.WARMUP_CMD                     # the D2.3 Blender warmup command
CONTEXT = d1h.CONTEXT                           # /stage/runtime/d1-context.json
ACCEPTED_EXPOSURE = (
    "Accepted exposure: the render stage receives query/job.json, which "
    "carries the hidden cameras and, for D1.5, the true poses and intrinsics of all input cameras, in the "
    "agent's frame (so the alignment transform is recoverable). The render Pod has no network, no reference "
    "images or geometry, and is deleted after use; its outputs are host-checked; the camera score comes only "
    "from the build stage's capture.json, and the build Pod never sees this file.")

# Old stage id, guest thread count (budget cpu_limit) and whether it ran as plain python3
# (d1_artifact.stage_invocation, d1_artifact.py:366-372).
OLD_STAGE = {'build': 'build', 'inspect': 'judge_inspect', 'align': 'judge_align',
             'render': 'judge_render', 'score': 'judge_score'}
# Guest inputs and predecessor statuses of d1_adapter.guest_requirements / with_data_plan.
CONTEXT_INPUTS = {
    'build': (('/stage/submission',), ()),
    'judge_inspect': (('/stage/capture',), ('build',)),
    'judge_align': (('/stage/capture',), ('judge_inspect',)),
    'judge_render': (('/stage/capture', '/stage/query'), ('build', 'judge_align')),
    'judge_score': (('/stage/capture', '/stage/plan'), ('judge_align', 'judge_render')),
}
INVALID_EXIT = 'invalid_submission'


@dataclass(frozen=True)
class NativeRow:
    """Per-task values."""
    published: Path
    build_memory: str
    judge_seconds: int


ROWS = {
    'D1.3': NativeRow(CACHE / 'd13-exitrace-r10-prepare-v1/published', '32Gi', 2400),
    'D1.5': NativeRow(CACHE / 'd15-exitrace-r11-prepare-v1/published', '64Gi', 5400),
}


def _mib(q: str) -> int:
    return int(q[:-2]) * (1024 if q.endswith('Gi') else 1)


def check_budget(task_id: str, public: Path, stage: str, *, cpu: int, memory_mib: int, gpu: int | None,
                 seconds: int | None = None) -> None:
    """The ORIGINAL ``public/budget.json`` resources of ``stage`` against the spec (``gpu=None``:
    not compared, the evaluation Pods deliberately differ from the old GPU requests)."""
    row = json.loads((Path(public) / 'budget.json').read_text())['stages'][stage]
    res = row['resources']
    got = (int(res['cpu_limit']), int(res['memory_limit_mib']), int(res['gpu_count']))
    want = (cpu, memory_mib, got[2] if gpu is None else gpu)
    if got != want or (seconds is not None and int(row['active_seconds']) != seconds):
        raise ValueError(f'{task_id} budget.json {stage} differs from the spec: {res} '
                         f'active_seconds={row.get("active_seconds")}')


def context_bytes(task_id: str, old_stage: str) -> bytes:
    """``/stage/runtime/d1-context.json`` as ``d1_adapter.with_data_plan`` rendered it for the
    native chain: canonical bytes + newline, every predecessor ``completed`` (later stages only
    run after a completed predecessor)."""
    from caesrbench.harbor.schema import canonical_bytes
    guests, preds = CONTEXT_INPUTS[old_stage]
    value = dict(schema='d1-stage-context-v1', task_id=task_id, stage_id=old_stage,
                 inputs={f'payload_{i}': g for i, g in enumerate(guests)},
                 predecessor_statuses={p: 'completed' for p in sorted(preds)})
    return canonical_bytes(value) + b'\n'


def stage_argv(task_id: str, old_stage: str, threads: int) -> list:
    """``sh -c 'mkdir -p /work/results && exec <old command>'`` (d1_artifact.py:366-372 with the
    ``d1_stage.py`` entry of ``d1_adapter.with_data_plan``)."""
    args = ['--task', task_id, '--stage', old_stage]
    if task_id == 'D1.5' and old_stage in ('judge_align', 'judge_score'):
        cmd = ['python3', '/stage/runtime/d1_stage.py', *args]
    else:
        cmd = ['/opt/blender/blender', '--background', '--factory-startup', '--disable-autoexec', '-t', str(threads),
               '--python-exit-code', '2', '--python', '/stage/runtime/d1_stage.py', '--', *args]
    return ['sh', '-c', 'mkdir -p /work/results && exec ' + shlex.join(cmd)]


# --------------------------------------------------------------------------- category qualification
# D1.3 and D1.5 are official tasks. The authoritative qualification is the
# release's category-scorer qualification ``package/release/scientific-qualification.json``; for D1.5
# the frozen native scorer's stale qualification receipt (``stale_qualification``) is accepted
# knowingly. The frozen packages are unchanged and the numeric score is never touched.
QUALIFICATION_FILE = 'scientific-qualification.json'
QUALIFICATION_MAX_BYTES = 4 << 20               # the real file is ~180 KB
WITHHELD = 'withheld_pending_qualification'
CATEGORY_QUALIFIED = 'available_category_qualified'
QUALIFICATION_DECISION = 'the release category-scorer qualification is authoritative'
STALE_DECISION = '; the stale native qualification receipt is accepted knowingly'
# Accepted native qualification blockers, per task (D1.3's native report has none).
ACCEPTED_NATIVE_BLOCKERS = {'D1.3': (), 'D1.5': ('stale_qualification',)}


def load_category_qualification(published: Path) -> dict | None:
    """``{'sha256', 'data'}`` of ``<published>/package/release/scientific-qualification.json``, or None
    when it is missing, not a regular file, larger than :data:`QUALIFICATION_MAX_BYTES` or not a JSON
    object. Read-only; never raises on a bad file."""
    import hashlib
    import stat
    path = Path(published) / 'package/release' / QUALIFICATION_FILE
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > QUALIFICATION_MAX_BYTES:
            return None
        with open(path, 'rb') as fh:
            data = fh.read(QUALIFICATION_MAX_BYTES + 1)
        if len(data) > QUALIFICATION_MAX_BYTES:
            return None
        value = json.loads(data)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    return {'sha256': hashlib.sha256(data).hexdigest(), 'data': value}


def _qualified_entry(task_id: str, qualification) -> dict | None:
    """The ``tasks[task_id]`` entry when the file is ``qualified`` and every one of the entry's
    (non-empty) ``checks`` has ``passed is True``; anything missing or malformed -> None."""
    if not isinstance(qualification, dict) or not isinstance(qualification.get('sha256'), str):
        return None
    data = qualification.get('data')
    if not isinstance(data, dict) or data.get('status') != 'qualified':
        return None
    if not isinstance(data.get('version'), str) or not data['version']:
        return None
    tasks = data.get('tasks')
    entry = tasks.get(task_id) if isinstance(tasks, dict) else None
    if not isinstance(entry, dict):
        return None
    if not isinstance(entry.get('scope'), str) or not entry['scope']:
        return None
    if not isinstance(entry.get('category_policy_sha256'), str) or not entry['category_policy_sha256']:
        return None
    checks = entry.get('checks')
    if not isinstance(checks, dict) or not checks:
        return None
    if not all(isinstance(c, dict) and c.get('passed') is True for c in checks.values()):
        return None
    return entry


def _category_basis(task_id: str, raw: dict, qualification) -> dict | None:
    """``score_status_basis`` for a withheld native score, or None (keep it withheld)."""
    entry = _qualified_entry(task_id, qualification)
    if entry is None:
        return None
    native = raw.get('qualification')
    native = ({k: native[k] for k in ('ready', 'score_ready', 'blockers') if k in native}
              if isinstance(native, dict) else None)
    blockers = (native or {}).get('blockers') or []
    if not isinstance(blockers, list):
        return None
    accepted = ACCEPTED_NATIVE_BLOCKERS.get(task_id, ())
    if any(b not in accepted for b in blockers):       # only the accepted blockers
        return None
    data = qualification['data']
    basis = {'qualification_file': QUALIFICATION_FILE, 'qualification_version': data['version'],
             'qualification_sha256': qualification['sha256'], 'qualification_status': data['status'],
             'task_scope': entry['scope'], 'category_policy_sha256': entry['category_policy_sha256'],
             'native_status': WITHHELD, 'native_qualification': native, 'decision': QUALIFICATION_DECISION}
    if 'stale_qualification' in blockers:
        basis['accepted_native_blockers'] = ['stale_qualification']
        basis['decision'] += STALE_DECISION
    return basis


# --------------------------------------------------------------------------- report decoding
def assemble(task_id: str, raw: dict, *, cleanup_confirmed: bool, category_qualification: dict | None = None
             ) -> dict:
    """Old consumer (``d1.decode_score_report`` via the adapter projection) plus the score the old
    chain recorded: ``candidate_primary_score`` with its ``primary_score_status``
    (``withheld_pending_qualification`` while the native ``primary_score`` is null).

    ``category_qualification`` (:func:`load_category_qualification` of the release): a withheld
    score whose task the release's category-scorer qualification fully qualifies is recorded as
    ``available_category_qualified`` with a ``score_status_basis``; the score is unchanged."""
    out = d1h.decode_report(task_id, raw, cleanup_confirmed=cleanup_confirmed)
    res = {'status': out['status'], 'decoded_score': out['score'], 'score': None, 'score_status': None,
           'categories': None}
    if out['status'] == 'evaluated':
        cand = raw.get('candidate_primary_score')
        if type(cand) not in (int, float):
            raise ValueError('report lacks candidate_primary_score')
        res['score'] = float(cand)
        res['score_status'] = raw.get('primary_score_status') or (
            WITHHELD if raw.get('primary_score') is None else 'available')
        cats = (raw.get('category_scoring') or {}).get('categories') or {}
        res['categories'] = {k: v.get('contribution_points') for k, v in cats.items()}
        if res['score_status'] == WITHHELD and category_qualification is not None:
            basis = _category_basis(task_id, raw, category_qualification)
            if basis is not None:
                res['score_status'] = CATEGORY_QUALIFIED
                res['score_status_basis'] = basis
    elif out['status'] == 'invalid_submission':
        res['score_status'] = 'invalid_submission'
    return res


def native_invalid(task_id: str, old_stage: str, results: Path) -> dict | None:
    """The old terminal check (``d1_artifact._terminal_invalid``): ``d1-outcome.json`` written by
    ``d1_entry`` after the native judge's exit 3, with its original ``invalid_submission`` report."""
    marker = Path(results) / 'd1-outcome.json'
    if not marker.is_file():
        return None
    from caesrbench.agentpod.evaluate_common import load_report
    proof = load_report(marker, 1 << 20)
    if proof != dict(task_id=task_id, stage_id=old_stage, original_exit_code=3, status=INVALID_EXIT):
        raise ValueError('invalid native outcome marker')
    report = load_report(Path(results) / 'report.json', 1 << 20)
    if (report.get('task_id') != task_id or report.get('status') != INVALID_EXIT
            or not isinstance(report.get('error'), str)):
        raise ValueError('invalid original native failure report')
    return report


# --------------------------------------------------------------------------- development
def _dev_spec(task_id: str, row: NativeRow) -> TaskSpec:
    pub = row.published
    public = d1h.public_dir(task_id, pub)
    runtime = pub / 'runtime'
    resources = Resources(cpu='16', memory='128Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=2,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size=MATERIALS_SIZE)
    materials = d1h.blender_materials(task_id, public, runtime, d1h.override_files(task_id)) + seed_materials()

    def prepare_materials(host_dir: Path) -> list:
        check_budget(task_id, public, 'development', cpu=16, memory_mib=_mib(resources.memory), gpu=resources.gpu)
        rl.prepare_host_files(task_id, runtime, host_dir, launcher=None)
        return [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=False)]

    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=lambda path: d1h.validate_d1(task_id, pub, path),
        evaluation=D1NativeEvaluation(task_id, row),
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes=NOTES[task_id] + ' ' + ACCEPTED_EXPOSURE,
    )


# --------------------------------------------------------------------------- evaluation
@dataclass
class D1NativeEvaluation:
    """The old ``build -> judge_inspect -> judge_align -> judge_render -> judge_score`` chain,
    one fresh offline Pod per stage. Stage builders take host directories so they can be
    checked without a cluster. ``build_gpu``: GPUs of the build Pod (the build never renders)."""
    task_id: str
    row: NativeRow
    build_gpu: int = 0

    @property
    def published(self) -> Path:
        return self.row.published

    @property
    def public(self) -> Path:
        return d1h.public_dir(self.task_id, self.published)

    # ---- shared pieces
    def _resources(self, cpu: int, memory: str, gpu: int) -> Resources:
        return Resources(cpu=str(cpu), memory=memory, workspace='64Gi', ephemeral_storage='4Gi', gpu=gpu,
                         memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                         materials_size=MATERIALS_SIZE)

    def _env(self) -> dict:
        return {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}

    def _base(self, old_stage: str, host: Path) -> list:
        """Blender/vendor/system libraries of the post runtime and the old guest trees of
        ``old_stage`` (``/public`` original, ``/stage/runtime`` with its context file, and
        ``/stage/private`` only where the binding lists references)."""
        tid, pub = self.task_id, self.published
        assets = pub / 'post-runtime'
        host = Path(host)
        static = [m for m in rl.blender_static_mounts(tid, self.public, assets, verify=True) if m.target != '/public']
        rl.prepare_host_files(tid, assets, host, launcher=None)
        out = [Material.from_mount(m) for m in (*static, *rl.blender_host_mounts(host, launcher=False))]
        guest = host / 'guest'
        if guest.exists():
            shutil.rmtree(guest)
        trees = d1h.guest_trees(tid, old_stage, pub, guest)
        runtime_dir, runtime_manifest = trees['/stage/runtime']
        (runtime_dir / CONTEXT).write_bytes(context_bytes(tid, old_stage))
        runtime_manifest[CONTEXT] = sha256_file(runtime_dir / CONTEXT)
        for root, (d, manifest) in sorted(trees.items()):
            out.append(Material.dir(d, root, manifest=dict(manifest)))
        return out

    def _stage(self, name: str, host: Path, inputs: dict, *, cpu: int, memory: str, gpu: int, seconds: float,
               outputs: list, output_root: str, suffixes: tuple, max_bytes: int, warmup: bool = False):
        from caesrbench.agentpod.evaluate_common import Stage
        old = OLD_STAGE[name]
        mats = [*self._base(old, Path(host)),
                # the frozen submission is data: delivered byte for byte (also a __pycache__
                # directory its sealed submission.json lists); other stage inputs as usual
                *(Material(target, (rl.Source('dir', Path(src),
                                              keep_pycache=target == '/stage/submission'),),
                           name='in-' + target.rsplit('/', 1)[-1])
                  for target, src in inputs.items())]
        warm = {}
        if warmup:
            mats += seed_materials()
            warm = dict(warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)], warmup_timeout_sec=1200,
                        warmup_files={'warmup_blender.py': self.published / 'post-runtime/stages' / old
                                      / 'warmup_blender.py'})
        return Stage(name=name, argv=stage_argv(self.task_id, old, cpu), materials=mats,
                     resources=self._resources(cpu, memory, gpu), seconds=seconds, outputs=outputs,
                     output_root=output_root, env=self._env(), cwd='/work', output_suffixes=suffixes,
                     output_max_bytes=max_bytes, materials_size=MATERIALS_SIZE, **warm)

    def check_budgets(self) -> None:
        tid, pub = self.task_id, self.public
        check_budget(tid, pub, 'build', cpu=4, memory_mib=_mib(self.row.build_memory), gpu=None, seconds=300)
        for s in ('judge_inspect', 'judge_align', 'judge_render', 'judge_score'):
            check_budget(tid, pub, s, cpu=16, memory_mib=131072, gpu=None, seconds=self.row.judge_seconds)

    # ---- the five stages (host directories in, Stage out)
    def build_stage(self, submission: Path, host: Path):
        """Opens the agent's ``.blend``; no private data. Writes ``capture.json`` + frozen ``scene.blend``."""
        return self._stage('build', host, {'/stage/submission': submission}, cpu=4, memory=self.row.build_memory,
                           gpu=self.build_gpu, seconds=300, outputs=['results/'], output_root='/work',
                           suffixes=('.json', '.blend'), max_bytes=SUBMISSION_MAX_BYTES, warmup=self.build_gpu > 0)

    def inspect_stage(self, build_out: Path, host: Path):
        """Opens the frozen ``scene.blend``; no private data. Writes ``receipt.json``, ``geometry.npz``."""
        return self._stage('inspect', host, {'/stage/capture': build_out}, cpu=16, memory='128Gi', gpu=0,
                           seconds=self.row.judge_seconds, outputs=['results/'], output_root='/work',
                           suffixes=('.json', '.npz'), max_bytes=1 << 30)

    def align_stage(self, inspect_out: Path, host: Path):
        """Holds references, opens no ``.blend``. Writes ``alignment.json``, ``query/job.json``
        (or the native ``invalid_submission`` report + ``d1-outcome.json``)."""
        return self._stage('align', host, {'/stage/capture': inspect_out}, cpu=16, memory='128Gi', gpu=0,
                           seconds=self.row.judge_seconds, outputs=['results/'], output_root='/work',
                           suffixes=('.json',), max_bytes=64 << 20)

    def render_stage(self, build_out: Path, query_dir: Path, host: Path):
        """Opens the frozen ``scene.blend``; no private data; only the ``query/`` directory of the
        align output. Two GPUs with the untimed judge_render warmup. Writes ``receipt.json`` and
        the renders (D1.5: 20 npz of up to ~37 MB + 4 PNG)."""
        if Path(query_dir).name != 'query':
            raise ValueError('render receives only the query/ directory of the align output')
        return self._stage('render', host, {'/stage/capture': build_out, '/stage/query': query_dir}, cpu=16,
                           memory='128Gi', gpu=2, seconds=self.row.judge_seconds, outputs=['results/'],
                           output_root='/work', suffixes=('.json', '.png', '.npz'), max_bytes=2 << 30,
                           warmup=True)

    def score_stage(self, render_out: Path, align_out: Path, host: Path):
        """Holds references, opens no ``.blend``. Only ``report.json`` is copied out."""
        return self._stage('score', host, {'/stage/capture': render_out, '/stage/plan': align_out}, cpu=16,
                           memory='128Gi', gpu=0, seconds=self.row.judge_seconds, outputs=['report.json'],
                           output_root='/work/results', suffixes=('.json',), max_bytes=16 << 20)

    # ---- the chain
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.evaluate_common import _utc, _write, copy_tree_bounded, load_report, run_stages
        from caesrbench.agentpod.tasks import c1_outcomes as co
        tid = self.task_id
        decided = None
        if cases not in (None, [], [CASE], [tid]):
            raise ValueError(f'{tid} has one case ({CASE})')
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        budget = float(self.row.judge_seconds)
        overview: dict = {'task': tid, 'case': CASE, 'start_utc': _utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'score_status': None, 'status': None, 'published': str(self.published),
                          'build_gpu': self.build_gpu, 'judge_budget_seconds': budget, 'judge_seconds_used': 0.0,
                          'stages': {}, 'seconds': {}, 'warmup_seconds': {}}
        case = None

        def finish(status, res, raw):
            nonlocal case
            score = (res or {}).get('score')
            case = {'task_id': tid, 'case_id': CASE, 'status': status, 'metric': METRIC,
                    'scores': {METRIC: {'value': (res or {}).get('decoded_score'), 'unit': 'points [0,100]'}},
                    'candidate_primary_score': score, 'score_status': (res or {}).get('score_status'),
                    'categories': (res or {}).get('categories'),
                    'cleanup_confirmed': overview['cleanup_all_gone'], 'raw_report': raw}
            overview.update(status=status, score=score, score_status=(res or {}).get('score_status'),
                            categories=(res or {}).get('categories'),
                            ok=overview['cleanup_all_gone'] and status in ('evaluated', 'invalid_submission'))

        async def run_one(stage, judge: bool):
            shared = None
            if judge:
                shared = budget - overview['judge_seconds_used']
                if shared <= 0:
                    raise TimeoutError(f'judge budget exhausted before {stage.name}')
            res = await run_stages([stage], run_dir / stage.name, shared_seconds=shared, order_id=order_id,
                                   kube=kube)
            rec = res['stages'].get(stage.name) or {}
            overview['stages'][stage.name] = {k: res.get(k) for k in ('ok', 'error', 'reason', 'cleanup_all_gone',
                                                                     'seconds_used', 'shared_seconds', 'run_id')}
            overview['stages'][stage.name].update(pod=rec.get('pod'), uid=rec.get('uid'),
                                                  exit_code=(rec.get('run') or {}).get('exit_code'),
                                                  timed_out=(rec.get('run') or {}).get('timed_out'))
            overview['cleanup_all_gone'] &= bool(res['cleanup_all_gone'])
            overview['seconds'][stage.name] = (rec.get('run') or {}).get('seconds')
            if rec.get('warmup'):
                overview['warmup_seconds'][stage.name] = rec['warmup'].get('seconds')
            if judge:
                overview['judge_seconds_used'] = round(overview['judge_seconds_used'] + float(res['seconds_used']), 3)
            return res, rec

        try:
            self.check_budgets()
            sub = run_dir / 'inputs/submission'
            files = copy_tree_bounded(Path(submission_dir), sub, SUBMISSION_MAX_BYTES)
            valid, reason = d1h.validate_d1(tid, self.published, sub)
            _write(run_dir / 'inputs.json', {'submission_source': str(Path(submission_dir).resolve()),
                                             'submission_sha256': files, 'validation': [valid, reason],
                                             'published': str(self.published)})
            host = run_dir / 'host'
            if not valid:                              # the old submit gate would have rejected it
                decided = co.validation_rejected(reason)
                finish(INVALID_EXIT, None, {'validation_error': reason})
                raise _Done
            from caesrbench.agentpod.tasks.c1_outcomes import missing_files, terminal, untrusted_output_rejected

            def rejected(stage_id, res, out_dir=None, names=()):
                """Untrusted stage (opens a .blend): outputs refused/rejected -> invalid_submission."""
                nonlocal decided
                why = (untrusted_output_rejected(res, stage_id) if not res['ok']
                       else missing_files(out_dir, names) if names else None)
                if why:
                    decided = co.output_rejected(stage_id, why)
                    overview['controller_terminal'] = terminal(stage_id, why)
                    finish(INVALID_EXIT, None, {'controller_terminal': overview['controller_terminal']})
                    raise _Done
            # 1. build (own 300 s)
            res, rec = await run_one(self.build_stage(sub, host / 'build'), judge=False)
            if not res['ok']:
                if rec.get('reason') in ('command_failed', 'time_limit') and rec.get('run'):
                    # c1_native_backend: build exit != 0 -> candidate_failed -> invalid_submission
                    decided = co.stage_command_failed('build', rec)
                    finish(INVALID_EXIT, None, {'controller_terminal': {
                        'reason': 'build_candidate_failed', 'stage_id': 'build'},
                        'execution_evidence': {k: rec['run'].get(k) for k in
                                               ('exit_code', 'seconds', 'timed_out', 'stdout_tail')}})
                    raise _Done
                rejected('build', res)
                raise RuntimeError(f'build stage failed: {res.get("error")}')
            build_out = Path(res['outputs']['build']) / 'results'
            rejected('build', res, build_out, ('capture.json', 'scene.blend'))
            # 2. inspect (untrusted: opens the frozen scene.blend)
            res, rec = await run_one(self.inspect_stage(build_out, host / 'inspect'), judge=True)
            if not res['ok']:
                rejected('inspect', res)
                raise RuntimeError(f'inspect stage failed: {res.get("error")}')
            inspect_out = Path(res['outputs']['inspect']) / 'results'
            # 3. align
            res, rec = await run_one(self.align_stage(inspect_out, host / 'align'), judge=True)
            if not res['ok']:
                raise RuntimeError(f'align stage failed: {res.get("error")}')
            align_out = Path(res['outputs']['align']) / 'results'
            raw = native_invalid(tid, 'judge_align', align_out)
            if raw is not None:
                shutil.copyfile(align_out / 'report.json', run_dir / 'report.json')
                decided = co.scorer_declared_invalid('align', raw)     # native exit 3 + d1-outcome.json
                finish(INVALID_EXIT, None, raw)
                raise _Done
            for n in ('alignment.json', 'query/job.json'):
                if not (align_out / n).is_file():
                    raise RuntimeError(f'align completed without {n}')
            # 4. render: build output and ONLY align's query/
            res, rec = await run_one(self.render_stage(build_out, align_out / 'query', host / 'render'), judge=True)
            if not res['ok']:
                rejected('render', res)                  # untrusted: opens the frozen scene.blend
                raise RuntimeError(f'render stage failed: {res.get("error")}')
            render_out = Path(res['outputs']['render']) / 'results'
            # 5. score
            res, rec = await run_one(self.score_stage(render_out, align_out, host / 'score'), judge=True)
            if not res['ok']:
                raise RuntimeError(f'score stage failed: {res.get("error")}')
            report_path = Path(res['outputs']['score']) / 'report.json'
            raw = load_report(report_path)
            shutil.copyfile(report_path, run_dir / 'report.json')
            overview['report_sha256'] = sha256_file(run_dir / 'report.json')
            out = assemble(tid, raw, cleanup_confirmed=overview['cleanup_all_gone'],
                           category_qualification=load_category_qualification(self.published))
            finish(out['status'], out, {'report': 'report.json'})
            if out.get('score_status_basis'):          # next to score_status (run.json, case_report.json)
                overview['score_status_basis'] = case['score_status_basis'] = out['score_status_basis']
            if out['status'] == 'invalid_submission':
                decided = co.scorer_declared_invalid('score', raw, 'score report artifact_valid false')
            elif out['status'] == 'infrastructure_error':
                decided = co.outcome('error', co.ERROR_KIND, 'score: cleanup not confirmed')
            else:                                      # score_status keeps e.g. withheld_pending_qualification
                decided = co.outcome('evaluated')
                if out['status'] != 'evaluated':
                    overview['score_status'] = out['status']
        except _Done:
            pass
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


class _Done(Exception):
    """The case ended early with a result (not an error)."""


NOTES = {
    'D1.3': 'Development spec unit-tested; evaluation of the old accepted submission run on the cluster.',
    'D1.5': 'Spec and stage list unit-tested only; not run on the cluster.',
}


def d13() -> TaskSpec:
    return _dev_spec('D1.3', ROWS['D1.3'])


def d15() -> TaskSpec:
    return _dev_spec('D1.5', ROWS['D1.5'])


TASKS_NATIVE = {'D1.3': d13, 'D1.5': d15}
