"""Shared evaluation helpers, extracted from ``evaluate_d23``/``evaluate_c2``/
``evaluate_c3_replay`` without changing what they do, plus :func:`run_stages`.

* host prevalidation: :func:`copy_tree_bounded` (regular files and directories only, no
  links, bounded), :func:`check_output_files` (types, sizes, JSON/PNG structure);
* :func:`start_offline_pod`: fresh uid-1000 Pod with an **empty egress list** (or an explicit
  list of ``(ip, port)`` pairs, e.g. to a listening Pod started first; :func:`pod_ip`),
  materials streamed in through the loader; :func:`offline_firewall` gives a trusted
  simulator-style Pod (``sim_pod``) the same empty egress; :func:`firewall_evidence`;
* :func:`run_limited`: a command with a host-enforced time limit, leftovers killed;
* :func:`copy_out`: bounded copy-out of declared files/directories, no link following;
* :func:`load_report` + :func:`check_finite`: report re-check (bounds, strict JSON, finite);
* :func:`stop_pod`: UID-confirmed deletion of Pod and every ephemeral PVC;
* :func:`compare_reports` / :func:`comparison_summary`: old-versus-new report comparison;
* :func:`run_stages`: a chain of evaluation stages, one fresh offline Pod per stage;
* entry-script helpers: :func:`entry_material`, :func:`package_material`, :func:`python_argv`,
  :data:`ENTRY_PREAMBLE`.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import ipaddress
import json
import math
import os
import shlex
import shutil
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod import hf_materials
from caesrbench.agentpod import load_slots
from caesrbench.agentpod import material_cache
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import nodes as node_exclusion
from caesrbench.agentpod import podspec
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.environment import START_RETRIES, AgentPodEnvironment
from caesrbench.agentpod.backend import cluster_service_address, get_backend, retry_placement, scheduler_present
from caesrbench.agentpod.backend_common import (
    POD_MESSAGE_MAX, PodBackend, KubeError, QueueAllowanceExhausted, SchedulingGateStalled,
    admission_rejection, call_queue_aware, pod_status_message)

RUN_LABEL = 'caesrbench-agentpod-run'
LATE_EGRESS_LABEL = 'caesrbench-agentpod-late-egress'    # docker_backend.LATE_EGRESS_KEY
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'


def _utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _write(path: Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + '\n')


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------- host checks
def copy_tree_bounded(src: Path, dst: Path, max_bytes: int, max_entries: int | None = None) -> dict:
    """Copy regular files and directories only (no links), bounded in total bytes and (when
    ``max_entries`` is given) in files plus directories below ``src``; return {rel: sha256}
    of the files (directories, also empty ones, are recreated)."""
    src, dst = Path(src), Path(dst)
    if src.is_symlink() or not src.is_dir():
        raise ValueError(f'{src} is not a real directory')
    dst.mkdir(parents=True, exist_ok=False)
    files, total, entries = {}, 0, 0

    def count(k):
        nonlocal entries
        entries += k
        if max_entries is not None and entries > max_entries:
            raise ValueError(f'submission exceeds {max_entries} entries')
    for root, dirs, names in os.walk(src):
        dirs.sort()
        count(len(dirs) + len(names))
        for d in list(dirs):
            if (Path(root) / d).is_symlink():
                raise ValueError(f'link in submission: {Path(root) / d}')
            (dst / Path(root).relative_to(src) / d).mkdir()
        for n in sorted(names):
            p = Path(root) / n
            if p.is_symlink() or not p.is_file():
                raise ValueError(f'not a regular file: {p}')
            total += p.stat().st_size
            if total > max_bytes:
                raise ValueError(f'submission exceeds {max_bytes} bytes')
            rel = p.relative_to(src)
            shutil.copyfile(p, dst / rel, follow_symlinks=False)
            os.chmod(dst / rel, 0o444)
            files[rel.as_posix()] = sha256_file(dst / rel)
    return files


def check_finite(obj, where: str = 'report') -> None:
    """Raise on any non-finite float anywhere in a decoded JSON value."""
    if isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError(f'non-finite number in {where}')
    if isinstance(obj, dict):
        for v in obj.values():
            check_finite(v, where)
    elif isinstance(obj, list):
        for v in obj:
            check_finite(v, where)


def load_report(path: Path, max_bytes: int = 16 << 20):
    """Copied-out report: regular file, bounded, strict JSON (no NaN/Infinity), an object."""
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > max_bytes:
        raise ValueError(f'{p.name} missing, linked or too large')

    def bad(c):
        raise ValueError(f'non-finite number {c} in {p.name}')
    row = json.loads(p.read_bytes(), parse_constant=bad)
    if not isinstance(row, dict):
        raise ValueError(f'{p.name} is not an object')
    check_finite(row, p.name)
    return row


def check_output_files(root: Path, *, suffixes=None, max_bytes: int, max_files: int = 10000) -> dict:
    """Host validation of copied-out (already link-free) data: regular files and directories
    only, total size bound, allowed suffixes, JSON parses (finite), PNG signature."""
    rows, total = {}, 0
    for p in sorted(Path(root).rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f'{rel}: not a regular file or directory')
        if p.is_dir():
            continue
        if suffixes is not None and p.suffix.lower() not in suffixes:
            raise ValueError(f'{rel}: file type not allowed')
        size = p.stat().st_size
        total += size
        if total > max_bytes or len(rows) >= max_files:
            raise ValueError(f'outputs exceed {max_bytes} bytes or {max_files} files')
        if p.suffix.lower() == '.json':
            check_finite(json.loads(p.read_bytes(), parse_constant=lambda c: (_ for _ in ()).throw(
                ValueError(f'{rel}: non-finite number'))), rel)
        elif p.suffix.lower() == '.png':
            with open(p, 'rb') as f:
                if f.read(8) != PNG_MAGIC:
                    raise ValueError(f'{rel}: not a PNG')
        rows[rel] = {'bytes': size, 'sha256': sha256_file(p)}
    return rows


def compare_reports(old, new, path: str = '') -> list[dict]:
    """Every leaf that differs: numbers with abs/rel difference, other values verbatim."""
    diffs = []
    num = (int, float)
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new), key=str):
            p = f'{path}.{k}' if path else str(k)
            if k not in old or k not in new:
                diffs.append({'path': p, 'old': old.get(k, '<missing>'), 'new': new.get(k, '<missing>')})
            else:
                diffs += compare_reports(old[k], new[k], p)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            diffs.append({'path': path, 'old_len': len(old), 'new_len': len(new)})
        for i, (a, b) in enumerate(zip(old, new)):
            diffs += compare_reports(a, b, f'{path}[{i}]')
    elif (isinstance(old, num) and isinstance(new, num) and not isinstance(old, bool)
          and not isinstance(new, bool)):
        if old != new:
            d = abs(float(new) - float(old))
            rel = d / max(abs(float(old)), 1e-300) if old else math.inf
            diffs.append({'path': path, 'old': old, 'new': new, 'abs': d, 'rel': rel})
    elif old != new:
        diffs.append({'path': path, 'old': old, 'new': new})
    return diffs


def comparison_summary(old_path: Path, new_path: Path, score_key: str) -> dict:
    """Byte identity, differing leaves, max numeric difference, old/new score of two reports."""
    old, new = json.loads(Path(old_path).read_bytes()), json.loads(Path(new_path).read_bytes())
    diffs = compare_reports(old, new)
    return {'old_report': str(old_path), 'old_sha256': sha256_file(old_path), 'new_sha256': sha256_file(new_path),
            'byte_identical': sha256_file(old_path) == sha256_file(new_path), 'differing_leaves': len(diffs),
            'max_abs': max((d.get('abs', 0) for d in diffs), default=0.0),
            'non_numeric': [d['path'] for d in diffs if 'abs' not in d][:50],
            'old_score': old.get(score_key), 'new_score': new.get(score_key), 'differences': diffs}


# --------------------------------------------------------------------------- Pod helpers
class Phases:
    def __init__(self, run_dir: Path):
        self.run_dir, self.t0, self.timings = Path(run_dir), time.monotonic(), {}

    def log(self, event: str, **fields):
        rec = {'utc': _utc(), 't': round(time.monotonic() - self.t0, 3), 'event': event, **fields}
        with (self.run_dir / 'phases.jsonl').open('a') as f:
            f.write(json.dumps(rec, sort_keys=True, default=str) + '\n')

    def phase(self, name: str):
        outer = self

        class _P:
            def __enter__(self):
                self.t = time.monotonic()
                outer.log('phase_start', phase=name)

            def __exit__(self, et, ev, tb):
                outer.timings[name] = round(time.monotonic() - self.t, 3)
                outer.log('phase_end', phase=name, seconds=outer.timings[name], ok=et is None,
                          error=None if et is None else f'{et.__name__}: {ev}'[:500])
                return False
        return _P()


class PodStartFailed(KubeError):
    """An evaluation Pod was (possibly) created but never became ready. ``env`` is the
    environment (its ``pod_uid``/``pvc_uids`` are what was created; pass it to
    :func:`stop_pod`), ``message`` the scheduler/kubelet explanation (bounded)."""
    reason = 'pod_start_failed'

    def __init__(self, message: str, env=None, *, pod: str | None = None, uid: str | None = None,
                 pvcs: dict | None = None):
        self.message = str(message)[:POD_MESSAGE_MAX]
        self.env = env
        self.pod, self.uid, self.pvcs = pod, uid, pvcs
        super().__init__(f'{self.reason}: {self.message}')

    def record(self) -> dict:
        """``{'reason': 'pod_start_failed', 'message', 'pod', 'uid', 'pvcs'}``."""
        env = self.env
        return {'reason': self.reason, 'message': self.message,
                'pod': self.pod or getattr(env, 'pod_name', None), 'uid': self.uid or getattr(env, 'pod_uid', None),
                'pvcs': dict(self.pvcs or getattr(env, 'pvc_uids', None) or {})}


class PodQueueAllowanceExhausted(PodStartFailed):
    """the Pod waited in the Kueue queue for quota until its queue allowance ran out; it was
    never admitted (not a start failure of an admitted Pod). Caught wherever :class:`PodStartFailed`
    is (the same clean-up); ``reason`` ``queue_allowance_exhausted``; ``queue``: the queue record."""
    reason = 'queue_allowance_exhausted'

    def __init__(self, message: str, env=None, *, queue: dict | None = None, **kw):
        self.queue = dict(queue or {})
        super().__init__(message, env, **kw)

    def record(self) -> dict:
        return {**super().record(), 'queue': self.queue}


class PodLoadSlotAllowanceExhausted(PodStartFailed):
    """the Pod started, but the host waited for a host-wide load slot
    (:mod:`load_slots`) until the load-slot wait allowance ran out; no material was loaded. Caught
    wherever :class:`PodStartFailed` is (the same clean-up: the Pod was deleted by ``env.start``);
    ``reason`` ``load_slot_allowance_exhausted``; ``load_slot``: :meth:`load_slots.LoadSlotTimeout.record`."""
    reason = load_slots.EXHAUSTED_REASON

    def __init__(self, message: str, env=None, *, load_slot: dict | None = None, **kw):
        self.load_slot = dict(load_slot or {})
        super().__init__(message, env, **kw)

    def record(self) -> dict:
        return {**super().record(), 'load_slot': self.load_slot}


def load_slot_extension_sec(later_pods: int = 1, allowance_sec: float | None = None) -> int:
    """seconds to add to the ``activeDeadlineSeconds`` of a Pod that runs while ``later_pods``
    Pods (each one load) may wait for a host-wide load slot (:func:`load_slots.slot_wait_allowance_sec`)."""
    return int(math.ceil(load_slots.slot_wait_allowance_sec(allowance_sec) * max(0, int(later_pods))))


def queue_extension_sec(later_pods: int = 1, allowance_sec: float | None = None) -> int:
    """seconds to add to the ``activeDeadlineSeconds`` of a Pod that runs while ``later_pods``
    Pods started after it (each one logical Pod) may wait in the Kueue queue for quota. 0 without a
    cluster scheduler (Docker: there is no queue)."""
    from caesrbench.agentpod.backend_common import queue_allowance_sec
    if not scheduler_present():
        return 0
    return int(math.ceil(queue_allowance_sec(allowance_sec) * max(0, int(later_pods))))


def start_failed_error(message: str, env=None, exc: BaseException | None = None, **kw) -> PodStartFailed:
    """:class:`PodStartFailed`, or :class:`PodQueueAllowanceExhausted` when ``exc`` (or its cause) is a
    :class:`kube.QueueAllowanceExhausted`, or :class:`PodLoadSlotAllowanceExhausted` when it is a
    :class:`load_slots.LoadSlotTimeout`."""
    seen = exc
    for _ in range(4):
        if isinstance(seen, QueueAllowanceExhausted):
            return PodQueueAllowanceExhausted(message, env, queue=seen.detail, **kw)
        if isinstance(seen, load_slots.LoadSlotTimeout):
            return PodLoadSlotAllowanceExhausted(message, env, load_slot=seen.record(), **kw)
        if seen is None:
            break
        seen = seen.__cause__ or seen.__context__
    return PodStartFailed(message, env, **kw)


def pod_start_failed(kube: PodBackend, name: str, uid: str | None, exc: BaseException,
                     pvcs: dict | None = None) -> PodStartFailed:
    """:class:`PodStartFailed` for a Pod created without an environment (simulator, replay,
    proxy): reads the Pod's status now, before the caller deletes it. Blocking (kubectl)."""
    try:
        status = pod_status_message(kube.get_pod(name))
    except Exception as e:  # noqa: BLE001
        status = f'pod status unavailable: {e}'[:300]
    return start_failed_error(f'{status} | {type(exc).__name__}: {exc}', None, exc, pod=name, uid=uid, pvcs=pvcs)


