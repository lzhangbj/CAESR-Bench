"""D6 task family (D6.4: development and evaluation).

Sources: the prepared D6.4 tree (read-only), as used by
``evaluate_c2.TASKS['D6.4']``. The development runtime is the post runtime:
``/opt/python``, ``/opt/lib`` and the D6.4 extra at ``/opt/share``, plus ``/public`` with
text overrides for the new harness (``tasks/overrides/D6.4``).

Launchers (``/opt/caesrbench/runtime/bin``): ``ordinary-exec`` is the evaluation's own
launcher (same bytes for the development CPU count); ``python3``/``python`` run
``/opt/python/bin/python`` under it, so only Python processes get the runtime environment
(its ``LD_LIBRARY_PATH`` contains ``/opt/lib``, which ships its own libc); the agent's
shell and CLI never get it.

Evaluation: per case an execution Pod and a scoring Pod with the recorded
``invocations.json`` rows. ``--submission`` is either the old accepted directory
(``acceptance.json`` + ``artifact/``; unchanged path) or an accepted submission of a new
development run (``<run>/submissions/NN-<mode>``): then an acceptance receipt for those
bytes and a copy of the recorded plan bound to that receipt are written into the
evaluation run directory (same static inputs and argv rows, new submission bytes).
"""
from __future__ import annotations

import sys as _sys

# C2 task code imports checker modules from read-only package trees. Never let this
# process write __pycache__ there, whoever runs it and with whatever flags.
_sys.dont_write_bytecode = True

import asyncio
import contextlib
import json
import os
import time
from dataclasses import dataclass, replace
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D6.4'
OVERRIDE_FILES = ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'budget.json',
                  'TASK_DETAILS.md', 'contract.json', 'task_contract.json',   # old-harness statements
                  'demos/README.txt')
# demos/README.txt does not name the reference's
# engine. The same bytes reach the evaluation execution Pod, whose /public is staged from the recorded
# invocation row with per-file sha256 pins: for exactly these files the row's pin (= the frozen base sha256,
# checked) is replaced by the task-local expected sha256 of the override; every other pin is unchanged.
EXECUTION_PUBLIC_OVERRIDES = {'D6.4': {'demos/README.txt': (
    '2860a529ee8e8ffe0b413e6226d81d7f979dbd22470c4bc6c2fe2d21d3d542dc',      # frozen base
    'd4c6203bb73bdbd8b105b40cbdb09da026d27804b03c9ce134670042339a8909')}}    # override
# D6.4 scale: files that state the metric scale (tasks/c2_scales.py D6.4 entry;
# written by scripts/update_d6_scale_texts.py). Development /public only; not in
# EXECUTION_PUBLIC_OVERRIDES (the evaluation execution Pod keeps the frozen files).
D64_SCALE_TEXT_OVERRIDES = ('METRIC.md', 'metric_config.json')
OVERRIDE_FILES = OVERRIDE_FILES + tuple(n for n in D64_SCALE_TEXT_OVERRIDES if n not in OVERRIDE_FILES)
PYTHON_LAUNCHER = f'#!/bin/sh\nexec {RUNTIME_BIN}/ordinary-exec /opt/python/bin/python "$@"\n'.encode()


def development_launchers(rootfs: Path, cpu_cores: int, task_id: str = 'D6.4') -> dict:
    """``{name: bytes}`` of the development runtime bin."""
    from caesrbench.agentpod import evaluate_c2
    return {'ordinary-exec': evaluate_c2.launcher_script(task_id, Path(rootfs), int(cpu_cores)).encode(),
            'python3': PYTHON_LAUNCHER, 'python': PYTHON_LAUNCHER}


