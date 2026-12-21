"""C3 task wiring for the agent-in-Pod harness with a standing simulator Pod.

Inputs come from the prepared (unpublished) C3 package of one task, by default
``REC/prepared/D8/D8.3-r1``: ``task/package/{public,context.json,public_binding.json}``
and ``runtime/{payload,services,native}``. Nothing is written there.

Agent side: the public package with its ``c3_rpc.py`` replaced by the network
transport (:mod:`caesrbench.agentpod.c3.net_rpc`), the endpoint file
(``/opt/caesrbench/sim/endpoint.json``: simulator Pod IP, front port, per-run
public token), the C3 guest Python (``/opt/python`` + ``/opt/lib`` from the base
runtime, started through its own ELF loader by ``/opt/caesrbench/runtime/bin/python``).
Simulator side: :mod:`sim_pod` + :mod:`sim_front`, the original ``session server``
in its Harbor native-bridge mode (explicit ``harbor-c3-runtime-v1`` contract),
run as a companion of the shared runner (:mod:`sim_companion`).

Runner interface: ``prepare`` (agent materials except the endpoint
file, which the companion adds once the simulator Pod has an IP),
``load_materials`` (with the agent-only GPU wheels left out unless
``agent_full_python``), ``warmup``, ``instruction``, ``validate`` (delegated to the
simulator companion's original validator). ``C3Task.development_budget()`` takes
the agent resources from the package's ``budget.json`` development stage.
"""
from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import materials as mat, podspec, sim_pod
from caesrbench.agentpod.instruction import OVERRIDE_SUBMIT, SUBMITTING, SUBMITTING_SYNTAX
from caesrbench.agentpod.backend_common import KubeError
from caesrbench.agentpod.runtime_layout import Mount, Source

REC = site_config.PUBLICATION_RECOVERY
NET_RPC = Path(__file__).resolve().parent / 'c3' / 'net_rpc.py'
ENDPOINT_DIR = '/opt/caesrbench/sim'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
SITE = 'lib/python3.12/site-packages'
# Task families whose submission has the Python syntax gate (``TaskSpec.submission_python``):
# their preface gets ``instruction.SUBMITTING_SYNTAX``. The registry's D9 specs get the
# same paragraph from ``instruction_for``; this keeps :meth:`C3Task.instruction` consistent.
SYNTAX_CHECKED_PREFIXES = ('D9.',)
SETUP_SECONDS = 3900   # original per-phase setup bound (c3_runtime_variants.capacity_from_manifest)
ACTIVE_SECONDS = 3600  # the bridge accepts only the original 3600 s development clock
# Setup allowance of the development simulator service. The service (``session server``) starts
# as soon as the agent Pod's loader runs (``SimCompanion.agent_created``) and then waits at most its
# bridge ``setup_seconds`` from ``ready`` for activation; meanwhile the host waits for a load slot for
# the agent Pod (``load_slots.slot_wait_allowance_sec``) and loads its materials. Agent-Pod
# re-creations that can fall after the service started: warm-up retries (``task.warmup_retries``, 0 for
# C3) and Kueue reclaims while loading (borrow queues only; bounded only by
# ``environment.QUEUE_MOVE_LIMIT``); the ``environment.START_RETRIES`` causes (admission rejection,
# init failure, scheduling gate, provisioning) all end before the loader runs, i.e. before the service
# starts. No usable bound, so one re-creation is assumed (two load-slot allowances).
AGENT_POD_REBUILDS = 1


def development_setup_seconds(load_slot_wait_sec: float | None = None) -> int:
    """``setup_seconds`` of the development (and online) simulator service: ``SETUP_SECONDS`` + the
    load-slot allowance x (1 + ``AGENT_POD_REBUILDS``). The D9 final evaluation keeps ``SETUP_SECONDS``
    (its service starts after every load-slot wait of the case)."""
    import math
    from caesrbench.agentpod import load_slots
    slot = load_slots.slot_wait_allowance_sec(load_slot_wait_sec)
    return int(math.ceil(SETUP_SECONDS + slot * (1 + AGENT_POD_REBUILDS)))
