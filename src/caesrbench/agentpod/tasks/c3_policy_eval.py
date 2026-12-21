"""Model-free D9 policy evaluation on the agent-in-Pod harness.

``PolicyCaseEvaluation(task_id).evaluate(submission_dir, run_dir, cases=None)`` runs the
accepted policy program on the task's three hidden cases (``scored_cases``: only they are
scored, the three public ``dev_*`` cases are for the agent's
development self-tests and are not run by default), each in a **fresh pair of Pods**.
An explicit ``cases`` list may name any of the six final cases (diagnostics); a task score is
formed only when all three hidden cases were run and scored (``aggregate_cases``):

* **policy Pod** (``start_offline_pod``: uid 1000, empty egress list -- it answers
  established connections and initiates none): the task Python (``/opt/python``,
  ``/opt/lib``), ``/public`` (the package's public directory, unchanged), the frozen
  submission read-only at ``/submission``, ``/opt/caesrbench/policy`` (the
  ``python``/``python3`` launcher of the old policy guest and :mod:`c3_policy_bridge`).
  No case id, no private file, no simulator credential (``delivered.json`` lists it all).
  Resources: the package ``budget.json`` stage ``policy``.
* **simulator Pod** (trusted, built like the replay Pod; egress allow-list = exactly the
  policy Pod's ``(ip, 7450)``): the prepared runtime with ``services/final_simulator__<case>``,
  the original ``session server`` for this case (policy bridge config, 1200 s, stage
  ``evaluation``, the run's feedback switches, startup with ``representative_case=<case>``)
  and the trusted driver (:mod:`c3_policy_driver`).
* **host**: freeze (untrusted bounded copy, original ``validate_manifest`` /
  ``freeze_tree`` / ``verify_frozen_tree``), Pods (policy first, simulator once the policy IP
  is known), network check (before any policy code runs), startup probe,
  ``__harbor_prepare`` / ``__activate`` with the 1200 s clock, bridge start, wait (case
  limit 1200 s + 180 s after activation, else ``infrastructure_error``), ``__terminate``,
  bounded collection, re-check (score from the unfiltered ``world-result.json``,
  cross-checked with the driver's ``case.json``), deletion of both Pods by UID.

Writes ``<run_dir>/evaluation.json``, ``freeze/`` and ``cases/<case>/`` (all evidence).
"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import math
import os
import shlex
import shutil
import time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec, sim_pod
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.evaluate_common import (EGRESS_PROBE, RUN_LABEL, Phases, PodStartFailed, _utc, _write,
                                                copy_tree_bounded, egress_probe_verdict, load_report,
                                                materials_size_for, offline_firewall, pod_start_failed,
                                                queue_extension_sec, load_slot_extension_sec, sha256_file, stop_pod, start_offline_pod)
from caesrbench.agentpod.environment import START_RETRIES
from caesrbench.agentpod.backend import cluster_service_address, get_backend, probe_script, scheduler_present
from caesrbench.agentpod.backend_common import (
    PodBackend, QueueWatch, SchedulingGateStalled, admission_rejection, call_queue_aware,
    wait_ready_watched)
from caesrbench.agentpod.runtime_layout import Mount, Source
from caesrbench.agentpod.tasks import c3_simstart
from caesrbench.agentpod.tasks.c3_policy_dev import PolicyC3Task
from caesrbench.agentpod.tasks_c3 import REC, SETUP_SECONDS, C3Task

HERE = Path(__file__).resolve().parent
BRIDGE = HERE / 'c3_policy_bridge.py'
DRIVER = HERE / 'c3_policy_driver.py'
TASK_IDS = ('D9.1', 'D9.2', 'D9.3', 'D9.4', 'D9.5')
PREPARED = {tid: REC / f'prepared/D9/{tid}-r2' for tid in TASK_IDS}
CASE_SECONDS = 1200
HOST_GRACE_SECONDS = 180
POLICY_PORT = 7450
POLICY_DIR = '/opt/caesrbench/policy'
SUBMISSION_MAX_BYTES = 1 << 30
SUBMISSION_MAX_ENTRIES = 20000
CASE_REPORT_MAX = 4 << 20
WORLD_RESULT_MAX = 1 << 20
OTHER_FILE_MAX = 64 << 20
STDERR_KEEP = 64 << 10
ALLOWED_STATUSES = ('stopped', 'world_terminal', 'policy_fault', 'max_steps', 'development_deadline',
                    'development_budget', 'user_stop')
INFRASTRUCTURE = ('infrastructure_error', 'simulator_failure', 'transport_error')
# simulator attempts re-created without using the pre-flight or start-up budgets; together at most
# START_RETRIES per case (kubelet admission rejection; stalled scheduling gate)
START_RETRY_REASONS = ('admission_rejected', 'scheduling_gate_stalled')
PROFILE_RESOURCES = {'cpu_limit': 16, 'cpu_request': 16, 'memory_limit_mib': 32768, 'memory_request_mib': 32768,
                     'gpu_count': 1, 'gpu_types': ['H100 80GB'], 'workspace_mib': 65536}
COLLECT = ('case.json', 'world-result.json', 'world-audit.json', 'world-timing.json', 'world-diagnostics.json',
           'startup.json', 'driver.log', 'server.log', 'driver-ready.json', 'rpc-attempts.jsonl')
PRIVATE = sim_pod.PRIVATE


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- package
D9Task = PolicyC3Task   # package at package/package, feedback_config(), D9 server_config


def task_cases(task_id: str) -> tuple:
    """The six final case names in order (``harbor_bridge``): the three public
    ``dev_*`` cases, then the three hidden ones. Only the hidden ones are scored (``scored_cases``)."""
    from caesrbench.tasks.c3_common.harbor_bridge import POLICY_CASES, TASK_CASES
    if task_id == 'D9.1':
        return tuple(POLICY_CASES)
    if task_id not in TASK_IDS:
        raise ValueError(f'{task_id} is not a D9 task')
    return tuple(TASK_CASES[task_id])


def dev_cases(task_id: str) -> tuple:
    """The three public development cases (``dev_1..3``): agent self-tests only, never scored."""
    return task_cases(task_id)[:3]


def scored_cases(task_id: str) -> tuple:
    """The three hidden cases; the task score is their arithmetic mean."""
    return task_cases(task_id)[3:]


def action_limit(task_id: str) -> int:
    from caesrbench.tasks.c3_common.current_scoring import final_action_limit
    return int(final_action_limit(task_id))


def stage_resources(task: C3Task, stage: str) -> tuple[dict, str]:
    """Resources of a ``budget.json`` stage; the profile values when the stage is absent."""
    stages = (task.budget().get('harbor_execution') or {}).get('stages') or {}
    res = (stages.get(stage) or {}).get('resources')
    if not res:
        return dict(PROFILE_RESOURCES), 'profile_fallback'
    if res['cpu_limit'] != res['cpu_request'] or res['memory_limit_mib'] != res['memory_request_mib']:
        raise ValueError(f'budget stage {stage}: requests differ from limits')
    if res.get('gpu_count') and res.get('gpu_types') != ['H100 80GB']:
        raise ValueError(f'budget stage {stage}: unsupported GPU type {res.get("gpu_types")}')
    return dict(res), f'budget.json:{stage}'


def feedback_config(task: C3Task, ctx: dict) -> dict:
    """``/public/feedback.json`` (read as data); must equal the contract's ``feedback_defaults``."""
    from caesrbench.tasks.c3_common.d9_feedback import FeedbackConfig
    public = json.loads((task.public_dir / 'feedback.json').read_text())
    parsed = FeedbackConfig.parse(public).to_dict()
    contract = ctx['effective_contract'].get('feedback_defaults')
    if parsed != public or FeedbackConfig.parse(contract).to_dict() != parsed:
        raise ValueError(f'/public/feedback.json {public} differs from the contract feedback_defaults {contract}')
    return parsed


# --------------------------------------------------------------------------- host freeze
def freeze_on_host(task_id: str, source: Path, out: Path, ctx: dict) -> dict:
    """Untrusted bounded copy -> ``validate_manifest`` -> ``freeze_tree`` ->
    ``verify_frozen_tree(require_identity=True)`` with the explicit contract
    (``harbor/tasks/d9_adapter.py:96-127``). Nothing from the submission is imported or run."""
    from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext
    from caesrbench.tasks.c3_common.policy_runner import validate_manifest
    from caesrbench.tasks.c3_common.wave1_lifecycle import freeze_tree, verify_frozen_tree
    out, source = Path(out), Path(source)
    profile = ctx['profile']
    received = out / 'received'
    copied = copy_tree_bounded(source, received, SUBMISSION_MAX_BYTES, SUBMISSION_MAX_ENTRIES)
    manifest = validate_manifest(received, profile)
    context = ExplicitContractContext.from_dict(ctx['effective_contract'])
    frozen = out / 'frozen'
    receipt = freeze_tree(received, frozen, profile=profile, context=context)
    verified = verify_frozen_tree(frozen, profile, require_identity=True, context=context)
    if verified != receipt:
        raise ValueError('frozen tree differs from its freeze receipt')
    if receipt.get('contract_sha256') != ctx['contract_sha256']:
        raise ValueError('freeze receipt contract identity differs from the package contract')
    raw = (frozen / 'freeze_receipt.json').read_bytes()
    loaded = [n for n, m in list(__import__('sys').modules.items())
              if str(getattr(m, '__file__', '') or '').startswith((str(source.resolve()) + '/', str(out.resolve()) + '/'))]
    if loaded:
        raise RuntimeError(f'modules loaded from the submission: {loaded}')
    return {'receipt': receipt, 'receipt_sha256': _sha(raw), 'copied': copied,
            'command': manifest['command'], 'observation': manifest.get('observation')}


