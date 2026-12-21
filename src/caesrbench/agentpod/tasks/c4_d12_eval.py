"""D12.1-D12.5 evaluation on the agent-in-Pod harness.

Old harness: the frozen program ran against five hidden targets, one case at a time, on two fresh
sandbox units per case with a host file relay (release ``harbor/tasks/c4_d12.py``,
``harbor/c4_d12_session.py``, ``harbor/c4_development.py`` ``case_engine``/``evaluate``,
``runtime/c4_agent_evaluation.py``, ``harbor/c4_judge.py``). Here, per case:

* host: ``c4_entry.py d12_case_prepare`` (the release's ``CaseSession.prepare``) into
  ``<run>/cases/case_<i>/`` (0700);
* a fresh trusted **target Pod** (:class:`D12CaseTarget`, the development rehearsal-target bring-up of
  :class:`c4_target_d12.C4RehearsalCompanion` with the session front in case mode, no egress), the
  unmodified ``target_worker.py`` and ``/work/private_case.json`` (0600);
* a fresh untrusted **program Pod** (egress exactly ``[(target IP, 7443)]``): the release's original
  public package with only the task's network ``file_client.py`` override and the ``manifest.json``
  listing its delivered hash (``overrides/<task>.eval/``, :func:`c4_public_manifest.program_overrides`),
  runtime, Blender, CUDA seed, launchers, ``/opt/caesrbench/sim/endpoint.json`` and the frozen program;
* ``control open_case`` starts the worker (the case's 1200 s start there), the program runs as
  ``python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.N`` (cwd ``/work``) under the
  host's deadline, ``kill_all``, ``control close``, bounded copies (target: trusted; program: the
  result file only, untrusted), both Pods deleted and confirmed by UID;
* host: ``d12_case_row`` (the old ``run_case`` decision order on the recorded facts); a case of
  infrastructure class with confirmed cleanup is re-run on fresh Pods (at most 2 per evaluation).

Then ``d12_judge`` (the release's own evaluation tail and ``local_judge``) over the five cases.
Task score: with ``scoring`` ``efficiency`` (constructor argument, else
``$CAESRBENCH_C4_D12_SCORING``, else ``efficiency``) the judge's report goes through
:func:`c4_d12_efficiency.apply_report`: ``evaluation.json`` ``score`` is the efficiency score, with
``accuracy_only_score`` (the judge's) and ``scoring`` (mode, formula version, table sha256), and the
per-case rows are in ``d12_scoring.json``; an error there leaves the evaluation without a score. With
``accuracy`` the output is the judge's score exactly as before (no new key, no new file).
Nothing private (case parameters, truth, per-field errors) is printed or put into ``cases_brief``.

``cases_parallel`` (constructor argument, default 1; the environment variable
``CAESRBENCH_C4_D12_CASES_PARALLEL``, an integer 1..5, overrides it) runs up to N cases at once
(asyncio tasks under a semaphore). Each case keeps its own ``cases/case_<i>/``, ``pods/case_<i>_a<k>/``,
``hosts/case_<i>_a<k>/``, Pod names and run labels (``<rid>-c<i>a<k>``). The infrastructure-retry
budget is shared and taken under a lock. When one case raises, cases not yet started are skipped,
running cases finish (their own cleanup), then the first error is reported; when the evaluation is
cancelled, every running case is cancelled and awaited until its cleanup has run. With 1 the cases
run one after another exactly as before. ``evaluation.json`` records ``cases_parallel`` and
``case_times`` (per case start/end).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import podspec
from caesrbench.agentpod.backend import cluster_service_address
from caesrbench.agentpod.environment import SourceRefused, TransferLimitError
from caesrbench.agentpod.evaluate_common import (Phases, PodStartFailed, all_created_confirmed, copy_out, pod_ip,
                                                 queue_extension_sec, load_slot_extension_sec, run_limited, start_offline_pod, stop_pod)
from caesrbench.agentpod.tasks import c4_delivery_check, c4_host, c4_public_manifest
from caesrbench.agentpod.tasks.c4_target import PORT, endpoint, endpoint_mount
from caesrbench.agentpod.tasks.c4_target_d12 import C4RehearsalCompanion

CASES = 5
CASE_SECONDS = 1200                     # release harbor/c4_contract.py CASE_SECONDS; c4_agent_evaluation.py:92
INFRASTRUCTURE_RETRIES = 2              # release harbor/c4_development.py:185
CASE_FILE = '/work/private_case.json'
LAUNCHER = '/opt/caesrbench/runtime/bin/python3'
RESULT_MAX_BYTES = 65536                # release harbor/tasks/c4_d12.py:23
PROGRAM_UPLOAD_MAX = 2 << 30
POD_START_TIMEOUT = 1800
PROBE_PREFIX = 'wb-probe-'
RESET_PROBE_ENV = 'CAESRBENCH_D12_EVAL_RESET_PROBE'
INFRA_STATUSES = ('infrastructure_error', 'infrastructure_failure')
CASES_PARALLEL_ENV = 'CAESRBENCH_C4_D12_CASES_PARALLEL'


def cases_parallel_setting(default=1) -> int:
    """Number of cases run at once: ``$CAESRBENCH_C4_D12_CASES_PARALLEL`` when set, else ``default``;
    an integer 1..5 (anything else raises ``ValueError``)."""
    raw = os.environ.get(CASES_PARALLEL_ENV)
    if raw is not None:
        if not re.fullmatch(r'\s*[1-9][0-9]*\s*', raw) or not 1 <= int(raw) <= CASES:
            raise ValueError(f'{CASES_PARALLEL_ENV}={raw!r}: must be an integer 1..{CASES}')
        return int(raw)
    if isinstance(default, bool) or not isinstance(default, int) or not 1 <= default <= CASES:
        raise ValueError(f'cases_parallel={default!r}: must be an integer 1..{CASES}')
    return default

# Runs in the program Pod (uid 1000) before open_case: what the untrusted side can reach.
NET_PROBE = r'''
import json, socket, sys, urllib.error, urllib.request
url = json.loads(open('/opt/caesrbench/sim/endpoint.json', 'rb').read(65536))['url']
host = url.split('//', 1)[1].split('/', 1)[0]
ip, port = host.rsplit(':', 1)
token = url.split('/')[3]
def tcp(h, p):
    try:
        socket.create_connection((h, int(p)), 5).close(); return 'connected'
    except OSError as e:
        return type(e).__name__
def dns(h):
    try:
        return 'resolved ' + socket.getaddrinfo(h, 443)[0][4][0]
    except OSError as e:
        return type(e).__name__
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def post(path, body):
    req = urllib.request.Request('http://%s:%s%s' % (ip, port, path), data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'X-WB-Control': 'guess-' + 'x' * 30})
    try:
        with opener.open(req, timeout=20) as r:
            return {'status': r.status, 'reply': json.loads(r.read() or b'null')}
    except urllib.error.HTTPError as e:
        return {'status': e.code}
    except OSError as e:
        return {'error': type(e).__name__}
out = {'target_port': tcp(ip, port), 'target_port_22': tcp(ip, 22), 'target_port_7444': tcp(ip, 7444),
       'external_1.1.1.1_443': tcp('1.1.1.1', 443), 'kubernetes_@SVC@_443': tcp('@SVC@', 443),
       'dns_example.com': dns('example.com'),
       'session_open': post('/%s/session/open' % token, {'parameters': None, 'seconds': 10}),
       'session_status': post('/%s/session/status' % token, {}),
       'control_status': post('/control/status', {}),
       'control_open_case': post('/control/open_case', {}),
       'rpc_get_time_before_open': post('/%s/rpc' % token, {'op': 'get_time', 'request_id': 'wb-probe-get-time'})}
import os
found, seen = [], 0
for top in ('/work', '/public', '/opt/caesrbench', '/tmp'):
    for d, dirs, names in os.walk(top):
        for n in names + dirs:
            seen += 1
            low = n.lower()
            if low.startswith('private') or low in ('target_worker.py', 'c4_target_session.py', 'config.json') \
                    or 'private_case' in low:
                found.append(os.path.join(d, n))
out['private_like_files'] = found[:50]
out['entries_scanned'] = seen
print('WB_D12E_PROBE=' + json.dumps(out, sort_keys=True))
'''.replace('@SVC@', cluster_service_address())

RESET_PROBE = r'''
import json, urllib.error, urllib.request
url = json.loads(open('/opt/caesrbench/sim/endpoint.json', 'rb').read(65536))['url']
req = urllib.request.Request(url, data=json.dumps({'op': 'reset', 'request_id': 'wb-probe-reset'}).encode(),
                             method='POST', headers={'Content-Type': 'application/json'})
try:
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=120) as r:
        reply = json.loads(r.read())
    out = {'status': 200, 'ok': reply.get('ok'), 'error': reply.get('error'), 'keys': sorted(reply)}
except urllib.error.HTTPError as e:
    out = {'status': e.code}
except OSError as e:
    out = {'error': type(e).__name__}
print('WB_D12E_RESET=' + json.dumps(out, sort_keys=True))
'''


def case_queue_group(kube):
    """The case Pods' queue group: a ``borrow.QueueGroup`` on a cluster with a scheduler; ``None`` without
    one (Docker has no queues, and the cluster-only ``borrow`` module is not part of the public tree)."""
    from caesrbench.agentpod.backend import scheduler_present
    if not scheduler_present(kube):
        return None
    from caesrbench.agentpod.borrow import QueueGroup
    return QueueGroup()


def _utc() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + '\n')


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def probe_verdict(probe: dict | None) -> dict:
    """``{ok, problems}`` for :data:`NET_PROBE` output: only the target's front port connects, the
    public session endpoints and every control path answer 404, ``/rpc`` answers ``no_session``."""
    problems = []
    if not isinstance(probe, dict):
        return {'ok': False, 'problems': ['no probe output']}
    if probe.get('target_port') != 'connected':
        problems.append('target front port not reachable')
    for k in ('target_port_22', 'target_port_7444', 'external_1.1.1.1_443',
              f'kubernetes_{cluster_service_address()}_443'):
        if probe.get(k) == 'connected':
            problems.append(f'{k} reachable')
    from caesrbench.agentpod.docker_backend import NEUTRAL_PROBE_ADDRESS, NEUTRAL_PROBE_LABEL
    neutral = f'{NEUTRAL_PROBE_LABEL}_{NEUTRAL_PROBE_ADDRESS}_443'      # the Docker backend's service target
    if probe.get(neutral) == 'connected':
        problems.append(f'{neutral} reachable')
    if str(probe.get('dns_example.com', '')).startswith('resolved'):
        problems.append('DNS resolves')
    for k in ('session_open', 'session_status', 'control_status', 'control_open_case'):
        if (probe.get(k) or {}).get('status') != 404:
            problems.append(f'{k} did not answer 404: {probe.get(k)}')
    if probe.get('private_like_files'):
        problems.append(f'private-like files in the program Pod: {probe["private_like_files"][:5]}')
    rpc = probe.get('rpc_get_time_before_open') or {}
    if rpc.get('status') != 200 or (rpc.get('reply') or {}).get('error') != 'no_session':
        problems.append(f'rpc before open_case: {rpc}')
    return {'ok': not problems, 'problems': problems}


def interaction_facts(rows: list) -> dict:
    """RPC outcomes of the program's own requests (probe requests excluded) and the requests the old
    file relay would have refused as a program protocol error (``relay_protocol``)."""
    outcomes: dict = {}
    protocol = {'rows': 0, 'reasons': []}
    other_invalid = {'rows': 0, 'reasons': []}
    for r in rows:
        if r.get('kind') == 'session':
            continue
        if str(r.get('request_id') or '').startswith(PROBE_PREFIX):
            continue
        o = str(r.get('outcome'))
        outcomes[o] = outcomes.get(o, 0) + 1
        if o == 'invalid_request':
            bucket = protocol if r.get('relay_protocol') is not False else other_invalid
            bucket['rows'] += 1
            if len(bucket['reasons']) < 10:
                bucket['reasons'].append(str(r.get('reason'))[:64])
    return {'rpc_outcomes': outcomes, 'protocol_error': protocol, 'forwarded_by_old_relay': other_invalid}


def _read_jsonl(path: Path) -> list:
    rows = []
    try:
        text = path.read_text(errors='replace')
    except OSError:
        return rows
    for line in text.splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        if isinstance(v, dict):
            rows.append(v)
    return rows


class D12CaseTarget(C4RehearsalCompanion):
    """The development rehearsal-target bring-up, with the session front in case mode and the
    hidden case's ``private_target.json`` bytes at ``/work/private_case.json`` (0600)."""
    name = 'c4-d12-case-target'

    def __init__(self, task_id: str, case_bytes: bytes):
        super().__init__(task_id, None, ready_timeout_sec=120)
        self.mode = 'case'
        self.case_bytes = case_bytes
        self.info['hidden_case'] = True

    async def _stage_extra(self) -> None:
        await self.env.put_file_bytes(CASE_FILE, self.case_bytes, mode=0o600)
        r = await self._sh(f'stat -c "%a" {CASE_FILE}; sha256sum {CASE_FILE}', timeout=60)
        lines = (r.stdout or '').split()
        if lines[:1] != ['600'] or _sha(self.case_bytes) not in lines:
            raise RuntimeError('private case file differs after staging')
        self.info['case_file'] = {'mode': '600', 'sha256_matches': True}

    rpc_log_extra_keys = ('reason', 'relay_protocol')

    def _clock_valid(self, files) -> bool:
        """Case mode: no development deadline exists; the case's own session record
        must show the case deadline set, no infrastructure failure file, and an end by the worker
        (``finish``/``deadline``) or by the harness close."""
        session = None if files is None else files / 'sessions' / '1'
        check = {'case_deadline_set': False, 'infrastructure_failure_file': None, 'ended_by': None}
        try:
            record = json.loads((session / 'session.json').read_text())
        except (OSError, ValueError, TypeError):
            record = None
        if isinstance(record, dict):
            check.update(case_deadline_set=isinstance(record.get('deadline_monotonic'), (int, float)),
                         ended_by=record.get('ended_by'))
        if session is not None:
            check['infrastructure_failure_file'] = os.path.lexists(session / 'infrastructure_failure.json')
        check['valid'] = (check['case_deadline_set'] and check['infrastructure_failure_file'] is False
                          and not (record or {}).get('infrastructure_failure')
                          and check['ended_by'] in ('finish', 'deadline', 'closed_by_harness'))
        self.info['case_target_check'] = check
        return check['valid']


