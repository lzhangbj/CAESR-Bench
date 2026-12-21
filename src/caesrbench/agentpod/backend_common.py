"""Code shared by the container backends of the agent-in-Pod harness.

:class:`KubeError` (the error every backend raises; ``BackendError`` is the same class),
:class:`ExecOutput`, the exec family of :class:`PodBackend` (argv only, secrets on stdin) that
``kube.Kube`` and ``docker_backend.DockerBackend`` both use (each supplies ``exec_argv`` and
``request_timeout_sec``), and pure helpers over Pod status dictionaries. The queue and
scheduling-gate helpers act only on fields a cluster scheduler sets; without one they observe
nothing. Nothing here talks to a cluster or to Docker.
"""
from __future__ import annotations

import os
import re
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass


class KubeError(RuntimeError):
    pass


POD_MESSAGE_MAX = 1000


def pod_status_message(pod: dict | None, limit: int = POD_MESSAGE_MAX) -> str:
    """Why a Pod did not start, from its status (bounded): phase reason/message (kubelet,
    e.g. ``OutOfcpu``), conditions that are not True with their message (scheduler, e.g.
    ``Unschedulable``) and waiting/terminated container reasons."""
    if not pod:
        return 'pod not found'
    st = pod.get('status') or {}
    parts = [f'phase={st.get("phase")}']
    if st.get('reason') or st.get('message'):
        parts.append(f'{st.get("reason") or ""}: {st.get("message") or ""}'.strip(': '))
    for c in st.get('conditions') or []:
        if c.get('status') != 'True' and (c.get('reason') or c.get('message')):
            parts.append(f'{c.get("type")} {c.get("reason") or ""}: {c.get("message") or ""}'.strip(': '))
    for key in ('initContainerStatuses', 'containerStatuses'):
        for cs in st.get(key) or []:
            for which in ('waiting', 'terminated'):
                s = (cs.get('state') or {}).get(which) or {}
                if s.get('reason') and not (which == 'terminated' and s.get('exitCode') == 0):
                    parts.append(f'{cs.get("name")} {which} {s.get("reason")}'
                                 + (f': {s["message"]}' if s.get('message') else ''))
    return '; '.join(parts)[:limit]


TERMINAL_PHASES = ('Succeeded', 'Failed')
_TERM_KEYS = ('exitCode', 'signal', 'reason', 'message', 'startedAt', 'finishedAt', 'containerID')


def pod_end_state(pod: dict | None, uid: str | None, container: str) -> dict:
    """What the cluster says about a running Pod, read-only and bounded in size.

    ``terminated`` is True when the Pod is gone (``pod`` is None, or the name now carries another
    UID), its phase is terminal (``Succeeded``/``Failed``), or ``container``'s state is
    ``terminated``. Fields: ``gone``, ``uid`` (expected), ``uid_seen``, ``phase``, ``reason``,
    ``message`` (Pod ``status.reason``/``status.message``), ``deletion_timestamp``, ``node``,
    ``container`` (``{name, state, ready, restart_count, terminated: {exitCode, signal, reason,
    message, startedAt, finishedAt, containerID}}``, ``terminated`` None while it runs)."""
    rec: dict = {'uid': uid, 'uid_seen': None, 'gone': False, 'terminated': False, 'phase': None,
                 'reason': None, 'message': None, 'deletion_timestamp': None, 'node': None,
                 'container': None}
    if not pod:
        rec.update(gone=True, terminated=True)
        return rec
    meta, st = pod.get('metadata') or {}, pod.get('status') or {}
    rec['uid_seen'] = meta.get('uid')
    if uid and meta.get('uid') != uid:
        rec.update(gone=True, terminated=True)      # the name now belongs to another Pod
        return rec
    rec.update(phase=st.get('phase'), reason=st.get('reason'),
               message=(str(st['message'])[:POD_MESSAGE_MAX] if st.get('message') else None),
               deletion_timestamp=meta.get('deletionTimestamp'),
               node=(pod.get('spec') or {}).get('nodeName'))
    for cs in st.get('containerStatuses') or []:
        if cs.get('name') != container:
            continue
        state = cs.get('state') or {}
        term = state.get('terminated')
        rec['container'] = {
            'name': container, 'state': next(iter(state), None), 'ready': cs.get('ready'),
            'restart_count': cs.get('restartCount'),
            'terminated': ({k: (str(term[k])[:POD_MESSAGE_MAX] if k == 'message' else term[k])
                            for k in _TERM_KEYS if term.get(k) is not None} if term is not None else None)}
        if term is not None:
            rec['terminated'] = True
    if rec['phase'] in TERMINAL_PHASES:
        rec['terminated'] = True
    return rec


# Kubelet admission rejection: the kubelet refused a Pod that the scheduler bound to its
# node, before any container ran. ``kubelet.rejectPod`` sets exactly ``phase=Failed``, the reason and
# ``message="Pod was rejected: " + message`` (pkg/kubelet/kubelet.go). Reasons that mean "this node
# refused the Pod at admission":
# * ``OutOf<resource>``: ``InsufficientResourceError`` in pkg/kubelet/lifecycle/predicate.go
#   (``OutOfcpu``, ``OutOfmemory``, ``OutOfephemeral-storage``, ``OutOfpods`` and, for every other
#   resource such as ``nvidia.com/gpu``, ``InsufficientResourcePrefix + resourceName``, prefix "OutOf");
# * ``NodeAffinity``: the same admit function's ``PredicateFailureError`` for the required node
#   affinity predicate (reason = predicate name, ``nodeaffinity.Name``);
# * ``NodeShutdown``: ``NodeShutdownNotAdmittedReason`` in pkg/kubelet/nodeshutdown (message
#   "Pod was rejected as the node is shutting down.").
# Not included: ``Terminated`` (node shutdown of a Pod that was already running), ``Evicted``,
# ``DeadlineExceeded`` and every other reason.
ADMISSION_REASON_PREFIX = 'OutOf'
ADMISSION_REASONS = ('NodeAffinity', 'NodeShutdown')
REJECTED_MESSAGE_PREFIX = 'Pod was rejected'
_OUT_OF = re.compile(r'OutOf[A-Za-z0-9][A-Za-z0-9._/-]*')