# --------------------------------------------------------------------------- admission retry
RAW_PVC_WAIT_SEC = 120
QUEUE_MOVE_LIMIT = 40     # queue moves of one raw Pod (not counted in max_retries)


def raw_queue_planner(kube, log=None, group=None):
    """A ``borrow.QueuePlanner`` for a Pod created without an environment, or ``None``
    when the fallback is off (the default; ``CAESRBENCH_BORROW=1`` switches it on)."""
    if not scheduler_present(kube):      # no cluster scheduler (Docker): no queues to fall back to
        return None
    from caesrbench.agentpod.borrow import QueuePlanner, enabled
    if not enabled():
        return None
    return QueuePlanner(kube, log=log, group=group)


async def raw_initial_queue(plan, spec: dict, attempts: list, name: str | None = None, *,
                            queue_used_sec: float = 0.0, allowance_sec: float | None = None) -> str | None:
    """Just before a raw Pod is created from ``spec``: with direct start on (``plan.direct``), a GPU
    Pod chooses its start queue (``borrow.QueuePlanner.choose_initial``, bounded reads, in a thread),
    except for a replacement made by a queue move (it keeps the move's queue). ``None``: unchanged.

    With the wait on (``plan.waits``) a Pod that may start neither on ``training`` nor on a borrow
    queue waits here (``choose_initial_waiting``) for at most the queue allowance left
    (``allowance_sec``, None: ``kube.queue_allowance_sec()``, minus ``queue_used_sec``); the caller adds
    ``plan.last_wait_s`` to its queue seconds. Used up: :class:`PodQueueAllowanceExhausted` (nothing
    created, ``attempts`` gets the record)."""
    if plan is None or not getattr(plan, 'direct', False):
        return None
    if attempts and attempts[-1].get('cause') == 'queue_move':
        return None
    if not getattr(plan, 'waits', False):
        return await asyncio.to_thread(plan.choose_initial, spec, name)
    from caesrbench.agentpod.borrow import BorrowWaitExhausted
    from caesrbench.agentpod.backend_common import queue_allowance_sec
    q_allow = queue_allowance_sec(allowance_sec)
    n = len(plan.wait_log)
    plan.last_wait_s = 0.0
    try:
        res = await plan.choose_initial_waiting(spec, name, budget_sec=max(0.0, q_allow - float(queue_used_sec)))
    except BorrowWaitExhausted as e:
        plan.last_wait_s = float(e.record.get('waited_sec') or 0.0)
        detail = {'pod': name, 'pod_uid': None, 'queued_s': 0.0,
                  'queued_total_s': round(float(queue_used_sec) + plan.last_wait_s, 1), 'allowance_s': q_allow,
                  'borrow_wait_s': round(plan.last_wait_s, 3), 'reason': 'borrow_wait', 'message': str(e)[:300],
                  'workload': None, 'borrow': e.record}
        attempts.append({'attempt': len(attempts) + 1, 'pod_uid': None, 'node': None, 'outcome': 'failed',
                         'reason': str(e)[:500], 'cause': 'queue_allowance_exhausted',
                         'seconds': round(plan.last_wait_s, 3), 'retry': False, 'deleted': True, 'queue': detail,
                         'created': False})
        qe = QueueAllowanceExhausted(detail)
        raise start_failed_error(str(qe), None, qe, pod=name, uid=None) from qe
    if res is None:
        return None
    if len(plan.wait_log) > n:
        plan.last_wait_s = float(plan.wait_log[-1]['waited_sec'])
    return res['queue']


