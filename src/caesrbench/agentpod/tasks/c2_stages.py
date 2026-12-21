"""Shared C2 evaluation chain on :func:`evaluate_common.run_stages`.

An old C2 run's ``invocations.json`` (schema ``harbor-artifact-invocations-v1``) is the
TEMPLATE of the evaluation plan: per case an ``execution`` row (the candidate program) and a
``judge`` row (the trusted scorer), each with argv, static inputs (package path, sha256,
guest path), special inputs (the accepted submission / the upstream stage's capture), config
templates and expected outputs. The submission evaluated is a plain directory; the recorded
``accepted_receipt_sha256`` is not compared with it.

Per run (:meth:`InvocationsEvaluation.evaluate`):

1. host prevalidation: bounded, link-free copy of the submission, then the task's own
   static package check (``c2_submission.check`` with the public contract's policy; no
   submitted code runs). A rejected submission ends the run (``ok: false``, no Pod);
2. runtime verification against the manifest; static inputs verified against the sha256
   recorded in the rows (content-addressed copy, :func:`evaluate_c2.stage_static`);
3. per case, in corpus order: an ``execution`` stage (one fresh offline Pod; unchanged argv
   under the regenerated ``ordinary-exec`` with the guest rlimits and environment); the host
   builds the execution record and the judge's config values from it as the old backend did
   (``capture_failures``); a ``judge`` stage (another fresh Pod, CPU unless the task says
   otherwise; runtime + controller + judge static inputs + resolved config + the copied-out,
   host-validated execution outputs; never a submission file); the report is re-read on the
   host (bounds, strict finite JSON), its case identity checked and decoded by the task's
   ``decode``; comparison with the old per-case report when one exists.

Files under ``/stage``: one host tree per stage (static inputs + resolved configs + a
placeholder file ``.wb-mountpoint`` in each directory where a separate material is mounted on
top, because the materials loader transports files, not empty directories) delivered as one
``dir`` material at ``/stage``; the submission (execution) and the upstream outputs (judge)
are separate read-only materials nested inside ``/stage``. Inputs outside ``/stage`` (e.g.
``/public``) are ordinary materials.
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
import re
import resource
import shutil
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import (Stage, comparison_summary, copy_tree_bounded, load_report,
                                             run_stages, sha256_file, _utc, _write)
from caesrbench.agentpod.tasks.spec import Material, Resources

MOUNTPOINT = '.wb-mountpoint'
DRIVER_TARGET = '/usr/lib/x86_64-linux-gnu/libcuda.so.1'
_CASE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
_RESERVED_TOPS = ('/work', '/opt', '/tmp', '/proc', '/dev', '/logs', '/m', '/upstream')


# --------------------------------------------------------------------------- pure helpers
def static_files(row: dict) -> dict:
    """``{guest_path: (package-relative source, sha256)}`` of a row's static inputs (``/stage``
    allowed). Every static input must be listed in ``row['inputs']`` with its sha256."""
    shas = {f['path']: f['sha256'] for f in row['inputs']}
    out = {}
    for item in row['data_plan']['inputs']:
        if item['source'] != 'static':
            continue
        gp = item['guest_path']
        parts = gp.split('/')
        if not gp.startswith('/') or len(parts) < 3 or '..' in parts or '.' in parts or '' in parts[1:]:
            raise ValueError(f'bad guest path {gp}')
        if '/' + parts[1] in _RESERVED_TOPS:
            raise ValueError(f'static input {gp} collides with a reserved path')
        if item['path'] not in shas:
            raise ValueError(f'static input {item["path"]} has no sha256')
        if gp in out:
            raise ValueError(f'two static inputs at {gp}')
        out[gp] = (item['path'], shas[item['path']])
    if {p for p, _ in out.values()} != set(shas):
        raise ValueError('inputs and data plan disagree')
    return out


def accepted_paths(row: dict) -> tuple:
    """Every guest path at which a row takes the accepted submission (several for D4.3-4.5:
    ``/stage/submission``, ``/submission``, ``/work/submission``), in row order."""
    out = tuple(i['guest_path'] for i in row['data_plan']['inputs'] if i['source'] == 'accepted')
    if len(set(out)) != len(out):
        raise ValueError('accepted submission listed twice at one path')
    return out


def stage_input(row: dict):
    """The row's single upstream-stage input ``(guest path, stage, allow_missing, path)`` or
    None; ``path`` non-empty = one file of the upstream capture placed AT ``guest path``."""
    items = [i for i in row['data_plan']['inputs'] if i['source'] == 'stage']
    for i in row['data_plan']['inputs']:
        if i['source'] not in ('static', 'accepted', 'stage'):
            raise ValueError(f'unknown input source {i["source"]}')
    if len(items) > 1:
        raise ValueError('more than one upstream input')
    if not items:
        return None
    i = items[0]
    p = i.get('path') or ''
    if p and (p.startswith('/') or any(x in ('', '.', '..') for x in p.split('/'))):
        raise ValueError(f'bad upstream file {p!r}')
    return i['guest_path'], i['stage_id'], bool(i['allow_missing_on_candidate_failure']), p


def resolve_template(node, stages: dict):
    """A data-plan ConfigFile template (``artifact_data.py:100-128``: literal / object / array /
    receipt_value); ``evaluate_c2.resolve_template`` lacks ``array`` (D4.3/D4.4 job.json)."""
    kind = node.get('type')
    if kind == 'array':
        return [resolve_template(v, stages) for v in node['value']]
    if kind == 'object':
        return {k: resolve_template(v, stages) for k, v in node['value'].items()}
    if kind == 'receipt_value' and node.get('source') == 'accepted':
        raise ValueError('accepted-receipt template values are not supported')
    return ec.resolve_template(node, {}, stages)


def split_static(files: dict) -> dict:
    """Group by top-level guest directory: ``{'/stage': {rel: (src, sha)}, '/public': {...}}``."""
    groups: dict = {}
    for gp, v in files.items():
        parts = gp.split('/')
        groups.setdefault('/' + parts[1], {})['/'.join(parts[2:])] = v
    return groups


def capture_failures(case: str, record: dict) -> dict:
    """The old backend's ``execution_evidence.capture_failures`` (``c2_ordinary_backend``
    ``execute``): ``{}`` when completed; otherwise ``{case: capture error}`` when the command
    exited 0 but the capture was illegal, else ``{case: 'Submission execution failed'}``."""
    if record['status'] == 'completed':
        return {}
    if record['status'] != 'candidate_failed':
        raise ValueError(f'no capture failures for status {record["status"]}')
    if record.get('exit_code') == 0 and record.get('capture_error'):
        return {case: str(record['capture_error'])}
    return {case: 'Submission execution failed'}


# Which side an unchecked output set falls on. ``run_stages`` records the
# exception as ``"<type>: <message>"``; ``'copied' in rec`` tells the host check (after a complete
# copy-out) from the copy-out itself. Candidate side = the copied data is missing, too large, not a
# regular file, of a refused type, malformed or non-finite; everything else (Pod never ran,
# cleanup unconfirmed, transport errors, host I/O) is infrastructure.
HOST_CHECK_CANDIDATE_ERRORS = ('ValueError', 'JSONDecodeError', 'UnicodeDecodeError', 'RecursionError')
COPY_CANDIDATE_ERRORS = ('ValueError', 'TransferLimitError')
NONREGULAR_MARKS = ('not a regular file', 'links or special files', 'WB_LINK', 'WB_NOT_FILE', 'WB_NOT_DIR',
                    'WB_SPECIAL', 'write through non-directory')
# environment.SourceRefused (the declared source path itself refused): 'download of <p> refused: WB_<KIND>'
SOURCE_REFUSED = 'refused: WB_'
SIZE_MARKS = ('exceed', 'tar members')


def output_failure(overview: dict, stage: str) -> dict | None:
    """``None`` when ``stage``'s copied outputs passed the host check, else ``{side:
    'candidate'|'infrastructure', kind, text, error, missing}``; ``text`` is the old capture
    error wording where one exists (``artifact_stream.move_capture``: ``Capture size exceeded``,
    ``Nonregular capture``), else the host check's own message."""
    rec = (overview.get('stages') or {}).get(stage) or {}
    if stage in (overview.get('outputs') or {}) and rec.get('outputs') is not None:
        return None
    error = str(overview.get('error') or 'outputs not checked')
    kind, _, msg = error.partition(': ')
    out = {'side': 'infrastructure', 'kind': 'infrastructure', 'text': error[:1000], 'error': error[:1000],
           'missing': list(rec.get('missing_outputs') or [])}
    if rec.get('run') is None or rec.get('cleanup') is not True:
        return out
    if rec.get('reason') == 'outputs_missing':
        return dict(out, side='candidate', kind='missing', text='Capture missing')
    if 'copied' not in rec and kind in ('SourceRefused', 'KubeError') and SOURCE_REFUSED in msg:
        if msg.endswith('refused: WB_MISSING'):
            return dict(out, side='candidate', kind='missing', text='Capture missing')
        return dict(out, side='candidate', kind='nonregular', text='Nonregular capture')
    if 'copied' in rec:                  # copy-out complete: the host check failed
        candidate = kind in HOST_CHECK_CANDIDATE_ERRORS
    else:                                # copy-out failed
        candidate = kind in COPY_CANDIDATE_ERRORS or (kind == 'KubeError'
                                                       and any(m in msg for m in NONREGULAR_MARKS))
    if not candidate:
        return out
    if any(m in msg for m in NONREGULAR_MARKS):
        return dict(out, side='candidate', kind='nonregular', text='Nonregular capture')
    if any(m in msg for m in SIZE_MARKS):
        return dict(out, side='candidate', kind='size', text='Capture size exceeded')
    return dict(out, side='candidate', kind='content', text=msg[:1000] or error[:1000])


