"""D9 preparation helpers, not a runnable Harbor DimensionAdapter.

All paths are relative to an explicitly supplied maintainer snapshot. Historical
public packages retain their old budgets; source export must never be used as a
migration launch package. No Pod, clock, receipt authority or simulator lives here.
"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
import shutil
import tempfile
from typing import Mapping

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, gate_cases
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile

TASK_IDS = tuple(f'D9.{i}' for i in range(1, 6))
ACTION_LIMITS = dict(zip(TASK_IDS, (8000, 10000, 6000, 20000, 10000)))

# Explicit preparation-only source delta authorized in COORDINATION_ROUND3.
# Historical source inventories remain unchanged; no runtime identity is issued.
_POLICY_RUNNER_SOURCE = 'b2476d7d1543a54e7fef2b672fc366177684bd0095b17feedbb909f1fba1272c'
_POLICY_RUNNER_PREPARATION = '81ebaafc620f2f56be36453514cd882fc8cb5da54b6333f700726dd9ec6a5a1a'
_OBSERVATION_OPTIONS_PREPARATION = '914f497d68d1b3c149526e791695db908b476e46d110b47a0addfce8c7d49306'

# Authorized round-seven optional-context delta. Historical inventories still
# name the original release bytes. Only this exact reviewed installed closure
# may implement those helpers; neither inventory nor frozen source is rewritten.
_ROUND7_CONTEXT_CLOSURE = {
    'wave1_lifecycle': (
        'ed3ac676c64842df8cbc4120da82043d6a0bc5277132ff31e99419ebc128219b',
        '1b2a653870587cfd87076f2e0a4d7e3a264bff39117efb4e644a0a29be09e6a5'),
    'artifact_identity': (
        '36eeacd17a27a944bcb6538e802ce956b861a18cbdd74cef0553d3fd6b6822a2',
        'f77ba0ad1f0877d460b5c0b7be0a2ab53bd552802daa456f554f8c77e49b923f'),
    'effective_contract': (
        'abb9270dc5b6442b3b18273ad1c6f97eb4ba15bc61c2d495be080b5ca64c2c43',
        '2b315e90b414aea93dd9dc8391cf2cd0cf62cb9fcb1ba02ef3215fb7009f3d0a'),
}

# Round nine passes the same explicit contract to native gateways. This is a
# reviewed installed delta, not a replacement for the frozen release identity.
_ROUND9_GATEWAY_CLOSURE = {
    'wave1_profiles': (
        'a76878e1618d2a77c9040baa2fe4556ca5b8a720df8d26c8090a4fce0cd79dc0',
        '5897913b991edfae2c909e1c3573b3dcb7acc0bb8372d201b02425720f69d83a'),
}
_REVIEWED_HELPER_CLOSURE = {**_ROUND7_CONTEXT_CLOSURE, **_ROUND9_GATEWAY_CLOSURE}


class PreparationBlocked(RuntimeError):
    """Missing authoritative code/data/runtime; never an invalid agent submission."""


def audit_profile(profile: TaskProfile) -> dict:
    """Check D9-specific requirements beyond the shared schema, without filling nulls."""
    p = profile.data
    if profile.task_id not in TASK_IDS:
        raise ContractError('Expected D9 profile')
    stages = {s.stage_id: s for s in profile.stages}
    if p['case_count'] != 6:
        raise ContractError('D9 requires six final cases per development session')
    expected_resources = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                              memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'],
                              workspace_mib=65536, runtime_mib=24576)
    for name in ('development', 'development_simulator', 'policy', 'final_simulator'):
        s = stages[name].data
        expected_seconds, scope = (3600, 'development') if name.startswith('development') else (1200, 'case_execution')
        if s['resources'] != expected_resources or s['active_seconds'] != expected_seconds or s['budget_scope'] != scope or s['concurrency'] != 1:
            raise ContractError(f'{name}: D9 resource/time/scope/concurrency mismatch')
    policy = stages['policy'].data
    if (policy.get('init_seconds'), policy.get('callback_seconds')) != (60, 10):
        raise ContractError('D9 initialization/callback limits must remain 60/10 seconds')
    for name, peer in [('development_simulator','development'), ('final_simulator','policy')]:
        s = stages[name].data
        if s.get('overlaps') != [peer] or s.get('node_relation') != f'different_worker_from_{peer}':
            raise ContractError('D9 paired stages require different workers and overlapping allocation')
    for name in ('policy', 'final_simulator'):
        if stages[name].data.get('requires_previous_resource_release') is not True:
            raise ContractError('Development resources must be released before final cases')
    topology = p['topology']
    for name, expected in dict(development_pods=2, post_submit_pods=2, final_case_concurrency=1,
        different_workers=True, one_action_writer=True, fresh_pair_per_case=True,
        same_frozen_policy_all_cases=True, final_cases={'dev':3, 'hidden':3}).items():
        if topology.get(name) != expected:
            raise ContractError(f'D9 topology mismatch: {name}')
    peak = dict(cpu=32, memory_mib=65536, gpu_count=2, workspace_mib=131072, runtime_mib=49152)
    if any(topology.get(k) != peak for k in ('development_peak', 'final_case_peak')):
        raise ContractError('D9 admission must include both Pods')
    if p['limits'] != dict(submission_bytes=1073741824, single_file_bytes=268435456,
                           max_entries=20000, max_actions_per_case=ACTION_LIMITS[profile.task_id]):
        raise ContractError('D9 artifact/action limits changed')
    return dict(task_id=profile.task_id, target_profile_sha256=profile.sha256,
                stages=[dict(stage_id=s.stage_id, resources=s.data['resources'],
                             active_seconds=s.data['active_seconds'], budget_scope=s.data['budget_scope'],
                             observed=s.data.get('observed'), unresolved=s.data['unresolved']) for s in profile.stages],
                topology=topology, limits=p['limits'], runtime_ready=False,
                blockers=profile.blockers())


class D9Preparation:
    def __init__(self, root: Path, inventory: Mapping, profiles=None):
        self.root = Path(root).resolve()
        self.inventory = deepcopy(dict(inventory))
        if self.inventory.get('schema') != 'd9-source-inventory-v1' or self.inventory.get('interface_version') != '0.1.0-draft':
            raise ContractError('Unsupported D9 inventory version')
        if set(self.inventory['tasks']) != set(TASK_IDS):
            raise ContractError('Incomplete D9 task inventory')
        self.profiles = load_profiles() if profiles is None else profiles
        for task in TASK_IDS:
            audit_profile(self.profiles[task])
            item = self.inventory['tasks'][task]
            if item['target_profile_sha256'] != self.profiles[task].sha256 or item['profile'] != self.profiles[task].data['profile']:
                raise ContractError(f'{task}: target profile changed; rebind source inventory')
            cases, development = item['final_cases'], item['development_cases']
            if len(cases) != 6 or len(set(cases)) != 6 or development != ['dev_1','dev_2','dev_3'] or cases[:3] != development:
                raise ContractError('Changed final case set/order')

    def _task(self, task):
        if task not in TASK_IDS:
            raise ContractError("Expected D9.1 through D9.5")
        return self.inventory["tasks"][task]

    def _files(self, paths):
        return tuple(FileIdentity(p, self.inventory['files'][p]['sha256']) for p in paths)

    def bindings(self) -> tuple[TaskBinding, ...]:
        """Static source bindings. Runtime identities remain in the explicit inventory."""
        return tuple(TaskBinding(task_id=task, profile_sha256=self.profiles[task].sha256,
            source_commit=self.inventory['source_commit'], selector=FileIdentity(**self.inventory['selector']),
            release_manifest=FileIdentity(**self.inventory['release_manifest']),
            public_files=self._files(item['public']), private_files=self._files(item['private']),
            entrypoints=item['entrypoints']) for task, item in self.inventory['tasks'].items())

    def verify_source(self, task: str):
        self._task(task)
        binding = next(b for b in self.bindings() if b.task_id == task)
        binding.verify(self.root, self.profiles[task])
        for item in self._files(self.inventory['tasks'][task]['runtime']):
            item.verify(self.root)
        return binding

    def prepare_source_public(self, task: str, destination: Path) -> tuple[FileIdentity, ...]:
        """Copy only the verified historical public allowlist to a fresh directory.

        This intentionally does not satisfy DimensionAdapter.prepare_public: the
        shared contract/budget generator must issue a new identity before launch.
        """
        binding = self.verify_source(task)
        destination = Path(destination)
        if destination.exists() or destination.is_symlink():
            raise ContractError('Public snapshot destination must be fresh')
        prefix = f'public/{task}/'
        output = []
        for f in binding.public_files:
            if not f.path.startswith(prefix):
                raise ContractError('Public member outside task allowlist')
            output.append(FileIdentity(f.path[len(prefix):], f.sha256))
        destination.mkdir(parents=True)
        try:
            for source, target in zip(binding.public_files, output):
                path = destination / target.path
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.root / source.path, path)
                target.verify(destination)
        except Exception:
            shutil.rmtree(destination)
            raise
        return tuple(output)

    def _verify_helpers(self, names):
        # Match selected bytes or the exact reviewed preparation/context delta.
        # No editable install in another checkout, path manipulation or fallback.
        package = Path(__file__).resolve().parents[2]
        for name in names:
            relative = f'tasks/c3_common/{name}.py'
            expected = self.inventory['files'][f'src/caesrbench/{relative}']['sha256']
            if name in _REVIEWED_HELPER_CLOSURE:
                for helper, (source_sha, installed_sha) in _REVIEWED_HELPER_CLOSURE.items():
                    helper_path = f'tasks/c3_common/{helper}.py'
                    if self.inventory['files'][f'src/caesrbench/{helper_path}']['sha256'] != source_sha:
                        raise ContractError('Reviewed helper source hash changed: ' + helper)
                    FileIdentity(helper_path, installed_sha).verify(package)
                continue
            if name == 'policy_runner' and expected == _POLICY_RUNNER_SOURCE:
                expected = _POLICY_RUNNER_PREPARATION
                FileIdentity('tasks/d9_2_load_passage/observation_options.py',
                             _OBSERVATION_OPTIONS_PREPARATION).verify(package)
            FileIdentity(relative, expected).verify(package)

    def validate_submission(self, task: str, artifact: Path) -> ValidationResult:
        """Run original bounded-tree and manifest checks on an isolated temporary copy.

        This issues no acceptance receipt. D9.2 uses its reviewed pure observation
        rule. Missing installation dependencies remain PreparationBlocked, never
        a valid/invalid decision about the submitted policy.
        """
        self._task(task)
        self._verify_helpers(('wave1_lifecycle', 'policy_runner', 'submission_limits', 'wave1_profiles'))
        from caesrbench.tasks.c3_common.wave1_lifecycle import freeze_tree
        from caesrbench.tasks.c3_common.policy_runner import validate_manifest
        profile = self.profiles[task].data['profile']
        try:
            with tempfile.TemporaryDirectory(prefix='d9-validation-') as temporary:
                frozen = Path(temporary) / 'frozen'
                receipt = freeze_tree(artifact, frozen)  # no old contract identity minted
                # The ephemeral safety copy is not an accepted artifact. Avoid
                # the legacy receipt path resolving a runtime contract identity.
                (frozen / "freeze_receipt.json").unlink()
                validate_manifest(frozen, profile)
                return ValidationResult(True, (), tuple(FileIdentity(f['path'], f['sha256']) for f in receipt['files']))
        except (ImportError, FileNotFoundError) as exc:
            raise PreparationBlocked(f'{task}: original validator dependency missing: {exc}') from exc
        except (ValueError, OSError, UnicodeError) as exc:
            return ValidationResult(False, (str(exc),), ())

    def decode_case_reports(self, task: str, records, *, cleanup_confirmed: bool) -> dict:
        """Maintainer fixture conversion, not a trustworthy runtime receipt decoder.

        The caller supplies trusted outer-controller reports. The shared runtime
        still must verify their origin, frozen artifact and per-case identities.
        Original case conversion and arithmetic/group aggregation are reused.
        """
        self._task(task)
        self._verify_helpers(('wave1_lifecycle', 'd9_shared', 'policy_runner', 'subgoal_scoring'))
        from caesrbench.tasks.c3_common.wave1_lifecycle import case_result
        from caesrbench.tasks.c3_common.d9_shared import aggregate
        cases = self._task(task)['final_cases']
        development = self._task(task)['development_cases']
        records = deepcopy(list(records))
        canonical = []
        for r in records:
            if not isinstance(r, dict):
                raise ContractError('Original case report must be an object')
            infrastructure = bool(r.get('infrastructure_error')) or r.get('status') in ('infrastructure_error','simulator_failure','transport_error')
            terminal = r.get('terminal')
            scores = {}
            if infrastructure:
                status = 'infrastructure_error'
            else:
                if r.get('status') not in ('stopped', 'world_terminal', 'policy_fault', 'max_steps',
                                           'development_deadline', 'development_budget', 'user_stop'):
                    raise ContractError('Case must have a recognized original terminal status')
                if not isinstance(terminal, dict):
                    raise ContractError('Scored terminal required for every final case')
                score = terminal.get('score')
                if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100:
                    raise ContractError('Finite original 0..100 score required')
                if type(terminal.get('success')) is not bool:
                    raise ContractError('Explicit success state required')
                scores = {'score': {'value': score, 'unit': 'points_0_100'}}
                status = 'evaluated' if terminal['success'] else 'task_failed'
            canonical.append(CaseReport.from_dict(dict(task_id=task, case_id=r.get('case'),
                status=status, scores=scores, cleanup_confirmed=cleanup_confirmed,
                raw_report=r, evidence=[])))
        gate = gate_cases(task_id=task, expected_case_ids=cases, reports=canonical)
        if not gate.score_eligible:
            raise ContractError(f"D9 case result gate rejected evidence: {gate.data['issues']}")
        # Original aggregation additionally requires the task's declared order.
        if [r['case'] for r in records] != cases:
            raise ContractError('Final case order differs from original task authority')
        rows = [case_result(r, horizon=ACTION_LIMITS[task]) for r in records]
        result = aggregate(self.profiles[task].data['profile'], rows, cases, development)
        return dict(task_id=task, reward=result['score'], score_unit='points_0_100',
                    raw_result=result, case_gate=gate.data, cleanup_confirmed=True, runtime_verified=False)

    def post_submit_stages(self, *args, **kwargs):
        raise PreparationBlocked('D9 policy execution SPI is not open: paired sessions, trusted freeze/acceptance and case deadlines required')