# --------------------------------------------------------------------------- submit-time checks
# The submit-time check options of the C2 tasks (TaskSpec.submission_python / submission_check; bytecode is dropped at
# copy-out, the default). Interpreters are called as ``<path> -I -B -S``; each value was measured in a
# fake-agent development Pod: the real binary starts there and reports the evaluation's version.
PY312 = '/opt/python/bin/python'         # CPython 3.12.7 of every C2 runtime except D6.2 and D6.5
WARN_FILES = ['**/*.py']                 # deeper files (vendored packages): a syntax error is a warning only
ENTRY_CHECK = 'wb-entry-check.py'        # shipped in RUNTIME_BIN (read-only material) for the command-entry tasks
ENTRY_CHECK_SCRIPT = r'''"""Submit-time check: compile the Python entry file(s) that the command of
/work/submission/submission.json names inside the submission. Standard library only.

    <task interpreter> -I -B -S wb-entry-check.py [ROOT]      (ROOT default /work/submission)

Nothing is imported or executed and nothing is written: each named file is read and compile()d in
memory. Exit 0: every named entry compiles, or the command names no .py file inside the submission,
or submission.json is absent or not a command (the format check reports that). Exit 1: a named
entry does not compile; one line ``path:line: Type: message`` per file (path relative to ROOT).
"""
import json
import os
import posixpath
import stat
import sys

PREFIXES = ('/work/submission/', '/submission/', '/stage/submission/')
MAX_BYTES = 4 << 20


def entries(argv):
    """Relative paths (inside the submission) of the ``.py`` arguments of the command."""
    out = []
    for a in argv:
        if not isinstance(a, str) or not a.endswith('.py'):
            continue
        rel = next((a[len(p):] for p in PREFIXES if a.startswith(p)), None)
        if rel is None:
            if a.startswith('/'):
                continue                    # an absolute path outside the submission
            rel = a[len('submission/'):] if a.startswith('submission/') else a
        rel = posixpath.normpath(rel)
        if rel in ('.', '..') or rel.startswith('../') or rel.startswith('/'):
            continue
        if rel not in out:
            out.append(rel)
    return out


def read(root, rel):
    """The file's bytes, or None when it is not a regular file inside ROOT (links are not followed)."""
    path = os.path.join(root, rel)
    real_root = os.path.realpath(root)
    if os.path.commonpath([os.path.realpath(path), real_root]) != real_root:
        return None
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as fh:
            return fh.read(MAX_BYTES + 1)
    except OSError:
        return None


def main(argv):
    root = argv[0] if argv else '/work/submission'
    try:
        with open(os.path.join(root, 'submission.json'), 'rb') as fh:
            command = json.loads(fh.read(1 << 20)).get('command')
    except (OSError, ValueError, AttributeError):
        print('entry syntax check: no readable submission.json command; nothing to check')
        return 0
    if not isinstance(command, list):
        print('entry syntax check: submission.json has no command list; nothing to check')
        return 0
    checked, bad = [], []
    for rel in entries(command):
        data = read(root, rel)
        if data is None:
            continue                        # not a file of the submission
        checked.append(rel)
        if len(data) > MAX_BYTES:
            bad.append('%s: TooLarge: file larger than %d bytes' % (rel, MAX_BYTES))
            continue
        try:
            compile(data, rel, 'exec', dont_inherit=True)
        except (SyntaxError, ValueError, UnicodeError, OverflowError, RecursionError, MemoryError) as exc:
            line = getattr(exc, 'lineno', None)
            msg = ' '.join(str(getattr(exc, 'msg', None) or exc or type(exc).__name__).split())[:300]
            bad.append('%s%s: %s: %s' % (rel, ':%d' % line if isinstance(line, int) else '', type(exc).__name__,
                                         msg))
    if bad:
        print('entry syntax check FAILED: %d of %d entry file(s) named in submission.json do not compile'
              % (len(bad), len(checked)))
        for b in bad:
            print(b)
        return 1
    print('entry syntax check passed: %s' % (', '.join(checked) if checked
                                              else 'the command names no .py file inside the submission'))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
'''


def entry_check_files() -> dict:
    """``{name: bytes}`` added to the runtime bin of a command-entry task (the entry-check script)."""
    return {ENTRY_CHECK: ENTRY_CHECK_SCRIPT.encode()}


def command_entry_checks(interpreter: str = PY312) -> dict:
    """TaskSpec keyword arguments of a task whose entry is the argv of ``submission.json`` (D4.1, D4.2,
    D4.4, D4.5, D5.1, D5.3, D6.1, D6.4): top-level ``*.py`` must compile, deeper ones only warn, and a
    hook compiles the ``.py`` file(s) the argv names inside the submission (wherever they sit)."""
    return {'submission_python': {'interpreter': interpreter, 'files': ['*.py'], 'warn_files': list(WARN_FILES)},
            'submission_check': {'argv': [interpreter, '-I', '-B', '-S', f'{RUNTIME_BIN}/{ENTRY_CHECK}'],
                                 'name': 'entry syntax', 'timeout_sec': 60}}


def fixed_entry_python(interpreter: str, *entries: str) -> dict:
    """``submission_python`` of a task with fixed entry file(s): those and the top level must compile,
    deeper files only warn."""
    return {'interpreter': interpreter, 'files': [*entries, '*.py'], 'warn_files': list(WARN_FILES)}


# --------------------------------------------------------------------------- evaluation glue
def accepted_run_submission(path: Path) -> Path:
    """A new development run's accepted submission: ``<run>/submissions/NN-<mode>`` named
    by the run's ``result.json`` as its valid final submission, or a bare submission directory (a copy of
    one, as the public ``evaluate --submission <dir>`` takes it): not below a ``submissions/`` directory
    and not inside a run directory (no ``result.json`` next to it)."""
    path = Path(path).resolve()
    result_file = path.parent.parent / 'result.json'
    if (path.is_dir() and path.parent.name != 'submissions' and not (path.parent / 'result.json').exists()
            and not (path / 'result.json').exists()):
        return path
    if path.parent.name != 'submissions' or not result_file.is_file():
        raise ValueError(f'{path} is neither an accepted directory (acceptance.json + artifact/) '
                         'nor <run>/submissions/NN-<mode> of a development run')
    sub = json.loads(result_file.read_bytes()).get('submission') or {}
    if sub.get('valid') is not True or sub.get('path') != f'submissions/{path.name}':
        raise ValueError(f'{path} is not the accepted submission of its run (result.json)')
    return path


