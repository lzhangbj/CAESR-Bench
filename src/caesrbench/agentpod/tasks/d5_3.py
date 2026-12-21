"""D5.3: development TaskSpec and evaluation on the shared C2 chain.

Source: the current D5.3 package ``LOOP/r25/D6/d53/pkg`` (read-only), release
``publication/release.json`` sha256 ``94d9aeb8...`` (``published-descriptor.json``; the status
file's ``6b3e8f...`` is stale). ``static-input.json`` names ``pkg/post-runtime`` and
``pkg/installation/package``, which do not exist: ``publication/post_runtime`` and
``publication/package`` are used (manifest sha256 and binding digest checked).

**Evaluation plan.** No D5.3 evaluation ever ran, so there is no ``invocations.json``. The plan is
generated per evaluation run, model-free, by the unchanged old code: ``D5Artifact.stage_plans``
(``harbor/tasks/d5_artifact.py``; its ``self`` only supplies the manifest row ``public_root`` /
``task_root``, the verified ``references.json`` and ``_row``), ``d5_data.project_stage`` (the data
plan: ``/submission`` and ``/work/submission`` for execution; ``/upstream``, ``/stage/outcome.json``
and ``--outcome`` for the judge) and ``d5_native_plan.factor`` (the v2 file). It is written to
``<run>/plan/invocations.json`` and replayed by :class:`c2_d5.D5InvocationsEvaluation` with:

- runtime inputs ``assets/runtimes/D5.3/rootfs/<p>`` / ``.../extra/<p>`` /
  ``D5.3-bundle_manifest.json`` checked against ``post_runtime`` ``rootfs/<p>`` /
  ``rootfs/opt/d53-extra/<p>`` / ``source_manifest.json`` (:func:`check_runtime_inputs`);
- alias table :data:`ALIASES`: ``/output -> /work/output`` and the absolute ``/usr/bin/python3``
  (old guest: a launcher to ``/opt/python``) -> the runtime-bin ``python3`` launcher; no other
  argv change;
- launcher: the D5.3 branch of the unchanged ``d5_native_install.ENVIRONMENT`` (no PYTHONHOME,
  ``PYTHONPATH=/public:/opt/share:/opt/vendor``, ``LD_LIBRARY_PATH=/opt/lib:/opt/share/lib``, one
  thread, ``NUMBA_CACHE_DIR=/work/.numba``) with the runtime bin first on its ``PATH=/usr/bin:/bin``
  (so the submitted ``python3`` resolves to the runtime, as ``/usr/bin/python3`` did);
- ``/opt/share`` = ``rootfs/opt/d53-extra`` (PIL and its libraries); guest aliases ``/public``,
  ``/opt/vendor/caesrbench`` (both stages) and ``/opt/vendor/scripts`` (judge) of the staged
  ``/package`` subtrees (``d5_native_guest.install``);
- warmup: the unchanged ``d5_native_install.probe_program('D5.3', target_gpu=...)``; execution
  with one GPU (v2 target probe: nvidiactl, nvidia-uvm, exactly one ``/dev/nvidiaN``), the judge on
  CPU (legacy probe: no ``/dev/nvidia*``). The old ``gpu.json``/UUID checks are dropped.
"""
from __future__ import annotations

import json
import tempfile
import time
import types
from dataclasses import dataclass, replace
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import sha256_file, _utc, _write
from caesrbench.agentpod.tasks import c2_d5
from caesrbench.agentpod.tasks.c2_d5 import D5InvocationsEvaluation, aggregate_d5, decode_d5
from caesrbench.agentpod.tasks.c2_stages import InvocationsEvaluation
from caesrbench.agentpod.tasks.d6 import PY312, command_entry_checks, entry_check_files
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

LOOP = site_config.C2_LOOP
BASE = LOOP / 'r25/D6/d53/pkg'
RELEASE_SHA256 = 'e8787143263bdcb73a27b59c18552172a75add6b83d5d52b33b98c331c0f1c29'
RUNTIME_MANIFEST_SHA256 = '9d85f5d52ff5f6c31ee10cefc4dc996a7bb5398c13b0e24a683105a144363f6a'
SOURCE_MANIFEST_SHA256 = '666b31c85947c2de33cb5cde64f89b8666ab04ae43b7e7d704aba8ff72f1c692'
RUNTIME_BIN = ec.RUNTIME_BIN
TASK_ROOT = 'tasks/D5.3'
PUBLIC_REL = 'tasks/D5.3/public'
ENTRYPOINTS = {'contract': f'{PUBLIC_REL}/contract.json', 'package_check': f'{PUBLIC_REL}/c2_submission.py'}
RUNTIME_MOUNTS = (('python', '/opt/python', 'rootfs/opt/python'), ('lib', '/opt/lib', 'rootfs/opt/lib'),
                  ('share', '/opt/share', 'rootfs/opt/d53-extra'))
