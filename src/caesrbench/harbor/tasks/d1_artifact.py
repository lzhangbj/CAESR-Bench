"""D1 artifact integration against the round-five shared typed interfaces.

Bindings and plans are inspectable while catalog/publication blockers remain.
Only shared run_stage can dispatch, and it retains the shared admission gate.
The original source package is an explicit input; no main-worktree fallback.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import time
from pathlib import Path
from typing import Mapping, Sequence

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff, run_stage
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, gate_cases, single_case_result
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, relative_path
from . import d1

CASE = 'selected_scene'
METRIC = 'category_scoring.score'
WORKER = 'artifact/d1_entry.py'
QUALIFICATION_SCOPES = {'D1.3': 'released_reference_agreement',
                        'D1.5': 'synthetic_observed_surface_and_novel_view'}
SOURCE_PREFIX = 'source/src/caesrbench/'
PRIVATE_MODULES = {
    'D1.1': {'d1_1_primitive_scene': ('evaluation', 'geometry_alignment')},
    'D1.2': {'d1_2_complex_object': ('scoring', 'observed_region', 'registration', 'geometry_evaluation')},
    'D1.3': {'d1_3_rigid_objects': ('numeric_geometry', 'observability', 'precision_sampling',
                                'full_geometry', 'native_judge', 'readiness', 'scoring', 'depth', 'full_scene')},
    'D1.4': {'d1_4_multi_human': ('body', 'evaluation', 'silhouette', 'scoring')},
    'D1.5': {'d1_5_street': ('contract', 'scoring', 'qualification', 'native_judge', 'registration')},
}


def profile(task):
    if task not in d1.TASKS:
        raise ContractError('Unknown D1 task')
    return load_profiles(revision='round2')[task]


def stage_ids(p):
    return tuple(s.stage_id for s in p.stages if s.data['kind'] in ('build', 'judge'))


def _read_bound(root, rows, path):
    row = rows[path]
    FileIdentity(row['install_path'], row['sha256']).verify(root)
    return json.loads((root/row['install_path']).read_bytes())


def _private_names(task, phase, rows, root):
    """Expand the selected source's reference paths; never mount oracle directories.

    Matches d1_1_stages.private_reference_bundle, d1_smoke.private_bundle and
    d1_3_evaluation.reference_subset. This is input selection, not scorer logic.
    """
    prefix = f'cases/{task}/private/'
    if phase in ('build', 'judge_inspect', 'judge_render'):
        return set()
    if task == 'D1.1':
        names = {'reference/capture.json', 'reference/cameras.json', 'category_scoring.json'}
        for i in range(6):
            names.update(f'reference/image_{i:02d}.{ext}' for ext in ('depth.f32', 'labels.u16'))
            names.add(f'reference/captured_image_{i:02d}.png')
            names.update(f'reference/hidden_{i:02d}.{ext}' for ext in ('png', 'depth.f32', 'labels.u16', 'supported.u8'))
        return {prefix+n for n in names}
    ref = _read_bound(root, rows, prefix+'reference.json')
    names = {'reference.json'}
    def add(path):
        relative_path(path)
        if not path.startswith('private/'):
            raise ContractError('Reference path outside private boundary')
        names.add(path.removeprefix('private/'))
    if task == 'D1.3':
        if phase == 'judge_align':
            names.update(('reference.npz', 'support_audit/fit_support.npz'))
            cameras, keys = ref['cameras']['inputs'], ('geometry_auxiliary',)
        else:
            cameras, keys = ref['cameras']['hidden'], ('image', 'mask', 'source_mask', 'geometry_auxiliary')
            names.add('category_scoring.json')
            if prefix+'launch_qualification.json' in rows:
                names.add('launch_qualification.json')
                q = _read_bound(root, rows, prefix+'launch_qualification.json')
                for item in q.get('checks', {}).values():
                    if item.get('receipt'): add(item['receipt'])
        for camera in cameras:
            for key in keys:
                if camera.get(key): add(camera[key])
    else:
        names.update(('reference.npz', 'category_scoring.json'))
        if task == 'D1.5' or (task == 'D1.2' and ref.get('precision_policy') == 'input-ray-region-v1'):
            for camera in ref['cameras']['inputs']:
                add(camera.get('geometry_auxiliary') or camera['auxiliary'])
        if task == 'D1.5':
            if prefix+'native_qualification.json' in rows: names.add('native_qualification.json')
            names.update(p.removeprefix(prefix) for p in rows if p.startswith(prefix+'scoring_masks/') and p.endswith('.npz'))
        for camera in ref['cameras']['hidden']:
            add(camera['image'])
            for path in camera.get('person_silhouette_masks', {}).values(): add(path)
            for key in ('mask', 'source_mask', 'auxiliary', 'geometry_auxiliary', 'silhouette_mask', 'silhouette_valid'):
                if camera.get(key): add(camera[key])
    return {prefix+n for n in names}


def build_bindings(evidence: Mapping, package_root: Path) -> tuple[TaskBinding, ...]:
    """Upgrade the audited source to complete v0.2 identity, without claiming readiness.

    Caller installs this version's d1_entry.py at WORKER in the explicit package.
    Frozen release data is not rewritten; public operational generation is shared.
    """
    root = Path(package_root)
    rows = {r['release_path']: r for r in evidence['files']}
    def identity(path):
        if path not in rows:
            raise ContractError(f'Required selected source missing: {path}')
        r = rows[path]
        return FileIdentity(r['install_path'], r['sha256'])
    worker = FileIdentity(WORKER, d1.sha256(Path(__file__).with_name('d1_entry.py')))
    worker.verify(root)
    bindings = []
    for task in d1.TASKS:
        p = profile(task)
        selection = evidence['tasks'][task]['source_selection']
        if selection['profile'] != p.data['profile']:
            raise ContractError('Source profile/target ABI mismatch')
        public = tuple(identity(selection['public']+'/'+n) for n in sorted(selection['public_files']))
        runtime_by_stage, private_by_stage = {}, {}
        for stage in stage_ids(p):
            paths = set()
            if stage not in ('build', 'judge_inspect', 'judge_render'):
                if task == 'D1.1':
                    paths.update(SOURCE_PREFIX+'tasks/d1_common/'+n+'.py'
                                 for n in ('__init__', 'metrics', 'image_metrics', 'perceptual', 'camera_metrics'))
                else:
                    paths.update(k for k in rows if k.startswith(SOURCE_PREFIX+'tasks/d1_common/') and k.endswith('.py'))
                paths.update(SOURCE_PREFIX+'tasks/'+n+'.py' for n in ('c1_scoring', 'c1_scoring_adapters'))
                paths.add(SOURCE_PREFIX+'tasks/d1_1_primitive_scene/geometry_alignment.py')
                for directory, modules in PRIVATE_MODULES[task].items():
                    paths.update(SOURCE_PREFIX+'tasks/'+directory+'/'+n+'.py' for n in modules)
                # Bind package roots too; never fall through to an unrelated
                # installed caesrbench regular package instead of staged code.
                public_modules = {n.removeprefix('interface/caesrbench/') for n in selection['public_files']
                                  if n.startswith('interface/caesrbench/')}
                inits = {'__init__.py', 'tasks/__init__.py'} | {
                    'tasks/'+directory+'/__init__.py' for directory in PRIVATE_MODULES[task]}
                paths.update(SOURCE_PREFIX+n for n in inits if n not in public_modules)
                if stage == 'judge_score':
                    paths.add('source/private_data/d1_dependencies/lpips/alex_v01.npz')
            if task == 'D1.4':
                paths.update(k for k in rows if k.startswith('source/private_data/d1_dependencies/smplx/'))
            # Public identities already belong to public_files, never also runtime_files.
            runtime_by_stage[stage] = {identity(k) for k in paths if not k.startswith('cases/')}
            private_by_stage[stage] = {identity(k) for k in _private_names(task, stage, rows, root)}
        development_runtime = {identity(k) for k in rows
            if task == 'D1.4' and k.startswith('source/private_data/d1_dependencies/smplx/')}
        runtime = {worker} | development_runtime | set().union(*runtime_by_stage.values())
        private = set().union(*private_by_stage.values())
        # Historical qualification documents are retained as private identity only;
        # no stage is allowed to inherit admission for new source/time conditions.
        private.update(identity(k) for k in ('scientific-qualification.json', 'qualification/review.json'))
        inputs = {s.stage_id: () for s in p.stages}
        inputs['development'] = tuple(sorted(f.path for f in (*public, *development_runtime)))
        for stage in stage_ids(p):
            inputs[stage] = tuple(sorted({f.path for f in public} | {worker.path} |
                {f.path for f in runtime_by_stage[stage]} | {f.path for f in private_by_stage[stage]}))
        b = TaskBinding(task, p.sha256, evidence['source_commit'], FileIdentity(**evidence['selector']),
            identity('release.json'), public, tuple(sorted(private, key=lambda f:f.path)),
            {stage: worker.path for stage in stage_ids(p)}, runtime_files=tuple(sorted(runtime,key=lambda f:f.path)),
            case_ids=(CASE,), stage_inputs=inputs, runtime_contract_version=RUNTIME_CONTRACT_VERSION)
        b.validate_identity(p)
        validate_boundaries(b, p)
        bindings.append(b)
    return tuple(bindings)


def validate_boundaries(binding, p):
    binding.validate_identity(p)
    if binding.task_id not in d1.TASKS or binding.case_ids != (CASE,):
        raise ContractError('D1 evaluates one selected scene')
    for stage in ('development', 'build', 'judge_inspect', 'judge_render'):
        if stage in binding.stage_inputs and binding.stage_files(stage)['private']:
            raise ContractError(f'{stage} must not receive private references')
    for stage in ('build', 'judge_inspect', 'judge_render'):
        if stage in binding.stage_inputs:
            for f in binding.stage_files(stage)['runtime']:
                if '/tasks/d1_' in f.path or '/tasks/c1_scoring' in f.path:
                    raise ContractError('Private scorer source in native stage')


def static_mounts(binding, stage):
    """Explicit guest path -> bound identity; never a wildcard directory mount."""
    selected = binding.stage_files(stage)
    mounts = {}
    def put(path, f):
        if path in mounts and mounts[path] != f:
            raise ContractError('Conflicting stage mount destination')
        mounts[path] = f
    public_prefix = f'release/cases/{binding.task_id}/public/'
    private_prefix = f'release/cases/{binding.task_id}/private/'
    for f in selected['public']:
        rel = f.path.removeprefix(public_prefix)
        if rel == f.path: raise ContractError('Public mount outside task')
        put('/public/'+rel, f)
        if rel.startswith('interface/caesrbench/'):
            put('/stage/runtime/'+rel.removeprefix('interface/'), f)
        if binding.task_id == 'D1.5' and stage in ('judge_align', 'judge_score'):
            # Original qualification hashes these documents beside native_worker.
            # The curated public SDK renamed them; reuse their bound bytes.
            aliases = {'interface/BLEND_SUBMISSION.md': 'BLEND_SUBMISSION.md',
                       'interface/STATIC_TASK.md': 'NATIVE_SCENE_INTERFACE.md',
                       'interface/CAMERAS.md': 'CAMERA_INTERFACE.md'}
            if rel in aliases: put('/stage/runtime/caesrbench/domains/'+aliases[rel], f)
    for f in selected['private']:
        if not f.path.startswith(private_prefix):
            raise ContractError('Metadata/other-task private data cannot be mounted')
        rel = f.path.removeprefix(private_prefix)
        if binding.task_id == 'D1.1': rel = rel.removeprefix('reference/')
        put('/stage/private/'+rel, f)
    for f in selected['runtime']:
        if f.path in (WORKER, 'artifact/d1_stage.py'):
            put('/stage/runtime/'+Path(f.path).name, f)
        elif f.path.startswith('release/'+SOURCE_PREFIX):
            put('/stage/runtime/caesrbench/'+f.path.removeprefix('release/'+SOURCE_PREFIX), f)
        elif '/smplx/models/' in f.path:
            put('/stage/models/'+Path(f.path).name, f)
        elif f.path.endswith('/lpips/alex_v01.npz'):
            put('/stage/runtime/lpips_alex_v01.npz', f)
        elif '/smplx/' in f.path:
            put('/stage/model-licenses/'+f.path.split('/smplx/',1)[1], f)
        else:
            raise ContractError('Unknown D1 runtime mount')
    return mounts


def validate_submission(binding, artifact, *, evidence):
    validate_boundaries(binding, profile(binding.task_id))
    # The original validator is byte/profile/metadata validation; Blender stays isolated.
    return d1.validate_submission(binding.task_id, artifact, evidence=evidence)


def acceptance_limits(binding):
    p = profile(binding.task_id)
    validate_boundaries(binding, p)
    return {'max_bytes': p.data['limits']['submission_bytes'], 'max_entries': None}


def _terminal_invalid(binding, stage, handoff, receipt):
    if (binding.task_id not in ('D1.3', 'D1.5') or stage not in ('judge_align', 'judge_score')
            or 'd1-outcome.json' not in receipt['outputs']):
        return None
    marker = json.loads((handoff.directory/'outputs/d1-outcome.json').read_bytes())
    if marker != dict(task_id=binding.task_id, stage_id=stage, original_exit_code=3, status='invalid_submission'):
        raise ContractError('Invalid native outcome marker')
    if 'report.json' not in receipt['outputs']:
        raise ContractError('Native outcome lacks its original report')
    report = json.loads((handoff.directory/'outputs/report.json').read_bytes())
    if (report.get('task_id') != binding.task_id or report.get('status') != 'invalid_submission'
            or not isinstance(report.get('error'), str)):
        raise ContractError('Invalid original native failure report')
    return report


def verify_chain(binding, p, accepted, development, handoffs: Sequence[StageHandoff]):
    """Verify typed controller evidence and a unique, ordered stage prefix."""
    validate_boundaries(binding, p)
    if not isinstance(accepted, AcceptedArtifact) or not isinstance(development, ReleasedDevelopment):
        raise ContractError('Typed accepted artifact and development release required')
    a = accepted.verify()
    if (a['task_id'], a['profile_sha256'], a.get('binding_sha256')) != (binding.task_id,p.sha256,binding.sha256):
        raise ContractError('D1 acceptance identity mismatch')
    development.verify(binding, accepted)
    ordered = stage_ids(p)
    if len(handoffs) > len(ordered): raise ContractError('Duplicate/extra stage reports')
    receipts = []
    previous = None
    for index, handoff in enumerate(handoffs):
        if not isinstance(handoff, StageHandoff): raise ContractError('Typed stage handoff required')
        r = handoff.verify()
        if (r['task_id'],r['profile_sha256'],r['binding_sha256'],r['case_id'],r['stage_id'],
            r['accepted_receipt_sha256'],r['upstream_receipt_sha256']) != (
            binding.task_id,p.sha256,binding.sha256,CASE,ordered[index],accepted.receipt_sha256,previous):
            raise ContractError('D1 stage chain identity/order mismatch')
        expected = {f.path:f.sha256 for group in binding.stage_files(ordered[index]).values() for f in group}
        if r['static_inputs'] != expected: raise ContractError('Stage static identity mismatch')
        spec = next(s.data for s in p.stages if s.stage_id == ordered[index])
        if r['budget_scope'] != spec['budget_scope']:
            raise ContractError('Stage budget scope mismatch')
        if index == 0 and r['development_cleanup'] != development.cleanup:
            raise ContractError('Stage development release mismatch')
        if receipts and (receipts[-1]['status'] == 'candidate_failed' or
                _terminal_invalid(binding, ordered[index-1], handoffs[index-1], receipts[-1]) is not None):
            raise ContractError('Candidate failure cannot authorize later stages')
        from caesrbench.harbor.budgets import cumulative_activity_scope,CumulativeActivityBudget
        if cumulative_activity_scope(p,ordered[index]):
            from caesrbench.harbor.schema import digest
            limit=spec.get('shared_scope_limit_seconds',spec['active_seconds'])
            identity=digest(dict(binding_sha256=binding.sha256,profile_sha256=p.sha256,
                accepted_receipt_sha256=accepted.receipt_sha256,case_id=CASE,
                budget_scope=spec['budget_scope'],limit_seconds=limit))
            budget=(CumulativeActivityBudget.resume(identity,limit,receipts[-1])
                    if receipts and receipts[-1]['budget_scope']==spec['budget_scope']
                    else CumulativeActivityBudget(identity,limit))
            expected_budget=budget.record(stage_id=ordered[index],previous_receipt_sha256=previous,
                started=r['started_monotonic'],finished=r['finished_monotonic'])
            if (r.get('activity_budget')!=expected_budget
                    or r['deadline_monotonic']!=r['started_monotonic']+budget.remaining_seconds):
                raise ContractError('Cumulative judge activity ledger reset or changed')
        elif receipts and r['budget_scope'] == receipts[-1]['budget_scope'] and r['deadline_monotonic'] != receipts[-1]['deadline_monotonic']:
            raise ContractError('Judge deadline reset')
        receipts.append(r);previous = handoff.receipt_sha256
    return receipts


@dataclass(frozen=True)
class D1Plan:
    """Task call and verified data mounts; not a receipt or admission token."""
    invocation: StageInvocation
    dynamic_inputs: Mapping[str, Path]


def plan_stage(binding, p, accepted, development, handoffs, stage):
    receipts = verify_chain(binding, p, accepted, development, handoffs)
    stages = stage_ids(p)
    if len(receipts) == len(stages) or stages[len(receipts)] != stage:
        raise ContractError('Plan requires exactly the preceding stage chain')
    if receipts and (receipts[-1]['status'] != 'completed' or
            _terminal_invalid(binding, stages[len(receipts)-1], handoffs[-1], receipts[-1]) is not None):
        raise ContractError('Candidate failure ends the stage chain')
    outputs = {r['stage_id']: h.directory/'outputs' for r,h in zip(receipts,handoffs)}
    native = binding.task_id in ('D1.3','D1.5')
    if stage == 'build':
        dynamic = {'/stage/submission': accepted.directory/'artifact'}
    elif stage == 'judge_inspect' or (stage == 'judge_score' and not native):
        dynamic = {'/stage/capture': outputs['build']}
    elif stage == 'judge_align':
        dynamic = {'/stage/capture': outputs['judge_inspect']}
    elif stage == 'judge_render':
        dynamic = {'/stage/capture': outputs['build'], '/stage/query': outputs['judge_align']/'query'}
    else:
        dynamic = {'/stage/capture': outputs['judge_render'], '/stage/plan': outputs['judge_align']}
    # Required subpaths must be within the already hashed handoff, not arbitrary paths.
    for path in dynamic.values():
        if path.is_symlink() or not path.is_dir(): raise ContractError('Missing/linked stage input directory')
    return D1Plan(stage_invocation(binding, p, accepted.verify(), stage), dynamic)


def stage_invocation(binding, p, accepted_receipt, stage):
    """Pure command plan: no lifecycle objects, filesystem reads or allocation."""
    validate_boundaries(binding, p)
    if stage not in stage_ids(p):
        raise ContractError('Unknown D1 task stage')
    if (accepted_receipt.get('task_id'), accepted_receipt.get('profile_sha256'),
            accepted_receipt.get('binding_sha256')) != (binding.task_id, p.sha256, binding.sha256):
        raise ContractError('D1 acceptance identity mismatch')
    args = ['--task',binding.task_id,'--stage',stage]
    if binding.task_id == 'D1.4' and stage == 'judge_score':
        a = accepted_receipt
        body = next((r['sha256'] for r in a['files'] if r['path']=='bodies.json'),None)
        if body is None: raise ContractError('D1.4 accepted body identity missing')
        args += ['--accepted-body-sha256', body]
    python_only = binding.task_id == 'D1.5' and stage in ('judge_align','judge_score')
    if python_only:
        argv = ('python3','/stage/runtime/d1_entry.py',*args)
    else:
        threads = next(s.data['resources']['cpu_limit'] for s in p.stages if s.stage_id==stage)
        argv = ('/opt/blender/blender','--background','--factory-startup','--disable-autoexec',
                '-t',str(threads),'--python-exit-code','2','--python','/stage/runtime/d1_entry.py','--',*args)
    files = tuple(f for group in binding.stage_files(stage).values() for f in group)
    outputs = {'build': ('capture.json',), 'judge_inspect': ('receipt.json', 'geometry.npz'),
               'judge_align': ('alignment.json', 'query/job.json'),
               'judge_render': ('receipt.json',), 'judge_score': ('report.json',)}
    invocation = StageInvocation(stage, argv, files, outputs[stage], CASE)
    static_mounts(binding,stage)  # Reject mount conflicts before any backend construction.
    return invocation


async def execute_stage(*, binding, p, package_root, accepted, development, handoffs,
                        stage, destination, controls, factory, deadline=None, clock=time.monotonic):
    """One task stage delegated to shared orchestration; no private scheduler."""
    plan = plan_stage(binding,p,accepted,development,handoffs,stage)
    def guarded_factory():
        backend = factory(plan,static_mounts(binding,stage))
        class GuardedInputs:
            async def prepare(self): return await backend.prepare()
            async def execute(self, seconds):
                # Native render/score also consume non-adjacent ancestors; the
                # generic controller only knows the immediate predecessor.
                verify_chain(binding,p,accepted,development,handoffs)
                return await backend.execute(seconds)
            async def collect(self, destination): return await backend.collect(destination)
            async def close(self): return await backend.close()
        return GuardedInputs()
    return await run_stage(binding=binding,profile=p,package_root=package_root,accepted=accepted,
        development=development,upstream=handoffs[-1] if handoffs else None,stage_id=stage,case_id=CASE,
        destination=destination,controls=controls,factory=guarded_factory,
        deadline=deadline,clock=clock)


def decode_handoffs(binding, p, accepted, development, handoffs):
    """Read the hashed original judge report only after verifying the entire chain."""
    receipts = verify_chain(binding,p,accepted,development,handoffs)
    if not receipts:
        return gate_cases(task_id=binding.task_id,expected_case_ids=binding.case_ids,reports=[])
    last = receipts[-1]
    native_invalid = _terminal_invalid(binding,last['stage_id'],handoffs[-1],last)
    raw = {}
    if native_invalid is not None:
        status,score,raw = 'invalid_submission',None,native_invalid
    elif last['status'] == 'candidate_failed':
        status,score = 'invalid_submission',None
        raw = {'stage_execution':last['execution_evidence']}
    elif len(receipts) != len(stage_ids(p)):
        return gate_cases(task_id=binding.task_id,expected_case_ids=binding.case_ids,reports=[])
    else:
        if 'report.json' not in last['outputs']:
            raise ContractError('Trusted judge output lacks report.json')
        raw = json.loads((handoffs[-1].directory/'outputs/report.json').read_bytes())
        # D1.1's original report status is scored; keep that raw native identity.
        projected = dict(raw)
        if projected.get('status') == 'scored': projected['status'] = 'evaluated'
        if projected.get('status') == 'invalid_submission':
            status,score = 'invalid_submission',None
        else:
            result = d1.decode_score_report(binding.task_id,projected,cleanup_confirmed=True)
            status,score = result['status'],result['reward']
    evidence = [{'accepted_receipt_sha256':accepted.receipt_sha256,'binding_sha256':binding.sha256,
                 'stage_receipt_sha256':[h.receipt_sha256 for h in handoffs],
                 'source_qualification_scope':QUALIFICATION_SCOPES.get(binding.task_id),
                 'qualification_inherited':False}]
    case = CaseReport.from_dict(dict(task_id=binding.task_id,case_id=CASE,status=status,
        cleanup_confirmed=True,scores={METRIC:{'value':score,'unit':'points [0,100]'}},raw_report=raw,evidence=evidence))
    return single_case_result(task_id=binding.task_id,case_id=CASE,reports=[case],metric=METRIC)


def prepare_public(*args, **kwargs):
    raise ContractError('C1 shared versioned operational generator/public-binding provider is required')
