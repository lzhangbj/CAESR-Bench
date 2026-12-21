"""D11 task family: D11.1-D11.5 on the agent-in-Pod harness.

Like :mod:`d10` (same release sources, launchers, environment, resources and warm-up), plus a
standing hidden target: :class:`c4_target.C4TargetCompanion` runs the release's unmodified
``target_worker.py`` and the network front end in a trusted Pod; the agent reaches it through
the override ``file_client.py`` (``/opt/caesrbench/sim/endpoint.json``).

Agent materials: ``/public`` = the release public package with every file of
``tasks/overrides/D11.N/`` at its relative path (documents and the network ``FileClient``),
``/opt/python``, ``/opt/blender``, ``/opt/caesrbench/cuda-seed`` and the generated
``/opt/caesrbench/runtime/{lib,bin}``. The target Pod gets the same, except that ``/public`` is
the release's original package (no overrides). Validation and judging run on the host only,
through the release's own code (``c4_entry.py``); the private case never reaches the agent Pod.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod.runtime_layout import BLENDER_ARCHIVE_PREFIX, Source
from caesrbench.agentpod.tasks import c4_host, c4_source_trial
from caesrbench.agentpod.tasks.c4_release import Release, release
from caesrbench.agentpod.tasks.d10 import (ASSETS, BLENDER_SHA256, ENV, OVERRIDES, PUBLIC_CHECK,
                                           PYTHON_LAUNCHER, RUNTIME_NOTE as D10_RUNTIME_NOTE, WARMUP_SCRIPT,
                                           LEGACY, _copy_expected, _utc)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

MODULES = {'D11.1': 'd11_1_inspection_lamp', 'D11.2': 'd11_2_insertion', 'D11.3': 'd11_3_bottle_task',
           'D11.4': 'd11_4_surface_craft_v2', 'D11.5': 'd11_5_rigid_object'}
SUBMISSION = 'diagnosis.json'
ACCEPTED = 'field format accepted (format only; no correctness feedback)'
RUNTIME_NOTE = (D10_RUNTIME_NOTE + ' The live target is reached through the task\'s FileClient; it is already '
                'running when the session starts.')
WARMUP_ARGV = ['/opt/caesrbench/runtime/bin/python3', '/work/.wb-warmup/c4_d10_warmup.py']


def resources() -> Resources:
    """Agent Pod and target Pod (identical, as the old development and simulation units)."""
    return Resources(cpu='16', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                     memory_mounts={'/dev/shm': 256},
                     container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'},
                     materials_size='8Gi')


def launchers(task_id: str) -> dict:
    """``{name: text}`` of ``/opt/caesrbench/runtime/bin`` (``d10.launchers`` for diagnosis.json)."""
    if task_id not in MODULES:
        raise KeyError(task_id)
    return {'python': PYTHON_LAUNCHER, 'python3': PYTHON_LAUNCHER,
            'public-check': PUBLIC_CHECK.format(name=SUBMISSION)}


def prepare_runtime(host_dir, task_id: str, texts: dict | None = None) -> list:
    """libSM/libICE from the pinned .deb files and the launchers (as ``d10.prepare_runtime``;
    ``texts``: the launchers given instead, e.g. the source trial's)."""
    from caesrbench.runtime.probes import blender_runtime
    host_dir = Path(host_dir)
    lib, bin_ = host_dir / 'lib', host_dir / 'bin'
    lib.mkdir(parents=True, exist_ok=True)
    bin_.mkdir(parents=True, exist_ok=True)
    for _, digest, soname in blender_runtime.SYSTEM_PACKAGES:
        data = (ASSETS / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'system package digest mismatch: {digest}')
        (lib / soname).write_bytes(blender_runtime.deb_library(data, soname))
        (lib / soname).chmod(0o755)
    for name, text in (launchers(task_id) if texts is None else texts).items():
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    return [Material.dir(lib, '/opt/caesrbench/runtime/lib'), Material.dir(bin_, '/opt/caesrbench/runtime/bin')]


def override_files(task_id: str) -> dict:
    """Every regular file under ``overrides/<task>/`` at its relative path (no links)."""
    root = OVERRIDES / task_id
    out = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'link in overrides: {p}')
        if p.is_file() and '__pycache__' not in p.parts:
            out[p.relative_to(root).as_posix()] = p
    return out


