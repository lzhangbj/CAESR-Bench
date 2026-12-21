"""D9 task family (policy programs): D9.1-D9.5, development phase (not yet run).

Sources: the prepared C3 package ``REC/prepared/D9/<task>-r2`` of each task, read in place
(task package at ``package/package``, runtime at ``runtime``; :class:`c3_policy_dev.PolicyC3Task`).

Development: the D8 structure (:func:`caesrbench.agentpod.tasks.d8.c3_spec`): agent Pod with the
task's Python, ``/public`` with overrides (network ``c3_rpc.py``, the text files of
``tasks/overrides/<task>/`` -- only harness sentences changed -- and ``public_check.py`` =
``tasks/c3_d9_public_check.py``); one standing simulator Pod (:class:`c3_policy_dev.
PolicySimCompanion`) started on ``dev_1`` with the run's feedback switches; the agent selects the
three development cases with ``reset(case=...)``. ``caesrbench-submit`` runs the original static
D9 validation (manifest, bounded freeze, identity) in the simulator Pod; nothing is executed.
Then (submit-time syntax gate :data:`SUBMISSION_PYTHON`) the controller compiles every ``.py``
file of /work/submission in the agent container with the task's Python (the evaluation's
``/opt/python/bin/python``, CPython 3.12, through the read-only launcher
``/opt/caesrbench/runtime/bin/python3``); nothing is imported or run. An entry that is not Python
(``submission.json`` ``command``) is not checked; the acceptance message says so.
Evaluation: ``tasks.c3_policy_eval.PolicyCaseEvaluation`` (separate module), imported only when
``evaluate`` is called.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod.tasks.d8 import CONTROL_PROBE_AT, WARMUP
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks_c3 import REC

TIDS = ('D9.1', 'D9.2', 'D9.3', 'D9.4', 'D9.5')
PREPARED = {tid: REC / f'prepared/D9/{tid}-r2' for tid in TIDS}
HERE = Path(__file__).resolve().parent
OVERRIDES = HERE / 'overrides'
PUBLIC_CHECK = HERE / 'c3_d9_public_check.py'
RUN_POLICY = HERE / 'c3_d9_run_policy.py'   # /public/run_policy.py: development trial runs
NOTES = ('Development definition written by c3-d9dev, not yet run. Validation: original static D9 policy '
         'validation in the simulator companion. Evaluation: c3_policy_eval.PolicyCaseEvaluation.')
POLICY_NOTE = ('The submission is a policy program (see INTERFACE.md); the simulator offers the three development '
               'cases, selected with `reset(case=...)`; final evaluation runs the frozen program on each final case '
               'in a fresh pair of machines without network access. `python3 /public/run_policy.py run|start|status|stop` '
               '(a script you run yourself, one run at a time) runs your policy against the development simulator with '
               'the final-evaluation protocol and limits and returns no score.')
# Submit-time Python syntax gate: every .py file of the submission must compile with the
# interpreter the evaluation runs (/opt/python/bin/python behind the read-only launcher).
SUBMISSION_PYTHON = {'interpreter': '/opt/caesrbench/runtime/bin/python3', 'files': ['**/*.py']}


@dataclass
class LazyPolicyEvaluation:
    """Delegates to ``c3_policy_eval.PolicyCaseEvaluation``, imported only when used."""
    task_id: str
    prepared: Path

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.tasks.c3_policy_eval import PolicyCaseEvaluation
        return await PolicyCaseEvaluation(self.task_id, self.prepared).evaluate(
            submission_dir, run_dir, cases=cases, order_id=order_id, kube=kube)


def policy_spec(task_id: str, prepared: Path | None = None) -> TaskSpec:
    from caesrbench.agentpod.tasks.c3_policy_dev import PolicyC3Task, PolicySimCompanion
    from caesrbench.agentpod.tasks_c3 import NET_RPC, PYTHON_WRAPPER, RUNTIME_BIN
    prepared = Path(prepared or PREPARED[task_id])
    c3 = PolicyC3Task.development_budget(task_id=task_id, prepared=prepared)
    base = c3.runtime_root / 'payload/base_runtime/opt'
    materials = [Material.dir(base / 'python', '/opt/python', kind='tree', name='c3py'),
                 Material.dir(base / 'lib', '/opt/lib', kind='tree', name='c3lib'),
                 Material.dir(c3.public_dir, '/public', kind='tree', name='public',
                              overrides=public_overrides(task_id, NET_RPC))]

    def prepare_materials(host_dir: Path) -> list:
        d = Path(host_dir) / 'rtbin'
        d.mkdir(parents=True, exist_ok=True)
        for name in ('python', 'python3'):
            (d / name).write_text(PYTHON_WRAPPER)
            (d / name).chmod(0o755)
        return [Material.dir(d, RUNTIME_BIN, kind='tree', name='c3bin')]

    kw = c3.pod_kwargs()
    gpu_note = (f'with numpy, scipy and torch (CUDA); {c3.agent_gpu} H100 GPU is available to you (rendering '
                'for the simulator runs on its own GPU)') if c3.agent_gpu else 'with numpy and scipy'
    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=c3.container_env(),
        instruction_path=instruction_paths(task_id),
        runtime_note=(f'`python`/`python3` is the task\'s Python 3.12 {gpu_note}. A simulator runs in its own '
                      'machine for the whole session: use the public SDK in /public (`from c3_client import '
                      'Client`); it connects over the network using /opt/caesrbench/sim/endpoint.json (simulator '
                      'address and public token), only the public operations are available, and every simulator '
                      'reply carries `time_left_s` (`get_time` reports the same deadline). The SDK connects to '
                      'the simulator directly; there is no file mailbox. ' + POLICY_NOTE),
        dev_resources=Resources(cpu=kw['cpu'], memory=kw['memory'], workspace=kw['workspace_size'],
                                ephemeral_storage=kw['ephemeral_storage'], gpu=kw['gpu_count'],
                                node_selector=kw.get('node_selector'), memory_mounts=kw['memory_mounts'],
                                container_env=kw.get('container_env') or {}, materials_size=c3.materials_size()),
        warmup_argv=['python3', '-c', WARMUP, '1' if (c3.agent_gpu and c3.agent_full_python) else '0'],
        warmup_timeout_sec=600,
        validate=c3.validate,
        submission_python=SUBMISSION_PYTHON,
        companions=lambda ctx: [PolicySimCompanion(c3, control_probe_at=[t for t in CONTROL_PROBE_AT
                                                                         if t < ctx.seconds])],
        evaluation=LazyPolicyEvaluation(task_id, prepared),
        notes=NOTES,
    )


def public_overrides(task_id: str, net_rpc: Path) -> dict:
    """``/public`` overrides: network ``c3_rpc.py``, every file of ``overrides/<task_id>/``, ``public_check.py``."""
    out = {'c3_rpc.py': Path(net_rpc)}
    root = OVERRIDES / task_id
    for f in sorted(root.rglob('*')):
        if f.is_file():
            out[f.relative_to(root).as_posix()] = f
    out['public_check.py'] = PUBLIC_CHECK
    out['run_policy.py'] = RUN_POLICY
    return out


def instruction_paths(task_id: str) -> list[Path]:
    paths = [OVERRIDES / task_id / 'TASK.md', OVERRIDES / task_id / 'AGENT_INSTRUCTIONS.md']
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise FileNotFoundError(f'{task_id}: override task text missing: {", ".join(missing)}')
    return paths


TASKS = {tid: (lambda tid=tid: policy_spec(tid)) for tid in TIDS}