def any_container_started(status: dict | None) -> bool:
    """True when any (init, main or ephemeral) container of the Pod was created or ran: a container
    ID, ``started``, a restart, or a running/terminated current or last state."""
    st = status or {}
    for key in ('initContainerStatuses', 'containerStatuses', 'ephemeralContainerStatuses'):
        for cs in st.get(key) or []:
            if cs.get('containerID') or cs.get('started') or int(cs.get('restartCount') or 0) > 0:
                return True
            for which in ('state', 'lastState'):
                s = cs.get(which) or {}
                if s.get('running') is not None or s.get('terminated') is not None:
                    return True
    return False


def admission_rejection(pod: dict | None) -> str | None:
    """``'kubelet admission rejection <reason>: <message>'`` when the kubelet of the Pod's node refused
    it at admission (see above) and no container of it was created or ran; otherwise ``None``."""
    if not pod or not ((pod.get('spec') or {}).get('nodeName')):
        return None
    st = pod.get('status') or {}
    reason, message = str(st.get('reason') or ''), str(st.get('message') or '')
    if st.get('phase') != 'Failed' or not message.startswith(REJECTED_MESSAGE_PREFIX):
        return None
    if not (_OUT_OF.fullmatch(reason) or reason in ADMISSION_REASONS):
        return None
    if any_container_started(st):
        return None
    return f'kubelet admission rejection {reason}: {message}'[:500]


# Volume provisioning failure that pins a Pod to a full node. With
# ``WaitForFirstConsumer`` local volumes (``csi-driver-lvm-striped``, provisioner
# ``lvm.csi.metal-stack.io``) the scheduler picks a node, provisions every claim there and only then
# binds the Pod. When one claim was provisioned (Bound, PVC annotation ``volume.kubernetes.io/
# selected-node`` = that node) and another cannot be (the driver reports, on the claim, event
# ``Warning ProvisioningFailed`` "failed to provision volume with StorageClass ...: rpc error: code =
# ResourceExhausted desc = volume creation failed"), the bound claim pins the Pod to that node and the
# scheduler repeats ``PodScheduled=False`` "running PreBind plugin "VolumeBinding": binding volumes:
# provisioning failed for PVC "<claim>"" until the start limit.
PROVISION_MIN_COUNT = 3          # driver failures on the claim ...
PROVISION_MIN_SPAN_SEC = 60.0    # ... spread over at least this long (event timestamps)
SELECTED_NODE_ANNOTATION = 'volume.kubernetes.io/selected-node'
CAPACITY_MARKERS = ('code = resourceexhausted', 'no space left', 'not enough space', 'insufficient free space',
                    'out of space', 'insufficient capacity', 'not enough free space')
_PROVISION_COND = re.compile(r'provisioning failed for PVC "([^"]+)"')


def _epoch(ts) -> float | None:
    if not ts:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def event_occurrences(e: dict) -> tuple[int, float | None, float | None]:
    """``(count, first, last)`` of a core/v1 Event: aggregated ``count``/``firstTimestamp``/
    ``lastTimestamp`` or the newer ``series``/``eventTime`` form (epoch seconds)."""
    series = e.get('series') or {}
    count = int(series.get('count') or e.get('count') or 1)
    first = _epoch(e.get('firstTimestamp')) or _epoch(e.get('eventTime'))
    last = _epoch(series.get('lastObservedTime')) or _epoch(e.get('lastTimestamp')) or first
    return count, first, last


def provisioning_failed_claim(pod: dict | None, claims) -> str | None:
    """The claim (one of ``claims``) the scheduler reports as "provisioning failed" for a Pending,
    unscheduled Pod none of whose containers was created; otherwise ``None``."""
    if not pod:
        return None
    st, spec = pod.get('status') or {}, pod.get('spec') or {}
    if st.get('phase') != 'Pending' or spec.get('nodeName') or any_container_started(st):
        return None
    for c in st.get('conditions') or []:
        if c.get('type') == 'PodScheduled' and c.get('status') == 'False':
            m = _PROVISION_COND.search(str(c.get('message') or ''))
            if m and m.group(1) in claims:
                return m.group(1)
    return None


