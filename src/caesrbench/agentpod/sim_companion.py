"""The standing C3 simulator Pod plus its network front end as one runner companion.

Companion contract (``runner.run_development(..., companions=[...])``):

* ``await start(run) -> [(ip, port)]`` -- create the trusted simulator Pod, wait
  for its IP; the front-end address is added to the agent Pod's egress. The
  slow part (runtime upload, TLS, original ``session server`` startup, front
  end, startup probe) continues in the background, in parallel with the agent
  Pod's materials. ``mounts`` (endpoint file) is read by the runner afterwards.
* ``await agent_created(pod_name, pod_uid, workspace)`` -- the agent role for the
  bridge configuration (the simulator records both roles).
* ``await before_clock(env) -> dict`` -- wait for the service (no activation yet), then one
  public call (``get_time``) from the agent Pod as uid 1000 through the front end, which must
  answer ``not_started`` (agent -> front -> server works, the uid is right). Any other result
  stops the run before the clock.
* ``await on_clock_start(deadline_epoch)`` -- before it returns (the agent CLI starts only
  afterwards): ``__harbor_prepare`` then ``__activate`` with ``remaining_at_receipt =
  min(3600, deadline_epoch - t_send)`` (``t_send``: host time when the prepare was sent), so the
  server's original 3600 s clock ends at the session deadline plus the prepare's one-way transit,
  never earlier; then the front end's exact deadline and the periodic controller messages
  (``control_probe_at``) start in the background, and one SDK ``get_time`` from the agent Pod
  as uid 1000 must succeed. A refusal or failure raises (the session fails before the agent runs).
* ``await stop() -> dict`` -- always: ``__terminate``, collect the simulator-side
  record, delete the Pod with its UID precondition, confirm Pod and PVC gone by UID.
* ``evidence() -> dict`` -- summary for ``run.json``; ``secret_values()`` -- the
  controller token (scanned for and redacted in the run directory).
* ``validate(path)`` -- the original submission validator in the simulator Pod
  (``C3Task.validate`` delegates here).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import time
import uuid
from pathlib import Path

from caesrbench.agentpod import podspec, sim_front, sim_pod
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.environment import START_RETRIES
from caesrbench.agentpod.evaluate_common import (pod_start_failed, raw_initial_queue, raw_queue_planner, ready_attempt,
                                                 retry_rejected_raw_pod)
from caesrbench.agentpod.backend_common import PodBackend, QueueWatch, call_queue_aware, wait_ready_watched
from caesrbench.agentpod.backend import retry_placement, scheduler_present
from caesrbench.agentpod.tasks import c3_simstart
from caesrbench.agentpod.tasks_c3 import ACTIVE_SECONDS, C3Task, development_setup_seconds

# Runs in the agent container as uid 1000 with the task's Python and the public SDK.
SDK_PROBE = r'''
import json, os, time
from c3_client import Client
t = time.monotonic()
try:
    r = Client().get_time()
    out = {'ok': r.get('ok'), 'error': r.get('error'),
           'keys': sorted(k for k in r if k not in ('observation', 'observations')),
           'time_left_s': r.get('time_left_s'), 'remaining_seconds': r.get('remaining_seconds'),
           'protocol_version': r.get('protocol_version')}
except Exception as e:
    out = {'ok': False, 'exception': type(e).__name__ + ': ' + str(e)[:300]}
out['ms'] = round((time.monotonic() - t) * 1000, 1)
out['uid'] = os.getuid()
print('WB_SDK_PROBE=' + json.dumps(out, sort_keys=True, default=str))
'''


# Before activation: the same request the SDK sends (``get_time`` with the public package's
# identity fields from /public/task.json, as ``c3_client._ContractRPC`` adds them), through the
# low-level client because the SDK turns the server's refusal into its own ``contract_mismatch``;
# the server must answer ``not_started``.
SDK_PRE_PROBE = r'''
import json, os, sys, time
sys.path.insert(0, '/public')
import c3_rpc
t = time.monotonic()
try:
    with open('/public/task.json') as fh:
        task = json.load(fh)
    identity = {k: task[k] for k in ('protocol_version', 'contract_sha256')}
    c = c3_rpc.Client()
    try:
        r = c.call('get_time', **identity)
    finally:
        c.close()
    err = r.get('error')
    out = {'ok': r.get('ok'), 'error_code': err.get('code') if isinstance(err, dict) else err,
           'error_message': (str(err.get('message'))[:200] if isinstance(err, dict) else None),
           'time_left_s': r.get('time_left_s')}
except Exception as e:
    out = {'ok': None, 'exception': type(e).__name__ + ': ' + str(e)[:300]}
out['ms'] = round((time.monotonic() - t) * 1000, 1)
out['uid'] = os.getuid()
print('WB_SDK_PRE_PROBE=' + json.dumps(out, sort_keys=True, default=str))
'''
PRE_PROBE_EXPECTED = 'not_started'
POST_PROBE_TIMEOUT_S = 60
SIM_UPLOAD_ALLOWANCE_SEC = 900      # runtime upload into the simulator Pod (pre-clock allowance)


def activation_remaining(deadline_epoch: float, t_send: float) -> tuple[float, bool]:
    """``remaining_at_receipt`` for the activation: the session's remaining seconds at ``t_send``
    (host time when ``__harbor_prepare`` was sent), at most :data:`ACTIVE_SECONDS`; also whether
    it was capped. The server's deadline is its prepare sample plus this value, so it ends no
    earlier than the session deadline (later by the prepare's one-way transit)."""
    left = float(deadline_epoch) - float(t_send)
    if not left > 0:
        raise ValueError(f'session deadline already passed at activation ({left:.3f} s left)')
    return (float(ACTIVE_SECONDS), True) if left > ACTIVE_SECONDS else (left, False)


def activation_request(ctx, bridge, sample, remaining: float, issued: int) -> dict:
    """``c3_native.activation_request`` without the typed controller clock object: the original
    3600 s clock issued at ``issued`` (unix seconds) and ``remaining_at_receipt=remaining``."""
    wire = dict(session_id=bridge['session_id'], request_sha256=bridge['request_sha256'],
                clock_id=uuid.uuid4().hex, issued_unix=issued, expires_unix=issued + ACTIVE_SECONDS,
                active_seconds=ACTIVE_SECONDS)
    return dict(op='__activate', session_id=bridge['session_id'], protocol_version=ctx['protocol_version'],
                contract_sha256=ctx['contract_sha256'],
                harbor_activation=dict(schema='harbor-c3-native-activation-v1', sample=sample, clock=wire,
                                       remaining_at_receipt=remaining))


def interaction_stats(rows: list[dict], deadline_epoch: float | None) -> dict:
    """Agent-side counts from ``interactions.jsonl`` and time-left consistency with the session deadline."""
    calls = [r for r in rows if r.get('role') == 'agent' and 'op' in r]
    ops: dict = {}
    for r in calls:
        ops[r['op']] = ops.get(r['op'], 0) + 1
    errors: dict = {}
    for r in calls:
        if r.get('error'):
            errors[r['error']] = errors.get(r['error'], 0) + 1
    out = {'agent_calls': len(calls), 'ops': ops, 'errors': errors,
           'refused_operations': sum(1 for r in calls if r.get('error') in ('forbidden', 'unauthorized')),
           'refused_hellos': sum(1 for r in rows if r.get('event') == 'hello_refused'),
           'connections': sum(1 for r in rows if r.get('event') == 'connected' and r.get('role') == 'agent'),
           'controller_messages': sum(1 for r in rows if r.get('role') == 'controller' and 'op' in r)}
    timed = [r for r in calls if isinstance(r.get('time_left_s'), (int, float)) and isinstance(r.get('utc'), (int, float))]
    out['calls_without_time_left'] = len(calls) - len(timed)
    if deadline_epoch is not None and timed:
        # time_left_s is computed after the simulator call, just before the row's utc stamp
        # (simulator Pod wall clock), so the difference is the front's clock error.
        diffs = [r['time_left_s'] - max(0.0, deadline_epoch - r['utc']) for r in timed]
        out['time_left_minus_session_left_s'] = {'min': round(min(diffs), 3), 'max': round(max(diffs), 3)}
        out['first_call_utc'], out['last_call_utc'] = timed[0]['utc'], timed[-1]['utc']
    # Monotonic consistency (front rows carry ``mono``): time_left_s + mono is the front's
    # deadline on its monotonic clock and must stay constant while time is left.
    mono = [r['time_left_s'] + r['mono'] for r in timed
            if isinstance(r.get('mono'), (int, float)) and r['time_left_s'] > 0]
    if mono:
        out['time_left_plus_mono_spread_s'] = round(max(mono) - min(mono), 3)
    return out


def front_status_consistency(control_log: list[dict], deadline_epoch: float | None) -> dict | None:
    """Host-referenced check of the front's clock: for each controller reply carrying
    ``time_left_s`` (``utc`` is the host clock when the reply arrived, ``ms`` the round trip),
    ``time_left_s - (deadline_epoch - utc)``; it lies in about ``[0, ms/1000]`` plus the
    deadline message's own transit when the front's monotonic deadline matches the session's."""
    if deadline_epoch is None:
        return None
    rows = [r for r in control_log if isinstance(r.get('time_left_s'), (int, float)) and r['time_left_s'] > 0
            and isinstance(r.get('utc'), (int, float))]
    if not rows:
        return None
    diffs = [r['time_left_s'] - (deadline_epoch - r['utc']) for r in rows]
    return {'n': len(rows), 'min_s': round(min(diffs), 3), 'max_s': round(max(diffs), 3),
            'max_round_trip_ms': max(r.get('ms') or 0 for r in rows)}


class SimCompanion:
    name = 'simulator'

    def __init__(self, task: C3Task, *, startup_timeout_sec: float = 1500,
                 control_probe_at=(60.0, 600.0, 1100.0),
                 preflight_timeout: float | None = c3_simstart.PREFLIGHT_SECONDS, preflight_retries: int = 5):
        self.task = task
        self.preflight_timeout = preflight_timeout      # None: no pre-flight (upload in the background)
        self.preflight_retries = preflight_retries
        self._runtime_uploaded = False
        self._earlier: list[dict] = []                  # Pods of failed pre-flight attempts
        self._queue_used = 0.0       # seconds this companion's Pods waited in the queue for quota
        self._slot_waited = 0.0      # seconds this companion waited for host-wide load slots
        self._queue_plan = None      # borrow.QueuePlanner of the simulator Pod
        self.intents = sweep_mod.Intents()             # every simulator Pod create, recorded first
        task.companion = self
        self.startup_timeout_sec = startup_timeout_sec
        self.control_probe_at = tuple(control_probe_at)
        self.public_token, self.control_token = secrets.token_hex(32), secrets.token_hex(32)
        self.session_id = uuid.uuid4().hex
        self.run = None
        self.kube: PodBackend | None = None
        self.sim = None
        self.name_ = self.uid = self.pvc = self.pvc_uid = self.ip = None
        self.node: str | None = None
        self.mounts: list = []
        self.ctx: dict | None = None
        self.identity: dict | None = None
        self.agent: dict | None = None
        self._agent_known = asyncio.Event()
        self._setup: asyncio.Task | None = None
        self._clock_tasks: list[asyncio.Task] = []
        self._probe_env = None                          # agent environment, kept by before_clock
        self._probes: dict = {}
        self.deadline_epoch: float | None = None
        self.control_log: list[dict] = []
        self.validations = 0
        self.info: dict = {}

    # ------------------------------------------------------------------ helpers
    def secret_values(self) -> list[str]:
        return [self.control_token]

    def _log(self, event, **fields):
        if self.run is not None:
            self.run.log(event, **fields)

    @property
    def load_slot_waits(self) -> int:
        """Load-slot waits this companion may make before the clock (one runtime upload per
        pre-flight attempt); the runner's Pod deadlines include one allowance for each."""
        return 1 + (max(0, int(self.preflight_retries)) if self.preflight_timeout else 0)

    def pre_clock_seconds(self, start_timeout_sec: float) -> float:
        """Worst-case time this companion adds before the session clock (the runner's
        Pod deadlines and the proxy's default cutoff include it). Pre-flight attempts are started
        only within ``start_timeout_sec``; the last one may wait ``start_timeout_sec`` for its Pod,
        upload the runtime (``SIM_UPLOAD_ALLOWANCE_SEC``) and run the pre-flight; the server's
        set-up then has ``startup_timeout_sec``."""
        start = float(start_timeout_sec)
        if self.preflight_timeout:
            return 2 * start + SIM_UPLOAD_ALLOWANCE_SEC + float(self.preflight_timeout) + 60 + self.startup_timeout_sec
        return start + SIM_UPLOAD_ALLOWANCE_SEC + self.startup_timeout_sec

    def control(self, request: dict, timeout: float = 150) -> dict:
        t = time.monotonic()
        try:
            r = self.sim.control(request, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            row = {'utc': time.time(), 'op': request.get('op'), 'exception': str(exc)[:300],
                   'ms': round((time.monotonic() - t) * 1000, 1)}
            self.control_log.append(row)
            self._log('control', **row)
            raise
        row = {'utc': time.time(), 'op': request.get('op'), 'ms': round((time.monotonic() - t) * 1000, 1),
               'ok': r.get('ok'), 'error': (r.get('error') or {}).get('code'),
               **{k: r[k] for k in ('connections', 'counts', 'deadline_epoch', 'set_with_seconds_left',
                                    'remaining_seconds', 'time_left_s', 'deadline_source',
                                    'deadline_monotonic', 'now_monotonic') if k in r}}
        self.control_log.append(row)
        self._log('control', **row)
        return r

    # ------------------------------------------------------------------ companion contract
    async def start(self, run) -> list[tuple[str, int]]:
        """Create the simulator Pod; with a pre-flight (default) also upload the runtime and run the
        pre-flight render (:func:`c3_simstart.preflight_render`). A failed pre-flight deletes that Pod
        and its PVC by UID (confirmed), records the node in the local bad-node file, excludes it for
        this run and creates the Pod again (at most ``preflight_retries`` times). Only then is the
        address returned (it goes into the agent Pod's firewall)."""
        self.run, self.kube = run, run.kube
        self.intents.path = Path(run.run_dir) / 'sim_intents.jsonl'
        task = self.task
        with run.phase('sim_prepare_host'):
            self.ctx = task.context()
            self.info.update(profile=self.ctx['profile'], contract_sha256=self.ctx['contract_sha256'])
            overlay_sets = tuple(getattr(task, 'sim_overlay_sets', tuple)())
            if overlay_sets:   # simulator source overlays, checked before the Pod is created
                from caesrbench.agentpod.tasks import c3_sim_overlay
                self.info['sim_overlay'] = c3_sim_overlay.resolve(
                    overlay_sets, task.runtime_root / 'services/development_simulator/src').evidence()
        exclude = list(task.sim_exclude_nodes)
        attempts = 1 + (max(0, int(self.preflight_retries)) if self.preflight_timeout else 0)
        pin = os.environ.get(c3_simstart.FIRST_NODE_ENV) or None   # test hook, attempt 1 only
        # All of this happens before the session clock. The retries together are bounded by the
        # run's start-up limit: no new attempt is started once that much time has been spent here.
        began, budget = time.monotonic(), float(getattr(run, 'start_timeout_sec', 1800) or 1800)
        # Time a Pod waited in the queue for quota or for a load slot is not charged to that limit.
        for n in range(1, attempts + 1):
            if n > 1 and time.monotonic() - began - self._queue_used - self._slot_waited > budget:
                self.info['sim_start_budget_exhausted'] = {'seconds': round(time.monotonic() - began, 1),
                                                           'queued_s': round(self._queue_used, 1),
                                                           'load_slot_waited_s': round(self._slot_waited, 1),
                                                           'limit': budget, 'attempts_made': n - 1}
                raise c3_simstart.SimPreflightFailed(n - 1, [a['node'] for a in self.info['sim_attempts']])
            await self._create_sim_pod(n, exclude, pin if n == 1 else None)
            self.sim = sim_pod.SimPod(self.kube, self.name_, self.uid, task.runtime_root,
                                      skip_site=task.sim_skip_site(),
                                      **({'overlay_sets': overlay_sets} if overlay_sets else {}))
            self.sim.node = self.node          # for the pre-flight log
            if not self.preflight_timeout:
                break
            with run.phase('sim_upload_runtime'):
                steps = await asyncio.to_thread(self.sim.upload_runtime, lambda r: self._log('sim_upload', **r))
                (run.run_dir / 'sim_upload.json').write_text(json.dumps(steps, indent=2))
                self._runtime_uploaded = True
                self._slot_waited += sum(float((r.get('load_slot') or {}).get('waited_sec') or 0)
                                         for r in steps if isinstance(r, dict))
            with run.phase('sim_preflight'):
                pf = await asyncio.to_thread(self.sim.preflight_render, self.preflight_timeout)
            row = {'attempt': n, 'pod': self.name_, 'uid': self.uid, 'node': self.node, 'pinned': n == 1 and bool(pin),
                   'preflight': {k: pf.get(k) for k in ('ok', 'seconds', 'timeout_s', 'gpu_uuid', 'render_line',
                                                        'reason', 'exec_error')}}
            self.info.setdefault('sim_attempts', []).append(row)
            self._log('sim_preflight', **row)
            if pf.get('ok'):
                self.info['sim_start_seconds'] = round(time.monotonic() - began, 1)
                break
            (run.run_dir / 'simulator').mkdir(parents=True, exist_ok=True)
            (run.run_dir / 'simulator' / f'preflight_{n}.json').write_text(json.dumps(pf, indent=2))
            row['diagnostics'] = await asyncio.to_thread(
                c3_simstart.capture_diagnostics, self.sim, run.run_dir / 'simulator' / f'preflight_diagnostics_{n}.txt')
            if not scheduler_present(self.kube):    # one host: no node to avoid or to report
                row.update(retry_placement(self.node, self.kube))
            elif self.node:
                try:
                    row['bad_node_record'] = c3_simstart.record_bad_node(
                        self.node, task=task.task_id, stage='preflight_render', seconds=pf.get('seconds'),
                        run_id=run.run_id, reason='preflight_render_failed', gpu_uuid=pf.get('gpu_uuid'))
                except Exception as exc:  # noqa: BLE001
                    row['bad_node_record_error'] = str(exc)[:300]
                exclude.append(self.node)
            row['cleanup'] = await self._delete_attempt()
            run.uids.setdefault('sim_attempts', []).append(
                {'pod': self.name_, 'uid': self.uid, 'pvc': self.pvc, 'pvc_uid': self.pvc_uid})
            self._earlier.append(dict(name=self.name_, uid=self.uid, pvc=self.pvc, pvc_uid=self.pvc_uid))
            if n == attempts:
                raise c3_simstart.SimPreflightFailed(n, [a['node'] for a in self.info['sim_attempts']])
        endpoint = {'host': self.ip, 'port': sim_pod.FRONT_PORT, 'token': self.public_token,
                    'protocol': sim_front.PROTOCOL}
        self.mounts = [task.endpoint_mount(run.run_dir / 'host', endpoint)]
        self._setup = asyncio.create_task(self._setup_service())
        return [(self.ip, sim_pod.FRONT_PORT)]

    async def _create_sim_pod(self, n: int, exclude, pin: str | None) -> None:
        run, task = self.run, self.task
        with run.phase('sim_pod_start' if n == 1 else f'sim_pod_start_{n}'):
            self.name_ = f'{podspec.NAME_PREFIX}{run.run_id}-sim' + ('' if n == 1 else str(n))
            self.uid = self.pvc_uid = self.ip = self.node = None
            selector = dict(sim_pod.H100_SELECTOR) if task.sim_gpu else None
            spec = sim_pod.build_sim_pod(
                name=self.name_, order_id=run.order_id, labels={run.label_key: run.run_id},
                cpu=task.sim_cpu, memory=task.sim_memory, gpu_count=task.sim_gpu, node_selector=selector,
                active_deadline_seconds=run.active_deadline_seconds,
                exclude_nodes=tuple(dict.fromkeys(x for x in exclude if x != pin)))
            if pin:
                c3_simstart.pin_node(spec, pin)
            errors = sim_pod.check_sim_pod(spec)
            (run.run_dir / ('sim_pod.json' if n == 1 else f'sim_pod_{n}.json')).write_text(
                json.dumps(spec, indent=2, sort_keys=True))
            if errors:
                raise RuntimeError('simulator Pod spec refused: ' + '; '.join(errors))
            self.pvc = f'{self.name_}-{sim_pod.WORK_VOLUME}'
            # A kubelet admission rejection (OutOfcpu etc., no container ran) deletes this Pod and its
            # PVC by UID and creates it again under the same name with that node excluded (not
            # for a pinned test node). Before the session clock, like the pre-flight retries.
            attempts = self.info.setdefault('sim_start_attempts', {}).setdefault(self.name_, [])
            while True:
                if self._queue_plan is None:      # stays None while the fallback is off (default)
                    self._queue_plan = raw_queue_planner(
                        self.kube, log=lambda kind, **f: self._log(kind, role='simulator', **f),
                        group=getattr(run, 'queue_group', None))
                if await raw_initial_queue(self._queue_plan, spec, attempts, self.name_,   # initial queue choice
                                           queue_used_sec=self._queue_used,             # wait charged
                                           allowance_sec=getattr(run, 'queue_allowance_sec', None)):
                    self._queue_used += self._queue_plan.last_wait_s
                    errors = sim_pod.check_sim_pod(spec)
                    if errors:
                        raise RuntimeError('simulator Pod spec refused: ' + '; '.join(errors))
                t0 = time.monotonic()
                try:
                    self.uid = await sweep_mod.create(self.kube.apply, spec, self.intents, role='simulator')
                except BaseException:   # the create may have succeeded: a Pod with our run label is ours
                    self.uid = await asyncio.to_thread(self.kube.recover_created, spec, run.label_key)
                    if self.uid:
                        run.uids['sim_pod'] = self.uid
                    self._log('sim_create_failed', name=self.name_, recovered_uid=self.uid)
                    raise
                run.uids['sim_pod'] = self.uid
                self._log('sim_created', name=self.name_, uid=self.uid, attempt=n, start_attempt=len(attempts) + 1)
                if self._queue_plan is not None:
                    self._queue_plan.created(spec['metadata']['labels'].get('kueue.x-k8s.io/queue-name'),
                                             self.uid)
                qwatch = QueueWatch(self.kube, self.name_, self.uid,
                                    allowance_sec=getattr(run, 'queue_allowance_sec', None), used_sec=self._queue_used,
                                    log=lambda kind, **f: self._log(kind, role='simulator', **f),   # queue planner log
                                    planner=self._queue_plan)
                try:
                    pod = await asyncio.to_thread(call_queue_aware, wait_ready_watched, self.kube, self.name_,   # gate watch
                                                  run.start_timeout_sec, queue_watch=qwatch)
                except Exception as exc:   # stop() deletes and confirms it by UID
                    self._queue_used += qwatch.queued_s
                    self.info.setdefault('sim_queue', []).append(qwatch.record())
                    failure = await asyncio.to_thread(pod_start_failed, self.kube, self.name_, self.uid, exc)
                    if await retry_rejected_raw_pod(
                            self.kube, name=self.name_, uid=self.uid, spec=spec, check=sim_pod.check_sim_pod,
                            attempts=attempts, started=t0, exc=exc, pvc_uids={self.pvc: None},
                            max_retries=0 if pin else START_RETRIES, log=self._log):
                        rec = attempts[-1]
                        if rec.get('excluded_node'):   # a stalled gate may have no node to avoid
                            exclude.append(rec['excluded_node'])
                        run.uids.setdefault('sim_attempts', []).append(
                            {'pod': self.name_, 'uid': self.uid, 'pvc': self.pvc,
                             'pvc_uid': next(iter(rec.get('pvc_uids', {}).values()), None)})
                        self._earlier.append(dict(name=self.name_, uid=self.uid, pvc=self.pvc,
                                                  pvc_uid=next(iter(rec.get('pvc_uids', {}).values()), None)))
                        (run.run_dir / f'{self.name_}.attempt-{len(attempts) + 1}.json').write_text(
                            json.dumps(spec, indent=2, sort_keys=True))
                        self.uid = None
                        continue
                    raise failure from exc
                self._queue_used += qwatch.queued_s
                self.info.setdefault('sim_queue', []).append(qwatch.record())
                ready_attempt(attempts, self.uid, pod, t0)['queue'] = qwatch.record()
                if self._queue_plan is not None:
                    self.info['sim_queue_plan'] = self._queue_plan.summary()
                    self.info['sim_final_queue'] = self._queue_plan.final_queue
                break
            self.ip = pod['status']['podIP']
            self.pvc_uid = await asyncio.to_thread(self.kube.get_uid, self.pvc, 'pvc')
            run.uids['sim_pvc'] = {self.pvc: self.pvc_uid}
            self.info['sim_pod_times'] = run.pod_times(pod)
            self.node = pod['spec'].get('nodeName')
            self.info['sim_node'] = self.node
            self._log('sim_ready', ip=self.ip, node=self.node, attempt=n)

    async def _delete_attempt(self) -> dict:
        """Delete the current simulator Pod and its PVC by UID and confirm both gone."""
        out: dict = {}
        if self.pvc_uid is None and self.pvc:
            self.pvc_uid = await asyncio.to_thread(self.kube.get_uid, self.pvc, 'pvc')
        try:
            out['deleted'] = await asyncio.to_thread(self.kube.delete, self.name_, self.uid, 'pod')
        except Exception as exc:  # noqa: BLE001
            out['delete_error'] = str(exc)[:500]
        out['pod_gone'] = await asyncio.to_thread(self.kube.confirm_gone, self.name_, self.uid, 'pod', 600)
        out['pvc_gone'] = (True if not self.pvc_uid else await asyncio.to_thread(
            self.kube.confirm_gone, self.pvc, self.pvc_uid, 'pvc', 600))
        self._log('sim_attempt_deleted', pod=self.name_, uid=self.uid, **out)
        return out

    async def _earlier_attempts_gone(self) -> dict:
        """UID confirmation for the Pods/PVCs of failed pre-flight attempts (for ``stop``)."""
        out: dict = {}
        for a in self._earlier:
            out[f'pod/{a["name"]}'] = await asyncio.to_thread(self.kube.confirm_gone, a['name'], a['uid'], 'pod', 60)
            if a.get('pvc_uid'):
                out[f'pvc/{a["pvc"]}'] = await asyncio.to_thread(
                    self.kube.confirm_gone, a['pvc'], a['pvc_uid'], 'pvc', 60)
        return out

    async def agent_created(self, pod_name: str, pod_uid: str, workspace: str) -> None:
        """Called once per agent Pod attempt (the runner may re-create the agent Pod when its warm-up
        fails; the last call is the final Pod). The simulator's service request records the agent
        identity known when the server was configured; a later change cannot reach the running
        server, so it is recorded in the evidence instead (it is a record, not a network check)."""
        previous = self.agent
        self.agent = dict(role='agent', uid=pod_uid, workload_uid='pod/' + pod_uid, worker=pod_name,
                          workspace_id=workspace)
        self.info['agent_identity'] = {'pod': pod_name, 'uid': pod_uid}
        if previous is not None and previous.get('uid') != pod_uid:
            self.info.setdefault('agent_identity_changes', []).append(
                {'utc': time.time(), 'previous_uid': previous.get('uid'), 'uid': pod_uid,
                 'service_request_has': (getattr(self, 'bridge', None) or {}).get('roles', {}).get('agent', {}).get('uid')})
            self._log('agent_identity_changed', previous_uid=previous.get('uid'), uid=pod_uid)
        self._agent_known.set()

    async def _setup_service(self) -> None:
        run, sim, task, ctx = self.run, self.sim, self.task, self.ctx
        if not self._runtime_uploaded:   # with a pre-flight, start() has uploaded it
            with run.phase('sim_upload_runtime'):
                steps = await asyncio.to_thread(sim.upload_runtime, lambda r: self._log('sim_upload', **r))
                (run.run_dir / 'sim_upload.json').write_text(json.dumps(steps, indent=2))
                self._runtime_uploaded = True
        with run.phase('sim_tls'):
            await asyncio.to_thread(sim.install_tls, run.run_dir / 'host')
        await self._agent_known.wait()
        roles = {'agent': self.agent,
                 'simulator': dict(role='simulator', uid=self.uid, workload_uid='pod/' + self.uid,
                                   worker=self.name_, workspace_id=self.pvc)}
        request = {'run_id': run.run_id, 'task_id': task.task_id, 'profile': ctx['profile'], 'roles': roles,
                   'agent_seconds': run.seconds, 'active_seconds': ACTIVE_SECONDS}
        request_sha = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        self.bridge = task.bridge_config(ctx, session_id=self.session_id, request_sha256=request_sha, roles=roles,
                                         setup_seconds=development_setup_seconds())   # c3-setup-allowance
        server = task.server_config(ctx, self.bridge)
        (run.run_dir / 'service_request.json').write_text(json.dumps(
            {'request': request, 'request_sha256': request_sha, 'server_config': server}, indent=2, sort_keys=True))
        with run.phase('sim_server_startup'):
            await asyncio.to_thread(sim.put_private, sim_pod.PRIVATE + '/server.json', json.dumps(server).encode())
            proc = await asyncio.to_thread(sim.start, 'server', sim_pod.python_argv(
                '-m', 'caesrbench.tasks.c3_common.session', 'server', '--config', sim_pod.PRIVATE + '/server.json'),
                sim_pod.service_env())
            self._log('server_started', **proc)
            await self._wait_server_ready(server['ready'])
            raw = await asyncio.to_thread(sim.exec, ['cat', sim_pod.PRIVATE + '/startup.json'])
            (run.run_dir / 'startup.json').write_bytes(raw.stdout)
        with run.phase('sim_front_start'):
            await asyncio.to_thread(sim.put_private, sim_pod.FRONT_SOURCE, Path(sim_front.__file__).read_bytes(), '644')
            fcfg = task.front_config(ctx, session_id=self.session_id, public_token=self.public_token,
                                     control_token=self.control_token)
            await asyncio.to_thread(sim.put_private, sim_pod.FRONT_CONFIG, json.dumps(fcfg).encode())
            proc = await asyncio.to_thread(sim.start, 'front', sim_pod.python_argv(
                sim_pod.FRONT_SOURCE, 'serve', '--config', sim_pod.FRONT_CONFIG), sim_pod.service_env())
            self._log('front_started', **proc)
            await asyncio.to_thread(sim.wait_file, fcfg['ready'], 120, 'front')
        with run.phase('sim_startup_probe'):
            self.identity = dict(protocol_version=ctx['protocol_version'], contract_sha256=ctx['contract_sha256'])
            obs = await asyncio.to_thread(self.control, dict(self.identity, op='observe',
                                                             request_id=server['startup_probe_id']), 200)
            if obs.get('ok') is not True or 'observation' not in obs:
                raise RuntimeError(f'startup probe failed: {obs.get("error")}')

    async def _wait_server_ready(self, ready: str) -> None:
        """Wait for the server's ready file; a start-up stage overrunning its limit (or a
        server-reported failure) raises :class:`c3_simstart.SimStartupStalled` at once, after a
        diagnostic snapshot and (for a node-related stall) a line in the local bad-node file."""
        run = self.run
        try:
            await asyncio.to_thread(c3_simstart.wait_ready_watching, self.sim, ready, self.startup_timeout_sec,
                                    'server', node=self.node, log=self._log)
        except c3_simstart.SimStartupStalled as exc:
            stall = exc.record()
            self._log('sim_startup_stalled', **stall)
            stall['diagnostics'] = await asyncio.to_thread(
                c3_simstart.capture_diagnostics, self.sim, run.run_dir / 'simulator' / 'stall_diagnostics.txt')
            if exc.node_suspect and self.node:
                try:
                    stall['bad_node_record'] = c3_simstart.record_bad_node(
                        self.node, task=self.task.task_id, stage=exc.stage, seconds=exc.seconds, run_id=run.run_id)
                except Exception as rec_exc:  # noqa: BLE001 - never changes the raised error
                    stall['bad_node_record_error'] = str(rec_exc)[:300]
            self.info['startup_stall'] = stall
            raise

    async def _agent_probe(self, env, script: str, marker: str, name: str, timeout: float) -> dict:
        """Run ``script`` in the agent Pod (uid 1000, task Python, public SDK) and parse its
        ``<marker>=`` JSON line; the probe directory is removed afterwards."""
        await env.put_file_bytes(f'/work/.wb-probe/{name}', script.encode())
        r = await env.exec(f'python3 /work/.wb-probe/{name}; rc=$?; rm -rf /work/.wb-probe; exit $rc',
                           cwd='/work', timeout_sec=timeout)
        probe = {'rc': r.return_code, 'stderr': (r.stderr or '')[-800:], 'utc_done': time.time()}
        for line in (r.stdout or '').splitlines():
            if line.startswith(marker + '='):
                probe.update(json.loads(line[len(marker) + 1:]))
        return probe

    def _save_probes(self) -> None:
        self.info['agent_sdk_probe'] = dict(self._probes)
        if self.run is not None:
            (self.run.run_dir / 'sdk_probe.json').write_text(json.dumps(self._probes, indent=2, sort_keys=True))

    async def before_clock(self, env) -> dict:
        """Wait for the service; no activation here (it happens in :meth:`on_clock_start`). One public
        call from the agent Pod as uid 1000 must be refused by the server with ``not_started``."""
        run = self.run
        with run.phase('sim_wait_service'):
            await self._setup
        with run.phase('sim_agent_sdk_probe_before_activation'):
            pre = await self._agent_probe(env, SDK_PRE_PROBE, 'WB_SDK_PRE_PROBE', 'sdk_probe_pre.py', 180)
            pre['expected_error_code'] = PRE_PROBE_EXPECTED
            self._probes['before_activation'] = pre
            self._save_probes()
            from caesrbench.agentpod.backend import expected_agent_uid
            if (pre.get('rc') != 0 or pre.get('ok') is not False or pre.get('error_code') != PRE_PROBE_EXPECTED
                    or pre.get('uid') != expected_agent_uid(self.kube)):
                raise RuntimeError(f'pre-activation SDK call from the agent Pod did not get '
                                   f'{PRE_PROBE_EXPECTED}: {pre}')
        self._probe_env = env
        return {'agent_sdk_probe_before_activation': pre}

    def _activate(self, deadline_epoch: float) -> dict:
        """``__harbor_prepare`` then ``__activate`` (blocking; see the module text). Raises when the
        session deadline has passed or the server refuses either call."""
        t_send = time.time()
        m0 = time.monotonic()
        prep = self.control(dict(self.identity, op='__harbor_prepare'))
        prep_ms = round((time.monotonic() - m0) * 1000, 1)
        if prep.get('ok') is not True or not isinstance(prep.get('sample'), dict):
            raise RuntimeError(f'__harbor_prepare refused: {prep.get("error")}')
        remaining, capped = activation_remaining(deadline_epoch, t_send)
        issued = int(t_send)
        request = activation_request(self.ctx, self.bridge, prep['sample'], remaining, issued)
        a0, m1 = time.time(), time.monotonic()
        act = self.control(request)
        act_ms = round((time.monotonic() - m1) * 1000, 1)
        t_reply = time.time()
        rec = {'t_send': t_send, 'session_deadline_epoch': deadline_epoch,
               'prepare_round_trip_ms': prep_ms, 'activate_round_trip_ms': act_ms,
               'remaining_at_receipt_sent': remaining, 'sim_clock_capped': capped,
               'issued_unix': issued, 'active_seconds': ACTIVE_SECONDS,
               'clock_id': request['harbor_activation']['clock']['clock_id'],
               'reply_ok': act.get('ok'), 'reply_error': act.get('error'),
               'remaining_seconds': act.get('remaining_seconds'),
               'deadline_monotonic': act.get('deadline_monotonic'),
               'reply_clock_id': act.get('clock_id'), 'host_time_at_reply': t_reply}
        if act.get('ok') is not True:
            self.info['activation'] = rec
            raise RuntimeError(f'activation refused: {act.get("error")}')
        if isinstance(act.get('remaining_seconds'), (int, float)):
            mid = (a0 + t_reply) / 2
            rec['server_minus_session_deadline_s'] = round(act['remaining_seconds'] - (deadline_epoch - mid), 4)
            rec['server_minus_session_deadline_uncertainty_s'] = round((t_reply - a0) / 2, 4)
            rec['estimate_note'] = ('remaining_seconds - (session deadline - midpoint of the activation round '
                                    'trip on the host clock); uncertainty: half that round trip')
        return rec

    async def on_clock_start(self, deadline_epoch: float) -> None:
        """Activate the server's original clock against the session deadline, start the front end's
        deadline and the periodic controller messages, then one SDK ``get_time`` from the agent Pod
        must succeed; all before returning (the agent CLI starts afterwards). A failure raises."""
        began = time.monotonic()
        self.deadline_epoch = float(deadline_epoch)
        self.info['session_deadline_epoch'] = self.deadline_epoch
        if self._probe_env is None:
            # The runner always calls before_clock first and stops the run when it fails. Starting the
            # agent against a server that was never activated would waste the whole session.
            self.info['activation'] = {'error': 'on_clock_start called before before_clock completed'}
            raise RuntimeError('simulator cannot be activated: before_clock did not complete')
        activate = True
        if activate:
            with self.run.phase('sim_activate'):
                try:
                    self.info['activation'] = await asyncio.to_thread(self._activate, self.deadline_epoch)
                except BaseException as exc:
                    self.info.setdefault('activation', {})['error'] = f'{type(exc).__name__}: {exc}'[:500]
                    self.info['clock_start_seconds'] = round(time.monotonic() - began, 3)
                    raise
            self._log('sim_activated', **{k: self.info['activation'].get(k) for k in (
                'remaining_at_receipt_sent', 'remaining_seconds', 'server_minus_session_deadline_s',
                'server_minus_session_deadline_uncertainty_s', 'sim_clock_capped')})

        async def set_deadline():
            # Remaining seconds on the host's clock at send time (no transit subtracted): the front
            # keeps them on its monotonic clock, independent of the simulator Pod's wall clock.
            def send():
                t = time.monotonic()
                remaining = self.deadline_epoch - time.time()
                r = self.control({'op': '__front_deadline', 'seconds': remaining,
                                  'deadline_epoch': self.deadline_epoch}, 60)
                return r, remaining, round((time.monotonic() - t) * 1000, 1)
            r, remaining, rtt = await asyncio.to_thread(send)
            if not r.get('ok'):
                raise RuntimeError(f'front deadline refused: {r.get("error")}')
            self.info['front_deadline'] = {**{k: r.get(k) for k in ('deadline_epoch', 'set_with_seconds_left',
                                                                     'deadline_source', 'deadline_monotonic')},
                                           'sent_seconds': round(remaining, 3), 'round_trip_ms': rtt}

        async def probes():
            t0 = time.monotonic()
            for at in self.control_probe_at:
                await asyncio.sleep(max(0.0, t0 + at - time.monotonic()))
                for req in ({'op': '__front_status'}, dict(self.identity, op='__harbor_prepare')):
                    try:
                        await asyncio.to_thread(self.control, req, 60)
                    except Exception:  # noqa: BLE001 - recorded in control_log
                        pass
        self._clock_tasks = [asyncio.create_task(set_deadline()), asyncio.create_task(probes())]
        if activate:
            try:
                with self.run.phase('sim_agent_sdk_probe'):
                    try:
                        post = await self._agent_probe(self._probe_env, SDK_PROBE, 'WB_SDK_PROBE', 'sdk_probe.py',
                                                       POST_PROBE_TIMEOUT_S)
                    except Exception as exc:  # noqa: BLE001 - recorded, then raised below
                        post = {'ok': None, 'exception': f'{type(exc).__name__}: {exc}'[:500]}
                    self._probes['after_activation'] = post
                    self._save_probes()
                    from caesrbench.agentpod.backend import expected_agent_uid
                    if post.get('rc') != 0 or post.get('ok') is not True or post.get('uid') != expected_agent_uid(self.kube):
                        raise RuntimeError(f'SDK call from the agent Pod to the simulator failed after '
                                           f'activation: {post}')
            finally:
                self.info['clock_start_seconds'] = round(time.monotonic() - began, 3)

    def validate(self, path) -> tuple[bool, str]:
        n = self.validations
        self.validations += 1
        return self.sim.validate_submission(Path(path), self.ctx['profile'], n)

    async def stop(self) -> dict:
        out: dict = {}
        run = self.run
        if self._setup is not None and not self._setup.done():
            self._setup.cancel()
        for t in self._clock_tasks:
            if t.done():
                if not t.cancelled() and t.exception() is not None:
                    out.setdefault('clock_task_errors', []).append(str(t.exception())[:300])
            else:
                t.cancel()
        if self.sim is not None and self.identity is not None:
            try:
                term = await asyncio.to_thread(self.control, dict(self.identity, op='__terminate', reason='finish'))
                self.info['terminal'] = term.get('terminal')
            except Exception as exc:  # noqa: BLE001
                out['terminate_error'] = str(exc)[:300]
        if self.sim is not None:
            try:   # retries, then file by file: a file still being rewritten loses only itself
                out['collected'] = await asyncio.to_thread(
                    self.sim.collect, run.run_dir / 'simulator', attempts=sim_pod.STOP_COLLECT_ATTEMPTS,
                    retry_wait=sim_pod.COLLECT_RETRY_WAIT, per_file=True,
                    time_limit=sim_pod.STOP_COLLECT_TIME_LIMIT)
            except Exception as exc:  # noqa: BLE001
                out['collect_error'] = str(exc)[:500]
            report = getattr(self.sim, 'collect_report', None)
            if isinstance(report, dict) and (report.get('method') != 'tar' or report.get('tar_attempts', 1) > 1):
                out['collect_report'] = report   # only when the first archive attempt failed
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
        earlier = await self._earlier_attempts_gone() if self._earlier else {}
        if earlier:
            out['earlier_attempts_gone'] = earlier
            out.setdefault('confirmed_gone_by_uid', {}).update(earlier)
        # Sweep: a simulator Pod/PVC whose create was interrupted (no UID recorded) by name, and
        # objects with the run's label AND this companion's name prefix; deleted by UID, confirmed gone.
        swept = None
        if run is not None and self.intents.records:
            swept = out['sweep'] = await sweep_mod.sweep(
                self.kube, self.intents, label_key=getattr(run, 'label_key', 'caesrbench-agentpod-run'),
                label_values=[run.run_id], prefix=f'{podspec.NAME_PREFIX}{run.run_id}-sim')
        out['all_gone'] = bool(out.get('pod_gone', self.uid is None) and out.get('pvc_gone', self.uid is None)
                               and all(earlier.values()) and (swept is None or swept['clean']))
        self.info['cleanup'] = out
        return out

    def evidence(self) -> dict:
        rec = self.run.run_dir / 'simulator' / 'front' / 'interactions.jsonl' if self.run else None
        if rec is not None and rec.is_file():
            rows = []
            for line in rec.read_text().splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
            self.info['interactions'] = interaction_stats(rows, self.deadline_epoch)
        self.info['front_clock_vs_host'] = front_status_consistency(self.control_log, self.deadline_epoch)
        self.info['controller_messages'] = self.control_log
        self.info['validations'] = self.validations
        return self.info