# --------------------------------------------------------------------------- case result
def check_case(case: str, report, world, *, feedback: dict, fault_disqualifies_success: bool,
               horizon: int, driver_line: dict | None = None, raw_report: bytes | None = None) -> dict:
    """Host re-check of one case. Returns ``{'status', 'scored', 'score', 'success', 'row',
    'problems', ...}``. The score comes from the simulator's unfiltered ``world-result.json``;
    the driver's (feedback-filtered) terminal must agree with it on every field they share."""
    from caesrbench.tasks.c3_common.d9_feedback import FeedbackConfig, result as visible_result
    from caesrbench.tasks.c3_common.wave1_lifecycle import case_result
    out = {'case': case, 'scored': False, 'score': None, 'success': None, 'row': None, 'problems': []}
    bad = out['problems']
    if driver_line is not None and raw_report is not None:
        if driver_line.get('sha256') != _sha(raw_report) or driver_line.get('bytes') != len(raw_report):
            bad.append('case.json differs from the driver completion line')
    if not isinstance(report, dict):
        out['status'] = 'infrastructure_error'
        bad.append('driver case report missing')
        return out
    status = report.get('status')
    out['policy_status'] = status
    if report.get('schema') != 'c3-wave1-policy-case-v1' or report.get('case') != case:
        bad.append('case report schema/case identity differs')
    if report.get('infrastructure_error') or status in INFRASTRUCTURE:
        out['status'] = 'infrastructure_error'
        out['error'] = report.get('error')
        return out
    if status not in ALLOWED_STATUSES:
        bad.append(f'status {status!r} is not an original terminal status')
    terminal = report.get('terminal')
    if not isinstance(terminal, dict):
        bad.append('driver report has no terminal')
        terminal = {}
    if not isinstance(world, dict):
        bad.append('world-result.json missing')
        out['status'] = 'infrastructure_error'
        return out
    score, success = world.get('score'), world.get('success')
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100:
        bad.append('world-result score is not a finite 0..100 number')
    if type(success) is not bool:
        bad.append('world-result success is not a bool')
    if world.get('terminated') is not True:
        bad.append('world-result is not terminated')
    disqualified = bool(fault_disqualifies_success and report.get('fault'))
    filtered = visible_result(world, FeedbackConfig.parse(feedback))
    shared = set(terminal) & set(filtered)
    if disqualified:
        shared -= {'success'}           # changed by run_case's FAULT_DISQUALIFIES_SUCCESS rule
    if not {'episode_id', 'tick'} <= shared:
        bad.append('driver terminal and world-result share no episode/tick')
    mismatched = sorted(k for k in shared if terminal[k] != filtered[k])
    if mismatched:
        bad.append(f'driver terminal differs from world-result on {mismatched}')
    out['compared_fields'] = sorted(shared)
    if bad:
        out['status'] = 'rejected'
        return out
    scored = dict(world)
    if disqualified:   # wave1_policy_outer.py:288-290, on the unfiltered values
        scored.update(success=False, success_score=0., efficiency_score=0.,
                      score=float(world.get('completion_score', 0.)))
    out['row'] = case_result(dict(report, terminal=scored), horizon=horizon)
    out.update(status='scored', scored=True, score=float(scored['score']), success=bool(scored['success']),
               fault_disqualified=disqualified)
    return out


def _group(rows: list) -> dict:
    return {'cases': len(rows), 'score': sum(float(r['score']) for r in rows) / len(rows),
            'success_rate': sum(bool(r['success']) for r in rows) / len(rows)}


def aggregate_cases(task_id: str, profile: str, results: dict) -> dict | None:
    """The task score over the three hidden cases (``scored_cases``), in order; None unless all
    three are in ``results`` (``{case: check}``, the cases of this evaluation) and scored.

    ``policy_runner.aggregate`` over the three hidden rows gives ``schema_version``, ``profile``,
    ``score`` and ``case_count`` (3); ``hidden`` repeats them, ``dev`` is the reference mean of the
    public cases when all three were (diagnostically) run and scored, else None. ``cases`` lists the
    rows of every scored case of this evaluation in ``task_cases`` order. An infrastructure state in
    a hidden row raises (as ``d9_shared.aggregate``); it is never a score."""
    from caesrbench.tasks.c3_common.policy_runner import aggregate
    names, scored, dev = task_cases(task_id), scored_cases(task_id), dev_cases(task_id)
    if any(c not in names for c in results):
        return None
    if not all((results.get(c) or {}).get('scored') for c in scored):
        return None
    rows = [results[c]['row'] for c in scored]
    if any(r.get('infrastructure_error') or r.get('status') in INFRASTRUCTURE for r in rows):
        raise ValueError('Infrastructure-invalid case cannot be aggregated as a policy score')
    out = aggregate(profile, rows, expected_cases=scored)
    out['cases'] = [results[c]['row'] for c in names if (results.get(c) or {}).get('scored')]
    out['hidden'] = _group(rows)
    out['dev'] = (_group([results[c]['row'] for c in dev])
                  if all((results.get(c) or {}).get('scored') for c in dev) else None)
    out['success_rate'] = out['hidden']['success_rate']
    out['scoring'] = 'hidden_only'
    out['scored_cases'] = list(scored)
    return out


def sim_uploads_max(preflight_retries: int, max_start: int) -> int:
    """Most simulator attempts of one case that upload the runtime (each holds one load slot):
    the first, one per pre-flight retry, one per start-up retry (``next_sim_attempt``). Admission
    rejections and stalled scheduling gates (``START_RETRIES``) end before readiness, before any upload."""
    return 1 + max(0, int(preflight_retries)) + max(0, int(max_start) - 1)


def case_pod_deadlines(start_timeout_sec: float, preflight_retries: int, max_start: int) -> tuple[int, int]:
    """``activeDeadlineSeconds`` of one case's simulator Pods and the value passed for its policy Pod
    (including the queue and load-slot allowances). Base: start wait + 2/3 ``SETUP_SECONDS`` + case + 1800,
    plus one queue allowance (the other Pod's attempts may wait for quota; cumulative over attempts).

    * Simulator Pod (every attempt is a fresh Pod with this deadline): it is created before the policy
      Pod holds its load slot, so it outlives the policy Pod's load-slot wait and its own runtime
      upload's: two load-slot allowances.
    * Policy Pod: it outlives every simulator attempt's runtime upload (:func:`sim_uploads_max`
      allowances); :func:`start_offline_pod` adds one more for its own load."""
    base = int(start_timeout_sec + 2 * SETUP_SECONDS / 3 + CASE_SECONDS + 1800) + queue_extension_sec(1)
    return (base + load_slot_extension_sec(2),
            base + load_slot_extension_sec(sim_uploads_max(preflight_retries, max_start)))


def next_sim_attempt(reason: str, preflight_left: int, start_failures: int, max_start: int,
                     attempts: list) -> tuple[int, int]:
    """After a failed simulator attempt: the remaining budgets, or raise when none is left.

    A failed pre-flight render (bad GPU) uses one of the ``preflight_retries`` (as
    ``SimCompanion.start``); a failed start-up uses one of the profile's ``max_attempts``
    (the old controller's start-up retry on a new allocation, ``startup_recovery``)."""
    if reason == 'preflight_failed':
        preflight_left -= 1
        if preflight_left < 0:
            raise c3_simstart.SimPreflightFailed(len(attempts), [a.get('node') for a in attempts])
        return preflight_left, start_failures
    if reason != 'startup_failed':
        raise ValueError(reason)
    start_failures += 1
    if start_failures >= max_start:
        raise RuntimeError(f'simulator start-up failed on {start_failures} attempt(s) (profile max_attempts '
                           f'{max_start}): {(attempts[-1] if attempts else {}).get("startup_error")}')
    return preflight_left, start_failures


# --------------------------------------------------------------------------- simulator Pod
CONTROL = r'''import base64,json,sys
from caesrbench.tasks.c3_common.session import TLSClient
from caesrbench.tasks.c3_common.transport import encode
c=TLSClient(json.load(open('/workspace/session/c3-private/control.json')))
try:print(base64.b64encode(encode(c.call(json.loads(sys.argv[1])))).decode())
finally:c.close()
'''
LIST_FILES = r'''import json,os,stat,sys
root=sys.argv[1];out={}
for n in json.loads(sys.argv[2]):
    try:st=os.lstat(os.path.join(root,n))
    except FileNotFoundError:continue
    out[n]={'bytes':st.st_size,'regular':stat.S_ISREG(st.st_mode)}
print('WB_FILES='+json.dumps(out))
'''


