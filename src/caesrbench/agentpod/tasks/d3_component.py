"""D3.1 and D3.2: fixed-component appearance tasks on the agent-in-Pod harness.

Development is the D3.3/D3.5 shape of :mod:`tasks.d3` (Blender 4.5.3, cp310 vendor wheels with
``python_fcl``, ``/public`` with ``tasks/overrides/<task>/``, no launcher, the development GPU
warmup) with each task's own published development package. Submit-time validation is the old
static check (``d3_adapter.py:243-266``; D3.2's public validator also checks
``submission_policy.json``) on the host copy; the ``.blend`` is never opened on the host.

Evaluation (approved change: the trusted pairing leaves the Pod that opens the ``.blend``):

0. host: bounded copy of the submission, the old static check, and the native receipt of the
   copy computed with the PACKAGED component inspector (``construction_artifact`` for D3.1,
   ``harbor.d32_component_inspector`` for D3.2) in an isolated host interpreter. D3.2: the
   acceptance record, the trusted-source/profile inputs and both component contexts are built
   on the host as ``d32_plan.plan`` built them.
1. ``geometry`` (old ``capture_geometry``): unchanged Blender command line; no private data.
2. ``appearance`` (old ``capture_appearance`` without the pairing): an entry script run by
   Blender with the old arguments imports the PACKAGED ``adapter/d3_capture.py`` and worker and
   does exactly what the old ``main()`` did up to and including the raw capture
   (``raw/capture_manifest.json`` plus per-view npz; D3.2 also its raw sidecar), then stops.
   The two capture stages share one 1200 s budget (one ``run_stages`` call).
3. ``judge`` (references; no agent code; no ``.blend``): step ``pair`` runs the PACKAGED
   ``pair_declared`` (D3.2 also ``finish_pairing``) on the copied-in, host-checked raw capture
   and geometry output with the host-computed native receipt, laid out as the old
   ``capture_appearance`` output under ``/work/results``; D3.2's two capture sidecars are
   recomputed there from trusted data (the Pod-written copies are only compared). Its time
   limit is what is left of the shared capture budget (the pairing used to run inside it).
   Step ``judge`` is the unchanged old ``d3_numeric.py`` command.
4. host: the report is decoded with the old consumer (``harbor.tasks.d3.source_case_report``).

Guest paths are the old ones (``/stage/submission``, ``/stage/runtime/*.json``,
``/stage/capture/capture_geometry``, ``/work/results``, ``/inputs/{public,runtime,private}``)
except for the files the judge Pod itself writes, which live under the writable
``/work/runtime`` (the judge config ``judge.json`` and its ``.pairing.json``,
``.geometry-sidecar.json``, ``.paired-sidecar.json``) and D3.2's geometry sidecar named in the
appearance context (old ``/stage/runtime/capture_appearance.json.geometry-sidecar.json``, a
read-only mount here; now ``/work/runtime/capture_appearance.json.geometry-sidecar.json``).
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks.d3 import (CACHE, OVERRIDES, RUNTIME_NOTE, WARMUP_CMD, accepted_files_of,
                                          blender_materials, canonical, inspect_submission, override_files,
                                          science_inputs, validate_d3)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec
from caesrbench.agentpod.tasks.c1_cuda_seed import seed_materials, with_seed

MIB, GIB = 1 << 20, 1 << 30
CAPTURE_SECONDS = 1200          # shared by both capture stages (budget.json scope "capture")
JUDGE_SECONDS = 1800

# Old guest paths (d3_adapter.post_submit_stages, d32_plan.plan, c1_native guest paths).
SUBMISSION = '/stage/submission'
CFG = '/stage/runtime'
CAPTURE_ROOT = '/stage/capture'
GEOMETRY = f'{CAPTURE_ROOT}/capture_geometry'
RESULTS = '/work/results'
COMPONENT = 'release/components/d31-d32'
RUNTIME_SRC = f'/inputs/runtime/{COMPONENT}/runtime/src'
ADAPTER = '/inputs/runtime/adapter'
PUBLIC = '/inputs/public/public'
PAIRING_SOURCE = f'{RUNTIME_SRC}/caesrbench/runtime/d3_reference_pipeline.py'
PYTHON311 = '/opt/blender/4.5/python/bin/python3.11'
BLENDER = ['/opt/blender/blender', '--background', '--factory-startup', '--disable-autoexec',
           '--python-exit-code', '1', '--python']
REPORT = 'results/report.json'
# New guest paths (written inside Pods; /stage is read-only here).
OUT_ROOT = '/work/out'          # capture outputs are moved here after Blender exits
RAW_ROOT = '/stage/raw'         # judge: the appearance stage's copied-out outputs
WORK_RT = '/work/runtime'       # judge (and D3.2 appearance): Pod-written configs/sidecars
ENTRY = '/opt/caesrbench/stage'
OLD_GEOMETRY_SIDECAR = f'{CFG}/capture_appearance.json.geometry-sidecar.json'
GEOMETRY_SIDECAR = f'{WORK_RT}/capture_appearance.json.geometry-sidecar.json'

D32_BINDING_SHA256 = '77bc07022d28cb8797979c90ee34c7b5b97ecc79e84f87ad48f768dd5fcd077e'
D32_CONTEXT = 'harbor-d32-component-context-v1'
# d3_component_capture_job.REQUIRED / relevant()
D32_REQUIRED = ('caesrbench.harbor.d3_component_capture_job', 'caesrbench.harbor.d3_capture_job',
                'caesrbench.harbor.d3_submission_policy', 'caesrbench.harbor.schema',
                'caesrbench.harbor.d32_component_inspector', 'caesrbench.domains.construction_worker',
                'caesrbench.domains.construction_reference_worker',
                'caesrbench.tasks.d3_construction.contract', 'caesrbench.tasks.d3_construction.evaluation_schedule')


@dataclass(frozen=True)
class D3cRow:
    public: Path              # development /public (original files; overrides added on top)
    dev_runtime: Path         # development runtime (runtime_manifest.json + assets/ + stages/)
    eval_published: Path      # evaluation package: package/{public,release,adapter}, runtime/
    submission_max: int = 512 * MIB
    binding_file: Path | None = None    # D3.2: the evaluation package's binding.json

    @property
    def package(self) -> Path:
        return self.eval_published / 'package'

    @property
    def eval_runtime(self) -> Path:
        return self.eval_published / 'runtime'


ROWS = {
    'D3.1': D3cRow(CACHE / 'd31-mcp-timeout-r7-prepare-v1/published/package/public',
                   CACHE / 'd31-mcp-timeout-r7-prepare-v1/published/runtime',
                   CACHE / 'd31-python311-r9-post-prepare-v1/published'),
    'D3.2': D3cRow(CACHE / 'd32-exitrace-r16-prepare-v1/published/package/public',
                   CACHE / 'd32-exitrace-r16-prepare-v1/published/runtime',
                   CACHE / 'd32-closure-r18-post-prepare-v1/published',
                   binding_file=CACHE / 'd32-closure-r18-post-prepare-v1/package/binding.json'),
}


def _mib(qty: str) -> int:
    return int(qty[:-2]) * (1024 if qty.endswith('Gi') else 1)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _file_sha(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def canonical_bytes(value) -> bytes:
    """``harbor.schema.canonical_bytes`` (no newline)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def job_canonical(value) -> bytes:
    """``harbor.d3_capture_job.canonical`` (ASCII escapes)."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _write_dir(d: Path, files: dict) -> Path:
    """``d`` (recreated) holding ``{file name: bytes}``."""
    d = Path(d)
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for n, v in files.items():
        (d / n).write_bytes(v)
    return d


# --------------------------------------------------------------------------- host-side trusted inputs
_NATIVE = '''import json,sys
sys.path.insert(0,sys.argv[1])
import importlib
m=importlib.import_module(sys.argv[2])
r,_=m.inspect_package(sys.argv[3],json.load(open(sys.argv[4])))
print(json.dumps(r,sort_keys=True,allow_nan=False))
'''


def native_receipt(task_id: str, row: D3cRow, path) -> dict:
    """The native receipt the old capture stages derived from the accepted package, computed on
    the host copy with the PACKAGED inspector (pure Python: stat, sha256, mapping check)."""
    module = 'caesrbench.harbor.d32_component_inspector' if task_id == 'D3.2' else 'caesrbench.domains.construction_artifact'
    src = row.package / COMPONENT / 'runtime/src'
    proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', _NATIVE, str(src), module, str(Path(path).absolute()),
                           str(row.package / 'public/scene_contract.json')],
                          text=True, capture_output=True, env={}, cwd=row.package, timeout=120)
    if proc.returncode:
        raise ValueError('native package inspection failed: ' + proc.stderr[-1500:])
    native = json.loads(proc.stdout)
    if native.get('version') != 'd3-native-artifact-v2' or native.get('task_id') != task_id:
        raise ValueError('unexpected native receipt')
    return native


def _call_kwargs(source: str, func: str) -> dict:
    """The literal ``**{...}`` / single dict argument of ``func(...)`` in a trusted generated file."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith(func):
            arg = node.keywords[0].value if node.keywords else node.args[0]
            return ast.literal_eval(arg)
    raise ValueError(f'{func} not found')