def provisioning_failure(pod: dict | None, claims: dict, events: dict, *, min_count: int = PROVISION_MIN_COUNT,
                         min_span_sec: float = PROVISION_MIN_SPAN_SEC) -> dict | None:
    """The capacity provisioning failure of one of the Pod's own claims, or ``None``.

    ``claims``: ``{claim name: PVC object or None}`` (only this Pod's claims); ``events``:
    ``{claim name: [core/v1 Event, ...]}``. Requires: the Pod is Pending with no node and no container
    created; its ``PodScheduled`` condition is False naming one of ``claims`` as "provisioning failed";
    that claim's own (UID-matched) ``Warning ProvisioningFailed`` events carry a capacity marker at least
    ``min_count`` times over at least ``min_span_sec``. Returns ``{'confirmed', 'claim', 'message',
    'count', 'span_s', 'node', 'node_source', 'node_unknown'}``: ``confirmed`` False while the
    thresholds are not met; ``node`` only when every other Bound claim of the Pod names the same
    ``selected-node`` and the Pod's ``nominatedNodeName`` (if any) agrees."""
    claim = provisioning_failed_claim(pod, claims)
    if claim is None:
        return None
    st = pod.get('status') or {}
    pvc_uid = (((claims.get(claim) or {}).get('metadata') or {}).get('uid'))
    count, first, last, message = 0, None, None, None
    for e in events.get(claim) or []:
        inv = e.get('involvedObject') or {}
        if e.get('type') != 'Warning' or e.get('reason') != 'ProvisioningFailed':
            continue
        if pvc_uid and inv.get('uid') and inv.get('uid') != pvc_uid:
            continue
        msg = str(e.get('message') or '')
        if not any(k in msg.lower() for k in CAPACITY_MARKERS):
            continue
        n, f, l = event_occurrences(e)
        count += n
        first = f if first is None or (f is not None and f < first) else first
        last = l if last is None or (l is not None and l > last) else last
        message = msg
    if not count:
        return None
    span = (last - first) if first is not None and last is not None else 0.0
    out = {'confirmed': count >= min_count and span >= min_span_sec, 'claim': claim, 'message': (message or '')[:500],
           'count': count, 'span_s': round(span, 1), 'node': None, 'node_source': None, 'node_unknown': None,
           'nominated_node': st.get('nominatedNodeName')}
    bound = {name: ((c.get('metadata') or {}).get('annotations') or {}).get(SELECTED_NODE_ANNOTATION)
             for name, c in claims.items() if name != claim and c and (c.get('status') or {}).get('phase') == 'Bound'}
    nodes = {n for n in bound.values() if n}
    nominated = st.get('nominatedNodeName')
    if not bound:
        out['node_unknown'] = 'no other claim of the Pod is Bound (nothing pins the Pod to a node)'
    elif len(nodes) != 1 or None in bound.values():
        out['node_unknown'] = f'bound claims name no single selected-node: {bound}'
    elif nominated and nominated not in nodes:
        out['node_unknown'] = f'nominatedNodeName {nominated} differs from the bound claims\' node {sorted(nodes)}'
    else:
        out['node'] = next(iter(nodes))
        out['node_source'] = (f'{SELECTED_NODE_ANNOTATION} of bound claim(s) {sorted(bound)}'
                              + (' = nominatedNodeName' if nominated else ''))
    return out


# Scheduling gate left on an admitted Pod. Kueue (v0.16.9 on this cluster, with topology
# aware scheduling) creates every harness Pod with ``spec.schedulingGates`` ``kueue.x-k8s.io/admission``
# and ``kueue.x-k8s.io/topology`` and annotation ``kueue.x-k8s.io/workload: <Workload name>`` (the
# Workload is owned by the Pod). When the Workload is admitted (its ``Admitted`` and ``QuotaReserved``
# conditions turn True, ``status.admission.podSetAssignments[].topologyAssignment`` names the node)
# the admission gate goes, then the topology ungater sets ``nodeSelector kubernetes.io/hostname`` and
# removes the topology gate; normally within seconds to a minute or two. Observed in practice: Workload
# Admitted, ``kueue.x-k8s.io/topology`` still on the Pod 19 minutes later. The ``PodScheduled=False SchedulingGated`` condition is stale after the
# gates go (it stays until the scheduler writes again), so only ``spec.schedulingGates`` is read.
# Waiting for admission in the queue (Workload not Admitted) is never a failure.
ADMISSION_GATE = 'kueue.x-k8s.io/admission'
TOPOLOGY_GATE = 'kueue.x-k8s.io/topology'
WORKLOAD_ANNOTATION = 'kueue.x-k8s.io/workload'
GATE_STALL_SEC = 300.0           # gates still present this long after the Workload's Admitted time
GATE_STALL_FALLBACK_SEC = 600.0  # Workload unreadable: admission gate gone, other gate seen this long
GATE_CHECK_INTERVAL_SEC = 15.0   # between reads of the Pod's Workload while the Pod is gated
GATE_CONFIRM_SEC = 20.0          # the confirmed state must hold on two reads this far apart


class SchedulingGateStalled(KubeError):
    """An admitted Pod kept a scheduling gate past the threshold (:func:`gate_stall`). ``detail``:
    the recognition record (the Pod's gates, the Workload's conditions and assignment)."""
    reason = 'scheduling_gate_stalled'

    def __init__(self, detail: dict):
        self.detail = dict(detail)
        super().__init__(f'scheduling_gate_stalled: gates {detail.get("gates")} still on the Pod '
                         f'{detail.get("stalled_s")} s after {detail.get("since")} '
                         f'(workload {detail.get("workload")}, basis {detail.get("basis")})')


def _condition(obj: dict | None, ctype: str) -> dict | None:
    for c in ((obj or {}).get('status') or {}).get('conditions') or []:
        if c.get('type') == ctype:
            return c
    return None