class FinalSimPod(sim_pod.SimPod):
    """``SimPod`` with the per-case final simulator sources and a front-less controller channel."""

    def __init__(self, kube, name, uid, prepared_runtime, case: str, skip_site: tuple | None = None,
                 overlay_sets: tuple = ()):
        super().__init__(kube, name, uid, prepared_runtime, skip_site=skip_site, overlay_sets=overlay_sets)
        self.case = case

    def overlay_source(self) -> Path:
        return self.runtime / f'services/final_simulator__{self.case}/src'

    def upload_runtime(self, log=None) -> list[dict]:
        from caesrbench.agentpod import load_slots
        r = self.runtime
        src = r / f'services/final_simulator__{self.case}/src'
        if not src.is_dir():
            raise FileNotFoundError(f'{src} missing')
        plan = self.overlay_plan()      # before any upload: a frozen-base mismatch refuses here
        steps = [(r / 'payload/base_runtime', '/runtime', tuple(f'{sim_pod.SITE}/{n}' for n in self.skip_site)),
                 (r / 'payload/public', '/runtime/public', ()),
                 (src, PRIVATE + '/src', ()),
                 (r / 'payload/simulator/site-packages', PRIVATE + '/site-packages', ()),
                 (r / 'payload/simulator/blender', PRIVATE + '/blender', ()),
                 (r / 'native', sim_pod.NATIVE, ())]
        out = []
        with load_slots.load_slot(f'sim runtime {self.name}') as slot:
            for source, dest, skip in steps:
                rec = self.upload_tree(source, dest, skip, slot=False)
                out.append(rec)
                if log:
                    log(rec)
        out.append({'kind': 'load_slot', 'load_slot': slot.evidence()})
        self._ok(self.sh(f'mkdir -p {PRIVATE}/tmp && chmod 700 {PRIVATE}'), 'mkdir')
        out.extend(self.apply_overlay(plan, log))
        return out

    def control(self, request: dict, timeout: float = 150) -> dict:
        """One controller message to the server over loopback TLS (``c3_pair_run.CONTROL``)."""
        from caesrbench.tasks.c3_common.transport import decode
        out = self.exec(['env', *(f'{k}={v}' for k, v in sim_pod.service_env().items()),
                         'timeout', str(int(max(5, timeout - 5))),
                         *sim_pod.python_argv('-c', CONTROL, json.dumps(request))], timeout=timeout)
        if out.returncode != 0:
            raise RuntimeError(f'control {request.get("op")} failed (rc={out.returncode}): '
                               f'{out.stderr.decode(errors="replace")[-800:]}')
        return decode(base64.b64decode(out.stdout.decode().strip().splitlines()[-1], validate=True))

    def file_sizes(self, names) -> dict:
        out = self.exec(['/usr/bin/python3', '-I', '-c', LIST_FILES, PRIVATE, json.dumps(list(names))], timeout=60)
        for line in out.stdout.decode(errors='replace').splitlines():
            if line.startswith('WB_FILES='):
                return json.loads(line[len('WB_FILES='):])
        raise RuntimeError('file listing failed: ' + out.stderr.decode(errors='replace')[-300:])


def sim_firewall(spec: dict, egress) -> dict:
    """The simulator Pod's firewall: the evaluation init container
    (``evaluate_common.offline_firewall``) with the egress list ``egress`` (``[(ip, port)]``).
    Kept in this one function so that a firewall change can be switched in here."""
    pod = offline_firewall(spec, volume=sim_pod.WORK_VOLUME)
    value = ' '.join(f'{ip},{int(port)}' for ip, port in egress)
    fw = pod['spec']['initContainers'][0]
    if fw['env'][0]['name'] != 'WB_EGRESS':
        raise ValueError('firewall init container layout changed')
    fw['env'][0] = {'name': 'WB_EGRESS', 'value': value}
    return pod


def check_sim_spec(spec: dict, egress) -> list[str]:
    """``sim_pod.check_sim_pod`` (which allows only an empty egress list) on a copy with the egress
    value blanked, plus an exact comparison of the egress value."""
    probe = copy.deepcopy(spec)
    fw = (probe['spec'].get('initContainers') or [{}])[0]
    want = ' '.join(f'{ip},{int(port)}' for ip, port in egress)
    errors = []
    if (fw.get('env') or [None])[0] != {'name': 'WB_EGRESS', 'value': want}:
        errors.append(f'simulator egress list is not exactly {want!r}')
    else:
        fw['env'][0] = {'name': 'WB_EGRESS', 'value': ''}
    return errors + sim_pod.check_sim_pod(probe)


def activation_request(ctx: dict, bridge: dict, sample, started: float, issued: int, received: float,
                       seconds: int = CASE_SECONDS) -> dict:
    """``sim_companion.activation_request`` with the 1200 s case clock (same wire shape as
    ``harbor.c3_native.activation_request``)."""
    wire = dict(session_id=bridge['session_id'], request_sha256=bridge['request_sha256'],
                clock_id=uuid.uuid4().hex, issued_unix=issued, expires_unix=issued + seconds,
                active_seconds=seconds)
    remaining = started + seconds - received
    return dict(op='__activate', session_id=bridge['session_id'], protocol_version=ctx['protocol_version'],
                contract_sha256=ctx['contract_sha256'],
                harbor_activation=dict(schema='harbor-c3-native-activation-v1', sample=sample, clock=wire,
                                       remaining_at_receipt=remaining))


# --------------------------------------------------------------------------- policy Pod
def launcher(base_runtime_opt: Path, threads: int) -> str:
    """The old policy guest launcher (``c3_runtime_native.launcher_contents``, python part) for a
    plain container; PATH is left to the container (so a nested ``python3`` finds this launcher)."""
    site = Path(base_runtime_opt) / 'python/lib/python3.12/site-packages/nvidia'
    libs = ['/opt/python/lib/python3.12/site-packages/nvidia/' + p.parent.name + '/lib'
            for p in sorted(site.glob('*/lib'))]
    libs += ['/opt/lib', '/usr/lib/x86_64-linux-gnu', '/lib/x86_64-linux-gnu']
    n = int(threads)
    return ('#!/bin/sh\nexport PYTHONHOME=/opt/python\n'
            'export PYTHONPATH=/public/sdk:/public:/work:/work/submission:/submission\n'
            f'export LD_LIBRARY_PATH={":".join(libs)}\n'
            f'export OPENBLAS_NUM_THREADS={n} OMP_NUM_THREADS={n} MKL_NUM_THREADS={n} NUMBA_NUM_THREADS={n}\n'
            f'export TORCHINDUCTOR_COMPILE_THREADS={n}\n'
            'export TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\n'
            'export NUMBA_CACHE_DIR=/work/.cache/numba TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor '
            'TRITON_CACHE_DIR=/work/.cache/triton\n'
            'exec /opt/python/bin/python "$@"\n')


