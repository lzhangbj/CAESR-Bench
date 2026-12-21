"""D5 task family (D5.1 only).

Sources: the prepared D5.1 package ``LOOP/r25/D5/d51/publication`` (v10, release
``1839ac3e...``; read-only).
``static-input.json`` still names ``d51/post-runtime`` and ``d51/installation/package``, which no
longer exist; ``publication/post_runtime`` and ``publication/package`` are used instead (the
manifest sha256 and the binding digest are checked). Evaluation: the shared C2 chain with the D5
specifics of :mod:`tasks.c2_d5`, replaying the old post job's v2 ``invocations.json`` (its run
never finished: no old score). Development: the post runtime, ``/public`` with
text overrides (``tasks/overrides/D5.1``), the D5 ``ordinary-exec`` and ``python3``/``python``
under it; the old setup probe and GPU check as untimed warmup (see :func:`d51`).
"""
from __future__ import annotations

import sys as _sys

# C2 task code imports checker modules from read-only package trees (old C2 loop, REC). Never let this
# process write __pycache__ there, whoever runs it and with whatever flags.
_sys.dont_write_bytecode = True

import dataclasses
import json
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks.c2_d5 import (WARMUP_SECONDS, D5InvocationsEvaluation, aggregate_d5,
                                             d5_launcher_script, decode_d5, warmup_argv)
from caesrbench.agentpod.tasks.d6 import PY312, command_entry_checks, entry_check_files
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

LOOP = site_config.C2_LOOP
BASE = LOOP / 'r25/D5'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
_POST = 'd51-post4/cfg/run/trials/artifact/verifier/artifact'
_SHARED_CPU = (('python', '/opt/python', 'rootfs/opt/python'), ('lib', '/opt/lib', 'rootfs/opt/lib'),
               ('share', '/opt/share', 'rootfs/opt/share'))
PUBLIC_REL = 'tasks/D5.1/package/public'
ENTRYPOINTS = {'contract': f'{PUBLIC_REL}/contract.json', 'package_check': f'{PUBLIC_REL}/c2_submission.py'}
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D5.1'
# the files that state the metric scale (per-group scales, ``tasks/c2_scales.py``). The same
# bytes reach the development /public and the evaluation execution Pod's /public (:class:`D51Evaluation`); the
# judge Pod keeps the frozen package (its /public and /package are unchanged).
# evaluation.json: the agent's copy shows tau_mm = the new scale (structure unchanged); the judge
# reads /package/tasks/D5.1/package/public/evaluation.json, which is never overridden.
METRIC_TEXT_FILES = ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'TASK_DETAILS.md',
                     'EVALUATION.md', 'evaluation.json')
OVERRIDE_FILES = ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'DEVELOPMENT.md', 'budget.json', 'METRIC.md',
                  'metric.json', 'contract.json', 'EVALUATION.md', 'evaluation.json')
PYTHON_LAUNCHER = f'#!/bin/sh\nexec {RUNTIME_BIN}/ordinary-exec /opt/python/bin/python "$@"\n'.encode()
# public_manifest.json lists the sha256 of the DELIVERED files
# (generated). Development: all OVERRIDE_FILES
# replaced; the execution /public alias gets only METRIC_TEXT_FILES, hence its own variant under _execution/.
OVERRIDE_FILES = OVERRIDE_FILES + ('public_manifest.json',)
EXECUTION_MANIFEST = OVERRIDES / '_execution' / 'public_manifest.json'


def execution_public_overrides() -> dict:
    """``{path under the execution /public alias: host file}`` (:class:`D51Evaluation`)."""
    return {**{n: OVERRIDES / n for n in METRIC_TEXT_FILES}, 'public_manifest.json': EXECUTION_MANIFEST}