def bind_new_submission(task, submission: Path, out_dir: Path):
    """Write ``out_dir/accepted/{artifact/, acceptance.json}`` for the new bytes and
    ``out_dir/invocations.json`` (the recorded rows, bound to that receipt); return the task
    with ``accepted`` and ``invocations`` pointing there."""
    from caesrbench.agentpod.evaluate_common import copy_tree_bounded, sha256_file
    from caesrbench.harbor.schema import canonical_bytes, digest
    old = json.loads((task.path('accepted') / 'acceptance.json').read_bytes())
    invocations = json.loads(task.path('invocations').read_bytes())
    if invocations['accepted_receipt_sha256'] != sha256_file(task.path('accepted') / 'acceptance.json'):
        raise ValueError('recorded invocations do not belong to the recorded acceptance')
    artifact = Path(out_dir) / 'accepted' / 'artifact'
    files = copy_tree_bounded(submission, artifact, old['limits']['max_bytes'])
    metadata = {}
    for rel in sorted(files):
        bits = (Path(submission) / rel).stat().st_mode & 0o111
        os.chmod(artifact / rel, 0o444 | (bits & 0o555))
        metadata[rel] = {'executable_bits': bits, 'kind': 'file'}
    rf = Path(submission).parent.parent / 'result.json'
    bare = Path(submission).parent.name != 'submissions' or not rf.is_file()
    result = {} if bare else json.loads(rf.read_bytes())       # a bare submission directory: no run record
    receipt = {k: old[k] for k in ('schema_version', 'task_id', 'profile_sha256', 'binding_sha256',
                                   'limits', 'limit_semantics', 'transfer_protection')}
    receipt.update(files=[{'path': p, 'sha256': s} for p, s in sorted(files.items())], inventory_sha256=digest(files),
                   entry_metadata=metadata, accepted_utc=(result.get('submission') or {}).get('utc'),
                   agentpod_source={'submission': str(submission), 'run_id': result.get('run_id'),
                                    'mode': (result.get('submission') or {}).get('mode')})
    receipt_path = Path(out_dir) / 'accepted' / 'acceptance.json'
    receipt_path.write_bytes(canonical_bytes(receipt) + b'\n')
    rebound = dict(invocations, accepted_receipt_sha256=sha256_file(receipt_path),
                   agentpod_rebound_from=invocations['accepted_receipt_sha256'])
    (Path(out_dir) / 'invocations.json').write_bytes(canonical_bytes(rebound) + b'\n')
    return replace(task, sources={**task.sources, 'accepted': str(receipt_path.parent),
                                  'invocations': str(Path(out_dir) / 'invocations.json')})


def execution_public_overrides(task_id: str, row: dict) -> dict:
    """Copy of an execution row whose ``/public`` files listed in :data:`EXECUTION_PUBLIC_OVERRIDES` are
    read from ``tasks/overrides/<task>/<rel>`` and pinned to the override's expected sha256.
    Refused unless the row pins the frozen base sha256 at the frozen package path;
    ``evaluate_c2.stage_static`` then verifies the copied bytes against the new pin. Other rows unchanged."""
    import copy
    table = EXECUTION_PUBLIC_OVERRIDES.get(task_id)
    if not table:
        return row
    row = copy.deepcopy(row)
    shas = {f['path']: f for f in row['inputs']}
    odir = Path(__file__).resolve().parent / 'overrides' / task_id
    for rel, (base_sha, new_sha) in table.items():
        hits = [i for i in row['data_plan']['inputs'] if i['source'] == 'static' and i['guest_path'] == f'/public/{rel}']
        if len(hits) != 1 or hits[0]['path'] != f'harbor_public/{task_id}/{rel}':
            raise ValueError(f'{task_id}: execution row has no single frozen /public/{rel}')
        entry = shas[hits[0]['path']]
        if entry['sha256'] != base_sha:
            raise ValueError(f'{task_id}: /public/{rel} pin differs from the frozen base sha256')
        src = odir / rel
        if src.is_symlink() or not src.is_file():
            raise ValueError(f'{task_id}: override {rel} is not a regular file')
        hits[0]['path'] = entry['path'] = str(src)          # absolute: stage_static's package_root / path
        entry['sha256'] = new_sha
    return row


LEGACY_MAX_PODS = 3        # evaluate_c2.evaluate's former default