def execution_record(case: str, overview: dict, expected: list, cap: str) -> dict:
    """Host-built execution record from a ``run_stages`` overview of the execution stage
    (outputs named ``<cap>/<name>`` under the stage's output root). Exit 0 with outputs that
    fail the copy-out/host check: :func:`output_failure` decides; candidate side ->
    ``candidate_failed`` with the capture error (the old ``capture_failures``), infrastructure
    side -> ``infrastructure_error``. A non-zero exit is a candidate failure whatever the
    copy-out of its leftover outputs did (the old backend captured nothing then)."""
    rec = (overview.get('stages') or {}).get('execution') or {}
    run = rec.get('run')
    out = {'case': case, 'pod': rec.get('pod'), 'uid': rec.get('uid'), 'cleanup': rec.get('cleanup'),
           'overview_error': overview.get('error')}
    if run is None or rec.get('cleanup') is not True:
        out.update(status='infrastructure_error', exit_code=None, timed_out=None)
        return out
    out.update(exit_code=run['exit_code'], timed_out=run['timed_out'], seconds=run['seconds'],
               leftover_processes_after_kill=run.get('leftover_processes_after_kill'))
    # ``outputs`` is set by run_stages only when the host check of the copied outputs passed
    checked = rec.get('outputs') if 'execution' in (overview.get('outputs') or {}) else None
    present = {n: {k: checked[f'{cap}/{n}'][k] for k in ('bytes', 'sha256')}
               for n in expected if checked and f'{cap}/{n}' in checked}
    out['outputs'] = present
    error = None
    if checked is None:
        failure = output_failure(overview, 'execution')
        out['output_check'] = failure
        if run['exit_code'] == 0 and failure['side'] != 'candidate':
            out['status'] = 'infrastructure_error'
            return out
        error = failure['text']
        if failure['kind'] == 'missing':
            gone = [n for n in expected if f'{cap}/{n}' in failure['missing']
                    or f'/{cap}/{n} refused: WB_' in failure['error']]
            error = ('Capture directory missing' if not gone or len(gone) == len(expected)
                     else f'missing capture {gone[0]}')
    elif not present:
        error = 'Capture directory missing'
    else:
        missing = [n for n in expected if n not in present]
        if missing:
            error = f'missing capture {missing[0]}'
    if run['exit_code'] == 0 and error is None:
        out['status'] = 'completed'
    else:
        out['status'] = 'candidate_failed'
        if error is not None:
            out['capture_error'] = error
    out['capture_failures'] = capture_failures(case, out)
    return out