ALIASES = {'/output': '/work/output', '/usr/bin/python3': f'{RUNTIME_BIN}/python3'}
RUNTIME_PREFIXES = (('assets/runtimes/D5.3/rootfs/', 'rootfs/'), ('assets/runtimes/D5.3/extra/', 'rootfs/opt/d53-extra/'))
BUNDLE_MANIFEST = 'assets/runtimes/D5.3-bundle_manifest.json'
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D5.3'
OVERRIDE_FILES = ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'contract.json', 'budget.json', 'METRIC.md',
                  'metric.json', 'CORPUS.md')
# the files that state the metric scale (``tasks/c2_scales.py``); the same bytes reach the
# development /public and the evaluation execution Pod's /public alias; the judge Pod keeps the frozen package.
METRIC_TEXT_FILES = ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'TASK_DETAILS.md',
                     'CORPUS.md')
PYTHON_LAUNCHER = f'#!/bin/sh\nexec {RUNTIME_BIN}/ordinary-exec /opt/python/bin/python "$@"\n'.encode()
GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
PLAN_BACKEND = 'agentpod-generated:d5_artifact.stage_plans+d5_data.project_stage+d5_native_plan.factor'


def _publication(base: Path) -> Path:
    pub = Path(base) / 'publication'
    if sha256_file(pub / 'release.json') != RELEASE_SHA256:
        raise ValueError('D5.3 release.json differs from release 94d9aeb8')
    return pub


# --------------------------------------------------------------------------- plan generation
def generate_plan(package: Path, static_input: Path) -> dict:
    """The v2 invocations of all 12 cases from the bound static input, by the old plan code."""
    from caesrbench.harbor import d5_native_plan
    from caesrbench.harbor.schema import FileIdentity, TaskBinding, digest
    from caesrbench.harbor.tasks.d5_artifact import D5Artifact
    from caesrbench.harbor.tasks.d5_data import project_stage
    si = json.loads(Path(static_input).read_bytes())
    binding = TaskBinding.from_dict(si['binding'])
    if binding.task_id != 'D5.3' or binding.sha256 != digest(si['binding']):
        raise ValueError('D5.3 binding does not round-trip')
    if binding.profile_sha256 != digest(si['profile']):
        raise ValueError('D5.3 binding belongs to another profile')
    binding.selector.verify(package)
    binding.release_manifest.verify(package)
    files = {f.path: f for f in binding.private_files}
    files[f'{TASK_ROOT}/references.json'].verify(package)
    refs = json.loads((Path(package) / TASK_ROOT / 'references.json').read_bytes())
    if list(refs) != list(binding.case_ids):
        raise ValueError('references.json differs from the bound case order')
    row = {'public_root': PUBLIC_REL, 'task_root': TASK_ROOT}
    shim = types.SimpleNamespace(_row=lambda b: row, manifest={'tasks': {'D5.3': row}}, _references={'D5.3': refs})
    invocations = D5Artifact.stage_plans(shim, binding)
    rows = {(i.case_key, i.stage_id): project_stage(binding, i) for i in invocations}
    plan = d5_native_plan.factor(binding, rows)
    plan.update(binding_sha256=binding.sha256, profile_sha256=binding.profile_sha256, backend_id=PLAN_BACKEND,
                accepted_receipt_sha256=None)
    return plan