# D8 final replay limit per task (seconds). The
# replay of every other task keeps the original 1200 s (frozen contract final_evaluation_seconds).
# limit = (fixed overhead + max actions x measured largest marginal replay time per action) x 1.5,
# rounded up to 100 s:
#   D8.1: (62.3 + 20000 x 0.2328) x 1.5 = 7077 -> 7100 (one replay; not below the original task
#         text's 6000)
#   D8.4: 20000 actions measured directly, 1296.9 s for its two replays; x 1.5 = 1945 -> 2000
#         (the extrapolation from two short sequences, 0.0485 s per action, was a third too low)
# Data: ten measured replay timings and two cluster replays of 20000-action sequences:
# D8.1 one replay 3195.3 s (hold actions after the
# first 1108; 0.153 s per hold action, below the 0.2328 used above), D8.4 two replays 1296.9 s.
REPLAY_LIMIT_SECONDS = {'D8.1': 7100, 'D8.4': 2000}
DEFAULT_REPLAY_SECONDS = 1200

# Same shape as the C3 guest launcher (c3_runtime_native.launcher_contents); the
# runtime's glibc (Ubuntu 2.35) matches the Pod image, so the image loader is used.
PYTHON_WRAPPER = ('#!/bin/sh\n'
                  'export PYTHONHOME=/opt/python\n'
                  'export PYTHONPATH=/public/sdk:/public:/work:/work/submission\n'
                  'export LD_LIBRARY_PATH=/opt/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu\n'
                  'exec /opt/python/bin/python "$@"\n')

PREFACE = """\
# How this session works

- Time: you have {minutes} minutes of active time ({seconds} seconds), fixed when your session \
starts and never extended. `caesrbench-time` prints the deadline and the time remaining; every \
simulator reply also carries `time_left_s` (and `get_time` reports the same deadline). One \
reminder line appears in a command's output about {remind_minutes} minutes before the deadline. \
At the deadline your processes are stopped.
- Workspace: /work (HOME is /work/home, temporary files in /work/tmp). Public task materials are \
read-only in /public. `python`/`python3` is the task's Python 3.12 {python_note}.
- Simulator: a simulator runs in its own machine for the whole session. Use the public SDK in \
/public (`from c3_client import Client`); it connects over the network using \
/opt/caesrbench/sim/endpoint.json. Only the public operations are available.
- Network: besides the simulator, the only reachable endpoint is the HTTPS proxy used by the \
agent itself for its model service.
{submitting}\

This preface overrides anything in the task text below about periodic time notices, internet \
access, a file mailbox, {override_submit}: the SDK now connects to the simulator directly; the endpoint and \
public token are in /opt/caesrbench/sim/endpoint.json.

# Task

"""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Tasks whose simulator imports torch: their simulator Pod gets the whole base runtime.
SIM_FULL_RUNTIME_TASKS = frozenset({'D9.2'})
SIM_BAD_NODES_FILE = Path(__file__).resolve().parent / 'tasks' / 'c3_sim_excluded_nodes.txt'


def sim_bad_nodes() -> tuple:
    """Nodes excluded for C3 simulator Pods: the versioned ``tasks/c3_sim_excluded_nodes.txt`` only.

    The first-render stall follows individual GPUs, not nodes (observed: a
    minimal EEVEE render hangs on some GPUs and passes on others of the same node), so stalls are
    handled by the simulator companion's pre-flight render and retry; the machine-local record
    ``.cache/harbor/agentpod/c3-sim-bad-nodes.jsonl`` (node and GPU UUID of every failed pre-flight
    or stalled start-up) is evidence, not an exclusion list."""
    try:
        lines = SIM_BAD_NODES_FILE.read_text().splitlines()
    except OSError:
        lines = []
    return tuple(dict.fromkeys(s for s in (ln.split('#', 1)[0].strip() for ln in lines) if s))


def bridge_schema(task_id: str) -> str:
    """Service-config schema of a task (``harbor.c3_native.service_configs``)."""
    from caesrbench.tasks.c3_common.harbor_bridge import POLICY_SCHEMA, SCHEMA, TASK_SCHEMA, TASK_SERVICES
    if task_id in TASK_SERVICES:
        return TASK_SCHEMA
    return POLICY_SCHEMA if task_id == 'D9.1' else SCHEMA