def workload_assigned_node(workload: dict | None) -> str | None:
    """The one node the admitted Workload's topology assignment names (``kubernetes.io/hostname``
    level, one domain), else ``None``."""
    nodes = set()
    for ps in (((workload or {}).get('status') or {}).get('admission') or {}).get('podSetAssignments') or []:
        ta = ps.get('topologyAssignment') or {}
        levels = ta.get('levels') or []
        if levels != ['kubernetes.io/hostname']:
            return None
        for sl in ta.get('slices') or []:                   # v1beta2 form
            for v in sl.get('valuesPerLevel') or []:
                if isinstance(v.get('universal'), str) and v['universal']:
                    nodes.add(v['universal'])
        for d in ta.get('domains') or []:                   # v1beta1 form
            nodes.update(x for x in d.get('values') or [] if isinstance(x, str) and x)
    return next(iter(nodes)) if len(nodes) == 1 else None


def gate_stall(pod: dict | None, workload: dict | None, *, now: float, threshold_sec: float = GATE_STALL_SEC,
               observed_since: float | None = None, fallback_sec: float = GATE_STALL_FALLBACK_SEC,
               workload_error: str | None = None) -> dict | None:
    """A scheduling gate left on an admitted Pod, or ``None`` (no candidate).

    ``pod``: the Pod object; ``workload``: its Kueue Workload (``None`` when it could not be read;
    one not owned by the Pod's UID counts as unreadable); ``now``: epoch seconds. Candidate only
    while the Pod is Pending, has no node, no container was created and ``spec.schedulingGates`` is
    not empty. Then:

    * Workload readable: ``None`` unless its ``Admitted`` condition is True (still waiting in the
      queue keeps its full allowance). Admitted: every gate still on the Pod counts, measured from
      the ``Admitted`` condition's ``lastTransitionTime``; ``confirmed`` at ``threshold_sec``.
    * Workload unreadable (conservative rule): ``None`` while the admission gate is still on the Pod
      (no way to tell queue waiting). Admission gate gone (Kueue removes it only on admission) and
      another gate present: measured from ``observed_since`` -- the caller's own first, continuous
      observation of that state -- and ``confirmed`` at ``fallback_sec`` (longer). Without
      ``observed_since`` never confirmed.

    Record: ``confirmed``, ``basis`` ('workload'/'observation'), ``gates``, ``since`` (ISO or epoch),
    ``stalled_s``, ``threshold_s``, ``workload``, ``workload_uid``, ``workload_conditions``,
    ``assigned_node`` (topology assignment, one node), ``pod_uid``, ``pod_created``,
    ``pod_conditions``, ``node_selector``, ``workload_error``."""
    if not pod:
        return None
    meta, spec, st = pod.get('metadata') or {}, pod.get('spec') or {}, pod.get('status') or {}
    gates = [str(g.get('name')) for g in spec.get('schedulingGates') or [] if g.get('name')]
    if not gates or spec.get('nodeName') or st.get('phase') not in (None, 'Pending') or any_container_started(st):
        return None
    wmeta = (workload or {}).get('metadata') or {}
    if workload is not None and meta.get('uid') not in [o.get('uid') for o in wmeta.get('ownerReferences') or []]:
        workload_error = workload_error or f'workload {wmeta.get("name")} is not owned by the Pod'
        workload = None
        wmeta = {}
    rec = {'confirmed': False, 'basis': None, 'gates': gates, 'since': None, 'stalled_s': None,
           'threshold_s': None, 'workload': wmeta.get('name') or (meta.get('annotations') or {}).get(WORKLOAD_ANNOTATION),
           'workload_uid': wmeta.get('uid'),
           'workload_conditions': [{k: c.get(k) for k in ('type', 'status', 'reason', 'lastTransitionTime')}
                                   | {'message': str(c.get('message') or '')[:300]}
                                   for c in ((workload or {}).get('status') or {}).get('conditions') or []],
           'assigned_node': workload_assigned_node(workload), 'pod_uid': meta.get('uid'),
           'pod_created': meta.get('creationTimestamp'),
           'pod_conditions': [{k: c.get(k) for k in ('type', 'status', 'reason', 'lastTransitionTime')}
                              for c in st.get('conditions') or []],
           'node_selector': dict(spec.get('nodeSelector') or {}), 'workload_error': workload_error}
    if workload is not None:
        adm = _condition(workload, 'Admitted')
        if not adm or adm.get('status') != 'True':
            return None
        since = _epoch(adm.get('lastTransitionTime'))
        if since is None:
            return None
        rec.update(basis='workload', since=adm.get('lastTransitionTime'), threshold_s=threshold_sec,
                   stalled_s=round(now - since, 1), confirmed=now - since >= threshold_sec)
        return rec
    if ADMISSION_GATE in gates:
        return None
    rec.update(basis='observation', since=observed_since, threshold_s=fallback_sec,
               stalled_s=None if observed_since is None else round(now - observed_since, 1),
               confirmed=observed_since is not None and now - observed_since >= fallback_sec)
    return rec