def check_runtime_inputs(inv: dict, runtime: Path) -> dict:
    """v2 ``runtime_inputs`` of D5.3 against the post runtime: rootfs and d53-extra files by
    manifest sha256 (only the manifest's ``excluded_driver_files`` may be absent), the bundle
    manifest against ``source_manifest.json``."""
    rows = inv['runtime_inputs']
    if c2_d5.canonical_sha256(rows) != inv['runtime_inputs_sha256']:
        raise ValueError('runtime_inputs differ from runtime_inputs_sha256')
    if any(r.get('runtime_inputs_sha256') != inv['runtime_inputs_sha256'] for r in inv['rows']):
        raise ValueError('a row binds other runtime inputs')
    manifest = json.loads((Path(runtime) / 'runtime_manifest.json').read_bytes())
    files = manifest['files']
    allowed_absent = set(manifest['excluded_driver_files'])
    matched, absent, counts = 0, [], {}
    for r in rows:
        if r['path'] == BUNDLE_MANIFEST:
            if r['sha256'] != SOURCE_MANIFEST_SHA256 or sha256_file(Path(runtime) / 'source_manifest.json') != r['sha256']:
                raise ValueError('D5.3 bundle manifest differs from source_manifest.json')
            counts['bundle_manifest'] = 1
            continue
        old, new = next(((o, n) for o, n in RUNTIME_PREFIXES if r['path'].startswith(o)), (None, None))
        if old is None:
            raise ValueError(f'unexpected runtime input {r["path"]}')
        rel = new + r['path'][len(old):]
        counts[old] = counts.get(old, 0) + 1
        f = files.get(rel)
        if f is None:
            if rel not in allowed_absent:
                raise ValueError(f'runtime input {rel} missing from the post runtime')
            absent.append(rel)
        elif f['sha256'] != r['sha256']:
            raise ValueError(f'runtime input {rel} differs from the post runtime')
        else:
            matched += 1
    return {'runtime_inputs': len(rows), 'matched': matched, 'by_prefix': counts, 'absent_allowed': sorted(absent),
            'rootfs_files': sum(1 for k in files if k.startswith('rootfs/'))}


# --------------------------------------------------------------------------- launcher and warmup
def d53_launcher_script(runtime: Path, package: Path | None = None, *, runtime_bin: str = RUNTIME_BIN) -> str:
    """``/usr/bin/ordinary-exec`` from the D5.3 branch of the unchanged
    ``d5_native_install.ENVIRONMENT`` (it also checks the source manifest and the d53-extra
    inventory digest), with ``runtime_bin`` first on its ``PATH=/usr/bin:/bin``."""
    import hashlib
    from caesrbench.harbor.d5_native_install import ENVIRONMENT
    if package is not None and ENVIRONMENT not in (Path(package) / 'src/caesrbench/harbor/d5_native_install.py').read_text():
        raise ValueError('D5 ENVIRONMENT differs from the bound package copy')
    start = ENVIRONMENT.index("if task=='D5.3':\n if sha(")
    end = ENVIRONMENT.index("p=root/'usr/bin/ordinary-exec'")
    with tempfile.TemporaryDirectory() as tmp:
        ns = {'json': json, 'hashlib': hashlib, 'root': Path(runtime) / 'rootfs', 'base': Path(tmp),
              'bundle': Path(runtime), 'task': 'D5.3', 'sha': sha256_file}
        exec(compile(ENVIRONMENT[start:end], 'd5_native_install.ENVIRONMENT', 'exec'), ns)
    script = ns['script']
    old = '\nexport PATH=/usr/bin:/bin\n'
    if script.count(old) != 1 or 'export LD_LIBRARY_PATH=/opt/lib:/opt/share/lib\n' not in script:
        raise ValueError('D5.3 launcher text changed')
    return script.replace(old, f'\nexport PATH={runtime_bin}:/usr/bin:/bin\n')


def warmup_argv(stage: str, gpu: int, file_kib: int) -> list:
    """The old D5.3 setup probe under ordinary-exec: v2 target probe with one GPU (plus
    ``nvidia-smi -L``), the historical no-device probe without."""
    from caesrbench.harbor.d5_native_install import probe_program
    probe = ec.command_line(['python3', '-c', probe_program('D5.3', target_gpu=bool(gpu))],
                            file_kib=file_kib, output_root=None)
    return ['bash', '-c', (c2_d5.GPU_CHECK if gpu else c2_d5.GPU_REPORT) + probe]


def _rebind(fn, **names):
    """``fn`` with some of its module globals replaced (the copied D5 ``case`` calls the
    module-level ``warmup_argv``; D5.3 needs its own probe)."""
    g = dict(fn.__globals__)
    g.update(names)
    out = types.FunctionType(fn.__code__, g, fn.__name__, fn.__defaults__, fn.__closure__)
    out.__doc__, out.__qualname__ = fn.__doc__, fn.__qualname__
    return out