def development_launchers(rootfs: Path, cpu_cores: int) -> dict:
    """``{name: bytes}`` of the development runtime bin: the evaluation's D5 ``ordinary-exec``
    (development CPU count) and ``python3``/``python`` under it (only Python gets its environment)."""
    return {'ordinary-exec': d5_launcher_script('D5.1', Path(rootfs), int(cpu_cores)).encode(),
            'python3': PYTHON_LAUNCHER, 'python': PYTHON_LAUNCHER}


def _corpus(package: Path, static_input: Path) -> dict:
    """``tasks/D5.1/corpus.json`` verified against the binding's private file hash."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    binding = json.loads(static_input.read_bytes())['binding']
    rel = 'tasks/D5.1/corpus.json'
    want = {f['path']: f['sha256'] for f in binding['private_files']}[rel]
    if sha256_file(package / rel) != want:
        raise ValueError('D5.1 corpus.json differs from the binding')
    return json.loads((package / rel).read_bytes())


def public_alias_overrides(mats: list, rec: dict, overrides: dict, target: str = '/public') -> None:
    """the one ``target`` material of a stage (a guest alias of the staged package) with
    ``overrides`` (``{relative path: host file}``) added; the override record goes to ``rec['public_overrides']``."""
    idx = [i for i, m in enumerate(mats) if m.target == target]
    if len(idx) != 1:
        raise ValueError(f'expected one {target} material, found {len(idx)}')
    m = mats[idx[0]]
    mats[idx[0]] = dataclasses.replace(m, overrides={**m.overrides, **overrides})
    rec['public_overrides'] = mats[idx[0]].override_record()


class D51Evaluation(D5InvocationsEvaluation):
    """The shared D5 chain; the execution Pod's ``/public`` alias shows the metric texts of the development
    ``/public`` (:data:`METRIC_TEXT_FILES`). Nothing else differs."""

    def stage_materials(self, row: dict, sdir: Path, store: Path, *, configs: dict, nested: dict,
                        files_in: dict | None = None) -> tuple[list, dict]:
        mats, rec = super().stage_materials(row, sdir, store, configs=configs, nested=nested, files_in=files_in)
        if row['stage_id'] == 'execution':
            public_alias_overrides(mats, rec, execution_public_overrides())
        return mats, rec


def d51_evaluation(base: Path = BASE) -> D5InvocationsEvaluation:
    package = base / 'd51/publication/package'
    corpus = _corpus(package, base / 'd51/static-input.json')
    return D51Evaluation(
        task_id='D5.1', base=base,
        sources={'package': 'd51/publication/package', 'runtime': 'd51/publication/post_runtime',
                 'static_input': 'd51/static-input.json',
                 'invocations': f'{_POST}/invocations.json',
                 'old_cases': _POST,                       # old post4 run: execution receipt only, no report
                 'old_accepted': 'd51-launch/prepared/run/accepted'},
        runtime_manifest_sha256='49959e5968ce2071946baef7e9c5d5bc6d368c6932c6d613f75f048993884732',
        # Old INSTALL copied rootfs/ onto the guest root. The D5 installer skips controller/
        # (d5_native_install.py:49,54): the judge's /opt/vendor is the bound package src (aliases).
        runtime_mounts={'execution': _SHARED_CPU, 'judge': _SHARED_CPU},
        guest_aliases={'execution': (('/public', PUBLIC_REL),),
                       'judge': (('/public', PUBLIC_REL), ('/opt/vendor/caesrbench', 'src/caesrbench'),
                                 ('/opt/vendor/scripts', 'scripts'))},
        submission_paths={'execution': ('/submission',)},
        entrypoints=ENTRYPOINTS,
        decode=decode_d5(corpus),
        aggregate=aggregate_d5(corpus),
        report_name='report.json',
        stage_gpu={'judge': 0},          # profile judge algorithm_device CPU
        stage_container_env={'execution': {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}},
        precreate_output=('execution', 'judge'),   # old guest created /work/output fresh (d5_native_guest.py:31)
        notes={'judge_gpu': 'old judge guest saw the reserved H100; CPU-only here (algorithm_device CPU)',
               'stale_static_input_roots': 'post_runtime.root and package_root replaced by publication/*',
               'capture_check': 'old in-guest capture program replaced by host copy-out + check_output_files',
               'setup_probe': 'old D5Transport.setup probe run as untimed stage warmup'},
    )


def d51(base: Path = BASE) -> TaskSpec:
    ev = d51_evaluation(base)
    runtime, package = ev.path('runtime'), ev.path('package')
    si = json.loads(ev.path('static_input').read_bytes())
    dev = next(s for s in si['profile']['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']
    public = package / PUBLIC_REL
    public_files = {f['path'][len(PUBLIC_REL) + 1:]: f['sha256'] for f in si['binding']['public_files']
                    if f['path'].startswith(PUBLIC_REL + '/')}

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v['sha256'] for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    # The old development guest exposed only /public besides its rootfs and /work
    # (d5_development_worker.py: mounts == {'/public': 'public'}).
    materials = [runtime_material(n, t, rel) for n, t, rel in ev.runtime_mounts['execution']]
    materials.append(Material.dir(public, '/public', kind='tree', name='public', manifest=public_files,
                                  overrides={n: OVERRIDES / n for n in OVERRIDE_FILES}))

    def prepare_materials(host_dir: Path) -> list:
        """D5 ``ordinary-exec`` (evaluation text, development CPU count) and the Python launchers."""
        budget = json.loads((public / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D5.1 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in development_launchers(runtime / 'rootfs', res['cpu_limit']).items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        for n, data in entry_check_files().items():     # the entry-check script of the hook
            (bindir / n).write_bytes(data)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        from caesrbench.agentpod import evaluate_c2
        try:
            _, result = evaluate_c2.package_check(Path(path), package, ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        return True, f'D5.1 package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'

    # As D6.4 (old guest env evaluate_c2.GUEST_ENV); no LD_LIBRARY_PATH/PYTHONHOME/PYTHONPATH:
    # those exist only inside ordinary-exec, i.e. for Python processes.
    env = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id='D5.1',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python '
                      '3.12 from /opt/python with NumPy, SciPy, Numba and PyTorch (CUDA) and the task '
                      'environment of /opt/lib, with /public and /public/sdk on PYTHONPATH and 16 threads per '
                      'numerical library; it is the same launcher evaluation uses. One H100 GPU is available. '
                      '`gcc`, `make` and `ffmpeg` are on PATH; there is no CUDA compiler.'),
        warmup_argv=warmup_argv('development', int(res['gpu_count']), int(res['workspace_mib']) * 1024),
        warmup_timeout_sec=WARMUP_SECONDS,
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 256},
                                container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        **command_entry_checks(PY312),            # entry = the argv of submission.json
        notes=('Development: post-runtime subtrees, /public with text overrides, D5 ordinary-exec '
               f'(d5_native_install.ENVIRONMENT, development CPU count) in {RUNTIME_BIN} with python3/python '
               'under it; old setup probe + GPU check as untimed warmup. c2-public-test had no command mapping in '
               'the old D5 development worker: the text now names the real public commands. Evaluation: shared '
               'C2 chain + tasks/c2_d5.py; --submission is the plain submission directory.'),
    )


def _lazy(module: str, factory: str):
    """Factory living in its own module (``tasks/d5_N.py``), imported only when the task is requested."""
    def make() -> TaskSpec:
        import importlib
        return getattr(importlib.import_module(f'caesrbench.agentpod.tasks.{module}'), factory)()
    return make


TASKS = {'D5.1': d51, 'D5.2': _lazy('d5_2', 'd52'), 'D5.3': _lazy('d5_3', 'd53'),
         'D5.4': _lazy('d5_4', 'd54'), 'D5.5': _lazy('d5_5', 'd55')}