class GateStallWatch:
    """Polling helper around :func:`gate_stall` for one Pod (``name`` with ``uid``; blocking calls).

    :meth:`poll` reads the Pod (or takes the one the caller just read) at most every
    ``interval_sec``, reads its Workload only while the Pod is gated, and returns the record once it
    is ``confirmed`` on two reads at least ``confirm_sec`` apart; otherwise ``None``. Read errors
    count as "nothing seen". ``last``: the most recent record (also unconfirmed)."""

    def __init__(self, kube, name: str, uid: str | None, *, threshold_sec: float = GATE_STALL_SEC,
                 fallback_sec: float = GATE_STALL_FALLBACK_SEC, interval_sec: float = GATE_CHECK_INTERVAL_SEC,
                 confirm_sec: float = GATE_CONFIRM_SEC, clock=time.time, monotonic=time.monotonic):
        self.kube, self.name, self.uid = kube, name, uid
        self.threshold_sec, self.fallback_sec = threshold_sec, fallback_sec
        self.interval_sec, self.confirm_sec = interval_sec, confirm_sec
        self.clock, self.monotonic = clock, monotonic
        self.observed_since: float | None = None
        self.seen: list[float] = []
        self.last: dict | None = None
        self._next = 0.0

    def poll(self, pod: dict | None = None) -> dict | None:
        t = self.monotonic()
        if t < self._next:
            return None
        self._next = t + self.interval_sec
        try:
            if pod is None:
                pod = self.kube.get_pod(self.name)
            meta = (pod or {}).get('metadata') or {}
            if not pod or (self.uid and meta.get('uid') != self.uid):
                self.seen.clear()
                return None
            spec = pod.get('spec') or {}
            gates = [g.get('name') for g in spec.get('schedulingGates') or []]
            if not gates or spec.get('nodeName'):
                self.observed_since = None
                self.seen.clear()
                return None
            now = self.clock()
            if ADMISSION_GATE in gates:
                self.observed_since = None
            elif self.observed_since is None:
                self.observed_since = now
            workload, error = None, None
            wname = (meta.get('annotations') or {}).get(WORKLOAD_ANNOTATION)
            if not wname:
                error = f'Pod has no {WORKLOAD_ANNOTATION} annotation'
            else:
                try:
                    workload = self.kube.get_workload(wname)
                    if workload is None:
                        error = f'workload {wname} not found'
                except (KubeError, ValueError) as e:
                    error = f'workload {wname} unreadable: {e}'[:300]
            res = gate_stall(pod, workload, now=now, threshold_sec=self.threshold_sec,
                             observed_since=self.observed_since, fallback_sec=self.fallback_sec,
                             workload_error=error)
        except Exception:  # noqa: BLE001 - an unreadable state is not a failure
            res = None
        self.last = res
        if not res or not res['confirmed']:
            self.seen.clear()
            return None
        self.seen.append(t)
        if self.seen[-1] - self.seen[0] < self.confirm_sec:
            self._next = min(self._next, self.seen[0] + self.confirm_sec)
            return None
        return res


# Waiting in the Kueue queue for quota. While the ClusterQueue has no unused quota for the
# Pod, Kueue keeps the admission gate on it and its Workload reports ``QuotaReserved`` False, reason
# ``Pending``, message "couldn't assign flavors to pod set main: insufficient unused quota for
# nvidia.com/gpu in flavor default, 2 more needed" (observed with a full ClusterQueue;
# no ``Admitted`` condition yet; the Pod's ``PodScheduled`` is False ``SchedulingGated``). That
# time is governed by the scheduling policy's per-logical-Pod queue allowance
# (``caesrbench.runtime.scheduling.POD_QUEUE_SECONDS``, 86400 s), not by the start wait: every start
# wait that uses a :class:`QueueWatch` is extended by exactly the seconds the watch saw the Pod
# queued for quota. Anything else (Workload missing or unreadable, other reasons such as
# "request > maximum capacity", "resource ... unavailable in ClusterQueue", an inadmissible or
# deactivated Workload, an admitted Workload whose gate stays) is charged to the start wait. An exhausted allowance raises :class:`QueueAllowanceExhausted`.
QUEUE_ALLOWANCE_ENV = 'CAESRBENCH_AGENTPOD_QUEUE_SECONDS'
QUEUE_CHECK_INTERVAL_SEC = 15.0   # between reads of the Workload while the Pod has the admission gate
QUEUE_NOTE_SEC = 300.0            # a ``queue_wait`` event at most this often while queued
QUOTA_PENDING_REASON = 'Pending'
_QUOTA_PENDING = re.compile(r'insufficient unused quota for \S+ in flavor \S+, \d+ more needed')
_NEVER_FITS = ('maximum capacity', 'unavailable in clusterqueue', "doesn't exist", 'does not exist',
               'deactivated', 'inadmissible', 'not found')


def queue_allowance_sec(value=None) -> float:
    """The per-logical-Pod queue allowance: ``value`` if given, else ``$CAESRBENCH_AGENTPOD_QUEUE_SECONDS``
    (the run's override), else the scheduling policy's ``POD_QUEUE_SECONDS``. Finite and > 0."""
    if value is None:
        raw = os.environ.get(QUEUE_ALLOWANCE_ENV)
        if raw not in (None, ''):
            value = raw
        else:
            from caesrbench.runtime.scheduling import POD_QUEUE_SECONDS
            value = POD_QUEUE_SECONDS
    v = float(value)
    if not (v > 0) or v == float('inf'):
        raise ValueError(f'queue allowance must be a finite number of seconds > 0 (got {value!r})')
    return v