def stage_receipts(record: dict) -> dict:
    """What the judge's ``receipt_value`` templates may read: status and capture failures."""
    return {'execution': {'status': record['status'],
                          'execution_evidence': {'capture_failures': record['capture_failures']}}}


def inventory(root: Path) -> dict:
    """``{relative path: {bytes, sha256}}`` of regular files under ``root`` (links refused)."""
    out = {}
    for p in sorted(Path(root).rglob('*')):
        if p.is_symlink():
            raise ValueError(f'link in staged material {p}')
        if p.is_file():
            out[p.relative_to(root).as_posix()] = {'bytes': p.stat().st_size, 'sha256': sha256_file(p)}
    return out


def tree_bytes(root: Path) -> int:
    """Disk bytes under ``root``, hard links counted once."""
    seen, total = set(), 0
    for dirpath, _, names in os.walk(root):
        for n in names:
            st = os.lstat(os.path.join(dirpath, n))
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


# --------------------------------------------------------------------------- per-case parallelism
# Cases are independent: each has its own fresh Pods (run_stages names them with a fresh run id per
# call), its own evidence and host staging under ``cases/<case>/``. Shared per run and read-only
# while cases run: the prevalidated submission copy, the launcher directories, the content-addressed
# host store (``stage_static`` fills it synchronously, without an await between the existence check
# and the rename, so concurrent cases on the one event loop cannot interleave there). ``ctx`` lists
# (cleanups) and dicts (reports) are appended to; reports are put back into corpus order before the
# aggregation. Material loads go through the public host-wide load slots (materials.load).
PARALLEL_ENV = 'CAESRBENCH_C2_PARALLEL_CASES'
PEAK_METHOD = ('stage calls in flight: a stage call holds its Pod(s) from before the create call until '
               'deletion is confirmed by UID, so this is an upper bound of the Pods/GPUs alive at once')


def resolve_parallel(value=None) -> int:
    """Cases evaluated at the same time: ``value`` (keyword of ``evaluate``) when given, else
    ``$CAESRBENCH_C2_PARALLEL_CASES``, else 1. Anything but an integer >= 1 is refused."""
    source = 'parallel_cases'
    if value is None:
        raw = os.environ.get(PARALLEL_ENV)
        if raw is None:
            return 1
        source = PARALLEL_ENV
        if not re.fullmatch(r'\s*[0-9]+\s*', raw):
            raise ValueError(f'{PARALLEL_ENV} must be an integer >= 1, got {raw!r}')
        value = int(raw)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f'{source} must be an integer >= 1, got {value!r}')
    return value


class PodGauge:
    """Pods and GPUs held by this evaluation's stage calls at the same time, and the peaks."""

    def __init__(self):
        self.pods = self.gpus = self.peak_pods = self.peak_gpus = 0

    @contextlib.contextmanager
    def hold(self, pods: int = 1, gpus: int = 0):
        self.pods += pods
        self.gpus += gpus
        self.peak_pods, self.peak_gpus = max(self.peak_pods, self.pods), max(self.peak_gpus, self.gpus)
        try:
            yield
        finally:
            self.pods -= pods
            self.gpus -= gpus

    def record(self) -> dict:
        return {'pods': self.peak_pods, 'gpus': self.peak_gpus, 'method': PEAK_METHOD}


def holding(ctx: dict, pods: int = 1, gpus: int = 0):
    """``ctx['gauge'].hold(...)``, or nothing when the caller (a unit test) has no gauge."""
    gauge = ctx.get('gauge') if isinstance(ctx, dict) else None
    return gauge.hold(pods, int(gpus or 0)) if gauge is not None else contextlib.nullcontext()


async def run_cases(cases, one, parallel: int) -> tuple[dict, dict]:
    """``{case: await one(case)}`` in corpus order and the parallelism evidence. ``parallel == 1``:
    the plain sequential loop. Otherwise at most ``parallel`` cases at
    once (``asyncio.Semaphore`` + ``gather``); a case that raises becomes an error record and never
    cancels the others."""
    times: dict = {}
    live = {'now': 0, 'peak': 0}

    async def timed(c):
        live['now'] += 1
        live['peak'] = max(live['peak'], live['now'])
        start, t = _utc(), time.monotonic()
        try:
            return await one(c)
        finally:
            live['now'] -= 1
            times[c] = {'start_utc': start, 'end_utc': _utc(), 'seconds': round(time.monotonic() - t, 3)}

    results: dict = {}
    if parallel == 1:
        for c in cases:
            results[c] = await timed(c)
    else:
        sem = asyncio.Semaphore(parallel)

        async def gated(c):
            async with sem:
                return await timed(c)
        got = await asyncio.gather(*(gated(c) for c in cases), return_exceptions=True)
        for c, r in zip(cases, got):
            if isinstance(r, BaseException):
                r = {'case': c, 'ok': False, 'error': f'{type(r).__name__}: {r}'[:2000]}
            results[c] = r
    return results, {'parallel_cases': parallel, 'cases_in_flight_peak': live['peak'],
                     'case_times': {c: times[c] for c in cases if c in times}}


