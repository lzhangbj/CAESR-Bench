"""Maintainer-only D5 preparation; no runtime dispatch or acceptance authority.

Inputs are an explicit installation root and a reviewed audit manifest. Historical
public bytes are exported for review, not advertised as a runnable Harbor package.
Private inventories and case IDs must not be included in an agent instruction.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

from caesrbench.harbor import SCHEMA_VERSION
from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CASE_STATUSES, CaseReport, gate_cases
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, relative_path

TASKS = tuple(f'D5.{i}' for i in range(1, 6))
RELEASE = 'c2-release-20261105-r2'
SOURCE_LOCK = {
    'selector': 'c7751a8bd8895ee17e801cb708811e9a887c594fe300aa76a581658d88833cde',
    'release.json': '4e6d84caa29f7a27bf73aa8393bbee2251d6f80451ad17c784d0b135544483ad',
    'source_manifest.json': '42d249e39660e7b9c2daf2210d8dba799af34eeaea6ffb763786ee19add046a4',
    'controller_manifest.json': '8cb4e369eb6b96e984a90b6313de7d1a02cc481db73e3c7494524a947caf4a3e',
}
ENTRYPOINTS = {
    'D5.1': {'prepare': 'src/caesrbench/tasks/d5_common/agent.py',
             'execute': 'src/caesrbench/tasks/c2_visual/session.py',
             'score': 'src/caesrbench/tasks/d5_0_v3/point_score.py'},
    'D5.2': {'prepare': 'scripts/d5_2/campaign.py', 'execute': 'scripts/d5_2/evaluate.py',
             'score': 'src/caesrbench/tasks/d5_common/current.py'},
    'D5.3': {'prepare': 'scripts/d5_3_release/agent.py', 'execute': 'scripts/d5_3_release/runtime.py',
             'score': 'scripts/d5_3_release/score.py'},
    'D5.4': {'prepare': 'src/caesrbench/tasks/d5_4_towing/pilot_session.py',
             'execute': 'src/caesrbench/tasks/d5_4_towing/pilot.py',
             'score': 'src/caesrbench/tasks/d5_4_towing/pilot.py'},
    'D5.5': {'prepare': 'scripts/d5_5_gpu_plugin/pilot_time_only.py',
             'execute': 'scripts/d5_core12/d55_evaluate.py',
             'score': 'scripts/d5_5_gpu_plugin/score_pilot.py'},
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _identities(rows):
    return tuple(FileIdentity(row['path'], row['sha256']) for row in rows)


def validate_corpus(task_id, corpus, contract, cases):
    """Reuse source corpus semantics and check cross-file identity before binding."""
    from caesrbench.tasks.c2_common.corpus import validate_config
    if task_id not in TASKS or corpus.get('task_id') != task_id:
        raise ContractError('Wrong D5 corpus task')
    if corpus.get('corpus_version') != 'c2-core12-v1' or not validate_config(corpus):
        raise ContractError('Expected core12 corpus')
    if contract.get('task_id') != task_id or contract.get('task_version') != 'd5-interface-v2':
        raise ContractError('Wrong D5 public contract')
    if contract.get('metric', {}).get('metric_version') != 'c2-observable-v1:' + task_id:
        raise ContractError('Wrong D5 metric')
    for key in ('corpus_version', 'demo_cases', 'case_groups', 'case_weights'):
        if contract.get(key) != corpus[key]:
            raise ContractError('Public contract/corpus mismatch: ' + key)
    if (cases.get('cases') != corpus['cases'] or cases.get('case_groups') != corpus['case_groups']
            or cases.get('corpus_version') != corpus['corpus_version']
            or cases.get('weights') != [corpus['case_weights'][c] for c in corpus['cases']]):
        raise ContractError('Case selection/weights mismatch')


def audit_profile(profile):
    """Check D5 target exceptions without interpreting null as a runnable default."""
    task = profile.task_id
    if task not in TASKS:
        raise ContractError('Not a D5 profile')
    stages = {s.stage_id: s.data for s in profile.stages}
    from ..d5_time_policy import is_current
    current = is_current(profile)
    slots = (2 if task == 'D5.1' else 1) if current else {'D5.1': 2, 'D5.5': 3}.get(task, 1)
    expected_limits = {'development': 3600, 'execution': 1200, 'judge': 600}
    if task == 'D5.2':
        expected_limits.update(gate_compile=1200 if current else 650, gate_rollout=1200)
    if task == 'D5.4':
        expected_limits['execution'] = 1200 if current else 900
    if task == 'D5.5':
        expected_limits.update(compile=1200 if current else 120, execution=1200 if current else 600)
    expected_resources = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                              memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'],
                              workspace_mib=65536, runtime_mib=24576)
    for name, limit in expected_limits.items():
        stage = stages.get(name, {})
        if stage.get('active_seconds') != limit or stage.get('resources') != expected_resources:
            raise ContractError(f'{task}/{name}: D5 resource or time target drift')
        concurrency = 1 if name == 'development' else slots
        if stage.get('concurrency') != concurrency:
            raise ContractError(f'{task}/{name}: concurrency drift')
    if current:
        for name in ('compile', 'gate_compile'):
            if name in stages and stages[name].get('compiler_subprocess_seconds') != 600:
                raise ContractError('D5 compiler subprocess protection drift')
    if profile.data['limits']['submission_bytes'] != 5 * 1024**3:
        raise ContractError('D5 submission cap drift')
    if profile.data['topology']['case_chain_slots'] != slots:
        raise ContractError('Case slots must span execution and scoring')
    if not stages['judge'].get('requires_previous_resource_release'):
        raise ContractError('Judge requires execution resource release')
    if task == 'D5.2':
        for name in ('gate_compile', 'gate_rollout'):
            if any(stages[name].get(k) != v for k, v in {
                'budget_scope': 'gate', 'resource_group': 'gate', 'shared_scope_limit_seconds': 1200
            }.items()):
                raise ContractError('Gate compile and rollout must share one deadline/Pod')
    if task == 'D5.5':
        for name in ('compile', 'execution'):
            if any(stages[name].get(k) != v for k, v in {
                'budget_scope': 'case_execution', 'resource_group': 'execution',
                'shared_scope_limit_seconds': 1200
            }.items()):
                raise ContractError('D5.5 compile/run must share one deadline/Pod')
    if task == 'D5.4':
        inner = stages['execution'].get('inner_limits', {})
        learner = dict(cpu_limit=1, memory_limit_mib=2048, gpu_count=0, scratch_mib=64,
                       processes=1, threads=1, max_files=128, max_file_bytes=16 * 1024**2,
                       wall_seconds=1200 if current else 900, cpu_seconds=1200 if current else 900, max_support_calls=500000)
        if inner.get('learner') != learner or inner.get('support') != dict(
                cpu_limit=15, memory_limit_mib=30720, gpu_count=1):
            raise ContractError('D5.4 learner/support partition drift')
    return dict(task_id=task, profile_sha256=profile.sha256, target_checks_passed=True,
                case_chain_slots=slots, peak_stage_pods=slots, peak_cpu=16 * slots,
                peak_memory_mib=32768 * slots, peak_gpu=slots,
                peak_workspace_mib=65536 * slots, peak_runtime_mib=24576 * slots,
                unresolved=profile.blockers(), observed=profile.data['observed'], runtime_ready=False)


class D5Preparation:
    """Static subset of the draft SPI. Instantiation never loads a legacy runner."""

    def __init__(self, root: Path, manifest: dict, *, profiles=None):
        self.root = Path(root).resolve()
        self.manifest = deepcopy(manifest)
        self.profiles = profiles if profiles is not None else load_profiles()
        if manifest.get('schema_version') != SCHEMA_VERSION or manifest.get('release_id') != RELEASE:
            raise ContractError('Unsupported D5 preparation manifest')
        if (manifest['selector']['sha256'] != SOURCE_LOCK['selector']
                or manifest['release_manifest'] != dict(path='release.json', sha256=SOURCE_LOCK['release.json'])):
            raise ContractError('Source selection changed; explicitly rebind the release')
        if set(manifest['tasks']) != set(TASKS):
            raise ContractError('D5 manifest must cover all five tasks')
        self._bindings = {}
        for task, row in self.manifest['tasks'].items():
            profile = self.profiles[task]
            audit_profile(profile)
            if row['profile_sha256'] != profile.sha256:
                raise ContractError('Profile changed; explicitly regenerate the binding')
            binding = TaskBinding(task, profile.sha256, manifest['source_commit'],
                                  FileIdentity(**manifest['selector']),
                                  FileIdentity(**manifest['release_manifest']),
                                  _identities(row['public_files']), _identities(row['private_files']),
                                  row['entrypoints'])
            self._bindings[task] = binding

    def bindings(self):
        return tuple(self._bindings[t] for t in TASKS)

    def _row(self, binding):
        if self._bindings.get(binding.task_id) != binding:
            raise ContractError('Binding is not owned by this preparation')
        binding.selector.verify(self.root)
        binding.release_manifest.verify(self.root)
        return self.manifest['tasks'][binding.task_id]

    def _json(self, binding, path):
        files = {f.path: f for f in (*binding.public_files, *binding.private_files)}
        if path not in files:
            raise ContractError('Unbound metadata: ' + path)
        files[path].verify(self.root)
        return json.loads((self.root / path).read_text())

    def _contract(self, binding):
        row = self._row(binding)
        contract = self._json(binding, row['public_root'] + '/contract.json')
        corpus = self._json(binding, row['task_root'] + '/corpus.json')
        cases = self._json(binding, row['task_root'] + '/cases.json')
        validate_corpus(binding.task_id, corpus, contract, cases)
        return contract, corpus

    def _helper(self, binding, name):
        # No implicit editable install from the source worktree: imported helper
        # bytes must match the selected release, including its corpus registry.
        import importlib
        modules = [name, 'caesrbench.tasks.c2_common.corpus', 'caesrbench.tasks.c2_registry']
        files = {f.path: f.sha256 for f in binding.private_files}
        for module_name in modules:
            module = importlib.import_module(module_name)
            path = 'src/' + module_name.replace('.', '/') + '.py'
            if files.get(path) != sha256(Path(module.__file__)):
                raise ContractError('Installed shared helper differs from release: ' + path)
        return importlib.import_module(name)

    def prepare_public(self, binding, destination: Path):
        """Copy only the hashed public allowlist; these retain historical budgets."""
        row = self._row(binding)
        self._helper(binding, 'caesrbench.tasks.c2_common.corpus')
        self._contract(binding)
        prefix = relative_path(row['public_root']) + '/'
        destination = Path(destination)
        if destination.is_symlink() or destination.exists():
            raise ContractError('Public destination must be fresh')
        if destination.resolve().is_relative_to(self.root):
            raise ContractError('Public export must be outside the source installation')
        mapped = []
        for identity in binding.public_files:
            if not identity.path.startswith(prefix):
                raise ContractError('Public file outside declared public root')
            identity.verify(self.root)
            mapped.append((identity, FileIdentity(identity.path[len(prefix):], identity.sha256)))
        destination.mkdir(parents=True)
        try:
            for source, target in mapped:
                output = destination / target.path
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.root / source.path, output)
                target.verify(destination)
        except BaseException:
            shutil.rmtree(destination)
            raise
        return tuple(target for _, target in mapped)

    def validate_submission(self, binding, artifact: Path):
        self._row(binding)
        helper = self._helper(binding, 'caesrbench.tasks.c2_common.submission')
        contract, _ = self._contract(binding)
        try:
            checked = helper.check(artifact, **contract['submission']['check_policy'])
            return ValidationResult(True, (), tuple(FileIdentity(p, h) for p, h in checked['files'].items()))
        except (ValueError, OSError) as exc:
            return ValidationResult(False, (str(exc),), ())

    def convert_report(self, binding, report, *, cleanup_confirmed: bool):
        """Pure trusted-report fixture conversion, not a lifecycle/qualification receipt.

        Reuses native group/tail aggregation, retains raw metrics and errors, and
        never invents missing cases (including D5.2 gate failures). The runtime
        controller must supply explicit native gate-invalid rows and bind receipts.
        """
        self._row(binding)
        helper = self._helper(binding, 'caesrbench.tasks.c2_common.reporting')
        _, corpus = self._contract(binding)
        if (report.get('task_id') != binding.task_id or report.get('corpus_version') != 'c2-core12-v1'
                or report.get('metric_version') != 'c2-observable-v1:' + binding.task_id):
            raise ContractError('Report task/corpus/metric identity mismatch')
        if type(cleanup_confirmed) is not bool:
            raise ContractError('Explicit cleanup confirmation required')
        for row in report.get('cases', []):
            if row.get('metric_version', report['metric_version']) != report['metric_version']:
                raise ContractError('Per-case metric identity mismatch')
        raw = deepcopy(report)
        failed = (report.get('status') in helper.INFRA or not cleanup_confirmed
                  or report.get('submission_unchanged') is False)
        if binding.task_id == 'D5.2' and 'public_demo_gate' in report:
            gate = report['public_demo_gate']
            failed = (failed or gate.get('cleanup_confirmed') is not True
                      or gate.get('failure') in helper.INFRA)
        cases = report.get('cases', [])
        # Native aggregation owns scientific zero/denominator semantics. Shared
        # gates own completeness, scorable status and cleanup eligibility.
        converted = helper.aggregate(cases, corpus, infrastructure_failed=failed)
        reports = []
        unscorable = CASE_STATUSES - {'evaluated', 'task_failed'}
        for row in cases:
            category = row.get('failure_category', row.get('error_category'))
            if failed or category in helper.INFRA or row.get('status') in helper.INFRA:
                case_status = 'infrastructure_error'
            elif report.get('complete_corpus') is False:
                case_status = 'incomplete'
            elif report.get('status') in unscorable:
                case_status = report['status']
            elif row.get('status') in unscorable:
                case_status = row['status']
            elif row.get('valid') is False or category in ('candidate', 'candidate_error', 'invalid_output'):
                case_status = 'task_failed'
            else:
                case_status = 'evaluated'
            values = {f'tail_{tail}': dict(unit='percent', value=(
                0.0 if case_status == 'task_failed' else row.get(f'score_tail_{tail}')))
                for tail in helper.TAILS}
            reports.append(CaseReport.from_dict(dict(task_id=binding.task_id, case_id=row['case'],
                status=case_status, cleanup_confirmed=cleanup_confirmed, scores=values,
                raw_report=row, evidence=[])))
        gated = gate_cases(task_id=binding.task_id, expected_case_ids=corpus['cases'], reports=reports)
        if not gated.score_eligible and converted['primary_score'] is not None:
            converted = helper.aggregate(cases, corpus, infrastructure_failed=True)

        complete = converted['coverage']['complete_corpus']
        status = ('infrastructure_error' if failed or converted['coverage']['infrastructure_cases']
                  else 'evaluated' if complete else 'incomplete')
        if report.get('status') in unscorable and not failed:
            status = report['status']
        return dict(task_id=binding.task_id, profile_sha256=binding.profile_sha256,
                    status=status, raw_report=raw, result=converted, shared_result_gate=gated.data,
                    reward=converted['primary_score'], score_units='percent',
                    cleanup_confirmed=cleanup_confirmed, runtime_ready=False,
                    qualification='static_report_conversion_only')

    def post_submit_stages(self, binding, accepted_receipt):
        self._row(binding)
        raise ContractError('Legacy D5 binding gate closed: use D5Artifact with v0.2 identities and typed acceptance')


# Round-two task requirements. These are reviewable semantics and pure checks,
# NOT shared StageInvocation/receipt schemas or runtime dispatch implementations.
def d52_gate_requirements():
    """Fixed-plugin handoff requirements for the future shared controller."""
    profile = load_profiles()['D5.2']
    audit_profile(profile)
    return dict(
        task_id='D5.2', profile_sha256=profile.sha256, runtime_ready=False,
        authority='task_requirements_only_not_a_runtime_receipt',
        gate_case='D2_box_diagonal', gate_budget_scope='gate', gate_seconds=1200,
        compile_sublimit_seconds=1200, compiler_subprocess_seconds=600, rollout_limit='remaining original gate deadline',
        gate_plugin_path='/work/build/candidate.so', probe_plugin_path='/stage/candidate/candidate.so',
        transferred_relative_path='candidate.so', build_transfer_max_bytes=32 * 1024**2,
        probe_result_transfer_max_bytes=96 * 1024**2,
        probe_count=12, probe_concurrency=1, probe_compile_allowed=False,
        probe_seconds=1200, score_seconds=600,
        bind_before_probe=['accepted submission identity', 'task/profile identity',
                           'public SDK/compiler identity', 'runtime manifest identity', 'accepted params.json identity',
                           'gate outcome and original deadline', 'candidate.so SHA-256 and byte size',
                           'trusted transfer identity and confirmed gate cleanup'],
        checks=['stop compiler writers, freeze binary, then run gate and probes from same immutable object',
                'gate runs the exact binary captured for probes',
                'controller compares pre-gate and post-gate binary hashes',
                'verify received binary before each probe; no rebuilding on retry',
                'keep same artifact identity across all cases and transfers',
                'private controls belong only to their case; references belong only to scorer'],
        trust_boundary='binary remains untrusted; hashing does not authorize loading it on controller',
    )


def d52_gate_disposition(native_gate):
    """Classify a trusted native gate record without creating scores or receipts.

    A candidate-invalid gate is the sole path to twelve explicit not-executed
    candidate-zero rows. Missing/unknown state and cleanup failure are infra.
    """
    candidate_failures = {'candidate_compilation', 'candidate_execution', 'candidate_output_invalid'}
    failure = native_gate.get('failure')
    valid = native_gate.get('valid')
    if (native_gate.get('case') != 'D2_box_diagonal' or native_gate.get('probe') is not False
            or native_gate.get('cleanup_confirmed') is not True or type(valid) is not bool
            or failure not in candidate_failures | {None} or (valid and failure is not None)):
        return 'infrastructure_error'
    return 'consume_fixed_plugin' if valid else 'candidate_invalid_no_probes'


def verify_d52_plugin_copy(expected: FileIdentity, root: Path):
    """Verify a copy against a controller-supplied immutable expected identity.

    Does not select/freeze/accept/load a binary, or authenticate the caller. A
    successful check is not a TOCTOU-safe mount; shared storage must prevent
    writes and bind the checked inode/bytes through execution.
    """
    if expected.path != 'candidate.so':
        raise ContractError('D5.2 gate artifact must be candidate.so')
    expected.verify(root)
    if (Path(root) / expected.path).stat().st_nlink != 1:
        raise ContractError('D5.2 transferred plugin must be an independent regular file')


def d54_isolation_requirements(phase):
    """Task-owned proposed constraints, identical for every public/private rollout.

    Describes the required plan; it cannot prove cgroups, mounts, RPC or process
    isolation. The shared controller owns tooling, allocation and enforcement.
    """
    if phase not in ('development', 'execution'):
        raise ContractError('D5.4 rollout phase must be development or execution')
    from ..d5_time_policy import profiles
    profile = profiles()['D5.4']
    audit_profile(profile)
    execution = next(s.data for s in profile.stages if s.stage_id == 'execution')
    return dict(
        phase=phase, outer_resources=execution['resources'], partitions=execution['inner_limits'],
        same_pod=True, share_process_namespace=False,
        learner_private_mounts=[], learner_gpu_access=False, arbitrary_execution_tool=False,
        submission_read_only=True, runtime_read_only=True, public_read_only=True,
        submission_bytes=5 * 1024**3, learner_rlimit_as_bytes=2 * 1024**3,
        scratch_and_tmp_share_quota=True, support_rpc_only=True,
        support_methods=['geometry', 'point_jacobian', 'smooth_dynamics', 'step'],
        support_max_request_bytes=1024**2, support_socket_timeout_seconds=10,
        fresh_learner_and_support_per_rollout=True, credentials_in_task_environment=False,
        public_development_numeric_feedback=True, private_scores_in_development=False,
        deadline='min(remaining development deadline, 1200 seconds)' if phase == 'development' else '1200 seconds',
    )


def validate_d54_isolation_plan(plan):
    """Reject a proposed rollout plan that drops an original boundary or quota.

    The dictionary is a D5 review fixture, not a proposed shared execution API.
    Reject unknown fields too: a permissive extra shell/mount flag cannot be
    silently ignored. Runtime observed/enforced state is deliberately absent.
    """
    expected = d54_isolation_requirements(plan.get('phase'))
    # Canonical JSON comparison distinguishes booleans from integer 0/1.
    from caesrbench.harbor.schema import canonical_bytes
    if canonical_bytes(plan) != canonical_bytes(expected):
        raise ContractError('D5.4 proposed plan changes isolation, accounting or deadline requirements')


def d54_execution_disposition(native_status, *, support_healthy, learner_cleanup, support_cleanup):
    """Task attribution fixture; health/cleanup must come from trusted supervisor.

    A dead/unknown support process is never turned into candidate zero merely
    because the learner subsequently failed. This does not implement a monitor.
    """
    if any(flag is not True for flag in (support_healthy, learner_cleanup, support_cleanup)):
        return 'infrastructure_error'
    if native_status == 'valid':
        return 'evaluate_capture'
    if native_status in ('timeout', 'workspace_budget', 'submission_error', 'invalid_submission'):
        return 'candidate_failure'
    return 'infrastructure_error'