def quota_queued(pod: dict | None, workload: dict | None) -> dict | None:
    """What the cluster says when the Pod is held in the Kueue queue for lack of quota, else ``None``.

    All of: the Pod is Pending (or has no phase), has no node, no container was created, its
    ``spec.schedulingGates`` holds ``kueue.x-k8s.io/admission``; the Workload is readable, owned by
    the Pod's UID, not deactivated (``spec.active`` False), not ``Admitted``/``Evicted``/``Finished``;
    its ``QuotaReserved`` condition is ``False`` with reason ``Pending`` and a message saying
    "insufficient unused quota for <resource> in flavor <flavor>, <n> more needed" and nothing that
    says it can never fit. Record: ``workload``, ``reason``, ``message``, ``since`` (the condition's
    ``lastTransitionTime``), ``gates``, ``pod_scheduled`` (status/reason of the Pod condition)."""
    if not pod or not workload:
        return None
    meta, spec, st = pod.get('metadata') or {}, pod.get('spec') or {}, pod.get('status') or {}
    gates = [str(g.get('name')) for g in spec.get('schedulingGates') or [] if g.get('name')]
    if (ADMISSION_GATE not in gates or spec.get('nodeName') or st.get('phase') not in (None, 'Pending')
            or any_container_started(st)):
        return None
    wmeta = workload.get('metadata') or {}
    if not meta.get('uid') or meta.get('uid') not in [o.get('uid') for o in wmeta.get('ownerReferences') or []]:
        return None
    if (workload.get('spec') or {}).get('active') is False:
        return None
    for ctype in ('Admitted', 'Evicted', 'Finished'):
        c = _condition(workload, ctype)
        if c and c.get('status') == 'True':
            return None
    qr = _condition(workload, 'QuotaReserved')
    if not qr or qr.get('status') != 'False' or qr.get('reason') != QUOTA_PENDING_REASON:
        return None
    message = str(qr.get('message') or '')
    if not _QUOTA_PENDING.search(message) or any(m in message.lower() for m in _NEVER_FITS):
        return None
    ps = next((c for c in st.get('conditions') or [] if c.get('type') == 'PodScheduled'), {}) or {}
    return {'workload': wmeta.get('name'), 'reason': qr.get('reason'), 'message': message[:300],
            'since': qr.get('lastTransitionTime'), 'gates': gates,
            'pod_scheduled': {'status': ps.get('status'), 'reason': ps.get('reason')}}


# Reclaim/preemption by Kueue, as observed on a cluster: the Workload gets
# ``Evicted`` True reason ``Preempted`` and ``Preempted`` True reason ``InClusterQueue``/
# ``InCohortReclamation``/``InCohortReclaimWhileBorrowing`` with message "Preempted to accommodate a
# workload ... due to reclamation within the cohort[ while borrowing]; preemptor path: ...", and
# ``Requeued`` True ``Preempted``; Kueue marks a plain Pod it stops with the Pod condition
# ``TerminatedByKueue`` (seen with reason ``UnschedulableOnAssignedNode``) or ``DisruptionTarget``.
KUEUE_POD_CONDITIONS = ('TerminatedByKueue', 'TerminationTarget')


def kueue_termination(pod: dict | None, workload: dict | None) -> dict | None:
    """Evidence that Kueue evicted/preempted/terminated this Pod (pod conditions above, Workload
    ``Evicted``/``Preempted`` True), else ``None``. Bounded."""
    out: dict = {}
    for c in ((pod or {}).get('status') or {}).get('conditions') or []:
        if c.get('status') == 'True' and (c.get('type') in KUEUE_POD_CONDITIONS or (
                c.get('type') == 'DisruptionTarget' and 'kueue' in str(c.get('reason') or '').lower())):
            out.setdefault('pod_conditions', []).append(
                {k: str(c.get(k) or '')[:300] for k in ('type', 'reason', 'message', 'lastTransitionTime')})
    for ctype in ('Evicted', 'Preempted'):
        c = _condition(workload, ctype)
        if c and c.get('status') == 'True':
            out.setdefault('workload_conditions', []).append(
                {k: str(c.get(k) or '')[:300] for k in ('type', 'reason', 'message', 'lastTransitionTime')})
    if not out:
        return None
    out['queue'] = (((pod or {}).get('metadata') or {}).get('labels') or {}).get('kueue.x-k8s.io/queue-name')
    return out


class QueueAllowanceExhausted(KubeError):
    """The Pod stayed queued for quota (:func:`quota_queued`) past its queue allowance: it was never
    admitted. ``detail``: :meth:`QueueWatch.record`."""
    reason = 'queue_allowance_exhausted'

    def __init__(self, detail: dict):
        self.detail = dict(detail)
        super().__init__(f'queue_allowance_exhausted: pod never admitted; queued for quota '
                         f'{detail.get("queued_total_s")} s (allowance {detail.get("allowance_s")} s, workload '
                         f'{detail.get("workload")}: {detail.get("reason")}: {detail.get("message")})')