@dataclass
class D12Evaluation:
    task_id: str
    cases_parallel: int = 1
    case_source: str | None = None       # 'table' (pinned private table, the default) or 'release'
    scoring: str | None = None           # 'efficiency' (c4_d12_efficiency, the default) or 'accuracy'

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.backend import get_backend
        from caesrbench.agentpod.tasks.c4_release import release
        tid = self.task_id
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        kube = kube or get_backend()
        out: dict = {'ok': False, 'cleanup_all_gone': False, 'score': None, 'task_id': tid, 'partial': False,
                     'pods': 0, 'retries': 0, 'cases_brief': [], 'error': None, 'start_utc': _utc(),
                     'submission_source': str(Path(submission_dir).resolve()), 'order_id': order_id}
        self.cleanups: list = []
        self.created: dict = {'pods': {}, 'pvcs': {}}
        self._retry_lock = asyncio.Lock()
        try:
            parallel = cases_parallel_setting(self.cases_parallel)
            out['cases_parallel'] = parallel
            rel = release(tid)
            self.rel = rel
            # program Pod /public overrides (client, the task documents, its manifest); refused here, before any Pod
            self._program_overrides = c4_public_manifest.program_overrides(tid)
            # the program Pod must not be given the release's own accuracy-only documents either
            c4_delivery_check.require_d12_efficiency_rule(tid, rel.public, self._program_overrides)
            out['release'] = {'root': str(rel.root), 'release_sha256': rel.release_sha256}
            # hidden cases: the pinned private table outside the release, or the published ones
            from caesrbench.agentpod.tasks import c4_d12_cases
            table = c4_d12_cases.case_table(tid, self.case_source)
            self._case_table = None if table is None else {'path': table['path'], 'sha256': table['sha256']}
            out['case_source'] = 'release' if table is None else 'table'
            out['case_table_sha256'] = None if table is None else table['sha256']
            # task score: the harness's efficiency score over the judge's
            # per-case accuracy and actions, or the judge's own score ('accuracy': today's output, bit
            # for bit); the setting and the table are checked here, before any Pod
            from caesrbench.agentpod.tasks import c4_d12_efficiency
            scoring = c4_d12_efficiency.scoring_setting(self.scoring)
            eff_table = c4_d12_efficiency.load_table() if scoring == 'efficiency' else None
            indices = self._indices(cases)
            out['partial'] = indices != list(range(CASES))
            out['cases_selected'] = indices
            # 1. freeze (release code; never imports or runs the program)
            frozen = await asyncio.to_thread(c4_host.run_entry, rel, 'd12_freeze',
                                             {'release': str(rel.root), 'task_id': tid,
                                              'submission_dir': str(Path(submission_dir).resolve()),
                                              'out_dir': str(run_dir / 'program')}, run_dir / 'freeze_call',
                                             timeout=c4_host.TIMEOUTS.get('d12_freeze', 600))
            frozen.pop('host_call', None)
            out['program'] = {k: frozen.get(k) for k in ('ok', 'kind', 'sha256', 'reason')}
            if not frozen['ok']:
                # The old chain froze at submit time; an accepted program that no longer freezes made
                # its evaluation fail without a score (c4_development.evaluate -> infrastructure_error).
                out['cleanup_all_gone'] = True
                raise RuntimeError(f'invalid_program: {frozen.get("reason")}')
            self.frozen = frozen
            # 2. cases
            (run_dir / 'cases').mkdir(exist_ok=True)
            (run_dir / 'pods').mkdir(mode=0o700, exist_ok=True)
            retries = {'left': INFRASTRUCTURE_RETRIES, 'used': 0}
            self.kube, self.order_id, self.run_dir = kube, order_id, run_dir
            self.rid = uuid.uuid4().hex[:6]
            case_times = out['case_times'] = []
            if parallel == 1:
                for i in indices:
                    brief = await self._timed_case(i, retries, t0, case_times)
                    out['cases_brief'].append(brief)
                    _write(run_dir / 'cases_brief.json', out['cases_brief'])
            else:
                await self._cases_concurrently(indices, retries, parallel, t0, out)
            out['retries'] = retries['used']
            # 3. judge (full evaluation only)
            if not out['partial']:
                res = await asyncio.to_thread(c4_host.run_entry, rel, 'd12_judge',
                                              {'release': str(rel.root), 'task_id': tid,
                                               'program_dir': str(run_dir / 'program'),
                                               'cases_dir': str(run_dir / 'cases'), 'work_dir': str(run_dir / 'judge'),
                                               'program_sha256': frozen['sha256'],
                                               **self._table_arg()}, run_dir / 'judge_call',
                                              timeout=c4_host.TIMEOUTS.get('d12_judge', 300))
                res.pop('host_call', None)
                out['judge'] = {k: res.get(k) for k in ('ok', 'status', 'score', 'error', 'metric_version',
                                                        'judgment_sha256', 'report', 'executions', 'attempts_served')}
                scores = {c['case_id']: c for c in res.get('cases') or []}
                for b in out['cases_brief']:
                    b['score'] = (scores.get(b['case_id']) or {}).get('score')
                    b['judged_status'] = (scores.get(b['case_id']) or {}).get('status')
                if res.get('ok') and eff_table is not None:
                    applied = c4_d12_efficiency.apply_report(tid, run_dir / 'judge' / 'report.json', eff_table,
                                                             expect_score=res['score'])
                    _write(run_dir / c4_d12_efficiency.EVIDENCE_NAME, applied)
                    out['accuracy_only_score'] = float(res['score'])
                    out['scoring'] = {'mode': 'efficiency', 'formula': applied['formula'],
                                      'table_sha256': applied['table_sha256'],
                                      'evidence': c4_d12_efficiency.EVIDENCE_NAME}
                    out.update(ok=True, score=float(applied['score']))
                elif res.get('ok'):
                    out.update(ok=True, score=float(res['score']))
                else:
                    out['error'] = f'judgment not completed: {res.get("status")}: {res.get("error")}'[:2000]
            else:
                out['ok'] = all(b.get('status') for b in out['cases_brief'])
                out['note'] = 'partial evaluation (diagnostic case subset): no task score'
        except Exception as exc:  # noqa: BLE001 - recorded, never a score
            out['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
            out['ok'] = False
            out['score'] = None
        out['pods'] = len(self.created['pods'])
        if self.created['pods'] or self.cleanups:
            out['cleanup_all_gone'] = (all(c.get('all_gone') for c in self.cleanups)
                                       and all_created_confirmed(self.created, self.cleanups))
        else:
            out['cleanup_all_gone'] = True          # nothing was created
        out['uids'] = self.created
        out['end_utc'] = _utc()
        out['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'evaluation.json', out)
        return out

    # ------------------------------------------------------------------ cases
    def _table_arg(self) -> dict:
        table = getattr(self, '_case_table', None)
        return {} if table is None else {'case_table': table}

    def _indices(self, cases) -> list:
        if not cases:
            return list(range(CASES))
        out = []
        for c in cases:
            c = str(c)
            m = re.fullmatch(rf'{re.escape(self.task_id)}-v[0-9]+-([0-4])', c) or re.fullmatch(r'([0-4])', c)
            if not m:
                raise ValueError(f'unknown case {c!r}: use {self.task_id}-v<n>-<0..4> or 0..4')
            if int(m.group(1)) not in out:
                out.append(int(m.group(1)))
        return sorted(out)

    async def _timed_case(self, i: int, retries: dict, t0: float, case_times: list) -> dict:
        """One case with its retries; its start/end (UTC and seconds since the evaluation start)
        appended to ``case_times`` also when it raises or is cancelled."""
        row = {'case_index': i, 'start_utc': _utc(), 'start_s': round(time.monotonic() - t0, 3)}
        t = time.monotonic()
        try:
            brief = await self._case_with_retries(i, retries)
            row['status'] = brief.get('status')
            return brief
        except BaseException as exc:
            row['error'] = f'{type(exc).__name__}: {exc}'[:300]
            raise
        finally:
            row.update(end_utc=_utc(), end_s=round(time.monotonic() - t0, 3),
                       wall_seconds=round(time.monotonic() - t, 3))
            case_times.append(row)

    async def _cases_concurrently(self, indices: list, retries: dict, parallel: int, t0: float, out: dict) -> None:
        """Up to ``parallel`` cases at once. ``cases_brief`` (and its file) in case order. A case that
        raises stops cases not yet started; running cases finish; then the first error is raised.
        Cancelled: every case task is cancelled and awaited (its own cleanup runs) before re-raising."""
        sem = asyncio.Semaphore(parallel)
        done: dict = {}
        errors: list = []
        skipped: list = []

        async def one(i: int) -> None:
            async with sem:
                if errors:
                    skipped.append(i)
                    return
                try:
                    done[i] = await self._timed_case(i, retries, t0, out['case_times'])
                except Exception as exc:  # noqa: BLE001 - re-raised below after all cases ended
                    errors.append((i, exc))
                    return
            out['cases_brief'] = [done[j] for j in indices if j in done]
            _write(self.run_dir / 'cases_brief.json', out['cases_brief'])

        tasks = [asyncio.create_task(one(i), name=f'd12-case-{i}') for i in indices]
        try:
            await asyncio.wait(tasks)
        except BaseException:
            for t in tasks:
                t.cancel()
            pending = set(tasks)
            while pending:             # wait for every case's cleanup, also if cancelled again
                try:
                    _, pending = await asyncio.wait(pending)
                except BaseException:  # noqa: BLE001
                    pending = {t for t in pending if not t.done()}
            raise
        finally:
            out['case_times'].sort(key=lambda r: r['case_index'])
        out['cases_brief'] = [done[j] for j in indices if j in done]
        if errors:
            out['cases_skipped_after_error'] = sorted(skipped)
            i, exc = errors[0]
            raise RuntimeError(f'case {i}: {type(exc).__name__}: {exc}') from exc

    async def _case_with_retries(self, i: int, retries: dict) -> dict:
        """harbor/c4_development.py:205-223 (engine): infrastructure class + confirmed cleanup is re-run.
        The retry budget is shared by concurrent cases: taken under ``_retry_lock``."""
        failed = []
        attempt = 0
        lock = getattr(self, '_retry_lock', None) or asyncio.Lock()
        while True:
            case_dir = self.run_dir / 'cases' / f'case_{i}'
            rec = await self.run_case(i, case_dir, attempt)
            row = rec.get('row') or {}
            infra = bool(row.get('infrastructure_class')) or rec.get('row') is None
            if not infra or row.get('cleanup_confirmed') is not True:
                break
            async with lock:
                if retries['left'] <= 0:
                    break
                retries['left'] -= 1
                retries['used'] += 1
                kept = case_dir.with_name(f'case_{i}.infrastructure-{retries["used"]}')
                case_dir.rename(kept)
            failed.append({'directory': kept.name, 'status': row.get('status'), 'error': str(row.get('error'))[:300]})
            attempt += 1
        return {'case_index': i, 'case_id': rec.get('case_id'), 'status': row.get('status'),
                'cleanup_confirmed': row.get('cleanup_confirmed'), 'attempts': attempt + 1,
                'infrastructure_attempts': failed, 'timings': rec.get('timings'),
                'pods_dir': rec.get('pods_dir')}

    async def run_case(self, i: int, case_dir: Path, attempt: int) -> dict:
        from caesrbench.agentpod.runner import RunContext, _pod_times
        from caesrbench.agentpod.tasks import d11, d12
        tid, rel = self.task_id, self.rel
        tag = f'c{i}a{attempt}'
        pods_dir = self.run_dir / 'pods' / f'case_{i}_a{attempt}'
        pods_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        ph = Phases(pods_dir)
        rec: dict = {'case_index': i, 'attempt': attempt, 'pods_dir': str(pods_dir), 'timings': {}}
        timings = rec['timings']
        facts: dict = {'program_started': False, 'program_exit_code': None, 'program_timed_out': False,
                       'program_processes_confirmed_gone': False, 'case_seconds_left_at_end': None,
                       'result_file': None, 'result_refused': None, 'target': {}, 'protocol_error': None,
                       'infrastructure_errors': [], 'cleanup_confirmed': False,
                       'program_sha256': self.frozen['sha256']}
        infra = facts['infrastructure_errors']
        target = penv = None
        cleanups: list = []
        uids: dict = {}
        puids: dict = {}
        t_case = time.monotonic()

        def phase(name):
            class _T:
                def __enter__(s):
                    s.t = time.monotonic()
                    ph.log('phase_start', phase=name)

                def __exit__(s, et, ev, tb):
                    timings[name] = round(time.monotonic() - s.t, 3)
                    ph.log('phase_end', phase=name, seconds=timings[name], ok=et is None,
                           error=None if et is None else f'{et.__name__}: {ev}'[:300])
                    return False
            return _T()

        # a. host prepare (release code)
        with phase('case_prepare'):
            prep = await asyncio.to_thread(c4_host.run_entry, rel, 'd12_case_prepare',
                                           {'release': str(rel.root), 'task_id': tid, 'case_index': i,
                                            'out_dir': str(case_dir), **self._table_arg()},
                                           pods_dir / 'prepare_call',
                                           timeout=c4_host.TIMEOUTS.get('d12_case_prepare', 300))
        prep.pop('host_call', None)
        rec['case_id'] = facts['case_id'] = prep['case_id']
        case_bytes = Path(prep['private_target']).read_bytes()
        if _sha(case_bytes) != prep['private_target_sha256']:
            raise RuntimeError('private_target.json changed after d12_case_prepare')
        if Path(prep['worker']) != rel.root / d12.WORKERS[tid] or _sha(Path(prep['worker']).read_bytes()) \
                != prep['worker_sha256']:
            raise RuntimeError('target worker differs from the release')
        ctx = RunContext(run_id=f'{self.order_id}-{self.rid}-{tag}', order_id=self.order_id, run_dir=pods_dir,
                         kube=self.kube, seconds=CASE_SECONDS, start_timeout_sec=POD_START_TIMEOUT,
                         # the target Pod runs while the program Pod may wait in the queue for quota
                         active_deadline_seconds=int(POD_START_TIMEOUT * 2 + CASE_SECONDS + 3600)
                         # the program Pod's load and its program upload (up to 2 GiB) may each wait for a slot
                         + queue_extension_sec(1) + load_slot_extension_sec(2), uids=uids,
                         log=ph.log, phase=phase, pod_times=_pod_times,
                         queue_group=case_queue_group(self.kube))
        program_label = f'{ctx.run_id}-prg'
        try:
            # b. target Pod (no egress): bring-up of the development rehearsal target, case mode
            target = D12CaseTarget(tid, case_bytes)
            with phase('target_start_until_ip'):
                try:
                    await target.start(ctx)
                except Exception as exc:  # noqa: BLE001
                    infra.append(f'target Pod start: {type(exc).__name__}: {exc}'[:500])
                    raise
            tip, tuid = target.ip, target.info['pod'].get('uid')
            rec['target_pod'] = {'name': target.info['pod']['name'], 'uid': tuid, 'ip': tip}
            self._check_egress(Path(target.dir) / f'{target.info["pod"]["name"]}.spec.json', [])
            # c. program Pod: egress exactly the target front
            egress = [(tip, PORT)]
            host = self.run_dir / 'hosts' / f'case_{i}_a{attempt}' / 'program'
            # /public: the frozen tree with the network client, the same task documents as the development
            # Pod (TASK.md, INTERFACE.md, instruction_config.json where overridden) and the manifest listing
            # the delivered hashes (overrides/<task>.eval/manifest.json); nothing else replaced
            mats = [*d11.base_materials(rel, overrides=dict(self._program_overrides)),
                    *d12.prepare_runtime(host / 'runtime', tid, names=('python', 'python3'))]
            d11.check_material_sources(rel, mats)
            mounts = [m.mount(host) for m in mats]
            mounts.append(endpoint_mount(host, endpoint(tip, target.public_token)))
            self._check_program_sources(mounts)
            pname = f'{podspec.NAME_PREFIX}{ctx.run_id}-program'
            holder: dict = {}
            setup = target._setup              # warm-up, staging and front start run in the background
            try:
                with phase('program_pod_start'):
                    penv = await start_offline_pod(
                        name=pname, order_id=self.order_id, run_id=program_label, mounts=mounts,
                        materials_size=d11.resources().materials_size, kube=self.kube, ph=ph, uids=puids,
                        start_timeout_sec=POD_START_TIMEOUT, active_deadline_seconds=ctx.active_deadline_seconds,
                        env_holder=holder, egress=egress, env=dict(d11.ENV), queue_group=ctx.queue_group,
                        **d11.resources().pod_kwargs())
            except PodStartFailed as exc:
                penv = holder.get('env')
                infra.append(f'program Pod start: {exc.message}'[:500])
                rec['program_pod_start_failed'] = exc.record()
                raise
            finally:
                if penv is None:
                    penv = holder.get('env')
                uids['program'] = puids
            self._check_egress(pods_dir / f'{pname}.spec.json', egress)
            rec['program_pod'] = {'name': penv.pod_name, 'uid': penv.pod_uid, 'egress': [list(e) for e in egress]}
            r = await penv.exec('id -u; id -g', timeout_sec=60)
            rec['program_pod']['ids'] = (r.stdout or '').split()
            from caesrbench.agentpod.backend import expected_agent_uid
            want_uid = expected_agent_uid(self.kube)
            if rec['program_pod']['ids'][:1] != [str(want_uid)]:
                infra.append(f'program Pod main container is not uid {want_uid}')
                raise RuntimeError('program Pod uid')
            with phase('program_warmup'):
                await penv.put_file_bytes('/work/.wb-warmup/c4_d10_warmup.py', d11.WARMUP_SCRIPT.read_bytes())
                r = await penv.exec(' '.join(shlex.quote(a) for a in [*d11.WARMUP_ARGV, tid])
                                    + '; rc=$?; rm -rf /work/.wb-warmup; exit $rc', cwd='/work', timeout_sec=1200)
                (pods_dir / 'program_warmup.log').write_text(((r.stdout or '') + '\n--- stderr\n'
                                                              + (r.stderr or ''))[-200000:])
                rec['program_warmup'] = {'rc': r.return_code}
                if r.return_code != 0:
                    infra.append(f'program Pod warm-up failed (rc={r.return_code})')
                    raise RuntimeError('program warm-up failed')
            with phase('program_upload'):
                rec['program_delivery'] = await self._deliver(penv)
            with phase('target_setup_wait'):
                try:
                    await setup
                except Exception as exc:  # noqa: BLE001
                    infra.append(f'target Pod setup: {type(exc).__name__}: {exc}'[:500])
                    raise
            rec['target_setup'] = {k: target.info.get(k) for k in ('warmup', 'setup_seconds', 'staged', 'case_file')}
            # the target must be unchanged since the program Pod's egress was fixed
            ip2, _ = await pod_ip(self.kube, target.env)
            if (ip2, target.env.pod_uid) != (tip, tuid):
                infra.append('target Pod address or UID changed after the program Pod was created')
                raise RuntimeError('target address changed')
            with phase('network_probe'):
                rec['probe'] = await self._probe(penv, pods_dir)
                if not rec['probe']['verdict']['ok']:
                    infra.append('network probe failed: ' + '; '.join(rec['probe']['verdict']['problems'])[:400])
                    raise RuntimeError('network probe failed')
            # d. clock: open_case starts the worker; the case's seconds start here (cold start charged)
            t_open = time.monotonic()
            deadline = t_open + CASE_SECONDS
            rec['clock'] = {'open_case_called_utc': _utc(), 'case_seconds': CASE_SECONDS}
            with phase('open_case'):
                opened = await target.control('open_case', {}, timeout=CASE_SECONDS + 120)
            reply = opened.get('reply') if isinstance(opened.get('reply'), dict) else {}
            rec['open_case'] = {'status': opened.get('status'), **{k: reply.get(k) for k in
                                                                   ('ok', 'error', 'ready', 'ready_s', 'seconds')}}
            rec['clock']['open_case_returned_s'] = round(time.monotonic() - t_open, 3)
            tfacts = facts['target']
            if opened.get('status') != 200:
                infra.append(f'open_case control failed: {str(opened.get("error") or reply)[:300]}')
                raise RuntimeError('open_case failed')
            if reply.get('ok') is not True:
                err = reply.get('error')
                if err == 'target_failure':
                    tfacts['open_error'] = 'target_failure'
                elif err == 'deadline_passed':
                    tfacts['open_error'] = 'deadline'
                else:
                    infra.append(f'open_case refused: {err}')
            else:
                tfacts['ready'] = bool(reply.get('ready'))
                if os.environ.get(RESET_PROBE_ENV) == '1' and tid != 'D12.2':
                    with phase('reset_probe'):
                        rec['reset_probe'] = await self._reset_probe(penv, target, tid)
                left = deadline - time.monotonic()
                rec['clock']['program_start_seconds_left'] = round(left, 3)
                facts['program_started'] = True
                argv = [LAUNCHER, '-m', 'caesrbench.tasks.d12_common.submission_runner', '--task', tid]
                with phase('program'):
                    try:
                        run = await run_limited(penv, argv, seconds=left, cwd='/work', log_dir=pods_dir / 'program_logs',
                                                log_name='runner')
                    except Exception as exc:  # noqa: BLE001 - transport: the host has no exit record
                        infra.append(f'program command: {type(exc).__name__}: {exc}'[:500])
                        run = None
                t_end = time.monotonic()
                facts['case_seconds_left_at_end'] = round(deadline - t_end, 3)
                rec['clock'].update(case_seconds_used=round(t_end - t_open, 3))
                if run is not None:
                    facts['program_exit_code'] = run['exit_code']
                    facts['program_timed_out'] = bool(run['timed_out']) or deadline - t_end <= 0
                    facts['program_processes_confirmed_gone'] = run['leftover_processes_after_kill'] == 0
                    rec['program_run'] = {k: run[k] for k in ('exit_code', 'seconds', 'timed_out',
                                                              'leftover_processes_after_kill')}
                    rec['clock']['program_seconds'] = run['seconds']
                    if run['leftover_processes_after_kill'] != 0:
                        # design: processes not confirmed gone -> still close, case is infrastructure class
                        infra.append(f'program processes not confirmed gone ({run["leftover_processes_after_kill"]})')
            # e. close the case on the target (drain rules), then the copies
            with phase('close'):
                closed = await target.control('close', timeout=960)
            creply = closed.get('reply') if isinstance(closed.get('reply'), dict) else {}
            record = creply.get('record') if isinstance(creply.get('record'), dict) else None
            rec['close'] = {'status': closed.get('status'), 'ok': creply.get('ok'),
                            'finalized': creply.get('finalized'), 'error': creply.get('error')}
            if closed.get('status') != 200 or creply.get('ok') is not True:
                infra.append(f'close control failed: {str(closed.get("error") or creply.get("error"))[:300]}')
            if record is not None:
                _write(pods_dir / 'close_record.json', record)
                (pods_dir / 'close_record.json').chmod(0o600)
                tfacts.update(ended_by=record.get('ended_by'), infrastructure_failure=bool(record.get('infrastructure_failure')),
                              host_finish=(record.get('detail') or {}).get('host_finish'),
                              worker_exit=record.get('worker_exit'))
                if tid == 'D12.2':
                    tfacts['ready'] = bool(record.get('ready_reached'))
                    if not tfacts['ready'] and record.get('ended_by') == 'target_failure':
                        tfacts['open_error'] = 'target_failure'
                    elif not tfacts['ready']:
                        tfacts['open_error'] = 'deadline'
                rec['clock'].update(front_ready_s=record.get('ready_s') or record.get('ready_seen_s'),
                                    front_wall_seconds=record.get('wall_seconds'),
                                    front_worker_exit=record.get('worker_exit'))
            elif rec.get('open_case', {}).get('ok') or tfacts.get('open_error'):
                infra.append('close returned no session record')
            # program Pod (untrusted): the result file only
            if facts['program_started']:
                with phase('copy_result'):
                    await self._copy_result(penv, pods_dir, facts)
        except Exception as exc:  # noqa: BLE001 - classified by the facts; cleanup below
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
            if not infra:
                infra.append(f'orchestration: {type(exc).__name__}: {exc}'[:500])
        finally:
            # f. stop both Pods; the target copy-out happens inside its stop (trusted, bounded, no links)
            with phase('cleanup'):
                # read by C4TargetCompanion.stop (the runner writes it for development runs)
                ph.log('agent_processes_ended_before_companion_stop',
                       confirmed=facts['program_processes_confirmed_gone'] or not facts['program_started'],
                       remaining=None, skipped=not facts['program_started'])
                results = await asyncio.gather(
                    self._stop_program(penv, program_label),
                    self._stop_target(target), return_exceptions=True)
            for who, res in zip(('program', 'target'), results):
                if isinstance(res, BaseException):
                    res = {'all_gone': False, 'error': f'{type(res).__name__}: {res}'[:500]}
                res['role'] = who
                cleanups.append(res)
            tstop = cleanups[1]
            if target is not None and target.dir is not None:
                self._target_files(target, facts, tstop, infra)
            created = {'pods': {}, 'pvcs': {}}
            for part in (puids, (uids.get('c4_target') or {})):
                created['pods'].update(part.get('pods') or {})
                created['pvcs'].update(part.get('pvcs') or {})
            self.created['pods'].update(created['pods'])
            self.created['pvcs'].update(created['pvcs'])
            self.cleanups += cleanups
            gone = all(c.get('all_gone') for c in cleanups) and all_created_confirmed(created, cleanups)
            facts['cleanup_confirmed'] = bool(gone)
            rec['cleanup'] = {'all_gone': gone, 'created': created,
                              'confirmed': {k: v for c in cleanups for k, v in (c.get('confirmed_gone_by_uid') or {}).items()},
                              'errors': [c.get('error') for c in cleanups if c.get('error')]}
        timings['case_total'] = round(time.monotonic() - t_case, 3)
        _write(pods_dir / 'facts.json', facts)
        # g. classification (release code)
        try:
            row = await asyncio.to_thread(c4_host.run_entry, rel, 'd12_case_row',
                                          {'release': str(rel.root), 'task_id': tid, 'facts': facts,
                                           'case_dir': str(case_dir)}, pods_dir / 'row_call',
                                          timeout=c4_host.TIMEOUTS.get('d12_case_row', 120))
            row.pop('host_call', None)
            rec['row'] = row['row']
        except Exception as exc:  # noqa: BLE001
            rec['row'] = None
            rec['row_error'] = f'{type(exc).__name__}: {exc}'[:1000]
        _write(pods_dir / 'case_record.json', rec)
        return rec

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _check_egress(spec_path: Path, egress: list) -> None:
        import ipaddress
        spec = json.loads(Path(spec_path).read_text())
        fw = [c for c in spec['spec']['initContainers'] if c['name'] == podspec.FIREWALL_CONTAINER][0]
        want = ' '.join(f'{ipaddress.ip_address(ip)},{port}' for ip, port in egress)
        got = [e['value'] for e in fw['env'] if e['name'] == 'WB_EGRESS']
        if got != [want]:
            raise AssertionError(f'{spec_path.name}: egress {got} differs from {want!r}')

    def _check_program_sources(self, mounts) -> None:
        """No program-Pod material from the release's private/ or controller/, from this run's cases/,
        or from the private case tables' directory."""
        forbidden = [self.rel.root / 'private', self.rel.root / 'controller', self.run_dir / 'cases',
                     self.run_dir / 'pods']
        table = getattr(self, '_case_table', None)
        if table is not None:                      # the private case tables' directory
            forbidden.append(Path(table['path']).parent)
        for m in mounts:
            for s in m.sources:
                p = Path(os.path.abspath(s.path))
                for bad in forbidden:
                    if p.is_relative_to(bad):
                        raise AssertionError(f'program Pod material {m.target} from {p} (under {bad})')

    async def _deliver(self, penv) -> dict:
        """The frozen program at its evaluation-time path; bytes and modes checked in the Pod."""
        d = self.frozen['deliver']
        src = Path(d['source'])
        for bad in (self.rel.root / 'private', self.rel.root / 'controller', self.run_dir / 'cases'):
            if Path(os.path.abspath(src)).is_relative_to(bad):
                raise AssertionError(f'program delivery from {src}')
        penv.max_transfer_bytes = PROGRAM_UPLOAD_MAX
        if d['type'] == 'file':
            await penv.upload_file(src, d['target'])
            want = {Path(d['target']).name: _sha(src.read_bytes())}
            cmd = f'cd /work && sha256sum {Path(d["target"]).name} && stat -c "%a %n" {Path(d["target"]).name}'
        else:
            await penv.upload_dir(src, d['target'])
            want = {}
            for p in sorted(src.rglob('*')):
                if p.is_file() and not p.is_symlink():
                    want[p.relative_to(src).as_posix()] = _sha(p.read_bytes())
            cmd = (f'cd {shlex.quote(d["target"])} && find . -type f -exec sha256sum {{}} + && '
                   'find . -type f -exec stat -c "%a %n" {} +')
        r = await penv.exec(cmd, timeout_sec=600)
        got, modes = {}, {}
        for line in (r.stdout or '').splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and len(parts[0]) == 64:
                got[parts[1].strip().removeprefix('./')] = parts[0]
            elif len(parts) == 2 and parts[0].isdigit():
                modes[parts[1].strip().removeprefix('./')] = parts[0]
        if got != want:
            raise RuntimeError(f'delivered program differs ({len(got)} vs {len(want)} files)')
        executable = sorted(n for n, m in modes.items() if int(m, 8) & 0o111)
        return {'target': d['target'], 'files': len(want), 'bytes': sum((src / n).stat().st_size for n in want)
                if d['type'] == 'dir' else src.stat().st_size, 'sha256_checked': True,
                'modes': sorted(set(modes.values())), 'executable_files': executable}

    async def _probe(self, penv, pods_dir: Path) -> dict:
        from caesrbench.agentpod.backend import probe_script
        await penv.put_file_bytes('/work/.wb-probe/probe.py',
                                  probe_script(NET_PROBE, getattr(penv, 'kube', None)).encode())
        r = await penv.exec(f'{LAUNCHER} /work/.wb-probe/probe.py; rc=$?; rm -rf /work/.wb-probe; exit $rc',
                            cwd='/work', timeout_sec=300)
        probe = None
        for line in (r.stdout or '').splitlines():
            if line.startswith('WB_D12E_PROBE='):
                probe = json.loads(line[len('WB_D12E_PROBE='):])
        out = {'rc': r.return_code, 'result': probe, 'verdict': probe_verdict(probe), 'utc': _utc(),
               'stderr_tail': (r.stderr or '')[-500:]}
        _write(pods_dir / 'network_probe.json', out)
        return out

    async def _reset_probe(self, penv, target, tid: str) -> dict:
        """``reset`` through ``/rpc`` must be refused by the gateway with the ledger unchanged."""
        from caesrbench.agentpod.tasks.c4_target_session import LEDGER
        led = f'/work/{LEDGER[tid]}'
        before = await target._sh(f'sha256sum {led} 2>/dev/null; true', timeout=60)
        await penv.put_file_bytes('/work/.wb-probe/reset.py', RESET_PROBE.encode())
        r = await penv.exec(f'{LAUNCHER} /work/.wb-probe/reset.py; rc=$?; rm -rf /work/.wb-probe; exit $rc',
                            cwd='/work', timeout_sec=180)
        after = await target._sh(f'sha256sum {led} 2>/dev/null; true', timeout=60)
        reply = None
        for line in (r.stdout or '').splitlines():
            if line.startswith('WB_D12E_RESET='):
                reply = json.loads(line[len('WB_D12E_RESET='):])
        b, a = (before.stdout or '').split()[:1], (after.stdout or '').split()[:1]
        return {'reply': reply, 'ledger_sha256_before': b, 'ledger_sha256_after': a,
                'ledger_unchanged': bool(b) and b == a,
                'refused': isinstance(reply, dict) and reply.get('ok') is False and reply.get('error') == 'reset_disabled'}

    async def _copy_result(self, penv, pods_dir: Path, facts: dict) -> None:
        from caesrbench.agentpod.tasks import d12
        name = d12.RESULT_FILES[self.task_id]
        dest = pods_dir / 'program_result'
        try:
            await copy_out(penv, '/work', [name], dest, max_bytes=RESULT_MAX_BYTES, max_entries=1)
            p = dest / name
            if p.is_symlink() or not p.is_file():
                facts['result_refused'] = 'not_file'
            else:
                facts['result_file'] = str(p)
        except SourceRefused as exc:
            facts['result_refused'] = exc.kind
        except TransferLimitError:
            facts['result_refused'] = 'too_large'
        except ValueError as exc:
            facts['result_refused'] = 'too_large' if 'exceed' in str(exc) else 'special'
        except Exception as exc:  # noqa: BLE001 - transport: no record of the file
            facts['infrastructure_errors'].append(f'result copy: {type(exc).__name__}: {exc}'[:500])

    async def _stop_program(self, penv, label: str) -> dict:
        if penv is None:
            return {'all_gone': True, 'note': 'no program Pod was created', 'confirmed_gone_by_uid': {}}
        try:
            await penv.kill_all()
        except Exception:  # noqa: BLE001 - deleting the Pod ends them anyway
            pass
        return await stop_pod(penv, self.kube, label)

    @staticmethod
    async def _stop_target(target) -> dict:
        if target is None:
            return {'all_gone': True, 'note': 'no target', 'confirmed_gone_by_uid': {}}
        return await target.stop(ended_by=None)

    def _target_files(self, target, facts: dict, tstop: dict, infra: list) -> None:
        """Facts from the trusted target copy-out (``<pods>/c4_target/files``)."""
        from caesrbench.agentpod.tasks.c4_target_session import LEDGER
        files = Path(target.dir) / 'files'
        t = facts['target']
        if tstop.get('collect_error'):
            infra.append(f'target copy-out: {tstop["collect_error"]}'[:500])
        session = files / 'sessions' / '1'
        if session.is_dir():
            for key, name in (('ledger', LEDGER[self.task_id]), ('timings', 'private_timings.json'),
                              ('failure', 'infrastructure_failure.json'), ('target_closed', 'target_closed.json'),
                              ('target_ready_file', 'target_ready.json'), ('worker_log_tail', 'worker.log.tail'),
                              ('session_record', 'session.json')):
                p = session / name
                t[key] = str(p) if p.is_file() and not p.is_symlink() else None
            if t.get('failure'):
                t['infrastructure_failure'] = True
            if 'ended_by' not in t and t.get('session_record'):
                try:
                    record = json.loads(Path(t['session_record']).read_text())
                    t.update(ended_by=record.get('ended_by'),
                             host_finish=(record.get('detail') or {}).get('host_finish'))
                except (OSError, ValueError):
                    pass
        elif facts.get('program_started') or t.get('open_error'):
            infra.append('target copy-out: no session directory')
        rows = _read_jsonl(files / '.collect' / 'interactions.jsonl')
        if not rows and facts.get('program_started'):
            log = files / '.collect' / 'interactions.jsonl'
            if not log.is_file():
                infra.append('target copy-out: no interaction log')
        f = interaction_facts(rows)
        t['rpc_outcomes'] = f['rpc_outcomes']
        t['forwarded_by_old_relay'] = f['forwarded_by_old_relay']
        facts['protocol_error'] = f['protocol_error']
        t['worker_alive_at_close'] = ((target.info.get('status_at_stop') or {}).get('worker_alive'))
