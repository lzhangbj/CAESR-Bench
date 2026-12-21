"""D7 task family (D7.1-D7.5): one live online episode each, no submission.

Sources: the prepared C3 package ``REC/prepared/D7/<task>-rN`` (``task/package/{public,
context.json,public_binding.json}``, read in place) and the runtime named by its
``static-config.json`` (``runtime.directory``, checked by ``runtime.manifest_sha256``; the runtime
is not inside the package).

Development: as D8 (agent Pod with the task's Python, ``/public`` with the network ``c3_rpc.py``
and the text overrides of ``tasks/overrides/<task>/``; standing simulator Pod through
:class:`c3_online.OnlineSimCompanion`). The episode is scored by the simulator when it ends;
the session ends when the episode ends (companion ``end_requested``), on ``caesrbench-finish``,
CLI exit or the deadline, and the companion then terminates the episode with the matching reason.
"Evaluation" (:class:`c3_online.OnlineResultCheck`) only re-checks the collected
``world-result.json`` of the development run directory; no Pods.
"""
from __future__ import annotations

from pathlib import Path

from caesrbench.agentpod.tasks import d8
from caesrbench.agentpod.tasks.c3_online import OnlineC3Task, OnlineResultCheck, OnlineSimCompanion, no_submission
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks_c3 import REC

PREPARED = {'D7.1': REC / 'prepared/D7/D7.1-r1', 'D7.2': REC / 'prepared/D7/D7.2-r2',
            'D7.3': REC / 'prepared/D7/D7.3-r1', 'D7.4': REC / 'prepared/D7/D7.4-r1',
            'D7.5': REC / 'prepared/D7/D7.5-r1'}
OVERRIDES = d8.OVERRIDES
ONLINE_NOTE = ('This task is one live episode with no reset and no submission file: the simulator scores the '
               'episode when it ends. The episode ends when the task\'s success condition holds, when you call '
               '`Client.finish()`, or when the session ends (`caesrbench-finish` or the deadline); when the '
               'episode ends first, the session ends automatically.')
NOTES = ('Definition written by c3-d7code, not yet run. No submission: the score is the simulator\'s '
         'world-result.json, re-checked on the host (c3_online.check_world_result). D7.1 needs the plain '
         'service schema in tasks_c3.bridge_config (being added by another order).')


def has_submission_field() -> bool:
    return 'has_submission' in TaskSpec.__dataclass_fields__


def public_overrides(task_id: str, net_rpc: Path) -> dict:
    """``/public`` overrides: network ``c3_rpc.py`` and every file of ``overrides/<task_id>/``."""
    out = {'c3_rpc.py': Path(net_rpc)}
    root = OVERRIDES / task_id
    for f in sorted(root.rglob('*')):
        if f.is_file():
            out[f.relative_to(root).as_posix()] = f
    return out


def online_spec(task_id: str, prepared: Path | None = None) -> TaskSpec:
    from caesrbench.agentpod.tasks_c3 import NET_RPC, PYTHON_WRAPPER, RUNTIME_BIN
    prepared = Path(prepared or PREPARED[task_id])
    c3 = OnlineC3Task.development_budget(task_id=task_id, prepared=prepared)
    base = c3.runtime_root / 'payload/base_runtime/opt'
    materials = [Material.dir(base / 'python', '/opt/python', kind='tree', name='c3py'),
                 Material.dir(base / 'lib', '/opt/lib', kind='tree', name='c3lib'),
                 Material.dir(c3.public_dir, '/public', kind='tree', name='public',
                              overrides=public_overrides(task_id, NET_RPC))]

    def prepare_materials(host_dir: Path) -> list:
        problems = c3.check_runtime()
        if problems:
            raise RuntimeError('; '.join(problems))
        d = Path(host_dir) / 'rtbin'
        d.mkdir(parents=True, exist_ok=True)
        for name in ('python', 'python3'):
            (d / name).write_text(PYTHON_WRAPPER)
            (d / name).chmod(0o755)
        return [Material.dir(d, RUNTIME_BIN, kind='tree', name='c3bin')]

    kw = c3.pod_kwargs()
    gpu_note = (f'with numpy, scipy and torch (CUDA); {c3.agent_gpu} H100 GPU is available to you (rendering '
                'for the simulator runs on its own GPU)') if c3.agent_gpu else 'with numpy and scipy'
    extra = {'has_submission': False} if has_submission_field() else {}
    spec = TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=c3.container_env(),
        instruction_path=d8.instruction_paths(task_id),
        runtime_note=(f'`python`/`python3` is the task\'s Python 3.12 {gpu_note}. A simulator runs in its own '
                      'machine for the whole session: use the public SDK in /public (`from c3_client import '
                      'Client`); it connects over the network using /opt/caesrbench/sim/endpoint.json (simulator '
                      'address and public token), only the public operations are available, and every simulator '
                      'reply carries `time_left_s` (`get_time` reports the same deadline). The SDK connects to '
                      'the simulator directly; there is no file mailbox. ' + ONLINE_NOTE),
        dev_resources=Resources(cpu=kw['cpu'], memory=kw['memory'], workspace=kw['workspace_size'],
                                ephemeral_storage=kw['ephemeral_storage'], gpu=kw['gpu_count'],
                                node_selector=kw.get('node_selector'), memory_mounts=kw['memory_mounts'],
                                container_env=kw.get('container_env') or {}, materials_size=c3.materials_size()),
        warmup_argv=['python3', '-c', d8.WARMUP, '1' if (c3.agent_gpu and c3.agent_full_python) else '0'],
        warmup_timeout_sec=600,
        validate=no_submission,
        companions=lambda ctx: [OnlineSimCompanion(c3, control_probe_at=[t for t in d8.CONTROL_PROBE_AT
                                                                         if t < ctx.seconds])],
        evaluation=OnlineResultCheck(task_id, prepared),
        notes=NOTES,
        **extra,
    )
    spec_check = spec.check

    def check() -> dict:
        """TaskSpec.check plus the runtime manifest hash (static-config.json)."""
        res = spec_check()
        runtime = c3.check_runtime()
        if runtime:
            res = dict(res, ok=False, problems=list(res['problems']) + runtime)
        return res
    spec.check = check
    return spec


TASKS = {tid: (lambda tid=tid: online_spec(tid)) for tid in PREPARED}
