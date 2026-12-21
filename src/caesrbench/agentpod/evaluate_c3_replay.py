"""Model-free D8 final evaluation of an accepted submission: replay the frozen actions.

    PYTHONPATH=src python3 -m caesrbench.agentpod.evaluate_c3_replay \\
        --task D8.3 --run-dir .cache/harbor/agentpod/<order>/<run>   (its accepted submission) \\
        --out .cache/harbor/agentpod/<order>/<eval-dir>
    ... --submission <directory with the accepted files> --out <dir>

1. Host: a bounded copy of the submission as untrusted data (``received/``: regular files
   and directories only, links refused, at most 1 GiB / 100000 entries, the harness's own
   limits for /work/submission), the existing D8 format check on that copy
   (``harbor.tasks.d8.validate_submission``), exact copy of the validated files
   (``accepted/``), the original native freeze with the package's explicit contract
   (D8.2-D8.5: ``c3_common.d8_submission.Submission.freeze`` with the task's pinned action
   schema; D8.1: ``tasks.d8_1_cable_assembly.submission.freeze``) -> ``frozen/freeze.json``.
   Only our package's code runs; nothing from the submission is imported or executed.
2. A **fresh** trusted simulator Pod (the package's ``replay`` stage resources; no
   agent Pod, no proxy, no front end, nothing listening; an empty egress list:
   the agent Pod's firewall init container, checked by a probe), the prepared runtime
   streamed in unchanged, the frozen bytes staged at ``c3-private/frozen``.
3. The original replay helper of ``harbor.c3_native_replay`` (``REPLAY`` for D8.1,
   ``VARIANT_REPLAY`` = both replays for D8.2-D8.5, i.e.
   ``wave1_replay.replay_frozen``) under its own 1200-second clock (``task.replay_seconds``:
   D8.1 7100 s, D8.4 2000 s, the helper's clock bound replaced by ``replay_script``), calibrated
   against a remote monotonic sample, started through ``c3_pair_run.REMOTE_RUN``
   with the original native loader line and the replay role environment.
4. ``replay.json`` copied out; on the host: sha256/size equal the helper's
   receipt, the report identity checks of ``run_native_replay`` (schema, task,
   profile, no renderer, frozen files/rows equal the freeze receipt, replay count)
   and the frozen files re-hashed.
5. Always: delete the Pod with its UID precondition, confirm Pod and PVC gone by UID.

Writes ``evaluation.json`` (overview, score), ``accepted/``, ``frozen/``,
``replay.json``, ``replay_pod.json``, ``phases.jsonl``, ``helper.json``.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import sys
import time
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace

from caesrbench.agentpod import podspec, sim_pod
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.evaluate_common import (EGRESS_PROBE, copy_tree_bounded, PodStartFailed, egress_probe_verdict, offline_firewall,
                                                pod_start_failed, raw_attempts_gone, ready_attempt,
                                                raw_queue_planner, retry_rejected_raw_pod, load_slot_extension_sec,
                                                raw_initial_queue)
from caesrbench.agentpod.backend import get_backend, probe_script
from caesrbench.agentpod.backend_common import (
    PodBackend, KubeError, QueueWatch, call_queue_aware, wait_ready_watched)
from caesrbench.agentpod.runner import RUN_LABEL, _Phases, _pod_times, _utc, _write
from caesrbench.agentpod.tasks_c3 import C3Task

REPO = Path(__file__).resolve().parents[3]
REPLAY_SECONDS = 1200
REPLAY_CLOCK_CHECK = '0<remaining<=1200'   # the helper's own clock bound (harbor.c3_native_replay.REPLAY)
SUBMISSION_COPY_MAX_BYTES = 1 << 30      # environment.max_transfer_bytes: the harness copy of /work/submission
SUBMISSION_COPY_MAX_ENTRIES = 100000     # environment.safe_extract max_members
REPORT_MAX_BYTES = 4 * 1024 ** 2
SAMPLE = "import json,time;print(json.dumps({'remote_monotonic':time.monotonic()}))"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _loaded_from(root: Path) -> list[str]:
    """Names of loaded modules whose file lies under ``root`` (must stay empty)."""
    root = str(Path(root).resolve())
    out = []
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, '__file__', None)
        if isinstance(f, str) and (f == root or f.startswith(root + '/')):
            out.append(name)
    return out


def freeze_on_host(task_id: str, source: Path, out: Path, effective_contract: dict) -> dict:
    """Bounded untrusted copy, format check, exact copy of the validated files, original native
    freeze (D8.1 with its own submission module). Returns the receipt."""
    from caesrbench.harbor.tasks.d8 import TASKS, task_spec, validate_submission
    from caesrbench.tasks.c3_common.artifact_identity import validate as validate_identity
    from caesrbench.tasks.c3_common.d8_submission import Submission
    from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext
    if task_id not in TASKS:
        raise ValueError(f'{task_id} is not a D8 task')
    if task_id == 'D8.1':
        from caesrbench.tasks.d8_1_cable_assembly import submission as d81_submission
    out, source = Path(out), Path(source)
    received = out / 'received'
    # untrusted data: regular files and directories only, links refused, bounded (raises ValueError)
    copy_tree_bounded(source, received, SUBMISSION_COPY_MAX_BYTES, SUBMISSION_COPY_MAX_ENTRIES)
    checked = validate_submission(task_id, received, root=REPO)
    if not checked.valid:
        raise ValueError('submission rejected by the D8 format check: ' + '; '.join(checked.reasons))
    accepted = out / 'accepted'
    accepted.mkdir(parents=True)
    for f in checked.files:
        if Path(f.path).name != f.path:
            raise ValueError(f'unexpected submission file name {f.path!r}')
        shutil.copyfile(received / f.path, accepted / f.path, follow_symlinks=False)
        if _sha((accepted / f.path).read_bytes()) != f.sha256:
            raise ValueError(f'{f.path} changed while copying')
    context = ExplicitContractContext.from_dict(effective_contract)
    task = TASKS[task_id]
    if task_id == 'D8.1':
        receipt = d81_submission.freeze(accepted, out / 'frozen', context=context)
    else:
        service = Submission(SimpleNamespace(SPEC=task_spec(task_id, REPO), PROFILE=task.profile,
                                             FINAL_MAX_TICKS=task.max_actions))
        receipt = service.freeze(accepted, out / 'frozen', context=context)
    validate_identity(receipt, task.profile, context=context)
    if json.loads((out / 'frozen' / 'freeze.json').read_text()) != receipt:
        raise ValueError('stored freeze receipt differs from the freezer result')
    leaked = [n for d in (source, received, accepted) for n in _loaded_from(d)]
    if leaked:
        raise RuntimeError(f'modules loaded from the submission: {leaked}')
    return {'receipt': receipt, 'files': {f.path: f.sha256 for f in checked.files},
            'replay_count': task.replay_count}


def replay_script(script: str, limit: int) -> str:
    """The replay helper for a ``limit``-second clock: the helper itself at 1200 s, else its clock bound
    ``0<remaining<=1200`` (exactly once in the helper) replaced by ``0<remaining<=<limit>``."""
    if limit == REPLAY_SECONDS:
        return script
    if type(limit) is not int or limit <= 0:
        raise ValueError(f'invalid replay limit {limit!r}')
    if script.count(REPLAY_CLOCK_CHECK) != 1:
        raise ValueError(f'replay helper has {script.count(REPLAY_CLOCK_CHECK)} clock bounds, expected 1')
    return script.replace(REPLAY_CLOCK_CHECK, f'0<remaining<={limit}')


def check_report(report: dict, *, task_id: str, profile: str, receipt: dict, count: int) -> list[str]:
    """The report identity checks of ``c3_native_replay.run_native_replay``."""
    bad = []
    if report.get('schema_version') != 'c3-wave1-replay-v1':
        bad.append('schema_version')
    if report.get('task_id') != task_id or report.get('profile') != profile:
        bad.append('task/profile')
    if report.get('renderer', 'missing') is not None:
        bad.append('renderer')
    if report.get('frozen') != {'files': receipt['files'], 'rows': receipt['rows']}:
        bad.append('frozen files/rows')
    if count == 1 and 'replay_bit_identical' in report:
        bad.append('replay count (1)')
    if count == 2 and type(report.get('replay_bit_identical')) is not bool:
        bad.append('replay count (2)')
    return bad


async def evaluate(source: Path, out: Path, *, task: C3Task, order_id: str = 's5b', kube: PodBackend | None = None,
                   start_timeout_sec: float = 1800) -> dict:
    from caesrbench.harbor.c3_native_replay import REPLAY, VARIANT_REPLAY
    from caesrbench.harbor.c3_pair_run import REMOTE_RUN
    limit = int(getattr(task, 'replay_seconds', REPLAY_SECONDS))
    script = replay_script(VARIANT_REPLAY if task.task_id != 'D8.1' else REPLAY, limit)
    out = Path(out).resolve()
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f'{out} is not empty')
    out.mkdir(parents=True, exist_ok=True)
    kube = kube or get_backend()
    run_id = f'{order_id}-{uuid.uuid4().hex[:6]}'
    ph = _Phases(out)
    intents = sweep_mod.Intents(out / sweep_mod.INTENT_FILE)   # before every create request
    overview: dict = {'run_id': run_id, 'task': task.task_id, 'source': str(source), 'start_utc': _utc(),
                      'ok': False, 'model_calls': 0, 'replay_limit_seconds': limit}
    name = uid = pvc = pvc_uid = None
    try:
        with ph.phase('host_freeze'):
            ctx = task.context()
            frozen = freeze_on_host(task.task_id, Path(source), out, ctx['effective_contract'])
            freeze_raw = (out / 'frozen' / 'freeze.json').read_bytes()
            overview.update(profile=ctx['profile'], contract_sha256=ctx['contract_sha256'],
                            freeze_receipt=frozen['receipt'], native_freeze_sha256=_sha(freeze_raw),
                            replay_count=frozen['replay_count'])
        res = task.budget()['harbor_execution']['stages']['replay']['resources']
        with ph.phase('replay_pod_start'):
            name = f'{podspec.NAME_PREFIX}{run_id}-replay'
            spec = sim_pod.build_sim_pod(name=name, order_id=order_id, labels={RUN_LABEL: run_id},
                                         cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                         gpu_count=int(res['gpu_count']),
                                         node_selector=sim_pod.H100_SELECTOR if res['gpu_count'] else None,
                                         active_deadline_seconds=int(start_timeout_sec + 3 * limit)
                                         + load_slot_extension_sec(2))   # runtime upload + frozen staging
            spec['metadata']['labels']['caesrbench-agentpod-role'] = 'replay'
            del spec['spec']['containers'][0]['ports']           # nothing listens in a replay Pod
            spec = offline_firewall(spec, volume=sim_pod.WORK_VOLUME)   # empty egress list
            errors = sim_pod.check_sim_pod(spec)
            _write(out / 'replay_pod.json', spec)
            if errors:
                raise RuntimeError('replay Pod spec refused: ' + '; '.join(errors))
            pvc = f'{name}-{sim_pod.WORK_VOLUME}'
            # A kubelet admission rejection (OutOfcpu etc., no container ran) deletes the Pod and its
            # PVC by UID and creates it again with that node excluded; before the replay clock.
            attempts = overview['start_attempts'] = []
            queue_used = 0.0      # queue time of every attempt of this Pod, one allowance
            plan = raw_queue_planner(kube, log=lambda kind, **f: ph.log(kind, role='replay', **f))   # queue planner
            while True:
                if await raw_initial_queue(plan, spec, attempts, name, queue_used_sec=queue_used):   # initial queue wait
                    queue_used += plan.last_wait_s                               # the wait, same allowance
                    errors = sim_pod.check_sim_pod(spec)
                    if errors:
                        raise RuntimeError('replay Pod spec refused: ' + '; '.join(errors))
                t0 = time.monotonic()
                try:
                    uid = await sweep_mod.create(kube.apply, spec, intents, role='replay')
                except BaseException:   # the create may have succeeded: a Pod with our run label is ours
                    uid = await asyncio.to_thread(kube.recover_created, spec, RUN_LABEL)
                    ph.log('replay_create_failed', name=name, recovered_uid=uid)
                    raise
                ph.log('replay_created', name=name, uid=uid, attempt=len(attempts) + 1)
                if plan is not None:
                    plan.created(spec['metadata']['labels'].get('kueue.x-k8s.io/queue-name'), uid)
                pvc_uid = await asyncio.to_thread(kube.owned_pvc_uid, pvc, uid)
                qwatch = QueueWatch(kube, name, uid, used_sec=queue_used,
                                    log=lambda kind, **f: ph.log(kind, role='replay', **f), planner=plan)
                try:
                    pod = await asyncio.to_thread(call_queue_aware, wait_ready_watched, kube, name, start_timeout_sec,   # gate watch
                                                  queue_watch=qwatch)                                # queue-aware
                except Exception as exc:
                    queue_used += qwatch.queued_s
                    overview.setdefault('queue', []).append(qwatch.record())
                    pvc_uid = pvc_uid or await asyncio.to_thread(kube.owned_pvc_uid, pvc, uid)
                    failure = await asyncio.to_thread(pod_start_failed, kube, name, uid, exc,
                                                      {pvc: pvc_uid} if pvc_uid else None)
                    if await retry_rejected_raw_pod(kube, name=name, uid=uid, spec=spec, check=sim_pod.check_sim_pod,
                                                    attempts=attempts, started=t0, exc=exc,
                                                    pvc_uids={pvc: pvc_uid}, log=ph.log):
                        _write(out / f'replay_pod.attempt-{len(attempts) + 1}.json', spec)
                        uid = pvc_uid = None
                        continue
                    raise failure from exc
                overview.setdefault('queue', []).append(qwatch.record())
                ready_attempt(attempts, uid, pod, t0)['queue'] = qwatch.record()
                if plan is not None:
                    overview['queue_plan'] = plan.summary()
                    overview['final_queue'] = plan.final_queue
                break
            pvc_uid = pvc_uid or await asyncio.to_thread(kube.owned_pvc_uid, pvc, uid)
            overview['pod_times'] = _pod_times(pod)
        sim = sim_pod.SimPod(kube, name, uid, task.runtime_root)
        with ph.phase('egress_probe'):
            r = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-I', '-c', probe_script(EGRESS_PROBE, kube)],
                                        timeout=120)
            overview['egress_probe'] = egress_probe_verdict(r.stdout.decode(errors='replace'))
            if not overview['egress_probe']['ok']:
                raise RuntimeError(f'replay Pod has egress: {overview["egress_probe"]}')
        with ph.phase('upload_runtime'):
            steps = await asyncio.to_thread(sim.upload_runtime, lambda r: ph.log('upload', **r))
            overview['upload'] = steps
        with ph.phase('stage_frozen'):
            await asyncio.to_thread(sim.upload_tree, out / 'frozen', sim_pod.PRIVATE + '/frozen')
            r = await asyncio.to_thread(sim.exec, ['sha256sum', sim_pod.PRIVATE + '/frozen/freeze.json'])
            if r.returncode != 0 or r.stdout.decode().split()[0] != _sha(freeze_raw):
                raise RuntimeError('staged freeze receipt differs')
        # ------------------------------------------------ the replay clock (original 1200 s; task.replay_seconds)
        with ph.phase('replay'):
            started, issued = time.monotonic(), time.time()
            clock_id = uuid.uuid4().hex
            r = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-c', SAMPLE], timeout=30)
            sample = json.loads(r.stdout.decode().strip().splitlines()[-1])
            remaining = started + limit - time.monotonic()
            remote_deadline = sample['remote_monotonic'] + remaining
            variant = task.task_id != 'D8.1'
            config = dict(profile=ctx['profile'], effective_contract=ctx['effective_contract'],
                          native_freeze_sha256=_sha(freeze_raw), submission=sim_pod.PRIVATE + '/frozen',
                          output=sim_pod.PRIVATE + '/replay.json', remote_deadline=remote_deadline,
                          clock_id=clock_id)
            if variant:
                config.update(task_id=task.task_id, twice=True)
            command = dict(argv=sim_pod.python_argv('-c', script, json.dumps(config)),
                           env={**sim_pod.service_env(), 'MUJOCO_GL': 'disable'},
                           timeout=started + limit - time.monotonic())
            overview['clock'] = {'clock_id': clock_id, 'issued_unix': issued, 'expires_unix': issued + limit,
                                 'remote_sample': sample, 'remote_deadline': remote_deadline}
            r = await asyncio.to_thread(sim.exec, ['/usr/bin/python3', '-c', REMOTE_RUN, json.dumps(command)],
                                        timeout=command['timeout'] + 30)
            helper = {'rc': r.returncode, 'stdout': r.stdout.decode(errors='replace')[-4000:],
                      'stderr': r.stderr.decode(errors='replace')[-8000:],
                      'seconds': round(time.monotonic() - started, 3)}
            _write(out / 'helper.json', helper)
            if r.returncode != 0:
                raise RuntimeError(f'replay helper failed (rc={r.returncode}): {helper["stderr"][-1500:]}')
            result = json.loads(helper['stdout'].strip().splitlines()[-1])
            if result.get('completed') is not True or result.get('clock_id') != clock_id:
                raise RuntimeError('replay helper completion identity differs')
            overview['replay_seconds'] = helper['seconds']
        with ph.phase('collect'):
            r = await asyncio.to_thread(sim.sh, 'f=$1; [ "$(stat -c %s "$f")" -le $2 ] && cat "$f"',
                                        sim_pod.PRIVATE + '/replay.json', str(REPORT_MAX_BYTES))
            if r.returncode != 0:
                raise RuntimeError('replay report missing or too large')
            raw = r.stdout
            (out / 'replay.json').write_bytes(raw)
        # ------------------------------------------------ host re-check
        with ph.phase('host_check'):
            report = json.loads(raw)
            bad = []
            if _sha(raw) != result.get('report_sha256') or len(raw) != result.get('bytes'):
                bad.append('report bytes differ from the helper receipt')
            bad += check_report(report, task_id=task.task_id, profile=ctx['profile'],
                                receipt=frozen['receipt'], count=frozen['replay_count'])
            for fname, digest in frozen['receipt']['files'].items():
                if _sha((out / 'frozen' / fname).read_bytes()) != digest:
                    bad.append(f'frozen {fname} changed')
            overview['host_check'] = {'ok': not bad, 'problems': bad}
            rr = report.get('result') or {}
            overview['result'] = {k: rr.get(k) for k in ('score', 'success', 'progress', 'completion_score',
                                                         'efficiency_score', 'control_ticks', 'executed_rows',
                                                         'submitted_rows', 'termination_reason', 'valid',
                                                         'invalid_reason')}
            overview['replay_bit_identical'] = report.get('replay_bit_identical')
            overview['score'] = rr.get('score') if not bad else None
            overview['ok'] = not bad
    except BaseException as exc:
        overview['error'] = f'{type(exc).__name__}: {exc}'[:3000]
        if isinstance(exc, PodStartFailed):
            overview.update(reason=exc.reason, pod_start_failed=exc.record())
        ph.log('error', error=overview['error'], tb=traceback.format_exc()[-4000:])
    finally:
        cleanup: dict = {}
        with ph.phase('teardown'):
            if name and uid:
                pvc = f'{name}-{sim_pod.WORK_VOLUME}'
                if pvc_uid is None:   # before the Pod goes (garbage collection follows)
                    pvc_uid = await asyncio.to_thread(kube.owned_pvc_uid, pvc, uid)
                try:
                    cleanup['deleted'] = await asyncio.to_thread(kube.delete, name, uid, 'pod')
                except Exception as exc:  # noqa: BLE001
                    cleanup['delete_error'] = str(exc)[:500]
                cleanup['pod_gone'] = await asyncio.to_thread(kube.confirm_gone, name, uid, 'pod', 180)
                cleanup['pvc_gone'] = True if not pvc_uid else await asyncio.to_thread(
                    kube.confirm_gone, pvc, pvc_uid, 'pvc', 180)
            cleanup['uids'] = {'pod': uid, 'pvc': pvc_uid}
            if name and overview.get('start_attempts'):   # Pods of rejected attempts (deleted before the retry)
                cleanup['earlier_attempts_gone'] = await raw_attempts_gone(kube, name, overview['start_attempts'], uid)
            # Sweep: an intended Pod/PVC without a recorded UID (create interrupted) by name, and
            # objects with this run's label AND the replay Pod's name prefix; deleted by UID.
            swept = None
            if name:
                swept = cleanup['sweep'] = await sweep_mod.sweep(kube, intents, label_key=RUN_LABEL,
                                                                 label_values=[run_id], prefix=name)
            # Independent check by run label: also catches a Pod whose create call failed.
            listed = await asyncio.to_thread(kube.run, ['get', 'pods,pvc', '-l', f'{RUN_LABEL}={run_id}',
                                                        '-o', 'name'])
            cleanup['left_by_label'] = listed.stdout.decode(errors='replace').split()
            cleanup['all_gone'] = bool(cleanup.get('pod_gone', uid is None) and cleanup.get('pvc_gone', uid is None)
                                       and all((cleanup.get('earlier_attempts_gone') or {}).values())
                                       and listed.returncode == 0 and not cleanup['left_by_label']
                                       and (swept is None or swept['clean']))
        overview['cleanup'] = cleanup
        overview['cleanup_all_gone'] = cleanup['all_gone']
        overview['timings'] = ph.timings
        overview['end_utc'] = _utc()
        _write(out / 'evaluation.json', overview)
    return overview


def accepted_submission(run_dir: Path) -> Path:
    """The accepted submission directory of a development run (``result.json``)."""
    result = json.loads((Path(run_dir) / 'result.json').read_text())
    sub = result.get('submission') or {}
    if not sub.get('valid') or not sub.get('path'):
        raise ValueError(f'{run_dir} has no accepted submission')
    return Path(run_dir) / sub['path']


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--run-dir', type=Path, help='development run directory (uses its accepted submission)')
    src.add_argument('--submission', type=Path, help='directory with the accepted submission files')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--order-id', default='s5b')
    ap.add_argument('--task', required=True, help='task id, e.g. D8.1 (no default)')
    ap.add_argument('--prepared', type=Path, default=None,
                    help='prepared package (default: REC/prepared/D8/<task>-r1)')
    args = ap.parse_args(argv)
    source = accepted_submission(args.run_dir) if args.run_dir else args.submission
    from caesrbench.agentpod.tasks_c3 import REC
    task = C3Task(task_id=args.task, prepared=args.prepared or REC / f'prepared/D8/{args.task}-r1')
    result = asyncio.run(evaluate(source.resolve(), args.out, task=task, order_id=args.order_id))
    print(json.dumps({k: result.get(k) for k in ('ok', 'score', 'result', 'replay_bit_identical', 'error',
                                                 'cleanup_all_gone', 'timings', 'host_check')},
                     indent=2, sort_keys=True, default=str))
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