async def retry_rejected_raw_pod(kube: PodBackend, *, name: str, uid: str | None, spec: dict, check,
                                 attempts: list, started: float, exc: BaseException,
                                 pvc_uids: dict | None = None, log=None,
                                 max_retries: int = START_RETRIES, delete_timeout_sec: float = 180,
                                 pvc_wait_sec: float = RAW_PVC_WAIT_SEC) -> bool:
    """For a Pod created without an environment (proxy, simulator, replay) whose wait for readiness
    failed with ``exc``: record the attempt in ``attempts`` (same fields as
    ``AgentPodEnvironment.start_attempts``) and, when the node's kubelet rejected it at admission
    (:func:`kube.admission_rejection`: phase Failed, ``OutOf<resource>``/``NodeAffinity``/
    ``NodeShutdown``, no container created) or ``exc`` is :class:`kube.SchedulingGateStalled` (the
    wait was given ``gate_watch=True``: an admitted Pod kept a scheduling gate; ``node`` is
    the Workload's topology-assigned node or None, the record goes into ``gate_stall``) and fewer
    than ``1 + max_retries`` attempts were made:
    delete the Pod by UID and confirm it gone, confirm its PVCs (``{claim: uid or None}``) gone by
    UID and wait until no PVC of those names exists, add the node to ``spec``'s exclusion (this Pod
    only), run ``check(spec)`` again. True: the caller creates the Pod again from ``spec`` under the
    same name. False: no retry (the Pod may still exist; the caller's cleanup handles it)."""
    try:
        pod = await asyncio.to_thread(kube.get_pod, name)
    except Exception:  # noqa: BLE001 - not retried without our own object
        pod = None
    if ((pod or {}).get('metadata') or {}).get('uid') != uid or not uid:
        pod = None
    node = ((pod or {}).get('spec') or {}).get('nodeName')
    move = None
    if scheduler_present(kube):          # only a queue planner (cluster scheduler) raises QueueMove
        from caesrbench.agentpod.borrow import QueueMove, TRAINING
        move = exc if isinstance(exc, QueueMove) and pod is not None else None
    gate = exc.detail if isinstance(exc, SchedulingGateStalled) and pod is not None else None
    rejected = None if gate or move else admission_rejection(pod)
    if gate:
        node = gate.get('assigned_node')
    if move is not None:
        node = None
    rec = {'attempt': len(attempts) + 1, 'pod_uid': uid, 'node': node, 'outcome': 'failed',
           'reason': (str(exc) if gate or move else rejected or f'{type(exc).__name__}: {exc}')[:500],
           'cause': ('queue_move' if move else 'scheduling_gate_stalled' if gate
                     else 'admission_rejected' if rejected else None),
           'seconds': round(time.monotonic() - started, 3),
           'retry': bool(move or gate or (rejected and node)) and isinstance(exc, Exception), 'deleted': False}
    if gate:
        rec['gate_stall'] = gate
    if move is not None:
        rec['queue_move'] = {**move.record, 'to_queue': move.queue}
    attempts.append(rec)
    if log is not None:
        log('start_attempt', pod=name, **rec)
    counted = sum(1 for a in attempts if a.get('cause') != 'queue_move')
    if not rec['retry'] or (move is None and counted > max_retries) or (
            move is not None and len(attempts) - counted > QUEUE_MOVE_LIMIT):
        return False
    claims = {}
    for claim, puid in (pvc_uids or {}).items():
        claims[claim] = puid or await asyncio.to_thread(kube.owned_pvc_uid, claim, uid)
    try:
        await asyncio.to_thread(kube.delete, name, uid, 'pod')
    except Exception as e:  # noqa: BLE001 - confirmed below
        rec['delete_error'] = str(e)[:300]
    if not await asyncio.to_thread(kube.confirm_gone, name, uid, 'pod', delete_timeout_sec):
        rec['retry_refused'] = 'old Pod not confirmed gone'
        return False
    rec['deleted'] = True
    rec['pvc_uids'] = {c: u for c, u in claims.items() if u}
    for claim, puid in rec['pvc_uids'].items():
        if not await asyncio.to_thread(kube.confirm_gone, claim, puid, 'pvc', delete_timeout_sec):
            rec['retry_refused'] = f'pvc {claim} uid {puid} not confirmed gone'
            return False
    for claim in claims:       # the replacement's claim reuses the name
        deadline = time.monotonic() + pvc_wait_sec
        while True:
            try:
                present = await asyncio.to_thread(kube.get_uid, claim, 'pvc')
            except KubeError:
                present = 'unknown'
            if present is None:
                break
            if time.monotonic() >= deadline:
                rec['retry_refused'] = f'pvc {claim} still present'
                return False
            await asyncio.sleep(2)
    placement = retry_placement(node, kube)
    node_exclusion.add_excluded(spec, [node] if placement['excluded_node'] else [])
    if move is not None:     # the replacement goes to the chosen queue with its priority class
        from caesrbench.agentpod.pool import apply_queue   # queue + matching node-pool rule
        apply_queue(spec, move.queue)
        rec['to_queue'] = move.queue
        planner = getattr(move, 'planner', None)
        if planner is not None:
            planner.deleted(move.queue, move.record.get('why') or move.record.get('decision'))
            if move.queue != TRAINING and planner.group is not None:
                planner.group.moved(move.queue, name)
    errors = check(spec)
    if errors:
        rec['retry_refused'] = '; '.join(errors)[:300]
        return False
    rec.update(retried=True, **placement)
    if log is not None:
        log('start_retry', pod=name, attempt=rec['attempt'], node=node, excluded=node_exclusion.applied(spec))
    return True


def ready_attempt(attempts: list, uid: str | None, pod: dict | None, started: float) -> dict:
    """Append the successful attempt's record (``outcome='ready'``) to ``attempts``."""
    rec = {'attempt': len(attempts) + 1, 'pod_uid': uid,
           'node': ((pod or {}).get('spec') or {}).get('nodeName'), 'outcome': 'ready', 'reason': None,
           'cause': None, 'seconds': round(time.monotonic() - started, 3), 'retry': False}
    attempts.append(rec)
    return rec


async def raw_attempts_gone(kube: PodBackend, name: str, attempts: list, current_uid: str | None) -> dict:
    """``{'pod/<name>=<uid>': gone, 'pvc/<claim>=<uid>': gone}`` for the earlier (deleted) attempts."""
    out = {}
    for a in attempts:
        uid = a.get('pod_uid')
        if not uid or uid == current_uid or not a.get('deleted'):
            continue
        out[f'pod/{name}={uid}'] = await asyncio.to_thread(kube.confirm_gone, name, uid, 'pod', 60)
        for claim, puid in (a.get('pvc_uids') or {}).items():
            out[f'pvc/{claim}={puid}'] = await asyncio.to_thread(kube.confirm_gone, claim, puid, 'pvc', 60)
    return out


def start_failure_message(env, exc: BaseException) -> str:
    """Scheduler/kubelet status recorded by ``env.start`` plus the error, bounded."""
    sf = getattr(env, 'start_failure', None) or {}
    err = f'{type(exc).__name__}: {exc}'
    msg = f'{sf["pod_status"]} | {err}' if sf.get('pod_status') else err
    return msg[:POD_MESSAGE_MAX]


def all_created_confirmed(uids: dict, cleanups) -> bool:
    """Every Pod/PVC recorded in ``uids`` (``{'pods': {name: uid}, 'pvcs': {claim: uid}}``)
    has a True ``confirmed_gone_by_uid`` entry in one of the :func:`stop_pod` records."""
    confirmed = {k for c in cleanups for k, v in (c.get('confirmed_gone_by_uid') or {}).items() if v}
    want = [f'pod/{n}={u}' for n, u in (uids.get('pods') or {}).items() if u]
    want += [f'pvc/{n}={u}' for n, u in (uids.get('pvcs') or {}).items() if u]
    return all(w in confirmed for w in want)


