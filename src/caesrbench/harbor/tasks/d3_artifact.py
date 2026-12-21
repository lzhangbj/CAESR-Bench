"""D3 artifact task-side v0.2 identity, pure plans and trusted result consumption.

Exports bind the unchanged source public package/runtime plus explicit TARGET
requirements. They are development inputs, not an operational CUDA release.
Use shared runtime admission before dispatch. This module does not implement
DimensionAdapter's unspecified Mapping receipt conventions or a backend factory.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Sequence

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, single_case_result
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes
from .d3 import D3SourcePackage, TASKS, METRICS, cuda_component_proposal, source_case_report

DECLARATION = 'adapter/requirements.json'
NUMERIC = 'adapter/d3_numeric.py'
REPORT = 'results/report.json'


def execution_stages(task):
    if task not in TASKS:
        raise ContractError('Expected D3 task')
    return ('capture_geometry', 'capture_appearance', 'judge') if task in TASKS[:2] else ('capture_native', 'judge')


def requirements(package: D3SourcePackage, task: str):
    """Known task changes, separately named from frozen source contracts."""
    profile = load_profiles(revision='round2')[task]
    row = package.audit['tasks'][task]
    contract_identity = package._identity(row['selection']['public'] + '/scene_contract.json')
    contract_identity.verify(package.root)
    spec = json.loads((package.root / contract_identity.path).read_text())
    source_contract = dict(profile=spec['profile'], limits=spec['limits'], render=spec['render'],
                           components=len(spec['components']), controls=len(spec['controls']))
    data = dict(schema='d3-artifact-development-v1', task_id=task, runtime_ready=False,
        target_profile_sha256=profile.sha256, source_public_is_operational_target=False,
        source_contract=source_contract, source_development_seconds=6000,
        target_development_seconds=3600, target_render=profile.data['render'],
        target_submission_bytes=profile.data['limits']['submission_bytes'],
        snapshot_bytes=4 * 1024**3, capture_parser_bytes=(256 * 1024**2 if task == 'D3.4' else 4 * 1024**3),
        capture_parser_limit_scope='native evaluation.load_capture; D3.4 override independent of package_bytes',
        capture_scope_seconds=1200, judge_seconds=1800, case_ids=[task],
        metric=METRICS[task], unit='points / 100',
        source_grader_runtime=row['selection']['grader_runtime'],
        source_acceptance_runtime=row['selection']['acceptance_runtime'],
        blockers=['Shared versioned C1 public generator: 3600 seconds, target caps, policy/schedule hashes',
                  'Shared CUDA worker/device propagation, qualified Blender 4.5.3 and installed dependency identity',
                  'Shared StageInvocation factory, trusted dynamic job/policy inputs and generic admission',
                  'Measured controller quotas, transfer/cleanup and new runtime qualification'])
    if task in TASKS[:2]:
        data['cuda_component_design'] = cuda_component_proposal(package, task)
        data['blockers'].append('Fixed-component declared capture merge/alignment and appearance binding from verified handoffs')
    if task == 'D3.4':
        data['capture_limit_change'] = dict(module='tasks/d3_construction/dress_reconstruction_metrics.py',
            function='validate_native_capture', max_bytes=256 * 1024**2,
            source_sha256='282d14a524031f9221e4be6ee00ccb8736a9ed0a79bf0b9649f8099baf3b2632',
            change='load_capture(max_bytes=CAPTURE_BYTES) independent of limits[package_bytes]',
            applied_to_frozen_source=False)
        data['blockers'].append('Shared rebuilt runtime must apply the independently pinned D3.4 parser cap')
    return data


@dataclass(frozen=True)
class PreparedD3:
    root: Path
    binding: TaskBinding
    profile: TaskProfile

    def verify(self):
        from caesrbench.harbor.verification import published_result
        def verify():
            self.binding.validate_identity(self.profile)
            self.binding.verify(self.root, self.profile)
        return published_result('d3.prepared-static-v1',
            [str(self.root.absolute()), self.binding.sha256, self.profile.sha256], verify)

    def prepare_public(self, destination: Path):
        self.verify()
        raise ContractError('Operational C1 public export requires shared versioned generator; source remains 6000s/CPU')

    def validate_source_submission(self, source_package: D3SourcePackage, artifact: Path):
        """Original inspector only, suitable for explicitly marked source fixtures.

        Target acceptance must use the shared generated public contract validator;
        silently enforcing the old smaller submission cap would be incorrect.
        """
        self.verify()
        source = source_package.binding(self.binding.task_id)
        if (source.source_commit, source.public_files, source.selector, source.release_manifest) != (
                self.binding.source_commit, self.binding.public_files, self.binding.selector, self.binding.release_manifest):
            raise ContractError('Source validator belongs to another binding')
        return source_package.inspect_source_submission(self.binding.task_id, artifact)

    def validate_submission(self, artifact: Path):
        self.verify()
        raise ContractError('Target submission validator requires shared generated C1 contract; use validate_source_submission only for source fixtures')


def export_task(package: D3SourcePackage, task: str, destination: Path) -> PreparedD3:
    """Export complete serializable static identity without changing frozen bytes."""
    if task not in TASKS:
        raise ContractError('Expected D3 task')
    package.verify()
    destination = Path(destination).absolute()
    if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('D3 export destination must be absent and unlinked')
    if destination.is_relative_to(package.root) or package.root.is_relative_to(destination):
        raise ContractError('D3 export overlaps source package')
    profile = load_profiles(revision='round2')[task]
    row = package.audit['tasks'][task]
    public = tuple(package._identity(p) for p in row['public'])
    private = tuple(package._identity(p) for p in sorted(set(row['private'] + [
        'task-selection.json', 'reference-binding.json', 'inventory.json'])))
    runtime = tuple(package._identity(p) for p in sorted(set(row['runtime'] + row['validator'] + row['support'])))
    generated = {DECLARATION: canonical_bytes(requirements(package, task)),
                 NUMERIC: Path(__file__).with_name('d3_numeric.py').read_bytes()}
    runtime += tuple(FileIdentity(name, hashlib.sha256(data).hexdigest()) for name, data in generated.items())
    grader = 'release/' + row['selection']['grader_runtime'] + '/src/caesrbench/'
    entries = {stage: grader + 'domains/' + ('construction_reference_worker.py' if stage == 'capture_appearance'
               else 'construction_worker.py') for stage in execution_stages(task) if stage != 'judge'}
    entries['judge'] = NUMERIC
    inputs = {stage.stage_id: () for stage in profile.stages}
    public_paths = tuple(f.path for f in public)
    # No private references, support weights or controller validator reach capture.
    capture_runtime = tuple(package._identity(p).path for p in row['runtime'])
    for stage in entries:
        inputs[stage] = (*public_paths, *capture_runtime, DECLARATION)
    inputs['judge'] = tuple(f.path for f in (*public, *private, *runtime))
    inputs['development'] = public_paths
    binding = TaskBinding(task, profile.sha256, package.audit['source_commit'],
        FileIdentity('selector.json', package.audit['selector']['sha256']), package._identity('release.json'),
        public, private, entries, runtime_files=runtime, case_ids=(task,), stage_inputs=inputs,
        runtime_contract_version=RUNTIME_CONTRACT_VERSION)
    binding.validate_identity(profile)
    destination.mkdir(parents=True, mode=0o700)
    try:
        for f in (binding.selector, binding.release_manifest, *public, *private, *runtime):
            target = destination / f.path
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if f.path in generated:
                target.write_bytes(generated[f.path])
            else:
                f.verify(package.root)
                shutil.copyfile(package.root / f.path, target)
            target.chmod(0o600)
            f.verify(destination)
        (destination / 'binding.json').write_bytes(canonical_bytes(binding.to_dict()))
        restored = TaskBinding.from_dict(json.loads((destination / 'binding.json').read_text()))
        if restored.sha256 != binding.sha256:
            raise ContractError('Binding serialization lost identity')
        prepared = PreparedD3(destination, restored, profile)
        prepared.verify()
        return prepared
    except BaseException:
        shutil.rmtree(destination)
        raise


def _accepted(prepared, accepted, development):
    prepared.verify()
    if not isinstance(accepted, AcceptedArtifact) or not isinstance(development, ReleasedDevelopment):
        raise ContractError('Shared AcceptedArtifact and ReleasedDevelopment required')
    receipt = accepted.verify()
    b = prepared.binding
    if (receipt['task_id'], receipt['profile_sha256'], receipt.get('binding_sha256')) != (
            b.task_id, b.profile_sha256, b.sha256):
        raise ContractError('D3 acceptance identity mismatch')
    development.verify(b, accepted)
    return receipt


def verify_chain(prepared: PreparedD3, accepted: AcceptedArtifact, development: ReleasedDevelopment,
                 handoffs: Sequence[StageHandoff]):
    """Validate a prefix of the exact task graph, including static inputs and clock continuity.

    Call before shared cleanup reclaims output directories. A historical receipt
    whose outputs were removed is insufficient for new result conversion.
    """
    _accepted(prepared, accepted, development)
    binding = prepared.binding
    stages = execution_stages(binding.task_id)
    if len(handoffs) > len(stages):
        raise ContractError('Extra/duplicate D3 stage handoff')
    receipts = []
    for index, handoff in enumerate(handoffs):
        if not isinstance(handoff, StageHandoff):
            raise ContractError('Shared StageHandoff required')
        r = handoff.verify()
        expected = (RUNTIME_CONTRACT_VERSION, binding.task_id, binding.profile_sha256, binding.sha256,
                    binding.task_id, stages[index], accepted.receipt_sha256,
                    handoffs[index - 1].receipt_sha256 if index else None)
        actual = tuple(r.get(k) for k in ('schema_version', 'task_id', 'profile_sha256', 'binding_sha256',
                        'case_id', 'stage_id', 'accepted_receipt_sha256', 'upstream_receipt_sha256'))
        if actual != expected:
            raise ContractError('D3 stage/upstream identity mismatch')
        if stages[index].startswith('capture') and r['status'] == 'completed':
            required = 'capture_manifest.json' if stages[index] == 'capture_appearance' else 'capture.json'
            if required not in r['outputs']:
                raise ContractError('Completed D3 capture is missing its manifest')
        selected = {f.path: f.sha256 for files in binding.stage_files(stages[index]).values() for f in files}
        if r.get('static_inputs') != selected:
            raise ContractError('D3 stage input identity mismatch')
        stage_spec = next(s.data for s in prepared.profile.stages if s.stage_id == stages[index])
        if (r.get('budget_scope'), r.get('active_seconds')) != (stage_spec['budget_scope'], stage_spec['active_seconds']):
            raise ContractError('D3 stage budget identity mismatch')
        if index == 0 and r.get('development_cleanup') != development.cleanup:
            raise ContractError('D3 development release mismatch')
        if index and r['budget_scope'] == receipts[-1]['budget_scope'] and (
                r.get('deadline_monotonic') is None or r.get('deadline_monotonic') != receipts[-1].get('deadline_monotonic')):
            raise ContractError('D3 cumulative capture deadline changed')
        receipts.append(r)
    return receipts


def stage_invocation(prepared: PreparedD3, *, accepted: AcceptedArtifact,
                     development: ReleasedDevelopment, prior: Sequence[StageHandoff],
                     config: Path, output: Path, blender_binary: Path | None = None,
                     python_binary: str = 'python3', capture: Path | None = None,
                     geometry: Path | None = None) -> StageInvocation:
    """Pure source-entry plan. Dynamic job/policy paths belong to the trusted factory.

    No target admission is granted. The caller must bind the generated config to
    the verified acceptance and handoffs and replace/rebind the source runtime
    after the shared CUDA/public transformation. No speculative shared mount paths.
    """
    receipts = verify_chain(prepared, accepted, development, prior)
    stages = execution_stages(prepared.binding.task_id)
    if len(prior) >= len(stages):
        raise ContractError('D3 stage chain is already complete')
    if any(r['status'] != 'completed' for r in receipts):
        raise ContractError('Failed capture cannot authorize another D3 stage')
    stage = stages[len(prior)]
    entry = prepared.root / prepared.binding.entrypoints[stage]
    if stage == 'judge':
        if prepared.binding.task_id not in TASKS[:2] and geometry is not None:
            raise ContractError('Native judge does not accept a second geometry input')
        if capture is None or (prepared.binding.task_id in TASKS[:2] and geometry is None):
            raise ContractError('Verified capture paths are required for numeric judge')
        # These must point within the corresponding verified outputs, never a caller's arbitrary capture.
        expected_capture = prior[-1].directory / 'outputs'
        if not Path(capture).resolve().is_relative_to(expected_capture.resolve()):
            raise ContractError('Capture path outside verified handoff')
        if prepared.binding.task_id in TASKS[:2]:
            if not Path(geometry).resolve().is_relative_to((prior[0].directory / 'outputs').resolve()):
                raise ContractError('Geometry path outside verified handoff')
        declaration = json.loads((prepared.root / DECLARATION).read_text())
        runtime = prepared.root / 'release' / declaration['source_grader_runtime'] / 'src'
        # Reference root is derived from bound private identities, not caller input.
        refs = [f.path for f in prepared.binding.private_files if '/private/' in f.path]
        reference = prepared.root / refs[0].split('/private/')[0] / 'private'
        if prepared.binding.task_id not in TASKS[:2]:
            reference /= 'reference_capture'
        argv = (python_binary, '-I', '-B', str(entry), '--runtime', str(runtime), '--config', str(config),
                '--capture', str(capture), '--reference', str(reference), '--output', str(output / REPORT))
        if geometry is not None:
            argv += ('--geometry', str(geometry))
        outputs = (REPORT,)
    else:
        if blender_binary is None:
            raise ContractError('Shared qualified Blender 4.5.3 executable must be explicit')
        runtime = entry.parents[2]
        bootstrap = f'import sys,runpy; sys.path.insert(0,{str(runtime)!r}); runpy.run_path({str(entry)!r},run_name="__main__")'
        argv = (str(blender_binary), '--background', '--python-expr', bootstrap, '--',
                '--package', str(accepted.directory / 'artifact'), '--job', str(config), '--output', str(output))
        outputs = ('capture_manifest.json',) if stage == 'capture_appearance' else ('capture.json',)
    inputs = tuple(f for group in prepared.binding.stage_files(stage).values() for f in group)
    return StageInvocation(stage, argv, inputs, outputs, case_key=prepared.binding.task_id)


def case_from_handoffs(prepared: PreparedD3, *, accepted: AcceptedArtifact,
                       development: ReleasedDevelopment, handoffs: Sequence[StageHandoff]) -> CaseReport:
    """Read only the report authenticated by the numeric judge's actual output inventory."""
    receipts = verify_chain(prepared, accepted, development, handoffs)
    task = prepared.binding.task_id
    evidence = [dict(receipt_sha256=h.receipt_sha256, stage_id=r['stage_id']) for h, r in zip(handoffs, receipts)]
    raw = {}
    status = 'invalid_submission' if any(r['status'] == 'candidate_failed' for r in receipts) else 'incomplete'
    if len(receipts) == len(execution_stages(task)):
        receipt = receipts[-1]
        if REPORT in receipt['outputs']:
            raw = json.loads((handoffs[-1].directory / 'outputs' / REPORT).read_text())
            handoffs[-1].verify()  # Reject changes during the read.
            if any(r['status'] == 'candidate_failed' for r in receipts):
                status = 'invalid_submission'  # original exception score is not an official zero
            elif raw.get('status') == 'invalid_submission':
                status = 'invalid_submission'
            elif raw.get('evaluation_status') == 'incomplete':
                status = 'incomplete'
            else:
                status = 'evaluated'
    return source_case_report(task, raw, stage_status=status, cleanup_confirmed=True, evidence=evidence)