CASE_TRIES_ENV = 'CAESRBENCH_C2_CASE_TRIES'
CASE_TRIES_DEFAULT = 3
_RETRYABLE = re.compile(r'infrastructure|PodStartFailed|lost contact with pod|pod not found|KubeError|preempt|evict'
                        r'|reclaim', re.I)
_KEEP_SUFFIXES = ('.json', '.jsonl', '.log', '.stdout', '.stderr', '.txt')


def case_tries() -> int:
    """Tries per case: ``$CAESRBENCH_C2_CASE_TRIES`` (integer 1-5), else 3."""
    raw = os.environ.get(CASE_TRIES_ENV)
    if raw is None:
        return CASE_TRIES_DEFAULT
    if not re.fullmatch(r'\s*[1-5]\s*', raw):
        raise ValueError(f'{CASE_TRIES_ENV} must be an integer 1-5, got {raw!r}')
    return int(raw)


def retryable_case(rec) -> bool:
    """A case record that failed for an infrastructure reason (never a candidate or judge verdict)."""
    return (isinstance(rec, dict) and not rec.get('ok') and 'report_sha256' not in rec
            and bool(_RETRYABLE.search(str(rec.get('error') or ''))))


def set_aside_case(run_dir: Path, case: str, k: int, rec: dict) -> dict:
    """Before try ``k + 1``: copy the small text evidence of ``cases/<case>`` (regular files only, links never
    followed) to ``cases-retried/<case>.try<k>/`` and remove ``cases/<case>`` (this evaluation's own directory;
    its Pods were already deleted by the stage runner)."""
    src = Path(run_dir) / 'cases' / case
    dst = Path(run_dir) / 'cases-retried' / f'{case}.try{k}'
    kept = 0
    if src.is_dir() and not src.is_symlink():
        for dirpath, _, names in os.walk(src, followlinks=False):
            for n in names:
                p = Path(dirpath) / n
                if p.is_symlink() or not p.is_file() or not n.endswith(_KEEP_SUFFIXES) or p.stat().st_size > 4 << 20:
                    continue
                q = dst / p.relative_to(src)
                q.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, q)
                kept += 1
        shutil.rmtree(src)
    out = {'try': k, 'error': str(rec.get('error'))[:500], 'wall_seconds': rec.get('wall_seconds'),
           'evidence': f'cases-retried/{case}.try{k}', 'kept_files': kept, 'utc': _utc()}
    _write(dst / 'try.json', out)
    return out


def corpus_ordered_reports(ctx: dict, cases) -> None:
    """Put ``ctx['reports']`` (filled in completion order) back into corpus order."""
    if 'reports' in ctx:
        ctx['reports'] = {c: ctx['reports'][c] for c in cases if c in ctx['reports']}


