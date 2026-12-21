"""Development TaskSpecs of D4.4 and D4.5; imported lazily by ``tasks/d4.py``.

Pattern of D6.4 (``tasks/d6.py``): the evaluation's execution runtime subtrees (manifest
hashes), ``/public`` = the public projection the old agent saw with text overrides
(``tasks/overrides/<task>``), and generated launchers in ``/opt/caesrbench/runtime/bin``:
``ordinary-exec`` = ``evaluate_c2.launcher_script(task, rootfs, development cpu)`` (the bytes an
evaluation execution Pod gets for that CPU count) and ``python3``/``python`` running
``/opt/python/bin/python`` under it. The container env carries no ``LD_LIBRARY_PATH``,
``PYTHONHOME`` or ``PYTHONPATH``; only processes started through the launchers get them.

D4.4: the old in-guest wrapper ``/trusted/gvisor_exec.py`` is not used (not mounted). The old
guest's ``d44-public-test``/``d44-rollout`` launchers are not delivered: the module they run
(``caesrbench.tasks.d4_4_fluid.container_rollout``) is in no runtime subtree; the public runner
is ``/public/d44_public_run.py``. ``DRIVER_ALIAS`` decides whether the development Pod gets
``/opt/driver/libcuda.so`` (see the c2-d4db report).
D4.5: the public material ships stock MuJoCo 3.3.2 (``/public/generic_library``) on purpose.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
OVERRIDES_ROOT = Path(__file__).resolve().parent / 'overrides'
OVERRIDE_FILES = {'D4.4': ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json',
                           # reference-solution settings "<withheld>"; also served to the
                           # evaluation execution Pod (d4.with_public_overrides)
                           'numerical.json', 'scene.json', 'contract.json'),
                  'D4.5': ('TASK.md', 'DEVELOPMENT.md', 'TASK_DETAILS.md', 'TASK_CONTRACT.md', 'budget.json',
                           'assembly.json')}   # assembly.json: joint_damping "<withheld>"
PYTHON_LAUNCHER = f'#!/bin/sh\nexec {RUNTIME_BIN}/ordinary-exec /opt/python/bin/python "$@"\n'.encode()
DRIVER_TARGET = '/usr/lib/x86_64-linux-gnu/libcuda.so.1'
# Probe: the NVIDIA runtime puts /usr/lib/x86_64-linux-gnu/libcuda.so (-> libcuda.so.1)
# into the Pod; dlopen('libcuda.so') works and Taichi starts on arch=cuda with and without an alias dir.
DRIVER_ALIAS = {'D4.4': False}
# contract.json with the new harness's command and submit wording (development /public only).
for _task in ('D4.4', 'D4.5'):
    if 'contract.json' not in OVERRIDE_FILES[_task]:
        OVERRIDE_FILES[_task] = OVERRIDE_FILES[_task] + ('contract.json',)
# files that state the metric scale (tasks/c2_scales.py D4 entries; written by
# scripts/update_d4_scale_texts.py). Development /public only on this branch.
SCALE_TEXT_OVERRIDES = {'D4.4': ('TAIL_METRIC.md', 'tail_metric.json'),
                        'D4.5': ('METRIC_SPEC.md', 'TAIL_METRIC.md', 'tail_metric.json')}
for _task, _names in SCALE_TEXT_OVERRIDES.items():
    OVERRIDE_FILES[_task] = OVERRIDE_FILES[_task] + tuple(n for n in _names if n not in OVERRIDE_FILES[_task])

FAKE_RUNS = {   # task -> result of the c2-d4db fake development run
    'D4.4': ('c2-d4db/D4.4-dev-1 ok (uid 1000, H100, Taichi arch=cuda, public run D1_left 76 s, old artifact '
             'byte-identical, explicit submit accepted, cleanup_all_gone)'),
    'D4.5': ('c2-d4db/D4.5-dev-1 ok (uid 1000, H100 via torch, MuJoCo 3.3.2/cv2 from /public/generic_library, '
             'smallest package (old artifact 23.5 MiB) demo run + output-check ok, explicit submit accepted, '
             'cleanup_all_gone)'),
}
DEV_ENV = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
RUNTIME_NOTE = {
    'D4.4': ('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 from '
             '/opt/python with Taichi 1.7.4, NumPy, SciPy and the other packages of /opt/packages, CUDA from '
             '/opt/cuda and the task environment of /opt/lib, one thread per numerical library unless you set '
             'otherwise; it is the same launcher evaluation uses. One H100 GPU is available (use '
             '`ti.init(arch=ti.cuda)`). `ffmpeg` and `ffprobe` are on PATH.'),
    'D4.5': ('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 from '
             '/opt/python with NumPy, SciPy and the task packages and the task environment of /opt/lib, with '
             '/public on PYTHONPATH and 16 threads per numerical library; it is the same launcher evaluation uses. '
             'The offline libraries the task allows (MuJoCo 3.3.2, OpenCV 4.10, ...) are in '
             '/public/generic_library; copy what you use into your submission. One H100 GPU is available. '
             '`ffmpeg` and `ffprobe` are on PATH.')}


def development_launchers(task_id: str, rootfs: Path, cpu_cores: int) -> dict:
    """``{name: bytes}`` of the development runtime bin."""
    from caesrbench.agentpod import evaluate_c2
    return {'ordinary-exec': evaluate_c2.launcher_script(task_id, Path(rootfs), int(cpu_cores)).encode(),
            'python3': PYTHON_LAUNCHER, 'python': PYTHON_LAUNCHER}


def dev_spec(task_id: str) -> TaskSpec:
    from caesrbench.agentpod import evaluate_c2
    from caesrbench.agentpod.tasks import d4
    from caesrbench.agentpod.tasks.d6 import PY312, command_entry_checks, entry_check_files
    ev = d4.EVALUATIONS[task_id]()
    runtime, package = ev.path('runtime'), ev.path('package')
    profile = json.loads(ev.path('static_input').read_bytes())['profile']
    dev = next(s for s in profile['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']
    public = d4.public_dir(task_id)
    projection = json.loads((public.parent.parent / 'public-projection.json').read_bytes())['files']
    overrides = OVERRIDES_ROOT / task_id

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v['sha256'] for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    materials = [runtime_material(n, t, rel) for n, t, rel in ev.runtime_mounts['execution']]
    materials.append(Material.dir(public, '/public', kind='tree', name='public',
                                  manifest={k: v['sha256'] for k, v in projection.items()},
                                  overrides={n: overrides / n for n in OVERRIDE_FILES[task_id]}))

    def prepare_materials(host_dir: Path) -> list:
        """``ordinary-exec`` (evaluation installer, development CPU count), the Python launchers
        and, when ``DRIVER_ALIAS`` says so, ``/opt/driver/libcuda.so``."""
        budget = json.loads((public / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError(f'{task_id} budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in development_launchers(task_id, runtime / 'rootfs', res['cpu_limit']).items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        for n, data in entry_check_files().items():     # the entry-check script of the hook
            (bindir / n).write_bytes(data)
        out = [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]
        if DRIVER_ALIAS.get(task_id):
            ddir = Path(host_dir) / 'driver'
            ddir.mkdir(parents=True, exist_ok=True)
            if not (ddir / 'libcuda.so').is_symlink():
                os.symlink(DRIVER_TARGET, ddir / 'libcuda.so')
            out.append(Material.dir(ddir, '/opt/driver', kind='tree', name='driver'))
        return out

    def validate(path):
        try:
            _, result = evaluate_c2.package_check(Path(path), package, d4.ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        return True, f'{task_id} package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'

    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare_materials,
        env=dict(DEV_ENV),
        instruction_path=overrides / 'TASK.md',
        runtime_note=RUNTIME_NOTE[task_id],
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 1024},
                                container_env=dict(GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        **command_entry_checks(PY312),            # entry = the argv of submission.json
        notes=(f'Development as D6.4 (execution runtime subtrees, /public with text overrides, '
               f'ordinary-exec from launcher_script({task_id!r}) with the development CPU count; python3/python '
               f'under it). Evaluation: shared C2 chain (c2_stages), verified in c2-d4e; --submission is the plain '
               f'submission directory. Model-free fake-agent development: '
               f'{FAKE_RUNS.get(task_id, "not run")}; real-model development NOT YET RUN.'),
    )