def case_limited_evaluation(task, run_dir: Path, *, order_id: str, kube, parallel: int | None):
    """``evaluate_c2.Evaluation`` with at most ``parallel`` cases in flight.

    The public class already gathers every case at once and bounds the Pods alive with
    ``max_pods`` (formerly 3). Here a case semaphore bounds the cases and ``max_pods``
    is ``parallel`` (a case holds at most one Pod at a time: execution, then judge), so
    ``parallel == 1`` evaluates one case after the other. ``parallel is None`` (neither
    ``$CAESRBENCH_C2_PARALLEL_CASES`` nor the keyword given): the old behaviour exactly, every case
    gathered at once, no case semaphore, ``max_pods`` = :data:`LEGACY_MAX_PODS`. Shared per run, read-only while cases run:
    the submission copy, launcher dirs, the host store (filled synchronously); ``uids``,
    ``cleanups`` and ``phases.jsonl`` are appended to; Pod names carry the case index. ``run.json``
    gets the parallelism, per-case start/end times, peak Pods/GPUs and the peak RSS."""
    from caesrbench.agentpod import evaluate_c2
    from caesrbench.agentpod.evaluate_common import _utc, _write
    from caesrbench.agentpod.tasks.c2_stages import PodGauge, host_process

    class CaseLimited(evaluate_c2.Evaluation):
        def __init__(self):
            self.max_pods = parallel if parallel is not None else LEGACY_MAX_PODS
            super().__init__(task, run_dir, order_id=order_id, kube=kube, max_pods=self.max_pods)
            self.case_slots = asyncio.Semaphore(parallel) if parallel is not None else contextlib.nullcontext()
            self.gauge = PodGauge()
            self.pod_gpus: dict = {}
            self.case_times: dict = {}
            self.live = {'now': 0, 'peak': 0}

        async def case(self, idx: int, case: str, rows: dict) -> dict:
            async with self.case_slots:
                self.live['now'] += 1
                self.live['peak'] = max(self.live['peak'], self.live['now'])
                start, t = _utc(), time.monotonic()
                try:
                    if task.task_id in EXECUTION_PUBLIC_OVERRIDES:
                        rows = dict(rows, execution=execution_public_overrides(task.task_id, rows['execution']))
                    return await super().case(idx, case, rows)
                finally:
                    self.live['now'] -= 1
                    self.case_times[case] = {'start_utc': start, 'end_utc': _utc(),
                                             'seconds': round(time.monotonic() - t, 3)}

        async def pod(self, *, label: str, mounts, res: dict, stage: str, env_holder: dict | None = None):
            gpus = int(res.get('gpu') or 0)
            g = self.gauge.hold(1, gpus)
            g.__enter__()                       # held until stop() confirmed the deletion
            try:
                out = await super().pod(label=label, mounts=mounts, res=res, stage=stage, env_holder=env_holder)
            except BaseException:
                if env_holder is None or env_holder.get('env') is None:     # nothing for stop() to delete
                    g.__exit__(None, None, None)
                else:
                    self.pod_gpus[label] = g
                raise
            self.pod_gpus[label] = g
            return out

        async def stop(self, env, label: str) -> dict:
            try:
                return await super().stop(env, label)
            finally:
                g = self.pod_gpus.pop(label, None)
                if g is not None:
                    g.__exit__(None, None, None)

        async def run(self, cases) -> dict:
            out = await super().run(cases)
            out['parallel'] = {'parallel_cases': parallel, 'cases_in_flight_peak': self.live['peak'],
                               'case_times': {c: self.case_times[c] for c in cases if c in self.case_times},
                               'peak_alive': dict(self.gauge.record(), method='Pods from before the create call '
                                                  'until stop() confirmed deletion (upper bound)'),
                               'max_pods': self.max_pods}
            if parallel is None:
                out['parallel']['legacy_default_max_pods'] = LEGACY_MAX_PODS
            out['host_process'] = host_process()
            _write(self.run_dir / 'run.json', out)
            return out

    return CaseLimited()


async def evaluate_accepted(task_id: str, run_dir: Path, *, cases, order_id: str, kube, accepted: Path,
                            parallel: int | None):
    """``evaluate_c2.evaluate`` (old accepted directory) on :func:`case_limited_evaluation`."""
    from caesrbench.agentpod import evaluate_c2
    from caesrbench.agentpod.backend import get_backend
    task = replace(evaluate_c2.TASKS[task_id], sources={**evaluate_c2.TASKS[task_id].sources,
                                                        'accepted': str(Path(accepted).resolve())})
    run_dir = Path(run_dir).resolve()
    if (run_dir / 'run.json').exists() or (run_dir / 'phases.jsonl').exists():
        raise FileExistsError(f'{run_dir} already holds a run')
    run_dir.mkdir(parents=True, exist_ok=True)
    if cases is None:
        cases = evaluate_c2.corpus_order(json.loads(task.path('static_input').read_bytes())['binding'],
                                         json.loads(task.path('invocations').read_bytes()))  # every case
    for c in cases:
        if not evaluate_c2._CASE.fullmatch(c):
            raise ValueError(f'bad case id {c!r}')
    ev = case_limited_evaluation(task, run_dir, order_id=order_id, kube=kube or get_backend(), parallel=parallel)
    return await ev.run(list(cases))


