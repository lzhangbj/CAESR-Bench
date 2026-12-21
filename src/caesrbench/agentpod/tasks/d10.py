"""D10 task family: D10.1-D10.5 on the agent-in-Pod harness.

Sources are the published C4 releases (:mod:`c4_release`); nothing is copied. Development
materials: ``/public`` (the release public package, plus container-only overrides from
``tasks/overrides/<task>/``), ``/opt/python`` (the release's CPython 3.12.14 tree),
``/opt/blender`` (pinned Blender 4.5.3 archive), ``/opt/caesrbench/cuda-seed`` (the release's
prepared CUDA cache) and the generated ``/opt/caesrbench/runtime/{lib,bin}``.

Validation and judging run on the host only, through the release's own code under its own
interpreter (``c4_entry.py`` via :func:`c4_host.run_entry`); no workspace process imports C4
task code, and the private truth never leaves the host.

Sources and forms (:mod:`c4_d10_cases`; source: argument, else ``$CAESRBENCH_C4_D10_CASE_SOURCE``,
else ``v2``; form: the pin file's ``cases``):

* ``v2`` with ``cases: 1`` (the default): the v2 release tree
  (materials and release code) and the texts from ``tasks/overrides/<task>.v2/``, otherwise the
  frozen release's single-case form in every respect: one file ``/work/submission/<name>``
  (``<name>`` from :data:`SUBMISSION_FILES`), the old validation, the old ``public-check``
  launcher, judging by the release's own chain against the tree's own private case (no
  ``case_table``); the evaluation record is the old one plus ``case_source: 'v2'``,
  ``release_sha256``, ``cases: 1`` and the chosen ``case`` index.
* ``v2`` with ``cases: 3`` (earlier the same day; kept, unused by default): three hidden cases in
  one session. The submission is three files ``/work/submission/case_<k>/<name>`` (k = 1, 2, 3),
  each a single diagnosis checked by the release's decoder; all three are required. Each file is
  judged against its case's pinned table; the task score is the mean of the three case scores, and
  no score at all if any case's judgment does not complete.
* ``release``: the frozen release, ``tasks/overrides/<task>/`` and the single file, as before.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import stat
import tempfile
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.runtime_layout import BLENDER_ARCHIVE_PREFIX, Source
from caesrbench.agentpod.tasks import c4_d10_cases, c4_delivery_check, c4_host, c4_source_trial
from caesrbench.agentpod.tasks.c4_release import Release, release
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.runtime.probes.blender_runtime import ARCHIVE_SHA256

REPO = Path(__file__).resolve().parents[4]
OVERRIDES = Path(__file__).resolve().parent / 'overrides'
# Pinned downloads (Blender archive, two .deb files). The override lets a run started from a
# source snapshot (git archive of a commit) find them in the workspace's cache.
ASSETS = Path(os.environ.get('CAESRBENCH_C4_ASSETS') or REPO / '.cache/harbor/agentpod/c4-assets')
WARMUP_SCRIPT = Path(__file__).resolve().parent / 'c4_d10_warmup.py'
LEGACY = site_config.ARCHIVE_ROOT / 'c4_legacy'
BLENDER_SHA256 = ARCHIVE_SHA256
OVERRIDE_NAMES = ('TASK.md', 'RUNTIME.md', 'INTERFACE.md', 'instruction_config.json')
SUBMISSION_FILES = {'D10.1': 'submission.json', 'D10.2': 'diagnosis.json', 'D10.3': 'diagnosis.json',
                    'D10.4': 'diagnosis.json', 'D10.5': 'diagnosis.json'}
SUBMISSION_MAX_BYTES = 1 << 20
ACCEPTED = 'field format accepted (format only; no correctness feedback)'
ACCEPTED_V2 = 'field format accepted for cases 1, 2 and 3 (format only; no correctness feedback)'
CASES = c4_d10_cases.CASES
V2_SUFFIX = '.v2'

RUNTIME_NOTE = ('Python 3.12.14 with the pinned numerical packages (commands python and python3), Blender 4.5.3 '
                'LTS at /opt/blender/blender and g++ are preinstalled and read-only. One H100 GPU is available. '
                'The command public-check checks the format of your submission file; it gives no correctness '
                'feedback.')
RUNTIME_NOTE_V2 = RUNTIME_NOTE.replace('the format of your submission file;',
                                       'the format of your three submission files (one per case);')

ENV = {
    'PATH': '/opt/caesrbench/runtime/bin:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
    'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
    'LD_LIBRARY_PATH': '/opt/caesrbench/runtime/lib',
    'CAESRBENCH_BLENDER_BINARY': '/opt/blender/blender', 'BLENDER_BIN': '/opt/blender/blender',
    'NUMBA_CACHE_DIR': '/work/.cache/numba',
    'CUDA_CACHE_DISABLE': '0', 'CUDA_CACHE_PATH': '/work/cuda-cache', 'CUDA_CACHE_MAXSIZE': '1073741824',
}

# Same exports as the old guest launchers (release runtime/d10_cluster.py LAUNCHERS), plus the
# runtime library directory; the GPU uuid is read in the container (warm-up file or nvidia-smi).
PYTHON_LAUNCHER = '''#!/bin/sh
export PYTHONHOME=/opt/python
export PYTHONPATH=/public/src:/public/sdk:/public:/work
export LD_LIBRARY_PATH=/opt/python/lib:/opt/blender/lib:/opt/caesrbench/runtime/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
case "${CUDA_VISIBLE_DEVICES:-}" in
GPU-*) ;;
*)
  if [ -s /work/.cache/wb-gpu-uuid ]; then
    CUDA_VISIBLE_DEVICES=$(head -n 1 /work/.cache/wb-gpu-uuid | tr -d '[:space:]')
  else
    CUDA_VISIBLE_DEVICES=$(nvidia-smi --query-gpu=uuid --format=csv,noheader 2>/dev/null | head -n 1 | tr -d '[:space:]')
  fi
  export CUDA_VISIBLE_DEVICES
  ;;
esac
exec /opt/python/bin/python3.12 "$@"
'''

PUBLIC_CHECK = '''#!/bin/sh
/opt/caesrbench/runtime/bin/python /public/check_submission.py /work/submission/{name}
rc=$?
echo 'format only; no correctness feedback'
exit $rc
'''


# v2: the three case files, each checked by the public checker; names every case that fails.
PUBLIC_CHECK_V2 = '''#!/bin/sh
rc=0
for k in 1 2 3; do
  f="/work/submission/case_$k/@NAME@"
  if [ -L "$f" ] || [ ! -f "$f" ]; then
    echo "case $k: $f is missing or not a regular file (a link is not accepted)"
    rc=1
    continue
  fi
  echo "case $k: checking $f"
  if ! /opt/caesrbench/runtime/bin/python /public/check_submission.py "$f"; then
    echo "case $k: format check failed"
    rc=1
  fi
done
if [ $rc -eq 0 ]; then
  echo 'all three case files pass the format check'
else
  echo 'not accepted: all three case files must pass the format check'
fi
echo 'format only; no correctness feedback'
exit $rc
'''


def launchers(task_id: str, *, v2: bool = False) -> dict:
    """``{name: text}`` of ``/opt/caesrbench/runtime/bin``; ``v2``: the three-case launcher
    (``cases: 3`` only; the single-case v2 form uses the old one)."""
    check = (PUBLIC_CHECK_V2.replace('@NAME@', SUBMISSION_FILES[task_id]) if v2
             else PUBLIC_CHECK.format(name=SUBMISSION_FILES[task_id]))
    return {'python': PYTHON_LAUNCHER, 'python3': PYTHON_LAUNCHER, 'public-check': check}


# A public source file replaced for the agent container (same relative path): D10.1's SDK Client
# prints time notices from this module in every observation; the release texts are the old
# harness's (6000-second budget, 20-minute reminders, the tools get_time and public_check).
OVERRIDE_SOURCES = {'D10.1': ('src/caesrbench/runtime/agent_time.py',)}
# The public hash manifest with the sha256 of the delivered override files (generated by
# :mod:`c4_public_manifest`; the trusted side keeps the release's frozen original). Required.
PUBLIC_MANIFESTS = {'D10.1': 'manifest.json', 'D10.2': 'package_manifest.json', 'D10.3': 'manifest.json',
                    'D10.4': 'manifest.json', 'D10.5': 'package_manifest.json'}


def override_dir(task_id: str, *, v2: bool = False) -> Path:
    """``overrides/<task>/`` (frozen release) or ``overrides/<task>.v2/`` (v2 form)."""
    return OVERRIDES / (task_id + V2_SUFFIX if v2 else task_id)


def override_files(task_id: str, *, v2: bool = False) -> dict:
    """Files delivered over /public. Both forms require the generated public hash manifest
    (``c4_public_manifest``; for v2 derived from the v2 release tree)."""
    root = override_dir(task_id, v2=v2)
    out = {n: root / n for n in OVERRIDE_NAMES if (root / n).is_file()}
    for n in (*OVERRIDE_SOURCES.get(task_id, ()), PUBLIC_MANIFESTS[task_id]):
        if (root / n).is_symlink() or not (root / n).is_file():
            raise ValueError(f'{task_id}: override source {n} missing')
        out[n] = root / n
    return out


def prepare_runtime(host_dir, task_id: str, *, v2: bool = False, texts: dict | None = None) -> list:
    """libSM/libICE from the pinned .deb files and the launchers, under ``host_dir`` (``v2``: the
    three-case launchers, see :func:`launchers`; ``texts``: the launchers given instead, e.g. the
    source trial's)."""
    from caesrbench.runtime.probes import blender_runtime
    host_dir = Path(host_dir)
    lib, bin_ = host_dir / 'lib', host_dir / 'bin'
    lib.mkdir(parents=True, exist_ok=True)
    bin_.mkdir(parents=True, exist_ok=True)
    for _, digest, soname in blender_runtime.SYSTEM_PACKAGES:
        data = (ASSETS / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'system package digest mismatch: {digest}')
        (lib / soname).write_bytes(blender_runtime.deb_library(data, soname))
        (lib / soname).chmod(0o755)
    for name, text in (launchers(task_id, v2=v2) if texts is None else texts).items():
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    return [Material.dir(lib, '/opt/caesrbench/runtime/lib'), Material.dir(bin_, '/opt/caesrbench/runtime/bin')]


def _forbidden_roots(rel: Release, extra=()) -> list:
    return [rel.root / 'private', rel.root / 'controller', rel.root / 'src', rel.root / 'doc', LEGACY,
            *[Path(x) for x in extra]]


def check_material_sources(rel: Release, materials, *, extra_forbidden=()) -> None:
    """No development material may come from private truth, controller code or legacy records
    (``extra_forbidden``: for v2 the private case-table directory)."""
    for m in materials:
        paths = [Path(s.path) for s in m.sources] + [Path(p) for p in m.overrides.values()]
        for p in paths:
            for bad in _forbidden_roots(rel, extra_forbidden):
                assert not Path(os.path.abspath(p)).is_relative_to(bad), f'{m.target}: source {p} is under {bad}'


# --------------------------------------------------------------------------- validation
def _copy_expected(submission_dir, name: str, dest_dir: Path) -> Path:
    """Bounded copy of ``submission_dir/name`` (regular file, no link) into ``dest_dir``."""
    src = Path(submission_dir) / name
    if src.is_symlink() or not src.is_file():
        raise ValueError(f'/work/submission/{name} is missing or not a regular file')
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError(f'/work/submission/{name} is not a regular file')
        data = f.read(SUBMISSION_MAX_BYTES + 1)
    if len(data) > SUBMISSION_MAX_BYTES:
        raise ValueError(f'/work/submission/{name} exceeds {SUBMISSION_MAX_BYTES} bytes')
    dest_dir.mkdir(parents=True, exist_ok=False)
    (dest_dir / name).write_bytes(data)
    return dest_dir / name


def case_rel(k: int, name: str) -> str:
    """Path of case ``k``'s file relative to /work/submission (v2)."""
    return f'case_{k}/{name}'


def _case_file_problem(path, k: int, name: str) -> str | None:
    d = Path(path) / f'case_{k}'
    target = d / name
    if d.is_symlink() or not d.is_dir() or target.is_symlink() or not target.is_file():
        return (f'case {k}: /work/submission/{case_rel(k, name)} is missing or not a regular file '
                '(a link is not accepted); all three case files are required')
    return None


def validate_d10(task_id: str, path, *, evidence_dir=None, source: str | None = None) -> tuple[bool, str]:
    """Old D10 field check on the host copy ``path`` of /work/submission. Only the task's
    submission file (three-case v2 form: the three case files) is read; other files in the
    directory are ignored. The single-case v2 form is checked by the v2 tree's own code."""
    sel = c4_d10_cases.selection(task_id, source)
    if sel.cases == 3:
        return _validate_v2(task_id, path, sel.release, evidence_dir)
    name = SUBMISSION_FILES[task_id]
    target = Path(path) / name
    if target.is_symlink() or not target.is_file():
        return False, f'/work/submission/{name} is missing or not a regular file (a link is not accepted)'
    rel = sel.release
    # The record of the host call (interpreter, release hash, exit code; a few KiB) is kept
    # next to the submission copy, never in the system temporary directory.
    if evidence_dir is None:
        evidence_dir = Path(path).resolve().parent / (Path(path).name + '.validate')
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='call-', dir=evidence_dir))
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task_id,
                                              'file': str(Path(path).resolve() / name)}, work / 'call')
    return (True, ACCEPTED) if out['ok'] else (False, out['reason'])


