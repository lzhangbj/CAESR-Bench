"""The standing D12 rehearsal-target Pod as a runner companion (D12.1-D12.5).

Old harness: ``test_submission`` froze the program and ran it with a fresh target unit against
parameters chosen by the agent. Here one trusted target Pod (no egress, uid 1000, fresh per run,
**no hidden case**) stands next to the agent's Pod for the whole development phase; it runs the
release's unmodified ``target_worker.py`` once per rehearsal session, driven by the session front
:mod:`c4_target_session` (an extension of :mod:`c4_target_front`). The agent opens sessions with
``target-session`` and runs its own program in its own container against them.

Same bring-up as :class:`c4_target.C4TargetCompanion` (start_offline_pod, the original public
package, runtime, Blender, CUDA seed, launchers, warm-up, UID recording), but no
``target_prepare`` and no private case: the worker (its release path and sha256 from the
release's own ``c4_d12.FACTS`` via ``c4_entry.py d12_info``), both front files and the config
are put into ``/work/.front`` (0700) and ``/work``; the front starts idle.

* ``before_clock(env)``: from the agent Pod as uid 1000, ``target-session status`` must answer
  ``ok`` with no session open, and the override ``FileClient().get_time()`` must answer
  ``no_session`` (network client reached the front).
* ``on_clock_start``: inherited (``set_deadline`` with the conservative remaining seconds).
* ``stop(ended_by=None)``: inherited flow; ``control close`` closes any open session; the copy-out
  takes ``/work/sessions/`` (bounded, no links), the interaction log and the front's log tails
  into ``<run_dir>/c4_target/files``; Pod and PVCs deleted and confirmed by UID.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import shlex
import time
from pathlib import Path

from caesrbench.agentpod import podspec
from caesrbench.agentpod.evaluate_common import Phases, copy_out, start_offline_pod
from caesrbench.agentpod.tasks import c4_host
from caesrbench.agentpod.tasks.c4_target import (COLLECT, COPY_MAX_BYTES, FRONT_DIR, FRONT_SOURCE, PORT, TAIL_BYTES,
                                                 C4TargetCompanion, _sha, endpoint, endpoint_mount)

SESSION_SOURCE = Path(__file__).resolve().parent / 'c4_target_session.py'
SESSION_PY = f'{FRONT_DIR}/c4_target_session.py'
FRONT_PY = f'{FRONT_DIR}/c4_target_front.py'
FRONT_CONFIG = f'{FRONT_DIR}/config.json'
LAUNCHER = '/opt/caesrbench/runtime/bin/python3'
SESSIONS_DIR = '/work/sessions'
SESSIONS_MAX_BYTES = 256 << 20
SESSIONS_MAX_ENTRIES = 20000
FEEDBACK_KEYS = ('ok', 'session', 'state', 'ended_by', 'actions', 'resets', 'cost', 'wall_seconds', 'seconds')
STATUS_KEYS = ('ready', 'worker_alive', 'closed', 'target_closed', 'infrastructure_failure', 'deadline_set',
               'seconds_left', 'counters', 'session_counters', 'state', 'session', 'sessions', 'ended_by',
               'max_sessions')
RPC_LOG_KEYS = {'time', 'request_bytes', 'request_sha256', 'request_id', 'op', 'outcome', 'response_bytes',
                'wait_s', 'remaining_s_before', 'remaining_s_after', 'seconds_left', 'session', 'reply_ok',
                'reply_error'}
SESSION_LOG_KEYS = {'time', 'kind', 'op', 'outcome', 'session', 'wait_s', 'seconds_requested', 'parameters'}

# Runs in the agent container as uid 1000: target-session status and one SDK call (no session open).
PROBE = r'''
import importlib, json, os, subprocess, sys, time
out = {'uid': os.getuid()}
t = time.monotonic()
r = subprocess.run(['/opt/caesrbench/runtime/bin/target-session', 'status'], capture_output=True, timeout=120)
try:
    out['status'] = json.loads(r.stdout.decode().strip().splitlines()[-1])
except (ValueError, IndexError):
    out['status'] = {'unparsed': (r.stdout + r.stderr).decode(errors='replace')[-300:]}
out['status_rc'] = r.returncode
try:
    module = importlib.import_module(sys.argv[1])
    reply = module.FileClient(timeout=60).get_time()
    out['sdk'] = {k: reply.get(k) for k in ('ok', 'error')}
    out['sdk_keys'] = sorted(reply)
    out['network_client'] = hasattr(module, 'ENDPOINT')
except Exception as e:
    out['sdk'] = {'exception': type(e).__name__ + ': ' + str(e)[:300]}
out['ms'] = round((time.monotonic() - t) * 1000, 1)
print('WB_D12_PROBE=' + json.dumps(out, sort_keys=True, default=str))
'''


def session_config(task_id: str, public_token: str, control_token: str, *, max_sessions=None, mode=None) -> dict:
    cfg = {'host': '0.0.0.0', 'port': PORT, 'work_dir': '/work', 'log_dir': FRONT_DIR, 'check_digest': True,
           'public_token': public_token, 'control_token': control_token, 'task_id': task_id,
           'sessions_dir': SESSIONS_DIR, 'max_sessions': max_sessions,
           'worker_argv': [LAUNCHER, '/work/target_worker.py'],
           'param_argv': [LAUNCHER, '-I', '-B', SESSION_PY, 'params', '--src', '/public/src', '--task', task_id]}
    if mode is not None:          # 'case' (one hidden evaluation case, c4_d12_eval)
        cfg['mode'] = mode
    return cfg


def log_stats(rows: list, extra_keys=()) -> dict:
    """Counts of the front's ``interactions.jsonl`` (RPC rows and session rows), body-free check;
    ``extra_keys``: further allowed RPC-row keys (case mode: ``reason``, ``relay_protocol``)."""
    rpc = [r for r in rows if r.get('kind') != 'session']
    sess = [r for r in rows if r.get('kind') == 'session']
    out = {'rows': len(rows), 'rpc_rows': len(rpc), 'session_rows': len(sess), 'rpc_ops': {}, 'rpc_outcomes': {},
           'session_ops': {}, 'unexpected_keys': []}
    extra = set()
    for r in rpc:
        out['rpc_ops'][str(r.get('op', '<none>'))] = out['rpc_ops'].get(str(r.get('op', '<none>')), 0) + 1
        out['rpc_outcomes'][str(r.get('outcome'))] = out['rpc_outcomes'].get(str(r.get('outcome')), 0) + 1
        extra |= set(r) - RPC_LOG_KEYS - set(extra_keys)
    for r in sess:
        key = f'{r.get("op")}:{r.get("outcome")}'
        out['session_ops'][key] = out['session_ops'].get(key, 0) + 1
        extra |= set(r) - SESSION_LOG_KEYS
    out['unexpected_keys'] = sorted(extra)
    timed = [r for r in rpc if isinstance(r.get('remaining_s_after'), (int, float))
             and isinstance(r.get('seconds_left'), (int, float))]
    out['remaining_checked'] = len(timed)
    out['remaining_above_left'] = sum(1 for r in timed if r['remaining_s_after'] > r['seconds_left'] + 1e-3)
    return out


class C4RehearsalCompanion(C4TargetCompanion):
    name = 'c4-rehearsal-target'
    rpc_log_extra_keys = ()       # case mode (c4_d12_eval.D12CaseTarget): invalid-request reasons

    def __init__(self, task_id: str, run_ctx=None, *, ready_timeout_sec: float = 120, max_sessions=None):
        # C4TargetCompanion.__init__ accepts D11 tasks only; same attributes (to merge later).
        from caesrbench.agentpod.tasks import d12
        if task_id not in d12.MODULES:
            raise ValueError(f'not a D12 task: {task_id}')
        self.task_id, self.module = task_id, d12.MODULES[task_id]
        self.run_ctx = run_ctx
        self.ready_timeout_sec = ready_timeout_sec
        self.max_sessions = max_sessions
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
        self.info: dict = {'task_id': task_id, 'module': self.module, 'port': PORT, 'faults': self.faults,
                           'hidden_case': False, 'max_sessions': max_sessions}
        self.mode = None              # subclasses set 'case' (session front case mode)

    async def _stage_extra(self) -> None:
        """Hook after the front config is staged, before the front starts."""

    async def control(self, op: str, args: dict | None = None, timeout: int = 60) -> dict:
        """One session-front control operation in the target Pod (token from the config file).
        ``close`` may drain an open session: long timeouts (to merge later: FRONT_PY parameter)."""
        if op == 'close':
            timeout = max(timeout, 960)
        t = time.monotonic()
        cmd = (f'python3 -I {SESSION_PY} control --config {FRONT_CONFIG} --timeout {max(10, timeout - 30)} '
               f'{shlex.quote(op)}')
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
        row.update({k: reply[k] for k in ('ok', 'error', 'seconds_left', 'deadline_set', 'closed', 'state',
                                          'sessions') if k in reply})
        if isinstance(reply.get('finalized'), dict):
            row['finalized'] = {k: reply['finalized'].get(k) for k in FEEDBACK_KEYS}
        self.info.setdefault('control_log', []).append(row)
        self._log('control', **row)
        return out

    # ------------------------------------------------------------------ start
    async def start(self, run) -> list:
        from caesrbench.agentpod.tasks import d11, d12
        from caesrbench.agentpod.tasks.c4_release import release
        self.run, self.kube = run, run.kube
        self.dir = Path(run.run_dir) / 'c4_target'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ph = Phases(self.dir)
        self.uids = run.uids.setdefault('c4_target', {})
        rel = release(self.task_id)
        self.rel = rel
        with run.phase('c4_target_release_info'):
            out = await asyncio.to_thread(c4_host.run_entry, rel, 'd12_info',
                                          {'release': str(rel.root), 'task_id': self.task_id,
                                           'parameters_list': [None]}, self.dir / 'info_call', timeout=300)
            out.pop('host_call', None)
            worker = Path(out['worker'])
            if (out['worker_relative'] != d12.WORKERS[self.task_id] or worker.is_symlink() or not worker.is_file()
                    or worker != rel.root / d12.WORKERS[self.task_id]
                    or _sha(worker.read_bytes()) != out['worker_sha256']):
                raise RuntimeError(f'D12 target worker differs from the release: {out["worker_relative"]}')
            if not out['outcomes'] or out['outcomes'][0].get('ok') is not True:
                raise RuntimeError('the release refuses its own original parameters')
            self.prepared = {'worker': str(worker), 'worker_sha256': out['worker_sha256'],
                             'worker_relative': out['worker_relative'], 'original_parameters': out['original']}
            self.info['prepare'] = dict(self.prepared)
        self.info['front_sha256'] = _sha(FRONT_SOURCE.read_bytes())
        self.info['session_front_sha256'] = _sha(SESSION_SOURCE.read_bytes())
        host = self.dir / 'host'
        materials = [*d11.base_materials(rel, overrides=None),
                     *d12.prepare_runtime(host / 'runtime', self.task_id, names=('python', 'python3'))]
        d11.check_material_sources(rel, materials)
        self.info['materials'] = sorted(m.target for m in materials)
        mounts = [m.mount(host) for m in materials]
        name = f'{podspec.NAME_PREFIX}{run.run_id}-target'
        self.label_run = f'{run.run_id}-tgt'
        self.info['pod'] = {'name': name, 'label_run_id': self.label_run}
        self._pod_task = asyncio.create_task(start_offline_pod(
            name=name, order_id=run.order_id, run_id=self.label_run, mounts=mounts,
            materials_size=d11.resources().materials_size, kube=self.kube, ph=self.ph, uids=self.uids,
            start_timeout_sec=run.start_timeout_sec, active_deadline_seconds=run.active_deadline_seconds,
            env_holder=self.holder, env=dict(d11.ENV), material_scope='development',   # no HF pull
            queue_group=getattr(run, 'queue_group', None),
            ports=[PORT],   # as the D11 target: the listening port (Docker gives the Pod its own network and IP)
            **d11.resources().pod_kwargs()))
        with run.phase('c4_target_pod_ip'):
            self.ip = await self._wait_ip(name, run.start_timeout_sec)
        self.info['pod']['ip'] = self.ip
        self.mounts = [endpoint_mount(Path(run.run_dir) / 'host', endpoint(self.ip, self.public_token))]
        self._setup = asyncio.create_task(self._setup_target())
        return [(self.ip, PORT)]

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
        with self.ph.phase('stage'):
            prep = self.prepared
            await self._sh(f'mkdir -m 700 -p {FRONT_DIR} && chmod 700 {FRONT_DIR}', timeout=60)
            await self.env.put_file_bytes('/work/target_worker.py', Path(prep['worker']).read_bytes(), mode=0o644)
            await self.env.put_file_bytes(FRONT_PY, FRONT_SOURCE.read_bytes(), mode=0o644)
            await self.env.put_file_bytes(SESSION_PY, SESSION_SOURCE.read_bytes(), mode=0o644)
            await self.env.put_file_bytes(FRONT_CONFIG, json.dumps(session_config(
                self.task_id, self.public_token, self.control_token, max_sessions=self.max_sessions,
                mode=self.mode)).encode(), mode=0o600)
            await self._stage_extra()
            r = await self._sh(f'stat -c "%a %u %n" {FRONT_DIR} {FRONT_CONFIG}; '
                               f'sha256sum /work/target_worker.py {FRONT_PY} {SESSION_PY}', timeout=60)
            lines = (r.stdout or '').splitlines()
            self.info['staged'] = lines
            sums = {l.split()[1]: l.split()[0] for l in lines if len(l.split()) == 2 and len(l.split()[0]) == 64}
            want = {'/work/target_worker.py': prep['worker_sha256'], FRONT_PY: self.info['front_sha256'],
                    SESSION_PY: self.info['session_front_sha256']}
            modes = {l.split()[2]: int(l.split()[0], 8) & 0o777 for l in lines
                     if len(l.split()) == 3 and l.split()[0].isdigit()}      # e.g. '2700': setgid volume
            if (any(sums.get(k) != v for k, v in want.items())
                    or modes.get(FRONT_CONFIG) != 0o600 or modes.get(FRONT_DIR) != 0o700):
                raise RuntimeError(f'staged target files differ: {lines}')
        with self.ph.phase('front_start'):
            self.front_exec = await self.env.start_detached(
                f'exec python3 -I {SESSION_PY} serve --config {FRONT_CONFIG}', cwd=FRONT_DIR)
            self.info['front_exec'] = self.front_exec
            t = time.monotonic()
            while True:
                st = await self.control('status', timeout=60)
                reply = st.get('reply') or {}
                if st.get('status') == 200 and reply.get('ok'):
                    self.info['status_at_start'] = {k: reply.get(k) for k in STATUS_KEYS}
                    if reply.get('state') != 'idle' or reply.get('sessions') != 0:
                        raise RuntimeError(f'session front not idle at start: {reply.get("state")}')
                    break
                done = await self.env.poll_detached(self.front_exec)
                if done is not None:
                    raise RuntimeError(f'session front exited (rc={done.return_code}): {(done.stderr or "")[-500:]}')
                if time.monotonic() - t > self.ready_timeout_sec:
                    raise TimeoutError(f'session front did not answer control status within {self.ready_timeout_sec} s')
                await asyncio.sleep(1)
        self.info['setup_seconds'] = round(time.monotonic() - t0, 3)
        self._log('ready', setup_seconds=self.info['setup_seconds'])

    # ------------------------------------------------------------------ before the clock
    async def before_clock(self, env) -> dict:
        from caesrbench.agentpod.tasks import d12
        with self.run.phase('c4_target_wait_setup'):
            await self._setup
        with self.run.phase('c4_target_agent_probe'):
            await env.put_file_bytes('/work/.wb-probe/c4_d12_probe.py', PROBE.encode())
            r = await env.exec(f'python3 /work/.wb-probe/c4_d12_probe.py {d12.CLIENT_MODULES[self.task_id]}; rc=$?; '
                               'rm -rf /work/.wb-probe; exit $rc', cwd='/work', timeout_sec=300)
            probe = {'rc': r.return_code, 'stderr': (r.stderr or '')[-800:]}
            for line in (r.stdout or '').splitlines():
                if line.startswith('WB_D12_PROBE='):
                    probe.update(json.loads(line[len('WB_D12_PROBE='):]))
            self.info['agent_probe'] = probe
            (self.dir / 'agent_probe.json').write_text(json.dumps(probe, indent=2, sort_keys=True))
            status = probe.get('status') or {}
            from caesrbench.agentpod.backend import expected_agent_uid
            if (r.return_code != 0 or probe.get('uid') != expected_agent_uid(self.kube) or probe.get('status_rc') != 0
                    or status.get('ok') is not True or status.get('state') != 'idle' or status.get('session') is not None
                    or probe.get('sdk') != {'ok': False, 'error': 'no_session'} or not probe.get('network_client')):
                raise RuntimeError(f'agent Pod probe of the rehearsal target failed: {probe}')
        return {'agent_probe': probe}

    # ------------------------------------------------------------------ stop helpers
    async def _worker_state(self) -> dict:
        """The worker is owned by the session front; report its view."""
        st = await self.control('status', timeout=60)
        reply = st.get('reply') if isinstance(st.get('reply'), dict) else {}
        return {'state': 'front_managed', 'front_answered': st.get('status') == 200,
                'session_state': reply.get('state'), 'worker_alive': reply.get('worker_alive')}

    async def _collect(self) -> dict:
        root = '/work/.caesrbench/exec'
        plan = [['interactions.jsonl', f'{FRONT_DIR}/interactions.jsonl', 64 << 20, False]]
        if self.front_exec:
            plan += [['front.stdout.tail', f'{root}/{self.front_exec}/stdout', TAIL_BYTES, True],
                     ['front.stderr.tail', f'{root}/{self.front_exec}/stderr', TAIL_BYTES, True]]
        await self.env.put_file_bytes('/work/.wb-collect.py', COLLECT.encode())
        r = await self._sh(f'python3 -I /work/.wb-collect.py {shlex.quote(json.dumps(plan))}', timeout=300)
        found = {}
        for line in (r.stdout or '').splitlines():
            if line.startswith('WB_COLLECT='):
                found = json.loads(line[len('WB_COLLECT='):])
        got = await copy_out(self.env, '/work', ['.collect/'], self.dir / 'files', max_bytes=COPY_MAX_BYTES,
                             max_entries=64)
        r = await self._sh(f'[ -d {SESSIONS_DIR} ] && echo WB_HAVE_SESSIONS; true', timeout=60)
        if 'WB_HAVE_SESSIONS' in (r.stdout or ''):
            got.update(await copy_out(self.env, '/work', ['sessions/'], self.dir / 'files',
                                      max_bytes=SESSIONS_MAX_BYTES, max_entries=SESSIONS_MAX_ENTRIES))
        self.info['collected'] = found
        self.info['infrastructure_failure'] = False      # per-session failures are session feedback
        return {'found': found, 'copied': got}

    # ------------------------------------------------------------------ evidence
    def evidence(self) -> dict:
        info = self.info
        files = (self.dir / 'files') if self.dir is not None else None
        log = files / '.collect' / 'interactions.jsonl' if files is not None else None
        if log is not None and log.is_file():
            rows = []
            for line in log.read_text(errors='replace').splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
            info['interactions'] = log_stats(rows, self.rpc_log_extra_keys)
        sessions = []
        bad_keys = []
        if files is not None and (files / 'sessions').is_dir():
            for d in sorted((files / 'sessions').iterdir(), key=lambda p: (len(p.name), p.name)):
                try:
                    fb = json.loads((d / 'feedback.json').read_text())
                except (OSError, ValueError):
                    sessions.append({'session': d.name, 'feedback': None})
                    continue
                bad_keys += sorted(set(fb) - set(FEEDBACK_KEYS))
                sessions.append({'session': d.name, 'feedback': fb, 'files': sorted(p.name for p in d.iterdir())})
        info['sessions'] = sessions
        info['session_ended_by'] = [((s.get('feedback') or {}).get('ended_by')) for s in sessions]
        info['feedback_unexpected_keys'] = sorted(set(bad_keys))
        status = info.get('status_at_stop') or {}
        valid = (info.get('setup_error') is None and self.env is not None and status.get('ready') is True
                 and self._clock_valid(files) and not self.faults and not bad_keys
                 and not (info.get('interactions') or {}).get('unexpected_keys'))
        info['target_valid'] = bool(valid)
        info['control_token_on_host'] = False
        return info

    def _clock_valid(self, files) -> bool:
        """Development mode: the development deadline was set (case mode overrides)."""
        return self.deadline_set_at is not None