def base_materials(rel: Release, *, overrides: dict | None) -> list:
    """``/public`` (with ``overrides`` or the original package), Python, Blender, CUDA seed."""
    return [
        Material.dir(rel.public, '/public', kind='dir', manifest=rel.manifest(rel.rel(rel.public)),
                     overrides=overrides or {}),
        Material.dir(rel.python_tree, '/opt/python', kind='tree', manifest=rel.manifest(rel.rel(rel.python_tree))),
        Material('/opt/blender', (Source('tar.xz', ASSETS / BLENDER_SHA256, strip=BLENDER_ARCHIVE_PREFIX),),
                 manifest=BLENDER_SHA256),
        Material.dir(rel.cuda, '/opt/caesrbench/cuda-seed', kind='dir', manifest=rel.manifest(rel.rel(rel.cuda))),
    ]


def check_material_sources(rel: Release, materials) -> None:
    """No material (agent or target Pod) may come from the release's ``private/``, ``controller/``,
    ``src/``, ``doc/`` or ``scripts/`` (the worker goes to the target Pod by explicit transfer only),
    nor from the legacy records."""
    forbidden = [rel.root / n for n in ('private', 'controller', 'src', 'doc', 'scripts')] + [LEGACY]
    for m in materials:
        for p in [Path(s.path) for s in m.sources] + [Path(x) for x in m.overrides.values()]:
            for bad in forbidden:
                assert not Path(os.path.abspath(p)).is_relative_to(bad), f'{m.target}: source {p} is under {bad}'


# --------------------------------------------------------------------------- validation
def validate_d11(task_id: str, path, *, evidence_dir=None) -> tuple[bool, str]:
    """The release's D11 field check on the host copy ``path`` of /work/submission. Only
    ``diagnosis.json`` is read; other files are ignored."""
    target = Path(path) / SUBMISSION
    if target.is_symlink() or not target.is_file():
        return False, f'/work/submission/{SUBMISSION} is missing or not a regular file (a link is not accepted)'
    rel = release(task_id)
    if evidence_dir is None:
        evidence_dir = Path(path).resolve().parent / (Path(path).name + '.validate')
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='call-', dir=evidence_dir))
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task_id,
                                              'file': str(Path(path).resolve() / SUBMISSION)}, work / 'call')
    return (True, ACCEPTED) if out['ok'] else (False, out['reason'])


