"""C3 "online single episode" tasks (D7.1-D7.5) on the agent-in-Pod harness.

The agent Pod talks to a standing simulator Pod through the public SDK exactly as in D8
(:mod:`sim_companion`), but there is no submission and no evaluation Pod: the score is the
simulator's own ``world-result.json`` (written by the original ``session server`` when the
episode ends), re-checked on the host as the old harness did.

* :class:`OnlineC3Task` -- :class:`tasks_c3.C3Task` with ``case_id='live_episode'`` and the
  runtime taken from ``<prepared>/static-config.json`` (the D7 runtime is not inside the package).
* :func:`read_world_result` / :func:`check_world_result` -- bounded strict read and the host
  re-check (ports of ``harbor/c3_modes.read_native_reports``, ``harbor/tasks/d7.decode_source_report``
  and ``harbor/tasks/d7_online.D7OnlineAdapter.decode``).
* :class:`OnlineSimCompanion` -- the simulator companion plus a watcher that ends the session
  when the episode has ended (``end_requested``), and a ``stop(ended_by)`` that terminates the
  episode with the reason matching how the session ended, collects the world files and
  stores the re-check in ``<run dir>/online_result.json``. A session ended because the agent
  container was OOM-killed (:func:`oom_basis`) ends the episode with
  ``stage_timeout``, as at the deadline (``online_result.json`` ``terminate_basis``).
* :class:`OnlineResultCheck` -- the spec's ``evaluation``: re-reads the collected result of a
  development run directory (no Pods).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import sim_pod
from caesrbench.agentpod.sim_companion import SimCompanion
from caesrbench.agentpod.tasks.c3_invalid import STAGE_D7, classify_invalid
from caesrbench.agentpod.tasks_c3 import REC, C3Task

CASE_ID = 'live_episode'
WORLD_RESULT = 'world-result.json'
WORLD_AUDIT = 'world-audit.json'
RESULT_MAX_BYTES = 1 << 20                 # old controller read bound for world-result.json
AUDIT_COPY_MAX_BYTES = 256 << 20           # larger audits (up to 1 GiB, D7.1/D7.4) stay in the Pod
OTHER_FILES = ('world-timing.json', 'world-diagnostics.json', 'startup.json', 'front/interactions.jsonl',
               'front.log', 'server.log', 'rpc-attempts.jsonl')
OTHER_MAX_BYTES = 256 << 20
ALLOWED_REASONS = frozenset({'success', 'finish', 'agent_stop', 'stage_timeout', 'resource_limit'})
LIMIT_REASONS = frozenset({'stage_timeout', 'resource_limit'})
# session end (session.py ``ended_by``) -> ``__terminate`` reason; anything else: infrastructure_error
TERMINATE_REASON = {'finish': 'finish', 'cli_exit': 'finish', 'deadline': 'stage_timeout'}
NO_SUBMISSION = 'this task has no submission: the live episode is scored by the simulator'
WATCH_INTERVAL_S = 3.0


class WorldResultError(ValueError):
    pass


def no_submission(path) -> tuple[bool, str]:
    """``validate`` of an online task: there is nothing to submit."""
    return False, NO_SUBMISSION


# ---------------------------------------------------------------------------- task
_PREPARED_MARK = '/prepared/'


def site_runtime_dir(recorded) -> Path:
    """The runtime directory named by ``static-config.json``, read from this site's publication recovery
    tree (:data:`tasks_c3.REC`): the record names the directory where the package was built
    (``<tree>/prepared/<...>``). On the source store this is the identity; on a published copy of the
    materials (paths rewritten) it follows ``CAESRBENCH_PUBLICATION_RECOVERY``. A path without a
    ``prepared/`` component is returned unchanged."""
    value = str(recorded)
    if value.startswith('/') and _PREPARED_MARK in value:
        return Path(REC) / 'prepared' / value.rsplit(_PREPARED_MARK, 1)[1]
    return Path(value)


@dataclass
class OnlineC3Task(C3Task):
    case_id: str = CASE_ID

    def static_config(self) -> dict:
        return json.loads((Path(self.prepared) / 'static-config.json').read_text())

    @property
    def runtime_root(self) -> Path:
        return site_runtime_dir(self.static_config()['runtime']['directory'])

    def check_runtime(self) -> list[str]:
        """Problems (empty: fine): the runtime directory exists and its ``manifest.json`` has the
        sha256 recorded in ``static-config.json`` (the tree itself is not hashed)."""
        try:
            rt = self.static_config()['runtime']
            root, want = site_runtime_dir(rt['directory']), rt['manifest_sha256']
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return [f'{self.task_id}: static-config.json runtime entry unreadable: {exc}']
        if not root.is_dir():
            return [f'{self.task_id}: runtime directory missing: {root}']
        manifest = root / 'manifest.json'
        if not manifest.is_file():
            return [f'{self.task_id}: runtime manifest missing: {manifest}']
        got = hashlib.sha256(manifest.read_bytes()).hexdigest()
        if got != want:
            return [f'{self.task_id}: runtime manifest sha256 {got} differs from static-config.json {want}']
        return []


# ---------------------------------------------------------------------------- result checks
def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise WorldResultError(f'duplicate JSON key {k!r}')
        out[k] = v
    return out


def _no_constant(name):
    raise WorldResultError(f'non-finite JSON constant {name}')


def read_world_result(path, max_bytes: int = RESULT_MAX_BYTES) -> dict:
    """Bounded strict read: a regular file (not a symlink), at most ``max_bytes``, JSON without
    duplicate keys or NaN/Infinity, an object."""
    path = Path(path)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise WorldResultError(f'{path.name} missing') from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise WorldResultError(f'{path.name} is not a regular file')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise WorldResultError(f'{path.name} exceeds {max_bytes} bytes')
    try:
        value = json.loads(raw, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except WorldResultError:
        raise
    except ValueError as exc:
        raise WorldResultError(f'{path.name} is not valid JSON: {exc}') from None
    if not isinstance(value, dict):
        raise WorldResultError(f'{path.name} must be a JSON object')
    return value


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validity_fields(result: dict) -> dict:
    """The world-result fields that explain an invalid episode: ``valid``,
    ``termination_reason``, ``status`` and the gateway's ``fault`` type/message (D7.2-D7.5; the
    message cut to 1000 characters; D7.1 only with its simulator source overlay)."""
    fault = result.get('fault')
    if isinstance(fault, dict):
        fault = {k: (fault.get(k)[:1000] if isinstance(fault.get(k), str) else fault.get(k))
                 for k in ('type', 'message') if k in fault}
    elif fault is not None:
        fault = repr(fault)[:300]
    return {'valid': result.get('valid'), 'termination_reason': result.get('termination_reason'),
            'status': result.get('status'), 'fault': fault}


def validity_text(fields: dict) -> str:
    """What an undetermined (facility-side) note shows for an invalid episode."""
    fault = fields.get('fault')
    shown = (f'fault {fault.get("type")}: {fault.get("message")}' if isinstance(fault, dict)
             else f'no fault field ({fault})' if fault is not None else 'no fault field')
    return (f'valid={fields.get("valid")!r}, termination_reason={fields.get("termination_reason")!r}, '
            f'status={fields.get("status")!r}, {shown}')[:300]


def check_world_result(result, terminal, *, task_id: str, profile: str) -> dict:
    """Host re-check of the simulator's ``world-result.json`` (``result``). ``terminal``: the
    ``__terminate`` reply's ``terminal`` dict, or None when no ``__terminate`` was sent; when
    given it must equal ``result``. ``ok`` means scored; ``score``/``success`` are None otherwise.
    Status: ``evaluated``, ``resource_limit`` (reason stage_timeout/resource_limit),
    ``agent_invalid`` (invalid world declared by the task's numerical guard while executing the
    agent's actions, :func:`c3_invalid.classify_invalid`; ``invalid_cause`` holds its result),
    ``infrastructure_error`` (any other invalid world, or reason not allowed), ``incomplete`` (no
    episode id or reason), ``rejected`` (identity, score or terminal mismatch)."""
    problems: list[str] = []
    out = {'ok': False, 'status': 'rejected', 'score': None, 'success': None,
           'termination_reason': None, 'control_ticks': None, 'problems': problems}
    if not isinstance(result, dict):
        problems.append('world result is not an object')
        return out
    out['termination_reason'] = result.get('termination_reason')
    out['control_ticks'] = result.get('control_ticks')
    for key, want in (('task_id', task_id), ('profile', profile), ('mode', 'online')):
        if result.get(key) != want:
            problems.append(f'{key} {result.get(key)!r} != {want!r}')
    if terminal is not None and terminal != result:
        problems.append('collected world-result.json differs from the __terminate terminal')
    if problems:
        return out
    if result.get('valid') is not True:
        # the task's numerical guard while executing the agent's actions (trusted
        # fault text in the world result) -> agent_invalid; anything else stays infrastructure_error
        cause = classify_invalid('D7', task_id, stage=STAGE_D7, fields=validity_fields(result))
        out['status'] = 'agent_invalid' if cause else 'infrastructure_error'
        if cause:
            out['invalid_cause'] = cause
        problems.append(f'valid is {result.get("valid")!r}')
        return out
    if not result.get('episode_id') or not result.get('termination_reason'):
        out['status'] = 'incomplete'
        problems.append('episode_id or termination_reason missing')
        return out
    reason = result['termination_reason']
    if reason not in ALLOWED_REASONS:
        out['status'] = 'infrastructure_error'
        problems.append(f'termination_reason {reason!r} not allowed')
        return out
    ticks = result.get('control_ticks')
    if not isinstance(ticks, int) or isinstance(ticks, bool) or ticks < 0:
        problems.append(f'control_ticks {ticks!r} is not a non-negative integer')
    score, success = result.get('score'), result.get('success')
    if not _number(score) or not math.isfinite(score) or not 0 <= score <= 100:
        problems.append(f'score {score!r} is not a finite number in [0, 100]')
    if type(success) is not bool:
        problems.append(f'success {success!r} is not a bool')
    if problems:
        return out
    out.update(ok=True, status='resource_limit' if reason in LIMIT_REASONS else 'evaluated',
               score=float(score), success=success)
    return out


def check_collected(path, terminal, *, task_id: str, profile: str) -> dict:
    """:func:`read_world_result` + :func:`check_world_result`; a read failure is a problem."""
    try:
        result = read_world_result(path)
    except (OSError, WorldResultError) as exc:
        return {'ok': False, 'status': 'missing_result', 'score': None, 'success': None,
                'termination_reason': None, 'control_ticks': None, 'problems': [str(exc)[:500]]}
    return check_world_result(result, terminal, task_id=task_id, profile=profile)


# ---------------------------------------------------------------------------- companion
def _utc() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


AGENT_STOP_EVENT = 'agent_processes_ended_before_companion_stop'


def agent_processes_record(run) -> dict | None:
    """The runner's ``agent_processes_before_companion_stop`` record (``{remaining, confirmed}``),
    read from the last :data:`AGENT_STOP_EVENT` line of ``<run dir>/phases.jsonl`` (the runner logs
    it after ``kill_all`` and before any companion ``stop``); None when absent or unreadable."""
    try:
        lines = (Path(run.run_dir) / 'phases.jsonl').read_text().splitlines()
    except (OSError, AttributeError, TypeError):
        return None
    for line in reversed(lines):
        if AGENT_STOP_EVENT not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get('event') == AGENT_STOP_EVENT:
            return {k: v for k, v in row.items() if k not in ('event', 't')}
    return None


# When the session ended because
# the agent container was OOM-killed (``ended_by`` None, ``exit_reason`` agent_pod_terminated, the
# evidence recognised by ``c3_official.agent_oom_evidence``), the episode is ended as at the deadline.
OOM_TERMINATE_REASON = 'stage_timeout'


def oom_basis(run_dir) -> dict:
    """``{kind, why, facts}`` of ``c3_official.agent_oom_evidence`` for ``run_dir`` (``result.json`` and
    ``agent_pod_end.json`` are written by the session before any companion stops); ``kind`` ``error``
    when the check itself failed (then the reason stays ``infrastructure_error``)."""
    try:
        from caesrbench.agentpod.tasks.c3_official import agent_oom_evidence
        v = agent_oom_evidence(Path(run_dir))
        return {'kind': v['kind'], 'why': v['why'], 'facts': v['facts']}
    except Exception as exc:  # noqa: BLE001 - recorded; the old reason applies
        return {'kind': 'error', 'why': f'{type(exc).__name__}: {exc}'[:300], 'facts': ''}


class OnlineSimCompanion(SimCompanion):
    """:class:`SimCompanion` for one live episode without submission."""

    def __init__(self, task: C3Task, **kw):
        super().__init__(task, **kw)
        self.world_ended = False
        self.world_ended_seen_utc: str | None = None
        self.watch_errors = 0
        self._watcher: asyncio.Task | None = None

    # ---- world-end detection
    def world_result_present(self) -> bool:
        """``world-result.json`` exists and is non-empty in the simulator Pod (one exec; raises on
        a kubectl failure)."""
        out = self.sim.sh('if [ -s "$1" ]; then echo WB_PRESENT; else echo WB_ABSENT; fi',
                          f'{sim_pod.PRIVATE}/{WORLD_RESULT}', timeout=30)
        text = (out.stdout or b'').decode(errors='replace')
        if out.returncode != 0 or ('WB_PRESENT' not in text and 'WB_ABSENT' not in text):
            raise RuntimeError(f'world-result check failed (rc={out.returncode}): '
                               f'{(out.stderr or b"").decode(errors="replace")[-300:]}')
        return 'WB_PRESENT' in text

    def _mark_ended(self) -> None:
        if not self.world_ended:
            self.world_ended = True
            self.world_ended_seen_utc = _utc()
            self._log('world_ended_seen', utc=self.world_ended_seen_utc)

    async def _watch(self, interval: float = WATCH_INTERVAL_S) -> None:
        while not self.world_ended:
            await asyncio.sleep(interval)
            try:
                if await asyncio.to_thread(self.world_result_present):
                    self._mark_ended()
            except Exception as exc:  # noqa: BLE001 - logged and retried, never raised
                self.watch_errors += 1
                self._log('world_watch_error', error=str(exc)[:300], n=self.watch_errors)

    async def on_clock_start(self, deadline_epoch: float) -> None:
        await super().on_clock_start(deadline_epoch)
        self._watcher = asyncio.create_task(self._watch())

    def end_requested(self) -> str | None:
        return 'world_ended' if self.world_ended else None

    def validate(self, path) -> tuple[bool, str]:
        return no_submission(path)

    # ---- stop
    def audit_info(self) -> dict | None:
        """Size and sha256 of ``world-audit.json`` inside the simulator Pod (None: absent)."""
        out = self.sim.sh('f=$1; [ -f "$f" ] || { echo WB_ABSENT; exit 0; }; '
                          'printf "WB_SIZE %s\\n" "$(stat -c %s "$f")"; sha256sum "$f"',
                          f'{sim_pod.PRIVATE}/{WORLD_AUDIT}', timeout=300)
        text = (out.stdout or b'').decode(errors='replace')
        if out.returncode != 0:
            raise RuntimeError(f'audit check failed (rc={out.returncode})')
        if 'WB_ABSENT' in text:
            return None
        size = sha = None
        for line in text.splitlines():
            if line.startswith('WB_SIZE '):
                size = int(line.split()[1])
            elif len(line) > 64 and line[64] == ' ':
                sha = line[:64]
        if size is None or sha is None:
            raise RuntimeError(f'audit check output unparsed: {text[-200:]}')
        return {'bytes': size, 'sha256': sha}

    async def stop(self, ended_by: str | None = None) -> dict:
        out: dict = {}
        run = self.run
        if self._setup is not None and not self._setup.done():
            self._setup.cancel()
        if self._watcher is not None and not self._watcher.done():
            self._watcher.cancel()
        for t in self._clock_tasks:
            if t.done():
                if not t.cancelled() and t.exception() is not None:
                    out.setdefault('clock_task_errors', []).append(str(t.exception())[:300])
            else:
                t.cancel()
        online: dict = {'world_ended_seen_utc': self.world_ended_seen_utc, 'ended_by': ended_by,
                        'terminate': {'sent': False, 'reason': None, 'ok': None}, 'terminal': None,
                        'audit': None, 'result_check': None, 'watch_errors': self.watch_errors}
        agent_stop = agent_processes_record(run)
        online['agent_processes_before_stop'] = agent_stop
        online['agent_processes_confirmed_stopped'] = (None if agent_stop is None
                                                       else agent_stop.get('confirmed') is True)
        if self.sim is not None and self.identity is not None:
            ended = self.world_ended
            if not ended:
                try:
                    ended = await asyncio.to_thread(self.world_result_present)
                except Exception as exc:  # noqa: BLE001
                    online['final_check_error'] = str(exc)[:300]
                if ended:
                    online['world_ended_at_stop'] = True
            if not ended:
                reason = TERMINATE_REASON.get(ended_by, 'infrastructure_error')
                if ended_by is None and run is not None:
                    basis = oom_basis(run.run_dir)
                    online['terminate_basis'] = basis
                    if basis.get('kind') == 'oom':
                        reason = OOM_TERMINATE_REASON
                        self._log('terminate_after_agent_oom_kill', reason=reason)
                online['terminate'] = {'sent': True, 'reason': reason, 'ok': None}
                online['terminate_without_confirmed_agent_stop'] = (
                    online['agent_processes_confirmed_stopped'] is not True)
                if online['terminate_without_confirmed_agent_stop']:
                    self._log('terminate_without_confirmed_agent_stop',
                              confirmed=online['agent_processes_confirmed_stopped'], record=agent_stop)
                try:
                    term = await asyncio.to_thread(self.control, dict(self.identity, op='__terminate',
                                                                      reason=reason))
                    online['terminate']['ok'] = term.get('ok') is True
                    online['terminal'] = term.get('terminal')
                    self.info['terminal'] = term.get('terminal')
                    if term.get('ok') is not True:
                        online['terminate']['error'] = term.get('error')
                except Exception as exc:  # noqa: BLE001
                    online['terminate']['ok'] = False
                    out['terminate_error'] = str(exc)[:300]
        if self.sim is not None and run is not None:
            dest = run.run_dir / 'simulator'
            collected: list = []
            for names, limit, key in (((WORLD_RESULT,), RESULT_MAX_BYTES, 'collect_result_error'),
                                      (OTHER_FILES, OTHER_MAX_BYTES, 'collect_error')):
                try:
                    collected += await asyncio.to_thread(self.sim.collect, dest, names=names, max_bytes=limit)
                except Exception as exc:  # noqa: BLE001
                    out[key] = str(exc)[:500]
            try:
                audit = await asyncio.to_thread(self.audit_info)
                if audit is not None:
                    audit['copied'] = audit['bytes'] <= AUDIT_COPY_MAX_BYTES
                    if audit['copied']:
                        collected += await asyncio.to_thread(self.sim.collect, dest, names=(WORLD_AUDIT,),
                                                             max_bytes=AUDIT_COPY_MAX_BYTES)
                online['audit'] = audit
            except Exception as exc:  # noqa: BLE001
                out['audit_error'] = str(exc)[:500]
            out['collected'] = sorted(set(collected))
        if run is not None:
            # from the copy taken out of the simulator Pod, never from the agent Pod
            profile = (self.ctx or {}).get('profile')
            online['result_check'] = check_collected(run.run_dir / 'simulator' / WORLD_RESULT, online['terminal'],
                                                     task_id=self.task.task_id, profile=profile)
            self.info['online'] = online
            (run.run_dir / 'online_result.json').write_text(json.dumps(online, indent=2, sort_keys=True,
                                                                       default=str))
        else:
            self.info['online'] = online
        if self.name_ and self.uid:
            if self.pvc_uid is None:   # before the Pod goes (garbage collection follows)
                self.pvc = self.pvc or f'{self.name_}-{sim_pod.WORK_VOLUME}'
                self.pvc_uid = await asyncio.to_thread(self.kube.get_uid, self.pvc, 'pvc')
                if self.pvc_uid:
                    run.uids['sim_pvc'] = {self.pvc: self.pvc_uid}
            try:
                out['deleted'] = await asyncio.to_thread(self.kube.delete, self.name_, self.uid, 'pod')
            except Exception as exc:  # noqa: BLE001
                out['delete_error'] = str(exc)[:500]
            out['pod_gone'] = await asyncio.to_thread(self.kube.confirm_gone, self.name_, self.uid, 'pod', 600)
            out['pvc_gone'] = (True if not self.pvc_uid else await asyncio.to_thread(
                self.kube.confirm_gone, self.pvc, self.pvc_uid, 'pvc', 600))
            out['confirmed_gone_by_uid'] = {f'pod/{self.name_}': out['pod_gone'],
                                            **({f'pvc/{self.pvc}': out['pvc_gone']} if self.pvc_uid else {})}
        earlier = await self._earlier_attempts_gone() if getattr(self, '_earlier', None) else {}
        if earlier:
            out['earlier_attempts_gone'] = earlier
            out.setdefault('confirmed_gone_by_uid', {}).update(earlier)
        out['all_gone'] = bool(out.get('pod_gone', self.uid is None) and out.get('pvc_gone', self.uid is None)
                               and all(earlier.values()))
        self.info['cleanup'] = out
        return out


# ---------------------------------------------------------------------------- evaluation
def _same_check(stored, check: dict) -> bool:
    """The stored development-time result check equals the re-check. A check stored by older
    code said ``infrastructure_error`` where the re-check now says ``agent_invalid`` (with
    ``invalid_cause``); that difference alone is the new classification, not a contradiction."""
    if stored == check:
        return True
    if (isinstance(stored, dict) and stored.get('status') == 'infrastructure_error'
            and check.get('status') == 'agent_invalid' and 'invalid_cause' not in stored):
        rest = {k: v for k, v in check.items() if k != 'invalid_cause'}
        return {**rest, 'status': 'infrastructure_error'} == stored
    return False


def _sha_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass
class OnlineResultCheck:
    """``evaluation`` of an online task. ``submission_dir`` is the development run directory;
    no Pods: the collected simulator result is re-read and re-checked."""
    task_id: str
    prepared: Path | None = None

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        if cases:
            raise ValueError(f'{self.task_id} is one live episode; it has no case selection')
        dev, out_dir = Path(submission_dir), Path(run_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        task = OnlineC3Task(task_id=self.task_id, **({'prepared': self.prepared} if self.prepared else {}))
        profile = task.context()['profile']
        problems: list[str] = []
        stored: dict = {}
        try:
            stored = json.loads((dev / 'online_result.json').read_text())
        except (OSError, ValueError) as exc:
            problems.append(f'online_result.json unreadable: {exc}'[:300])
        result_path = dev / 'simulator' / WORLD_RESULT
        check = check_collected(result_path, stored.get('terminal'), task_id=self.task_id, profile=profile)
        if stored and not _same_check(stored.get('result_check'), check):
            problems.append('re-check differs from the result check stored by the development run')
        problems = list(check['problems']) + problems
        ok = bool(check['ok'] and not problems)
        extra: dict = {}
        if check['status'] in ('agent_invalid', 'infrastructure_error'):
            try:
                world = read_world_result(result_path)
            except (OSError, WorldResultError):
                world = None
            if isinstance(world, dict) and world.get('valid') is not True:
                extra['world_validity'] = validity_fields(world)
        if check.get('invalid_cause'):
            extra['invalid_cause'] = check['invalid_cause']
        report = {**extra, 'ok': ok, 'score': check['score'] if ok else None, 'status': check['status'],
                  'success': check['success'] if ok else None, 'termination_reason': check['termination_reason'],
                  'control_ticks': check['control_ticks'], 'problems': problems,
                  'source': {'run_dir': str(dev), 'world_result_sha256': _sha_file(result_path),
                             'online_result_sha256': _sha_file(dev / 'online_result.json'),
                             'ended_by': stored.get('ended_by'), 'terminate': stored.get('terminate'),
                             'profile': profile},
                  'cleanup_all_gone': True, 'model_calls': 0, 'pods': 0}
        (out_dir / 'evaluation.json').write_text(json.dumps(report, indent=2, sort_keys=True))
        return report