def _validate_v2(task_id: str, path, rel: Release, evidence_dir) -> tuple[bool, str]:
    name = SUBMISSION_FILES[task_id]
    for k in CASES:
        problem = _case_file_problem(path, k, name)
        if problem:
            return False, problem
    if evidence_dir is None:
        evidence_dir = Path(path).resolve().parent / (Path(path).name + '.validate')
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='call-', dir=evidence_dir))
    files = [str(Path(path).resolve() / case_rel(k, name)) for k in CASES]
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task_id, 'files': files},
                            work / 'call')
    if out['ok']:
        return True, ACCEPTED_V2
    k = CASES[out['failed_index']]
    return False, f'case {k} (/work/submission/{case_rel(k, name)}): {out["reason"]}'


# --------------------------------------------------------------------------- evaluation
def _utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


@dataclass
class D10Evaluation:
    """Host-only judgment of the frozen submission by the release's old chain. No Pods.
    ``case_source``: ``v2`` / ``release`` / None (environment, else ``v2``), see :mod:`c4_d10_cases`."""
    task_id: str
    case_source: str | None = None

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        tid, name = self.task_id, SUBMISSION_FILES[self.task_id]
        if cases not in (None, [], [tid]):
            raise ValueError(f'{tid} has its private case(s) fixed by the case source; --cases is not supported')
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        out = {'ok': False, 'cleanup_all_gone': True, 'score': None, 'task_id': tid, 'pods': 0,
               'report': None, 'host_call': None, 'error': None, 'start_utc': _utc(),
               'submission_source': str(Path(submission_dir).resolve()), 'submission_file': name}
        try:
            sel = c4_d10_cases.selection(tid, self.case_source)
            out['case_source'] = sel.source
            if sel.cases == 3:
                return await self._evaluate_v2(sel, submission_dir, run_dir, out, t0)
            rel = sel.release
            out['release'] = {'root': str(rel.root), 'release_sha256': rel.release_sha256}
            if sel.v2:          # single-case v2 form: the tree's own private case, chosen index
                out.update(release_sha256=rel.release_sha256, cases=1, case=sel.case)
            copy = _copy_expected(submission_dir, name, run_dir / 'submission')
            out['submission_sha256'] = hashlib.sha256(copy.read_bytes()).hexdigest()
            res = await asyncio.to_thread(c4_host.run_entry, rel, 'judge',
                                          {'release': str(rel.root), 'task_id': tid, 'file': str(copy),
                                           'work_dir': str(run_dir / 'judge')}, run_dir / 'judge_call')
            out['host_call'] = res.pop('host_call')
            out.update(report=res['report'], status=res.get('status'), metric_version=res.get('metric_version'),
                       judgment_sha256=res.get('judgment_sha256'), inputs=res.get('inputs'))
            if not res['ok']:
                raise RuntimeError(f'judgment not completed: {res.get("status")}: {res.get("error")}')
            out.update(ok=True, score=float(res['score']))
        except Exception as exc:  # noqa: BLE001 - recorded, never a score
            out['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(out, run_dir, t0)

    @staticmethod
    def _finish(out: dict, run_dir: Path, t0: float) -> dict:
        out['end_utc'] = _utc()
        out['wall_seconds'] = round(time.monotonic() - t0, 3)
        (run_dir / 'evaluation.json').write_text(json.dumps(out, indent=2, sort_keys=True, default=str) + '\n')
        return out

    async def _evaluate_v2(self, sel, submission_dir, run_dir: Path, out: dict, t0: float) -> dict:
        """Three-case form: each case file judged against its pinned table; the score is the mean
        of the three."""
        tid, name, rel = self.task_id, SUBMISSION_FILES[self.task_id], sel.release
        out.update(release={'root': str(rel.root), 'release_sha256': rel.release_sha256},
                   release_sha256=rel.release_sha256, cases=[], submission_files=[case_rel(k, name) for k in CASES],
                   case_table_sha256=[t['sha256'] for t in sel.tables], submission_sha256=[])
        try:
            copies = []
            for k in CASES:            # all three bounded copies first: a missing file judges nothing
                try:
                    copies.append(_copy_expected(Path(submission_dir) / f'case_{k}', name,
                                                 run_dir / 'submission' / f'case_{k}'))
                except ValueError as exc:
                    raise ValueError(f'case {k}: ' + str(exc).replace('/work/submission/', f'/work/submission/case_{k}/'))
                out['submission_sha256'].append(hashlib.sha256(copies[-1].read_bytes()).hexdigest())
            for k, copy in zip(CASES, copies):
                case = {'case': k, 'case_id': None, 'status': None, 'score': None, 'report': None,
                        'case_table_sha256': sel.tables[k - 1]['sha256'], 'error': None}
                out['cases'].append(case)
                try:
                    res = await asyncio.to_thread(c4_host.run_entry, rel, 'judge',
                                                  {'release': str(rel.root), 'task_id': tid, 'file': str(copy),
                                                   'work_dir': str(run_dir / f'case_{k}' / 'judge'),
                                                   'case_table': sel.case_table(k)},
                                                  run_dir / f'case_{k}' / 'judge_call')
                except c4_host.C4HostError as exc:
                    case['error'] = f'{type(exc).__name__}: {exc}'[:2000]
                    raise RuntimeError(f'case {k}: {case["error"]}') from exc
                case['host_call'] = res.pop('host_call')
                case.update(case_id=res.get('case_id'), status=res.get('status'), report=res.get('report'),
                            metric_version=res.get('metric_version'), judgment_sha256=res.get('judgment_sha256'))
                if not res['ok']:
                    case['error'] = f'judgment not completed: {res.get("status")}: {res.get("error")}'[:2000]
                    raise RuntimeError(f'case {k}: {case["error"]}')
                case['score'] = float(res['score'])
                out.setdefault('inputs', res.get('inputs'))
            scores = [c['score'] for c in out['cases']]
            out.update(ok=True, score=sum(scores) / len(scores), metric_version=out['cases'][0]['metric_version'])
        except Exception as exc:  # noqa: BLE001 - recorded, never a score
            out['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
            out['score'] = None
        return self._finish(out, run_dir, t0)


# --------------------------------------------------------------------------- specs
def d10_task(task_id: str, source: str | None = None) -> TaskSpec:
    sel = c4_d10_cases.selection(task_id, source)
    if c4_source_trial.enabled(task_id):          # $CAESRBENCH_C4_SOURCE_TRIAL=1 (default off)
        return _source_trial_task(task_id, sel)
    rel, v2, three = sel.release, sel.v2, sel.cases == 3
    blender = ASSETS / BLENDER_SHA256
    materials = [
        Material.dir(rel.public, '/public', kind='dir', manifest=rel.manifest(rel.rel(rel.public)),
                     overrides=override_files(task_id, v2=v2)),
        Material.dir(rel.python_tree, '/opt/python', kind='tree', manifest=rel.manifest(rel.rel(rel.python_tree))),
        Material('/opt/blender', (Source('tar.xz', blender, strip=BLENDER_ARCHIVE_PREFIX),), manifest=BLENDER_SHA256),
        Material.dir(rel.cuda, '/opt/caesrbench/cuda-seed', kind='dir', manifest=rel.manifest(rel.rel(rel.cuda))),
    ]
    check_material_sources(rel, materials, extra_forbidden=sel.forbidden_roots())
    if v2 and json.loads((rel.public / 'field_contract.json').read_text()).get('record_count') is None:
        # count-hidden form: the tree's own generated documents still say "exactly three"; refuse to
        # assemble a Pod unless the override documents replace them and no delivered text states a count
        c4_delivery_check.require_d10_count_hidden(task_id, rel.public, override_files(task_id, v2=v2))
    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=lambda host_dir: prepare_runtime(host_dir, task_id, v2=three),
        env=dict(ENV),
        instruction_path=override_dir(task_id, v2=v2) / 'TASK.md',
        runtime_note=RUNTIME_NOTE_V2 if three else RUNTIME_NOTE,
        dev_resources=Resources(cpu='16', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                                memory_mounts={'/dev/shm': 256},
                                container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'},
                                materials_size='8Gi'),
        warmup_argv=['/opt/caesrbench/runtime/bin/python3', '/work/.wb-warmup/c4_d10_warmup.py', task_id],
        warmup_files={'c4_d10_warmup.py': WARMUP_SCRIPT},
        warmup_timeout_sec=1200,
        dev_seconds=3600,
        validate=lambda path, evidence_dir=None: validate_d10(task_id, path, evidence_dir=evidence_dir,
                                                              source=sel.source),
        evaluation=D10Evaluation(task_id, case_source=sel.source),
        notes=(f'c4-d10a: materials from the {"v2" if v2 else "published"} release {rel.root} (release.json '
               f'sha256 {rel.release_sha256[:12]}; case source {sel.source}, '
               f'{"three cases" if three else "one case" + (f" (case {sel.case})" if sel.case else "")}); validation and judging run on the '
               'host only, by the release\'s own code under its own interpreter.'),
    )


def _source_trial_task(task_id: str, sel) -> TaskSpec:
    """The source-trial form (:mod:`c4_source_trial`): the agent Pod's ``/public`` is the adapter's
    (a filtered copy of the release tree with the adapter's overrides, built per run under the run's
    host directory), the trial ``public-check``, package validation and the Pod evaluation; runtime,
    Blender, CUDA seed, environment, resources and warm-up as in the normal form."""
    rel = sel.release
    parts = c4_source_trial.task_parts(task_id)
    if parts.ad.release().root != rel.root:
        raise ValueError(f'{task_id}: the source-trial adapter uses another release than {rel.root}')
    blender = ASSETS / BLENDER_SHA256
    materials = [
        Material.dir(rel.python_tree, '/opt/python', kind='tree', manifest=rel.manifest(rel.rel(rel.python_tree))),
        Material('/opt/blender', (Source('tar.xz', blender, strip=BLENDER_ARCHIVE_PREFIX),), manifest=BLENDER_SHA256),
        Material.dir(rel.cuda, '/opt/caesrbench/cuda-seed', kind='dir', manifest=rel.manifest(rel.rel(rel.cuda))),
    ]
    forbidden = sel.forbidden_roots()
    check_material_sources(rel, materials, extra_forbidden=forbidden)

    def prepare(host_dir):
        public = parts.public_material(host_dir, forbidden=_forbidden_roots(rel, forbidden))
        check_material_sources(rel, [public], extra_forbidden=forbidden)
        texts = c4_source_trial.trial_launchers(parts.ad, launchers(task_id))
        return [public, *prepare_runtime(host_dir, task_id, texts=texts)]

    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare,
        env=dict(ENV),
        dev_resources=Resources(cpu='16', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                                memory_mounts={'/dev/shm': 256},
                                container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'},
                                materials_size='8Gi'),
        warmup_argv=['/opt/caesrbench/runtime/bin/python3', '/work/.wb-warmup/c4_d10_warmup.py', task_id],
        warmup_files={'c4_d10_warmup.py': WARMUP_SCRIPT},
        warmup_timeout_sec=1200,
        dev_seconds=3600,
        notes=(f'c4-d10a: release {rel.root} (release.json sha256 {rel.release_sha256[:12]}; case source '
               f'{sel.source}); ' + c4_source_trial.trial_note(task_id)),
        **parts.spec_changes(),
    )


TASKS = {t: (lambda t=t: d10_task(t)) for t in SUBMISSION_FILES}
