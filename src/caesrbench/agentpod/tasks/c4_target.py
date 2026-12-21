"""The standing C4 hidden-target Pod as a runner companion (D11.1-D11.5).

Old harness: the release's unmodified ``target_worker.py`` ran in a second sandbox unit and
the controller host relayed request/response files (release ``harbor/tasks/c4_d11.py``).
Here the trusted target Pod (no egress, uid 1000, fresh per run) runs the same worker plus
the network front end :mod:`c4_target_front`, which turns one HTTP request into one mailbox
exchange; the agent's override ``file_client.py`` reaches it directly at
``/opt/caesrbench/sim/endpoint.json`` = ``{"url": "http://<ip>:7443/<public_token>/rpc"}``.

Companion contract (:mod:`caesrbench.agentpod.runner`):

* ``start(run)``: host ``target_prepare`` (release code: validate and bind the private case)
  into ``<run_dir>/c4_target/private/`` (0700); create the target Pod with
  :func:`evaluate_common.start_offline_pod`; return ``[(pod_ip, 7443)]`` as soon as the IP is
  known. In the background: warm-up (``c4_d10_warmup.py``), ``private_target.json`` (0600) and
  the worker into ``/work``, worker started detached (``--seconds`` = session + 1800 s slack +
  the agent Pod's start wait + its load-slot wait allowance, :func:`worker_seconds`; the target
  Pod's deadline covers its setup plus that, :func:`clock_plan`; the gateways accept any positive
  finite value), ``target_ready.json`` awaited (900 s), front
  end and its config (two fresh tokens) under ``/work/.front/`` (0700), ``control status``.
* ``mounts``: the generated endpoint file for the agent Pod.
* ``before_clock(env)``: setup finished; one SDK ``get_time`` from the agent Pod as uid 1000.
* ``on_clock_start(deadline_epoch)``: ``control set_deadline`` (retried; failure is recorded
  as a run-invalidating fault).
* ``stop(ended_by=None)``: records ``ended_by`` and whether the runner confirmed the agent's
  processes ended (``agent_processes_before_companion_stop``); ``control status`` + ``close``, bounded no-link copy-out of the target files and
  log tails into ``<run_dir>/c4_target/``, deletion confirmed by UID (Pod and PVCs).
* ``evidence()``, ``secret_values()`` (the control token, which never touches the host disk).

Private material (case, binding snapshot, control token, worker) goes only to the target Pod
and ``<run_dir>/c4_target/private/``; tokens reach in-Pod commands only through files.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import secrets
import shlex
import time
import traceback
from pathlib import Path

from caesrbench.agentpod import load_slots, podspec
from caesrbench.agentpod.evaluate_common import (Phases, PodStartFailed, copy_out, load_slot_extension_sec, pod_ip,
                                                 start_offline_pod, stop_pod)
from caesrbench.agentpod.runtime_layout import Mount, Source
from caesrbench.agentpod.tasks import c4_host

FRONT_SOURCE = Path(__file__).resolve().parent / 'c4_target_front.py'
PORT = 7443
ENDPOINT_DIR = '/opt/caesrbench/sim'
FRONT_DIR = '/work/.front'
FRONT_CONFIG = f'{FRONT_DIR}/config.json'
FRONT_PY = f'{FRONT_DIR}/c4_target_front.py'
WORKER_PID = f'{FRONT_DIR}/worker.pid'
WORKER_SLACK_SEC = 1800
AGENT_LOADS = 1           # agent-Pod loads that may wait for a load slot after the worker starts (D11: no warm-up retries)
READY_TIMEOUT_SEC = 900
POD_READY_SEC = 900       # AgentPodEnvironment ready_timeout_sec in start_offline_pod
WARMUP_SEC = 1200         # the warm-up exec timeout in _setup_target
STAGE_SEC = 300           # id check, staging and their checks (each exec at most 60 s)
COPY_MAX_BYTES = 96 << 20
TAIL_BYTES = 256 << 10
STATUS_KEYS = ('ready', 'worker_alive', 'closed', 'target_closed', 'infrastructure_failure', 'deadline_set',
               'seconds_left', 'counters')
LOG_ALLOWED_KEYS = {'time', 'request_bytes', 'request_sha256', 'request_id', 'op', 'outcome', 'response_bytes',
                    'wait_s', 'remaining_s_before', 'remaining_s_after', 'seconds_left', 'reply_ok', 'reply_error'}

# Runs in the target Pod: bounded, no-link copies of the target files and log tails into /work/.collect.
COLLECT = r'''
import json, os, stat, sys
plan, out = json.loads(sys.argv[1]), '/work/.collect'
os.makedirs(out, exist_ok=True)
found = {}
for name, path, limit, tail in plan:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        found[name] = type(e).__name__
        continue
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            found[name] = 'not a regular file'
            continue
        if tail and st.st_size > limit:
            f.seek(st.st_size - limit)
        data = f.read(limit + 1)
    truncated = len(data) > limit or (tail and st.st_size > limit)
    with open(os.path.join(out, name), 'wb') as g:
        g.write(data[:limit])
    found[name] = {'bytes': st.st_size, 'copied': min(len(data), limit), 'truncated': bool(truncated)}
print('WB_COLLECT=' + json.dumps(found, sort_keys=True))
'''

# Runs in the agent container as uid 1000 with the task's launcher and the override FileClient.
SDK_PROBE = r'''
import importlib, json, os, sys, time
t = time.monotonic()
try:
    module = importlib.import_module('caesrbench.tasks.%s.file_client' % sys.argv[1])
    r = module.FileClient(timeout=60).get_time()
    out = {'ok': r.get('ok'), 'error': r.get('error'), 'keys': sorted(r), 'remaining_s': r.get('remaining_s'),
           'network_client': hasattr(module, 'ENDPOINT'), 'module_file': module.__file__}
except Exception as e:
    out = {'ok': False, 'exception': type(e).__name__ + ': ' + str(e)[:300]}
out['ms'] = round((time.monotonic() - t) * 1000, 1)
out['uid'] = os.getuid()
print('WB_SDK_PROBE=' + json.dumps(out, sort_keys=True, default=str))
'''


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def worker_seconds(session_seconds: float, load_slot_allowance_sec: float | None = None, *,
                   start_wait_sec: float = 0.0, agent_loads: int = AGENT_LOADS) -> float:
    """The worker's own ``--seconds``: session + slack + the time the agent Pod may still take to
    become ready after the worker started: its start wait (``start_wait_sec``, the run's
    ``start_timeout_sec``) plus one load-slot wait allowance per agent-Pod load
    (:func:`evaluate_common.load_slot_extension_sec`, the same quantity the runner adds to the Pod
    deadlines; ``load_slot_allowance_sec`` None: :func:`load_slots.slot_wait_allowance_sec`, i.e.
    ``$CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC`` or 7200 s). The five gateways
    (``Gateway(seconds=...)``) accept any positive finite value and the workers pass it through, so
    there is no cap to apply; the front end enforces the real session deadline (``set_deadline``
    at the clock start, every ``remaining_s`` clamped to it), so a longer worker clock gives the
    agent no more time. :meth:`C4TargetCompanion.before_clock` still refuses to start the clock
    when the worker has less than the session left."""
    return (float(session_seconds) + WORKER_SLACK_SEC + float(start_wait_sec)
            + load_slot_extension_sec(agent_loads, load_slot_allowance_sec))


def target_pod_deadline_sec(run_deadline_sec: int, worker_secs: float, start_timeout_sec: float) -> int:
    """``active_deadline_seconds`` for the target Pod (before :func:`start_offline_pod` adds the
    target's own load-slot allowance): the runner's companion deadline, raised if needed so that it
    covers the target's setup up to the worker start (:func:`target_setup_sec`) plus the worker's
    clock."""
    return max(int(run_deadline_sec), int(math.ceil(target_setup_sec(start_timeout_sec) + float(worker_secs))))


def target_setup_sec(start_timeout_sec: float) -> float:
    """Upper bound of the target Pod's time from its start to the worker start, its own load-slot
    wait excluded (that one is added by :func:`start_offline_pod`): loader start wait and loading
    (``2 * start_timeout_sec``), Pod readiness, warm-up, staging and the worker's readiness wait."""
    return 2 * float(start_timeout_sec) + POD_READY_SEC + WARMUP_SEC + STAGE_SEC + READY_TIMEOUT_SEC


def clock_plan(run, load_slot_allowance_sec: float | None = None) -> dict:
    """The worker's ``--seconds`` and the target Pod's deadline for one run (``run``: the runner's
    :class:`RunContext`). The load-slot allowance is resolved once here (None: the configured one,
    as the runner's ``lifetime_limits``) and used for both."""
    slot = load_slots.slot_wait_allowance_sec(load_slot_allowance_sec)
    secs = worker_seconds(run.seconds, slot, start_wait_sec=run.start_timeout_sec)
    deadline = target_pod_deadline_sec(run.active_deadline_seconds, secs, run.start_timeout_sec)
    return {'worker_seconds': secs, 'session_seconds': float(run.seconds), 'slack_sec': WORKER_SLACK_SEC,
            'start_wait_sec': float(run.start_timeout_sec), 'load_slot_wait_allowance_sec': slot,
            'agent_loads': AGENT_LOADS, 'setup_sec': target_setup_sec(run.start_timeout_sec),
            'run_companion_deadline_sec': int(run.active_deadline_seconds), 'pod_deadline_sec': deadline,
            'pod_deadline_extended': deadline > int(run.active_deadline_seconds)}


def front_config(public_token: str, control_token: str) -> dict:
    return {'host': '0.0.0.0', 'port': PORT, 'work_dir': '/work', 'log_dir': FRONT_DIR,
            'worker_pid_file': WORKER_PID, 'check_digest': True,
            'public_token': public_token, 'control_token': control_token}


def endpoint(ip: str, public_token: str) -> dict:
    return {'url': f'http://{ip}:{PORT}/{public_token}/rpc'}


def endpoint_mount(host_dir: Path, data: dict) -> Mount:
    """``/opt/caesrbench/sim/endpoint.json`` in the agent Pod (generated per run)."""
    d = Path(host_dir) / 'c4_target_endpoint'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'endpoint.json').write_text(json.dumps(data))
    return Mount('c4-target-endpoint', ENDPOINT_DIR, True, (Source('dir', d),))