@dataclass
class C2Evaluation:
    task_id: str

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        """``submission_dir``: the old accepted directory or a new run's accepted submission
        (module docstring); ``cases`` default: every case in corpus order. ``parallel_cases``
        (else ``$CAESRBENCH_C2_PARALLEL_CASES``): cases in flight; neither given: the
        old behaviour (all cases gathered, at most 3 Pods)."""
        from caesrbench.agentpod.tasks.c2_stages import PARALLEL_ENV, resolve_parallel
        if parallel_cases is None and os.environ.get(PARALLEL_ENV) is None:
            parallel = None                              # legacy default
        else:
            parallel = resolve_parallel(parallel_cases)  # refused before anything is created
        submission_dir = Path(submission_dir)
        if (submission_dir / 'acceptance.json').is_file() and (submission_dir / 'artifact').is_dir():
            out = await evaluate_accepted(self.task_id, Path(run_dir), cases=cases, order_id=order_id, kube=kube,
                                          accepted=submission_dir, parallel=parallel)
        else:
            out = await self._evaluate_new(accepted_run_submission(submission_dir), Path(run_dir), cases,
                                           order_id, kube, parallel)
        results = out.get('results') or {}
        out['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'score_percent', 'report_sha256', 'error')}
                              | {'byte_identical_to_old': (r.get('comparison') or {}).get('byte_identical')}
                              for c, r in results.items()}
        scores = [r.get('score_percent') for r in results.values()]
        out['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        return out

    async def _evaluate_new(self, submission: Path, run_dir: Path, cases, order_id, kube,
                            parallel: int | None = None) -> dict:
        from caesrbench.agentpod import evaluate_c2
        from caesrbench.agentpod.backend import get_backend
        run_dir = run_dir.resolve()
        if (run_dir / 'run.json').exists() or (run_dir / 'phases.jsonl').exists():
            raise FileExistsError(f'{run_dir} already holds a run')
        run_dir.mkdir(parents=True, exist_ok=True)
        task = bind_new_submission(evaluate_c2.TASKS[self.task_id], submission, run_dir / 'new-submission')
        if cases is None:
            cases = evaluate_c2.corpus_order(json.loads(task.path('static_input').read_bytes())['binding'],
                                             json.loads(task.path('invocations').read_bytes()))  # every case
        for c in cases:
            if not evaluate_c2._CASE.fullmatch(c):
                raise ValueError(f'bad case id {c!r}')
        ev = case_limited_evaluation(task, run_dir, order_id=order_id, kube=kube or get_backend(), parallel=parallel)
        return await ev.run(list(cases))


# --------------------------------------------------------------------------- task
def d64() -> TaskSpec:
    from caesrbench.agentpod import evaluate_c2
    t = evaluate_c2.TASKS['D6.4']
    runtime, package = t.path('runtime'), t.path('package')
    profile = json.loads(t.path('static_input').read_bytes())
    entrypoints = profile['binding']['entrypoints']
    dev = next(s for s in profile['profile']['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v['sha256'] for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    materials = [runtime_material(n, target, rel) for n, target, rel in t.runtime_mounts['execution']]
    materials.append(Material.dir(package / 'harbor_public/D6.4', '/public', kind='tree', name='public',
                                  overrides={n: OVERRIDES / n for n in OVERRIDE_FILES}))

    def prepare_materials(host_dir: Path) -> list:
        """``ordinary-exec`` (evaluation bytes, development CPU count) and the Python launchers."""
        budget = json.loads((package / 'harbor_public/D6.4/budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D6.4 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in development_launchers(runtime / 'rootfs', res['cpu_limit']).items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        for n, data in entry_check_files().items():
            (bindir / n).write_bytes(data)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = evaluate_c2.package_check(Path(path), package, entrypoints)
        except (ValueError, OSError, RecursionError) as exc:
            return False, str(exc)
        kind = result.get('kind') if isinstance(result, dict) else None
        return True, f'D6.4 package accepted ({kind or "checked"})'

    env = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id='D6.4',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 '
                      'from /opt/python with the task packages (numpy, scipy, torch, OpenCV, ...) and the task '
                      'environment of /opt/lib and /opt/share, one thread per numerical library unless you set '
                      'otherwise. One H100 GPU is available. `ffmpeg` and `ffprobe` are on PATH.'),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 256},
                                container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=C2Evaluation('D6.4'),
        **command_entry_checks(PY312),
        notes=('Development: post runtime at /opt/python, /opt/lib, /opt/share; launchers in '
               f'{RUNTIME_BIN} (ordinary-exec as in evaluation, python3/python under it); task text overridden '
               'for the new harness. Evaluation verified (N01_x byte-identical). --submission: the old '
               'accepted directory or a new run\'s <run>/submissions/NN-<mode>.'),
    )


# --------------------------------------------------------------------------- D6.1, D6.3
# Evaluation: the shared C2 chain (tasks/c2_stages.py) through tasks/c2_d6.py, replaying the
# recorded invocations.json of the old run; --submission is the plain submission directory.
# Development: the D6.4 pattern (post-runtime execution subtrees, /public with text overrides,
# ordinary-exec from launcher_script for the task and the development CPU count).
LOOP = site_config.C2_LOOP
_PY = ('python', '/opt/python', 'rootfs/opt/python')
_LIB = ('lib', '/opt/lib', 'rootfs/opt/lib')
_SHARE = ('share', '/opt/share', 'rootfs/opt/share')
_VENDOR = ('vendor', '/opt/vendor', 'controller')
_BLENDER = (('blender', '/opt/blender', 'rootfs/opt/blender'),
            ('blendersys', '/opt/blender_system', 'rootfs/opt/blender_system'))
_GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
_DEV_ENV = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
            'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
            'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
OVERRIDE_FILES_BY_TASK = {'D6.1': ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json',
                                   'contract.json', 'task_contract.json'),          # old-harness statements
                          'D6.3': ('TASK.md', 'DEVELOPMENT.md', 'TASK_DETAILS.md', 'budget.json',
                                   'contract.json', 'task_contract.json')}          # old-harness statements
_EVAL_NOTES = {'judge_gpu': 'profile judge algorithm_device CPU; the old judge Pod held an unused H100',
               'capture_check': 'old in-guest nlink==1 check replaced by host copy-out + check_output_files',
               'accepted_inventory': 'judge config accepted_inventory_sha256 = digest of the evaluated '
                                     'submission bytes (host copy), c2_d6.D6InvocationsEvaluation',
               'aggregate': 'per-case decode only; score = mean of the cases run (no 12-case D6 aggregation)'}


def _evaluation(task_id: str, sources: dict, manifest: str, *, runtime_mounts: dict, submission_paths: tuple,
                notes: dict, base: Path = LOOP, **kw):
    from caesrbench.agentpod.tasks.c2_d6 import D6InvocationsEvaluation, decode
    entry = json.loads((base / sources['static_input']).read_bytes())['binding']['entrypoints']
    return D6InvocationsEvaluation(
        task_id=task_id, base=base, sources=sources, runtime_manifest_sha256=manifest,
        runtime_mounts=runtime_mounts, submission_paths={'execution': submission_paths},
        entrypoints={'contract': entry['contract'], 'package_check': entry['package_check']},
        decode=decode, report_name='native.json', stage_gpu={'judge': 0},
        stage_container_env={'execution': dict(_GPU_ENV)},
        notes={**_EVAL_NOTES, **notes}, **kw)


def d63_evaluation():
    pre, ver = 'r24/D6/d63-prepared', 'r24/D6/d63-prepared/tmp/post-draft/run/trials/artifact/verifier/artifact'
    return _evaluation(
        'D6.3', {'package': f'{pre}/publication/package', 'runtime': f'{pre}/publication/post',
                 'static_input': f'{pre}/static-input.json', 'invocations': f'{ver}/invocations.json',
                 'old_cases': ver, 'old_accepted': 'r18/D6/launch-work/prepared/run/accepted'},
        '65e59f7bc50c5ed232cf85df0bc16ec9a412c1d793c2beb11f33807e776dfd74',
        runtime_mounts={'execution': (_PY, _LIB, _SHARE), 'judge': (_PY, _LIB, _SHARE, _VENDOR)},
        submission_paths=('/tmp/submission',), output_suffixes=('.json',),
        precreate_output=('execution',),          # c2_ordinary_worker.execute:97-98 (D6.3, D6.4 only)
        notes={'submission_path': '/tmp/submission (row special input): read-only material nested under '
                                  "the Pod's /tmp (workspace subPath)",
               'scratch_limits': 'old sampled scratch limits (20000 entries, 1 GiB per file, exit 125) dropped '
                                 '(storage bounded by the fixed-size workspace volume)'})


def d61_evaluation():
    pre, ver = 'r25/D6/d61-prepared-v5', 'r25/D6/d61g/cfg/run/trials/artifact/verifier/artifact'
    return _evaluation(
        'D6.1', {'package': f'{pre}/publication/package', 'runtime': f'{pre}/publication/post',
                 'static_input': f'{pre}/static-input.json', 'invocations': f'{ver}/invocations.json',
                 'old_cases': ver, 'old_accepted': 'r25/D6/d61d/cfg/prepared/run/accepted'},
        'af5a73e182adbc7fb9b1169c569af8081c17acc28b998ffdcec3d823b9b76f25',
        runtime_mounts={'execution': (_PY, _LIB, _SHARE, *_BLENDER), 'judge': (_PY, _LIB, _SHARE, _VENDOR)},
        submission_paths=('/work/submission',), output_suffixes=('.json', '.zip'),
        precreate_output=(),                      # stage_rollout.py creates /work/output itself (exist_ok=False)
        static_max_bytes=1 << 30,                 # /public (880 MB incl. /public/sdk) is a static input
        notes={'execution_gpu': 'execution holds 1 H100 (profile)',
               'blender_runner': 'rootfs/opt/blender_runner.py not mounted: no argv, stage code or public '
                                 'file references it and materials are directories, not single files'})


EVALUATIONS = {'D6.1': d61_evaluation, 'D6.3': d63_evaluation}
# The development public_manifest.json lists the sha256 of the
# DELIVERED files (generated). The D6.1 execution
# Pod gets no overrides (frozen files and frozen manifest, consistent); host checks and the judge keep the frozen one.
MANIFEST_OVERRIDES = {'D6.1': ('public_manifest.json',)}
for _task, _names in MANIFEST_OVERRIDES.items():
    OVERRIDE_FILES_BY_TASK[_task] = OVERRIDE_FILES_BY_TASK[_task] + tuple(
        n for n in _names if n not in OVERRIDE_FILES_BY_TASK[_task])
# files that state the metric scale (tasks/c2_scales.py D6 entries; written by
# scripts/update_d6_scale_texts.py). Development /public only; the evaluation execution Pod keeps the frozen files.
SCALE_TEXT_OVERRIDES = {'D6.3': ('METRIC.md', 'metric_config.json'),
                        'D6.1': ('METRIC.md', 'metric_config.json', 'EVALUATION.md', 'evaluation.json')}
for _task, _names in SCALE_TEXT_OVERRIDES.items():
    OVERRIDE_FILES_BY_TASK[_task] = OVERRIDE_FILES_BY_TASK[_task] + tuple(
        n for n in _names if n not in OVERRIDE_FILES_BY_TASK[_task])
_RUNTIME_NOTE = {
    'D6.3': ('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 from '
             '/opt/python with NumPy, SciPy and Numba, Pillow 10.4.0 from /opt/share and the task environment of '
             '/opt/lib, one thread per numerical library unless you set otherwise. Blender 4.5.3 LTS is at '
             '/opt/blender; run it through `python3 /public/scripts/blender.py -- --background ...`. One H100 GPU '
             'is available. `ffmpeg` and `ffprobe` are on PATH.'),
    'D6.1': ('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 from '
             '/opt/python with the task packages and the task environment of /opt/lib, with /public and the '
             'public SDK /public/sdk on PYTHONPATH and 16 threads per numerical library; it is the same launcher '
             'evaluation uses. Blender 4.5.3 is at /opt/blender (it needs `LD_LIBRARY_PATH=/opt/blender_system`). '
             'One H100 GPU is available. `ffmpeg` and `ffprobe` are on PATH.')}
# Extra pieces of the old DEVELOPMENT guest beyond the post runtime: the development runtime
# bundle (rootfs/ copied onto the guest root by artifact_development_transport.C2_WORKER_INSTALL;
# D6.3 only; D6.1's bundle holds only development_worker.py).
COMMAND_ENTRY = ('D6.1',)          # D6.3's entry is process.py (fixed)
DEV_RUNTIME = {'D6.3': ('r24/D6/d63-prepared/publication/development',
                        'f2479a554d085048432f633ccbd40c725aa43a195e8b0e105cb78c8bed31d2bf')}


def development_ordinary_exec(task_id: str, rootfs: Path, cpu_cores: int) -> str:
    """The old DEVELOPMENT guest's ``/usr/bin/ordinary-exec``: the installer text of
    ``artifact_development_transport.c2_installer()`` (D6.3: Blender/opt-share libraries and
    ``PYTHONPATH=/public:/opt/share``; other tasks: identical to the execution launcher), run
    exactly as ``evaluate_c2.launcher_script`` runs the execution installer."""
    import tempfile
    from caesrbench.harbor.artifact_development_transport import c2_installer
    install = c2_installer()
    start, end = install.index("task=m['task_id']"), install.index("p=root/'usr/bin/ordinary-exec'")
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'profile.json').write_text(json.dumps({'cpu_cores': cpu_cores}))
        ns = {'json': json, 'pathlib': __import__('pathlib'), 'root': Path(rootfs), 'm': {'task_id': task_id},
              'base': Path(tmp)}
        exec(compile(install[start:end], 'artifact_development_transport.c2_installer', 'exec'), ns)
    old = 'export PATH=/public:/usr/bin:'
    if ns['script'].count(old) != 1:
        raise ValueError('launcher PATH changed')
    return ns['script'].replace(old, f'export PATH=/public:{RUNTIME_BIN}:/usr/bin:')