async def start_offline_pod(*, name: str, order_id: str, run_id: str, mounts, materials_size: str,
                            kube: PodBackend, ph: Phases, uids: dict, start_timeout_sec: float = 1800,
                            active_deadline_seconds: int = 7200, env_holder: dict | None = None,
                            egress=(), queue_allowance_sec: float | None = None, queue_group=None,
                            load_slot_wait_sec: float | None = None,
                            material_scope: str = hf_materials.SCOPE_EVALUATION, late_egress: bool = False,
                            **pod_kwargs) -> AgentPodEnvironment:
    """Fresh uid-1000 Pod with no egress at all, materials streamed in through the loader.

    the host's wait for a load slot has its own allowance (``load_slot_wait_sec``, None:
    :func:`load_slots.slot_wait_allowance_sec`), outside ``start_timeout_sec``: the loader's pre-load
    wait is ``start_timeout_sec`` + the allowance, its loading time ``start_timeout_sec`` from the
    moment the slot is held, and the Pod's ``activeDeadlineSeconds`` is ``active_deadline_seconds`` +
    the allowance. Running out raises :class:`PodLoadSlotAllowanceExhausted` (event
    ``load_slot_allowance_exhausted``); per-case time limits are not touched.

    ``egress``: explicit ``(ip, port)`` TCP targets (default none), e.g. the address of a
    listening Pod started first with an empty list (:func:`pod_ip`). The firewall container's
    ``WB_EGRESS`` is compared with the value expected for exactly this list before the create
    call; the spec file ``<name>.spec.json`` records it. ``late_egress`` (Docker backend only; D6.5's
    execution Pod): the trusted peer behind ``egress`` starts listening only after this Pod is ready, so the
    Docker isolation probe accepts a refused connect to those targets (label :data:`LATE_EGRESS_LABEL`;
    every denied-target, DNS and peer-port check is unchanged).

    The Pod's UID goes into ``uids['pods']`` (and ``uids.json``) as soon as the create call
    returns. Any failure after the spec checks raises :class:`PodStartFailed` carrying the
    environment (already deleted by ``env.start``; confirm with :func:`stop_pod`).
    ``env_holder`` (optional dict) receives ``'env'`` before the create call, so a caller
    can stop the Pod also when the start is cancelled.

    ``material_scope`` (``evaluation``, the default, or ``development`` for companions
    started during an agent's development phase). With ``CAESRBENCH_AGENTPOD_HF_MATERIALS`` on and an
    enabled scope, archives listed in the Hugging Face index are pulled by the loader
    (:mod:`hf_materials`; event ``hf_materials``); the Pod is then built with the loader before the
    firewall. Off: unchanged."""
    egress = [(str(ip), int(port)) for ip, port in egress]
    want_egress = ' '.join(f'{ipaddress.ip_address(ip)},{port}' for ip, port in egress)
    hf_ctx = hf_plan = None
    started_epoch = time.time()
    if hf_materials.enabled():        # off: nothing here runs
        hf_ctx = await asyncio.to_thread(
            hf_materials.pod_context, scope=material_scope,
            fw_mode=podspec.resolve_fw_mode(pod_kwargs.get('fw_mode')),
            log=lambda r: ph.log('hf_materials', pod=name, **r))
    prepared: list = []
    if material_cache.mode() is not None:
        # archives are built (or another process's build awaited) before the Pod is created:
        # before the admission permit, the load slot, the loader's clocks and activeDeadlineSeconds.
        # archives listed in the HF index are not built here (only if their pull fails).
        extra = {'skip_build': hf_ctx.skip_build} if hf_ctx is not None else {}
        with ph.phase(f'material_cache:{name}'):
            prepared = await asyncio.to_thread(material_cache.prepare, mounts,
                                               log=lambda r: ph.log('material_cache', pod=name, **r), **extra)
    if hf_ctx is not None:
        hf_plan = hf_ctx.plan(prepared)
        if hf_plan is not None:
            pod_kwargs = {**pod_kwargs, 'loader_before_firewall': True}
    slot_wait = load_slots.slot_wait_allowance_sec(load_slot_wait_sec)        # load-slot wait allowance
    slot_ext = int(math.ceil(slot_wait))
    labels = {RUN_LABEL: run_id}
    if late_egress and egress and not scheduler_present(kube):
        # Docker isolation probe: this Pod's allowed targets start listening only after it is ready (the
        # host starts the trusted peer's service afterwards); a refused connect proves the route there
        labels[LATE_EGRESS_LABEL] = '1'
    spec = podspec.build_agent_pod(
        name=name, order_id=order_id, egress=egress, labels=labels,
        materials=mat.pod_materials(mounts, materials_size),
        active_deadline_seconds=int(active_deadline_seconds) + slot_ext, load_timeout_sec=int(start_timeout_sec),
        load_slot_wait_sec=slot_ext, **pod_kwargs)
    errors = podspec.check_agent_pod(spec)
    _write(ph.run_dir / f'{name}.spec.json', spec)
    if errors:
        raise RuntimeError('Pod spec refused: ' + '; '.join(errors))
    if [e for e in spec['spec']['initContainers'] if e['name'] == podspec.FIREWALL_CONTAINER][0]['env'][0] \
            != {'name': 'WB_EGRESS', 'value': want_egress}:
        raise RuntimeError('evaluation Pod must have an empty egress list' if not egress else
                           f'evaluation Pod egress differs from the requested list {want_egress!r}')
    env = AgentPodEnvironment(order_id=order_id, pod_spec=spec, kube=kube, ready_timeout_sec=900)
    if getattr(env, 'intents', None) is not None:   # written before every create request
        env.intents.path = ph.run_dir / sweep_mod.INTENT_FILE
    if hf_plan is not None:     # stop_pod scans this evaluation's evidence for the HF token
        env.hf_token_scan = {'run_dir': ph.run_dir, 'plan': hf_plan, 'since': started_epoch, 'ph': ph}
    if env_holder is not None:
        env_holder['env'] = env

    async def before_ready(e):
        uids.setdefault('pods', {})[e.pod_name] = e.pod_uid
        _write(ph.run_dir / 'uids.json', uids)
        ph.log('pod_created', name=e.pod_name, uid=e.pod_uid)
        await asyncio.to_thread(e.record_pvcs)          # those that exist already
        uids.setdefault('pvcs', {}).update(e.pvc_uids)
        await asyncio.to_thread(call_queue_aware, mat.wait_loader_running, kube, e.pod_name, e.pod_uid,
                                start_timeout_sec, queue_watch=getattr(e, 'queue_watch', None))   # queue watch
        await asyncio.to_thread(e.record_pvcs)
        uids.setdefault('pvcs', {}).update(e.pvc_uids)
        ph.log('loader_running', pvcs=e.pvc_uids, queue=e.queue_record() if hasattr(e, 'queue_record') else None)
        with ph.phase(f'load_materials:{e.pod_name}'):
            steps = await asyncio.to_thread(mat.load, kube, e.pod_name, mounts,
                                            log=lambda r: ph.log('load_step', **r), slot_timeout_sec=slot_wait,
                                            **({'hf': hf_plan} if hf_plan is not None else {}))
        _write(ph.run_dir / f'{e.pod_name}.load.json', steps)
    env.before_ready = before_ready
    env.queue_log = lambda kind, **f: ph.log(kind, **f)   # queue_wait events, live
    # admission permit before each create (events admission_permit_* in phases.jsonl), its wait
    # charged to this Pod's load-slot wait allowance
    env.load_gate = True
    env.load_gate_allowance_sec = slot_wait
    if queue_allowance_sec is not None:
        env.queue_allowance_sec = queue_allowance_sec
    if queue_group is not None:       # paired roles follow one queue decision
        env.queue_group = queue_group
    try:
        await env.start()
    except Exception as exc:
        message = start_failure_message(env, exc)
        failed = start_failed_error(message, env, exc)
        plan = getattr(env, 'queue_planner', None)
        extra = {'queue_plan': plan.summary()} if hasattr(plan, 'summary') else {}   # queue planner, on only
        if isinstance(failed, PodLoadSlotAllowanceExhausted):
            extra['load_slot'] = failed.load_slot
        ph.log(failed.reason, name=env.pod_name, uid=env.pod_uid, message=message, **extra)
        raise failed from exc
    finally:
        if env.pod_uid:
            uids.setdefault('pods', {})[env.pod_name] = env.pod_uid
        uids.setdefault('pvcs', {}).update(env.pvc_uids)
        _write(ph.run_dir / 'uids.json', uids)
    pod = await asyncio.to_thread(kube.get_pod, env.pod_name)
    plan = getattr(env, 'queue_planner', None)
    extra = ({'final_queue': plan.final_queue, 'queue_plan': plan.summary()}     # queue planner, on only
             if hasattr(plan, 'summary') else {})
    ph.log('pod_ready', name=env.pod_name, node=((pod or {}).get('spec') or {}).get('nodeName'), **extra)
    if not scheduler_present(kube):
        await docker_pod_checks(kube, env, ph)
    return env


async def docker_pod_checks(kube, env, ph) -> dict:
    """Docker backend, after a Pod built by :func:`start_offline_pod` is ready: the GPU model of its
    leased GPUs (``gpu_check``, warns only; replaces the GPU node selector) and the backend's
    isolation probe (``isolation_probe``: only its egress targets connect; no public address, no
    gateway of the host, no DNS). A failed isolation probe deletes the Pod and raises
    :class:`PodStartFailed` (fails closed)."""
    rec = {}
    check = getattr(kube, 'gpu_checks', {}).get(env.pod_name)
    if check is not None:
        rec['gpu_check'] = check
        ph.log('gpu_check', name=env.pod_name, **check)
    iso = await asyncio.to_thread(kube.probe_isolation, env.pod_name, container=podspec.MAIN_CONTAINER)
    rec['isolation_probe'] = iso
    ph.log('isolation_probe', name=env.pod_name, uid=env.pod_uid, **iso)
    if not iso.get('ok'):
        await env.stop(delete=True)
        raise PodStartFailed(f'{env.pod_name}: isolation probe failed: {json.dumps(iso.get("result"))[:300]}', env)
    return rec


async def pod_ip(kube: PodBackend, env) -> tuple[str, str | None]:
    """``(Pod IP, node name)`` of a started Pod (``env.pod_name``); raises without an IP."""
    pod = await asyncio.to_thread(kube.get_pod, env.pod_name)
    ip = ((pod or {}).get('status') or {}).get('podIP')
    if not ip:
        raise RuntimeError(f'{env.pod_name} has no Pod IP')
    return ip, ((pod or {}).get('spec') or {}).get('nodeName')


def firewall_evidence(spec: dict) -> dict | None:
    """``{mode, image}`` of a Pod spec's ``egress-fw`` init container (None without one):
    ``preloaded`` (the pinned kube-proxy image, by digest) or ``apt``. Docker backend: the container
    is replaced by the network plan (``mode`` ``docker-network``, ``manifest_mode`` the spec's)."""
    fw = [c for c in (spec.get('spec') or {}).get('initContainers') or []
          if c.get('name') == podspec.FIREWALL_CONTAINER]
    if not fw:
        return None
    preloaded = fw[0].get('command') == ['/bin/sh', '-c', podspec.FIREWALL_RULES_SCRIPT]
    mode = podspec.FW_MODE_PRELOADED if preloaded else podspec.FW_MODE_APT
    if not scheduler_present():
        return {'mode': 'docker-network', 'image': None, 'manifest_mode': mode}
    return {'mode': mode, 'image': fw[0].get('image')}


async def earlier_attempts_gone(env, kube: PodBackend) -> dict:
    """``{'pod/<name>=<uid>': gone, 'pvc/<claim>=<uid>': gone}`` for the Pods (and PVCs) of
    earlier start attempts of ``env`` that ``env.start`` deleted before retrying."""
    out = {}
    attempts = getattr(env, 'start_attempts', None)
    for a in attempts if isinstance(attempts, list) else []:
        uid = a.get('pod_uid')
        if not uid or uid == env.pod_uid:
            continue
        out[f'pod/{env.pod_name}={uid}'] = await asyncio.to_thread(kube.confirm_gone, env.pod_name, uid, 'pod', 60)
        for claim, puid in (a.get('pvc_uids') or {}).items():
            out[f'pvc/{claim}={puid}'] = await asyncio.to_thread(kube.confirm_gone, claim, puid, 'pvc', 60)
    return out


# --------------------------------------------------------------------------- warm-up retry
WARMUP_OUTPUT_TAIL = 2000
GPU_UUID_ARGV = 'nvidia-smi --query-gpu=uuid --format=csv,noheader'


def _pod_gpus(env) -> int:
    spec = getattr(env, 'pod_spec', None) or {}
    n = 0
    for c in (spec.get('spec') or {}).get('containers') or []:
        lim = ((c.get('resources') or {}).get('limits') or {}).get(podspec.GPU_RESOURCE)
        try:
            n += int(lim or 0)
        except (TypeError, ValueError):
            pass
    return n


async def gpu_uuids(env, timeout_sec: float = 20):
    """UUIDs of the Pod's GPUs (``nvidia-smi``, at most ``timeout_sec``); None for a CPU Pod,
    ``{'error': ...}`` when the query fails or hangs (a hung GPU may not answer)."""
    if _pod_gpus(env) <= 0:
        return None
    try:
        r = await asyncio.wait_for(env.exec(GPU_UUID_ARGV, timeout_sec=int(timeout_sec)), timeout_sec + 15)
    except Exception as exc:  # noqa: BLE001 - evidence only (cancellation propagates)
        return {'error': f'{type(exc).__name__}: {exc}'[:300]}
    found = [l.strip() for l in (r.stdout or '').splitlines() if l.strip().startswith('GPU-')]
    if r.return_code != 0 or not found:
        return {'error': f'rc={r.return_code} {((r.stdout or "") + (r.stderr or ""))[-300:]}'}
    return found