def bridge_has_session_fields(task_id: str) -> bool:
    """``session_mode``/``case_id``/``active_seconds`` belong to the task and policy schemas only."""
    from caesrbench.tasks.c3_common.harbor_bridge import SCHEMA
    return bridge_schema(task_id) != SCHEMA


@dataclass
class C3Task:
    task_id: str = 'D8.3'
    prepared: Path = REC / 'prepared/D8/D8.3-r1'
    case_id: str = 'fixed_scene'
    agent_cpu: str = '4'
    agent_memory: str = '8Gi'
    agent_gpu: int = 0                  # the fake agent needs none; budget.json gives a real agent one H100
    agent_workspace: str = '4Gi'
    agent_full_python: bool = False     # True: also ship torch/nvidia/triton (about +4.8 GB)
    sim_cpu: str = '16'
    sim_memory: str = '32Gi'
    sim_gpu: int = 1
    sim_exclude_nodes: tuple = ()      # e.g. a node whose Blender first render timed out
    companion: object = field(default=None, repr=False)   # the simulator companion (validate)
    _skips: dict = field(default_factory=dict, repr=False)

    @classmethod
    def development_budget(cls, **kw) -> 'C3Task':
        """Agent and simulator resources from budget.json (development / development_simulator)."""
        task = cls(**kw)
        stages = task.budget()['harbor_execution']['stages']
        dev, sim = stages['development']['resources'], stages['development_simulator']['resources']
        for r in (dev, sim):
            if r['cpu_limit'] != r['cpu_request'] or r['memory_limit_mib'] != r['memory_request_mib']:
                raise ValueError('budget requests differ from limits')
            if r['gpu_count'] and r.get('gpu_types') != ['H100 80GB']:
                raise ValueError(f'unsupported GPU type {r.get("gpu_types")}')
        task.agent_cpu, task.agent_memory = str(dev['cpu_limit']), f'{dev["memory_limit_mib"]}Mi'
        task.agent_gpu, task.agent_workspace = int(dev['gpu_count']), f'{dev["workspace_mib"]}Mi'
        task.agent_full_python = True
        task.sim_cpu, task.sim_memory = str(sim['cpu_limit']), f'{sim["memory_limit_mib"]}Mi'
        task.sim_gpu = int(sim['gpu_count'])
        task.sim_exclude_nodes = tuple(dict.fromkeys((*task.sim_exclude_nodes, *sim_bad_nodes())))
        return task

    def budget(self) -> dict:
        return json.loads((self.public_dir / 'budget.json').read_text())

    @property
    def replay_seconds(self) -> int:
        """The final replay limit of this task (``REPLAY_LIMIT_SECONDS``, else 1200)."""
        return REPLAY_LIMIT_SECONDS.get(self.task_id, DEFAULT_REPLAY_SECONDS)

    def sim_skip_site(self) -> tuple | None:
        """``SimPod(skip_site=...)`` for this task: ``()`` when the simulator needs torch, else the default."""
        return () if self.task_id in SIM_FULL_RUNTIME_TASKS else None

    def sim_overlay_sets(self) -> tuple:
        """``SimPod(overlay_sets=...)`` for this task (:data:`tasks.c3_sim_overlay.TASK_SETS`; ``()``: none)."""
        from caesrbench.agentpod.tasks import c3_sim_overlay
        return c3_sim_overlay.sets_for(self.task_id)

    # ------------------------------------------------------------------ sources
    @property
    def package(self) -> Path:
        return Path(self.prepared) / 'task/package'

    @property
    def runtime_root(self) -> Path:
        return Path(self.prepared) / 'runtime'

    @property
    def public_dir(self) -> Path:
        return self.package / 'public'

    def context(self) -> dict:
        ctx = json.loads((self.package / 'context.json').read_text())
        binding = json.loads((self.package / 'public_binding.json').read_text())
        task = json.loads((self.public_dir / 'task.json').read_text())
        contract = ctx['effective_contract']
        digest = _sha(json.dumps(contract, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())
        if ctx['task_id'] != self.task_id or task['task_id'] != self.task_id:
            raise ValueError('prepared package belongs to another task')
        if digest != task['contract_sha256'] or contract['protocol_version'] != task['protocol_version']:
            raise ValueError('public SDK contract differs from the effective contract')
        return {'effective_contract': contract, 'contract_sha256': digest, 'profile': contract['profile'],
                'protocol_version': contract['protocol_version'], 'context_sha256': binding['context_sha256'],
                'mode': contract['mode'], 'batch_max_actions': contract['batch_max_actions']}

    # ------------------------------------------------------------------ agent materials
    def stage(self, host_dir: Path, endpoint: dict) -> tuple[list, dict]:
        """Write the small generated inputs; return (mounts, {mount name: skipped relative paths})."""
        mounts = self.prepare(host_dir)
        mounts.insert(3, self.endpoint_mount(host_dir, endpoint))
        return mounts, dict(self._skips)

    @staticmethod
    def endpoint_mount(host_dir: Path, endpoint: dict) -> Mount:
        """``/opt/caesrbench/sim/endpoint.json`` (simulator address and per-run public token)."""
        (Path(host_dir) / 'sim').mkdir(parents=True, exist_ok=True)
        (Path(host_dir) / 'sim' / 'endpoint.json').write_text(json.dumps(endpoint))
        return Mount('c3sim', ENDPOINT_DIR, True, (Source('dir', Path(host_dir) / 'sim'),))

    def prepare(self, host_dir: Path) -> list:
        """Runner hook: agent materials without the endpoint (that comes from the companion)."""
        host_dir = Path(host_dir)
        pub = host_dir / 'public'
        if pub.exists():
            shutil.rmtree(pub)
        shutil.copytree(self.public_dir, pub)
        original = (pub / 'c3_rpc.py').read_bytes()
        (pub / 'c3_rpc.py').write_bytes(NET_RPC.read_bytes())
        (host_dir / 'public_swap.json').write_text(json.dumps(
            {'c3_rpc.py': {'original_sha256': _sha(original), 'network_sha256': _sha(NET_RPC.read_bytes())}}))
        (host_dir / 'rtbin').mkdir(parents=True, exist_ok=True)
        for name in ('python', 'python3'):
            (host_dir / 'rtbin' / name).write_text(PYTHON_WRAPPER)
            (host_dir / 'rtbin' / name).chmod(0o755)
        base = self.runtime_root / 'payload/base_runtime/opt'
        mounts = [Mount('c3py', '/opt/python', True, (Source('dir', base / 'python'),)),
                  Mount('c3lib', '/opt/lib', True, (Source('dir', base / 'lib'),)),
                  Mount('public', '/public', True, (Source('dir', pub),)),
                  Mount('c3bin', RUNTIME_BIN, True, (Source('dir', host_dir / 'rtbin'),))]
        self._skips = {} if self.agent_full_python else {
            'c3py': tuple(f'{SITE}/{n}' for n in sim_pod.AGENT_ONLY_SITE)}
        return mounts

    def load_materials(self, kube, pod: str, mounts, log) -> list[dict]:
        """Runner hook: stream every mount (symlinks and modes kept, skips applied), release the loader."""
        steps = []

        def record(r):
            steps.append(r)
            log(r)
        # host-wide load limit: the wait has its own allowance, then the loader is told loading starts
        with mat.acquire_for_load(pod, None, record) as slot:
            mat.mark_loading(kube, pod)
            for m in mounts:
                for s in m.sources:
                    t = time.monotonic()
                    skip = self._skips.get(m.name, ())
                    out = kube.exec_stream_in(pod, ['sh', '-c', f'mkdir -p /m/{m.name} && tar -xf - -C '
                                                    f'/m/{m.name} --no-same-owner'],
                                              sim_pod.tar_writer(s.path, skip), timeout=1800,
                                              container=podspec.LOADER_CONTAINER)
                    rec = {'mount': m.name, 'source': str(s.path), 'target': m.target, 'rc': out.returncode,
                           'skip': list(skip), 'seconds': round(time.monotonic() - t, 2),
                           'stderr': out.stderr.decode(errors='replace')[-300:]}
                    steps.append(rec)
                    log(rec)
                    if out.returncode != 0:
                        raise KubeError(f'loading {s.path} failed: {rec["stderr"]}')
        steps.append({'kind': 'load_slot', 'load_slot': slot.evidence()})
        log(steps[-1])
        out = kube.exec(pod, ['sh', '-c', 'cd /m && du -sm -- * 2>/dev/null; : > /m/.loaded && echo MARKED'],
                        container=podspec.LOADER_CONTAINER, timeout=120)
        if out.returncode != 0 or b'MARKED' not in out.stdout:
            raise KubeError('could not release the loader')
        steps.append({'kind': 'marker', 'du_mib': out.stdout.decode().replace('MARKED', '').strip()})
        log(steps[-1])
        return steps

    def materials_size(self) -> str:
        return '12Gi' if self.agent_full_python else '4Gi'

    def container_env(self) -> dict:
        return {'PATH': f'{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
                'PYTHONPATH': '/public:/work', 'PYTHONDONTWRITEBYTECODE': '1', 'LANG': 'C.UTF-8',
                'CAESRBENCH_C3_ENDPOINT': ENDPOINT_DIR + '/endpoint.json',
                'OPENBLAS_NUM_THREADS': self.agent_cpu, 'OMP_NUM_THREADS': self.agent_cpu}

    def pod_kwargs(self) -> dict:
        kw = dict(cpu=self.agent_cpu, memory=self.agent_memory, workspace_size=self.agent_workspace,
                  ephemeral_storage='1Gi', gpu_count=self.agent_gpu, memory_mounts={'/dev/shm': 1024})
        if self.agent_gpu:
            kw.update(node_selector=dict(sim_pod.H100_SELECTOR),
                      container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'})
        return kw

    async def warmup(self, env, run_dir: Path) -> dict:
        """Runner hook (before the clock): the agent's Python works; with the GPU budget, torch sees it."""
        code = ('import json,sys,numpy;r={"python":sys.version.split()[0],"numpy":numpy.__version__}\n'
                'try:\n import torch;r.update(torch=torch.__version__,cuda=torch.cuda.is_available(),'
                'devices=[torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())])\n'
                'except Exception as e:r["torch_error"]=type(e).__name__+": "+str(e)[:200]\n'
                'print("WB_WARMUP="+json.dumps(r))')
        res = await env.exec(f'python3 -c {shlex.quote(code)}', cwd='/work', timeout_sec=600)
        out = {'rc': res.return_code, 'stderr': (res.stderr or '')[-500:]}
        for line in (res.stdout or '').splitlines():
            if line.startswith('WB_WARMUP='):
                out.update(json.loads(line[len('WB_WARMUP='):]))
        (Path(run_dir) / 'warmup.json').write_text(json.dumps(out, indent=2))
        if res.return_code != 0 or 'python' not in out:
            raise RuntimeError(f'agent Python check failed: {out}')
        if self.agent_gpu and self.agent_full_python and not out.get('cuda'):
            raise RuntimeError(f'agent budget has a GPU but torch cannot use it: {out}')
        return out

    def validate(self, path) -> tuple[bool, str]:
        """Runner hook: the simulator companion runs the original validator on the copied submission."""
        if self.companion is None:
            raise RuntimeError('C3 validation needs the simulator companion')
        return self.companion.validate(path)

    def python_note(self) -> str:
        if self.agent_full_python and self.agent_gpu:
            return (f'with numpy, scipy and torch (CUDA); {self.agent_gpu} H100 GPU is available to you '
                    '(rendering for the simulator runs on its own GPU)')
        return 'with numpy and scipy'

    def instruction(self, seconds: float, remind_lead: float) -> str:
        return (PREFACE.format(minutes=round(seconds / 60, 1), seconds=int(seconds),
                               remind_minutes=round(remind_lead / 60, 1), python_note=self.python_note(),
                               submitting=(SUBMITTING_SYNTAX if self.task_id.startswith(SYNTAX_CHECKED_PREFIXES)
                                           else SUBMITTING),
                               override_submit=OVERRIDE_SUBMIT)
                + (self.public_dir / 'TASK.md').read_text() + '\n\n'
                + (self.public_dir / 'AGENT_INSTRUCTIONS.md').read_text())

    # ------------------------------------------------------------------ simulator configs
    def bridge_config(self, ctx: dict, *, session_id: str, request_sha256: str, roles: dict,
                      session_mode: str | None = None, active_seconds: int | None = None,
                      setup_seconds: int | None = None) -> dict:
        """Simulator service config; the schema is chosen as ``harbor.c3_native.service_configs`` does:
        ``TASK_SCHEMA`` with ``session_mode``/``case_id``/``active_seconds`` for the variant tasks
        (``harbor_bridge.TASK_SERVICES``), ``POLICY_SCHEMA`` with those fields for D9.1, the plain
        ``SCHEMA`` without them for D7.1 and D8.1. ``session_mode`` defaults to ``'online'`` for an
        online contract, else ``'development'``; ``active_seconds`` to 3600; ``setup_seconds`` (the
        service's wait from ``ready`` to activation) to ``SETUP_SECONDS`` -- the development call site
        (``SimCompanion._setup_service``) passes :func:`development_setup_seconds`."""
        from caesrbench.tasks.c3_common.harbor_bridge import NativeServiceBridge
        value = dict(schema=bridge_schema(self.task_id), task_id=self.task_id, profile=ctx['profile'],
                     session_id=session_id, request_sha256=request_sha256, context_sha256=ctx['context_sha256'],
                     contract_sha256=ctx['contract_sha256'], effective_contract=ctx['effective_contract'],
                     roles=roles, role='simulator',
                     setup_seconds=SETUP_SECONDS if setup_seconds is None else int(setup_seconds))
        mode = session_mode or ('development' if ctx['mode'] != 'online' else 'online')
        seconds = ACTIVE_SECONDS if active_seconds is None else active_seconds
        if bridge_has_session_fields(self.task_id):
            value.update(session_mode=mode, case_id=self.case_id, active_seconds=seconds)
        elif (mode, seconds) != ('development' if ctx['mode'] != 'online' else 'online', ACTIVE_SECONDS):
            # the plain schema carries no such fields: its server always runs that default
            raise ValueError(f'{self.task_id}: the plain service schema supports only the default '
                             'session_mode and 3600 s active clock')
        NativeServiceBridge(value, role='simulator')       # the same validation the server applies
        return value

    def server_config(self, ctx: dict, bridge: dict, *, stage: str = 'development',
                      seconds: int = ACTIVE_SECONDS, feedback_config: dict | None = None,
                      startup: dict | None = None) -> dict:
        """``session server`` config. Defaults: the development/online server (3600 s). A D9 final
        case passes ``stage='evaluation'``, ``seconds=1200`` and ``startup`` (the startup spec with
        its ``representative_case``); D9 passes ``feedback_config`` (omitted keys keep the server's
        defaults, as before)."""
        value = dict(profile=ctx['profile'], task_id=self.task_id, session_id=bridge['session_id'],
                     seconds=seconds, stage=stage, tls_dir=sim_pod.PRIVATE + '/tls',
                     ready=sim_pod.PRIVATE + '/ready', report=sim_pod.PRIVATE + '/world-result.json',
                     renderer='blender', startup_probe_id=uuid.uuid4().hex, port=sim_pod.SERVER_PORT,
                     harbor=bridge, **sim_pod.blender_config())
        if feedback_config is not None:
            value['feedback_config'] = dict(feedback_config)
        if startup is not None:
            value['startup'] = dict(startup)
        return value

    def front_config(self, ctx: dict, *, session_id: str, public_token: str, control_token: str,
                     feedback_config: dict | None = None) -> dict:
        """Front-end config. ``feedback_config`` (D9): the run's feedback switches for the front's
        response filter; omitted, the filter uses its defaults (as before)."""
        value = dict(public_token=public_token, control_token=control_token, port=sim_pod.FRONT_PORT,
                     backend_port=sim_pod.SERVER_PORT, tls_dir=sim_pod.PRIVATE + '/tls', session_id=session_id,
                     record=sim_pod.FRONT_DIR + '/interactions.jsonl', ready=sim_pod.FRONT_DIR + '/ready',
                     request_max_bytes=max(65536, ctx['batch_max_actions'] * 2048),
                     shared_d9=self.task_id.startswith('D9.'), max_agent_connections=8, idle_timeout_s=900)
        if feedback_config is not None:
            value['feedback_config'] = dict(feedback_config)
        return value