def d32_pins(row: D3cRow) -> dict:
    """Trusted D3.2 identities from the evaluation package: binding sha, trusted source and
    profile (the literals the publisher wrote into ``public/interface/blender_submission.py``),
    checked against ``public_binding.json`` and the binding's runtime file list."""
    raw = row.binding_file.read_bytes()
    binding = json.loads(raw)
    if raw != canonical_bytes(binding) or sha256_bytes(raw) != D32_BINDING_SHA256:
        raise ValueError('D3.2 binding.json differs from the pinned binding')
    src = (row.package / 'public/interface/blender_submission.py').read_text()
    trusted = _call_kwargs(src, 'TrustedSource')
    profile = _call_kwargs(src, 'TaskProfile.from_dict')
    receipt = json.loads((row.package / 'public_binding.json').read_bytes())
    if (sha256_bytes(canonical_bytes(profile)) != receipt['profile_sha256']
            or trusted['profile_sha256'] != receipt['profile_sha256'] or binding['profile_sha256'] != receipt['profile_sha256']
            or trusted['task_id'] != 'D3.2' or profile['task_id'] != 'D3.2'):
        raise ValueError('D3.2 trusted source/profile pins differ')
    prefix = f'{COMPONENT}/runtime/src/'
    runtime = {}
    for f in binding['runtime_files']:
        if not f['path'].startswith(prefix) or not f['path'].endswith('.py'):
            continue
        name = f['path'].removeprefix(prefix).removesuffix('.py').replace('/', '.')
        name = name.removesuffix('.__init__')
        if name in D32_REQUIRED or name.startswith(('caesrbench.tasks.', 'caesrbench.domains.')):
            if _file_sha(row.package / f['path']) != f['sha256']:
                raise ValueError(f'component runtime file differs from the binding: {f["path"]}')
            runtime[name] = {'path': '/inputs/runtime/' + f['path'], 'sha256': f['sha256']}
    if not set(D32_REQUIRED) <= set(runtime):
        raise ValueError('D3.2 component helper closure incomplete')
    return {'binding_sha256': D32_BINDING_SHA256, 'trusted_source': trusted, 'profile': profile,
            'profile_sha256': receipt['profile_sha256'], 'runtime_files': runtime}