def _current_attempt(env) -> dict:
    """The ``env.start_attempts`` record of the current Pod (created if missing)."""
    attempts = getattr(env, 'start_attempts', None)
    if not isinstance(attempts, list):
        attempts = env.start_attempts = []
    for a in reversed(attempts):
        if a.get('pod_uid') and a.get('pod_uid') == env.pod_uid:
            return a
    rec = {'attempt': len(attempts) + 1, 'pod_uid': env.pod_uid, 'node': None, 'outcome': 'ready',
           'reason': None, 'retry': False}
    attempts.append(rec)
    return rec


async def warmup_failure_record(env, kube: PodBackend, *, attempt: int, exc: BaseException, seconds: float,
                                output: str | None) -> dict:
    """One failed warm-up attempt: attempt, pod_uid, node, gpu_uuids, reason, seconds, output_tail."""
    cur = _current_attempt(env)
    node = cur.get('node')
    if not node:
        try:
            pod = await asyncio.to_thread(kube.get_pod, env.pod_name)
            if ((pod or {}).get('metadata') or {}).get('uid') == env.pod_uid:
                node = ((pod or {}).get('spec') or {}).get('nodeName')
        except Exception:  # noqa: BLE001 - evidence only
            node = None
        cur['node'] = node
    if output is None:
        output = getattr(exc, 'output_tail', None)
    return {'attempt': attempt, 'outcome': 'failed', 'pod_uid': env.pod_uid, 'node': node,
            'gpu_uuids': await gpu_uuids(env),
            'reason': (f'{type(exc).__name__}: {exc.args[0] if exc.args else exc}')[:1000],
            'seconds': round(float(seconds), 3),
            'output_tail': (output or '')[-WARMUP_OUTPUT_TAIL:]}


async def rebuild_after_warmup_failure(env, rec: dict) -> None:
    """Delete ``env``'s Pod and its PVCs (UID-confirmed; raises when the Pod is not confirmed
    gone), exclude its node for this Pod only, create it again under the same name with
    ``env.start`` (spec check before the create, ``before_ready`` again: materials reloaded,
    ``agent_created`` hooks called again). The deleted Pod stays in ``env.start_attempts``
    (``warmup_failed``, ``deleted``, ``pvc_uids``) so :func:`earlier_attempts_gone` confirms it.
    Uses ``env._prepare_retry`` (the node exclusion and identity reset); a public
    ``AgentPodEnvironment.rebuild(exclude_node)`` would replace this helper."""
    cur = _current_attempt(env)
    cur['warmup_failed'] = True
    try:
        await asyncio.to_thread(env.record_pvcs)
    except Exception:  # noqa: BLE001 - stop() records them again
        pass
    cur['pvc_uids'] = dict(env.pvc_uids)
    cur['deleted'] = False
    await env.stop(delete=True)               # raises when the Pod is not confirmed gone
    cur['deleted'] = True
    cur['pvc_uids'] = dict(env.pvc_uids)
    rec['deleted_confirmed'] = True
    rec['pvc_uids'] = dict(env.pvc_uids)
    if not await env._prepare_retry(cur):     # waits until the same-named PVCs are gone
        raise RuntimeError(f'warm-up rebuild refused: {cur.get("retry_refused") or "old Pod not deleted"}')
    rec['excluded_node'] = cur.get('excluded_node', cur.get('node'))
    if cur.get('retry_on'):
        rec['retry_on'] = cur['retry_on']
    # env.start's own init-failure retries count only the attempts of this start call
    original = env.start_retries
    env.start_retries = original + len(env.start_attempts)
    try:
        await env.start()
    finally:
        env.start_retries = original


async def stop_pod(env: AgentPodEnvironment | None, kube: PodBackend, run_id: str) -> dict:
    """Delete with UID precondition; confirm Pod and every ephemeral PVC gone by UID and label.
    Then sweep (:func:`sweep.sweep`): intended objects without a recorded UID are looked
    up by name, and objects with label ``run_id`` AND a name starting with the Pod's name are listed;
    whatever is found is deleted by UID and confirmed gone (``sweep.found_by_sweep``). ``all_gone``
    needs the sweep to be ``clean`` (a failed lookup makes it ``unknown``, never clean)."""
    out: dict = {'utc': _utc()}
    confirm = {}
    if env is not None and env.pod_uid:
        plan = getattr(env, 'queue_planner', None)
        if hasattr(plan, 'summary'):       # which queue the Pod used
            out['final_queue'] = plan.final_queue
        status = getattr(env, '_pod_status_sync', None)
        if hasattr(plan, 'summary') and callable(status) and getattr(kube, 'has_scheduler', None) is True:
            try:     # a Pod Kueue preempted/evicted while it ran: say so explicitly
                st = await asyncio.to_thread(status, 15.0)
                if st.get('terminated') and st.get('kueue'):
                    out['kueue_preempted'] = {'kueue': st['kueue'], 'queue': st.get('queue'),
                                              'phase': st.get('phase'), 'reason': st.get('reason')}
            except Exception:  # noqa: BLE001 - evidence only
                pass
        try:
            await env.stop(delete=True)
        except Exception as exc:  # noqa: BLE001
            out['stop_error'] = str(exc)[:500]
        confirm[f'pod/{env.pod_name}={env.pod_uid}'] = await asyncio.to_thread(
            kube.confirm_gone, env.pod_name, env.pod_uid, 'pod', 120)
        for claim, uid in env.pvc_uids.items():
            confirm[f'pvc/{claim}={uid}'] = await asyncio.to_thread(kube.confirm_gone, claim, uid, 'pvc', 180)
        out['env_events'] = [e for e in env.events if e['event'] in ('created', 'ready', 'deleted', 'pvc_gone',
                                                                       'start_attempt')]
    confirm.update(await earlier_attempts_gone(env, kube))
    swept = None
    if env is not None and getattr(env, 'pod_name', None):
        swept = out['sweep'] = await sweep_mod.sweep(kube, getattr(env, 'intents', None) or [], label_key=RUN_LABEL,
                                                     label_values=[run_id], prefix=env.pod_name)
    listed = await asyncio.to_thread(kube.run, ['get', 'pods,pvc', '-l', f'{RUN_LABEL}={run_id}', '-o', 'name'])
    out['confirmed_gone_by_uid'] = confirm
    out['left_by_label'] = listed.stdout.decode().split()
    out['all_gone'] = (all(confirm.values()) and listed.returncode == 0 and not out['left_by_label']
                       and (swept is None or swept['clean']))
    hs = getattr(env, 'hf_token_scan', None) if env is not None else None
    if hs is not None:
        # the Pod pulled materials with the HF token: every file of this evaluation's run directory
        # written since the Pod's start (copied-out outputs, phases.jsonl, *.load.json, spec, downloader
        # status in the load records) is searched for it; hits are redacted in place, and the evaluation
        # cannot pass: ``secret_in_evidence`` and ``all_gone`` false (every evaluator requires all_gone).
        try:
            scan = await asyncio.to_thread(hf_materials.scan_for_token, hs['run_dir'], hs['plan'],
                                           since_epoch=hs['since'])
        except Exception as exc:  # noqa: BLE001 - an unscanned evaluation must not pass either
            scan = {'files_scanned': 0, 'hits': None, 'files': {}, 'error': f'{type(exc).__name__}'}
        out['hf_token_scan'] = scan
        if scan['hits'] != 0:
            out['secret_in_evidence'] = hf_materials.SECRET_REASON
            out['all_gone'] = False
        if hs.get('ph') is not None:
            hs['ph'].log('key_scan', where='hf_token', pod=getattr(env, 'pod_name', None), hits=scan['hits'],
                         files=scan['files'], scanned=scan['files_scanned'])
    return out


def offline_firewall(pod: dict, *, volume: str, image: str = podspec.DEFAULT_IMAGE) -> dict:
    """Give a trusted single-container Pod (e.g. ``sim_pod.build_sim_pod``) an empty egress
    list: the agent Pod's firewall init container (iptables in the Pod's network namespace,
    loopback and established only, everything else rejected). Firewall method as
    :func:`podspec.resolve_fw_mode`: ``preloaded`` uses the kube-proxy image and no volume;
    ``apt`` runs on ``image`` with ``volume`` mounted on its own ``fw`` subPath."""
    pod = copy.deepcopy(pod)
    pod['spec']['initContainers'] = [podspec.firewall_container(
        '', pod_image=image, volume_mounts=[{'name': volume, 'mountPath': '/work', 'subPath': 'fw'}])]
    return pod


# Runs in an evaluation Pod: proves there is no egress (every target must fail).
EGRESS_PROBE = r'''
import json, socket
def tcp(h, p):
    try:
        socket.create_connection((h, p), 5).close(); return 'connected'
    except OSError as e:
        return type(e).__name__
def dns(h):
    try:
        return 'resolved ' + socket.getaddrinfo(h, 443)[0][4][0]
    except OSError as e:
        return type(e).__name__
r = {'1.1.1.1:443': tcp('1.1.1.1', 443), '8.8.8.8:53': tcp('8.8.8.8', 53),
     'kubernetes @SVC@:443': tcp('@SVC@', 443), 'metadata 169.254.169.254:80': tcp('169.254.169.254', 80),
     'dns example.com': dns('example.com')}
print('WB_EGRESS_PROBE=' + json.dumps(r, sort_keys=True))
'''.replace('@SVC@', cluster_service_address())