def interaction_stats(rows: list) -> dict:
    """Counts from the front's ``interactions.jsonl``; body-free check; ``remaining_s`` in replies
    against the front's own seconds left (monotonic clock of the target Pod, no wall clock)."""
    ops, outcomes = {}, {}
    extra_keys = set()
    for r in rows:      # string keys only: evidence is written with sort_keys
        op, outcome = str(r.get('op', '<none>')), str(r.get('outcome', '<none>'))
        ops[op] = ops.get(op, 0) + 1
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        extra_keys |= set(r) - LOG_ALLOWED_KEYS
    out = {'rows': len(rows), 'ops': ops, 'outcomes': outcomes, 'unexpected_keys': sorted(extra_keys)}
    timed = [r for r in rows if isinstance(r.get('remaining_s_after'), (int, float))
             and isinstance(r.get('seconds_left'), (int, float))]
    out['remaining_checked'] = len(timed)
    out['remaining_above_session_left'] = sum(1 for r in timed if r['remaining_s_after'] > r['seconds_left'] + 1e-3)
    out['rows_before_deadline_set'] = sum(1 for r in rows if r.get('seconds_left') is None)
    return out


class C4TargetCompanion:
    name = 'c4-target'

    def __init__(self, task_id: str, run_ctx=None, *, ready_timeout_sec: float = READY_TIMEOUT_SEC):
        from caesrbench.agentpod.tasks import d11
        if task_id not in d11.MODULES:
            raise ValueError(f'not a D11 task: {task_id}')
        self.task_id, self.module = task_id, d11.MODULES[task_id]
        self.run_ctx = run_ctx
        self.ready_timeout_sec = ready_timeout_sec
        self.public_token, self.control_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.run = self.kube = self.env = self.ph = None
        self.dir = self.private = None
        self.ip = None
        self.mounts: list = []
        self.uids: dict = {}
        self.holder: dict = {}
        self.prepared: dict | None = None
        self.worker_exec = self.front_exec = None
        self.deadline_epoch = self.deadline_set_at = None
        self._pod_task = self._setup = None
        self._clock_task = None
        self.faults: list = []
        self.info: dict = {'task_id': task_id, 'module': self.module, 'port': PORT, 'faults': self.faults}

    # ------------------------------------------------------------------ helpers
    def secret_values(self) -> list:
        return [self.control_token]

    def _log(self, event: str, **fields):
        if self.ph is not None:
            self.ph.log(event, **fields)
        if self.run is not None:
            self.run.log(f'c4_target_{event}', **fields)

    def _fault(self, what: str):
        self.faults.append({'utc': time.time(), 'fault': what[:1000]})
        self._log('fault', fault=what[:1000])

    async def _sh(self, cmd: str, timeout: int = 120, cwd: str = '/work'):
        return await self.env.exec(cmd, cwd=cwd, timeout_sec=timeout)

    async def control(self, op: str, args: dict | None = None, timeout: int = 60) -> dict:
        """One front control operation inside the target Pod (token read from the config file)."""
        t = time.monotonic()
        cmd = f'python3 -I {FRONT_PY} control --config {FRONT_CONFIG} {shlex.quote(op)}'
        if args is not None:
            cmd += ' ' + shlex.quote(json.dumps(args))
        r = await self._sh(cmd, timeout=timeout)
        try:
            out = json.loads((r.stdout or '').strip().splitlines()[-1])
        except (ValueError, IndexError):
            out = {'status': None, 'reply': None, 'error': ((r.stdout or '') + (r.stderr or ''))[-300:]}
        row = {'op': op, 'rc': r.return_code, 'status': out.get('status'),
               'ms': round((time.monotonic() - t) * 1000, 1)}
        reply = out.get('reply') if isinstance(out.get('reply'), dict) else {}
        row.update({k: reply[k] for k in ('ok', 'error', 'seconds_left', 'deadline_set', 'closed') if k in reply})
        self.info.setdefault('control_log', []).append(row)
        self._log('control', **row)
        return out

    # ------------------------------------------------------------------ start
    async def start(self, run) -> list:
        from caesrbench.agentpod.tasks import d11
        from caesrbench.agentpod.tasks.c4_release import release
        self.run, self.kube = run, run.kube
        self.dir = Path(run.run_dir) / 'c4_target'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.private = self.dir / 'private'
        self.private.mkdir(mode=0o700, exist_ok=False)
        self.private.chmod(0o700)
        self.ph = Phases(self.dir)
        self.uids = run.uids.setdefault('c4_target', {})
        rel = release(self.task_id)
        self.rel = rel
        with run.phase('c4_target_prepare_host'):
            out = await asyncio.to_thread(c4_host.run_entry, rel, 'target_prepare',
                                          {'release': str(rel.root), 'task_id': self.task_id,
                                           'out_dir': str(self.private / 'target')},
                                          self.private / 'prepare_call', timeout=300)
            out.pop('host_call', None)
            self.prepared = out
            for key in ('private_target', 'snapshot', 'worker'):
                p = Path(out[key])
                if p.is_symlink() or not p.is_file():
                    raise RuntimeError(f'target_prepare: {key} is not a regular file')
            if _sha(Path(out['worker']).read_bytes()) != out['worker_sha256']:
                raise RuntimeError('target worker changed after target_prepare')
            self.info['prepare'] = {k: out[k] for k in ('private_target_sha256', 'snapshot_sha256', 'worker_sha256',
                                                       'worker_relative', 'private_cases_sha256', 'public_sha256')}
            self.info['prepare']['binding'] = out.get('binding')
        plan = self.info['worker_clock'] = clock_plan(run)
        self.info['worker_seconds'] = plan['worker_seconds']
        self.info['front_sha256'] = _sha(FRONT_SOURCE.read_bytes())
        host = self.dir / 'host'
        materials = [*d11.base_materials(rel, overrides=None), *d11.prepare_runtime(host / 'runtime', self.task_id)]
        d11.check_material_sources(rel, materials)
        mounts = [m.mount(host) for m in materials]
        name = f'{podspec.NAME_PREFIX}{run.run_id}-target'
        self.label_run = f'{run.run_id}-tgt'
        self.info['pod'] = {'name': name, 'label_run_id': self.label_run}
        self._pod_task = asyncio.create_task(start_offline_pod(
            name=name, order_id=run.order_id, run_id=self.label_run, mounts=mounts,
            materials_size=d11.resources().materials_size, kube=self.kube, ph=self.ph, uids=self.uids,
            start_timeout_sec=run.start_timeout_sec, active_deadline_seconds=plan['pod_deadline_sec'],
            load_slot_wait_sec=plan['load_slot_wait_allowance_sec'],
            env_holder=self.holder, env=dict(d11.ENV), material_scope='development',   # no HF pull
            queue_allowance_sec=getattr(run, 'queue_allowance_sec', None),
            queue_group=getattr(run, 'queue_group', None), ports=[PORT],
            **d11.resources().pod_kwargs()))
        with run.phase('c4_target_pod_ip'):
            self.ip = await self._wait_ip(name, run.start_timeout_sec)
        self.info['pod']['ip'] = self.ip
        self.mounts = [endpoint_mount(Path(run.run_dir) / 'host', endpoint(self.ip, self.public_token))]
        self._setup = asyncio.create_task(self._setup_target())
        return [(self.ip, PORT)]

    def _queued_s(self) -> float:
        """Seconds the target Pod (all its attempts) waited in the Kueue queue for quota, and
        for room in ``training`` or a borrow queue before a create call: finished waits are in the
        environment's ``queue_used_s`` (the next watch's ``used_sec``), so the larger of the two, plus the
        wait in progress."""
        env = self.holder.get('env')
        w = getattr(env, 'queue_watch', None)
        live = float(w.used_sec + w.queued_s) if w is not None else 0.0
        used = getattr(env, 'queue_used_s', 0.0)
        used = float(used) if isinstance(used, (int, float)) else 0.0
        fn = getattr(env, 'borrow_wait_current_s', None)
        return max(live, used) + (float(fn()) if callable(fn) else 0.0)

    def _admission_s(self) -> float:
        """Seconds the target Pod waited for host admission permits (before its create call, so
        not charged to this start wait), without the queue-attributed part of finished waits, which is
        already in :meth:`_queued_s` (the queue watch's ``used_sec``)."""
        fn = getattr(self.holder.get('env'), 'admission_wait_outside_queue_s', None)   # queue part: in _queued_s
        return float(fn()) if callable(fn) else 0.0

    async def _wait_ip(self, name: str, timeout: float) -> str:
        end = time.monotonic() + timeout
        while time.monotonic() < end + self._queued_s() + self._admission_s():   # queue and admission waits: not charged
            if self._pod_task.done():
                self._pod_task.result()          # raises PodStartFailed etc.
            env = self.holder.get('env')
            if env is not None and env.pod_uid:
                try:          # the IP exists once the sandbox runs, long before the Pod is ready
                    ip, node = await pod_ip(self.kube, env)
                except RuntimeError:
                    ip = node = None
                if ip:
                    self.info['pod'].update(uid=env.pod_uid, node=node)
                    self._log('ip', ip=ip, uid=env.pod_uid, node=node)
                    return ip
            await asyncio.sleep(3)
        raise TimeoutError(f'target Pod {name} has no IP after {timeout} s')

    async def _setup_target(self) -> None:
        run = self.run
        t0 = time.monotonic()
        with self.ph.phase('pod_ready'):
            self.env = await self._pod_task
        pod = await asyncio.to_thread(self.kube.get_pod, self.env.pod_name)
        self.info['pod'].update(uid=self.env.pod_uid, node=((pod or {}).get('spec') or {}).get('nodeName'),
                                pvcs=dict(self.env.pvc_uids))
        if run.pod_times is not None and pod:
            self.info['pod_times'] = run.pod_times(pod)
        r = await self._sh('id -u; id -g', timeout=60)
        self.info['main_container_ids'] = (r.stdout or '').split()
        from caesrbench.agentpod.backend import expected_agent_uid
        want_uid = expected_agent_uid(self.kube)
        if self.info['main_container_ids'][:1] != [str(want_uid)]:
            raise RuntimeError(f'target Pod main container is not uid {want_uid}: {r.stdout!r}')
        from caesrbench.agentpod.tasks import d11
        with self.ph.phase('warmup'):
            await self.env.put_file_bytes('/work/.wb-warmup/c4_d10_warmup.py', d11.WARMUP_SCRIPT.read_bytes())
            t = time.monotonic()
            r = await self._sh(' '.join(shlex.quote(a) for a in [*d11.WARMUP_ARGV, self.task_id])
                               + '; rc=$?; rm -rf /work/.wb-warmup; exit $rc', timeout=1200)
            (self.dir / 'warmup.log').write_text(((r.stdout or '') + '\n--- stderr\n' + (r.stderr or ''))[-200000:])
            self.info['warmup'] = {'rc': r.return_code, 'seconds': round(time.monotonic() - t, 3)}
            if r.return_code != 0:
                raise RuntimeError(f'target Pod warm-up failed (rc={r.return_code}); see c4_target/warmup.log')
        with self.ph.phase('stage_private'):
            prep = self.prepared
            await self._sh(f'mkdir -m 700 -p {FRONT_DIR} && chmod 700 {FRONT_DIR}', timeout=60)
            await self.env.put_file_bytes('/work/private_target.json', Path(prep['private_target']).read_bytes(),
                                          mode=0o600)
            await self.env.put_file_bytes('/work/target_worker.py', Path(prep['worker']).read_bytes(), mode=0o644)
            r = await self._sh('stat -c "%a %u %n" /work/private_target.json /work/target_worker.py ' + FRONT_DIR
                               + '; sha256sum /work/private_target.json /work/target_worker.py', timeout=60)
            lines = (r.stdout or '').splitlines()
            self.info['staged'] = lines
            sums = {l.split()[1]: l.split()[0] for l in lines if len(l.split()) == 2 and len(l.split()[0]) == 64}
            if (sums.get('/work/private_target.json') != prep['private_target_sha256']
                    or sums.get('/work/target_worker.py') != prep['worker_sha256']
                    or not any(l.startswith('600 ') and l.endswith('/work/private_target.json') for l in lines)):
                raise RuntimeError(f'staged target files differ from target_prepare: {lines}')
        with self.ph.phase('worker_start'):
            seconds = self.info['worker_seconds']
            self.worker_exec = await self.env.start_detached(
                f'echo $$ > {WORKER_PID}; exec python3 /work/target_worker.py --seconds {seconds:.3f}', cwd='/work')
            self.info['worker_exec'] = self.worker_exec
            self.info['worker_started_epoch'] = time.time()
            t = time.monotonic()
            while True:
                r = await self._sh('[ -f /work/target_ready.json ] && echo WB_READY; true', timeout=60)
                if 'WB_READY' in (r.stdout or ''):
                    break
                done = await self.env.poll_detached(self.worker_exec)
                if done is not None:
                    (self.dir / 'worker_start_failure.log').write_text((done.stdout or '')[-100000:] + '\n--- stderr\n'
                                                                        + (done.stderr or '')[-100000:])
                    raise RuntimeError(f'target worker exited (rc={done.return_code}) before target_ready.json; '
                                       'see c4_target/worker_start_failure.log')
                if time.monotonic() - t > self.ready_timeout_sec:
                    raise TimeoutError(f'target worker not ready after {self.ready_timeout_sec} s')
                await asyncio.sleep(2)
            self.info['readiness_seconds'] = round(time.monotonic() - t, 3)
            self.info['ready_epoch'] = time.time()
        with self.ph.phase('front_start'):
            await self.env.put_file_bytes(FRONT_PY, FRONT_SOURCE.read_bytes(), mode=0o644)
            await self.env.put_file_bytes(FRONT_CONFIG, json.dumps(front_config(self.public_token,
                                                                                self.control_token)).encode(),
                                          mode=0o600)
            self.front_exec = await self.env.start_detached(
                f'exec python3 -I {FRONT_PY} serve --config {FRONT_CONFIG}', cwd=FRONT_DIR)
            self.info['front_exec'] = self.front_exec
            t = time.monotonic()
            while True:
                st = await self.control('status', timeout=60)
                if st.get('status') == 200 and (st.get('reply') or {}).get('ok'):
                    self.info['status_at_start'] = {k: st['reply'].get(k) for k in STATUS_KEYS}
                    break
                done = await self.env.poll_detached(self.front_exec)
                if done is not None:
                    raise RuntimeError(f'front end exited (rc={done.return_code}): {(done.stderr or "")[-500:]}')
                if time.monotonic() - t > 120:
                    raise TimeoutError('front end did not answer control status within 120 s')
                await asyncio.sleep(1)
        self.info['setup_seconds'] = round(time.monotonic() - t0, 3)
        self._log('ready', setup_seconds=self.info['setup_seconds'], readiness_seconds=self.info['readiness_seconds'])

    # ------------------------------------------------------------------ before the clock
    async def before_clock(self, env) -> dict:
        with self.run.phase('c4_target_wait_setup'):
            await self._setup
        with self.run.phase('c4_target_agent_sdk_probe'):
            await env.put_file_bytes('/work/.wb-probe/c4_target_probe.py', SDK_PROBE.encode())
            r = await env.exec(f'python3 /work/.wb-probe/c4_target_probe.py {self.module}; rc=$?; '
                               'rm -rf /work/.wb-probe; exit $rc', cwd='/work', timeout_sec=180)
            probe = {'rc': r.return_code, 'stderr': (r.stderr or '')[-800:]}
            for line in (r.stdout or '').splitlines():
                if line.startswith('WB_SDK_PROBE='):
                    probe.update(json.loads(line[len('WB_SDK_PROBE='):]))
            self.info['agent_sdk_probe'] = probe
            (self.dir / 'sdk_probe.json').write_text(json.dumps(probe, indent=2, sort_keys=True))
            from caesrbench.agentpod.backend import expected_agent_uid
            if (r.return_code != 0 or probe.get('ok') is not True or probe.get('uid') != expected_agent_uid(self.kube)
                    or not probe.get('network_client')):
                raise RuntimeError(f'SDK get_time from the agent Pod to the target failed: {probe}')
            rem = probe.get('remaining_s')
            if not isinstance(rem, (int, float)) or rem < self.run.seconds:
                raise RuntimeError(f'target worker clock ({rem} s left) is shorter than the session '
                                   f'({self.run.seconds} s); refusing to start the clock')
        return {'agent_sdk_probe': probe, 'readiness_seconds': self.info.get('readiness_seconds')}

    async def on_clock_start(self, deadline_epoch: float) -> None:
        """The front gets ``remaining_s`` (host clock, computed just before the exec, minus the
        measured round trip of a ``control status`` call), never an absolute time: node clocks may differ."""
        self.deadline_epoch = float(deadline_epoch)
        self.info['session_deadline_epoch'] = self.deadline_epoch
        if await self._set_deadline(attempts=1):
            return
        self._clock_task = asyncio.create_task(self._set_deadline(attempts=4, delay=5))

    async def _set_deadline(self, attempts: int, delay: float = 0) -> bool:
        for i in range(attempts):
            if delay:
                await asyncio.sleep(delay)
            # Conservative: measure the round trip of a cheap ``control status`` first and send
            # that much less, so the front's deadline is not later than the session's.
            probe = time.time()
            try:
                await self.control('status', timeout=30)
            except Exception:  # noqa: BLE001 - only the round trip is wanted here
                pass
            sent = time.time()
            measured = max(0.0, sent - probe)
            remaining = max(0.0, self.deadline_epoch - sent - measured)
            try:
                out = await self.control('set_deadline', {'remaining_s': round(remaining, 3)}, timeout=30)
            except Exception as exc:  # noqa: BLE001 - retried, then a recorded fault
                out = {'status': None, 'error': f'{type(exc).__name__}: {exc}'[:300]}
            back = time.time()
            reply = out.get('reply') or {}
            if out.get('status') == 200 and reply.get('ok') and isinstance(reply.get('seconds_left'), (int, float)):
                self.deadline_set_at = back
                self.info['front_deadline'] = {'remaining_s_sent': round(remaining, 3),
                                               'front_seconds_left_reply': reply['seconds_left'],
                                               'status_round_trip_s': round(measured, 3),
                                               'exec_round_trip_s': round(back - sent, 3),
                                               'host_seconds_left_after': round(self.deadline_epoch - back, 3),
                                               'attempt': i + 1}
                return True
        if attempts > 1 or delay:
            self._fault('RUN INVALID: the session deadline could not be set in the target front end')
        return False

    # ------------------------------------------------------------------ stop
    async def _worker_state(self) -> dict:
        if self.env is None or not self.worker_exec:
            return {'state': 'not_started'}
        try:
            done = await self.env.poll_detached(self.worker_exec)
        except Exception as exc:  # noqa: BLE001
            return {'state': 'unknown', 'error': str(exc)[:300]}
        if done is None:
            return {'state': 'running'}
        r = await self._sh('[ -f /work/target_closed.json ] && echo WB_CLOSED; true', timeout=60)
        closed = 'WB_CLOSED' in (r.stdout or '')
        return {'state': 'exited_closed' if (done.return_code == 0 and closed) else 'died',
                'exit_code': done.return_code, 'target_closed': closed}

    def _agent_processes_record(self):
        """The runner's ``agent_processes_before_companion_stop`` record (it is logged to the run's
        ``phases.jsonl`` before any companion ``stop``; the runner does not pass it)."""
        rec = None
        try:
            for line in (Path(self.run.run_dir) / 'phases.jsonl').read_text().splitlines():
                if '"agent_processes_ended_before_companion_stop"' in line:
                    rec = json.loads(line)
        except (OSError, ValueError, AttributeError):
            return None
        return rec

    async def stop(self, ended_by=None) -> dict:
        out: dict = {}
        self.info['ended_by'] = ended_by
        rec = self._agent_processes_record()
        self.info['agent_processes_before_stop'] = (None if rec is None else
                                                    {k: rec.get(k) for k in ('remaining', 'confirmed', 'skipped',
                                                                             'error', 'utc')})
        self.info['agent_processes_confirmed_ended'] = bool(rec and rec.get('confirmed'))
        if self.dir is not None and not self.info['agent_processes_confirmed_ended']:
            self.info.setdefault('warnings', []).append(
                'AGENT PROCESSES NOT CONFIRMED ENDED before the target stop (target closed anyway)')
            self._log('agent_processes_not_confirmed', note='AGENT PROCESSES NOT CONFIRMED ENDED before the target '
                      'stop; the target is closed anyway', record=self.info['agent_processes_before_stop'])
        if self.dir is None or self.ph is None:      # start failed before anything was created
            return {'all_gone': True, 'note': 'nothing created'}
        if self._setup is not None and not self._setup.done():
            self._setup.cancel()
            await asyncio.gather(self._setup, return_exceptions=True)
        if self._setup is not None and self._setup.done() and not self._setup.cancelled() \
                and self._setup.exception() is not None:
            exc = self._setup.exception()
            self.info['setup_error'] = f'{type(exc).__name__}: {exc}'[:1000]
        if self._clock_task is not None:
            await asyncio.gather(self._clock_task, return_exceptions=True)
        if self.deadline_epoch is not None and self.deadline_set_at is None and not self.faults:
            self._fault('RUN INVALID: the session deadline could not be set in the target front end')
        if self._pod_task is not None and not self._pod_task.done():
            self._pod_task.cancel()
            await asyncio.gather(self._pod_task, return_exceptions=True)
        if self._pod_task is not None and self._pod_task.done() and not self._pod_task.cancelled():
            exc = self._pod_task.exception()
            if exc is None:
                self.env = self._pod_task.result()
            elif isinstance(exc, PodStartFailed):
                self.info['pod_start_failed'] = exc.record()
        env = self.env if self.env is not None else self.holder.get('env')
        ready = self.env is not None
        if ready:
            for step, coro in (('status', lambda: self.control('status', timeout=60)),
                               ('worker', self._worker_state),
                               ('close', lambda: self.control('close', timeout=60)),
                               ('collect', self._collect)):
                try:
                    res = await coro()
                except Exception as exc:  # noqa: BLE001 - teardown goes on
                    out[f'{step}_error'] = f'{type(exc).__name__}: {exc}'[:500]
                    continue
                if step == 'status':
                    reply = res.get('reply') if isinstance(res.get('reply'), dict) else {}
                    self.info['status_at_stop'] = {k: reply.get(k) for k in STATUS_KEYS}
                elif step == 'worker':
                    self.info['worker_at_stop'] = res
                elif step == 'collect':
                    out['collected'] = res
        if env is not None:
            with self.ph.phase('teardown'):
                c = await stop_pod(env, self.kube, self.label_run)
            out.update(c)
            self.uids.setdefault('pods', {})
            if env.pod_uid:
                self.uids['pods'][env.pod_name] = env.pod_uid
            self.uids.setdefault('pvcs', {}).update(env.pvc_uids)
            want = [f'pod/{env.pod_name}={env.pod_uid}'] if env.pod_uid else []
            want += [f'pvc/{k}={v}' for k, v in env.pvc_uids.items()]
            out['all_gone'] = bool(c.get('all_gone')) and all(c['confirmed_gone_by_uid'].get(w) for w in want)
        else:
            out['all_gone'] = True
            out['note'] = 'no target Pod was created'
        (self.dir / 'uids.json').write_text(json.dumps(self.uids, indent=2, sort_keys=True))
        self.info['cleanup'] = {k: out.get(k) for k in ('all_gone', 'confirmed_gone_by_uid', 'left_by_label')}
        try:
            (self.dir / 'evidence.json').write_text(json.dumps(self.evidence(), indent=2, sort_keys=True, default=str))
        except Exception as exc:  # noqa: BLE001 - evidence only; the cleanup result stands
            out['evidence_error'] = f'{type(exc).__name__}: {exc}'[:300]
        return out

    async def _collect(self) -> dict:
        root = '/work/.caesrbench/exec'
        plan = [['private_timings.json', '/work/private_timings.json', 16 << 20, False],
                ['infrastructure_failure.json', '/work/infrastructure_failure.json', 1 << 20, False],
                ['target_closed.json', '/work/target_closed.json', 1 << 20, False],
                ['target_ready.json', '/work/target_ready.json', 1 << 20, False],
                ['interactions.jsonl', f'{FRONT_DIR}/interactions.jsonl', 64 << 20, False]]
        for tag, eid in (('worker', self.worker_exec), ('front', self.front_exec)):
            if eid:
                plan += [[f'{tag}.stdout.tail', f'{root}/{eid}/stdout', TAIL_BYTES, True],
                         [f'{tag}.stderr.tail', f'{root}/{eid}/stderr', TAIL_BYTES, True]]
        await self.env.put_file_bytes('/work/.wb-collect.py', COLLECT.encode())
        r = await self._sh(f'python3 -I /work/.wb-collect.py {shlex.quote(json.dumps(plan))}', timeout=300)
        found = {}
        for line in (r.stdout or '').splitlines():
            if line.startswith('WB_COLLECT='):
                found = json.loads(line[len('WB_COLLECT='):])
        got = await copy_out(self.env, '/work', ['.collect/'], self.dir / 'files', max_bytes=COPY_MAX_BYTES,
                             max_entries=64)
        self.info['collected'] = found
        self.info['infrastructure_failure'] = isinstance(found.get('infrastructure_failure.json'), dict)
        return {'found': found, 'copied': got}

    # ------------------------------------------------------------------ evidence
    def evidence(self) -> dict:
        info = self.info
        files = (self.dir / 'files' / '.collect') if self.dir is not None else None
        log = files / 'interactions.jsonl' if files is not None else None
        if log is not None and log.is_file():
            rows = []
            for line in log.read_text(errors='replace').splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
            info['interactions'] = interaction_stats(rows)
        worker = (info.get('worker_at_stop') or {}).get('state')
        valid = (info.get('setup_error') is None and self.env is not None
                 and worker in ('running', 'exited_closed')
                 and info.get('infrastructure_failure') is False
                 and self.deadline_set_at is not None and not self.faults)
        info['target_valid'] = bool(valid)
        info['control_token_on_host'] = False
        return info
