"""D8 task family: D8.1 (not yet run), D8.2, D8.3 (reference), D8.4, D8.5. Sources:
the prepared C3 package ``REC/prepared/D8/<task>-r1`` of each task (``tasks_c3.C3Task``),
read in place; every use (development and evaluation) passes that task's own package.

Development: agent Pod with the task's Python (``/opt/python``, ``/opt/lib``), ``/public``
with overrides: ``c3_rpc.py`` replaced by the network transport, the text files of
``tasks/overrides/<task>/`` (``TASK.md``, ``AGENT_INSTRUCTIONS.md``, ``INTERFACE.md``,
``budget.json``, sometimes ``EVALUATION.md``: only the harness sentences changed) and
``public_check.py`` (``tasks/c3_d8_public_check.py``, shared by all D8 tasks); the simulator companion
(:class:`sim_companion.SimCompanion`: trusted simulator Pod plus front end; the endpoint file
joins the agent's materials; the companion runs the original submission validator).
Evaluation: the model-free replay (``evaluate_c3_replay``) in a fresh simulator Pod with an
empty egress list.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks_c3 import REC

CONTROL_PROBE_AT = (60.0, 600.0, 1100.0)
PREPARED = {tid: REC / f'prepared/D8/{tid}-r1' for tid in ('D8.1', 'D8.2', 'D8.3', 'D8.4', 'D8.5')}
HERE = Path(__file__).resolve().parent
OVERRIDES = HERE / 'overrides'
PUBLIC_CHECK = HERE / 'c3_d8_public_check.py'
NOTES = {
    'D8.1': ('Definition written by c3-d81code, complete, not yet run. Development uses the plain service '
             'schema (tasks_c3.bridge_config); evaluation freezes with D8.1\'s own submission module on the host '
             '(evaluate_c3_replay.freeze_on_host, legacy freeze.json reproduced byte for byte).'),
    'D8.3': ('Reference task: fake and Claude development runs, replay evaluation equal to the '
             'old record (96.7647). Validation runs in the simulator companion (original validator). Text '
             'overrides of /public and public_check.py added by c3-d8code (not yet run with them).'),
}

WARMUP = '''import json, sys, numpy
need_gpu = sys.argv[1] == "1"
r = {"python": sys.version.split()[0], "numpy": numpy.__version__}
try:
    import torch
    r.update(torch=torch.__version__, cuda=torch.cuda.is_available(),
             devices=[torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())])
except Exception as e:
    r["torch_error"] = type(e).__name__ + ": " + str(e)[:200]
print("WB_WARMUP=" + json.dumps(r))
if need_gpu and not r.get("cuda"):
    sys.exit("agent budget has a GPU but torch cannot use it")
'''


@dataclass
class C3ReplayEvaluation:
    task_id: str
    prepared: Path | None = None

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod.evaluate_c3_replay import evaluate
        from caesrbench.agentpod.tasks_c3 import C3Task
        if cases:
            raise ValueError(f'{self.task_id} replay evaluation has no case selection')
        task = C3Task(task_id=self.task_id, **({'prepared': self.prepared} if self.prepared else {}))
        return await evaluate(Path(submission_dir), Path(run_dir), task=task, order_id=order_id, kube=kube)


def c3_spec(task_id: str, prepared: Path | None = None) -> TaskSpec:
    from caesrbench.agentpod.sim_companion import SimCompanion
    from caesrbench.agentpod.tasks_c3 import NET_RPC, PYTHON_WRAPPER, RUNTIME_BIN, C3Task
    prepared = Path(prepared or PREPARED[task_id])
    c3 = C3Task.development_budget(task_id=task_id, prepared=prepared)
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
                      'the simulator directly; there is no file mailbox.'),
        dev_resources=Resources(cpu=kw['cpu'], memory=kw['memory'], workspace=kw['workspace_size'],
                                ephemeral_storage=kw['ephemeral_storage'], gpu=kw['gpu_count'],
                                node_selector=kw.get('node_selector'), memory_mounts=kw['memory_mounts'],
                                container_env=kw.get('container_env') or {}, materials_size=c3.materials_size()),
        warmup_argv=['python3', '-c', WARMUP, '1' if (c3.agent_gpu and c3.agent_full_python) else '0'],
        warmup_timeout_sec=600,
        validate=c3.validate,
        companions=lambda ctx: [SimCompanion(c3, control_probe_at=[t for t in CONTROL_PROBE_AT if t < ctx.seconds])],
        evaluation=C3ReplayEvaluation(task_id, prepared),
        notes=NOTES.get(task_id, 'Definition written by c3-d8code, not yet run. Validation runs in the '
                                 'simulator companion (original validator).'),
    )


def public_overrides(task_id: str, net_rpc: Path) -> dict:
    """``/public`` overrides: network ``c3_rpc.py``, every file of ``overrides/<task_id>/``, ``public_check.py``."""
    out = {'c3_rpc.py': Path(net_rpc)}
    root = OVERRIDES / task_id
    for f in sorted(root.rglob('*')):
        if f.is_file():
            out[f.relative_to(root).as_posix()] = f
    out['public_check.py'] = PUBLIC_CHECK
    return out


def instruction_paths(task_id: str) -> list[Path]:
    paths = [OVERRIDES / task_id / 'TASK.md', OVERRIDES / task_id / 'AGENT_INSTRUCTIONS.md']
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise FileNotFoundError(f'{task_id}: override task text missing: {", ".join(missing)}')
    return paths


TASKS = {tid: (lambda tid=tid: c3_spec(tid)) for tid in PREPARED}