# --------------------------------------------------------------------------- evaluation
@dataclass(frozen=True)
class D53Evaluation(D5InvocationsEvaluation):
    """D5.3 on the shared chain from a generated plan (module docstring)."""

    def load(self) -> dict:
        from caesrbench.harbor.schema import digest
        si = json.loads(self.path('static_input').read_bytes())
        inv = json.loads(self.path('invocations').read_bytes())
        binding_sha, profile_sha = digest(si['binding']), digest(si['profile'])
        if inv.get('schema') != c2_d5.V2_SCHEMA or inv.get('input_order') != 'lexicographic_path':
            raise ValueError('unexpected invocations schema')
        if inv['binding_sha256'] != binding_sha or inv['profile_sha256'] != profile_sha:
            raise ValueError('invocations belong to another binding/profile')
        record = {'from_schema': c2_d5.V2_SCHEMA, 'generated_by': inv.get('backend_id'), 'aliases': dict(self.output_alias),
                  'runtime': check_runtime_inputs(inv, self.path('runtime'))}
        rows, rewrites = [], {}
        for row in inv['rows']:
            a, rw = c2_d5.adapt_row(row, self.output_alias)
            rows.append(a)
            rewrites[f'{row["case_id"]}/{row["stage_id"]}'] = rw
        record['rewrites'] = rewrites
        adapted = {'schema': ec.INVOCATIONS_SCHEMA, 'adapted_from': c2_d5.V2_SCHEMA, 'rows': rows,
                   **{k: inv[k] for k in ('accepted_receipt_sha256', 'backend_id', 'binding_sha256', 'profile_sha256')}}
        return {'static_input': si, 'invocations': adapted, 'binding_sha256': binding_sha, 'v2': record}

    def stage_materials(self, row: dict, sdir: Path, store: Path, *, configs: dict, nested: dict,
                        files_in: dict | None = None) -> tuple[list, dict]:
        """The chain's materials; in the execution stage the ``/public`` alias also shows the development metric
        texts (:data:`METRIC_TEXT_FILES`)."""
        from caesrbench.agentpod.tasks.d5 import public_alias_overrides
        mats, rec = super().stage_materials(row, sdir, store, configs=configs, nested=nested, files_in=files_in)
        if row['stage_id'] == 'execution':
            public_alias_overrides(mats, rec, {n: OVERRIDES / n for n in METRIC_TEXT_FILES})
        return mats, rec

    def launchers(self, profile: dict, host: Path) -> dict:
        guest = ec.guest_launchers(self.path('runtime') / 'rootfs')
        if set(guest) != {'python3'}:
            raise ValueError('unexpected guest /usr/bin launchers')
        guest['python'] = guest['python3']          # as c2_d5: an image /usr/bin/python must not win
        script = d53_launcher_script(self.path('runtime'), self.path('package'))
        mounts, record = {}, {}
        for stage in self.runtime_mounts:
            bindir = host / 'runtime-bin' / stage
            bindir.mkdir(parents=True)
            for n, data in {**guest, 'ordinary-exec': script.encode()}.items():
                (bindir / n).write_bytes(data)
                (bindir / n).chmod(0o755)
            mounts[stage] = [rl.Mount('rtbin', RUNTIME_BIN, True, (rl.Source('dir', bindir),))]
            record[stage] = {n: sha256_file(bindir / n) for n in sorted(guest) + ['ordinary-exec']}
        return {'mounts': mounts, 'record': record}

    case = _rebind(D5InvocationsEvaluation.case, warmup_argv=warmup_argv)

    def compare(self, case: str, new_report: Path, erec: dict) -> dict:
        return {'old_record': None, 'note': 'no D5.3 evaluation ever ran in any harness: nothing to compare'}

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        """Generate the plan into ``<run>/plan/invocations.json``, then the shared chain."""
        from caesrbench.harbor.schema import canonical_bytes
        run_dir = Path(run_dir).resolve()
        if (run_dir / 'run.json').exists():
            raise FileExistsError(f'{run_dir} already holds a run')
        t0 = time.monotonic()
        plan = run_dir / 'plan' / 'invocations.json'
        try:
            plan.parent.mkdir(parents=True)
            plan.write_bytes(canonical_bytes(generate_plan(self.path('package'), self.path('static_input'))) + b'\n')
        except Exception as exc:  # noqa: BLE001 - recorded
            return self._finish({'task': self.task_id, 'ok': False, 'score': None, 'start_utc': _utc(),
                                 'error': f'plan generation failed: {type(exc).__name__}: {exc}'[:2000]}, run_dir, t0)
        bound = replace(self, sources={**self.sources, 'invocations': str(plan)})
        return await InvocationsEvaluation.evaluate(bound, submission_dir, run_dir, cases=cases, order_id=order_id,
                                                    kube=kube)

    def _finish(self, overview: dict, run_dir: Path, t0: float, cleanups=()) -> dict:
        if 'invocations' not in self.sources:
            return InvocationsEvaluation._finish(self, overview, run_dir, t0, cleanups)
        return super()._finish(overview, run_dir, t0, cleanups)


def _corpus(package: Path, static_input: Path) -> dict:
    binding = json.loads(Path(static_input).read_bytes())['binding']
    rel = f'{TASK_ROOT}/corpus.json'
    want = {f['path']: f['sha256'] for f in binding['private_files']}[rel]
    if sha256_file(Path(package) / rel) != want:
        raise ValueError('D5.3 corpus.json differs from the binding')
    return json.loads((Path(package) / rel).read_bytes())