def policy_mounts(task: C3Task, host_dir: Path, frozen: Path, threads: int) -> tuple[list, dict]:
    """Policy Pod materials and the record of what is delivered (no case id, nothing private)."""
    host_dir = Path(host_dir)
    pol = host_dir / 'policy'
    (pol / 'bin').mkdir(parents=True, exist_ok=True)
    base = task.runtime_root / 'payload/base_runtime/opt'
    text = launcher(base, threads)
    for name in ('python', 'python3'):
        (pol / 'bin' / name).write_text(text)
        (pol / 'bin' / name).chmod(0o755)
    shutil.copyfile(BRIDGE, pol / 'c3_policy_bridge.py')
    sub = host_dir / 'submission'
    sub.mkdir()
    for row in json.loads((frozen / 'freeze_receipt.json').read_text())['files']:
        target = sub / row['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(frozen / row['path'], target)
        if _sha(target.read_bytes()) != row['sha256']:
            raise ValueError(f'{row["path"]} changed while staging')
    mounts = [Mount('c3py', '/opt/python', True, (Source('tree', base / 'python'),)),
              Mount('c3lib', '/opt/lib', True, (Source('tree', base / 'lib'),)),
              Mount('public', '/public', True, (Source('dir', task.public_dir),)),
              Mount('wbpol', POLICY_DIR, True, (Source('dir', pol),)),
              Mount('submission', '/submission', True, (Source('dir', sub),))]
    generated = {p.relative_to(pol).as_posix(): _sha(p.read_bytes()) for p in sorted(pol.rglob('*')) if p.is_file()}
    record = {'mounts': [{'name': m.name, 'target': m.target, 'source': str(s.path), 'kind': s.kind}
                         for m in mounts for s in m.sources],
              'generated': generated,
              'submission_files': sorted(p.relative_to(sub).as_posix() for p in sub.rglob('*') if p.is_file()),
              'public_files': sorted(p.relative_to(task.public_dir).as_posix()
                                     for p in task.public_dir.rglob('*') if p.is_file())}
    return mounts, record


def delivery_problems(record: dict, task: C3Task, case_names, argv: str, env: dict) -> list[str]:
    """(ii) no case id and no private material in what the policy Pod receives."""
    bad = []
    runtime = str(task.runtime_root.resolve())
    allowed = {str((task.runtime_root / 'payload/base_runtime/opt/python').resolve()),
               str((task.runtime_root / 'payload/base_runtime/opt/lib').resolve())}
    for m in record['mounts']:
        src = str(Path(m['source']).resolve())
        if src.startswith(runtime + '/') and src not in allowed:
            bad.append(f'runtime material other than the base Python delivered: {src}')
        if '/services/' in src or '/payload/simulator' in src or '/package/binding' in src:
            bad.append(f'private material delivered: {src}')
    text = argv + json.dumps(env, sort_keys=True) + json.dumps(record['generated'], sort_keys=True)
    for c in case_names:
        if c in text:
            bad.append(f'case id {c} in the policy command/environment/generated files')
    return bad


POLICY_PROBE = r'''
import json, socket, sys
def tcp(h, p):
    try:
        socket.create_connection((h, p), 5).close(); return 'connected'
    except OSError as e:
        return type(e).__name__
sim = sys.argv[1]
r = {f'simulator {sim}:9443': tcp(sim, 9443), f'simulator {sim}:7443': tcp(sim, 7443),
     f'simulator {sim}:22': tcp(sim, 22), 'kubernetes @SVC@:443': tcp('@SVC@', 443)}
print('WB_POLICY_PROBE=' + json.dumps(r, sort_keys=True))
'''.replace('@SVC@', cluster_service_address())
LISTEN_ONCE = r'''
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(('0.0.0.0', int(sys.argv[1]))); s.listen(1); s.settimeout(float(sys.argv[2]))
c, a = s.accept(); c.sendall(b'WBOK\n'); c.close(); s.close()
print('WB_LISTEN_ACCEPTED=' + a[0])
'''
CONNECT = r'''
import json, socket, sys
out = {}
try:
    c = socket.create_connection((sys.argv[1], int(sys.argv[2])), 10); c.settimeout(10)
    out['read'] = c.recv(16).decode(errors='replace'); c.close()
except OSError as e:
    out['error'] = type(e).__name__ + ': ' + str(e)[:200]
print('WB_CONNECT=' + json.dumps(out))
'''


def _parse(text: str, prefix: str):
    for line in (text or '').splitlines():
        if line.startswith(prefix):
            return json.loads(line[len(prefix):])
    return None


def _dns(name: str) -> str:
    return name.replace('_', '-').replace('.', '-').lower()


# --------------------------------------------------------------------------- evaluation
@dataclass
class PolicyCaseEvaluation:
    task_id: str
    prepared: Path | None = None
    start_timeout_sec: float = 1800
    sim_exclude_nodes: tuple = ()
    preflight_timeout: float | None = 75        # c3_simstart.PREFLIGHT_SECONDS; None: no pre-flight
    preflight_retries: int = 5

    def task(self) -> D9Task:
        if self.task_id not in TASK_IDS:
            raise ValueError(f'{self.task_id} is not a D9 task')
        return D9Task(task_id=self.task_id, prepared=Path(self.prepared or PREPARED[self.task_id]),
                      case_id='dev_1')

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod',
                       kube=None) -> dict:
        run_dir = Path(run_dir).resolve()
        if run_dir.exists() and any(run_dir.iterdir()):
            raise FileExistsError(f'{run_dir} is not empty')
        run_dir.mkdir(parents=True, exist_ok=True)
        kube = kube or get_backend()
        run_id = f'{order_id}-{uuid.uuid4().hex[:6]}'
        ph = Phases(run_dir)
        overview: dict = {'run_id': run_id, 'task': self.task_id, 'source': str(submission_dir),
                          'start_utc': _utc(), 'ok': False, 'score': None, 'model_calls': 0,
                          'cleanup_all_gone': True, 'cases': {}}
        try:
            task = self.task()
            names = task_cases(self.task_id)
            scored = scored_cases(self.task_id)
            # default: the three hidden (scored) cases only; an explicit list may name any final case
            selected = list(scored) if not cases else list(cases)
            unknown = [c for c in selected if c not in names]
            if unknown or len(set(selected)) != len(selected):
                raise ValueError(f'cases {unknown or selected} are not distinct final cases of {self.task_id}')
            selected = [c for c in names if c in selected]
            overview['cases_requested'] = selected
            with ph.phase('host_freeze'):
                ctx = task.context()
                fb = feedback_config(task, ctx)
                frozen = freeze_on_host(self.task_id, Path(submission_dir), run_dir / 'freeze', ctx)
                overview.update(profile=ctx['profile'], contract_sha256=ctx['contract_sha256'],
                                feedback_config=fb, freeze_receipt=frozen['receipt'],
                                native_freeze_sha256=frozen['receipt_sha256'], command=frozen['command'])
                # simulator source overlays: checked against every selected case's frozen source
                # before any Pod is created
                overlay_sets = tuple(getattr(task, 'sim_overlay_sets', tuple)())
                if overlay_sets:
                    from caesrbench.agentpod.tasks import c3_sim_overlay
                    overview['sim_overlay'] = {
                        c: c3_sim_overlay.resolve(overlay_sets,
                                                  task.runtime_root / f'services/final_simulator__{c}/src').evidence()
                        for c in selected}
            policy_res, policy_src = stage_resources(task, 'policy')
            sim_res, sim_src = stage_resources(task, 'final_simulator')
            overview['resources'] = {'policy': policy_res, 'policy_source': policy_src,
                                     'simulator': sim_res, 'simulator_source': sim_src}
            limit = int(os.environ.get('CAESRBENCH_C3_POLICY_CONCURRENCY', '3') or 3)
            gate = asyncio.Semaphore(max(1, limit))
            overview['concurrency'] = max(1, limit)
            common = dict(task=task, ctx=ctx, feedback=fb, frozen=frozen, run_dir=run_dir, order_id=order_id,
                          run_id=run_id, kube=kube, policy_res=policy_res, sim_res=sim_res, names=names)

            async def one(case):
                async with gate:
                    return await self._case(case, **common)
            results = await asyncio.gather(*(one(c) for c in selected), return_exceptions=True)
            for case, res in zip(selected, results):
                if isinstance(res, BaseException):
                    res = {'case': case, 'status': 'infrastructure_error', 'scored': False,
                           'error': f'{type(res).__name__}: {res}'[:2000], 'cleanup_all_gone': False}
                overview['cases'][case] = res
            overview['cleanup_all_gone'] = all(r.get('cleanup_all_gone') for r in overview['cases'].values())
            checked = {c: overview['cases'][c].get('check') or {} for c in selected}
            # a task score needs all three hidden cases of this evaluation (public ones never count)
            complete = all(c in selected for c in scored)
            agg = aggregate_cases(self.task_id, ctx['profile'], checked) if complete else None
            if agg is not None:
                overview['aggregate'] = {k: agg[k] for k in ('score', 'case_count', 'dev', 'hidden', 'success_rate',
                                                             'scoring', 'scored_cases')}
                overview['score'] = agg['score']
                _write(run_dir / 'aggregate.json', agg)
            overview['ok'] = all((overview['cases'][c].get('check') or {}).get('scored') for c in selected)
            if not complete:
                overview['note'] = 'case subset: no task score'
        except BaseException as exc:  # noqa: BLE001 - recorded
            overview['error'] = f'{type(exc).__name__}: {exc}'[:3000]
            ph.log('error', error=overview['error'], tb=traceback.format_exc()[-4000:])
        overview['timings'] = ph.timings
        overview['end_utc'] = _utc()
        _write(run_dir / 'evaluation.json', overview)
        return overview

    # ------------------------------------------------------------------ one case
    async def _case(self, case: str, *, task, ctx, feedback, frozen, run_dir, order_id, run_id, kube,
                    policy_res, sim_res, names) -> dict:
        cdir = run_dir / 'cases' / case
        cdir.mkdir(parents=True)
        ph = Phases(cdir)
        rid = uuid.uuid4().hex[:6]
        base = f'{podspec.NAME_PREFIX}{order_id}-{rid}-{_dns(case)}'
        pol_name = f'{base}-pol'
        pol_run, sim_run = f'{run_id}-{rid}-pol', f'{run_id}-{rid}-sim'
        rec: dict = {'case': case, 'status': None, 'scored': False, 'pods': {}, 'start_utc': _utc()}
        uids: dict = {}
        holder: dict = {}
        env = None
        sim = None
        sims: list = []
        # Every final-simulator create of this case is recorded here first; the
        # policy Pod's own intents (start_offline_pod, same file) are swept by stop_pod.
        intents = sweep_mod.Intents(cdir / sweep_mod.INTENT_FILE)
        bridge_exec = None
        pol_task = None
        try:
            # ---------------------------------------------------------------- policy Pod
            threads = int(policy_res['cpu_limit'])
            mounts, delivered = policy_mounts(task, cdir / 'host', run_dir / 'freeze' / 'frozen', threads)
            pol_env = {'PATH': f'{POLICY_DIR}/bin:/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8'}
            bridge_argv = (f'{POLICY_DIR}/bin/python3 -I {POLICY_DIR}/c3_policy_bridge.py --port {POLICY_PORT} '
                           '--manifest /submission/submission.json --public /public '
                           '--observation-dir /work/policy_observation')
            delivered['bridge_command'] = bridge_argv
            delivered['container_env'] = pol_env
            delivered['problems'] = delivery_problems(delivered, task, names, bridge_argv, pol_env)
            _write(cdir / 'delivered.json', delivered)
            if delivered['problems']:
                raise RuntimeError(f'policy Pod delivery refused: {delivered["problems"]}')
            gpu = int(policy_res.get('gpu_count') or 0)
            pod_kwargs = dict(cpu=str(policy_res['cpu_limit']), memory=f'{policy_res["memory_limit_mib"]}Mi',
                              workspace_size=f'{policy_res["workspace_mib"]}Mi', ephemeral_storage='1Gi',
                              gpu_count=gpu, memory_mounts={'/dev/shm': 1024}, env=pol_env, ports=[POLICY_PORT],
                              **({'node_selector': dict(sim_pod.H100_SELECTOR),
                                  'container_env': {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}} if gpu else {}))
            from caesrbench.tasks.c3_common.startup_contract import startup_spec
            startup = startup_spec(ctx['profile'], self.task_id).to_dict()
            startup['representative_case'] = case
            max_start = int(startup.get('max_attempts') or 1)
            deadline_sim, deadline_policy = case_pod_deadlines(
                self.start_timeout_sec, self.preflight_retries if self.preflight_timeout else 0, max_start)
            ph.log('case_start', case=case, policy=pol_name)
            pol_task = asyncio.create_task(start_offline_pod(
                name=pol_name, order_id=order_id, run_id=pol_run, mounts=mounts,
                materials_size=materials_size_for(mounts), kube=kube, ph=ph, uids=uids,
                start_timeout_sec=self.start_timeout_sec, active_deadline_seconds=deadline_policy,
                env_holder=holder, **pod_kwargs))
            with ph.phase('policy_ip'):
                pol_ip = await self._wait_ip(kube, pol_name, pol_task)
            rec['pods']['policy'] = {'name': pol_name, 'ip': pol_ip}
            # ---------------------------------------------------------------- simulator Pod(s)
            # One attempt = a fresh simulator Pod. A failed pre-flight render (bad GPU), a failed
            # start-up, a kubelet admission rejection or a scheduling gate left on the admitted Pod
            # re-creates it; the policy Pod (and its address) stays.
            egress = [(pol_ip, POLICY_PORT)]
            preflight_left = int(self.preflight_retries)
            start_failures = 0
            avoid: list = []
            rec['sim_attempts'] = []
            with ph.phase('sim_pod_create'):
                current = await self._create_sim(kube, cdir, ph, uids, sims, base, sim_run, 1, order_id,
                                                 sim_res, egress, deadline_sim, intents=intents)
            with ph.phase('policy_pod_ready'):
                env = await pol_task
            ready_pod = await asyncio.to_thread(kube.get_pod, env.pod_name) or {}
            rec['pods']['policy'].update(name=env.pod_name, uid=env.pod_uid,
                                         node=(ready_pod.get('spec') or {}).get('nodeName'))
            if ((ready_pod.get('status') or {}).get('podIP') != pol_ip
                    or (ready_pod.get('metadata') or {}).get('uid') != env.pod_uid):
                # e.g. an init-container retry on another node: the simulator's egress list is stale
                raise RuntimeError(f'policy Pod address changed after the simulator egress list was fixed '
                                   f'({pol_ip} -> {(ready_pod.get("status") or {}).get("podIP")})')
            while True:
                n = current['attempt']
                att = {'attempt': n, 'name': current['name'], 'uid': current['uid']}
                rec['sim_attempts'].append(att)
                retry = None
                rejected = None
                with ph.phase(f'sim_pod_ready:{n}'):
                    try:
                        # the wait also watches for a scheduling gate left on the admitted Pod
                        qwatch = QueueWatch(kube, current['name'], current['uid'],
                                            used_sec=sum(a.get('queue', {}).get('queued_s') or 0
                                                         for a in rec['sim_attempts'] if isinstance(a.get('queue'), dict)),
                                            log=lambda kind, **f: ph.log(kind, role='simulator', **f))
                        try:
                            pod = await asyncio.to_thread(call_queue_aware, wait_ready_watched, kube, current['name'],
                                                          self.start_timeout_sec, queue_watch=qwatch)
                        finally:
                            att['queue'] = qwatch.record()
                    except Exception as exc:
                        current['pvc_uid'] = await asyncio.to_thread(kube.owned_pvc_uid, current['pvc'],
                                                                     current['uid'])
                        gate = None
                        if isinstance(exc, SchedulingGateStalled):
                            gate = await self._gate_stalled(kube, current, rec['sim_attempts'], exc)
                            rejected = None if gate is None else (gate.get('assigned_node'), str(exc)[:500])
                        else:
                            rejected = await self._admission_rejected(kube, current, rec['sim_attempts'])
                        if rejected is None:
                            raise await asyncio.to_thread(
                                pod_start_failed, kube, current['name'], current['uid'], exc,
                                {current['pvc']: current['pvc_uid']} if current['pvc_uid'] else None) from exc
                        if gate is not None:
                            att.update(reason='scheduling_gate_stalled', node=rejected[0], gate_stall=gate,
                                       start_error=f'{type(exc).__name__}: {exc}'[:500])
                        else:
                            att.update(reason='admission_rejected', node=rejected[0], rejection=rejected[1],
                                       start_error=f'{type(exc).__name__}: {exc}'[:500])
                    if rejected is None:
                        current['pvc_uid'] = await asyncio.to_thread(kube.owned_pvc_uid, current['pvc'],
                                                                     current['uid'])
                        if current['pvc_uid']:
                            uids.setdefault('pvcs', {})[current['pvc']] = current['pvc_uid']
                        _write(cdir / 'uids.json', uids)
                if rejected is not None:
                    # Kubelet admission rejection (OutOfcpu etc., no container ran): delete
                    # this attempt, avoid its node for this case only, create the next attempt. Own
                    # count (at most START_RETRIES), separate from the pre-flight and start-up budgets.
                    # A scheduling gate left on the admitted Pod is handled the same way
                    # and shares that count; its record (gates, Workload conditions, assigned node) is
                    # logged before the Pod is deleted, and the node is avoided only when the
                    # Workload's assignment names one.
                    if att['reason'] == 'scheduling_gate_stalled':
                        what = f'scheduling gate stalled, assigned node {rejected[0]}'
                        ph.log('sim_scheduling_gate_stalled', attempt=n, name=current['name'],
                               uid=current['uid'], node=rejected[0], gate_stall=att['gate_stall'])
                    else:
                        what = f'admission rejected on {rejected[0]}'
                        ph.log('sim_admission_rejected', attempt=n, name=current['name'], uid=current['uid'],
                               node=rejected[0], rejection=rejected[1])
                    with ph.phase(f'sim_delete:{n}'):
                        att['cleanup'] = await self._delete_sim(kube, current, intents)
                    if not att['cleanup']['all_gone']:
                        raise RuntimeError(f'simulator attempt {n} ({what}) '
                                           'not confirmed gone; no further attempt')
                    if rejected[0] is not None:
                        avoid.append(rejected[0])
                    with ph.phase('sim_pod_create'):
                        current = await self._create_sim(kube, cdir, ph, uids, sims, base, sim_run, n + 1, order_id,
                                                         sim_res, egress, deadline_sim, avoid=tuple(avoid),
                                                         intents=intents)
                    continue
                sim_ip, node = pod['status']['podIP'], pod['spec'].get('nodeName')
                att.update(node=node, ip=sim_ip)
                sim_name, sim_uid, sim_pvc = current['name'], current['uid'], current['pvc']
                rec['pods']['simulator'] = {'name': sim_name, 'uid': sim_uid, 'ip': sim_ip, 'node': node,
                                            'egress': [list(e) for e in egress], 'attempt': n}
                overlay_sets = tuple(getattr(task, 'sim_overlay_sets', tuple)())
                sim = FinalSimPod(kube, sim_name, sim_uid, task.runtime_root, case, skip_site=task.sim_skip_site(),
                                  **({'overlay_sets': overlay_sets} if overlay_sets else {}))
                sim.node = node                    # c3_simstart's pre-flight log records it
                # ------------------------------------------------------------ (i) network check
                with ph.phase(f'network_check:{n}'):
                    rec['network'] = await self._network_check(env, sim, pol_ip, sim_ip, cdir)
                    if not rec['network']['ok']:
                        raise RuntimeError(f'network check failed: {rec["network"]}')
                with ph.phase(f'sim_upload_runtime:{n}'):
                    rec['upload'] = await asyncio.to_thread(sim.upload_runtime, lambda r: ph.log('sim_upload', **r))
                    _write(cdir / f'sim_upload_{n}.json', rec['upload'])
                # ------------------------------------------------------------ pre-flight render (GPU)
                if self.preflight_timeout:
                    with ph.phase(f'sim_preflight:{n}'):
                        pf = await asyncio.to_thread(sim.preflight_render, self.preflight_timeout)
                        _write(cdir / f'preflight_{n}.json', pf)
                        att['preflight'] = {k: pf.get(k) for k in ('ok', 'seconds', 'gpu_uuid', 'reason',
                                                                   'render_line')}
                        att['gpu_uuid'] = pf.get('gpu_uuid')
                        if not pf.get('ok'):
                            retry = 'preflight_failed'
                if retry is None:
                    with ph.phase(f'sim_tls:{n}'):
                        await asyncio.to_thread(sim.install_tls, cdir)
                    session_id = uuid.uuid4().hex
                    roles = {'agent': dict(role='agent', uid=env.pod_uid, workload_uid='pod/' + env.pod_uid,
                                           worker=pol_name, workspace_id=f'{pol_name}-{podspec.WORK_VOLUME}'),
                             'simulator': dict(role='simulator', uid=sim_uid, workload_uid='pod/' + sim_uid,
                                               worker=sim_name, workspace_id=sim_pvc)}
                    request = {'run_id': run_id, 'task_id': self.task_id, 'profile': ctx['profile'],
                               'roles': roles, 'case_id': case, 'session_mode': 'policy',
                               'active_seconds': CASE_SECONDS, 'native_freeze_sha256': frozen['receipt_sha256']}
                    request_sha = _sha(json.dumps(request, sort_keys=True).encode())
                    ctask = copy.copy(task)
                    ctask.case_id = case
                    bridge = ctask.bridge_config(ctx, session_id=session_id, request_sha256=request_sha,
                                                 roles=roles, session_mode='policy', active_seconds=CASE_SECONDS)
                    server = ctask.server_config(ctx, bridge, stage='evaluation', seconds=CASE_SECONDS,
                                                 feedback_config=feedback, startup=startup)
                    _write(cdir / 'service_request.json', {'request': request, 'request_sha256': request_sha,
                                                           'server_config': server, 'attempt': n})
                    identity = dict(session_id=session_id, protocol_version=ctx['protocol_version'],
                                    contract_sha256=ctx['contract_sha256'])
                    with ph.phase(f'sim_server_startup:{n}'):
                        await asyncio.to_thread(sim.put_private, PRIVATE + '/server.json', json.dumps(server).encode())
                        await asyncio.to_thread(sim.put_private, PRIVATE + '/control.json', json.dumps(dict(
                            host='127.0.0.1', port=sim_pod.SERVER_PORT, tls_dir=PRIVATE + '/tls',
                            session_id=session_id)).encode())
                        proc = await asyncio.to_thread(sim.start, 'server', sim_pod.python_argv(
                            '-m', 'caesrbench.tasks.c3_common.session', 'server', '--config',
                            PRIVATE + '/server.json'), sim_pod.service_env())
                        ph.log('server_started', **proc)
                        cap = (startup['scene'] + startup['first_render'] + startup['subsequent_render']
                               + startup['initial_observation'] + 30)
                        try:
                            await asyncio.to_thread(
                                c3_simstart.wait_ready_watching, sim, server['ready'], cap, 'server', node=node,
                                log=lambda ev, **f: ph.log(ev, **f))
                        except (c3_simstart.SimStartupStalled, RuntimeError, TimeoutError) as exc:
                            retry = 'startup_failed'
                            att['startup_error'] = f'{type(exc).__name__}: {exc}'[:1500]
                            if isinstance(exc, c3_simstart.SimStartupStalled):
                                att['stall'] = exc.record()
                    try:
                        raw = await asyncio.to_thread(sim.exec, ['cat', PRIVATE + '/startup.json'], timeout=30)
                        if raw.returncode == 0:
                            (cdir / f'startup_{n}.json').write_bytes(raw.stdout[:1 << 20])
                            st = json.loads(raw.stdout)
                            att['startup_rows'] = [(r.get('stage'), round(r.get('elapsed_s') or 0, 1))
                                                   for r in st.get('rows') or []]
                            att['startup_status'] = st.get('status')
                    except Exception:  # noqa: BLE001 - evidence only
                        pass
                if retry is None:
                    break
                # ------------------------------------------------------------ failed attempt: re-create
                att['reason'] = retry
                att['diagnostics'] = await asyncio.to_thread(
                    c3_simstart.capture_diagnostics, sim, cdir / f'sim_diagnostics_{n}.txt')
                ph.log('sim_attempt_failed', **{k: v for k, v in att.items() if k != 'diagnostics'})
                with ph.phase(f'sim_delete:{n}'):
                    att['cleanup'] = await self._delete_sim(kube, current, intents)
                if not att['cleanup']['all_gone']:
                    raise RuntimeError(f'simulator attempt {n} not confirmed gone; no further attempt')
                preflight_left, start_failures = next_sim_attempt(
                    retry, preflight_left, start_failures, max_start, rec['sim_attempts'])
                if retry == 'preflight_failed' and att.get('node'):
                    # a freed bad GPU is often handed straight back: avoid that node for this case only
                    avoid.append(att['node'])
                with ph.phase('sim_pod_create'):
                    current = await self._create_sim(kube, cdir, ph, uids, sims, base, sim_run, n + 1, order_id,
                                                     sim_res, egress, deadline_sim, avoid=tuple(avoid),
                                                     intents=intents)
            with ph.phase('sim_startup_probe'):
                obs = await asyncio.to_thread(sim.control, dict(identity, op='observe',
                                                                request_id=server['startup_probe_id']), 240)
                if obs.get('ok') is not True or 'observation' not in obs:
                    raise RuntimeError(f'startup probe failed: {obs.get("error")}')
            # ---------------------------------------------------------------- trusted driver
            with ph.phase('driver_start'):
                await asyncio.to_thread(sim.put_private, PRIVATE + '/driver/c3_policy_driver.py',
                                        DRIVER.read_bytes(), '644')
                dcfg = dict(case=case, task_id=self.task_id, profile=ctx['profile'], session_id=session_id,
                            protocol_version=ctx['protocol_version'], contract_sha256=ctx['contract_sha256'],
                            tls_dir=PRIVATE + '/tls', server_host='127.0.0.1', server_port=sim_pod.SERVER_PORT,
                            policy_host=pol_ip, policy_port=POLICY_PORT, feedback_config=feedback, seed=0,
                            manifest_observation=frozen.get('observation'), report=PRIVATE + '/case.json',
                            ready=PRIVATE + '/driver-ready.json', go=PRIVATE + '/driver-go.json', go_timeout=900)
                await asyncio.to_thread(sim.put_private, PRIVATE + '/driver.json', json.dumps(dcfg).encode())
                rec['driver_process'] = await asyncio.to_thread(sim.start, 'driver', sim_pod.python_argv(
                    PRIVATE + '/driver/c3_policy_driver.py', '--config', PRIVATE + '/driver.json'),
                    sim_pod.service_env())
                ready = json.loads(await asyncio.to_thread(sim.wait_file, dcfg['ready'], 300, 'driver', 1.0))
                rec['driver_options'] = {k: ready.get(k) for k in ('options', 'observation_options', 'shared_d9')}
                _write(cdir / 'driver_ready.json', ready)
            # ---------------------------------------------------------------- activation (1200 s)
            with ph.phase('activate'):
                prep = await asyncio.to_thread(sim.control, dict(identity, op='__harbor_prepare'), 60)
                if prep.get('ok') is not True:
                    raise RuntimeError(f'__harbor_prepare refused: {prep.get("error")}')
                started, issued = time.monotonic(), int(time.time())
                act = await asyncio.to_thread(sim.control, activation_request(
                    ctx, bridge, prep['sample'], started, issued, time.monotonic()), 60)
                if (act.get('ok') is not True or act.get('session_id') != session_id
                        or act.get('role') != 'simulator' or not 0 < act.get('remaining_seconds', 0) <= CASE_SECONDS):
                    raise RuntimeError(f'activation refused: {act.get("error") or act}')
                host_deadline = started + CASE_SECONDS
                rec['activation'] = {'utc': _utc(), 'issued_unix': issued, **{k: act.get(k) for k in (
                    'clock_id', 'remaining_seconds', 'deadline_monotonic')}}
                go = {'deadline_monotonic': act['deadline_monotonic'], 'clock_id': act.get('clock_id')}
                await asyncio.to_thread(sim.put_private, dcfg['go'], json.dumps(go).encode(), '644')
                bridge_exec = await env.start_detached(bridge_argv, cwd='/work')
                ph.log('bridge_started', exec_id=bridge_exec)
            # ---------------------------------------------------------------- wait
            with ph.phase('case_run'):
                limit_at = started + CASE_SECONDS + HOST_GRACE_SECONDS
                while await asyncio.to_thread(sim.alive, 'driver'):
                    if time.monotonic() >= limit_at:
                        rec['host_limit_expired'] = True
                        await self._stop_driver(sim, rec)
                        break
                    await asyncio.sleep(3)
                rec['seconds'] = round(time.monotonic() - started, 3)
                rec['finished_before_case_deadline'] = time.monotonic() < host_deadline
            await self._finish_policy(env, bridge_exec, cdir, rec)
            with ph.phase('terminate'):
                try:
                    term = await asyncio.to_thread(sim.control, dict(identity, op='__terminate', reason='finish'), 90)
                    _write(cdir / 'terminate.json', term)
                except Exception as exc:  # noqa: BLE001 - the server saves at exit too
                    rec['terminate_error'] = str(exc)[:500]
            with ph.phase('collect'):
                rec['collected'] = await self._collect(sim, cdir / 'simulator')
            with ph.phase('host_check'):
                rec['check'] = self._check(case, cdir / 'simulator', rec, feedback=feedback,
                                            horizon=action_limit(self.task_id))
        except BaseException as exc:  # noqa: BLE001 - recorded; cleanup below
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
            if isinstance(exc, PodStartFailed):
                rec['pod_start_failed'] = exc.record()
            ph.log('case_error', error=rec['error'])
            if sim is not None and 'collected' not in rec:
                try:
                    rec['collected'] = await self._collect(sim, cdir / 'simulator')
                except Exception as e:  # noqa: BLE001
                    rec['collect_error'] = str(e)[:300]
        finally:
            rec['cleanup'] = await self._teardown(kube, ph, cdir, holder, env, pol_task, pol_run, sims, uids,
                                                  intents=intents)
            rec['cleanup_all_gone'] = rec['cleanup']['all_gone']
            rec['uids'] = uids
        check = rec.get('check') or {}
        rec['status'] = check.get('status') or 'infrastructure_error'
        rec['scored'] = bool(check.get('scored'))
        rec['score'] = check.get('score')
        rec['success'] = check.get('success')
        rec['timings'] = ph.timings
        rec['end_utc'] = _utc()
        _write(cdir / 'case_result.json', rec)
        return rec

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _wait_ip(kube, name: str, pol_task) -> str:
        while True:
            if pol_task.done():
                env = pol_task.result()           # raises the start failure
                pod = await asyncio.to_thread(kube.get_pod, env.pod_name)
                return pod['status']['podIP']
            pod = await asyncio.to_thread(kube.get_pod, name)
            ip = ((pod or {}).get('status') or {}).get('podIP')
            if ip:
                return ip
            await asyncio.sleep(3)

    @staticmethod
    async def _network_check(env, sim, pol_ip: str, sim_ip: str, cdir: Path) -> dict:
        """Before any policy code runs: the policy Pod initiates nothing (EGRESS_PROBE, the
        simulator Pod on 9443/7443/22, the Kubernetes API); the simulator Pod reaches the policy
        Pod on the bridge port (a one-shot listener) and nothing else (EGRESS_PROBE)."""
        out: dict = {}
        k = getattr(env, 'kube', None)      # Docker: neutral target instead of the cluster service address
        r = await env.exec(f'/usr/bin/python3 -I -c {shlex.quote(probe_script(EGRESS_PROBE, k))}', cwd='/work',
                           timeout_sec=120)
        out['policy_egress_probe'] = egress_probe_verdict(r.stdout)
        r = await env.exec(f'/usr/bin/python3 -I -c {shlex.quote(probe_script(POLICY_PROBE, k))} {shlex.quote(sim_ip)}',
                           cwd='/work', timeout_sec=120)
        targets = _parse(r.stdout, 'WB_POLICY_PROBE=')
        out['policy_to_simulator'] = {'targets': targets,
                                      'ok': bool(targets) and all(v != 'connected' for v in targets.values())}
        listener = await env.start_detached(f'/usr/bin/python3 -I -c {shlex.quote(LISTEN_ONCE)} {POLICY_PORT} 90',
                                            cwd='/work')
        reach = None
        for _ in range(10):
            await asyncio.sleep(1)
            rr = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-I', '-c', CONNECT, pol_ip,
                                                    str(POLICY_PORT)], timeout=60)
            reach = _parse(rr.stdout.decode(errors='replace'), 'WB_CONNECT=')
            if reach and reach.get('read') == 'WBOK\n':
                break
        lres = None
        for _ in range(30):
            lres = await env.poll_detached(listener)
            if lres is not None:
                break
            await asyncio.sleep(1)
        if lres is None:
            await env.kill_detached(listener)
        out['simulator_to_policy'] = {'connect': reach, 'listener_stdout': (lres.stdout if lres else '')[-300:],
                                      'ok': bool(reach and reach.get('read') == 'WBOK\n')}
        rr = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-I', '-c', probe_script(EGRESS_PROBE, k)],
                                     timeout=120)
        out['simulator_egress_probe'] = egress_probe_verdict(rr.stdout.decode(errors='replace'))
        rr = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-I', '-c', CONNECT, pol_ip, '22'], timeout=60)
        other = _parse(rr.stdout.decode(errors='replace'), 'WB_CONNECT=') or {}
        out['simulator_to_policy_other_port'] = {'result': other, 'ok': 'read' not in other}
        keys = ['policy_egress_probe', 'policy_to_simulator', 'simulator_to_policy', 'simulator_egress_probe',
                'simulator_to_policy_other_port']
        if k is not None and not scheduler_present(k) and hasattr(k, 'probe_isolation'):
            # Docker: the simulator joined the policy Pod's network, where ports cannot be restricted;
            # no simulator port may be open to the policy (full TCP sweep from the policy Pod).
            iso = await asyncio.to_thread(k.probe_isolation, env.pod_name, container=podspec.MAIN_CONTAINER)
            out['policy_peer_sweep'] = {'ok': iso['ok'], 'peers': (iso.get('result') or {}).get('peers'),
                                        'unexpected_peer_ports': iso.get('unexpected_peer_ports')}
            keys.append('policy_peer_sweep')
        out['ok'] = all(out[x]['ok'] for x in keys)
        _write(cdir / 'network_check.json', out)
        return out

    @staticmethod
    async def _stop_driver(sim, rec: dict) -> None:
        from caesrbench.harbor.c3_pair_run import STOP
        try:
            r = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-c', STOP,
                                                   json.dumps(sim.processes['driver'])], timeout=60)
            rec['driver_stopped'] = r.stdout.decode(errors='replace')[-300:]
        except Exception as exc:  # noqa: BLE001
            rec['driver_stop_error'] = str(exc)[:300]

    @staticmethod
    async def _finish_policy(env, bridge_exec, cdir: Path, rec: dict) -> None:
        """Stop every policy-side process; keep the bridge's bounded output as diagnostics."""
        if env is None:
            return
        try:
            rec['policy_leftover_after_kill'] = await env.kill_all()
        except Exception as exc:  # noqa: BLE001
            rec['policy_kill_error'] = str(exc)[:300]
        if bridge_exec:
            try:
                res = await env.poll_detached(bridge_exec)
                if res is not None:
                    (cdir / 'bridge.stderr').write_text((res.stderr or '')[-STDERR_KEEP:])
                    (cdir / 'bridge.stdout').write_text((res.stdout or '')[-STDERR_KEEP:])
                    rec['bridge_exit'] = res.return_code
            except Exception as exc:  # noqa: BLE001
                rec['bridge_output_error'] = str(exc)[:300]

    @staticmethod
    async def _collect(sim, dest: Path) -> dict:
        sizes = await asyncio.to_thread(sim.file_sizes, COLLECT)
        limits = {'case.json': CASE_REPORT_MAX, 'world-result.json': WORLD_RESULT_MAX}
        take = [n for n, v in sizes.items() if v['regular'] and v['bytes'] <= limits.get(n, OTHER_FILE_MAX)]
        refused = {n: v for n, v in sizes.items() if n not in take}
        # archive retries only: the server rewrites world-audit.json after
        # the __terminate reply; a failure after the retries is handled as before
        got = await asyncio.to_thread(sim.collect, dest, tuple(take), 512 << 20,
                                      attempts=sim_pod.STOP_COLLECT_ATTEMPTS,
                                      retry_wait=sim_pod.COLLECT_RETRY_WAIT) if take else []
        out = {'sizes': sizes, 'taken': got, 'refused': refused}
        tries = (getattr(sim, 'collect_report', None) or {}).get('tar_attempts') if take else None
        if isinstance(tries, int) and tries > 1:
            out['collect_attempts'] = tries   # only when the first archive attempt failed
        return out

    @staticmethod
    def _check(case: str, sdir: Path, rec: dict, *, feedback: dict, horizon: int) -> dict:
        log = (sdir / 'driver.log').read_text(errors='replace') if (sdir / 'driver.log').is_file() else ''
        line = _parse(log, 'WB_POLICY_DRIVER=')
        raw = (sdir / 'case.json').read_bytes() if (sdir / 'case.json').is_file() else None
        report = load_report(sdir / 'case.json', CASE_REPORT_MAX) if raw is not None else None
        world = load_report(sdir / 'world-result.json', WORLD_RESULT_MAX) if (sdir / 'world-result.json').is_file() else None
        options = (rec.get('driver_options') or {}).get('options') or {}
        check = check_case(case, report, world, feedback=feedback,
                           fault_disqualifies_success=bool(options.get('fault_disqualifies_success')),
                           horizon=horizon, driver_line=line, raw_report=raw)
        if rec.get('host_limit_expired') and check.get('status') != 'infrastructure_error':
            check.update(status='infrastructure_error', scored=False, score=None, row=None)
            check['problems'].append('host case limit (1200 s + 180 s) expired')
        if line is None:
            check['problems'].append('driver completion line missing')
        check['driver_line'] = line
        return check

    @staticmethod
    async def _admission_rejected(kube, current: dict, attempts: list) -> tuple[str, str] | None:
        """``(node, reason)`` when simulator attempt ``current`` (its wait for readiness failed) was
        refused by its node's kubelet at admission (:func:`kube.admission_rejection`), the Pod read now
        is still this attempt (same UID), it was bound to a node, and fewer than ``START_RETRIES``
        earlier attempts of this case were admission rejections or stalled scheduling gates (one
        shared count); otherwise ``None`` (no retry)."""
        if sum(1 for a in attempts if a.get('reason') in START_RETRY_REASONS) >= START_RETRIES:
            return None
        try:
            pod = await asyncio.to_thread(kube.get_pod, current['name'])
        except Exception:  # noqa: BLE001 - not retried without reading our own object
            return None
        if not current.get('uid') or ((pod or {}).get('metadata') or {}).get('uid') != current['uid']:
            return None
        node = ((pod or {}).get('spec') or {}).get('nodeName')
        reason = admission_rejection(pod)
        if not node or not reason:
            return None
        return node, reason

    @staticmethod
    async def _gate_stalled(kube, current: dict, attempts: list, exc: SchedulingGateStalled) -> dict | None:
        """The recognition record (``exc.detail``; ``assigned_node`` may be None) when simulator
        attempt ``current`` kept a scheduling gate after its Kueue Workload was admitted (raised
        by :func:`kube.wait_ready_watched`), the Pod read now is still this attempt (same UID)
        and fewer than ``START_RETRIES`` earlier attempts of this case were admission rejections or
        stalled gates (one shared count); otherwise ``None`` (no retry)."""
        if sum(1 for a in attempts if a.get('reason') in START_RETRY_REASONS) >= START_RETRIES:
            return None
        try:
            pod = await asyncio.to_thread(kube.get_pod, current['name'])
        except Exception:  # noqa: BLE001 - not retried without reading our own object
            return None
        if not current.get('uid') or ((pod or {}).get('metadata') or {}).get('uid') != current['uid']:
            return None
        return dict(exc.detail)

    async def _create_sim(self, kube, cdir, ph, uids, sims, base, sim_run, n, order_id, sim_res, egress,
                          deadline_pod, avoid=(), intents=None) -> dict:
        """Create simulator attempt ``n`` (name ``<base>-sim<n>``, own run label); UID recorded at once.
        ``avoid``: nodes where this case's pre-flight failed or whose kubelet rejected an attempt at
        admission (case-local, never a global exclusion). ``intents``: the case's
        :class:`sweep.Intents` (``<case>/intents.jsonl``); the intent is on disk before the create
        request goes out, and a create interrupted by cancellation is waited for (:func:`sweep.create`)."""
        name, run = f'{base}-sim{n}', f'{sim_run}{n}'
        spec = sim_pod.build_sim_pod(
            name=name, order_id=order_id, labels={RUN_LABEL: run}, cpu=str(sim_res['cpu_limit']),
            memory=f'{sim_res["memory_limit_mib"]}Mi', gpu_count=int(sim_res['gpu_count']),
            node_selector=sim_pod.H100_SELECTOR if sim_res['gpu_count'] else None,
            active_deadline_seconds=deadline_pod,
            exclude_nodes=tuple(dict.fromkeys((*self.sim_exclude_nodes, *avoid))))
        spec['metadata']['labels']['caesrbench-agentpod-role'] = 'final-simulator'
        del spec['spec']['containers'][0]['ports']
        spec = sim_firewall(spec, egress)
        errors = check_sim_spec(spec, egress)
        _write(cdir / f'{name}.spec.json', spec)
        if errors:
            raise RuntimeError('simulator Pod spec refused: ' + '; '.join(errors))
        s = {'attempt': n, 'name': name, 'uid': None, 'pvc': f'{name}-{sim_pod.WORK_VOLUME}', 'pvc_uid': None,
             'run': run, 'cleanup': None}
        sims.append(s)
        try:
            s['uid'] = await sweep_mod.create(kube.apply, spec, intents, role='final-simulator')
        except BaseException:   # the create may have succeeded: a Pod with our run label is ours
            s['uid'] = await asyncio.to_thread(kube.recover_created, spec, RUN_LABEL)
            raise
        finally:
            if s['uid']:
                uids.setdefault('pods', {})[name] = s['uid']
                _write(cdir / 'uids.json', uids)
        ph.log('sim_created', name=name, uid=s['uid'], attempt=n)
        return s

    @staticmethod
    async def _delete_sim(kube, s: dict, intents=None) -> dict:
        """Delete one simulator attempt with its UID precondition; confirm Pod, PVC and label gone.
        Then sweep (:func:`sweep.sweep`) this attempt: its intent without a recorded UID by
        name, and objects with its run label AND its name as prefix; deleted by UID, confirmed gone.
        ``all_gone`` needs the sweep to be ``clean`` (``unknown``/``not_clean`` never are)."""
        out: dict = {}
        if s['uid']:
            if s['pvc_uid'] is None:
                s['pvc_uid'] = await asyncio.to_thread(kube.owned_pvc_uid, s['pvc'], s['uid'])
            try:
                out['deleted'] = await asyncio.to_thread(kube.delete, s['name'], s['uid'], 'pod')
            except Exception as exc:  # noqa: BLE001
                out['delete_error'] = str(exc)[:500]
            out['pod_gone'] = await asyncio.to_thread(kube.confirm_gone, s['name'], s['uid'], 'pod', 180)
            out['pvc_gone'] = True if not s['pvc_uid'] else await asyncio.to_thread(
                kube.confirm_gone, s['pvc'], s['pvc_uid'], 'pvc', 180)
        records = [r for r in (intents.records if intents is not None else []) if r.get('name') == s['name']]
        swept = out['sweep'] = await sweep_mod.sweep(kube, records, label_key=RUN_LABEL, label_values=[s['run']],
                                                     prefix=s['name'])
        listed = await asyncio.to_thread(kube.run, ['get', 'pods,pvc', '-l', f'{RUN_LABEL}={s["run"]}', '-o', 'name'])
        out['left_by_label'] = listed.stdout.decode(errors='replace').split()
        out['uids'] = {'pod': s['uid'], 'pvc': s['pvc_uid']}
        out['all_gone'] = bool(out.get('pod_gone', s['uid'] is None) and out.get('pvc_gone', s['uid'] is None)
                               and listed.returncode == 0 and not out['left_by_label'] and swept['clean'] is True)
        s['cleanup'] = out
        return out

    async def _teardown(self, kube, ph, cdir, holder, env, pol_task, pol_run, sims, uids, intents=None) -> dict:
        """Policy Pod: :func:`stop_pod` (UID, label and its own sweep). Simulator attempts: each
        not yet confirmed gone through :meth:`_delete_sim`, then one sweep over all attempts of the
        case (``sim_sweep``: every intent, the attempts' run labels AND the case's ``<base>-sim``
        prefix). ``all_gone`` needs every part, and ``sim_sweep`` to be ``clean``."""
        out: dict = {}
        with ph.phase('teardown'):
            if pol_task is not None and not pol_task.done():
                pol_task.cancel()
                await asyncio.gather(pol_task, return_exceptions=True)
            env = env or holder.get('env')
            if env is not None and env.pod_uid:
                uids.setdefault('pods', {})[env.pod_name] = env.pod_uid
            out['policy'] = await stop_pod(env, kube, pol_run)
            out['simulators'] = []
            for s in sims:
                if not (s['cleanup'] or {}).get('all_gone'):
                    await self._delete_sim(kube, s, intents)
                if s['pvc_uid']:
                    uids.setdefault('pvcs', {})[s['pvc']] = s['pvc_uid']
                out['simulators'].append({'attempt': s['attempt'], 'name': s['name'], **s['cleanup']})
            swept = None
            if sims:
                first = sims[0]
                prefix = first['name'][:len(first['name']) - len(str(first['attempt']))]   # '<base>-sim'
                swept = out['sim_sweep'] = await sweep_mod.sweep(
                    kube, intents if intents is not None else [], label_key=RUN_LABEL,
                    label_values=[s['run'] for s in sims], prefix=prefix)
            sim_names = {s['name'] for s in sims}
            sim_pvcs = {s['pvc'] for s in sims}
            pol_uids = {'pods': {k: v for k, v in (uids.get('pods') or {}).items() if k not in sim_names},
                        'pvcs': {k: v for k, v in (uids.get('pvcs') or {}).items() if k not in sim_pvcs}}
            from caesrbench.agentpod.evaluate_common import all_created_confirmed
            out['all_gone'] = bool(out['policy']['all_gone'] and all(x['all_gone'] for x in out['simulators'])
                                   and all_created_confirmed(pol_uids, [out['policy']])
                                   and (swept is None or swept['clean'] is True))
        _write(cdir / 'uids.json', uids)
        _write(cdir / 'cleanup.json', out)
        return out
