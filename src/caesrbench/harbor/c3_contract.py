"""Static C3 execution contracts, with an explicit native-runtime context.

No task module, world, simulator, renderer or model is constructed here. Contexts
are maintainer inputs; only ``contract.public()`` belongs in the public package.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext, resolve
from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes, digest

VERSION = 'harbor-c3-contract-v1'
PROTOCOL_VERSION = 'harbor-c3-runtime-v1'
CASES = {'online': ('live_episode',), 'replay': ('fixed_scene',)}
# Exact original case identities/order from the selected D9 source inventory,
# also declared by each task's policy_eval.final_case_names(). Never normalize
# hidden/test/heldout names across tasks, and never publish them in public JSON.
POLICY_CASES = {
    'D9.1': ('dev_1','dev_2','dev_3','heldout_1','heldout_2','heldout_3'),
    'D9.2': ('dev_1','dev_2','dev_3','hidden_1','hidden_2','hidden_3'),
    'D9.3': ('dev_1','dev_2','dev_3','heldout_1','heldout_2','heldout_3'),
    'D9.4': ('dev_1','dev_2','dev_3','test_1','test_2','test_3'),
    'D9.5': ('dev_1','dev_2','dev_3','hidden_1','hidden_2','hidden_3'),
}


def original_cases(profile: TaskProfile):
    mode = profile.data['execution_mode']
    return POLICY_CASES[profile.task_id] if mode == 'policy' else CASES[mode]

RESOURCES = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
    memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'], workspace_mib=65536, runtime_mib=24576)


def check_profile(profile: TaskProfile):
    if profile.data['category'] != 'C3':
        raise ContractError('C3 profile required')
    # Pure profile audits; these modules never construct a task World.
    if profile.task_id.startswith('D7.'):
        from .tasks.d7 import check_target
        check_target(profile)
    elif profile.task_id.startswith('D8.'):
        from .tasks.d8 import audit_profile
        audit_profile(profile)
    else:
        from .tasks.d9 import audit_profile
        audit_profile(profile)
    if profile.data['case_count'] != len(original_cases(profile)):
        raise ContractError('Changed original C3 case set')


def target_contract(source: dict, profile: TaskProfile) -> dict:
    """Apply a closed set of budget/resource/protocol changes to a pinned contract."""
    check_profile(profile)
    old = deepcopy(source)
    claimed = old.pop('contract_sha256', None)
    native = ExplicitContractContext.from_dict(old)
    contract = resolve(profile.data['profile'], context=native)
    if claimed is not None and claimed != contract.digest:
        raise ContractError('Source effective contract digest mismatch')
    mode = profile.data['execution_mode']
    if contract.task_id != profile.task_id or contract.mode != {'replay': 'offline'}.get(mode, mode):
        raise ContractError('Source effective contract task/mode mismatch')
    value = deepcopy(old)
    value.update(protocol_version=PROTOCOL_VERSION, active_stage_seconds=3600,
                 final_evaluation_seconds=None if mode == 'online' else 1200)
    # D8.2 publishes wall-clock limits inside its scoring disclosure. They are
    # not physical thresholds or the independent 6000-action horizon.
    if profile.task_id == 'D8.2' and 'thresholds' in value['scoring']:
        limits = value['scoring']['thresholds']
        for key, old_value, new_value in [('active_seconds',6000,3600), ('replay_seconds',1800,1200)]:
            if limits.get(key) != old_value:
                raise ContractError('Unexpected D8.2 published wall-clock limit')
            limits[key] = new_value
    budget = value['budget']
    budget.update(active_stage_seconds=3600, final_evaluation_seconds=value['final_evaluation_seconds'],
        status='Harbor versioned execution contract; runtime qualification pending',
        cpu=16, ram_gib=32, gpu_count=1, gpu_model='NVIDIA H100 80GB HBM3',
        workspace_gib=64, runtime_staging_gib=24)
    simulator = budget.get('simulator', {})
    simulator.update(cpu=16, ram_gib=32, gpu_count=1, gpu_model='NVIDIA H100 80GB HBM3',
                     scratch_gib=64, runtime_staging_gib=24)
    budget['simulator'] = simulator
    if mode == 'policy':
        budget['policy_limits'] = dict(init_s=60.0, callback_s=10.0, lifetime_s=1200.0)
        budget['evaluation_cases_per_session'] = 1
    budget['harbor_execution'] = dict(version=VERSION,
        development_seconds=3600, final_seconds=value['final_evaluation_seconds'],
        final_scope='not_applicable' if mode == 'online' else 'all_replays' if mode == 'replay' else 'one_case_including_reset_first_frame_init_callbacks',
        reminder_elapsed_seconds=[1200, 2400, 3000], get_time=True,
        retries_extend_deadline=False, resource_enforcement_verified=False,
        stages={s.stage_id: {k: s.data[k] for k in ('kind', 'role', 'active_seconds',
            'resources', 'budget_scope', 'resource_group', 'concurrency', 'depends_on')}
            for s in profile.stages if s.data['kind'] not in {'prepare','transfer','cleanup','summary'}})
    return value


@dataclass(frozen=True)
class C3ContractContext:
    _json: str

    @classmethod
    def create(cls, source_contract: dict, profile: TaskProfile, *, source: dict,
               public_files: tuple[FileIdentity, ...] = ()):
        value = dict(version=VERSION, task_id=profile.task_id, profile_sha256=profile.sha256,
            source=deepcopy(source), source_contract=deepcopy(source_contract),
            effective_contract=target_contract(source_contract, profile),
            public_files=[dict(path=f.path, sha256=f.sha256) for f in public_files],
            profile_blockers=profile.blockers(), runtime_qualified=False)
        return cls(canonical_bytes(value).decode())

    @classmethod
    def from_dict(cls, value: dict):
        return cls(canonical_bytes(value).decode())

    @property
    def data(self):
        return json.loads(self._json)

    @property
    def sha256(self):
        return digest(self.data)

    @property
    def native(self):
        return ExplicitContractContext.from_dict(self.data['effective_contract'])

    @property
    def contract(self):
        return resolve(self.data['effective_contract']['profile'], context=self.native)

    @property
    def mode(self):
        return {'offline': 'replay'}.get(self.contract.mode, self.contract.mode)

    @property
    def case_ids(self):
        return POLICY_CASES[self.contract.task_id] if self.mode == 'policy' else CASES[self.mode]

    @property
    def development_seconds(self):
        return self.contract.active_stage_seconds

    @property
    def final_seconds(self):
        return self.contract.final_evaluation_seconds

    def verify(self, *, profile: TaskProfile, binding: TaskBinding | None = None,
               public_root: Path | None = None):
        from .verification import shared_static_result
        verify = lambda: self._verify_static(profile=profile, binding=binding, public_root=public_root)
        if public_root is None:
            return verify()
        return shared_static_result('shared.c3-context-v1',
            [str(public_root), self.sha256, profile.sha256, None if binding is None else binding.sha256], verify)

    def _verify_static(self, *, profile, binding, public_root):
        value = self.data
        expected_keys = {'version','task_id','profile_sha256','source','source_contract',
                         'effective_contract','public_files','profile_blockers','runtime_qualified'}
        if (set(value) != expected_keys or value['version'] != VERSION or
            value['task_id'] != profile.task_id or value['profile_sha256'] != profile.sha256 or
            value['runtime_qualified'] is not False or value['profile_blockers'] != profile.blockers()):
            raise ContractError('C3 context/profile identity mismatch')
        if value['effective_contract'] != target_contract(value['source_contract'], profile):
            raise ContractError('C3 effective contract changed beyond the permitted migration delta')
        files = tuple(FileIdentity(**f) for f in value['public_files'])
        if len({f.path for f in files}) != len(files):
            raise ContractError('Duplicate context public file')
        if public_root is not None:
            from .c3_public import inventory
            if inventory(public_root) != {f.path: f.sha256 for f in files}:
                raise ContractError('C3 public inventory changed')
        if binding is not None:
            binding.validate_identity(profile)
            if binding.case_ids != self.case_ids:
                raise ContractError('C3 binding case identity changed')
            paths = {f.path: f.sha256 for f in binding.public_files}
            if paths != {f'public/{f.path}': f.sha256 for f in files}:
                raise ContractError('C3 binding/public context mismatch')
            if not binding.runtime_files:
                raise ContractError('C3 requires explicit runtime identity')