def acceptance_record(task_id: str, pins: dict, files: dict, max_bytes: int, *, deadline_monotonic=None) -> dict:
    """An acceptance receipt of the old shape (``harbor.lifecycle``), made at host validation."""
    now = time.monotonic()
    return {'schema_version': 'harbor-artifact-acceptance-v0.1', 'task_id': task_id,
            'profile_sha256': pins['profile_sha256'], 'accepted_monotonic': now,
            'binding_sha256': pins['binding_sha256'],
            'deadline_monotonic': now if deadline_monotonic is None else deadline_monotonic,
            'accepted_utc': datetime.now(timezone.utc).isoformat(), 'writer_cleanup_confirmed': True,
            'files': [{'path': p, 'sha256': s} for p, s in sorted(files.items())],
            'inventory_sha256': sha256_bytes(canonical_bytes(dict(files))),
            'entry_metadata': {p: {'executable_bits': 0, 'kind': 'file'} for p in sorted(files)},
            'limits': {'max_bytes': max_bytes, 'max_entries': None},
            'limit_semantics': {'null': 'not_enforced', 'unknown': 'not_accepted'},
            'transfer_protection': {'max_bytes': 68719476736, 'max_entries': 1000000,
                                    'max_metadata_bytes': 268435456}}


def stage_configs(task_id: str, row: D3cRow, accepted_files: list) -> dict:
    """``{'capture_geometry', 'capture_appearance', 'judge'}`` configs as the old data plans
    resolved them (``d3_adapter.py:318-379``, ``d32_plan.py``). In ``judge`` the Pod-filled
    D3.2 fields (``component_capture`` sidecar shas) are left for the judge entry."""
    pkg = row.package
    public = pkg / 'public'
    if task_id == 'D3.2':
        spec = json.loads((public / 'scene_contract.json').read_bytes())
        schedule = json.loads((public / 'evaluation_schedule.json').read_bytes())
        queries = schedule['queries']
    else:
        spec, schedule, queries = science_inputs(task_id, pkg)
    selection = json.loads((pkg / 'release/task-selection.json').read_bytes())
    selected = next(r for r in selection['tasks'] if r['task'] == task_id)
    reference_manifest = _file_sha(pkg / COMPONENT / 'references' / task_id / 'private/reference_manifest.json')
    geometry_job = dict(contract=spec, queries=queries, cameras=spec['cameras'], render=True,
                        evaluation_schedule=schedule, reference_geometry_only=True)
    appearance_job = dict(contract=spec, queries=queries, query=queries[0], evaluation_schedule=schedule,
                          reference_appearance_capture=True, purpose='declared')
    geometry = dict(accepted_files=accepted_files, job=geometry_job, submission=SUBMISSION,
                    output=RESULTS + ('/capture' if task_id == 'D3.2' else ''))
    appearance = dict(accepted_files=accepted_files, job=appearance_job, submission=SUBMISSION, output=RESULTS,
                      geometry=GEOMETRY, pairing_source=PAIRING_SOURCE,
                      pairing_source_sha256=_file_sha(pkg / COMPONENT / 'runtime/src/caesrbench/runtime/d3_reference_pipeline.py'),
                      reference_manifest_sha256=reference_manifest, source_identity=selected['grading_identity'])
    judge = dict(accepted_files=accepted_files, samples=1024, contract=spec,
                 task_metrics=dict(evaluation_schedule=schedule), visual_review=None,
                 canonical_rig_required=spec['canonical_rig'] is not None,
                 contract_sha256=hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest(),
                 pairing_binding=f'{WORK_RT}/judge.json.pairing.json', source_identity=selected['grading_identity'],
                 reference_manifest_sha256=reference_manifest, experimental=True)
    if task_id == 'D3.2':
        judge['task_metrics'] = json.loads((public / 'task_policy.json').read_bytes())
    return {'capture_geometry': geometry, 'capture_appearance': appearance, 'judge': judge}


def d32_contexts(row: D3cRow, pins: dict, acceptance: dict, configs: dict, *,
                 geometry_sidecar: str = GEOMETRY_SIDECAR) -> dict:
    """``{guest path: bytes}`` of D3.2's shared component files plus the two context pins, as
    ``d32_plan.plan`` built them (``geometry_sidecar``: see the module docstring)."""
    public = row.package / 'public'
    files, inputs = {}, {}
    base = f'{CFG}/capture_geometry.json.component'
    for name, value in (('trusted_source', pins['trusted_source']), ('profile', pins['profile']),
                        ('accepted', acceptance)):
        raw = canonical_bytes(value) + b'\n'
        files[f'{base}.{name}.json'] = raw
        inputs[name] = {'path': f'{base}.{name}.json', 'sha256': sha256_bytes(raw)}
    for name, f in (('contract', 'scene_contract.json'), ('schedule', 'evaluation_schedule.json'),
                    ('task_policy', 'task_policy.json'), ('policy', 'submission_policy.json')):
        inputs[name] = {'path': f'{PUBLIC}/{f}', 'sha256': _file_sha(public / f)}
    pairs = {}
    for stage, kind in (('capture_geometry', 'geometry'), ('capture_appearance', 'appearance')):
        output = RESULTS + ('/capture' if kind == 'geometry' else '/raw')
        context = dict(schema=D32_CONTEXT, task_id='D3.2', stage_kind=kind, binding_sha256=pins['binding_sha256'],
                       submission=SUBMISSION, output=output, sidecar=output + '.component-binding.json',
                       job_sha256=sha256_bytes(job_canonical(configs[stage]['job'])), inputs=inputs,
                       runtime_files=pins['runtime_files'], geometry=None, paired_output=None)
        if kind == 'appearance':
            context.update(geometry=dict(capture=GEOMETRY, sidecar=geometry_sidecar,
                                         context_sha256=pairs['capture_geometry'][1]),
                           paired_output=RESULTS)
        raw = canonical_bytes(context) + b'\n'
        path = f'{CFG}/{stage}.json.component-context.json'
        files[path] = raw
        pairs[stage] = (path, sha256_bytes(raw))
    return {'files': files, 'pairs': pairs}