def egress_probe_verdict(stdout: str) -> dict:
    """``{'ok': no target reachable, 'targets': {...}}`` from :data:`EGRESS_PROBE` output."""
    for line in (stdout or '').splitlines():
        if line.startswith('WB_EGRESS_PROBE='):
            r = json.loads(line[len('WB_EGRESS_PROBE='):])
            return {'ok': all(v != 'connected' and not v.startswith('resolved') for v in r.values()),
                    'targets': r}
    return {'ok': False, 'targets': None, 'error': 'no probe output'}


# --------------------------------------------------------------------------- commands and outputs
async def run_limited(env, argv, *, seconds: float, cwd: str = '/work', env_vars: dict | None = None,
                      log_dir: Path | None = None, log_name: str = 'command') -> dict:
    """Run ``argv`` (list, shell-quoted; or a shell string) under a host-enforced time limit,
    then kill every leftover uid-1000 process. Logs (tail 1 MiB) go to ``log_dir``."""
    cmd = argv if isinstance(argv, str) else ' '.join(shlex.quote(str(a)) for a in argv)
    t = time.monotonic()
    res = await env.exec(cmd, cwd=cwd, env=env_vars or None, timeout_sec=max(1, int(seconds)))
    out = {'command': cmd, 'exit_code': res.return_code, 'seconds': round(time.monotonic() - t, 3),
           'timed_out': res.return_code == 124 and 'timed out after' in (res.stderr or '')}
    out['stderr_tail'] = (res.stderr or '')[-2000:]
    if log_dir is not None:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        for which in ('stdout', 'stderr'):
            (Path(log_dir) / f'{log_name}.{which}').write_text((getattr(res, which) or '')[-(1 << 20):])
    out['leftover_processes_after_kill'] = await env.kill_all()
    out['stdout_tail'] = (res.stdout or '')[-2000:]
    return out


async def copy_out(env, root: str, names, dest: Path, *, max_bytes: int, max_entries: int | None = None) -> dict:
    """Copy declared outputs (``name`` a file, ``name/`` a directory, subdirectories kept)
    from ``root`` to ``dest``. Bounded in bytes and (``max_entries``) in files plus
    directories; links are never followed and a skipped link is an error."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    env.max_transfer_bytes = max_bytes
    if max_entries is not None:
        env.max_transfer_members = int(max_entries) + 1      # + the tar root entry "."
    got = {}
    for n in names:
        rel = n.rstrip('/')
        if rel.startswith('/') or any(p in ('', '.', '..') for p in rel.split('/')):
            raise ValueError(f'bad output name {n!r}')
        if n.endswith('/'):
            r = await env.download_dir(f'{root}/{rel}', dest / rel)
        else:
            r = await env.download_file(f'{root}/{rel}', dest / rel)
        if r.get('skipped'):
            raise ValueError(f'{n}: links or special files in the output: {r["skipped"][:5]}')
        got[n] = {k: r[k] for k in ('files', 'bytes')}
        if n.endswith('/'):
            got[n]['dirs'] = r.get('dirs', 0)
    total = sum(v['bytes'] for v in got.values())
    if total > max_bytes:
        raise ValueError(f'outputs exceed {max_bytes} bytes')
    if max_entries is not None and sum(v['files'] + max(v.get('dirs', 0) - 1, 0)
                                       for v in got.values()) > max_entries:
        raise ValueError(f'outputs exceed {max_entries} entries')
    return got


# --------------------------------------------------------------------------- stage chains
STAGE_RESULT = '_stage_result.json'
STAGE_RESULT_SCHEMA = 'caesrbench-agentpod/stage-result/1'
LATE_FILES_MAX_BYTES = 256 << 20          # per step, all late files together
LATE_FILE_ROOTS = ('/work/', '/tmp/')
LATE_FILE_FORBIDDEN = ('/work/.caesrbench',)


def _under(path: str, root: str) -> bool:
    root = root.rstrip('/')
    return path == root or path.startswith(root + '/')


@dataclass
class Step:
    """One command inside a stage's Pod (steps run in order in the same Pod).

    ``seconds``: this step's limit (drawn from the chain's ``shared_seconds`` too); ``env``:
    extra environment for this step only; ``late_files``: ``{container path: host file}``
    read on the host and written into the Pod just before this step starts (never earlier),
    only below ``/work/`` or ``/tmp/`` and outside read-only mounts and ``/work/.caesrbench``,
    at most :data:`LATE_FILES_MAX_BYTES` together; ``allow_failure``: a non-zero exit or
    timeout is recorded and the next step still runs (otherwise the remaining steps are
    skipped and the stage fails with this step's exit code)."""
    name: str
    argv: list
    seconds: float
    env: dict | None = None
    late_files: dict = field(default_factory=dict)
    allow_failure: bool = False

    def __post_init__(self):
        if not self.name or not self.name.replace('-', '').replace('_', '').isalnum():
            raise ValueError(f'bad step name {self.name!r}')
        if not self.argv or float(self.seconds) <= 0:
            raise ValueError(f'step {self.name}: argv and positive seconds required')
        for target in self.late_files:
            t = str(target)
            parts = t.split('/')
            if not t.startswith('/') or any(x in ('.', '..') for x in parts) or '' in parts[1:]:
                raise ValueError(f'step {self.name}: bad late file path {t!r}')
            if not any(t.startswith(r) for r in LATE_FILE_ROOTS) or any(_under(t, f) for f in LATE_FILE_FORBIDDEN):
                raise ValueError(f'step {self.name}: late file {t!r} must be in a writable location '
                                 f'(below {" or ".join(LATE_FILE_ROOTS)}, not {LATE_FILE_FORBIDDEN[0]})')


@dataclass
class Stage:
    """One evaluation stage in its own fresh Pod with an empty egress list.

    ``materials``: :class:`tasks.spec.Material` (or ``runtime_layout.Mount``) read-only;
    ``resources``: :class:`tasks.spec.Resources` (0, 1 or 2 GPUs ...); ``argv`` runs with
    ``cwd`` and ``env`` under ``seconds`` (and the chain's shared budget); ``outputs``: names
    under ``output_root`` (``x/`` = directory) copied out after the command; ``inputs``:
    ``{earlier stage name: container path}`` -- that stage's copied-out, host-validated
    outputs, mounted read-only. ``output_suffixes``/``output_max_bytes``: host validation of
    this stage's outputs. ``allow_failure``: a non-zero exit is recorded, outputs that exist
    are still taken and the chain continues. ``warmup_argv`` (with ``warmup_files``
    ``{name: host file}`` put at ``/work/.wb-warmup/<name>`` and removed afterwards) runs in
    the same Pod before the command, outside ``seconds`` and ``shared_seconds`` (e.g. CUDA
    kernel compile); its duration is recorded separately and a failure or timeout fails the
    stage with reason ``warmup_failed``. ``warmup_retries`` (default 0: as before): after a
    failed warm-up (non-zero exit, time limit, or the command could not be run) the stage's Pod
    is deleted (UID-confirmed, with its PVCs), its node excluded for this Pod, the Pod created
    again under the same name with its materials, and the warm-up run again, at most that
    many times; every attempt is in the stage record's ``warmup_attempts``. Rebuilds and failed
    warm-ups count toward neither ``seconds`` nor ``shared_seconds``.

    ``steps`` (list of :class:`Step`): several commands run in order in this one Pod instead
    of ``argv`` (then ``argv`` must be None and ``seconds`` 0); each step's exit code,
    timeout, duration and output tail are recorded under ``steps`` in the stage record.
    ``output_max_entries``: optional bound on copied-out files plus directories.
    ``create_output_root=False``: ``output_root`` is not created before the command (the
    command creates it); declared outputs missing afterwards fail the stage with reason
    ``outputs_missing``.
    A later stage listing this stage in ``inputs`` also finds ``_stage_result.json`` next
    to the copied outputs (see :func:`stage_result`)."""
    name: str
    argv: list | None = None
    materials: list = field(default_factory=list)
    resources: object = None
    seconds: float = 0
    outputs: list = field(default_factory=list)
    output_root: str = '/work/output'
    inputs: dict = field(default_factory=dict)
    env: dict = field(default_factory=dict)
    cwd: str = '/work'
    output_suffixes: tuple | None = ('.json', '.png', '.txt', '.npz', '.npy', '.csv', '.log')
    output_max_bytes: int = 1 << 30
    allow_failure: bool = False
    materials_size: str | None = None
    warmup_argv: list | None = None
    warmup_files: dict = field(default_factory=dict)
    warmup_timeout_sec: float = 1200
    warmup_retries: int = 0
    steps: list | None = None
    output_max_entries: int | None = None
    create_output_root: bool = True

    def __post_init__(self):
        if self.resources is None:
            raise ValueError(f'stage {self.name}: resources required')
        if not (isinstance(self.warmup_retries, int) and 0 <= self.warmup_retries <= 5):
            raise ValueError(f'stage {self.name}: warmup_retries must be an int from 0 to 5')
        if self.steps is not None:
            if self.argv is not None or float(self.seconds or 0) != 0:
                raise ValueError(f'stage {self.name}: with steps, argv must be None and seconds 0')
            if not self.steps or not all(isinstance(x, Step) for x in self.steps):
                raise ValueError(f'stage {self.name}: steps must be a non-empty list of Step')
            if len({x.name for x in self.steps}) != len(self.steps):
                raise ValueError(f'stage {self.name}: step names must be unique')
        elif self.argv is None:
            raise ValueError(f'stage {self.name}: argv (or steps) required')
        if any(str(n).rstrip('/') == STAGE_RESULT for n in self.outputs):
            raise ValueError(f'stage {self.name}: output name {STAGE_RESULT} is reserved')

    def timed_seconds(self) -> float:
        """The command time this stage may use (sum of step limits with steps)."""
        return float(sum(x.seconds for x in self.steps)) if self.steps is not None else float(self.seconds)


def stage_result(st: 'Stage', rec: dict) -> dict:
    """The ``_stage_result.json`` object a later stage reads."""
    run = rec.get('run') or {}
    steps = None
    if st.steps is not None:
        steps = [{k: r.get(k) for k in ('name', 'ran', 'exit_code', 'timed_out', 'seconds',
                                        'allow_failure', 'reason')} for r in rec.get('steps') or []]
    return {'schema': STAGE_RESULT_SCHEMA, 'stage': st.name, 'ok': bool(rec.get('ok')),
            'exit_code': run.get('exit_code'), 'timed_out': bool(run.get('timed_out')),
            'reason': rec.get('reason'), 'failed_step': rec.get('failed_step'),
            'seconds': run.get('seconds'), 'steps': steps,
            'outputs': [{'path': k, 'bytes': v['bytes']} for k, v in sorted((rec.get('outputs') or {}).items())]}


async def run_steps(env, st: 'Stage', log_dir: Path, remaining, read_only=(),
                    records: list | None = None) -> tuple[dict, list]:
    """Run ``st.steps`` in order in ``env``. ``remaining()`` is the shared budget left (or
    None). Returns ``(summary, step records)``; summary has ``exit_code`` (the failing
    step's, else 0; None when the shared budget ran out), ``timed_out``, ``seconds``,
    ``reason`` and ``failed_step``. ``records`` (optional) is filled as steps go, so it
    keeps the finished steps when a step raises."""
    records = [] if records is None else records
    total = 0.0
    summary = {'exit_code': 0, 'timed_out': False, 'seconds': 0.0, 'reason': None, 'failed_step': None,
               'steps': len(st.steps)}
    stop = False
    for step in st.steps:
        r = {'name': step.name, 'ran': False, 'allow_failure': step.allow_failure, 'exit_code': None,
             'timed_out': False, 'seconds': 0.0, 'reason': None}
        records.append(r)
        if stop:
            r['reason'] = 'skipped'
            continue
        limit = float(step.seconds)
        left = remaining(total)
        if left is not None:
            limit = min(limit, left)
        if limit <= 0:
            r.update(reason='shared_budget_exhausted', timed_out=True)
            summary.update(exit_code=None, timed_out=True, reason='time_limit', failed_step=step.name)
            stop = True
            continue
        late, nbytes = {}, 0
        for target, src in sorted(step.late_files.items()):   # read and written only now
            if any(_under(str(target), ro) for ro in read_only):
                raise ValueError(f'step {step.name}: late file {target} is inside a read-only mount')
            src = Path(src)
            if not src.is_file():
                raise ValueError(f'step {step.name}: late file source {src} is not a regular file')
            nbytes += src.stat().st_size
            if nbytes > LATE_FILES_MAX_BYTES:
                raise ValueError(f'step {step.name}: late files exceed {LATE_FILES_MAX_BYTES} bytes')
            data = src.read_bytes()
            await env.put_file_bytes(str(target), data, mode=0o755 if src.stat().st_mode & 0o111 else 0o644)
            late[str(target)] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                                 'written_utc': _utc()}
        r['late_files'] = late
        res = await run_limited(env, step.argv, seconds=limit, cwd=st.cwd, env_vars=step.env,
                                log_dir=log_dir, log_name=f'{st.name}.{step.name}')
        r.update(res, ran=True, limit=round(limit, 3))
        total += res['seconds']
        if res['exit_code'] != 0:
            r['reason'] = 'time_limit' if res['timed_out'] else 'command_failed'
            if not step.allow_failure:
                summary.update(exit_code=res['exit_code'], timed_out=res['timed_out'], reason=r['reason'],
                               failed_step=step.name)
                stop = True
    summary['seconds'] = round(total, 3)
    return summary, records


