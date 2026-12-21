"""D6 task-side artifact plans; shared controllers own admission and execution.

The reviewed release remains immutable. Runtime declarations below identify known
files, not a qualified binary dependency closure. No scheduling occurs here.
Namespace: selected static inputs at /package/<identity.path>, original public
alias at /public, accepted artifact at the task's original path, execution outputs
at /upstream, fresh work at /work/output. See stage_namespace for required aliases.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import shutil
from pathlib import Path
from typing import Mapping, Sequence

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation
from caesrbench.harbor.artifact_data import ConfigFile, DataInput, ReceiptValue, StageDataPlan
from caesrbench.harbor import c2_public
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, EvaluationResult, gate_cases
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, canonical_bytes, relative_path
from . import d6

JUDGE_PATH = 'src/caesrbench/harbor/tasks/d6_judge.py'
EXECUTE_PATH = 'src/caesrbench/harbor/tasks/d6_execute.py'
TASK_CODE = (EXECUTE_PATH, JUDGE_PATH, 'src/caesrbench/harbor/tasks/d6_artifact.py', 'src/caesrbench/harbor/tasks/d6.py')
EXECUTION = {
    'D6.1': 'tasks/D6.1/stage_code/stage_rollout.py',
    'D6.2': 'tasks/D6.2/public/run_material.py',
    'D6.3': 'tasks/D6.3/public/predict.py',
    'D6.4': 'src/caesrbench/tasks/c2_common/submission.py',  # validates candidate argv
    'D6.5': 'tasks/D6.5/release-r2/public/caesrbench/tasks/d6_5_permanent/runner.py',
}


def case_paths(task, case):
    """Frozen release layout, checked against the inventory and native metadata."""
    relative_path(case)
    if '/' in case:
        raise ContractError('Case identity must be a single component')
    base = f'tasks/{task}'
    return {
        'D6.1': (f'{base}/package/private/cases/{case}/controls.json', f'{base}/package/private/cases/{case}/truth.npz'),
        'D6.2': (f'{base}/private/{case}_controls.json', f'{base}/private/{case}_reference.npz'),
        'D6.3': (f'{base}/private_final/{case}.json', f'{base}/private_results/{case}/reference.json'),
        'D6.4': (f'{base}/private/controls/{case}.json', f'{base}/private/results/{case}.npz'),
        'D6.5': (f'{base}/release-r2/public/cases/{case}/inputs.json', f'{base}/release-r2/private/{case}.npz'),
    }[task]


def packaged(path):
    return f'{d6.RELEASE_PREFIX}/{path}'


def guest(path):
    return '/package/' + path


@dataclass(frozen=True)
class D6Namespace:
    """Task-owned mount requirements for the future shared factory, not mounts.

    Every alias is read-only; the factory must materialize only invocation.inputs,
    not recursively mount an installation directory. Runtime binary selection and
    environment qualification remain shared responsibilities.
    """
    working_directory: str
    public_source: str
    public_target: str
    accepted_target: str | None
    upstream_target: str | None
    extra_aliases: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class D6CaseHandoffs:
    execution: StageHandoff
    judge: StageHandoff


class D6ArtifactAdapter(d6.D6Preparation):
    """Typed task-side integration, separate from the historical preview adapter.

    Optional runtime identities must come from a reviewed installation manifest.
    Supplying them does not remove catalog blockers or authorize native dispatch.
    The public bridge consumes the shared artifact plan/report/lifecycle contracts.
    """
    def __init__(self, installation_root: Path, inventory, *, task_code: tuple[FileIdentity, ...],
                 runtime_files=None, profiles=None):
        self.root = Path(installation_root).resolve()
        self.inventory = inventory
        self.profiles = load_profiles(revision='round2') if profiles is None else profiles
        if (inventory['release_sha256'], inventory['selector_sha256']) != (d6.RELEASE_SHA256, d6.SELECTOR_SHA256):
            raise ContractError('Unexpected selected D6 release/selector')
        if {f.path for f in task_code} != set(TASK_CODE):
            raise ContractError('Complete D6 task code identities are required')
        judge_worker = next(f for f in task_code if f.path == JUDGE_PATH)
        self._bindings = {}
        self._public_prefixes = {t: packaged(d.public_root) for t, d in d6.DEFINITIONS.items()}
        self._public_packages = {}
        for task in d6.TASK_IDS:
            row, profile = inventory['tasks'][task], self.profiles[task]
            d6.validate_corpus(task, row['corpus'])
            cases = tuple(row['corpus']['cases'])
            public, private, runtime = [], [], list(task_code)
            binary_runtime = []
            for path, value in row['files'].items():
                identity = FileIdentity(packaged(path), value['sha256'])
                is_public = path.startswith(d6.DEFINITIONS[task].public_root + '/')
                if (value['visibility'] == 'public') != is_public:
                    raise ContractError('Public inventory escapes selected public root')
                if is_public:
                    public.append(identity)
                elif path.startswith(('src/', 'scripts/', 'assets/runtimes/', f'tasks/{task}/stage_code/', f'tasks/{task}/extra/')):
                    runtime.append(identity)
                    if path.startswith('assets/runtimes/'):
                        binary_runtime.append(identity.path)
                else:
                    private.append(identity)
            extra = tuple((runtime_files or {}).get(task, ()))
            runtime.extend(extra)
            binary_runtime.extend(f.path for f in extra)
            identities = {f.path: f for f in (*public, *private, *runtime)}
            entrypoints = {name: packaged(path) for name, path in row['entrypoints'].items()}
            entrypoints.update(execution=packaged(EXECUTION[task]), judge=judge_worker.path)
            controls, truths = zip(*(case_paths(task, case) for case in cases))
            required = [*controls, *truths, EXECUTION[task], d6.DEFINITIONS[task].scorer]
            if task == 'D6.1': required.append('tasks/D6.1/task_config.json')
            if task == 'D6.2': required.append('tasks/D6.2/private/evaluation_cases.json')
            if task == 'D6.4': required.append('tasks/D6.4/mechanics.npz')
            if any(packaged(path) not in identities for path in required):
                raise ContractError(f'{task}: missing native execution/scoring input identity')
            public_paths = [f.path for f in public]
            runtime_paths = [f.path for f in runtime]
            execution_runtime = list(binary_runtime)
            if task == 'D6.1':
                config_path = packaged('tasks/D6.1/task_config.json')
                identities[config_path].verify(self.root)
                config = json.loads((self.root/config_path).read_text())
                for member in config['simulation_files']:
                    relative_path(member)
                    path = packaged('tasks/D6.1/stage_code/'+member)
                    if path not in identities:
                        raise ContractError('D6.1 simulation file is not bound')
                    execution_runtime.append(path)
            elif task == 'D6.4':
                execution_runtime += [f.path for f in runtime if f.path.startswith(packaged('tasks/D6.4/extra/'))]
                execution_runtime.extend((entrypoints['execution'], EXECUTE_PATH))
            allowlists = {s.stage_id: () for s in profile.stages}
            allowlists['development'] = tuple(public_paths + binary_runtime)
            allowlists['execution'] = tuple(dict.fromkeys(public_paths + execution_runtime + [packaged(p) for p in controls]))
            allowlists['judge'] = tuple(dict.fromkeys(public_paths + runtime_paths + [packaged(p) for p in required]
                + [entrypoints['corpus']]))
            binding = TaskBinding(task, profile.sha256, inventory['source_commit'],
                FileIdentity(d6.SELECTOR_PATH, d6.SELECTOR_SHA256),
                FileIdentity(packaged('release.json'), d6.RELEASE_SHA256),
                tuple(public), tuple(private), entrypoints,
                runtime_files=tuple(runtime), case_ids=cases, stage_inputs=allowlists,
                runtime_contract_version=RUNTIME_CONTRACT_VERSION)
            binding.validate_identity(profile)
            # Use the central portable codec, including its complete runtime hash.
            if TaskBinding.from_dict(binding.to_dict()).sha256 != binding.sha256:
                raise ContractError('Binding failed portable round trip')
            self._bindings[task] = binding

    def prepare_public_package(self, binding, destination, *, source_identity=c2_public.SELECTED_C2_IDENTITY):
        """Generate a canonical public package through the shared pinned generator."""
        self._check_binding(binding)
        return c2_public.prepare_public(self.root/d6.RELEASE_PREFIX, destination,
            self.profiles[binding.task_id], source_identity=source_identity)

    def prepare_public(self, binding, destination):
        return self.prepare_public_package(binding, destination).public_files()

    def bind_public(self, binding, package, *, target_prefix):
        """Consume a canonical shared package and install its public-only payload.

        The caller keeps its private publication receipt. Session deadlines must
        be published only into a separate full-package copy using shared APIs.
        """
        self._check_binding(binding)
        relative_path(target_prefix)
        profile = self.profiles[binding.task_id]
        updated = c2_public.replace_public_binding(binding, profile, package,
            source_public_prefix=self._public_prefixes[binding.task_id], target_public_prefix=target_prefix)
        if target_prefix == d6.RELEASE_PREFIX or target_prefix.startswith(d6.RELEASE_PREFIX+'/'):
            raise ContractError('Public installation cannot modify the frozen release')
        destination = self.root/target_prefix
        if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
            raise ContractError('Public installation destination must be new with trusted ancestors')
        # Do not write inside a frozen source or any other bound role's tree.
        occupied = [f.path for b in self._bindings.values() for f in
                    (*b.public_files, *b.private_files, *b.runtime_files, b.selector, b.release_manifest)]
        if any(p == target_prefix or p.startswith(target_prefix+'/') or target_prefix.startswith(p+'/') for p in occupied):
            raise ContractError('Public installation overlaps existing binding files')
        try:
            shutil.copytree(package.public, destination)
            c2_public.verify_public(package, profile)
            for file in updated.public_files: file.verify(self.root)
        except BaseException:
            if destination.exists(): shutil.rmtree(destination)
            raise
        self._bindings[binding.task_id] = updated
        self._public_prefixes[binding.task_id] = target_prefix
        self._public_packages[binding.task_id] = package
        return updated

    def _bound_path(self, binding, source_path):
        old = packaged(d6.DEFINITIONS[binding.task_id].public_root)+'/'
        path = packaged(source_path)
        return self._public_prefixes[binding.task_id]+'/'+path.removeprefix(old) if path.startswith(old) else path

    def _guest_path(self, binding, path):
        prefix = self._public_prefixes[binding.task_id]+'/'
        return '/public/'+path.removeprefix(prefix) if path.startswith(prefix) else guest(path)

    def _data_invocation(self, binding, invocation):
        inputs = [DataInput(f'static_{i}', 'static', file.path, self._guest_path(binding, file.path))
                  for i, file in enumerate(invocation.inputs)]
        if invocation.stage_id == 'execution':
            inputs.append(DataInput('submission', 'accepted', '', self.stage_namespace(binding, 'execution').accepted_target))
            return replace(invocation, data_plan=StageDataPlan(tuple(inputs), output_root='/work/output'), failure_outputs=())
        inputs.append(DataInput('capture', 'stage', '', '/upstream', 'execution',
                                allow_missing_on_candidate_failure=True))
        config = ConfigFile('/stage/d6-judge.json', dict(task_id=binding.task_id, case_id=invocation.case_key,
            binding_sha256=binding.sha256,
            accepted_inventory_sha256=ReceiptValue('accepted', ('inventory_sha256',)),
            execution_status=ReceiptValue('stage', ('status',), 'execution')))
        argv = tuple(value for value in invocation.argv if value != '--score-collected-output')
        argv += ('--execution-context', config.guest_path)
        return replace(invocation, argv=argv,
            data_plan=StageDataPlan(tuple(inputs), (config,), output_root='/work/output'))

    def post_submit_stages(self, binding, accepted_receipt):
        """Pure complete plan; no allocation, development or future handoff needed.

        The judge receives execution status through an authenticated receipt
        template. Candidate failure may legitimately omit all capture files.
        """
        self._check_binding(binding)
        self._corpus(binding)
        profile = self.profiles[binding.task_id]
        binding.validate_identity(profile)
        if not isinstance(accepted_receipt, Mapping) or any(accepted_receipt.get(k) != v for k, v in {
                'task_id': binding.task_id, 'profile_sha256': binding.profile_sha256,
                'binding_sha256': binding.sha256, 'writer_cleanup_confirmed': True}.items()):
            raise ContractError('Acceptance identity mismatch in D6 plan')
        # Controller-only stages use ControlLimits. Activity resources cannot be
        # invented or made known by acknowledging an unresolved catalog message.
        for stage in profile.stages:
            if stage.data['kind'] in ('development', 'simulator', 'judge'):
                stage.resource_request()
                if stage.data['active_seconds'] is None:
                    raise ContractError('D6 activity budget is unknown')
        invocations = tuple(self._data_invocation(binding, self._invocation(binding, stage_id=stage, case_id=case,
            score_collected=True, verify_inputs=False))
            for case in binding.case_ids for stage in ('execution', 'judge'))
        for file in {f.path: f for plan in invocations for f in plan.inputs}.values():
            file.verify(self.root)
        return invocations

    def decode_result(self, binding, reports, lifecycle_receipt):
        """Consume shared reader snapshots, including after capture pruning.

        This is a trusted-process interface, not authentication of arbitrary user
        dictionaries. The shared reader verifies bytes and chain provenance.
        """
        self._check_binding(binding)
        self._corpus(binding)
        life = lifecycle_receipt
        if not isinstance(life, Mapping) or any(life.get(k) != v for k, v in {
                'schema_version': 'harbor-artifact-lifecycle-v1', 'task_id': binding.task_id,
                'profile_sha256': binding.profile_sha256, 'binding_sha256': binding.sha256,
                'cleanup_confirmed': True}.items()):
            raise ContractError('D6 lifecycle identity or cleanup mismatch')
        if life.get('development_cleanup', {}).get('cleanup_confirmed') is not True:
            raise ContractError('D6 development resource release is unconfirmed')
        accepted_sha = life.get('accepted_receipt_sha256')
        FileIdentity('acceptance.json', accepted_sha)
        selected = life.get('selected_case_ids')
        if (not isinstance(selected, list) or not selected or len(set(selected)) != len(selected)
                or not set(selected) <= set(binding.case_ids) or not isinstance(reports, Mapping)
                or set(reports) != set(selected) or set(life.get('cases', {})) != set(selected)):
            raise ContractError('D6 selected case/report coverage mismatch')
        decoded = {}
        for case in selected:
            facts = life['cases'][case]
            stages = facts.get('stages', {})
            if facts.get('cleanup_confirmed') is not True or set(stages) != {'execution', 'judge'}:
                raise ContractError('D6 case stages or cleanup mismatch')
            previous = None
            for stage in ('execution', 'judge'):
                receipt = stages[stage]
                expected = dict(task_id=binding.task_id, profile_sha256=binding.profile_sha256,
                    binding_sha256=binding.sha256, accepted_receipt_sha256=accepted_sha,
                    case_id=case, stage_id=stage, upstream_receipt_sha256=previous, cleanup_confirmed=True)
                if any(receipt.get(k) != v for k, v in expected.items()):
                    raise ContractError('D6 stage lifecycle identity mismatch')
                if receipt.get('status') not in (('completed', 'candidate_failed') if stage == 'execution' else ('completed',)):
                    raise ContractError('D6 unsuccessful lifecycle cannot supply scores')
                static = {f.path: f.sha256 for group in binding.stage_files(stage).values() for f in group}
                if receipt.get('static_inputs') != static:
                    raise ContractError('D6 stage input identity mismatch')
                previous = hashlib.sha256(canonical_bytes(receipt)+b'\n').hexdigest()
            if set(reports[case]) != {'judge'} or set(reports[case]['judge']) != {'native.json'}:
                raise ContractError('D6 requires exactly the trusted native judge report')
            if 'native.json' not in stages['judge'].get('outputs', {}):
                raise ContractError('D6 native report is not in the judge receipt')
            row = reports[case]['judge']['native.json']
            decoded[case] = self._decode_row(binding, case, row, stages['execution']['status'],
                evidence=[dict(accepted_receipt_sha256=accepted_sha,
                    execution_receipt_sha256=stages['judge']['upstream_receipt_sha256'],
                    judge_receipt_sha256=previous)])
        return decoded

    @staticmethod
    def _decode_row(binding, case, row, execution_status, *, evidence):
        from caesrbench.tasks.c2_common.reporting import INFRA, TAILS
        if (not isinstance(row, Mapping) or row.get('task_id') != binding.task_id
                or row.get('case', row.get('case_id')) != case or row.get('case_id', case) != case):
            raise ContractError('Native report task/case identity mismatch')
        infra = any(row.get(k) in INFRA for k in ('failure_category', 'error_category', 'status'))
        if not infra and row.get('metric_version') != 'c2-observable-v1:'+binding.task_id:
            raise ContractError('Native metric identity mismatch')
        if row.get('status') not in (None, 'evaluated', 'completed', 'complete', 'failed', *INFRA):
            raise ContractError('Unrecognized or unfinished native scorer status')
        category = row.get('failure_category', row.get('error_category'))
        failed = (execution_status == 'candidate_failed' or row.get('valid') is False
                  or category in ('candidate', 'candidate_error', 'invalid_output'))
        scores = {} if infra else {f'tail_{tail}': dict(value=0.0 if failed else row.get(f'score_tail_{tail}'),
                                                     unit='percent') for tail in TAILS}
        for value in scores.values():
            score = value['value']
            if type(score) not in (int, float) or not 0 <= score <= 100:
                raise ContractError('Missing or invalid native percentage tail')
        return CaseReport.from_dict(dict(task_id=binding.task_id, case_id=case,
            status='infrastructure_error' if infra else 'task_failed' if failed else 'evaluated',
            cleanup_confirmed=True, scores=scores, raw_report=dict(row),
            evidence=[*evidence, dict(execution_status=execution_status,
                scoring_rule='original execution failure zero; otherwise original native tails')]))

    def aggregate_reports(self, binding, reports: Mapping[str, CaseReport]) -> EvaluationResult:
        """Explicit original task aggregation of decoded cases, never qualification."""
        from caesrbench.tasks.c2_common.reporting import aggregate, TAILS
        self._check_binding(binding)
        corpus = self._corpus(binding)
        for case, report in reports.items():
            if report.data['case_id'] != case or report.data['task_id'] != binding.task_id:
                raise ContractError('D6 aggregate report identity mismatch')
        result = gate_cases(task_id=binding.task_id, expected_case_ids=binding.case_ids, reports=reports.values()).data
        if result['score_eligible']:
            rows = [dict(report.data['raw_report'], **({'valid': False} if report.data['status'] == 'task_failed' else {}))
                    for report in reports.values()]
            native = aggregate(rows, corpus)
            result['native_aggregation'] = native
            result['scores'] = {f'scores.tail_{tail}.avg': dict(value=native['scores'][f'tail_{tail}']['avg'], unit='percent')
                                for tail in TAILS}
            result['aggregation'] = dict(operation='original_c2_core12', primary_metric=native['primary_metric'])
        return EvaluationResult(canonical_bytes(result).decode())

    def _corpus(self, binding):
        binding.selector.verify(self.root)
        binding.release_manifest.verify(self.root)
        corpus = self._verified_json(binding, 'corpus')
        d6.validate_corpus(binding.task_id, corpus)
        if tuple(corpus['cases']) != binding.case_ids or corpus != self.inventory['tasks'][binding.task_id]['corpus']:
            raise ContractError('Bound corpus changed')
        return corpus

    def _context(self, binding, accepted, development):
        self._check_binding(binding)
        profile = self.profiles[binding.task_id]
        binding.validate_identity(profile)
        binding.selector.verify(self.root)
        binding.release_manifest.verify(self.root)
        receipt = accepted.verify()
        if (receipt['task_id'], receipt['profile_sha256'], receipt.get('binding_sha256')) != (
                binding.task_id, profile.sha256, binding.sha256):
            raise ContractError('Acceptance identity mismatch')
        development.verify(binding, accepted)
        corpus = self._verified_json(binding, 'corpus')
        d6.validate_corpus(binding.task_id, corpus)
        if tuple(corpus['cases']) != binding.case_ids or corpus != self.inventory['tasks'][binding.task_id]['corpus']:
            raise ContractError('Bound corpus changed')
        return corpus

    def _stage_receipt(self, binding, accepted, handoff, stage_id, case=None, upstream=None):
        receipt = handoff.verify()
        if (receipt['task_id'], receipt['profile_sha256'], receipt['binding_sha256'],
                receipt['accepted_receipt_sha256'], receipt['stage_id']) != (
                binding.task_id, binding.profile_sha256, binding.sha256, accepted.receipt_sha256, stage_id):
            raise ContractError('Stage task/profile/binding/acceptance identity mismatch')
        if receipt['case_id'] not in binding.case_ids or (case is not None and receipt['case_id'] != case):
            raise ContractError('Stage case identity mismatch')
        if receipt['upstream_receipt_sha256'] != (upstream.receipt_sha256 if upstream else None):
            raise ContractError('Stage predecessor identity mismatch')
        identities = {f.path: f.sha256 for group in binding.stage_files(stage_id).values() for f in group}
        if receipt['static_inputs'] != identities:
            raise ContractError('Stage static input identity mismatch')
        return receipt

    def stage_namespace(self, binding: TaskBinding, stage_id: str) -> D6Namespace:
        self._check_binding(binding)
        if stage_id not in ('execution', 'judge'):
            raise ContractError('Unknown D6 activity stage')
        task = binding.task_id
        return D6Namespace('/work', self._public_prefixes[task], '/public',
            ('/tmp/submission' if task == 'D6.3' else '/work/submission') if stage_id == 'execution' else None,
            '/upstream' if stage_id == 'judge' else None,
            ((packaged('tasks/D6.4/extra'), '/opt/share'),) if task == 'D6.4' else ())

    def stage_invocation(self, binding: TaskBinding, *, stage_id: str, case_id: str,
                         accepted: AcceptedArtifact, development: ReleasedDevelopment,
                         upstream: StageHandoff | None = None) -> StageInvocation:
        """Plan only: even a complete plan cannot bypass shared runtime admission."""
        self._context(binding, accepted, development)
        execution_status = None
        if stage_id == 'judge':
            if upstream is None:
                raise ContractError('Judge requires execution handoff')
            execution_status = self._stage_receipt(binding, accepted, upstream, 'execution', case_id)['status']
        elif upstream is not None:
            raise ContractError('Execution must start from accepted artifact, not a predecessor')
        return self._invocation(binding, stage_id=stage_id, case_id=case_id,
                                accepted=accepted, execution_status=execution_status)

    def _invocation(self, binding, *, stage_id, case_id, accepted=None,
                    execution_status=None, score_collected=False, verify_inputs=True):
        if case_id not in binding.case_ids or stage_id not in ('execution', 'judge'):
            raise ContractError('Unknown D6 case or activity stage')
        task = binding.task_id
        control, _ = case_paths(task, case_id)
        namespace = self.stage_namespace(binding, stage_id)
        public = namespace.public_target
        entry = self._guest_path(binding, binding.entrypoints[stage_id])
        control_guest = self._guest_path(binding, self._bound_path(binding, control))
        # Select this case's private controls/truth; never mount other cases or
        # private reference implementations into the candidate execution role.
        selected_private = {self._bound_path(binding, p) for p in case_paths(task, case_id)}
        if stage_id == 'execution': selected_private = {self._bound_path(binding, control)}
        if stage_id == 'judge':
            selected_private |= {binding.entrypoints['corpus'], packaged('tasks/D6.4/mechanics.npz')}
        groups = binding.stage_files(stage_id)
        inputs = tuple(f for role, files in groups.items() for f in files
                       if role != 'private' or f.path in selected_private)
        if verify_inputs:
            for f in inputs: f.verify(self.root)
        if stage_id == 'judge':
            mode = ('--score-collected-output',) if score_collected else ('--execution-status', execution_status)
            argv = ('python3', entry, '--task', task, '--case', case_id,
                    '--source-root', guest(d6.RELEASE_PREFIX), '--public-root', public, '--upstream', '/upstream',
                    *mode, '--output', '/work/output/native.json')
            return StageInvocation(stage_id, argv, inputs, ('native.json',), case_id)
        if task == 'D6.1':
            config_path = packaged('tasks/D6.1/task_config.json')
            identity = next(f for f in binding.private_files if f.path == config_path)
            identity.verify(self.root)
            config = json.loads((self.root/config_path).read_text())
            if config['input_files'] != ['controls.json'] or config['capture_files'] != ['response.zip', 'execution_summary.json']:
                raise ContractError('D6.1 native capture contract changed')
            seconds = next(s.data['active_seconds'] for s in self.profiles[task].stages if s.stage_id == 'execution')
            if seconds is None or seconds <= 32:
                raise ContractError('D6.1 execution needs a finite capture reservation')
            argv = ('python3', entry, '--public', public, '--submission', '/work/submission',
                    '--episode', str(Path(control_guest).parent), '--output', '/work/output', '--seconds', str(seconds - 2))
            outputs = ('response.zip', 'execution_summary.json')
        elif task == 'D6.2':
            path = packaged('tasks/D6.2/private/evaluation_cases.json')
            next(f for f in binding.private_files if f.path == path).verify(self.root)
            meta = json.loads((self.root/path).read_text())[case_id]
            if (meta['controls'], meta['truth']) != (f'{case_id}_controls.json', f'{case_id}_reference.npz'):
                raise ContractError('D6.2 native case layout changed')
            argv = ('python3', entry, '--material', '/work/submission/material.py', '--controls', control_guest,
                    '--protocol', public+'/protocol.json', '--output', '/work/output/prediction')
            outputs = ('prediction/prediction.npz', 'prediction/report.json')
        elif task == 'D6.3':
            argv = ('python3', entry, '--process', namespace.accepted_target+'/process.py', '--case', control_guest,
                    '--output', '/work/output/prediction.json')
            outputs = ('prediction.json',)
        elif task == 'D6.4' and accepted is None:
            # Shared projection authenticates the immutable accepted payload.
            # The task worker reads it inside the admitted execution stage.
            argv = ('python3', guest(EXECUTE_PATH), '--validator', entry,
                    '--public', public, '--submission', namespace.accepted_target,
                    '--controls', control_guest, '--output', '/work/output/prediction.npz')
            outputs = ('prediction.npz',)
        elif task == 'D6.4':
            validation = self.validate_submission(binding, accepted.directory/'artifact')
            if not validation.valid:
                raise ContractError('Accepted D6.4 command failed native validation')
            command = json.loads((accepted.directory/'artifact/submission.json').read_text())['command']
            argv = (*command, '--controls', control_guest, '--output', '/work/output/prediction.npz')
            outputs = ('prediction.npz',)
        else:
            argv = ('/usr/bin/env', 'PYTHONPATH='+public, 'python3', '-m', 'caesrbench.tasks.d6_5_permanent.runner',
                    '--inputs', control_guest, '--material', '/work/submission/material.py', '--out', '/work/output/result')
            outputs = ('result/trajectory.npz',)
        return StageInvocation(stage_id, tuple(argv), inputs, outputs, case_id)

    def consume_handoffs(self, binding: TaskBinding, *, accepted: AcceptedArtifact,
                         development: ReleasedDevelopment, cases: Sequence[D6CaseHandoffs]) -> EvaluationResult:
        """Read only hashed judge outputs, never caller-provided score dictionaries."""
        from caesrbench.tasks.c2_common.reporting import aggregate, INFRA, TAILS
        corpus = self._context(binding, accepted, development)
        reports, rows = [], []
        for pair in cases:
            execution = self._stage_receipt(binding, accepted, pair.execution, 'execution')
            judge = self._stage_receipt(binding, accepted, pair.judge, 'judge', execution['case_id'], pair.execution)
            if judge['status'] != 'completed' or 'native.json' not in judge['outputs']:
                raise ContractError('Trusted judge did not produce a complete native report')
            row = json.loads((pair.judge.directory/'outputs/native.json').read_text())
            case = execution['case_id']
            if row.get('task_id') != binding.task_id or row.get('case', row.get('case_id')) != case:
                raise ContractError('Native report task/case identity mismatch')
            if 'case_id' in row and row['case_id'] != case:
                raise ContractError('Conflicting native case identities')
            infra = any(row.get(k) in INFRA for k in ('failure_category', 'error_category', 'status'))
            if not infra and row.get('metric_version') != 'c2-observable-v1:'+binding.task_id:
                raise ContractError('Native metric identity mismatch')
            if row.get('status') not in (None, 'evaluated', 'completed', 'complete', 'failed', *INFRA):
                raise ContractError('Unrecognized or unfinished native scorer status')
            category = row.get('failure_category', row.get('error_category'))
            failed = row.get('valid') is False or category in ('candidate', 'candidate_error', 'invalid_output')
            if execution['status'] == 'candidate_failed' and not (failed or infra):
                raise ContractError('Candidate execution failure cannot become successful scoring')
            scores = {} if infra else {f'tail_{tail}': {'value': 0.0 if failed else row.get(f'score_tail_{tail}'),
                                                      'unit': 'percent'} for tail in TAILS}
            reports.append(CaseReport.from_dict(dict(task_id=binding.task_id, case_id=case,
                status='infrastructure_error' if infra else 'task_failed' if failed else 'evaluated',
                cleanup_confirmed=True, scores=scores, raw_report=row,
                evidence=[{'execution_receipt_sha256': pair.execution.receipt_sha256,
                           'judge_receipt_sha256': pair.judge.receipt_sha256}])))
            rows.append(row)
        result = gate_cases(task_id=binding.task_id, expected_case_ids=binding.case_ids, reports=reports).data
        if not result['coverage']['duplicates']:
            native = aggregate(rows, corpus)
            result['native_aggregation'] = native
            if result['score_eligible']:
                result['scores'] = {f'scores.tail_{tail}.avg': {'value': native['scores'][f'tail_{tail}']['avg'],
                                    'unit': 'percent'} for tail in TAILS}
                result['aggregation'] = {'operation': 'original_c2_core12', 'primary_metric': native['primary_metric']}
        return EvaluationResult(canonical_bytes(result).decode())