def d53_evaluation(base: Path = BASE) -> D53Evaluation:
    _publication(base)
    corpus = _corpus(Path(base) / 'publication/package', Path(base) / 'static-input.json')
    return D53Evaluation(
        task_id='D5.3', base=Path(base),
        sources={'package': 'publication/package', 'runtime': 'publication/post_runtime',
                 'static_input': 'static-input.json'},
        runtime_manifest_sha256=RUNTIME_MANIFEST_SHA256,
        runtime_mounts={'execution': RUNTIME_MOUNTS, 'judge': RUNTIME_MOUNTS},
        guest_aliases={'execution': (('/public', PUBLIC_REL), ('/opt/vendor/caesrbench', 'src/caesrbench')),
                       'judge': (('/public', PUBLIC_REL), ('/opt/vendor/caesrbench', 'src/caesrbench'),
                                 ('/opt/vendor/scripts', 'scripts'))},
        output_alias=dict(ALIASES),
        submission_paths={'execution': ('/submission', '/work/submission')},
        entrypoints=ENTRYPOINTS,
        decode=decode_d5(corpus),
        aggregate=aggregate_d5(corpus),
        report_name='report.json',
        stage_gpu={'judge': 0},
        stage_container_env={'execution': dict(GPU_ENV)},
        precreate_output=('execution', 'judge'),     # d5_native_guest.install created /work/output fresh
        output_suffixes=('.npz', '.json'),
        notes={'plan': 'generated per run by the old plan code (no old invocations.json exists)',
               'python_alias': '/usr/bin/python3 -> runtime-bin python3 (rootfs launcher to /opt/python)',
               'gpu': 'execution: one H100 (v2 target policy; gpu.json/UUID checks dropped); judge: CPU '
                      '(profile algorithm_device CPU; legacy no-device probe)',
               'stale_static_input_roots': 'post_runtime.root and package_root replaced by publication/*',
               'capture_check': 'old in-guest capture program replaced by host copy-out + check_output_files',
               'setup_probe': 'old D5.3 setup probe run as untimed stage warmup',
               'node_exclusion': 'old overlay dropped (public code excludes bad nodes)'},
    )


# --------------------------------------------------------------------------- development
def d53(base: Path = BASE) -> TaskSpec:
    ev = d53_evaluation(base)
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

    materials = [runtime_material(n, t, rel) for n, t, rel in RUNTIME_MOUNTS]
    materials.append(Material.dir(public, '/public', kind='tree', name='public', manifest=public_files,
                                  overrides={n: OVERRIDES / n for n in OVERRIDE_FILES}))

    def prepare_materials(host_dir: Path) -> list:
        """``ordinary-exec`` (evaluation bytes) and the ``python3``/``python`` launchers under it."""
        budget = json.loads((public / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D5.3 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        launchers = {'ordinary-exec': d53_launcher_script(runtime, package).encode(),
                     'python3': PYTHON_LAUNCHER, 'python': PYTHON_LAUNCHER}
        for n, data in launchers.items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        for n, data in entry_check_files().items():     # the entry-check script of the hook
            (bindir / n).write_bytes(data)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = ec.package_check(Path(path), package, ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        command = result.get('command') if isinstance(result, dict) else None
        return True, f'D5.3 package accepted (command {command})'

    env = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id='D5.3',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 '
                      'from /opt/python (numpy, scipy, numba, torch; Pillow in /opt/share) with the task environment '
                      '(/public and /opt/share on PYTHONPATH, one thread per numerical library unless you set '
                      'otherwise); it is the same launcher evaluation uses. One H100 GPU is available. `ffmpeg` and '
                      '`ffprobe` are on PATH.'),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': ec.GUEST_SHM_MIB},
                                container_env=dict(GPU_ENV)),
        warmup_argv=warmup_argv('development', int(res['gpu_count']), int(res['workspace_mib']) * 1024),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        **command_entry_checks(PY312),            # entry = the argv of submission.json
        notes=('development on the post runtime (/opt/python, /opt/lib, /opt/share = d53-extra), '
               f'/public with text overrides, ordinary-exec from the D5.3 ENVIRONMENT branch in {RUNTIME_BIN} with '
               'python3/python under it, the old D5.3 setup probe (v2 one-GPU target) as warmup. Evaluation: plan '
               'generated by the old plan code, shared C2 chain via D53Evaluation; --submission is the plain '
               'submission directory. No old accepted submission or old score exists.'),
    )