# --------------------------------------------------------------------------- entry scripts
APPEARANCE_ENTRY = r'''
# Appearance capture without the pairing. Run by Blender with the old stage's
# Blender arguments; imports the PACKAGED adapter (d3_capture.py) and worker and repeats the
# orchestration lines of its main() up to and including the raw capture. The pairing, the
# sidecar sealing and the removal of the raw capture happen in the judge Pod.
import argparse
import importlib.util
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--task', required=True)
    parser.add_argument('--adapter', required=True)
    parser.add_argument('--runtime', required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--component-context')
    parser.add_argument('--component-context-sha256')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    spec = importlib.util.spec_from_file_location('d3_capture', args.adapter)
    cap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cap)
    sys.path.insert(0, args.runtime)
    config = json.loads(args.config.read_text())
    if (args.component_context is None) != (args.component_context_sha256 is None):
        raise ValueError('Both component context path and SHA required')
    component_context = ((args.component_context, args.component_context_sha256)
                         if args.component_context else None)
    if args.task == 'D3.2':
        job, native = cap.prepare_capture_job(config, trusted_context=None, component_context=component_context)
    else:
        if component_context is not None:
            raise ValueError('D3.1 has no component context')
        from caesrbench.domains.construction_artifact import inspect_package
        contract = config['job']['contract']
        native, _ = inspect_package(config['submission'], contract)
        cap.check_native_receipt(native, config['accepted_files'], contract['task_id'])
        job = dict(config['job'], accepted_receipt=native)
    if not job.get('reference_appearance_capture'):
        raise ValueError('appearance capture job required')
    from caesrbench.domains.construction_reference_worker import capture
    output = Path(config['output'])
    output.mkdir(parents=True, exist_ok=False)
    raw_capture = output / 'raw'
    if component_context is None:
        capture(config['submission'], job, raw_capture)
    else:
        capture(config['submission'], job, raw_capture, trusted_context=component_context)


main()
'''

PAIR_ENTRY = r'''
# Trusted pairing in the judge Pod: the PACKAGED pair_declared (D3.2 also
# finish_pairing) on the copied-in raw capture and geometry output, with the native receipt
# computed on the host. Opens no .blend and runs no agent code. Writes the judge config.
import hashlib
import importlib.util
import shutil
from pathlib import Path


def copy_plain(src, dst):
    """Copy a host-checked tree: regular files and directories only."""
    src, dst = Path(src), Path(dst)
    if src.is_symlink() or not src.is_dir():
        raise ValueError(f'{src}: not a directory')
    dst.mkdir()
    for p in sorted(src.rglob('*')):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f'{p}: not a regular file or directory')
        if p.is_dir():
            (dst / p.relative_to(src)).mkdir()
        else:
            shutil.copyfile(p, dst / p.relative_to(src))


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    cfg = wb_config()
    task, native = cfg['task'], cfg['native']
    sys.path.insert(0, cfg['runtime'])
    spec = importlib.util.spec_from_file_location('d3_capture', cfg['adapter'])
    cap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cap)
    config = json.loads(Path(cfg['appearance_config']).read_text())
    cap.check_native_receipt(native, config['accepted_files'], task)
    job = dict(config['job'], accepted_receipt=native)
    output = Path(config['output'])
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('pairing output directory is not empty')
    raw_capture = output / 'raw'
    copy_plain(cfg['raw_capture'], raw_capture)
    evidence = {'task': task, 'native_files': {k: v['sha256'] for k, v in native['files'].items()}}
    component = None
    if task == 'D3.2':
        from caesrbench.harbor.d3_capture_job import canonical, sha
        from caesrbench.harbor.d3_component_capture_job import SIDECAR, _bounded, load_context
        from caesrbench.tasks.c1_scoring import digest
        component = (cfg['context_path'], cfg['context_sha256'])
        context, data, policy, accepted = load_context(component, 'appearance')
        if context['output'] != str(raw_capture) or context['paired_output'] != str(output):
            raise ValueError('appearance context paths differ from the pairing layout')
        geometry_pair = (cfg['geometry_context_path'], context['geometry']['context_sha256'])
        gcontext, gdata, gpolicy, _ = load_context(geometry_pair, 'geometry')
        # The two sidecars write_raw_sidecar wrote in the capture Pods, recomputed here from
        # trusted inputs (host native receipt, host-built contexts, host-checked capture
        # metadata); the Pod-written copies are only compared.
        graw = _bounded(Path(context['geometry']['capture']) / 'capture.json')
        record = json.loads(graw)
        if (record.get('package') != native or record.get('task_id') != 'D3.2'
                or record.get('contract_sha256') != gpolicy.science_contract_sha256):
            raise ValueError('Original geometry contract hash differs')
        gside = dict(schema=SIDECAR, task_id='D3.2', stage_kind='geometry', context_sha256=geometry_pair[1],
                     binding_sha256=gcontext['binding_sha256'], accepted_receipt_sha256=sha(gdata['accepted']),
                     submission_policy_sha256=gpolicy.policy_sha256,
                     science_contract_sha256=gpolicy.science_contract_sha256,
                     capture_metadata_sha256=sha(graw), native_receipt=native)
        rraw = _bounded(raw_capture / 'capture_manifest.json')
        record = json.loads(rraw)
        if record.get('package') != native or record.get('task_id') != 'D3.2':
            raise ValueError('Component capture identity differs')
        if record.get('job_sha256') != digest(job):
            raise ValueError('Original appearance job hash differs')
        rside = dict(schema=SIDECAR, task_id='D3.2', stage_kind='appearance', context_sha256=component[1],
                     binding_sha256=context['binding_sha256'], accepted_receipt_sha256=sha(data['accepted']),
                     submission_policy_sha256=policy.policy_sha256,
                     science_contract_sha256=policy.science_contract_sha256,
                     capture_metadata_sha256=sha(rraw), native_receipt=native)
        for value, target, pod_copy, key in ((gside, context['geometry']['sidecar'], cfg['geometry_sidecar_pod'], 'geometry_sidecar'),
                                             (rside, context['sidecar'], cfg['raw_sidecar_pod'], 'raw_sidecar')):
            raw = canonical(value) + b'\n'
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            with open(target, 'xb') as stream:
                stream.write(raw)
            pod = Path(pod_copy)
            evidence[key] = {'path': target, 'sha256': sha(raw),
                             'pod_written_sha256': sha_file(pod) if pod.is_file() else None,
                             'pod_written_equal': pod.is_file() and pod.read_bytes() == raw}
    cap.pair_declared(config, raw_capture, config['geometry'], output, native)
    if component is not None:
        from caesrbench.harbor.d3_component_capture_job import finish_pairing
        finish_pairing(component, job, native, output=str(output))
    shutil.rmtree(raw_capture)      # as the old stage did
    judge = json.loads(Path(cfg['judge_template']).read_text())
    work = Path(cfg['judge_config']).parent
    work.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(output / 'binding.json', judge['pairing_binding'])
    if task == 'D3.2':
        cc = judge['component_capture']
        shutil.copyfile(context['geometry']['sidecar'], cc['geometry_sidecar'])
        shutil.copyfile(output / 'component-binding.json', cc['paired_sidecar'])
        cc['geometry_sidecar_sha256'] = sha_file(cc['geometry_sidecar'])
        cc['paired_sidecar_sha256'] = sha_file(cc['paired_sidecar'])
    with open(cfg['judge_config'], 'x') as stream:
        json.dump(judge, stream, sort_keys=True, allow_nan=False)
    evidence['outputs'] = {p.relative_to(output).as_posix(): sha_file(p) for p in sorted(output.rglob('*')) if p.is_file()}
    wb_write_json(str(output / 'pairing_check.json'), evidence)


main()
'''