class WarmupFailed(RuntimeError):
    reason = 'warmup_failed'


WARMUP_DIR = '/work/.wb-warmup'


async def run_warmup(env, st: 'Stage', log_dir: Path) -> dict:
    """The stage's untimed warmup in its Pod; raises :class:`WarmupFailed`."""
    for name, src in sorted(st.warmup_files.items()):
        if '/' in name or name in ('', '.', '..'):
            raise ValueError(f'bad warmup file name {name!r}')
        await env.put_file_bytes(f'{WARMUP_DIR}/{name}', Path(src).read_bytes())
    cmd = (' '.join(shlex.quote(str(a)) for a in st.warmup_argv)
           + f'; rc=$?; rm -rf {WARMUP_DIR}; exit $rc')
    t = time.monotonic()
    res = await env.exec(cmd, cwd=st.cwd, env=dict(st.env) or None, timeout_sec=max(1, int(st.warmup_timeout_sec)))
    out = {'exit_code': res.return_code, 'seconds': round(time.monotonic() - t, 3),
           'timed_out': res.return_code == 124 and 'timed out after' in (res.stderr or '')}
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    (Path(log_dir) / f'{st.name}.warmup.log').write_text(
        ((res.stdout or '') + '\n--- stderr\n' + (res.stderr or ''))[-200000:])
    if res.return_code != 0:
        out['leftover_processes_after_kill'] = await env.kill_all()
        exc = WarmupFailed(f'warmup_failed: stage {st.name} warmup exited {res.return_code}'
                           + (' (warmup time limit)' if out['timed_out'] else ''), out)
        exc.output_tail = ((res.stdout or '') + '\n--- stderr\n' + (res.stderr or ''))[-WARMUP_OUTPUT_TAIL:]
        raise exc
    return out


def _gi(nbytes: int) -> str:
    return f'{max(2, math.ceil(nbytes * 1.15 / (1 << 30)) + 1)}Gi'


def _mounts_for(materials, host_dir: Path):
    from caesrbench.agentpod.runtime_layout import Mount
    out = []
    for m in materials:
        out.append(m if isinstance(m, Mount) else m.mount(host_dir))
    return out


def materials_size_for(mounts, explicit: str | None = None) -> str:
    """Explicit size, else from directory sources (archives/wheels need an explicit size)."""
    if explicit:
        return explicit
    if any(s.kind not in ('dir', 'tree') for m in mounts for s in m.sources):
        raise ValueError('materials with archives or wheels need an explicit materials_size')
    return _gi(sum(r['bytes'] for r in mat.inventory(mounts)))


class OutputsMissing(RuntimeError):
    reason = 'outputs_missing'


async def _present_outputs(env, st: 'Stage') -> list:
    """The declared outputs of ``st`` that exist under its output root in the Pod."""
    if not st.outputs:
        return []
    test = '; '.join(f'[ -e {shlex.quote(st.output_root + "/" + n.rstrip("/"))} ] '
                     f'&& echo {shlex.quote("WB_HAVE " + n)}' for n in st.outputs)
    r = await env.exec(test + '; true', timeout_sec=60)
    have = {l[len('WB_HAVE '):] for l in (r.stdout or '').splitlines() if l.startswith('WB_HAVE ')}
    return [n for n in st.outputs if n in have]