def _c2_dev_spec(task_id: str) -> TaskSpec:
    from caesrbench.agentpod import evaluate_c2
    ev = EVALUATIONS[task_id]()
    runtime, package = ev.path('runtime'), ev.path('package')
    si = json.loads(ev.path('static_input').read_bytes())
    dev = next(s for s in si['profile']['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']
    overrides = Path(__file__).resolve().parent / 'overrides' / task_id
    prefix = f'harbor_public/{task_id}/'
    public_manifest = {f['path'][len(prefix):]: f['sha256'] for f in si['binding']['public_files']
                       if f['path'].startswith(prefix)}

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v['sha256'] for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    materials = [runtime_material(n, t, rel) for n, t, rel in ev.runtime_mounts['execution']]
    if task_id in DEV_RUNTIME:
        from caesrbench.agentpod.evaluate_common import sha256_file
        from caesrbench.agentpod.runtime_layout import Source
        rel_dev, want = DEV_RUNTIME[task_id]
        dev_root = LOOP / rel_dev
        if sha256_file(dev_root / 'runtime_manifest.json') != want:
            raise ValueError(f'{task_id} development runtime manifest changed')
        dev_manifest = json.loads((dev_root / 'runtime_manifest.json').read_bytes())
        if dev_manifest['base_runtime']['manifest']['sha256'] != ev.runtime_manifest_sha256:
            raise ValueError(f'{task_id} development runtime is built on another post runtime')
        dev_files = {k: v for k, v in dev_manifest['files'].items() if k.startswith('rootfs/')}
        tops = sorted({k.split('/')[2] for k in dev_files})            # blender, blender-system-libs, share
        for top in tops:
            target, rel = f'/opt/{top}', f'rootfs/opt/{top}'
            extra = {str(dev_root / k): v for k, v in dev_files.items() if k.startswith(rel + '/')}
            same = [i for i, m in enumerate(materials) if m.target == target]
            if same:          # merged onto the post subtree, as the old installer copied it (no collisions)
                i = same[0]
                base_rel = next(r for _, t, r in ev.runtime_mounts['execution'] if t == target)
                base = {str(runtime / base_rel / k): v for k, v in materials[i]._manifest_dict().items()}
                if set(base) & set(extra):
                    raise ValueError(f'{target}: development files collide with the post runtime')
                materials[i] = Material(target, (*materials[i].sources, Source('tree', dev_root / rel)),
                                        name=materials[i].name, manifest={**base, **extra})
            else:
                materials.append(Material(target, (Source('tree', dev_root / rel),),
                                          name=top.replace('_', '-'), manifest=extra))
    materials.append(Material.dir(package / prefix, '/public', kind='tree', name='public', manifest=public_manifest,
                                  overrides={n: overrides / n for n in OVERRIDE_FILES_BY_TASK[task_id]}))

    def prepare_materials(host_dir: Path) -> list:
        """``ordinary-exec`` (evaluation installer, development CPU count) and the Python launchers."""
        budget = json.loads((package / prefix / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError(f'{task_id} budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        launchers = {'ordinary-exec': development_ordinary_exec(task_id, runtime / 'rootfs', res['cpu_limit']).encode(),
                     'python3': PYTHON_LAUNCHER, 'python': PYTHON_LAUNCHER}
        for n, data in launchers.items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        if task_id in COMMAND_ENTRY:
            for n, data in entry_check_files().items():
                (bindir / n).write_bytes(data)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = evaluate_c2.package_check(Path(path), package, ev.entrypoints)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        kind = result.get('kind') if isinstance(result, dict) else None
        return True, f'{task_id} package accepted ({kind or "checked"})'

    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=dict(_DEV_ENV),
        instruction_path=overrides / 'TASK.md',
        runtime_note=_RUNTIME_NOTE[task_id],
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 256},
                                container_env=dict(_GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        **(command_entry_checks(PY312) if task_id in COMMAND_ENTRY
           else {'submission_python': fixed_entry_python(PY312, 'process.py')}),
        notes=(f'Development as D6.4 (post-runtime execution subtrees, /public with text overrides, '
               f'ordinary-exec from launcher_script({task_id!r}) with the development CPU count; python3/python '
               f'under it). Evaluation: shared C2 chain via tasks/c2_d6.py; --submission is the plain submission '
               f'directory.'),
    )


def d61() -> TaskSpec:
    return _c2_dev_spec('D6.1')


def d63() -> TaskSpec:
    return _c2_dev_spec('D6.3')


def d62() -> TaskSpec:
    """D6.2 lives in tasks/d6_2.py; imported lazily."""
    from caesrbench.agentpod.tasks import d6_2
    return d6_2.d62()


def d65() -> TaskSpec:
    """D6.5 lives in tasks/d6_5.py; imported lazily."""
    from caesrbench.agentpod.tasks import d6_5
    return d6_5.d65()


TASKS = {'D6.4': d64, 'D6.1': d61, 'D6.2': d62, 'D6.3': d63, 'D6.5': d65}
