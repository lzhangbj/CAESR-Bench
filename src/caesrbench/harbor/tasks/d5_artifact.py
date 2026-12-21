"""D5 artifact integration: explicit v0.2 identities and typed trusted handoffs.

Plans use task-local mount names /package, /submission, /upstream and /output.
They are not a backend registration or permission to mount a whole source tree.
Only stage_inputs may be staged; D5.4 additionally requires role isolation.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff, StageExecution
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, relative_path
from .d5 import D5Preparation, TASKS, sha256, d54_isolation_requirements, d54_execution_disposition
from .d5_stage import valid_d52_stats

WORKER = 'src/caesrbench/harbor/tasks/d5_stage.py'
GATE_CASE = 'D2_box_diagonal'
ACTIVE = {'build', 'capture', 'simulator', 'replay', 'policy', 'judge'}


def _unique(files):
    result = {}
    for f in files:
        if f.path in result and result[f.path] != f:
            raise ContractError('Conflicting file identity: ' + f.path)
        result[f.path] = f
    return tuple(result[p] for p in sorted(result))


def expand_runtime(root, row):
    """Expand pinned manifests, not a filesystem scan or a new runtime audit."""
    result = []
    for item in row['private_files']:
        if not item['path'].startswith('assets/runtimes/'):
            continue
        identity = FileIdentity(item['path'], item['sha256'])
        identity.verify(root)
        manifest = json.loads((root/identity.path).read_text())
        if identity.path.endswith('D5.3-bundle_manifest.json'):
            prefix = 'assets/runtimes/D5.3/'
            files = {k[len('runtime/'):]: v for k, v in manifest.items() if k.startswith('runtime/')}
        else:
            prefix = str(Path(identity.path).parent) + '/'
            files = manifest['files']
        if not files:
            raise ContractError('Empty runtime manifest')
        result.append(identity)
        for name, value in files.items():
            # The selected D5 runtimes contain regular files. Do not flatten a
            # future symlink declaration into a trusted regular-file identity.
            if not isinstance(value, str):
                raise ContractError('Runtime link needs an explicit shared installation contract')
            result.append(FileIdentity(prefix + relative_path(name), value))
    if not result:
        raise ContractError('D5 runtime manifest missing')
    return _unique(result)


class D5Artifact(D5Preparation):
    """Task-side adapter. Real profiles retain all shared admission blockers.

    `profiles` is injectable for explicitly synthetic model-free fixtures only;
    normal use selects the explicit November 9 budget revision.
    """

    def __init__(self, root, manifest, *, profiles=None):
        original = deepcopy(manifest)
        from ..d5_time_policy import profiles as current_profiles
        selected = profiles if profiles is not None else current_profiles()
        # Preserve the reviewed source manifest, explicitly rebind target profiles.
        legacy = load_profiles()
        for task in TASKS:
            if original['tasks'][task]['profile_sha256'] != legacy[task].sha256:
                raise ContractError('Unexpected source audit profile; review before rebinding')
            original['tasks'][task]['profile_sha256'] = selected[task].sha256
        # D5Preparation validates real target quotas. Fixtures use real quota
        # declarations too, but a separately named profile and tiny runtime.
        super().__init__(root, original, profiles=selected)
        self._references = {}
        for task, old in list(self._bindings.items()):
            row = self.manifest['tasks'][task]
            _, corpus = self._contract(old)
            refs = self._json(old, row['task_root'] + '/references.json')
            if set(refs) != set(corpus['cases']):
                raise ContractError('Reference inventory differs from corpus')
            runtime = expand_runtime(self.root, row)
            worker = FileIdentity(WORKER, sha256(Path(__file__).with_name('d5_stage.py')))
            private = _unique([f for f in old.private_files if not f.path.startswith('assets/runtimes/')] + [worker])
            public_paths = {f.path for f in old.public_files}
            runtime_paths = {f.path for f in runtime}
            all_private = {f.path for f in private}
            learner_runtime = {p for p in runtime_paths if not p.startswith('assets/runtimes/D5.4-host/')}
            public = row['public_root']
            task_root = row['task_root']
            entries = {'judge': WORKER, 'execution': WORKER}
            execution_inputs = set()
            if task == 'D5.1':
                entries['execution'] = task_root + '/stage_code/rollout.py'
                execution_inputs.update(task_root + '/stage_code/' + p for p in ('rollout.py', 'protocol.py', 'state.py'))
                for ref in refs.values():
                    execution_inputs.update(ref['directory'] + '/' + p for p in ('initial_state.json', 'control.json', 'output_times_s.json'))
            elif task == 'D5.2':
                entries.update(gate_compile=public+'/sdk/compile_plugin.py', gate_rollout=public+'/sdk/simulate.py', execution=public+'/sdk/simulate.py')
                execution_inputs.update(ref['control'] for ref in refs.values())
            elif task == 'D5.3':
                for ref in refs.values():
                    execution_inputs.update(ref['directory'] + '/' + p for p in ('initial_state.npz', 'controls.json'))
                execution_inputs.update((WORKER, 'src/caesrbench/tasks/c2_common/submission.py'))
            elif task == 'D5.4':
                entries['execution'] = task_root + '/private/evaluation_bundle/public/runner.py'
                execution_inputs.update(p for p in all_private if p.startswith(task_root+'/private/evaluation_bundle/public/'))
                # Controller/support-only inputs, NEVER learner directory mounts.
                execution_inputs.update(p for p in all_private if p.startswith('assets/scoring/D5.4-model/'))
                execution_inputs.update(p for p in all_private if p.startswith('src/caesrbench/tasks/d5_4_towing/'))
            else:
                entries['compile'] = WORKER
                entries['execution'] = public + '/sdk/component_run.py'
                execution_inputs.update(ref['control'] for ref in refs.values())
            allowed = public_paths | all_private | runtime_paths
            if not execution_inputs <= allowed:
                raise ContractError('Unbound execution input: ' + str(sorted(execution_inputs-allowed)))
            stage_inputs = {}
            for stage in selected[task].stages:
                name, kind = stage.stage_id, stage.data['kind']
                if kind == 'development':
                    paths = public_paths | learner_runtime
                elif name == 'judge':
                    paths = public_paths | all_private | runtime_paths
                elif name in ('compile', 'gate_compile', 'gate_rollout'):
                    paths = public_paths | learner_runtime | {entries[name]}
                elif name == 'execution':
                    paths = public_paths | runtime_paths | execution_inputs | {entries[name]}
                elif kind in ACTIVE:
                    raise ContractError('Unimplemented D5 stage: ' + name)
                else:
                    paths = set()
                stage_inputs[name] = tuple(sorted(paths))
            binding = TaskBinding(task, selected[task].sha256, old.source_commit,
                old.selector, old.release_manifest, old.public_files, private, entries,
                runtime_files=runtime, case_ids=tuple(corpus['cases']), stage_inputs=stage_inputs,
                runtime_contract_version=RUNTIME_CONTRACT_VERSION)
            binding.validate_identity(selected[task])
            self._bindings[task] = binding
            self._references[task] = refs

    def prepare_public(self, binding, destination):
        self._row(binding)
        raise ContractError('Historical public contract is 6000s; shared versioned public generator required')

    def _accepted(self, binding, accepted, development):
        self._row(binding)
        binding.validate_identity(self.profiles[binding.task_id])
        if not isinstance(accepted, AcceptedArtifact) or not isinstance(development, ReleasedDevelopment):
            raise ContractError('Typed acceptance and released development are required')
        receipt = accepted.verify()
        if (receipt['task_id'], receipt['profile_sha256'], receipt.get('binding_sha256')) != (
                binding.task_id, binding.profile_sha256, binding.sha256):
            raise ContractError('Acceptance identity mismatch')
        development.verify(binding, accepted)
        return receipt

    def isolation_requirements(self, binding):
        self._row(binding)
        return ({s: d54_isolation_requirements(s) for s in ('development', 'execution')}
                if binding.task_id == 'D5.4' else {})

    def post_submit_stages(self, binding, accepted, *, development):
        """Pure plans; the caller owns admission, resources, cwd/env and clocks."""
        self._accepted(binding, accepted, development)
        params = None
        if binding.task_id == 'D5.2':
            checked = self.validate_submission(binding, accepted.directory/'artifact')
            if not checked.valid:
                raise ContractError('Invalid accepted plugin: ' + str(checked.reasons))
            params = json.loads((accepted.directory/'artifact/params.json').read_text())
        return self.stage_plans(binding, d52_params=params)

    def stage_plans(self, binding, *, d52_params=None):
        """Pure task plan construction, shared by typed and public bridges.

        D5.2 parameters must come from the immutable accepted package through a
        trusted caller; the public bridge rejects that unsupported global gate.
        This helper neither issues nor verifies lifecycle authority.
        """
        self._row(binding)
        result = []
        task = binding.task_id
        row = self.manifest['tasks'][task]
        pub = '/package/' + row['public_root']
        python = '/usr/bin/python3' if task == 'D5.3' else '/opt/python/bin/python'
        worker = (python, '/package/' + WORKER)
        files = {f.path: f for f in (*binding.public_files, *binding.private_files, *binding.runtime_files)}
        refs = self._references[task]
        per_case_inputs = {}
        for c, ref in refs.items():
            if task == 'D5.1':
                paths = {ref['directory']+'/'+n for n in ('initial_state.json', 'control.json', 'output_times_s.json')}
            elif task == 'D5.3':
                paths = {ref['directory']+'/'+n for n in ('initial_state.npz', 'controls.json')}
            elif task in ('D5.2', 'D5.5'):
                paths = {ref['control']}
            else:
                paths = set()
            per_case_inputs[c] = paths
        case_input_union = set().union(*per_case_inputs.values())
        def add(stage, case, argv, outputs):
            selected = set(binding.stage_inputs[stage])
            if stage == 'execution':
                selected -= case_input_union - per_case_inputs[case]
            result.append(StageInvocation(stage, tuple(argv), tuple(files[p] for p in sorted(selected)), tuple(outputs), case))
        if task == 'D5.2':
            if d52_params is None:
                raise ContractError('D5.2 needs trusted accepted params and a single global gate')
            params = d52_params
            common = ('--plugin', '/upstream/candidate.so', '--friction', str(params['friction']), '--state', params['state'])
            add('gate_compile', GATE_CASE, ('python', pub+'/sdk/compile_plugin.py', '/submission/contact.cu', '/output'), ('candidate.so', 'compile.json'))
            add('gate_rollout', GATE_CASE, ('python', pub+'/sdk/simulate.py', '--root', '/output', '--case', GATE_CASE, *common), (GATE_CASE+'/trajectory.npz', GATE_CASE+'/frame_stats.json', GATE_CASE+'/receipt.json', 'candidate.so'))
        for case in binding.case_ids:
            ref = self._references[task][case]
            path = lambda name: '/package/' + relative_path(name)
            if task == 'D5.1':
                argv = ('python', path(binding.entrypoints['execution']), '--public', pub, '--submission', '/submission', '--episode', path(ref['directory']), '--output', '/output', '--seconds', '1200')
                outputs = ('response_states.json', 'execution_summary.json')
            elif task == 'D5.2':
                argv = ('python', pub+'/sdk/simulate.py', '--root', '/output', '--case', ref['shape_id'], *common, '--control', path(ref['control']))
                outputs = (ref['shape_id']+'/trajectory.npz', ref['shape_id']+'/frame_stats.json', ref['shape_id']+'/receipt.json')
            elif task == 'D5.3':
                argv = (*worker, 'command', '--submission', '/submission', '--initial', path(ref['directory']+'/initial_state.npz'), '--controls', path(ref['directory']+'/controls.json'), '--output', '/output/prediction.npz')
                outputs = ('prediction.npz',)
            elif task == 'D5.4':
                argv = ('python', path(binding.entrypoints['execution']), '--case', path(row['task_root']+'/private/evaluation_bundle/public/demos/'+case+'/task.json'), '--solution', '/submission/solution.py', '--socket', '/rpc/support.sock', '--output', '/output/prediction.npz')
                outputs = ('prediction.npz',)
            else:
                add('compile', case, (*worker, 'compile', '--public', pub, '--submission', '/submission', '--output', '/output'), ('contact.so', 'sdk'))
                argv = ('env', 'PYTHONHOME=/opt/python', 'PYTHONPATH='+pub+'/deps:'+pub+'/sdk:/submission', 'LD_LIBRARY_PATH=/opt/lib', 'OPENBLAS_NUM_THREADS=1', 'OMP_NUM_THREADS=1', '/opt/python/bin/python', '/upstream/sdk/component_run.py', '--inputs', pub+'/inputs', '--library', pub+'/sdk/d55_pbd.so', '--fluid-plugin', '/submission/fluid.py', '--contact-plugin', '/upstream/contact.so', '--out', '/output/run', '--case', case, '--duration', '10', '--controls', path(ref['control']))
                outputs = ('states',)
            add('execution', case, argv, outputs)
            # The inherited D43 command prefix resets PYTHONPATH. D55's trusted
            # scorer aliases are installed under /opt/vendor, never /submission.
            judge_worker = ('/usr/bin/env', 'PYTHONPATH=/opt/vendor', *worker) if task == 'D5.5' else worker
            add('judge', case, (*judge_worker, 'judge', '--task', task, '--case', case, '--package', '/package', '--capture', '/upstream', '--output', '/output/report.json'), ('report.json',))
        return tuple(result)

    def judge_invocation(self, binding, accepted, development, execution, *, upstream=None):
        """Apply the trusted process outcome to a native judge plan."""
        plans = self.post_submit_stages(binding, accepted, development=development)
        case = execution.verify()['case_id']
        if case not in binding.case_ids:
            raise ContractError('Unknown execution case')
        receipt = self._handoff(binding, accepted, execution, stage='execution', case=case, parent=upstream)
        plan = next(p for p in plans if p.stage_id == 'judge' and p.case_key == case)
        return replace(plan, argv=plan.argv+('--candidate-failed',)) if receipt['status'] == 'candidate_failed' else plan

    def _handoff(self, binding, accepted, handoff, *, stage, case, parent=None):
        if not isinstance(handoff, StageHandoff):
            raise ContractError('Typed stage handoff required')
        receipt = handoff.verify()
        fields = ('task_id', 'profile_sha256', 'binding_sha256', 'accepted_receipt_sha256', 'stage_id', 'case_id', 'upstream_receipt_sha256')
        expected = (binding.task_id, binding.profile_sha256, binding.sha256, accepted.receipt_sha256, stage, case, parent.receipt_sha256 if parent else None)
        if tuple(receipt.get(k) for k in fields) != expected:
            raise ContractError('Stage/upstream identity mismatch')
        inputs = {f.path: f.sha256 for group in binding.stage_files(stage).values() for f in group}
        if receipt.get('static_inputs') != inputs:
            raise ContractError('Stage input allowlist mismatch')
        if binding.task_id == 'D5.4' and stage == 'execution':
            evidence = receipt.get('execution_evidence', {})
            outcome = d54_stage_execution(evidence.get('native_status'),
                support_healthy=evidence.get('support_healthy'), learner_cleanup=evidence.get('learner_cleanup'),
                support_cleanup=evidence.get('support_cleanup'))
            if outcome.status == 'infrastructure_error' or outcome.status != receipt['status']:
                raise ContractError('D5.4 native learner/support health or outcome is not confirmed')
        return receipt

    def _gate_outcome(self, binding, accepted, development, gate):
        if gate is None or len(gate) not in (1, 2):
            raise ContractError('D5.2 requires one shared gate compile/rollout pair')
        compiled = self._handoff(binding, accepted, gate[0], stage='gate_compile', case=GATE_CASE)
        if compiled.get('development_cleanup') != development.cleanup:
            raise ContractError('Gate development cleanup provenance mismatch')
        # Original gate checks trusted demo truth even if compilation fails.
        refs = self._json(binding, self.manifest['tasks'][binding.task_id]['task_root']+'/demo_references.json')
        reference = refs[GATE_CASE]['trajectory']
        identity = next((f for f in binding.private_files if f.path == reference), None)
        if identity is None:
            raise ContractError('Gate reference not bound')
        identity.verify(self.root)
        from scripts.d5_2 import metric
        source = next((f for f in binding.private_files if f.path == 'scripts/d5_2/metric.py'), None)
        if source is None or source.sha256 != sha256(Path(metric.__file__)):
            raise ContractError('Installed gate validator differs from binding')
        truth = metric.validate_reference(metric.load_trajectory(self.root/reference))
        if compiled['status'] == 'candidate_failed':
            if len(gate) != 1:
                raise ContractError('Failed compilation must not start rollout')
            return False, gate[0]
        if len(gate) != 2:
            raise ContractError('Completed compile needs gate rollout')
        rolled = self._handoff(binding, accepted, gate[1], stage='gate_rollout', case=GATE_CASE, parent=gate[0])
        plugin = compiled['outputs'].get('candidate.so')
        if not plugin or plugin != rolled['outputs'].get('candidate.so'):
            raise ContractError('D5.2 fixed plugin identity changed')
        if rolled['status'] == 'candidate_failed':
            return False, gate[1]
        folder = gate[1].directory/'outputs'/GATE_CASE
        try:
            metric.score(metric.load_trajectory(folder/'trajectory.npz', truth), truth, 'c2-observable-v1:D5.2')
            valid = valid_d52_stats(json.loads((folder/'frame_stats.json').read_text()))
        except (ValueError, KeyError, OSError, TypeError):
            valid = False
        return valid, gate[1]

    def decode_handoffs(self, binding, accepted, development, chains, *, gate=None):
        """Read native reports only through verified judge handoffs.

        `chains` is a sequence of per-case StageHandoff sequences (compile if
        present, execution, judge), not a new shared lifecycle Mapping schema.
        D5.2 `gate` is the single compile/rollout handoff pair. Shared runtime
        cannot yet issue the cross-case gate chain; this method does not bypass it.
        """
        self._accepted(binding, accepted, development)
        gate_parent = None
        if binding.task_id == 'D5.2':
            valid, gate_parent = self._gate_outcome(binding, accepted, development, gate)
            if not valid:
                if chains:
                    raise ContractError('Invalid gate must not execute private probes')
                native = self._helper(binding, 'caesrbench.tasks.d5_common.current')
                rows = [dict(native.zero(binding.task_id, 'Public demo validity gate failed; probe not executed'),
                    case=c, probe_status='not_executed') for c in binding.case_ids]
                result = self.convert_report(binding, dict(task_id=binding.task_id,
                    corpus_version='c2-core12-v1', metric_version='c2-observable-v1:'+binding.task_id,
                    cases=rows), cleanup_confirmed=True)
                result.update(qualification='typed_gate_failure_conversion_only', binding_sha256=binding.sha256)
                return result
        elif gate is not None:
            raise ContractError('Unexpected gate')
        rows = []
        seen = set()
        for chain in chains:
            stages = ('compile', 'execution', 'judge') if binding.task_id == 'D5.5' else ('execution', 'judge')
            if len(chain) != len(stages):
                raise ContractError('Incomplete stage chain')
            case = chain[0].verify()['case_id']
            if case not in binding.case_ids or case in seen:
                raise ContractError('Duplicate or undeclared case')
            seen.add(case)
            parent = gate_parent
            execution = None
            for stage, handoff in zip(stages, chain):
                receipt = self._handoff(binding, accepted, handoff, stage=stage, case=case, parent=parent)
                if parent is None and receipt.get('development_cleanup') != development.cleanup:
                    raise ContractError('Missing development cleanup provenance')
                if stage == 'compile' and receipt['status'] != 'completed':
                    raise ContractError('Failed compilation must not start execution; shared failure routing required')
                if stage == 'judge' and receipt['status'] != 'completed':
                    raise ContractError('Judge failure is infrastructure failure')
                if stage == 'execution':
                    execution = receipt
                parent = handoff
            report = json.loads((chain[-1].directory/'outputs/report.json').read_text())
            if (report.get('case'), report.get('metric_version')) != (case, 'c2-observable-v1:'+binding.task_id):
                raise ContractError('Native report identity mismatch')
            if execution['status'] == 'candidate_failed' and report.get('valid') is not False:
                raise ContractError('Candidate failure cannot become a successful score')
            rows.append(report)
        converted = self.convert_report(binding, dict(task_id=binding.task_id,
            corpus_version='c2-core12-v1', metric_version='c2-observable-v1:'+binding.task_id,
            cases=rows), cleanup_confirmed=True)
        converted['qualification'] = 'typed_handoff_conversion_only'
        converted['binding_sha256'] = binding.sha256
        return converted



def d54_stage_execution(native_status, *, support_healthy, learner_cleanup, support_cleanup):
    """Backend helper: trusted native observations -> existing StageExecution.

    These observations MUST come from the isolated supervisor, not a learner
    output. This records task evidence in the existing free-form evidence slot;
    it neither performs isolation nor invents a public lifecycle Mapping.
    """
    disposition = d54_execution_disposition(native_status, support_healthy=support_healthy,
        learner_cleanup=learner_cleanup, support_cleanup=support_cleanup)
    status = {'evaluate_capture':'completed', 'candidate_failure':'candidate_failed',
              'infrastructure_error':'infrastructure_error'}[disposition]
    return StageExecution(status, learner_cleanup is True and support_cleanup is True,
        dict(native_status=native_status, support_healthy=support_healthy,
             learner_cleanup=learner_cleanup, support_cleanup=support_cleanup))