def _utc(t: float | None) -> str | None:
    if t is None:
        return None
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class QueueWatch:
    """Seconds one Pod (``name`` with ``uid``) spends queued for quota, observed from the Pod reads
    of a start wait (:meth:`observe`; blocking calls). The Workload is read at most every
    ``interval_sec`` and only while the Pod has the admission gate; between reads the last verdict
    holds while the gate stays. An interval counts as queued when the previous verdict was "queued"
    and the Pod still has the admission gate. ``used_sec``: queue seconds of earlier attempts of the
    same logical Pod (the allowance is cumulative). ``log(kind, **fields)``: ``queue_wait_start``,
    ``queue_wait`` (at most every ``note_sec``), ``queue_admitted``, ``queue_allowance_exhausted``.
    Read errors count as "not queued" (charged to the start wait)."""

    def __init__(self, kube, name: str, uid: str | None, *, allowance_sec: float | None = None,
                 used_sec: float = 0.0, log=None, interval_sec: float = QUEUE_CHECK_INTERVAL_SEC,
                 note_sec: float = QUEUE_NOTE_SEC, clock=time.time, monotonic=time.monotonic, planner=None):
        self.kube, self.name, self.uid = kube, name, uid
        # ``borrow.QueuePlanner`` (or None): consulted only while the Pod is queued for
        # quota; it may raise ``borrow.QueueMove`` (the caller deletes and recreates on another queue).
        self.planner = planner
        self.allowance_sec = queue_allowance_sec(allowance_sec)
        self.used_sec = float(used_sec or 0.0)
        self.log = log
        self.interval_sec, self.note_sec = interval_sec, note_sec
        self.clock, self.monotonic = clock, monotonic
        # Single host (Docker): the seconds the Pod's create waited for a GPU lease count as queued
        # (never charged to a start timeout); 0 for a cluster backend and for test fakes.
        lease = getattr(type(kube), 'lease_wait_sec', None)
        self.lease_wait_s = float(lease(kube, name) or 0.0) if callable(lease) else 0.0
        self.queued_s = self.lease_wait_s
        self.queued = False
        self.info: dict | None = None
        self.began: float | None = None
        self.admitted: float | None = None
        self.admitted_basis: str | None = None
        self.workload_error: str | None = None
        self.notes = 0
        self._last: float | None = None
        self._next = 0.0
        self._last_note: float | None = None
        self._lock = threading.Lock()

    def _emit(self, kind: str, **fields) -> None:
        if self.log is not None:
            try:
                self.log(kind, **fields)
            except Exception:  # noqa: BLE001 - evidence must never break a start wait
                pass

    def _left_queue(self, basis: str) -> None:
        self.queued = False
        if self.began is not None and self.admitted is None:
            self.admitted, self.admitted_basis = self.clock(), basis
            if self.planner is not None:
                self.planner.admitted()
            self._emit('queue_admitted', **self.record())

    def observe(self, pod: dict | None) -> None:
        with self._lock:
            self._observe(pod)

    def _observe(self, pod: dict | None) -> None:
        t = self.monotonic()
        meta, spec = (pod or {}).get('metadata') or {}, (pod or {}).get('spec') or {}
        if not pod or (self.uid and meta.get('uid') != self.uid):
            self.queued, self._last = False, t
            return
        gates = [g.get('name') for g in spec.get('schedulingGates') or []]
        gated = ADMISSION_GATE in gates and not spec.get('nodeName')
        self.workload_name = (meta.get('annotations') or {}).get(WORKLOAD_ANNOTATION) or getattr(
            self, 'workload_name', None)
        if self.queued and gated and self._last is not None:
            self.queued_s += max(0.0, t - self._last)
        self._last = t
        if not gated:
            if self.queued or (self.began is not None and self.admitted is None):
                self._left_queue('admission_gate_removed')
            return
        if t >= self._next:
            self._next = t + self.interval_sec
            workload, self.workload_error = None, None
            wname = (meta.get('annotations') or {}).get(WORKLOAD_ANNOTATION)
            get = getattr(self.kube, 'get_workload', None)
            if wname and get is not None:
                try:
                    workload = get(wname)
                    if workload is None:
                        self.workload_error = f'workload {wname} not found'
                except Exception as e:  # noqa: BLE001 - unreadable: not queued (charged)
                    self.workload_error = f'workload {wname} unreadable: {e}'[:300]
            else:
                self.workload_error = 'no workload annotation' if not wname else 'kube cannot read workloads'
            info = quota_queued(pod, workload)
            if info:
                self.info = info
                if not self.queued and self.began is None:
                    self.began = self.clock()
                    self._last_note = t
                    self._emit('queue_wait_start', **self.record())
                self.queued = True
            elif self.queued:
                self._left_queue('workload_not_queued')
        if self.queued:
            if self._last_note is not None and t - self._last_note >= self.note_sec:
                self._last_note = t
                self.notes += 1
                self._emit('queue_wait', **self.record())
            if self.used_sec + self.queued_s >= self.allowance_sec:
                rec = self.record()
                self._emit('queue_allowance_exhausted', **rec)
                raise QueueAllowanceExhausted(rec)
            if self.planner is not None:
                self.planner.check(self, pod)            # may raise borrow.QueueMove

    def record(self) -> dict:
        info = self.info or {}
        return {'pod': self.name, 'pod_uid': self.uid, 'queued_s': round(self.queued_s, 1),
                'queued_total_s': round(self.used_sec + self.queued_s, 1), 'allowance_s': self.allowance_sec,
                'queue_began_utc': _utc(self.began), 'admitted_utc': _utc(self.admitted),
                'admitted_basis': self.admitted_basis, 'queued_now': self.queued,
                'workload': info.get('workload'), 'reason': info.get('reason'), 'message': info.get('message'),
                'quota_reserved_since': info.get('since'), 'pod_scheduled': info.get('pod_scheduled'),
                'workload_error': self.workload_error, 'gpu_lease_wait_s': round(self.lease_wait_s, 1)}


def _accepts(fn, kw: str) -> bool:
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return kw in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def call_queue_aware(fn, *args, queue_watch: 'QueueWatch | None' = None, **kwargs):
    """``fn(*args, **kwargs)`` plus ``queue_watch=`` when ``fn`` takes it (older test fakes do not)."""
    if queue_watch is not None and _accepts(fn, 'queue_watch'):
        kwargs['queue_watch'] = queue_watch
    return fn(*args, **kwargs)