# --------------------------------------------------------------------------- evaluation
@dataclass
class D3ComponentEvaluation:
    """D3.1/D3.2: ``geometry`` -> ``appearance`` (raw capture only) -> ``judge`` (pairing,
    then the old numeric judge); one fresh offline Pod per stage."""
    task_id: str
    row: D3cRow

    def stages(self, submission: Path, host_dir: Path, *, native: dict, acceptance: dict | None = None,
               accepted_files: list | None = None, pair_seconds: float = CAPTURE_SECONDS) -> list:
        """The three stages from host directories (no cluster). ``native``: host native receipt
        of ``submission``; ``acceptance``: D3.2 acceptance record (made here when None)."""
        from caesrbench.agentpod.evaluate_common import Stage, Step, entry_material, python_argv, sha256_file
        tid, row, pkg = self.task_id, self.row, self.row.package
        host_dir, submission = Path(host_dir), Path(submission)
        files = {p.relative_to(submission).as_posix(): sha256_file(p) for p in sorted(submission.rglob('*')) if p.is_file()}
        if accepted_files is None:
            accepted_files = accepted_files_of(files)
        if {k: v['sha256'] for k, v in native['files'].items()} != files:
            raise ValueError('native receipt differs from the submission copy')
        sub_bytes = sum(p.stat().st_size for p in submission.rglob('*') if p.is_file())
        configs = stage_configs(tid, row, accepted_files)
        shared = {}                     # guest path under /stage/runtime -> bytes (all stages)
        argv_ctx = {'capture_geometry': [], 'capture_appearance': []}
        pairs = None
        if tid == 'D3.2':
            pins = d32_pins(row)
            if acceptance is None:
                acceptance = acceptance_record(tid, pins, files, row.submission_max)
            ctx = d32_contexts(row, pins, acceptance, configs)
            shared, pairs = ctx['files'], ctx['pairs']
            for stage, (path, pin) in pairs.items():
                argv_ctx[stage] = ['--component-context', path, '--component-context-sha256', pin]
            judge_cc = dict(context_path=pairs['capture_appearance'][0], context_sha256=pairs['capture_appearance'][1],
                            job=configs['capture_appearance']['job'],
                            geometry_sidecar=f'{WORK_RT}/judge.json.geometry-sidecar.json', geometry_sidecar_sha256=None,
                            paired_sidecar=f'{WORK_RT}/judge.json.paired-sidecar.json', paired_sidecar_sha256=None)
            configs['judge']['component_capture'] = judge_cc

        def cfg_dir(name: str, own: dict) -> Material:
            files_ = {Path(p).name: v for p, v in shared.items()}
            files_.update({n: canonical(v) for n, v in own.items()})
            return Material.dir(_write_dir(host_dir / name, files_), CFG)

        static = [m for m in rl.blender_static_mounts(tid, pkg / 'public', row.eval_runtime, verify=True)
                  if m.target != '/public']
        blender_mount = [m for m in static if m.target == '/opt/blender']
        rl.prepare_host_files(tid, row.eval_runtime, host_dir / 'rt', launcher=None)
        libs = rl.blender_host_mounts(host_dir / 'rt', launcher=False)
        public = Material.dir(pkg / 'public', PUBLIC)
        runtime = Material(f'/inputs/runtime/{COMPONENT}/runtime', (rl.Source('dir', pkg / COMPONENT / 'runtime'),))
        env = {k: v for k, v in rl.blender_env().items() if k not in ('HOME', 'TMPDIR')}
        adapter_names = ['d3_capture.py', 'requirements.json'] + (['d32-derived-source.json'] if tid == 'D3.2' else [])
        cap_adapter = Material.dir(_write_dir(host_dir / 'capture-adapter', {
            n: (pkg / 'adapter' / n).read_bytes() for n in adapter_names}), ADAPTER)
        cap_size = f'{math.ceil((6 * GIB + 1.15 * sub_bytes) / GIB)}Gi'
        cap_res = Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=0,
                            memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                            materials_size=cap_size)
        base = [*[Material.from_mount(m) for m in (*static, *libs)], public, runtime, cap_adapter,
                Material.dir(submission, SUBMISSION, kind='tree')]

        # -- 1. geometry: the old command line, unchanged
        geo_cmd = [*BLENDER, f'{ADAPTER}/d3_capture.py', '--', '--runtime', RUNTIME_SRC,
                   '--config', f'{CFG}/capture_geometry.json', *argv_ctx['capture_geometry']]
        if tid == 'D3.2':   # output /work/results/capture, sidecar and job file next to it
            outputs = ['capture_geometry/', 'capture.component-binding.json', 'capture-native-job.json']
            move = (f'mkdir -p {OUT_ROOT}; [ -d {RESULTS}/capture ] && mv {RESULTS}/capture {OUT_ROOT}/capture_geometry; '
                    f'for f in capture.component-binding.json capture-native-job.json; do '
                    f'[ -f {RESULTS}/$f ] && mv {RESULTS}/$f {OUT_ROOT}/$f; done; ')
        else:               # output /work/results (job file /work/results-native-job.json)
            outputs = ['capture_geometry/']
            move = f'mkdir -p {OUT_ROOT}; [ -d {RESULTS} ] && mv {RESULTS} {OUT_ROOT}/capture_geometry; '
        geometry = Stage(
            name='geometry', argv=['sh', '-c', ' '.join(geo_cmd) + '; rc=$?; ' + move + 'exit $rc'],
            materials=[*base, cfg_dir('geometry-config', {'capture_geometry.json': configs['capture_geometry']})],
            resources=cap_res, seconds=CAPTURE_SECONDS, outputs=outputs, output_root=OUT_ROOT, env=env, cwd='/work',
            output_suffixes=('.json', '.npz'), output_max_bytes=2 * GIB, materials_size=cap_size)

        # -- 2. appearance: capture only (entry script, old Blender arguments)
        app_entry = entry_material(host_dir / 'appearance-entry', 'd3c_appearance.py', APPEARANCE_ENTRY, target=ENTRY)
        app_cmd = [*BLENDER, f'{ENTRY}/d3c_appearance.py', '--', '--task', tid, '--adapter', f'{ADAPTER}/d3_capture.py',
                   '--runtime', RUNTIME_SRC, '--config', f'{CFG}/capture_appearance.json', *argv_ctx['capture_appearance']]
        pre = ''
        if tid == 'D3.2':   # the appearance Pod's own (untrusted) check reads the geometry sidecar here
            pre = f'mkdir -p {WORK_RT} && cp {CAPTURE_ROOT}/capture.component-binding.json {GEOMETRY_SIDECAR} && '
        appearance = Stage(
            name='appearance',
            argv=['sh', '-c', pre + ' '.join(app_cmd) + f'; rc=$?; mkdir -p {OUT_ROOT}; '
                  f'[ -d {RESULTS} ] && mv {RESULTS} {OUT_ROOT}/capture_appearance; exit $rc'],
            materials=[*base, app_entry,
                       cfg_dir('appearance-config', {'capture_appearance.json': configs['capture_appearance']})],
            resources=cap_res, seconds=CAPTURE_SECONDS, outputs=['capture_appearance/'], output_root=OUT_ROOT,
            inputs={'geometry': CAPTURE_ROOT}, env=env, cwd='/work', output_suffixes=('.json', '.npz', '.png'),
            output_max_bytes=2 * GIB, materials_size=cap_size)

        # -- 3. judge: pairing (trusted, on host-checked data), then the old numeric judge
        judge_adapter = Material.dir(_write_dir(host_dir / 'judge-adapter', {
            n: (pkg / 'adapter' / n).read_bytes() for n in [*adapter_names, 'd3_numeric.py']}), ADAPTER)
        private_meta = _write_dir(host_dir / 'private-release', {
            n: (pkg / 'release' / n).read_bytes() for n in ('inventory.json', 'reference-binding.json', 'task-selection.json')})
        private = Material('/inputs/private/release', (
            rl.Source('dir', private_meta),
            rl.Source('dir', pkg / COMPONENT / 'references' / tid, f'components/d31-d32/references/{tid}')))
        release_src = Material('/inputs/runtime/release/source', (rl.Source('dir', pkg / 'release/source'),))
        pair_entry = entry_material(host_dir / 'judge-entry', 'd3c_pair.py', PAIR_ENTRY, target=ENTRY)
        pair_cfg = dict(task=tid, native=native, runtime=RUNTIME_SRC, adapter=f'{ADAPTER}/d3_capture.py',
                        appearance_config=f'{CFG}/capture_appearance.json',
                        raw_capture=f'{RAW_ROOT}/capture_appearance/raw',
                        judge_template=f'{CFG}/judge.template.json', judge_config=f'{WORK_RT}/judge.json')
        if tid == 'D3.2':
            pair_cfg.update(context_path=pairs['capture_appearance'][0], context_sha256=pairs['capture_appearance'][1],
                            geometry_context_path=pairs['capture_geometry'][0],
                            geometry_sidecar_pod=f'{CAPTURE_ROOT}/capture.component-binding.json',
                            raw_sidecar_pod=f'{RAW_ROOT}/capture_appearance/raw.component-binding.json')
        reference = f'/inputs/private/{COMPONENT}/references/{tid}/private'
        numeric = [PYTHON311, '-I', '-B', f'{ADAPTER}/d3_numeric.py', '--runtime', RUNTIME_SRC,
                   '--config', f'{WORK_RT}/judge.json', '--capture', f'{RESULTS}/appearance',
                   '--reference', reference, '--output', f'{RESULTS}/{REPORT}', '--geometry', GEOMETRY]
        pair_outputs = ['appearance/', 'binding.json', 'pairing_check.json'] + (
            ['component-binding.json', 'raw.component-binding.json'] if tid == 'D3.2' else [])
        judge = Stage(
            name='judge', argv=None, seconds=0,
            steps=[Step('pair', [PYTHON311, '-I', '-B', *python_argv(f'{ENTRY}/d3c_pair.py', pair_cfg, python='-')[1:]],
                        seconds=max(1.0, float(pair_seconds))),
                   Step('judge', numeric, seconds=JUDGE_SECONDS)],
            materials=[*[Material.from_mount(m) for m in blender_mount], public, runtime, release_src, private,
                       judge_adapter, pair_entry,
                       cfg_dir('judge-config', {'capture_appearance.json': configs['capture_appearance'],
                                                'judge.template.json': configs['judge']})],
            resources=Resources(cpu='4', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=0,
                                memory_mounts={'/dev/shm': 1024}, materials_size='8Gi'),
            outputs=[REPORT, *pair_outputs], output_root=RESULTS,
            inputs={'geometry': CAPTURE_ROOT, 'appearance': RAW_ROOT}, env=env, cwd='/work',
            output_suffixes=('.json', '.npz'), output_max_bytes=2 * GIB, materials_size='8Gi', allow_failure=True)
        return [geometry, appearance, judge]

    @staticmethod
    def bind_inputs(stage, outputs: dict, results: dict):
        """``stage`` with its ``inputs`` (earlier stages of another ``run_stages`` call) turned
        into read-only materials the way ``run_stages`` mounts inputs (outputs plus
        ``_stage_result.json``)."""
        extra = [Material(target, (rl.Source('dir', Path(outputs[src])), rl.Source('dir', Path(results[src]))),
                          name=f'in-{src}') for src, target in stage.inputs.items()]
        return replace(stage, inputs={}, materials=[*stage.materials, *extra])

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        from caesrbench.agentpod import evaluate_common as ec
        from caesrbench.harbor.tasks.d3 import source_case_report
        from caesrbench.agentpod.tasks import c1_outcomes as co
        tid, row = self.task_id, self.row
        decided = None
        if cases not in (None, [], [tid]):
            raise ValueError(f'{tid} has one case ({tid})')
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': tid, 'case': tid, 'start_utc': ec._utc(), 'ok': False, 'cleanup_all_gone': True,
                          'score': None, 'status': None, 'published': str(row.eval_published)}

        def finish(raw: dict, status: str, cleanup) -> None:
            case = source_case_report(tid, raw, stage_status=status, cleanup_confirmed=cleanup, evidence=[]).data
            ec._write(run_dir / 'case_report.json', case)
            overview.update(status=case['status'], score=case['scores']['c1_score']['value'], ok=True)
            if case['status'] == 'incomplete':          # run.json status stays evaluated
                overview['score_status'] = 'incomplete'

        def record(name, res):
            overview.setdefault('stages', {})[name] = res
            overview['cleanup_all_gone'] = overview['cleanup_all_gone'] and res['cleanup_all_gone']
            for k, v in res['stages'].items():
                overview.setdefault('stage_seconds', {})[k] = (v.get('run') or {}).get('seconds')

        try:
            copy = run_dir / 'inputs/submission'
            files = ec.copy_tree_bounded(Path(submission_dir), copy, row.submission_max)
            check = inspect_submission(row.package / 'public', copy)
            accepted = accepted_files_of(files)
            inputs = {'submission_source': str(Path(submission_dir).resolve()), 'submission_sha256': files,
                      'validation': check, 'accepted_files': accepted, 'published': str(row.eval_published),
                      'adapter_sha256': {p.name: ec.sha256_file(p) for p in sorted((row.package / 'adapter').iterdir())}}
            if not check['valid']:
                decided = co.validation_rejected(check['reason'])
                ec._write(run_dir / 'inputs.json', inputs)
                overview['reason'] = str(check['reason'])
                finish({'status': 'invalid_submission', 'reason': str(check['reason'])}, 'invalid_submission', True)
            else:
                if {k: (v['sha256'] if isinstance(v, dict) else v) for k, v in check['receipt']['files'].items()} != files:
                    raise RuntimeError('validator receipt differs from the host copy hashes')
                native = native_receipt(tid, row, copy)
                acceptance = None
                if tid == 'D3.2':
                    acceptance = acceptance_record(tid, d32_pins(row), files, row.submission_max)
                inputs.update(native_receipt=native, acceptance=acceptance)
                ec._write(run_dir / 'inputs.json', inputs)
                geometry, appearance, judge = self.stages(copy, run_dir / 'host', native=native, acceptance=acceptance,
                                                          accepted_files=accepted)
                res = await ec.run_stages([geometry, appearance], run_dir / 'capture', shared_seconds=CAPTURE_SECONDS,
                                          order_id=order_id, kube=kube)
                record('capture', res)
                st = res['stages']
                failed = next((s for s in ('geometry', 'appearance') if s in st and not st[s].get('ok')), None)
                from caesrbench.agentpod.tasks.c1_outcomes import terminal, untrusted_output_rejected
                # geometry and appearance are untrusted (they open the agent's .blend)
                rejected = untrusted_output_rejected(res, failed) if not res['ok'] and failed else None
                if not res['ok'] and failed and st[failed].get('reason') in ('command_failed', 'time_limit'):
                    # Old harness: a failed capture stage was candidate_failed -> invalid_submission.
                    decided = co.stage_command_failed(failed, st[failed])
                    overview['reason'] = f'{failed} {st[failed]["reason"]} (exit {st[failed]["run"]["exit_code"]})'
                    finish({'status': 'invalid_submission', 'reason': overview['reason']}, 'invalid_submission',
                           overview['cleanup_all_gone'])
                elif rejected:
                    decided = co.output_rejected(failed, rejected)
                    overview['controller_terminal'] = terminal(failed, rejected)
                    overview['reason'] = rejected
                    finish({'status': 'invalid_submission', 'reason': rejected,
                            'controller_terminal': overview['controller_terminal']}, 'invalid_submission',
                           overview['cleanup_all_gone'])
                    overview['ok'] = bool(overview['cleanup_all_gone'])
                elif not res['ok']:
                    raise RuntimeError(f'capture stages failed: {res.get("error")}')
                else:
                    # The pairing used to run inside the shared capture budget: give it what is left.
                    left = CAPTURE_SECONDS - float(res['seconds_used'])
                    if left <= 0:
                        raise TimeoutError('shared capture budget exhausted before the pairing')
                    judge = replace(judge, steps=[replace(judge.steps[0], seconds=left), *judge.steps[1:]])
                    overview['pair_seconds_limit'] = round(left, 3)
                    results = {k: run_dir / 'capture/stage_results' / k for k in judge.inputs}
                    judge = self.bind_inputs(judge, res['outputs'], results)
                    jres = await ec.run_stages([judge], run_dir / 'judge', order_id=order_id, kube=kube)
                    record('judge', jres)
                    jst = jres['stages'].get('judge') or {}
                    steps = {s['name']: s for s in jst.get('steps') or []}
                    overview['judge_steps'] = {k: {f: v.get(f) for f in ('exit_code', 'seconds', 'reason', 'limit')}
                                               for k, v in steps.items()}
                    if 'judge' not in jres.get('outputs', {}):
                        raise RuntimeError(f'judge stage failed: {jres.get("error")}')
                    if (steps.get('pair') or {}).get('reason') in ('command_failed', 'time_limit'):
                        # Pairing failures were capture_appearance failures (candidate_failed).
                        decided = co.stage_command_failed('judge', jst, step='pair')
                        overview['reason'] = f'pairing {steps["pair"]["reason"]} (exit {steps["pair"]["exit_code"]})'
                        finish({'status': 'invalid_submission', 'reason': overview['reason']}, 'invalid_submission',
                               overview['cleanup_all_gone'])
                    elif not jst.get('ok'):
                        raise RuntimeError(f'numeric judge failed: {jst.get("reason")} step {jst.get("failed_step")}')
                    else:
                        report_path = Path(jres['outputs']['judge']) / REPORT
                        raw = ec.load_report(report_path)
                        shutil.copyfile(report_path, run_dir / 'report.json')
                        overview['report_sha256'] = ec.sha256_file(run_dir / 'report.json')
                        if raw.get('status') == 'invalid_submission':
                            status = 'invalid_submission'
                        elif raw.get('evaluation_status') == 'incomplete':
                            status = 'incomplete'
                        else:
                            status = 'evaluated'
                        finish(raw, status, overview['cleanup_all_gone'])
                        decided = (co.scorer_declared_invalid('judge', raw) if status == 'invalid_submission'
                                   else co.outcome('evaluated'))
        except BaseException as exc:  # noqa: BLE001 - recorded; run_stages already cleaned up
            overview['ok'] = False
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        overview.update(co.final_outcome(overview, decided))
        overview['end_utc'] = ec._utc()
        overview['wall_seconds'] = round(time.monotonic() - t0, 3)
        ec._write(run_dir / 'run.json', overview)
        return overview


