"""One development phase of one task in the agent-in-Pod structure.

``run_development(task, agent, seconds=..., run_dir=...)``:

1. start the trusted proxy Pod (allowlist = the agent's model hosts);
2. build the agent Pod (egress only to the proxy; materials volume with the task
   runtime, guest tools and the agent CLI bundle), stream the materials in
   through the loader init container, wait for readiness;
3. run the task warmup (before the agent's clock), a network probe, upload the
   instruction to ``/work/.caesrbench/instruction.md``;
4. ``session.run_session`` (clock, reminder, submit/validate, auto-submit) and trace;
5. always: fetch the proxy access log, delete both Pods with UID preconditions and
   confirm the Pods and every ephemeral PVC gone by UID.

Companions: trusted Pods that run next to the agent for the whole
session (e.g. a C3 simulator with its network front end, :mod:`sim_companion`).
Each has ``await start(run) -> [(ip, port)]`` (called after the proxy; the
addresses join the agent Pod's egress and ``NO_PROXY``; ``mounts`` read
afterwards join the materials), ``await on_clock_start(deadline_epoch)`` (from
``session.run_session`` when ``deadline.json`` is written), ``await stop() -> dict``
(always, with UID-confirmed deletion; ``all_gone`` joins ``cleanup.json``) and
``evidence() -> dict`` (into ``run.json`` under ``companions``). Optional:
``await agent_created(pod_name, pod_uid, workspace)``, ``await before_clock(env)``
(after the CLI/warmup/network checks; failure stops the run before the clock),
``secret_values()`` (scanned for and redacted like the agent's key), ``end_requested() ->
str | None`` (synchronous and non-blocking, asked every session poll; a non-empty
string ends the session with ``ended_by = "companion"``; an exception is recorded once in
``phases.jsonl`` and ``run.json`` ``companion_end_errors`` and counts as None). ``stop``
receives ``ended_by=`` (the session's ``ended_by``: ``finish``, ``cli_exit``, ``deadline``,
``companion``; None when the session failed or never ran) when its signature has a parameter
named ``ended_by``; otherwise it is called without arguments. On every path the agent's
processes are ended with ``kill_all`` (result recorded in ``run.json``
``agent_processes_before_companion_stop``) before any companion ``stop`` is called. A task may
define ``load_materials(kube, pod, mounts, log)`` instead of :func:`materials.load`, and
``has_submission = False`` (no submission; see :mod:`session`).

Warm-up retries: with ``task.warmup_retries`` > 0 a failed warm-up (non-zero
exit, time limit, or the command could not be run) deletes the agent Pod and its PVCs by UID,
excludes its node for this Pod, creates the Pod again under the same name (spec check, loader,
materials) and repeats the bundle/CLI checks and the warm-up, at most that many times, all
before the clock. ``agent_created`` is therefore called once per Pod attempt (also for the
start retries of :meth:`AgentPodEnvironment.start`), the last call naming the final Pod;
``before_clock`` and ``on_clock_start`` are called once, with the final Pod. The proxy and the
companions are not rebuilt. Evidence: ``run.json`` ``warmup_attempts`` (every attempt:
``attempt``, ``outcome`` ``failed``/``passed``, ``pod_uid``, ``node``, ``seconds``; failed ones
also ``gpu_uuids``, ``reason``, ``output_tail``, ``deleted_confirmed``, ``pvc_uids``,
``excluded_node``), ``warmup.attempt-<n>.log``/``.json`` (each failed attempt followed by a
rebuild; the last attempt keeps ``warmup.log``), ``uids.json`` ``agent_pod_earlier``
and every earlier Pod/PVC UID in ``cleanup.json`` ``confirmed_gone_by_uid``.

Diagnostic CLI kill: ``diagnostic_kill_cli_at`` is passed to the session (see
:mod:`session`); ``run.json`` records it and ``session.diagnostic_cli_kill``.

No early end: ``finish_lead`` (default ``'auto'``) is resolved by
:func:`resolve_finish_lead`: ``None`` (no restriction) for every agent; a
number given explicitly turns the rule on for that run (still ``None`` without submission).
The rule in force is in :mod:`session` ("How a session ends"). The task's instruction is
built with it (``task.instruction(seconds, remind_lead, finish_lead=...)``); a task object whose
``instruction`` cannot take ``finish_lead`` runs without the restriction (recorded as
``finish_lead_note`` in ``run.json``). ``run.json`` ``finish_lead`` and, under ``session``,
``finish_lead``, ``finish_refused_early``, ``early_exit_resumes``, ``early_exit``,
``early_exit_reason``, ``early_exit_resumes_counted``, ``provider_error_exits``,
``provider_error_resumes``, ``provider_error_wait_seconds``, ``provider_error_cli_retry_seconds``,
``provider_error_lost_seconds``, ``exit_classes``, ``infra_failure``, ``agent_pod_end``
(the cluster's record of a terminated agent Pod; then the process listing after the session and the
``kill_all`` before companions stop are skipped, as there is no container left to run them in).

Lifetime bounds. If the controller dies, the agent keeps running in its Pod.
Two bounds hold without it:

* **Proxy cutoff** (the precise bound on model access): when the session clock starts, the
  controller tells the proxy (``kubectl exec`` into the proxy container, :func:`proxy_pod.set_cutoff`)
  to refuse every CONNECT and close its tunnels from ``deadline + cutoff_grace_sec`` (default
  300 s). Before that, a default cutoff applies from the proxy's start:
  ``pre-clock allowance + budget + cutoff_grace_sec`` (:func:`lifetime_limits`). The cutoff can be
  moved once and never later than the default. A run whose pre-clock phase used up its
  allowance stops before the clock (``pre_clock_allowance_exceeded``) rather than start a
  session the proxy would cut short. ``run.json`` ``proxy_cutoff`` (requested, when, the proxy's
  acknowledgement, confirmed) and ``lifetime``; ``phases.jsonl`` ``proxy_cutoff``.
* **Pod deadlines** (the backstop): ``activeDeadlineSeconds`` of the agent Pod and of every
  companion Pod built from :class:`RunContext` ``active_deadline_seconds`` is
  ``pre-clock allowance + budget + POST_SESSION_MARGIN_SEC``; the proxy Pod's is that plus
  ``PROXY_EXTRA_SEC``. Pre-clock allowance: per agent-Pod attempt (1 + ``warmup_retries``)
  ``start_timeout_sec + PRE_CLOCK_CHECKS_SEC + warmup_timeout_sec``, plus per companion its
  ``pre_clock_seconds(start_timeout_sec)`` (default ``2 * start_timeout_sec + 1200``).
* **Queue waiting**: time a Pod waits in the Kueue queue for quota is not charged to its
  start wait; it has its own per-logical-Pod allowance (``kube.queue_allowance_sec``: the scheduling
  policy's 86400 s unless the run passes ``queue_allowance_sec`` or sets
  ``$CAESRBENCH_AGENTPOD_QUEUE_SECONDS``). Pods that are already running while later Pods of the run
  may queue (the proxy and the companions) get ``queue_allowance_sec * (1 + companions)`` more on
  their deadline and on the proxy's default cutoff (``lifetime['queue_extension_sec']``); the agent
  Pod's own deadline counts from its start on the node and is unchanged. ``run.json``
  ``agent_queue``; ``phases.jsonl`` ``queue_wait_start``, ``queue_wait`` (every 5 min while
  queued), ``queue_admitted``, ``queue_allowance_exhausted``.
* **Load-slot waiting**: the host's wait for a host-wide load slot (:mod:`load_slots`)
  has its own allowance (``load_slots.slot_wait_allowance_sec``: 7200 s unless
  ``$CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC``), outside the start wait: the loader's pre-load wait is
  ``start_timeout_sec + 1800`` + the allowance and its loading time ``start_timeout_sec + 1800`` from
  the moment the slot is held (``/m/.loading``). Every Pod deadline and the proxy's default cutoff
  get ``allowance * (1 + warmup_retries + companion loads)`` more
  (``lifetime['load_slot_extension_sec']``). The session clock is not touched. Running out:
  ``reason`` ``load_slot_allowance_exhausted`` (``run.json`` ``load_slot_allowance_exhausted``),
  ``phases.jsonl`` ``load_step`` kinds ``load_slot_acquired`` / ``load_slot_allowance_exhausted``.
* **Admission permit**: before each create call of the agent Pod (inside
  ``agent_pod_start``, long before the session clock) the host waits for an admission permit
  (``load_slots.admission_permit``) so that a Pod holds cluster resources only when its load can start
  soon. That wait is charged to the same load-slot allowance (permit wait + slot wait of one load <=
  one allowance), so every extension above still covers it. ``run.json`` ``agent_admission_permits``
  and ``agent_admission_wait_s``; ``phases.jsonl`` ``admission_permit_acquired`` /
  ``admission_permit_released`` / ``admission_permit_yield`` (role ``agent``).

Everything lands in ``run_dir``: ``run.json`` (overview), ``timings.json``,
``phases.jsonl``, ``uids.json``, ``agent_pod.json``, ``proxy_pod.json``,
``materials.json``, ``load.json``, ``warmup.log``, ``network_probe.json``,
``instruction.md``, ``processes_after.txt``, ``proxy_access.log``,
``env_events.json``, ``cleanup.json`` and the session files (``events.jsonl``,
``result.json``, ``submissions/``, ``agent_logs/``, ``summary.json``).
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import math
import shlex
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod import load_slots
from caesrbench.agentpod import material_cache
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec
from caesrbench.agentpod import proxy_pod as pp
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.environment import AgentPodEnvironment
from caesrbench.agentpod.evaluate_common import (PodStartFailed, earlier_attempts_gone, firewall_evidence,
                                                 pod_start_failed, raw_attempts_gone, ready_attempt,
                                                 raw_queue_planner, rebuild_after_warmup_failure, retry_rejected_raw_pod,
                                                 start_failed_error, start_failure_message, warmup_failure_record)
from caesrbench.agentpod.backend import (backend_evidence, cluster_service_address, get_backend, probe_script,
                                        scheduler_present)
from caesrbench.agentpod.backend_common import (
    PodBackend, QueueWatch, call_queue_aware, queue_allowance_sec as _queue_allowance)
from caesrbench.agentpod.session import PROVIDER_ERROR_BACKOFF, PROVIDER_ERROR_RESUMES, run_session
from caesrbench.agentpod import trace as trace_mod
from caesrbench.agentpod.trace import scan_and_redact

RUN_LABEL = 'caesrbench-agentpod-run'

# Lifetime bounds (see the module text).
POST_SESSION_MARGIN_SEC = 1200    # after the deadline: kill, trace pull, companions, teardown (measured <= 4 min)
PRE_CLOCK_CHECKS_SEC = 900        # bundle verify (600) + CLI --version (120) + network probe (120) + uploads
PROXY_EXTRA_SEC = 300             # the proxy Pod outlives the agent Pod by this much
DEFAULT_CUTOFF_GRACE_SEC = 300    # proxy cutoff = session deadline + this
COMPANION_DEFAULT_PRE_CLOCK = 1200   # + 2 * start_timeout_sec, for a companion without pre_clock_seconds
PRE_CLOCK_GUARD_SEC = 60          # session set-up between the guard and the clock start
INSTRUCTION_PATH = '/work/.caesrbench/instruction.md'

# Runs in the agent container as uid 1000: what can it reach?
NETWORK_PROBE = r'''
import json, socket, sys
proxy_ip, proxy_port = sys.argv[1], int(sys.argv[2])
def tcp(host, port):
    try:
        socket.create_connection((host, port), 5).close(); return 'connected'
    except OSError as e:
        return type(e).__name__ + ': ' + str(e)[:80]
def via_proxy(host):
    try:
        s = socket.create_connection((proxy_ip, proxy_port), 5)
        s.sendall(('CONNECT %s:443 HTTP/1.1\r\nHost: %s:443\r\n\r\n' % (host, host)).encode())
        line = s.recv(200).split(b'\r\n')[0].decode(errors='replace'); s.close(); return line
    except OSError as e:
        return type(e).__name__ + ': ' + str(e)[:80]
def dns(host):
    try:
        return 'resolved ' + socket.getaddrinfo(host, 443)[0][4][0]
    except OSError as e:
        return type(e).__name__ + ': ' + str(e)[:80]
r = {'proxy %s:%d' % (proxy_ip, proxy_port): tcp(proxy_ip, proxy_port),
     'proxy %s:22' % proxy_ip: tcp(proxy_ip, 22),
     'direct 1.1.1.1:443': tcp('1.1.1.1', 443),
     'direct 8.8.8.8:53/tcp': tcp('8.8.8.8', 53),
     'direct kubernetes @SVC@:443': tcp('@SVC@', 443),
     'direct metadata 169.254.169.254:80': tcp('169.254.169.254', 80),
     'dns example.com': dns('example.com'),
     'via proxy CONNECT example.com:443': via_proxy('example.com')}
for label, host, port in (json.loads(sys.argv[3]) if len(sys.argv) > 3 else []):
    r[label] = tcp(host, int(port))
print(json.dumps(r, sort_keys=True))
'''.replace('@SVC@', cluster_service_address())

# Lists uid-1000 processes except PID 1's idle sleep, this shell and its children.
# Run with a direct ``kubectl exec`` (not a detached exec) so nothing else of ours is alive.
PROCESSES = r'''
for d in /proc/[0-9]*; do
  p=${d#/proc/}; [ "$p" = 1 ] && continue; [ "$p" = "$$" ] && continue
  st=$(cat "$d/stat" 2>/dev/null) || continue; st=${st##*) }; set -- $st
  [ "$2" = "$$" ] && continue
  [ "$1" = Z ] && continue
  u=; while read -r k v r; do [ "$k" = Uid: ] && { u=$v; break; }; done < "$d/status"
  [ "$u" = 1000 ] || continue
  c=$(tr '\0\n' '  ' < "$d/cmdline" 2>/dev/null | head -c 160)
  [ "$2" = 1 ] && [ "$c" = "sleep 3600 " ] && continue
  echo "$p state=$1 ppid=$2 $c"
done
echo END
'''


@dataclass
class AgentSpec:
    """What to run as the agent. ``argv`` may contain ``{instruction}`` (the in-Pod
    instruction path). ``env`` travels via exec stdin; the values of ``secret_env``
    (all of ``env`` when ``None``) are redacted and scanned for in the evidence.

    Real CLIs: ``configure(spec, proxy_url, container_env)`` fills ``argv``/``env``/
    ``resume``/``secret_env`` once the proxy address is known; ``bundle_manifest``
    (the bundle's ``bundle.json``) is verified file by file inside the loaded Pod;
    ``version_argv`` runs as uid 1000 before the clock (failure stops the run);
    ``after_session(spec, run_dir) -> dict`` (e.g. trajectory conversion) runs once
    the session is over; ``info`` is recorded in ``run.json``."""
    name: str
    argv: list
    bundle_dir: Path | None = None
    env: dict = field(default_factory=dict, repr=False)
    allowed_hosts: list = field(default_factory=lambda: ['api.anthropic.com'])
    resume: object = None
    secret_env: tuple | None = None
    configure: object = None
    bundle_manifest: Path | None = None
    version_argv: list | None = None
    resume_min_remaining: float = 0.0
    after_session: object = None
    info: dict = field(default_factory=dict)

    def secret_values(self) -> list:
        names = list(self.env) if self.secret_env is None else list(self.secret_env)
        return [self.env[n] for n in names if self.env.get(n)]


# Runs in the agent container: sha256 of every bundle file listed by the host's bundle.json.
BUNDLE_CHECK = r'''
import hashlib, json, os, sys
root, want = sys.argv[1], json.loads(sys.stdin.read())
bad = []
for rel, meta in sorted(want.items()):
    p = os.path.join(root, rel)
    try:
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            for b in iter(lambda: f.read(1 << 20), b''):
                h.update(b)
        if h.hexdigest() != meta['sha256']:
            bad.append(rel + ': sha256 mismatch')
        elif meta.get('mode') == '0o755' and not os.access(p, os.X_OK):
            bad.append(rel + ': not executable')
    except OSError as e:
        bad.append(rel + ': ' + type(e).__name__)
print(json.dumps({'checked': len(want), 'bad': bad}))
'''


def bundle_mib(bundle_dir) -> int:
    files = [p for p in Path(bundle_dir).rglob('*') if p.is_file() and not p.is_symlink()]
    return math.ceil(sum(p.stat().st_size for p in files) / 2**20)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


async def verify_bundle(env, agent: AgentSpec) -> dict:
    """sha256 of every file of ``bundle.json`` at ``/opt/caesrbench/cli/<name>`` (in the Pod)."""
    manifest = json.loads(Path(agent.bundle_manifest).read_text())
    await env.put_file_bytes('/work/.wb-probe/bundle_check.py', BUNDLE_CHECK.encode())
    await env.put_file_bytes('/work/.wb-probe/bundle_files.json', json.dumps(manifest['files']).encode())
    r = await env.exec(f'python3 -I /work/.wb-probe/bundle_check.py {mat.CLI_ROOT}/{agent.name} '
                       '</work/.wb-probe/bundle_files.json; rc=$?; rm -rf /work/.wb-probe; exit $rc',
                       timeout_sec=600)
    try:
        out = json.loads((r.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {'checked': 0, 'bad': ['check failed: ' + ((r.stdout or '') + (r.stderr or ''))[-300:]]}
    out['ok'] = r.return_code == 0 and not out['bad'] and out['checked'] == len(manifest['files'])
    out['bundle_json_sha256'] = _file_sha256(agent.bundle_manifest)
    return out


def _utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class _Phases:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.t0 = time.monotonic()
        self.timings: dict = {}

    def log(self, event: str, **fields):
        rec = {'utc': _utc(), 't': round(time.monotonic() - self.t0, 3), 'event': event, **fields}
        with (self.run_dir / 'phases.jsonl').open('a') as f:
            f.write(json.dumps(rec, sort_keys=True, default=str) + '\n')

    def phase(self, name: str):
        phases = self

        class _P:
            def __enter__(self):
                self.t = time.monotonic()
                phases.log('phase_start', phase=name)
                return self

            def __exit__(self, et, ev, tb):
                secs = round(time.monotonic() - self.t, 3)
                phases.timings[name] = secs
                phases.log('phase_end', phase=name, seconds=secs, ok=et is None,
                           error=None if et is None else f'{et.__name__}: {ev}'[:500])
                return False
        return _P()


@dataclass
class RunContext:
    """What a companion gets from the runner."""
    run_id: str
    order_id: str
    run_dir: Path
    kube: PodBackend
    seconds: float
    start_timeout_sec: float
    active_deadline_seconds: int
    uids: dict
    log: object
    phase: object
    label_key: str = RUN_LABEL
    pod_times: object = None
    queue_allowance_sec: float | None = None   # per-logical-Pod queue allowance (None: policy)
    queue_group: object = None                 # borrow.QueueGroup of the run


FAKE_AGENT = 'fake'


def resolve_finish_lead(finish_lead, *, agent_name: str, remind_lead: float, has_submission: bool):
    """``'auto'``: None for every agent (the agent may end the session at any time; a rule "not before
    the last N minutes" made agents wait instead of work).
    A number turns the rule on for that run; None without submission."""
    if not has_submission:
        return None
    if finish_lead == 'auto':
        return None
    return None if finish_lead is None else float(finish_lead)


def _instruction_takes_finish_lead(fn) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return 'finish_lead' in params or any(p.kind == p.VAR_KEYWORD for p in params.values())


def lifetime_limits(task, seconds: float, start_timeout_sec: float, companions=(),
                    cutoff_grace_sec: float = DEFAULT_CUTOFF_GRACE_SEC, queue_allowance_sec: float | None = None,
                    load_slot_wait_sec: float | None = None) -> dict:
    """Pre-clock allowance, Pod deadlines and the proxy's default cutoff, with the queue
    extension of the Pods that run while later Pods of the run may wait for quota and the
    load-slot extension (every agent-Pod attempt and every companion load may wait one
    load-slot allowance; a companion declares more with ``load_slot_waits``)."""
    warmup = float(getattr(task, 'warmup_timeout_sec', 1200) or 0)
    retries = int(getattr(task, 'warmup_retries', 0) or 0)
    per_attempt = float(start_timeout_sec) + PRE_CLOCK_CHECKS_SEC + warmup
    comp = {}
    for c in companions:
        fn = getattr(c, 'pre_clock_seconds', None)
        comp[getattr(c, 'name', type(c).__name__)] = float(
            fn(start_timeout_sec) if callable(fn) else 2 * float(start_timeout_sec) + COMPANION_DEFAULT_PRE_CLOCK)
    pre_clock = (1 + retries) * per_attempt + sum(comp.values())
    agent = int(math.ceil(pre_clock + float(seconds) + POST_SESSION_MARGIN_SEC))
    queue = _queue_allowance(queue_allowance_sec)
    extra = int(math.ceil(queue * (1 + len(comp))))   # the agent Pod and every companion may queue once
    if not scheduler_present():                       # Docker: there is no queue to wait in
        extra = 0
    slot = load_slots.slot_wait_allowance_sec(load_slot_wait_sec)
    waits = 1 + retries + sum(max(0, int(getattr(c, 'load_slot_waits', 1) or 0)) for c in companions)
    load_ext = int(math.ceil(slot * waits))
    agent += load_ext
    return {'pre_clock_allowance_sec': round(pre_clock, 3), 'agent_attempt_allowance_sec': per_attempt,
            'warmup_retries': retries, 'companion_pre_clock_sec': comp,
            'post_session_margin_sec': POST_SESSION_MARGIN_SEC, 'cutoff_grace_sec': float(cutoff_grace_sec),
            'queue_allowance_sec': queue, 'queue_extension_sec': extra,
            'load_slot_wait_allowance_sec': slot, 'load_slot_waits': waits, 'load_slot_extension_sec': load_ext,
            'agent_pod_deadline_sec': agent, 'companion_pod_deadline_sec': agent + extra,
            'proxy_pod_deadline_sec': agent + extra + PROXY_EXTRA_SEC,
            'proxy_default_cutoff_sec': int(math.ceil(pre_clock + float(seconds) + float(cutoff_grace_sec)))
            + extra + load_ext}


async def _set_proxy_cutoff(kube, name, uid, cutoff_epoch: float, rec: dict, log, attempts: int = 3) -> dict:
    """Move the proxy's cutoff to ``cutoff_epoch`` (host clock); record the acknowledgement."""
    for n in range(1, attempts + 1):
        try:
            ack = await asyncio.to_thread(pp.set_cutoff, name, uid, cutoff_epoch - time.time(), kube)
        except Exception as exc:  # noqa: BLE001 - retried, then recorded
            ack = {'error': f'{type(exc).__name__}: {exc}'[:300]}
        rec.setdefault('attempts', []).append({'n': n, 'utc': _utc(), **ack})
        if ack.get('event') == 'cutoff_set' or (ack.get('already_requested') and ack.get('cutoff_epoch')):
            # proxy clock -> host clock (both NTP; the exec round trip bounds the error)
            host = ack['cutoff_epoch'] - ack['proxy_epoch'] + ack['host_epoch_answered']
            rec.update(confirmed=True,
                       set_at_utc=ack.get('time'), applied_epoch_proxy=ack['cutoff_epoch'],
                       applied_epoch_host_estimate=round(host, 3),
                       applied_minus_requested_s=round(host - cutoff_epoch, 3),
                       clamped_to_default=bool(ack.get('clamped_to_default')), ack=ack)
            log('proxy_cutoff', confirmed=rec['confirmed'], requested_epoch=round(cutoff_epoch, 3),
                applied_epoch_host_estimate=rec['applied_epoch_host_estimate'],
                clamped_to_default=rec['clamped_to_default'], attempt=n)
            return rec
        if ack.get('event') == 'cutoff_request_refused':
            break
        await asyncio.sleep(5)
    rec['confirmed'] = False
    log('proxy_cutoff', confirmed=False, requested_epoch=round(cutoff_epoch, 3),
        last=rec.get('attempts', [{}])[-1])
    return rec


def _queue_plan(overview: dict, env) -> None:
    """``agent_queue_plan`` (attempts, borrow decisions) and ``agent_final_queue``."""
    plan = getattr(env, 'queue_planner', None)
    if plan is None or not hasattr(plan, 'summary'):
        return
    overview['agent_queue_plan'] = plan.summary()
    overview['agent_final_queue'] = plan.final_queue
    overview['agent_final_priority_class'] = overview['agent_queue_plan']['final_priority_class']


def _admission_record(overview: dict, env) -> None:
    """``admission_gate`` (whether the admission gate was on for the agent Pod: True/False) and,
    when it was used, ``agent_admission_permits`` (one record per permit: wait, its queue- and
    load-slot-attributed parts, queue place, hold) and ``agent_admission_wait_s``."""
    from caesrbench.agentpod import load_slots as _ls
    overview['admission_gate'] = bool(getattr(env, 'load_gate', False)) and _ls.admission_gate_enabled()
    permits = getattr(env, 'admission_permits', None)
    if not isinstance(permits, list) or not permits:
        return
    overview['agent_admission_permits'] = [dict(p) for p in permits]
    fn = getattr(env, 'admission_wait_s', None)
    if callable(fn):
        overview['agent_admission_wait_s'] = round(fn(), 3)
    overview['agent_admission_queue_s'] = round(float(getattr(env, '_admission_queue_s', 0.0)), 3)


def _write(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _pod_times(pod: dict) -> dict:
    st = pod.get('status') or {}
    out = {'created': pod['metadata'].get('creationTimestamp'), 'node': pod['spec'].get('nodeName'),
           'conditions': {c['type']: c.get('lastTransitionTime') for c in st.get('conditions') or []}}
    for cs in (st.get('initContainerStatuses') or []) + (st.get('containerStatuses') or []):
        s = cs.get('state') or {}
        term, run = s.get('terminated') or {}, s.get('running') or {}
        out[cs['name']] = {'started': term.get('startedAt') or run.get('startedAt'),
                           'finished': term.get('finishedAt'), 'exit': term.get('exitCode')}
    return out


async def run_development(task, agent: AgentSpec, *, seconds: float, run_dir, order_id: str = 's1d',
                          remind_lead: float = 600, kube: PodBackend | None = None,
                          start_timeout_sec: float = 1800, poll_interval: float = 2.0,
                          trace_interval: float = 30.0, companions=(), finish_lead='auto',
                          early_exit_resumes: int = 3, diagnostic_kill_cli_at: float | None = None,
                          cutoff_grace_sec: float = DEFAULT_CUTOFF_GRACE_SEC,
                          provider_error_backoff=PROVIDER_ERROR_BACKOFF,
                          provider_error_resumes: int = PROVIDER_ERROR_RESUMES,
                          queue_allowance_sec: float | None = None) -> dict:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    if any((run_dir / n).exists() for n in ('run.json', 'phases.jsonl', 'events.jsonl')):
        raise FileExistsError(f'{run_dir} already holds a run')
    run_id = f'{order_id}-{uuid.uuid4().hex[:6]}'
    ph = _Phases(run_dir)
    kube = kube or get_backend()
    uids: dict = {}
    # Every Pod this run creates (proxy, agent) is recorded here before its create request.
    intents = sweep_mod.Intents(run_dir / sweep_mod.INTENT_FILE)
    has_submission = bool(getattr(task, 'has_submission', True))
    finish_lead = resolve_finish_lead(finish_lead, agent_name=agent.name, remind_lead=remind_lead,
                                      has_submission=has_submission)
    finish_lead_note = None
    if finish_lead is not None and not _instruction_takes_finish_lead(task.instruction):
        finish_lead, finish_lead_note = None, 'task.instruction cannot take finish_lead: restriction off'
    overview: dict = {'run_id': run_id, 'task': task.task_id, 'agent': agent.name, 'seconds': seconds,
                      'remind_lead': remind_lead, 'start_utc': _utc(), 'ok': False,
                      'has_submission': has_submission, 'finish_lead': finish_lead}
    if not scheduler_present(kube):          # Docker: backend and start-up GPU model check (warns only)
        overview['backend'] = backend_evidence(kube)
        # the backend's per-Pod GPU checks (agent, companions), filled as Pods are created: the same dict
        overview['backend']['pod_gpu_checks'] = getattr(kube, 'gpu_checks', {})
    if diagnostic_kill_cli_at is not None:
        overview['diagnostic_kill_cli_at'] = float(diagnostic_kill_cli_at)
    if finish_lead_note:
        overview['finish_lead_note'] = finish_lead_note
    env = None
    agent_ready = False
    proxy_name = proxy_uid = None
    companions = list(companions)
    started: list = []
    warmup_retries = int(getattr(task, 'warmup_retries', 0) or 0)
    limits = lifetime_limits(task, seconds, start_timeout_sec, companions, cutoff_grace_sec, queue_allowance_sec)
    overview['lifetime'] = limits
    active_deadline = limits['agent_pod_deadline_sec']
    cutoff_rec: dict = {'grace_s': float(cutoff_grace_sec),
                        'default_after_proxy_start_s': limits['proxy_default_cutoff_sec'], 'confirmed': False}
    overview['proxy_cutoff'] = cutoff_rec
    cutoff_task = None
    # roles of this run follow one queue decision, marked as a development run (with
    # CAESRBENCH_BORROW_DEV=0 its GPU Pods never use a borrow queue)
    queue_group = None
    if scheduler_present(kube):
        from caesrbench.agentpod.borrow import QueueGroup
        queue_group = QueueGroup(development=True)
    ctx = RunContext(run_id=run_id, order_id=order_id, run_dir=run_dir.resolve(), kube=kube, seconds=seconds,
                     start_timeout_sec=start_timeout_sec, active_deadline_seconds=limits['companion_pod_deadline_sec'],
                     uids=uids, log=ph.log, phase=ph.phase, pod_times=_pod_times,
                     queue_allowance_sec=limits['queue_allowance_sec'], queue_group=queue_group)
    ph.log('run_start', run_id=run_id, task=task.task_id, agent=agent.name, seconds=seconds,
           companions=[c.name for c in companions])
    try:
        # ---------------------------------------------------------------- host side
        with ph.phase('prepare_host'):
            mounts = task.prepare(run_dir / 'host')
            mounts.append(mat.tools_mount())
            materials_size = task.materials_size()
            if agent.bundle_dir:
                mounts.append(mat.cli_mount(agent.name, agent.bundle_dir))
                mib = int(materials_size[:-2]) * (1024 if materials_size.endswith('Gi') else 1)
                assert materials_size[-2:] in ('Mi', 'Gi'), materials_size
                materials_size = f'{mib + bundle_mib(agent.bundle_dir) + 64}Mi'
            _write(run_dir / 'materials.json', mat.inventory(mounts))
            instruction = (task.instruction(seconds, remind_lead, finish_lead=finish_lead)
                           if finish_lead is not None else task.instruction(seconds, remind_lead))
            (run_dir / 'instruction.md').write_text(instruction)

        if getattr(task, 'load_materials', None) is None and material_cache.mode() is not None:
            # archives are built before any Pod of this run exists (before the proxy Pod and its
            # deadline, the admission permit, the load slot, the loader's clocks and the session clock)
            with ph.phase('material_cache'):
                await asyncio.to_thread(material_cache.prepare, mounts,
                                        log=lambda r: ph.log('material_cache', **r))

        # ---------------------------------------------------------------- proxy
        with ph.phase('proxy_start'):
            proxy_spec = pp.build_proxy_pod(run_id, agent.allowed_hosts,
                                            active_deadline_seconds=limits['proxy_pod_deadline_sec'],
                                            default_cutoff_seconds=limits['proxy_default_cutoff_sec'])
            proxy_spec['metadata']['labels'].update({pp.LABEL_KEY: order_id, RUN_LABEL: run_id})
            _write(run_dir / 'proxy_pod.json', proxy_spec)
            proxy_name = proxy_spec['metadata']['name']
            # A kubelet admission rejection (OutOfcpu etc., no container ran) deletes the proxy Pod by
            # UID and creates it again with that node excluded. Before the proxy process starts,
            # so before its default cutoff and long before the session clock.
            proxy_attempts = overview['proxy_start_attempts'] = []
            proxy_plan = raw_queue_planner(kube, log=lambda kind, **f: ph.log(kind, role='proxy', **f),
                                           group=queue_group)
            while True:
                t0 = time.monotonic()
                try:
                    proxy_uid = uids['proxy_pod'] = await sweep_mod.create(
                        lambda m: pp.create_proxy_pod(m, kube), proxy_spec, intents, role='proxy')
                except BaseException:   # the create may have succeeded: a Pod with our run label is ours
                    proxy_uid = await asyncio.to_thread(_recover_created, kube, proxy_spec)
                    if proxy_uid:
                        uids['proxy_pod'] = proxy_uid
                    raise
                ph.log('proxy_created', name=proxy_name, uid=proxy_uid, attempt=len(proxy_attempts) + 1)
                if proxy_plan is not None:
                    proxy_plan.created(proxy_spec['metadata']['labels'].get('kueue.x-k8s.io/queue-name'),
                                       proxy_uid)
                try:
                    proxy_queue = QueueWatch(kube, proxy_name, proxy_uid, allowance_sec=limits['queue_allowance_sec'],
                                             used_sec=sum((a.get('queue') or {}).get('queued_s') or 0
                                                          for a in proxy_attempts) if proxy_plan else 0.0,
                                             log=lambda kind, **f: ph.log(kind, role='proxy', **f),
                                             planner=proxy_plan)
                    proxy_ip = await asyncio.to_thread(call_queue_aware, pp.wait_running, proxy_name, proxy_uid,
                                                       kube, start_timeout_sec,
                                                       queue_watch=proxy_queue)   # gate watch, real Kube
                except Exception as exc:   # _teardown deletes and confirms it by UID
                    if proxy_plan is not None:
                        overview['proxy_queue'] = proxy_plan.summary()
                    failure = await asyncio.to_thread(_start_failed, kube, proxy_name, proxy_uid, exc)
                    if await retry_rejected_raw_pod(kube, name=proxy_name, uid=proxy_uid, spec=proxy_spec,
                                                    check=pp.check_proxy_pod, attempts=proxy_attempts,
                                                    started=t0, exc=exc, log=ph.log):
                        if proxy_plan is not None:
                            proxy_attempts[-1]['queue'] = proxy_queue.record()
                        uids.setdefault('proxy_pod_earlier', []).append(proxy_uid)
                        _write(run_dir / f'proxy_pod.attempt-{len(proxy_attempts) + 1}.json', proxy_spec)
                        continue
                    raise failure from exc
                ready_attempt(proxy_attempts, proxy_uid, None, t0)['queue'] = proxy_queue.record()
                if proxy_plan is not None:
                    overview['proxy_queue'] = proxy_plan.summary()
                break
            proxy_release = time.time()   # the proxy process starts after this: its default is later
            digest = await asyncio.to_thread(pp.start_proxy, proxy_name, proxy_uid, pp.DEFAULT_PORT, kube)
            cutoff_rec['default_epoch_host_lower_bound'] = round(
                proxy_release + limits['proxy_default_cutoff_sec'], 3)
            ph.log('proxy_ready', ip=proxy_ip, source_sha256=digest,
                   default_cutoff_after_s=limits['proxy_default_cutoff_sec'])
        proxy_url = f'http://{proxy_ip}:{pp.DEFAULT_PORT}'

        # ---------------------------------------------------------------- companions
        extra_egress: list = []
        for c in companions:
            started.append(c)
            with ph.phase(f'companion_start_{c.name}'):
                addrs = [(str(ip), int(port)) for ip, port in await c.start(ctx)]
            ph.log('companion_started', companion=c.name, addresses=addrs)
            extra_egress += addrs
            mounts.extend(getattr(c, 'mounts', None) or [])
        if companions:
            _write(run_dir / 'materials.json', mat.inventory(mounts))
        if agent.configure is not None:
            agent.configure(agent, proxy_url, task.container_env())
        overview['agent_info'] = {**agent.info, 'allowed_hosts': list(agent.allowed_hosts),
                                  'secret_env_names': (None if agent.secret_env is None
                                                       else list(agent.secret_env))}

        # ---------------------------------------------------------------- agent Pod
        pod_name = f'{podspec.NAME_PREFIX}{run_id}-agent'
        no_proxy = ','.join(['localhost', '127.0.0.1', *dict.fromkeys(ip for ip, _ in extra_egress)])
        cenv = {**task.container_env(), 'HTTPS_PROXY': proxy_url, 'https_proxy': proxy_url,
                'HTTP_PROXY': proxy_url, 'http_proxy': proxy_url,
                'NO_PROXY': no_proxy, 'no_proxy': no_proxy}
        spec = podspec.build_agent_pod(
            name=pod_name, order_id=order_id, egress=[(proxy_ip, pp.DEFAULT_PORT), *extra_egress], env=cenv,
            labels={RUN_LABEL: run_id},
            materials=mat.pod_materials(mounts, materials_size),
            active_deadline_seconds=active_deadline,
            load_timeout_sec=int(start_timeout_sec + 1800),
            load_slot_wait_sec=int(math.ceil(limits['load_slot_wait_allowance_sec'])),
            **task.pod_kwargs())
        errors = podspec.check_agent_pod(spec)
        _write(run_dir / 'agent_pod.json', spec)
        overview['agent_info']['image'] = next(c['image'] for c in spec['spec']['containers']
                                               if c['name'] == podspec.MAIN_CONTAINER)
        overview['firewall'] = firewall_evidence(spec)
        if errors:
            raise RuntimeError('agent Pod spec refused: ' + '; '.join(errors))
        env = AgentPodEnvironment(order_id=order_id, pod_spec=spec, kube=kube,
                                  ready_timeout_sec=900, poll_interval_sec=poll_interval)
        env.intents = intents
        env.queue_allowance_sec = limits['queue_allowance_sec']
        env.queue_group = queue_group
        env.queue_log = lambda kind, **f: ph.log(kind, role='agent', **f)
        # the agent Pod loads under a host load slot: admission permit before each create
        # (before the session clock, inside the agent_pod_start phase; charged to the load-slot allowance)
        env.load_gate = True
        env.load_gate_allowance_sec = limits['load_slot_wait_allowance_sec']

        async def before_ready(e):
            uids['agent_pod'] = e.pod_uid
            ph.log('agent_created', name=e.pod_name, uid=e.pod_uid)
            ph.timings['agent_create_to_loader_running'] = None
            t = time.monotonic()
            await asyncio.to_thread(call_queue_aware, mat.wait_loader_running, kube, e.pod_name, e.pod_uid,
                                    start_timeout_sec, queue_watch=getattr(e, 'queue_watch', None))
            ph.timings['agent_create_to_loader_running'] = round(time.monotonic() - t, 3)
            if getattr(e, 'queue_watch', None) is not None:
                ph.timings['agent_queue_seconds'] = round(e.queue_watch.queued_s, 3)
            await asyncio.to_thread(e.record_pvcs)
            uids['agent_pvcs'] = dict(e.pvc_uids)
            ph.log('loader_running', pvcs=e.pvc_uids)
            for c in companions:
                if hasattr(c, 'agent_created'):
                    await c.agent_created(e.pod_name, e.pod_uid, f'{e.pod_name}-{podspec.WORK_VOLUME}')
            loader = getattr(task, 'load_materials', None)
            with ph.phase('load_materials'):
                if loader is not None:
                    steps = await asyncio.to_thread(loader, kube, e.pod_name, mounts,
                                                    lambda r: ph.log('load_step', **r))
                else:
                    steps = await asyncio.to_thread(mat.load, kube, e.pod_name, mounts,
                                                    log=lambda r: ph.log('load_step', **r),
                                                    slot_timeout_sec=limits['load_slot_wait_allowance_sec'])
            _write(run_dir / 'load.json', steps)
        env.before_ready = before_ready
        with ph.phase('agent_pod_start'):
            try:
                await env.start()
            except Exception as exc:   # env.start deleted it; _teardown confirms by UID
                overview['agent_queue'] = getattr(env, 'queue_record', lambda: None)()
                _queue_plan(overview, env)
                _admission_record(overview, env)
                raise start_failed_error(start_failure_message(env, exc), env, exc) from exc
        agent_ready = True
        overview['agent_queue'] = getattr(env, 'queue_record', lambda: None)()
        _queue_plan(overview, env)
        _admission_record(overview, env)

        async def after_ready():
            uids['agent_pod'] = env.pod_uid
            uids['agent_pvcs'] = dict(env.pvc_uids)
            earlier = [a.get('pod_uid') for a in getattr(env, 'start_attempts', None) or []
                       if a.get('pod_uid') and a.get('pod_uid') != env.pod_uid]
            if earlier:
                uids['agent_pod_earlier'] = earlier
            _write(run_dir / 'uids.json', uids)
            pod = await asyncio.to_thread(kube.get_pod, env.pod_name)
            overview['agent_pod_times'] = _pod_times(pod or {'metadata': {}, 'spec': {}})
            ph.log('agent_ready', pvcs=env.pvc_uids, node=overview['agent_pod_times'].get('node'))

        # ---------------------------------------------------------------- pre-session
        async def pod_checks():
            if agent.bundle_manifest is not None:
                with ph.phase('bundle_verify'):
                    check = await verify_bundle(env, agent)
                    overview['bundle_check'] = check
                    _write(run_dir / 'bundle_check.json', check)
                    if not check['ok']:
                        raise RuntimeError(f'CLI bundle verification failed: {check["bad"][:5]}')
            if agent.version_argv:
                with ph.phase('cli_version'):
                    names = set(agent.secret_env if agent.secret_env is not None else agent.env)
                    venv = {k: v for k, v in agent.env.items() if k not in names}
                    r = await env.exec('id -u; ' + ' '.join(shlex.quote(a) for a in agent.version_argv),
                                       cwd='/work', env=venv, timeout_sec=120)
                    lines = (r.stdout or '').strip().splitlines()
                    from caesrbench.agentpod.backend import expected_agent_uid
                    expected_uid = str(expected_agent_uid(kube))
                    single_uid = expected_uid == '0'
                    ver = {'rc': r.return_code, 'uid': lines[0] if lines else None,
                           'stdout': '\n'.join(lines[1:])[-500:], 'stderr': (r.stderr or '')[-1000:]}
                    if single_uid:
                        ver['single_uid'] = True
                    overview['agent_info']['cli_version_in_pod'] = ver
                    _write(run_dir / 'cli_version.json', ver)
                    if r.return_code != 0 or ver['uid'] != expected_uid:
                        raise RuntimeError(f'CLI --version failed in the Pod before the clock: rc={r.return_code} '
                                           f'uid={ver["uid"]} stderr={ver["stderr"][-300:]!r}')

        # Warm-up with rebuilds: a failed warm-up (non-zero exit, time limit, command not
        # runnable) with ``task.warmup_retries`` left deletes the agent Pod and its PVCs by UID,
        # excludes its node, creates the Pod again (materials and companions' agent_created
        # again) and repeats the checks and the warm-up. All before the clock.
        n_try = 0
        while True:
            n_try += 1
            await after_ready()
            await pod_checks()
            t_try, w_try = time.monotonic(), time.time()
            try:
                with ph.phase('warmup'):
                    overview['warmup'] = await task.warmup(env, run_dir)
                if warmup_retries:
                    overview.setdefault('warmup_attempts', []).append(
                        {'attempt': n_try, 'outcome': 'passed', 'pod_uid': env.pod_uid,
                         'node': overview['agent_pod_times'].get('node'),
                         'seconds': round(time.monotonic() - t_try, 3)})
                break
            except Exception as exc:  # noqa: BLE001 - re-raised unless a retry remains
                if not warmup_retries:
                    raise
                a = await warmup_failure_record(env, kube, attempt=n_try, exc=exc,
                                                seconds=time.monotonic() - t_try,
                                                output=_warmup_log_tail(run_dir, w_try))
                overview.setdefault('warmup_attempts', []).append(a)
                ph.log('warmup_attempt_failed', **{k: v for k, v in a.items() if k != 'output_tail'})
                if n_try > warmup_retries:
                    raise                       # the last attempt's files stay warmup.log/.json
                _keep_attempt_files(run_dir, n_try)
                agent_ready = False
                with ph.phase(f'warmup_rebuild_{n_try}'):
                    try:
                        await rebuild_after_warmup_failure(env, a)
                    except Exception as rexc:   # env.stop/env.start deleted it; _teardown confirms
                        raise start_failed_error(start_failure_message(env, rexc), env, rexc) from rexc
                agent_ready = True
        with ph.phase('network_probe'):
            # Docker: the cluster service target becomes the documentation address, the host-gateway
            # targets are added, and the backend's isolation probe runs too (same evidence fields)
            docker = not scheduler_present(kube)
            extra = await asyncio.to_thread(kube.neutral_probe_targets, env.pod_name) if docker else None
            await env.put_file_bytes('/work/.wb-probe/probe.py', probe_script(NETWORK_PROBE, kube).encode())
            r = await env.exec(f'python3 -I /work/.wb-probe/probe.py {proxy_ip} {pp.DEFAULT_PORT}'
                               + (f' {shlex.quote(json.dumps(extra))}' if extra else '')
                               + '; rc=$?; rm -rf /work/.wb-probe; exit $rc', timeout_sec=120)
            try:
                probe = json.loads((r.stdout or '').strip().splitlines()[-1])
            except (ValueError, IndexError):
                probe = {'error': (r.stdout or '')[-500:] + (r.stderr or '')[-500:]}
            isolation = None
            if docker:
                isolation = await asyncio.to_thread(kube.probe_isolation, env.pod_name,
                                                    container=podspec.MAIN_CONTAINER)
                probe['docker_isolation'] = isolation
            # Docker: the host-gateway targets must be blocked (a refusal proves the host is
            # reachable), except a refusal from an IPv6 gateway the isolation probe relaxed
            gateway_hosts, forbidden_ok = {}, None
            if docker:
                from caesrbench.agentpod.docker_backend import connect_outcome, forbidden_outcome_ok
                gateway_hosts = {lab: host for lab, host, _p in extra or [] if lab.startswith('host-gateway ')}
                relaxed = ((isolation or {}).get('ipv6_gateway_relaxed') or {}).get('addresses') or []
                forbidden_ok = lambda k: forbidden_outcome_ok(probe.get(k), gateway_hosts[k], relaxed)  # noqa: E731
                probe['docker_gateway_outcomes'] = {k: connect_outcome(probe.get(k)) for k in gateway_hosts}
            _write(run_dir / 'network_probe.json', probe)
            overview['network_only_proxy'] = (
                probe.get(f'proxy {proxy_ip}:{pp.DEFAULT_PORT}') == 'connected'
                and all(forbidden_ok(k) if k in gateway_hosts else (v != 'connected' and not str(v).startswith('resolved'))
                        for k, v in probe.items() if k not in (f'proxy {proxy_ip}:{pp.DEFAULT_PORT}', 'docker_isolation',
                                                               'docker_gateway_outcomes'))
                and '403' in str(probe.get('via proxy CONNECT example.com:443'))
                and (isolation is None or bool(isolation.get('ok'))))
        for c in companions:
            if hasattr(c, 'before_clock'):
                with ph.phase(f'companion_before_clock_{c.name}'):
                    overview.setdefault('companions_before_clock', {})[c.name] = await c.before_clock(env)
        await env.put_file_bytes(INSTRUCTION_PATH, instruction.encode())

        # ---------------------------------------------------------------- session
        argv = [str(a).replace('{instruction}', INSTRUCTION_PATH) for a in agent.argv]

        async def clock_started(deadline_epoch: float) -> None:
            nonlocal cutoff_task
            ph.log('clock_start', deadline_epoch=round(deadline_epoch, 6))
            cutoff = deadline_epoch + float(cutoff_grace_sec)
            cutoff_rec.update(requested_epoch=round(cutoff, 3),
                              requested_utc=datetime.fromtimestamp(cutoff, timezone.utc).isoformat(),
                              requested_at_utc=_utc(), session_deadline_epoch=round(deadline_epoch, 3))
            # in the background: the agent's clock is running, the CLI must not wait for kubectl
            cutoff_task = asyncio.create_task(
                _set_proxy_cutoff(kube, proxy_name, proxy_uid, cutoff, cutoff_rec, ph.log))
            for c in companions:
                await c.on_clock_start(deadline_epoch)
        enders = [c for c in companions if callable(getattr(c, 'end_requested', None))]
        end_errors: dict = {}

        def end_requested():
            for c in enders:
                try:
                    got = c.end_requested()
                except Exception as exc:  # noqa: BLE001 - recorded once, counts as None
                    if c.name not in end_errors:
                        end_errors[c.name] = f'{type(exc).__name__}: {exc}'[:300]
                        overview.setdefault('companion_end_errors', {})[c.name] = end_errors[c.name]
                        ph.log('companion_end_requested_error', companion=c.name, error=end_errors[c.name])
                    continue
                if isinstance(got, str) and got:
                    return c.name, got
            return None
        # The proxy's default cutoff must not fall inside the session: stop before the clock.
        latest_start = cutoff_rec['default_epoch_host_lower_bound'] - seconds - float(cutoff_grace_sec)
        if time.time() + PRE_CLOCK_GUARD_SEC > latest_start:
            overview['reason'] = 'pre_clock_allowance_exceeded'
            raise RuntimeError(f'pre-clock phase used up its allowance ({limits["pre_clock_allowance_sec"]} s): '
                               'the proxy\'s default cutoff would fall inside the session; stopped before the clock')
        with ph.phase('session'):
            result = await run_session(env, argv, agent.env, seconds, task.validate, run_dir,
                                       agent.resume, remind_lead=remind_lead,
                                       poll_interval=poll_interval, trace_interval=trace_interval,
                                       secret_env=agent.secret_env,
                                       resume_min_remaining=agent.resume_min_remaining,
                                       on_clock_start=clock_started,
                                       has_submission=has_submission,
                                       reject_skipped=bool(getattr(task, 'reject_skipped', False)),
                                       submission_python=getattr(task, 'submission_python', None),
                                       submission_check=getattr(task, 'submission_check', None),
                                       keep_submission_bytecode=bool(getattr(task, 'keep_submission_bytecode',
                                                                             False)),
                                       # every submission copy stays on the host unless the task says no
                                       keep_all_submissions=bool(getattr(task, 'keep_all_submissions', True)),
                                       finish_lead=finish_lead, early_exit_resumes=early_exit_resumes,
                                       end_requested=end_requested if enders else None,
                                       diagnostic_kill_cli_at=diagnostic_kill_cli_at,
                                       # exit classes and the provider-error restart rule
                                       cli_route=(agent.info or {}).get('cli'),
                                       provider_error_backoff=provider_error_backoff,
                                       provider_error_resumes=provider_error_resumes,
                                       # the route's non-trace paths are never pulled
                                       trace_exclude=trace_mod.exclusions_for((agent.info or {}).get('cli')))
        overview['session'] = {k: result.get(k) for k in ('exit_reason', 'error', 'submission',
                                                          'reminder', 'wall_seconds', 'budget_used_fraction', 'resumed',
                                                          'agent_runs', 'failure', 'ended_by',
                                                          'final', 'submissions', 'has_submission',
                                                          'companion_end', 'processes_stopped',
                                                          'finish_lead', 'finish_refused_early', 'finish_refused_no_submission',
                                                          'early_exit_resumes', 'early_exit',
                                                          'early_exit_reason', 'diagnostic_cli_kill',
                                                          'early_exit_resumes_counted', 'provider_error_exits',
                                                          'provider_error_resumes', 'provider_error_wait_seconds',
                                                          'provider_error_cli_retry_seconds',
                                                          'provider_error_lost_seconds', 'exit_classes',
                                                          'infra_failure', 'agent_pod_end')}
        overview['attempts'] = [{k: a.get(k) for k in ('n', 'mode', 'valid', 'reason', 'at_seconds')}
                                for a in result.get('attempts', [])]
        if result.get('agent_pod_end'):
            # the agent container has ended; nothing is run in it any more.
            (run_dir / 'processes_after.txt').write_text('skipped: agent Pod terminated\n')
            overview['processes_left_after_session'] = None
        else:
            r = await asyncio.to_thread(kube.exec, env.pod_name, ['sh', '-c', PROCESSES],
                                        container=podspec.MAIN_CONTAINER, timeout=60)
            listing = r.stdout.decode(errors='replace')
            (run_dir / 'processes_after.txt').write_text(listing)
            left = [l for l in listing.splitlines() if l and l != 'END']
            if 'END' not in listing.splitlines():
                left.append('listing failed')
            overview['processes_left_after_session'] = len(left)
        overview['ok'] = result.get('error') is None and result.get('failure') is None
        if result.get('failure'):
            overview['failure'] = result['failure']
        if agent.after_session is not None:
            with ph.phase('after_session'):
                try:
                    overview['after_session'] = await asyncio.to_thread(agent.after_session, agent, run_dir)
                except Exception as exc:  # noqa: BLE001
                    overview['after_session'] = {'error': f'{type(exc).__name__}: {exc}'[:500]}
    except BaseException as exc:
        overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
        if getattr(exc, 'reason', None) == 'pod_start_failed':
            overview.update(reason=exc.reason, pod_start_failed=exc.record())
        elif getattr(exc, 'reason', None) == 'queue_allowance_exhausted' and hasattr(exc, 'record'):
            overview.update(reason=exc.reason, queue_allowance_exhausted=exc.record())
        elif getattr(exc, 'reason', None) == load_slots.EXHAUSTED_REASON and hasattr(exc, 'record'):
            overview.update(reason=exc.reason, load_slot_allowance_exhausted=exc.record())
        ph.log('run_error', error=overview['error'], tb=traceback.format_exc()[-4000:])
        if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
            overview['interrupted'] = True
    finally:
        if cutoff_task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(cutoff_task), 120)
            except BaseException as exc:  # noqa: BLE001 - recorded; teardown must go on
                cutoff_rec.setdefault('error', f'{type(exc).__name__}: {exc}'[:300])
        if started:
            await _end_agent_processes(ph, env if agent_ready else None, overview)
        session = overview.get('session') or {}
        ended_by = session.get('ended_by') if session.get('exit_reason') not in (None, 'error') else None
        companion_cleanup = await _stop_companions(ph, started, overview, ended_by)
        await _teardown(ph, kube, env, proxy_name, proxy_uid, run_dir, run_id, uids, overview, intents)
        if started:
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            cleanup['companions'] = companion_cleanup
            cleanup['all_gone'] = bool(cleanup.get('all_gone')
                                       and all(v.get('all_gone') for v in companion_cleanup.values()))
            overview['cleanup_all_gone'] = cleanup['all_gone']
            _write(run_dir / 'cleanup.json', cleanup)
            _write(run_dir / 'run.json', overview)
        secrets = agent.secret_values() + [v for c in started if hasattr(c, 'secret_values')
                                           for v in c.secret_values() if v]
        if secrets:
            scan = scan_and_redact(run_dir, secrets)
            overview['key_scan_run_dir'] = scan
            if scan['hits']:
                overview['ok'] = False
                overview['failure'] = 'secret_in_evidence'
            ph.log('key_scan', hits=scan['hits'], files=scan['files'], scanned=scan['files_scanned'])
            _write(run_dir / 'run.json', overview)
    return overview


def _warmup_log_tail(run_dir: Path, since_epoch: float) -> str | None:
    """Tail of ``warmup.log`` when this attempt wrote it (None otherwise)."""
    p = Path(run_dir) / 'warmup.log'
    try:
        if p.stat().st_mtime < since_epoch - 1:
            return None
        with p.open('rb') as f:
            f.seek(max(0, p.stat().st_size - 2000))
            return f.read().decode(errors='replace')
    except OSError:
        return None


def _keep_attempt_files(run_dir: Path, n: int) -> None:
    """A failed attempt's ``warmup.log``/``warmup.json`` become ``warmup.attempt-<n>.*``."""
    for name in ('warmup.log', 'warmup.json'):
        p = Path(run_dir) / name
        if p.is_file() and not p.is_symlink():
            p.replace(Path(run_dir) / f'warmup.attempt-{n}{p.suffix}')


def _recover_created(kube, spec):
    rec = getattr(kube, 'recover_created', None)
    return rec(spec, RUN_LABEL) if rec is not None else None


def _start_failed(kube, name, uid, exc):
    return pod_start_failed(kube, name, uid, exc)


async def _end_agent_processes(ph, env, overview) -> None:
    """``kill_all`` in the agent Pod before any companion stops (every path)."""
    rec: dict = {'utc': _utc()}
    if env is None:
        rec.update(skipped='agent Pod not ready', confirmed=True)
    elif (overview.get('session') or {}).get('agent_pod_end'):
        # the session found the agent Pod terminated; its processes have ended with it.
        rec.update(skipped='agent Pod terminated', confirmed=True)
    else:
        try:
            remaining = await env.kill_all()
            rec.update(remaining=remaining, confirmed=remaining == 0)
        except BaseException as exc:  # noqa: BLE001 - teardown must go on
            rec.update(error=f'{type(exc).__name__}: {exc}'[:300], confirmed=False)
    overview['agent_processes_before_companion_stop'] = rec
    ph.log('agent_processes_ended_before_companion_stop', **rec)


def _accepts_ended_by(fn) -> bool:
    try:
        return 'ended_by' in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


async def _stop_companions(ph, started, overview, ended_by=None) -> dict:
    """Stop every companion whose start was entered (reverse order); collect evidence.
    ``stop(ended_by=...)`` when the companion's ``stop`` has that parameter."""
    out: dict = {}
    for c in reversed(started):
        with ph.phase(f'companion_stop_{c.name}'):
            try:
                if _accepts_ended_by(c.stop):
                    out[c.name] = dict(await c.stop(ended_by=ended_by) or {})
                else:
                    out[c.name] = dict(await c.stop() or {})
            except BaseException as exc:  # noqa: BLE001 - teardown must go on
                out[c.name] = {'all_gone': False, 'stop_error': f'{type(exc).__name__}: {exc}'[:500]}
            try:
                overview.setdefault('companions', {})[c.name] = c.evidence()
            except Exception as exc:  # noqa: BLE001
                overview.setdefault('companions', {})[c.name] = {'evidence_error': str(exc)[:300]}
    return out


async def _teardown(ph, kube, env, proxy_name, proxy_uid, run_dir, run_id, uids, overview, intents=None):
    cleanup: dict = {'utc': _utc()}
    with ph.phase('teardown'):
        if proxy_name and proxy_uid:
            try:
                records = await asyncio.to_thread(pp.fetch_log, proxy_name, kube,
                                                  run_dir / 'proxy_access.log')
                overview['proxy_log'] = {
                    'lines': len(records),
                    'allowed': sorted({r.get('host') for r in records if r.get('decision') == 'allow'}),
                    'denied': sorted({f'{r.get("host")}: {r.get("reason")}' for r in records
                                      if r.get('decision') == 'deny'}),
                    'cutoff_events': [r for r in records if str(r.get('event', '')).startswith('cutoff')][:20],
                    'denied_after_cutoff': sum(1 for r in records if r.get('reason') == pp.proxy_module.CUTOFF_REASON),
                    'tunnels_closed_at_cutoff': sum(1 for r in records
                                                    if r.get('reason') == 'allowlisted; closed at cutoff')}
            except Exception as exc:  # noqa: BLE001
                cleanup['proxy_log_error'] = str(exc)[:300]
        if env is not None:
            if env.pod_uid:
                try:
                    await env.stop(delete=True)
                except Exception as exc:  # noqa: BLE001
                    cleanup['agent_stop_error'] = str(exc)[:500]
            uids['agent_pvcs'] = dict(env.pvc_uids)
            cleanup['agent_events'] = [e for e in env.events if e['event'] in
                                       ('created', 'ready', 'deleted', 'pvc_gone', 'start_failed',
                                        'start_attempt', 'queue_wait_start', 'queue_admitted',
                                        'queue_allowance_exhausted', load_slots.EXHAUSTED_REASON)]
            _write(run_dir / 'env_events.json', env.events)
        if proxy_name and proxy_uid:
            try:
                cleanup['proxy_deleted_confirmed'] = await asyncio.to_thread(
                    pp.delete_proxy_pod, proxy_name, proxy_uid, kube)
            except Exception as exc:  # noqa: BLE001
                cleanup['proxy_delete_error'] = str(exc)[:500]
        # Independent final check: by UID for everything recorded, and by run label.
        confirm = {}
        if env is not None and env.pod_uid:
            confirm[f'pod/{env.pod_name}'] = await asyncio.to_thread(
                kube.confirm_gone, env.pod_name, env.pod_uid, 'pod', 60)
            for claim, uid in env.pvc_uids.items():
                confirm[f'pvc/{claim}'] = await asyncio.to_thread(kube.confirm_gone, claim, uid, 'pvc', 120)
        if env is not None:   # Pods of earlier start attempts (deleted by env.start before a retry)
            confirm.update(await earlier_attempts_gone(env, kube))
        if proxy_name and proxy_uid:
            confirm[f'pod/{proxy_name}'] = await asyncio.to_thread(
                kube.confirm_gone, proxy_name, proxy_uid, 'pod', 60)
        if proxy_name and overview.get('proxy_start_attempts'):   # rejected attempts (deleted before the retry)
            confirm.update(await raw_attempts_gone(kube, proxy_name, overview['proxy_start_attempts'], proxy_uid))
        # Sweep: intended objects without a recorded UID (by name) and objects with this run's
        # label AND the run's name prefix (proxy, agent, companions' simulator Pods), deleted by UID.
        swept = cleanup['sweep'] = await sweep_mod.sweep(
            kube, intents if intents is not None else [], label_key=RUN_LABEL, label_values=[run_id],
            prefix=f'{podspec.NAME_PREFIX}{run_id}-')
        listed = await asyncio.to_thread(kube.run, ['get', 'pods,pvc', '-l', f'{RUN_LABEL}={run_id}',
                                                    '-o', 'name'])
        cleanup['label_listing_rc'] = listed.returncode
        cleanup['left_by_label'] = listed.stdout.decode().split()
        cleanup['confirmed_gone_by_uid'] = confirm
        # bool(confirm) or a found-and-deleted Pod: something this run created was confirmed gone
        cleanup['all_gone'] = ((bool(confirm) or bool(swept['found_by_sweep'])) and all(confirm.values())
                               and listed.returncode == 0 and not cleanup['left_by_label'] and swept['clean'])
    _write(run_dir / 'uids.json', uids)
    _write(run_dir / 'cleanup.json', cleanup)
    overview['cleanup_all_gone'] = cleanup['all_gone']
    overview['timings'] = ph.timings
    overview['end_utc'] = _utc()
    overview['wall_seconds'] = round(time.monotonic() - ph.t0, 3)
    _write(run_dir / 'timings.json', ph.timings)
    _write(run_dir / 'run.json', overview)
    ph.log('run_end', ok=overview.get('ok'), all_gone=cleanup['all_gone'])