def host_process() -> dict:
    """Peak resident memory of this (the evaluating) process so far."""
    return {'peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, 'pid': os.getpid()}


# --------------------------------------------------------------------------- task data
# Sources that are records of the old package build/post runs (plan template ``invocations.json`` and the
# directory of the old per-case records next to it): read below ``site_config.C2_BUILD_RECORDS`` (same path
# relative to it as to ``C2_LOOP``, which is its default).
BUILD_RECORD_SOURCES = ('invocations', 'old_cases')


def build_record(path: Path) -> Path:
    """``path`` below ``C2_LOOP`` re-rooted at ``site_config.C2_BUILD_RECORDS``; any other path unchanged."""
    from caesrbench import site_config
    p, loop = Path(os.path.abspath(path)), Path(os.path.abspath(site_config.C2_LOOP))
    return Path(site_config.C2_BUILD_RECORDS) / p.relative_to(loop) if p.is_relative_to(loop) else Path(path)


@dataclass(frozen=True)
class InvocationsEvaluation:
    """Task data of one C2 task evaluated from a recorded ``invocations.json`` template.

    ``sources`` (relative to ``base``): ``package``, ``runtime``, ``static_input``,
    ``invocations``, ``old_cases`` and optionally ``old_accepted`` (an ``acceptance.json``
    directory; only compared, never required). ``runtime_mounts``: ``{stage: ((name,
    container path, runtime-relative dir), ...)}``. ``stage_gpu``: GPUs per stage (default:
    the profile's). ``submission_paths``: ``{stage: (guest path, ...)}`` allowed for the
    accepted submission (a row may take it at several of them: one read-only material, the
    others its aliases). ``entrypoints``: ``contract`` and ``package_check`` relative to the
    package. ``decode(task, report, case, record) -> {valid, score_percent, status, ...}``.
    ``aggregate(task, {case: (report, decoded)}) -> {score, ...}``: the task's own
    aggregation, applied only when every corpus case was run (otherwise ``score`` is the
    mean of the cases run and ``aggregate`` is ``"partial"``). ``output_max_bytes`` /
    ``output_suffixes``: host bounds of the copied-out execution capture. ``driver_alias``:
    stages that get ``/opt/driver/libcuda.so`` -> the NVIDIA runtime's
    ``/usr/lib/x86_64-linux-gnu/libcuda.so.1`` (the old guest had a ``libcuda.so`` copy of
    the assigned driver; ``/opt/driver`` is first on the old launcher's LD_LIBRARY_PATH)."""
    task_id: str
    base: Path
    sources: dict
    runtime_manifest_sha256: str
    runtime_mounts: dict
    submission_paths: dict
    entrypoints: dict
    decode: Callable
    report_name: str = 'report.json'
    stage_gpu: dict = field(default_factory=dict)
    stage_container_env: dict = field(default_factory=dict)
    precreate_output: tuple = ()             # stages whose output root the old worker created
    shm_mib: int = ec.GUEST_SHM_MIB
    output_max_bytes: int = ec.OUTPUT_MAX_BYTES
    output_suffixes: tuple = ('.json', '.npz', '.npy')
    report_max_bytes: int = ec.REPORT_MAX_BYTES
    static_max_bytes: int = 512 << 20
    default_cases: int | None = None         # cases when none are named: None = every case (corpus order)
    aggregate: Callable | None = None
    driver_alias: tuple = ()
    notes: dict = field(default_factory=dict)

    def path(self, name: str) -> Path:
        p = Path(self.base) / self.sources[name]
        return build_record(p) if name in BUILD_RECORD_SOURCES else p

    # ------------------------------------------------------------------ host loading
    def load(self) -> dict:
        si = json.loads(self.path('static_input').read_bytes())
        inv = json.loads(self.path('invocations').read_bytes())
        if inv.get('schema') != ec.INVOCATIONS_SCHEMA:
            raise ValueError('unexpected invocations schema')
        binding_sha = sha256_file(self.path('package') / 'binding.json')
        if inv['binding_sha256'] != binding_sha:
            raise ValueError('invocations belong to another binding')
        return {'static_input': si, 'invocations': inv, 'binding_sha256': binding_sha}

    def cases_for(self, loaded: dict, cases=None) -> list:
        order = ec.corpus_order(loaded['static_input']['binding'], loaded['invocations'])
        cases = list(cases) if cases else order[:self.default_cases]
        for c in cases:
            if not _CASE.fullmatch(c) or c not in order:
                raise ValueError(f'bad or unknown case id {c!r}')
        return sorted(set(cases), key=order.index)

    def resources(self, profile: dict, stage: str) -> tuple[Resources, dict]:
        r = ec.stage_resources(profile, stage)
        gpu = int(self.stage_gpu.get(stage, r['gpu']))
        r['gpu'] = gpu
        return Resources(cpu=str(r['cpu']), memory=f'{r["memory_mib"]}Mi', workspace=f'{r["workspace_mib"]}Mi',
                         ephemeral_storage='4Gi', gpu=gpu, memory_mounts={'/dev/shm': self.shm_mib},
                         container_env=dict(self.stage_container_env.get(stage, {})) if gpu else {}), r

    def prevalidate(self, submission_dir: Path, dest: Path) -> dict:
        """Bounded link-free copy, then the task's own static package check."""
        package = self.path('package')
        contract = json.loads((package / self.entrypoints['contract']).read_bytes())
        files = copy_tree_bounded(Path(submission_dir), Path(dest), int(contract['submission']['check_policy']['max_bytes']))
        _, result = ec.package_check(Path(dest), package, self.entrypoints)
        out = {'files': files, 'check_policy': contract['submission']['check_policy'],
               'package_check': {k: v for k, v in result.items() if k in ('command', 'kind', 'bytes')}
               if isinstance(result, dict) else str(result)}
        out['directories'] = sum(1 for p in Path(dest).rglob('*') if p.is_dir())
        if 'old_accepted' in self.sources:
            acc = self.path('old_accepted') / 'acceptance.json'
            if acc.is_file():
                a = json.loads(acc.read_bytes())
                old = {f['path']: f['sha256'] for f in a['files']}
                kinds = {r: m.get('kind') for r, m in (a.get('entry_metadata') or {}).items()}
                kinds_ok = all((Path(dest) / r).is_dir() if k == 'directory' else (Path(dest) / r).is_file()
                               for r, k in kinds.items()) if kinds else None
                out['matches_old_accepted'] = old == files and kinds_ok is not False
        return out

    def launchers(self, profile: dict, host: Path) -> dict:
        """Per stage: the guest ``/usr/bin`` shell launchers and the regenerated ordinary-exec."""
        rootfs = self.path('runtime') / 'rootfs'
        guest = ec.guest_launchers(rootfs)
        mounts, record = {}, {}
        for stage in self.runtime_mounts:
            bindir = host / 'runtime-bin' / stage
            bindir.mkdir(parents=True)
            for n, data in guest.items():
                (bindir / n).write_bytes(data)
                (bindir / n).chmod(0o755)
            cores = ec.stage_resources(profile, stage)['cpu']     # the old installer read the stage profile
            (bindir / 'ordinary-exec').write_text(ec.launcher_script(self.task_id, rootfs, cores))
            (bindir / 'ordinary-exec').chmod(0o755)
            mounts[stage] = [rl.Mount('rtbin', ec.RUNTIME_BIN, True, (rl.Source('dir', bindir),))]
            record[stage] = {n: sha256_file(bindir / n) for n in sorted(os.listdir(bindir))}
            if stage in self.driver_alias:
                ddir = host / 'driver' / stage
                ddir.mkdir(parents=True)
                os.symlink(DRIVER_TARGET, ddir / 'libcuda.so')
                mounts[stage].append(rl.Mount('driver', '/opt/driver', True, (rl.Source('tree', ddir),)))
                record[stage]['/opt/driver/libcuda.so'] = '-> ' + DRIVER_TARGET
        return {'mounts': mounts, 'record': record}

    def runtime_materials(self, stage: str) -> list:
        root = self.path('runtime')
        return [rl.Mount(n, t, True, (rl.Source('dir', root / rel),)) for n, t, rel in self.runtime_mounts[stage]]

    # ------------------------------------------------------------------ one stage's materials
    def stage_materials(self, row: dict, sdir: Path, store: Path, *, configs: dict, nested: dict,
                        files_in: dict | None = None) -> tuple[list, dict]:
        """Static inputs (+ configs) as one ``/stage`` tree material and ordinary materials for
        other tops; ``nested``: ``{guest path: host dir or (host dir, alias paths)}`` mounted
        separately (inside ``/stage`` or elsewhere); ``files_in``: ``{/stage/... guest path:
        host file}`` hard-linked into the ``/stage`` tree (an upstream file that sits next to
        static files, no second copy). Returns ``(materials, record)``."""
        nested = {gp: (v if isinstance(v, tuple) else (v, ())) for gp, v in nested.items()}
        files_in = dict(files_in or {})
        mount_paths = [p for gp, (_, al) in nested.items() for p in (gp, *al)]
        files = static_files(row)
        total = 0
        for src_rel, _ in files.values():
            p = self.path('package') / src_rel
            total += p.stat().st_size
        if total > self.static_max_bytes:
            raise ValueError(f'{row["stage_id"]}: static inputs {total} bytes exceed {self.static_max_bytes}')
        groups = split_static(files)
        for gp in (*configs, *files_in):
            if not gp.startswith('/stage/'):
                raise ValueError(f'config or upstream file {gp} outside /stage')
        if configs or files_in or any(gp.startswith('/stage/') for gp in mount_paths):
            groups.setdefault('/stage', {})
        static_root = sdir / 'static'
        rec = {'static': ec.stage_static(groups, self.path('package'), store, static_root), 'static_bytes': total}
        mats, inv = [], {}
        for top in sorted(groups):
            d = static_root / top.strip('/')
            d.mkdir(parents=True, exist_ok=True)
            if top == '/stage':
                tree = sdir / 'stage-tree'
                d.rename(tree)
                d = tree
                for gp, value in sorted(configs.items()):
                    p = tree / gp[len('/stage/'):]
                    if p.exists():
                        raise ValueError(f'config {gp} collides with a static input')
                    p.parent.mkdir(parents=True, exist_ok=True)
                    from caesrbench.harbor.schema import canonical_bytes
                    p.write_bytes(canonical_bytes(value) + b'\n')     # as artifact_data.resolve_data:272
                    os.chmod(p, 0o444)
                for gp, src in sorted(files_in.items()):
                    p = tree / gp[len('/stage/'):]
                    if p.exists() or Path(src).is_symlink() or not Path(src).is_file():
                        raise ValueError(f'upstream file {gp} collides with staged content or is not a file')
                    p.parent.mkdir(parents=True, exist_ok=True)
                    os.link(src, p)
                for gp in sorted(mount_paths):
                    if gp.startswith('/stage/'):
                        mp = tree / gp[len('/stage/'):]
                        if mp.exists():
                            raise ValueError(f'nested material {gp} collides with staged content')
                        mp.mkdir(parents=True)
                        (mp / MOUNTPOINT).write_text('')
            mats.append(Material.dir(d, top, name=top.strip('/').replace('/', '-')))
            inv[top] = inventory(d)
        for i, (gp, (host, aliases)) in enumerate(sorted(nested.items())):
            for p in (gp, *aliases):
                if any(p == t or p.startswith(t + '/') for t in groups if t != '/stage'):
                    raise ValueError(f'nested material {p} inside a non-/stage static group')
            mats.append(Material.dir(host, gp, name=f'nested{i}', aliases=aliases))
            inv[gp] = inventory(host)
        rec['materials'] = inv
        _write(sdir / 'materials-inventory.json', inv)
        return mats, rec

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        run_dir = ctx['run_dir']
        cdir = run_dir / 'cases' / case
        cdir.mkdir(parents=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False}
        try:
            # ---- execution
            ex = rows['execution']
            acc = accepted_paths(ex)
            if (not acc or stage_input(ex) is not None
                    or not set(acc) <= set(self.submission_paths.get('execution', ()))):
                raise ValueError('execution row must take exactly the accepted submission at declared paths')
            res, rinfo = self.resources(ctx['profile'], 'execution')
            root = ex['data_plan']['output_root']
            parent, cap = root.rsplit('/', 1)
            if not parent or not cap:
                raise ValueError(f'bad output root {root}')
            sdir = cdir / 'execution'
            mats, rec['execution_materials'] = self.stage_materials(
                ex, sdir, ctx['store'], configs={}, nested={acc[0]: (ctx['submission'], acc[1:])})
            expected = list(ex['expected_outputs'])
            cmd = ec.command_line(ex['argv'], file_kib=rinfo['workspace_mib'] * 1024,
                                  output_root=root if 'execution' in self.precreate_output else None)
            st = Stage('execution', argv=cmd, materials=[*self.runtime_materials('execution'),
                                                        *ctx['bin']['execution'], *mats],
                       resources=res, seconds=rinfo['seconds'], outputs=[f'{cap}/{n}' for n in expected],
                       output_root=parent, allow_failure=True, output_max_bytes=self.output_max_bytes,
                       output_suffixes=self.output_suffixes)
            rec['execution_command'] = cmd
            with holding(ctx, 1, res.gpu):
                xo = await run_stages([st], sdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(xo.get('cleanup_all_gone'))
            erec = execution_record(case, xo, expected, cap)
            out_root = Path(xo['outputs']['execution']) / cap if erec['status'] == 'completed' else None
            rec['execution'] = erec
            _write(sdir / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            # ---- judge
            ju = rows['judge']
            up = stage_input(ju)
            if accepted_paths(ju) or up is None:
                raise ValueError('judge row must take the execution capture and never the submission')
            up_path, up_stage, allow_missing, up_file = up
            if up_stage != 'execution' or (erec['status'] != 'completed' and not allow_missing):
                raise ValueError('judge upstream contract not met')
            receipts = stage_receipts(erec)
            configs = {c['guest_path']: resolve_template(c['template'], receipts)
                       for c in ju['data_plan']['configs']}
            rec['judge_config'] = configs
            jdir = cdir / 'judge'
            nested, files_in = {}, {}
            if up_file:              # one file of the capture, placed inside the /stage tree
                if erec['status'] == 'completed':
                    files_in[up_path] = out_root / up_file
            elif erec['status'] == 'completed':
                nested[up_path] = out_root
            else:
                upstream = jdir / 'empty-upstream'
                upstream.mkdir(parents=True)
                nested[up_path] = upstream
            res, rinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.stage_materials(ju, jdir, ctx['store'], configs=configs,
                                                                nested=nested, files_in=files_in)
            jroot = ju['data_plan']['output_root']
            jparent, jname = jroot.rsplit('/', 1)
            cmd = ec.command_line(ju['argv'], file_kib=rinfo['workspace_mib'] * 1024,
                                  output_root=jroot if 'judge' in self.precreate_output else None)
            st = Stage('judge', argv=cmd, materials=[*self.runtime_materials('judge'), *ctx['bin']['judge'], *mats],
                       resources=res, seconds=rinfo['seconds'],
                       outputs=[f'{jname}/{n}' for n in ju['expected_outputs']], output_root=jparent,
                       output_max_bytes=self.report_max_bytes * 4)
            rec['judge_command'] = cmd
            with holding(ctx, 1, res.gpu):
                jo = await run_stages([st], jdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            # ---- host re-check and decoding
            report_path = Path(jo['outputs']['judge']) / jname / self.report_name
            report = load_report(report_path, self.report_max_bytes)
            decoded = self.decode(self.task_id, report, case, erec)
            ctx.setdefault('reports', {})[case] = (report, decoded)
            shutil.copyfile(report_path, cdir / self.report_name)
            rec.update(report_sha256=sha256_file(report_path), valid=decoded['valid'], status=decoded['status'],
                       score_percent=decoded['score_percent'], decoded=decoded)
            rec['comparison'] = self.compare(case, cdir / self.report_name, erec)
            rec['ok'] = bool(xo.get('cleanup_all_gone')) and bool(jo.get('cleanup_all_gone'))
        except BaseException as exc:  # noqa: BLE001 - recorded, next case continues
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
        rec['wall_seconds'] = round(time.monotonic() - t0, 3)
        rec['host_bytes'] = tree_bytes(cdir)
        _write(cdir / 'case.json', rec)
        return rec

    def compare(self, case: str, new_report: Path, erec: dict) -> dict:
        old_dir = self.path('old_cases') / case
        old_report = old_dir / 'judge/outputs' / self.report_name
        out: dict = {'old_record': str(old_report) if old_report.exists() else None}
        receipt = old_dir / 'execution/receipt.json'
        if receipt.exists():
            r = json.loads(receipt.read_bytes())
            old_out = r.get('outputs') or {}
            out['old_execution'] = {'status': r.get('status'), 'outputs': old_out,
                                    'elapsed_seconds': ((r.get('execution_evidence') or {}).get('native') or {}).get('elapsed_seconds')}
            out['execution_outputs_identical'] = {n: old_out.get(n) == (erec.get('outputs') or {}).get(n, {}).get('sha256')
                                                  for n in old_out}
        if old_report.exists():
            summary = comparison_summary(old_report, new_report, 'score_percent')
            _write(new_report.parent / 'comparison.json', summary)
            out.update({k: v for k, v in summary.items() if k != 'differences'})
            out['differences_head'] = summary['differences'][:20]
        return out

    # ------------------------------------------------------------------ the TaskSpec contract
    async def run_cases(self, cases, rows: dict, ctx: dict, parallel: int) -> tuple[dict, dict]:
        """The case loop of every C2 evaluation on this chain: :func:`run_cases`
        over :meth:`case`, reports back in corpus order, peak Pods/GPUs added to the evidence."""
        retried: dict = {}

        async def one(c):
            # A case that failed for an infrastructure reason (Pod reclaimed, vanished
            # or not started) is run again on its own in fresh Pods; the other cases' results stand.
            tries = []
            limit = case_tries()
            for k in range(1, limit + 1):
                rec = await self.case(c, rows[c], ctx)
                if k == limit or not retryable_case(rec):
                    break
                tries.append(set_aside_case(ctx['run_dir'], c, k, rec))
            if tries:
                retried[c] = len(tries)
                if isinstance(rec, dict):
                    rec['earlier_tries'] = tries
                    if (ctx['run_dir'] / 'cases' / c / 'case.json').is_file():
                        _write(ctx['run_dir'] / 'cases' / c / 'case.json', rec)
            return rec

        results, evidence = await run_cases(cases, one, parallel)
        evidence['case_retries'] = retried
        corpus_ordered_reports(ctx, cases)
        evidence['peak_alive'] = ctx['gauge'].record() if 'gauge' in ctx else None
        return results, evidence

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        from caesrbench.agentpod.backend import get_backend
        parallel = resolve_parallel(parallel_cases)      # refused before anything is created
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': self.task_id, 'order_id': order_id, 'start_utc': _utc(), 'ok': False,
                          'cleanup_all_gone': True, 'score': None, 'submission': str(submission_dir),
                          'parallel': {'parallel_cases': parallel}}
        ctx: dict = {'run_dir': run_dir, 'order_id': order_id, 'kube': kube or get_backend(), 'cleanups': [],
                     'store': run_dir / 'host/store', 'gauge': PodGauge()}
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
            subtrees = sorted({rel for m in self.runtime_mounts.values() for _, _, rel in m})
            overview['runtime'] = ec.verify_runtime(self.path('runtime'), self.runtime_manifest_sha256, subtrees)
            b = self.launchers(ctx['profile'], run_dir / 'host')
            ctx['bin'] = b['mounts']
            _write(run_dir / 'inputs.json', {
                'task': self.task_id, 'sources': {k: str(self.path(k)) for k in self.sources},
                'invocations_sha256': sha256_file(self.path('invocations')),
                'binding_sha256': loaded['binding_sha256'], 'runtime_manifest_sha256': self.runtime_manifest_sha256,
                'runtime': overview['runtime'], 'launchers': b['record'], 'prevalidation': overview['prevalidation'],
                'stage_gpu': self.stage_gpu, 'notes': self.notes})
            results, overview['parallel'] = await self.run_cases(cases, rows, ctx, parallel)
            overview['results'] = results
            overview['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent',
                                                                 'report_sha256', 'error', 'wall_seconds', 'host_bytes')}
                                       | {'byte_identical_to_old': (r.get('comparison') or {}).get('byte_identical')}
                                       for c, r in results.items()}
            scores = [r.get('score_percent') for r in results.values()]
            overview['ok'] = bool(results) and all(r['ok'] for r in results.values())
            full = cases == ec.corpus_order(loaded['static_input']['binding'], loaded['invocations'])
            if full and self.aggregate is not None and overview['ok']:
                agg = self.aggregate(self.task_id, ctx['reports'])
                overview['aggregate'] = agg
                overview['score'] = agg['score']
            else:
                overview['aggregate'] = 'partial' if not full else 'mean'
                overview['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        except BaseException as exc:  # noqa: BLE001
            overview['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(overview, run_dir, t0, ctx['cleanups'])

    def _finish(self, overview: dict, run_dir: Path, t0: float, cleanups=()) -> dict:
        overview['cleanup_all_gone'] = all(c is True for c in cleanups)
        overview['stage_runs'] = len(cleanups)
        overview['end_utc'] = _utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        overview['host_bytes'] = tree_bytes(run_dir)
        overview['host_process'] = host_process()
        _write(run_dir / 'run.json', overview)
        return overview


# --------------------------------------------------------------------------- D4 decoder
def decode_d4(corpus: dict, dispatch_schema: str | None = None):
    """D4 per-case consumer: ``d4_adapter.decode_result`` (lines 240-267) on one report, with a
    host-built lifecycle (``{case: status evaluated, cleanup confirmed, evidence}``) in place of
    the old authenticated guest receipts (the host record's status/capture failures replace
    ``stages['execution']``). ``dispatch_schema``: the per-case cloth check (D4.3,
    ``d43-per-case-v1``, ``d4_adapter.py:241-242``)."""
    def decode(task_id: str, report: dict, case: str, record: dict) -> dict:
        from caesrbench.harbor.tasks.d4 import _native_rows, gate_native_report
        from caesrbench.tasks.c2_common.reporting import TAILS
        if dispatch_schema is not None and report.get('dispatch_schema') != dispatch_schema:
            raise ValueError('Expected versioned single-case cloth report')
        rows = _native_rows(report)
        if (len(rows) != 1 or rows[0].get('case', rows[0].get('case_id')) != case
                or type(rows[0].get('valid')) is not bool):
            raise ValueError('D4 report must contain exactly its case and validity')
        row = rows[0]
        failures = record.get('capture_failures')
        if not isinstance(failures, dict) or not set(failures) <= {case} or any(not isinstance(v, str) or not v
                                                                               for v in failures.values()):
            raise ValueError('D4 requires explicit capture failure evidence')
        if (record['status'] == 'candidate_failed' or case in failures) and row['valid']:
            raise ValueError('Confirmed execution failure must remain invalid in native judge')
        evidence = [{'stage_id': 'execution', 'host_record': True, 'status': record['status']}]
        projection = gate_native_report(task_id, report, corpus, case_lifecycle={
            case: dict(status='evaluated', cleanup_confirmed=True, evidence=evidence)})
        converted = projection['result_gate']['cases'][0]
        invalid = case in projection['coverage']['invalid_cases']
        scores = {} if converted['status'] == 'infrastructure_error' else {
            f'tail_{t}': 0. if invalid else row[f'score_tail_{t}'] for t in TAILS}
        primary = projection['primary_metric']          # 'scores.tail_25.avg'
        key = primary.split('.')[1] if primary.startswith('scores.') else 'tail_25'
        return {'valid': bool(row['valid']) and not invalid, 'status': converted['status'], 'scores': scores,
                'primary_metric': primary, 'score_percent': scores.get(key), 'evidence': evidence}
    return decode


def aggregate_d4(corpus: dict):
    """D4 corpus aggregation: ``d4_adapter.summarize_result`` (lines 269-286): the native rows of
    every case report, each with its decoded status and confirmed cleanup, through
    ``gate_native_report`` -> ``summarize_native_report`` (12-case / 6+6 denominators, D4.2
    family verdict, D4.5 success verdict). ``score`` = the gated ``primary_score``."""
    def aggregate(task_id: str, reports: dict) -> dict:
        from caesrbench.harbor.tasks.d4 import _native_rows, gate_native_report
        rows, facts = [], {}
        for case, (report, decoded) in reports.items():
            native = _native_rows(report)
            if len(native) != 1 or native[0].get('case', native[0].get('case_id')) != case:
                raise ValueError('D4 aggregation native case mismatch')
            rows.extend(native)
            facts[case] = dict(status=decoded['status'], cleanup_confirmed=True, evidence=decoded['evidence'])
        g = gate_native_report(task_id, {'cases': rows}, corpus, case_lifecycle=facts)
        return {'score': g['primary_score'], 'primary_metric': g['primary_metric'], 'scores': g['scores'],
                'task_verdict': g['task_verdict'], 'coverage': g['coverage'], 'result_gate': g['result_gate']}
    return aggregate