# --------------------------------------------------------------------------- specs
def d3_component_task(task_id: str) -> TaskSpec:
    row = ROWS[task_id]
    resources = Resources(cpu='8', memory='32Gi', workspace='64Gi', ephemeral_storage='4Gi', gpu=1,
                          memory_mounts={'/dev/shm': 1024}, container_env=dict(rl.BLENDER_CONTAINER_ENV),
                          materials_size='9216Mi')

    def prepare_materials(host_dir: Path) -> list:
        res = json.loads((row.public / 'budget.json').read_text())['stages']['development']['resources']
        if (int(res['cpu_limit']) != int(resources.cpu) or res['memory_limit_mib'] != _mib(resources.memory)
                or res['gpu_count'] != resources.gpu or res['workspace_mib'] != _mib(resources.workspace)):
            raise ValueError(f'{task_id} budget.json development resources differ from the spec')
        rl.prepare_host_files(task_id, row.dev_runtime, host_dir, launcher=None)   # libSM/libICE only
        return [Material.from_mount(m) for m in rl.blender_host_mounts(host_dir, launcher=False)]

    return TaskSpec(
        task_id=task_id,
        materials=blender_materials(task_id, row.public, row.dev_runtime, override_files(task_id)) + seed_materials(),
        prepare_materials=prepare_materials,
        env=rl.blender_env(),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE,
        dev_resources=resources,
        warmup_argv=['sh', '-c', with_seed(WARMUP_CMD)],
        warmup_files={'warmup_blender.py': row.dev_runtime / 'stages/development/warmup_blender.py'},
        warmup_timeout_sec=1200,
        validate=lambda path: validate_d3(row.public, path),
        evaluation=D3ComponentEvaluation(task_id, row),
        reject_skipped=True,    # as the old validators: links and special files in a submission are refused
        # the package is sealed (D1, D2: submission.json lists every file with its hash;
        # D3: exactly three names), and evaluation never executes anything submitted: keep the
        # copied-out submission byte for byte as the agent packaged it.
        keep_submission_bytecode=True,
        notes=('Evaluation verified with the old accepted submission; '
               'development not run.'),
    )


def d31() -> TaskSpec:
    return d3_component_task('D3.1')


def d32() -> TaskSpec:
    return d3_component_task('D3.2')


TASKS_COMPONENT = {'D3.1': d31, 'D3.2': d32}