async def run_stages(stages, run_dir, *, shared_seconds: float | None = None, order_id: str,
                     kube: PodBackend | None = None, start_timeout_sec: float = 1800) -> dict:
    """Run ``stages`` in order, each in a fresh offline Pod (deleted and confirmed gone by UID
    before the next starts). ``shared_seconds``: one time budget the stages' command times are
    drawn from (each stage still has its own ``seconds``). Returns an overview with per-stage
    records and ``outputs`` (stage name -> host directory of validated outputs)."""
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    kube = kube or get_backend()
    rid = uuid.uuid4().hex[:6]
    ph = Phases(run_dir)
    uids: dict = {}
    names = [s.name for s in stages]
    if len(set(names)) != len(names) or not all(n.replace('-', '').isalnum() and n.islower() for n in names):
        raise ValueError('stage names must be unique lowercase alphanumerics')
    overview: dict = {'run_id': rid, 'order_id': order_id, 'stages': {}, 'start_utc': _utc(),
                      'shared_seconds': shared_seconds, 'ok': False}
    try:
        overview['node_exclusion'] = await asyncio.to_thread(node_exclusion.exclusion_details)
    except Exception as exc:  # noqa: BLE001 - evidence only; the builders apply the list
        overview['node_exclusion'] = {'error': str(exc)[:300]}
    outputs: dict = {}
    results: dict = {}          # stage name -> host directory holding its _stage_result.json
    cleanups: list = []
    used = 0.0
    try:
        for i, st in enumerate(stages):
            rec: dict = {'ok': False}
            overview['stages'][st.name] = rec
            for src in st.inputs:
                if src not in outputs:
                    raise ValueError(f'stage {st.name}: input from {src} which has not run before it')
            limit = st.timed_seconds()
            if shared_seconds is not None:
                limit = min(limit, float(shared_seconds) - used)
                if limit <= 0:
                    raise TimeoutError(f'shared budget exhausted before stage {st.name}')
            mounts = _mounts_for(st.materials, run_dir / 'host' / st.name)
            for src, target in st.inputs.items():
                from caesrbench.agentpod.runtime_layout import Mount, Source
                mounts.append(Mount(f'in-{src}', target, True,
                                    (Source('dir', outputs[src]), Source('dir', results[src]))))
            _write(run_dir / f'{st.name}.materials.json', mat.inventory(mounts))
            label = f'{i}{st.name}'[:20]
            env = None
            holder: dict = {}
            try:
                with ph.phase(f'pod_start:{st.name}'):
                    try:
                        env = await start_offline_pod(
                            name=f'{podspec.NAME_PREFIX}{order_id}-{rid}-{label}', order_id=order_id,
                            run_id=f'{rid}-{label}', mounts=mounts,
                            materials_size=materials_size_for(mounts, st.materials_size), kube=kube, ph=ph,
                            uids=uids, start_timeout_sec=start_timeout_sec,
                            active_deadline_seconds=int(start_timeout_sec + limit + 1800
                                                        + (st.warmup_timeout_sec if st.warmup_argv else 0)),
                            env=dict(st.env), env_holder=holder, **st.resources.pod_kwargs())
                    except PodStartFailed as exc:   # created objects still go through stop_pod
                        rec.update(exc.record())
                        raise
                    finally:
                        env = env if env is not None else holder.get('env')
                rec.update(pod=env.pod_name, uid=env.pod_uid, pvcs=dict(env.pvc_uids),
                           firewall=firewall_evidence(env.pod_spec) if isinstance(getattr(env, 'pod_spec', None),
                                                                                  dict) else None,
                           excluded_nodes=node_exclusion.applied(env.pod_spec)
                           if isinstance(getattr(env, 'pod_spec', None), dict) else None)
                if st.create_output_root:
                    await env.exec(f'mkdir -p {shlex.quote(st.output_root)}', timeout_sec=60)
                n_try = 0
                while st.warmup_argv:
                    n_try += 1
                    t_try = time.monotonic()
                    try:
                        with ph.phase(f'warmup:{st.name}'):     # outside seconds and shared_seconds
                            try:
                                rec['warmup'] = await run_warmup(env, st, run_dir / 'logs')
                            except WarmupFailed as exc:
                                rec['warmup'] = exc.args[1]
                                rec['reason'] = 'warmup_failed'
                                raise
                        if st.warmup_retries:
                            rec.setdefault('warmup_attempts', []).append(
                                {'attempt': n_try, 'outcome': 'passed', 'pod_uid': env.pod_uid,
                                 'seconds': round(time.monotonic() - t_try, 3)})
                        break
                    except Exception as exc:  # noqa: BLE001 - re-raised unless a retry remains
                        if not st.warmup_retries:
                            raise
                        a = await warmup_failure_record(env, kube, attempt=n_try, exc=exc,
                                                        seconds=time.monotonic() - t_try, output=None)
                        rec.setdefault('warmup_attempts', []).append(a)
                        ph.log('warmup_attempt_failed', stage=st.name, **{k: v for k, v in a.items()
                                                                          if k != 'output_tail'})
                        if n_try > st.warmup_retries:
                            raise
                        with ph.phase(f'warmup_rebuild:{st.name}'):
                            try:
                                await rebuild_after_warmup_failure(env, a)
                            except Exception as rexc:   # recorded like a failed start
                                failed = start_failed_error(start_failure_message(env, rexc), env, rexc)
                                rec.update(failed.record(), warmup_rebuild_failed=True)
                                raise failed from rexc
                        rec.pop('reason', None)
                        rec.pop('warmup', None)
                        rec.update(uid=env.pod_uid, pvcs=dict(env.pvc_uids),
                                   excluded_nodes=node_exclusion.applied(env.pod_spec))
                        if st.create_output_root:
                            await env.exec(f'mkdir -p {shlex.quote(st.output_root)}', timeout_sec=60)
                with ph.phase(f'run:{st.name}'):
                    if st.steps is None:
                        rec['run'] = await run_limited(env, st.argv, seconds=limit, cwd=st.cwd,
                                                       log_dir=run_dir / 'logs', log_name=st.name)
                    else:
                        ro = [t for m in mounts for t in (m.target, *m.aliases)]
                        start_used = used

                        def remaining(spent, _u=start_used):
                            return None if shared_seconds is None else float(shared_seconds) - _u - spent
                        try:
                            rec['steps'] = []
                            rec['run'], _ = await run_steps(env, st, run_dir / 'logs', remaining, ro,
                                                            records=rec['steps'])
                        except BaseException:
                            rec['reason'] = 'step_error'
                            raise
                        if rec['run']['failed_step']:
                            rec['failed_step'] = rec['run']['failed_step']
                used += rec['run']['seconds']
                failed = rec['run']['exit_code'] != 0
                if failed:
                    rec['reason'] = 'time_limit' if rec['run']['timed_out'] else 'command_failed'
                if failed and not st.allow_failure:
                    raise RuntimeError(f'stage {st.name} '
                                       + (f'step {rec["failed_step"]} ' if rec.get('failed_step') else '')
                                       + f'exited {rec["run"]["exit_code"]}'
                                       + (' (time limit)' if rec['run']['timed_out'] else ''))
                out_dir = run_dir / 'outputs' / st.name
                with ph.phase(f'copy_out:{st.name}'):
                    if failed:   # take what exists
                        present = await _present_outputs(env, st)
                    else:
                        present = list(st.outputs)
                    try:
                        rec['copied'] = await copy_out(env, st.output_root, present, out_dir,
                                                       max_bytes=st.output_max_bytes,
                                                       **({'max_entries': st.output_max_entries}
                                                          if st.output_max_entries is not None else {}))
                    except Exception:
                        missing = [n for n in present if n not in await _present_outputs(env, st)]
                        if not missing:
                            raise
                        rec.update(reason='outputs_missing', missing_outputs=missing)
                        raise OutputsMissing(f'outputs_missing: stage {st.name}: {missing[:20]} '
                                             f'not under {st.output_root}') from None
            finally:
                if env is not None:
                    with ph.phase(f'teardown:{st.name}'):
                        c = await stop_pod(env, kube, f'{rid}-{label}')
                    cleanups.append({'stage': st.name, **c})
                    rec['cleanup'] = c['all_gone']
            with ph.phase(f'host_check:{st.name}'):
                rec['outputs'] = check_output_files(out_dir, suffixes=st.output_suffixes,
                                                    max_bytes=st.output_max_bytes,
                                                    **({'max_files': st.output_max_entries}
                                                       if st.output_max_entries is not None else {}))
            outputs[st.name] = out_dir
            rec['ok'] = not failed
            res_dir = run_dir / 'stage_results' / st.name
            res_dir.mkdir(parents=True, exist_ok=True)
            _write(res_dir / STAGE_RESULT, stage_result(st, rec))
            results[st.name] = res_dir
        overview['ok'] = all(r['ok'] or s.allow_failure for s, r in zip(stages, overview['stages'].values()))
    except BaseException as exc:  # noqa: BLE001 - recorded; cleanup below
        overview['error'] = f'{type(exc).__name__}: {exc.args[0] if exc.args else exc}'[:2000]
        overview['reason'] = getattr(exc, 'reason', None)
        ph.log('run_error', error=overview['error'], tb=traceback.format_exc()[-4000:])
    overview['outputs'] = {k: str(v) for k, v in outputs.items()}
    overview['seconds_used'] = round(used, 3)
    overview['cleanup_all_gone'] = (all(c['all_gone'] for c in cleanups)
                                    and all_created_confirmed(uids, cleanups))
    overview['timings'] = ph.timings
    overview['end_utc'] = _utc()
    _write(run_dir / 'cleanup.json', cleanups)
    _write(run_dir / 'uids.json', uids)
    _write(run_dir / 'stages.json', overview)
    return overview


# --------------------------------------------------------------------------- stage entry scripts
ENTRY_PREAMBLE = r'''import json, os, sys


def wb_config():
    """The stage configuration: the JSON object given as the first argument."""
    return json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}


def wb_write_json(path, obj):
    """Write ``obj`` as strict JSON (no NaN) atomically."""
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as fh:
        json.dump(obj, fh, sort_keys=True, allow_nan=False)
    os.replace(tmp, path)
'''


def entry_material(host_dir, name: str, body: str, *, target: str = '/opt/caesrbench/stage'):
    """Write ``ENTRY_PREAMBLE + body`` as ``host_dir/<name>`` and return a Material at ``target``
    (the script is then ``<target>/<name>``)."""
    from caesrbench.agentpod.tasks.spec import Material
    if '/' in name or not name.endswith('.py'):
        raise ValueError('entry script name must be a plain *.py file name')
    d = Path(host_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(ENTRY_PREAMBLE + '\n' + body)
    return Material.dir(d, target)


def package_material(src_root, packages, host_dir, *, target: str = '/opt/caesrbench/src'):
    """Copy selected packages of a source tree (e.g. a package's ``runtime`` with
    ``caesrbench/domains``) into ``host_dir`` -- the top-level ``__init__.py`` files of the
    path plus each listed package without ``__pycache__`` -- and return a Material at
    ``target`` (put ``target`` on ``PYTHONPATH``)."""
    from caesrbench.agentpod.tasks.spec import Material
    src_root, host_dir = Path(src_root), Path(host_dir)
    for pkg in packages:
        parts = pkg.split('.')
        for i in range(1, len(parts)):
            init = src_root.joinpath(*parts[:i], '__init__.py')
            if init.is_file():
                (host_dir.joinpath(*parts[:i])).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(init, host_dir.joinpath(*parts[:i], '__init__.py'))
        shutil.copytree(src_root.joinpath(*parts), host_dir.joinpath(*parts), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__'))
    return Material.dir(host_dir, target)


def python_argv(script: str, config: dict | None = None, *, python: str = 'python3', isolated: bool = False):
    """``[python, (-I), script, json(config)]`` for a stage entry script."""
    argv = [python, *(['-I'] if isolated else []), script]
    if config is not None:
        argv.append(json.dumps(config, sort_keys=True, separators=(',', ':'), allow_nan=False))
    return argv