# --------------------------------------------------------------------------- evaluation
@dataclass
class D11Evaluation:
    """Host-only judgment of the frozen ``diagnosis.json`` by the release's old chain. No Pods.
    ``submission_dir`` is the artifact directory (the one holding ``diagnosis.json``)."""
    task_id: str

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        tid = self.task_id
        if cases not in (None, [], [tid]):
            raise ValueError(f'{tid} has one private case; --cases is not supported')
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        out = {'ok': False, 'cleanup_all_gone': True, 'score': None, 'task_id': tid, 'pods': 0,
               'report': None, 'host_call': None, 'error': None, 'start_utc': _utc(),
               'submission_source': str(Path(submission_dir).resolve()), 'submission_file': SUBMISSION}
        try:
            rel = release(tid)
            out['release'] = {'root': str(rel.root), 'release_sha256': rel.release_sha256}
            copy = _copy_expected(submission_dir, SUBMISSION, run_dir / 'submission')
            out['submission_sha256'] = hashlib.sha256(copy.read_bytes()).hexdigest()
            res = await asyncio.to_thread(c4_host.run_entry, rel, 'judge',
                                          {'release': str(rel.root), 'task_id': tid, 'file': str(copy),
                                           'work_dir': str(run_dir / 'judge')}, run_dir / 'judge_call')
            out['host_call'] = res.pop('host_call')
            out.update(report=res['report'], status=res.get('status'), metric_version=res.get('metric_version'),
                       judgment_sha256=res.get('judgment_sha256'), inputs=res.get('inputs'),
                       target_binding=res.get('target_binding'))
            if not res['ok']:
                raise RuntimeError(f'judgment not completed: {res.get("status")}: {res.get("error")}')
            out.update(ok=True, score=float(res['score']))
        except Exception as exc:  # noqa: BLE001 - recorded, never a score
            out['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
        out['end_utc'] = _utc()
        out['wall_seconds'] = round(time.monotonic() - t0, 3)
        (run_dir / 'evaluation.json').write_text(json.dumps(out, indent=2, sort_keys=True, default=str) + '\n')
        return out


# --------------------------------------------------------------------------- specs
def d11_task(task_id: str) -> TaskSpec:
    from caesrbench.agentpod.tasks.c4_target import C4TargetCompanion
    rel = release(task_id)
    if c4_source_trial.enabled(task_id):          # $CAESRBENCH_C4_SOURCE_TRIAL=1 (default off)
        return _source_trial_task(task_id, rel)
    overrides = override_files(task_id)
    client = f'src/caesrbench/tasks/{MODULES[task_id]}/file_client.py'
    if client not in overrides:
        raise ValueError(f'{task_id}: network FileClient override {client} missing')
    materials = base_materials(rel, overrides=overrides)
    check_material_sources(rel, materials)
    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=lambda host_dir: prepare_runtime(host_dir, task_id),
        env=dict(ENV),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources(),
        warmup_argv=[*WARMUP_ARGV, task_id],
        warmup_files={'c4_d10_warmup.py': WARMUP_SCRIPT},
        warmup_timeout_sec=1200,
        dev_seconds=3600,
        validate=lambda path, evidence_dir=None: validate_d11(task_id, path, evidence_dir=evidence_dir),
        evaluation=D11Evaluation(task_id),
        companions=lambda run_ctx: [C4TargetCompanion(task_id, run_ctx)],
        notes=(f'c4-d11a: materials from the published release {rel.root} (release.json sha256 '
               f'{rel.release_sha256[:12]}); standing hidden-target Pod (companion c4-target) with the '
               'unmodified worker and the network front end; validation and judging on the host only.'),
    )


def _source_trial_task(task_id: str, rel: Release) -> TaskSpec:
    """The source-trial form (:mod:`c4_source_trial`): only the AGENT Pod's ``/public`` is the
    adapter's (filtered release tree plus the adapter's overrides, which must carry the network
    FileClient where the task has one); the standing target Pod and its trusted ``/public`` are
    unchanged; trial ``public-check``, package validation and the Pod evaluation."""
    from caesrbench.agentpod.tasks.c4_target import C4TargetCompanion
    parts = c4_source_trial.task_parts(task_id)
    # the trial note keeps the family's sentence on the live target unless the adapter sets its own
    parts.default_note = c4_source_trial.RUNTIME_NOTE + RUNTIME_NOTE[len(D10_RUNTIME_NOTE):]
    if parts.ad.release().root != rel.root:
        raise ValueError(f'{task_id}: the source-trial adapter uses another release than {rel.root}')
    materials = base_materials(rel, overrides=None)[1:]          # /opt/python, /opt/blender, CUDA seed
    check_material_sources(rel, materials)

    def prepare(host_dir):
        public = parts.public_material(host_dir, forbidden=[rel.root / n for n in ('private', 'controller')])
        check_material_sources(rel, [public])
        texts = c4_source_trial.trial_launchers(parts.ad, launchers(task_id))
        return [public, *prepare_runtime(host_dir, task_id, texts=texts)]

    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=prepare,
        env=dict(ENV),
        dev_resources=resources(),
        warmup_argv=[*WARMUP_ARGV, task_id],
        warmup_files={'c4_d10_warmup.py': WARMUP_SCRIPT},
        warmup_timeout_sec=1200,
        dev_seconds=3600,
        companions=lambda run_ctx: [C4TargetCompanion(task_id, run_ctx)],
        notes=(f'c4-d11a: release {rel.root} (release.json sha256 {rel.release_sha256[:12]}); standing '
               'hidden-target Pod unchanged; ' + c4_source_trial.trial_note(task_id)),
        **parts.spec_changes(),
    )


TASKS = {t: (lambda t=t: d11_task(t)) for t in MODULES}