def result_from_handoffs(prepared: PreparedD3, *, accepted: AcceptedArtifact,
                         development: ReleasedDevelopment, chains: Sequence[Sequence[StageHandoff]]):
    """Single scene passthrough; shared gate catches missing/duplicate cases.

    Infrastructure/cleanup failures have no valid StageHandoff: shared StageFailure
    must remain an execution error. Never convert one into a candidate zero.
    """
    _accepted(prepared, accepted, development)
    reports = [case_from_handoffs(prepared, accepted=accepted, development=development, handoffs=chain)
               for chain in chains]
    return single_case_result(task_id=prepared.binding.task_id, case_id=prepared.binding.task_id,
                              reports=reports, metric='c1_score')


def source_stage_config(prepared: PreparedD3, *, accepted: AcceptedArtifact,
                        development: ReleasedDevelopment, prior: Sequence[StageHandoff]):
    """Original job/policy construction for source fixtures, never a target public transform.

    The native receipt is reconstructed from already accepted, verified bytes.
    D3.1/2 judge pairing/appearance binding must be supplied by the shared worker;
    neither old CPU qualifications nor unverified manifests are silently reused.
    """
    receipts = verify_chain(prepared, accepted, development, prior)
    stages = execution_stages(prepared.binding.task_id)
    if len(prior) >= len(stages) or any(r['status'] != 'completed' for r in receipts):
        raise ContractError('Cannot construct config after completed/failed chain')
    task, stage = prepared.binding.task_id, stages[len(prior)]
    public = prepared.root / 'release/cases' / task / 'public'
    spec = json.loads((public / 'scene_contract.json').read_text())
    a = accepted.verify()
    native_files = {f['path']: dict(sha256=f['sha256'], bytes=(accepted.directory / 'artifact' / f['path']).stat().st_size)
                    for f in a['files']}
    if set(native_files) != {'scene.blend', 'mapping.json', 'summary.md'}:
        raise ContractError('D3 source config requires exactly the original native package')
    native = dict(version='d3-native-artifact-v2', task_id=task, files=native_files,
                  bytes=sum(f['bytes'] for f in native_files.values()))
    if task == 'D3.5':
        runtime = prepared.root / 'release/source/src'
        code = ('import json,sys; sys.path.insert(0,sys.argv[1]); '
                'from caesrbench.tasks.d3_construction.horse_contract import queries; '
                'print(json.dumps(queries(json.load(open(sys.argv[2]))),allow_nan=False))')
        proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(runtime),
                               str(public / 'scene_contract.json')], capture_output=True, text=True,
                              env={}, cwd=prepared.root, timeout=30, check=True)
        queries = json.loads(proc.stdout)
        schedule = None
    else:
        from caesrbench.harbor.c1_public import validate_d3_schedule
        component = None
        if task == 'D3.1':
            from caesrbench.harbor.d31_schedule import bundle
            component = bundle(prepared.root/'release')
        schedule = validate_d3_schedule(public, spec, component=component)
        queries = schedule['queries']
    if stage != 'judge':
        config = dict(contract=spec, queries=queries, cameras=spec['cameras'], render=True,
                      accepted_receipt=native)
        if schedule is not None:
            config['evaluation_schedule'] = schedule
        if stage == 'capture_geometry':
            config['reference_geometry_only'] = True
        if stage == 'capture_appearance':
            config = dict(contract=spec, queries=queries, query=queries[0], evaluation_schedule=schedule,
                          reference_appearance_capture=True, purpose='declared', accepted_receipt=native)
    else:
        if task in TASKS[:2]:
            raise ContractError('Shared verified declared capture pairing/alignment and appearance binding required')
        config = dict(samples=1024, contract=spec,
            task_metrics={} if schedule is None else dict(evaluation_schedule=schedule),
            visual_review=None, accepted_receipt=native, canonical_rig_required=spec['canonical_rig'] is not None,
            contract_sha256=hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest())
    accepted.verify()
    return config


D34_SEPARATE_OUTPUTS = ('capture', 'capture.submission-binding.json')


def separate_native_outputs(task):
    """Native preparation ABI only; components and legacy stage layouts stay separate."""
    if task != 'D3.4':
        raise ContractError('Separate native data chain supports D3.4 only')
    return D34_SEPARATE_OUTPUTS