def wait_ready_watched(kube, name: str, timeout: float, *, queue_watch: 'QueueWatch | bool | None' = None) -> dict:
    """``kube.wait_ready(name, timeout)`` with the scheduling-gate watch (raises
    :class:`SchedulingGateStalled`) when ``kube`` is behind a cluster scheduler (a real ``Kube``); any other object (a test
    fake) is waited on as before. For Pods created without :class:`AgentPodEnvironment` whose caller
    retries through ``evaluate_common.retry_rejected_raw_pod``. ``queue_watch``: a
    :class:`QueueWatch` (or ``None``: a default one for a real :class:`Kube`, ``False``: none) keeps
    time queued for quota out of ``timeout``."""
    if getattr(kube, 'has_scheduler', None) is True:
        if queue_watch is None:
            queue_watch = True
        return kube.wait_ready(name, timeout, gate_watch=True, queue_watch=queue_watch or None)
    if queue_watch:
        return call_queue_aware(kube.wait_ready, name, timeout, queue_watch=queue_watch)
    return kube.wait_ready(name, timeout)


@dataclass
class ExecOutput:
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False


BackendError = KubeError


class PodBackend:
    """The exec family. Subclasses provide ``exec_argv(pod, argv, *, container, stdin)`` and
    ``request_timeout_sec``."""

    def exec(self, pod: str, argv: list[str], *, stdin: bytes | None = None,
             timeout: float | None = None, container: str | None = None) -> ExecOutput:
        """Run ``argv`` in the Pod. Secrets belong in ``stdin``, never in ``argv``.

        The return code is kubectl's: the remote exit code when the command ran,
        or a kubectl failure code. Callers that must tell them apart print a marker.
        """
        timeout = self.request_timeout_sec if timeout is None else timeout
        cmd = self.exec_argv(pod, argv, container=container, stdin=stdin is not None)
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, timeout=timeout,
                               stdin=None if stdin is not None else subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            return ExecOutput(124, e.stdout or b'', e.stderr or b'', timed_out=True)
        return ExecOutput(p.returncode, p.stdout, p.stderr)

    def exec_stream_in(self, pod: str, argv: list[str], writer, *, timeout: float,
                       container: str | None = None) -> ExecOutput:
        """Run ``argv`` with stdin produced by ``writer(fileobj)`` in a thread."""
        cmd = self.exec_argv(pod, argv, container=container, stdin=True)
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        errors: list[BaseException] = []

        def feed():
            try:
                writer(p.stdin)
            except BaseException as e:  # reported after the process ends
                errors.append(e)
            finally:
                try:
                    p.stdin.close()
                except OSError:
                    pass
        bufs = {'out': b'', 'err': b''}

        def drain(key, f):
            for chunk in iter(lambda: f.read(65536), b''):
                if len(bufs[key]) < 1 << 20:
                    bufs[key] += chunk
        threads = [threading.Thread(target=feed, daemon=True),
                   threading.Thread(target=drain, args=('out', p.stdout), daemon=True),
                   threading.Thread(target=drain, args=('err', p.stderr), daemon=True)]
        for t in threads:
            t.start()
        timed_out = False
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            timed_out = True
        for t in threads:
            t.join(5)
        if timed_out:
            return ExecOutput(124, bufs['out'], bufs['err'], timed_out=True)
        if errors and p.returncode == 0:
            raise errors[0]
        return ExecOutput(p.returncode, bufs['out'], bufs['err'])

    def exec_stream_out(self, pod: str, argv: list[str], reader, *, timeout: float,
                        container: str | None = None, stdin: bytes | None = None):
        """Run ``argv`` and hand its stdout pipe to ``reader(fileobj)``; returns (result, ExecOutput).
        ``stdin`` (optional): bytes fed to the command's stdin from a thread (e.g. a file list)."""
        cmd = self.exec_argv(pod, argv, container=container, stdin=stdin is not None)
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        if stdin is not None:
            def feed():
                try:
                    p.stdin.write(stdin)
                except OSError:
                    pass
                finally:
                    try:
                        p.stdin.close()
                    except OSError:
                        pass
            threading.Thread(target=feed, daemon=True).start()
        err_chunks: list[bytes] = []

        def drain_err():
            kept = 0
            for chunk in iter(lambda: p.stderr.read(65536), b''):
                if kept < 65536:
                    err_chunks.append(chunk[:65536 - kept])
                    kept += len(err_chunks[-1])
        t = threading.Thread(target=drain_err, daemon=True)
        t.start()
        try:
            result = reader(p.stdout)
            # Drain trailing bytes (tar padding), bounded: never read unlimited data.
            if len(p.stdout.read(1 << 20)) >= 1 << 20:
                p.kill()
        except BaseException as exc:
            # when the reader found the stream invalid, let kubectl end by itself for a
            # moment, so its own exit status and stderr (why the stream ended) become evidence:
            # ``exc.kube_rc`` (None: still running, killed) and ``exc.kube_stderr`` (bounded tail).
            invalid = isinstance(exc, tarfile.TarError)
            if invalid:
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            rc = p.returncode
            p.kill()
            p.wait()
            if invalid:
                t.join(2)
                try:
                    exc.kube_rc = rc
                    exc.kube_stderr = b''.join(err_chunks)[-2000:]
                except Exception:  # noqa: BLE001 - evidence only
                    pass
            raise
        finally:
            timer.cancel()
        rc = p.wait()
        t.join(5)
        return result, ExecOutput(rc, b'', b''.join(err_chunks))
