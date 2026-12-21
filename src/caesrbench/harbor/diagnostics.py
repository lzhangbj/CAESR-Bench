"""Finite, identity-bound D4.1 engineering diagnostics, separate from qualification.

A plan neither changes release blockers nor authorizes a Pod. A trusted controller
issues a short-lived permit after explicit authorization and verifies input bytes
again before claiming a launch. Resource enforcement belongs to the runner: these
limits are mandatory requests, never evidence that a cgroup or quota exists.
"""
from __future__ import annotations

from dataclasses import InitVar, asdict, dataclass
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import time

from . import RUNTIME_CONTRACT_VERSION
from .d41 import validate_d41_binding
from .d41_package import PreparedD41, _validate_source
from .lifecycle import TransferProtection
from .pipeline import ControlLimits
from .schema import ContractError, TaskBinding, TaskProfile, canonical_bytes, digest, positive

GIB = 1024 ** 3
DIAGNOSTIC_SCHEMA = 'harbor-d41-diagnostic-v1'
MODES = {'single_case': 1, 'all_serial': 1, 'all_two_slots': 2}


def _activity_resources():
    return dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
        memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'],
        workspace_mib=65536, runtime_mib=24576)


@dataclass(frozen=True, eq=False)
class DiagnosticLimits:
    """Engineering protection choices; not measured or production defaults."""
    queue_seconds: int = 900
    setup_seconds: int = 1800
    transfer_seconds: int = 600
    cleanup_seconds: int = 300
    summary_seconds: int = 120
    controller_cpu: int = 8
    controller_memory_mib: int = 16384
    controller_storage_bytes: int = 512 * GIB
    transfer_max_bytes: int = 64 * GIB
    transfer_max_entries: int = 1000000
    transfer_max_metadata_bytes: int = 256 * 1024 ** 2

    pod_create_seconds: InitVar[int | None] = None

    def __post_init__(self, pod_create_seconds):
        for name, value in asdict(self).items():
            positive(value, name, integer=True)
        if pod_create_seconds is not None:
            from caesrbench.runtime.allocation_timing import validate_split
            try: validate_split(pod_create_seconds, self.queue_seconds)
            except ValueError as exc: raise ContractError(str(exc)) from exc
        object.__setattr__(self, 'pod_create_seconds', pod_create_seconds)

    @property
    def allocation_seconds(self):
        return self.queue_seconds + (self.pod_create_seconds or 0)

    def to_dict(self):
        value = asdict(self)
        if self.pod_create_seconds is not None:
            value['pod_create_seconds'] = self.pod_create_seconds
        return value

    def __eq__(self, other):
        return type(other) is type(self) and self.to_dict() == other.to_dict()

    def __hash__(self):
        return hash(canonical_bytes(self.to_dict()))

    def control_limits(self) -> ControlLimits:
        """Runner must also enforce summary_seconds and the controller quotas."""
        return ControlLimits(self.queue_seconds, self.setup_seconds, self.transfer_seconds,
            self.cleanup_seconds, self.controller_cpu, self.controller_memory_mib,
            self.controller_storage_bytes, TransferProtection(self.transfer_max_bytes,
                self.transfer_max_entries, self.transfer_max_metadata_bytes),
            pod_create_seconds=self.pod_create_seconds)


@dataclass(frozen=True)
class DiagnosticPlan:
    _json: str

    def __post_init__(self):
        value = self.data
        if (value.get('schema_version') != DIAGNOSTIC_SCHEMA or value.get('task_id') != 'D4.1'
                or value.get('runtime_contract_version') != RUNTIME_CONTRACT_VERSION
                or value.get('diagnostic_only') is not True or value.get('primary_score_allowed') is not False
                or value.get('default_action') != 'plan_only' or value.get('qualification_passed') is not False
                or value.get('observed') is not None):
            raise ContractError('Not a D4.1 diagnostic-only plan')
        mode = value.get('mode')
        if (mode not in MODES or type(value.get('case_chain_slots')) is not int
                or value.get('case_chain_slots') != MODES[mode]):
            raise ContractError('Unsupported diagnostic mode or slot count')
        original = value.get('official_case_ids')
        selected = value.get('selected_case_ids')
        if (not isinstance(original, list) or len(original) != 12
                or any(not isinstance(x, str) or not x for x in original)
                or len(set(original)) != 12 or not isinstance(selected, list)):
            raise ContractError('Diagnostic binding must preserve the original twelve cases')
        if ((mode == 'single_case' and (len(selected) != 1 or selected[0] not in original))
                or (mode != 'single_case' and selected != original)):
            raise ContractError('Diagnostic selection changes the official case set')
        DiagnosticLimits(**value['limits'])
        expected_activity = {stage: dict(resources=_activity_resources(), active_seconds=seconds)
            for stage, seconds in [('development',3600),('execution',1200),('judge',600)]}
        if value.get('activity') != expected_activity:
            raise ContractError('Diagnostic activity changes target resources or time')
        if value.get('retention') != dict(mode='rolling_case_chain',
                remove_capture_copies_before_slot_release=True, retain_case_reports_and_hash_receipts=True):
            raise ContractError('Diagnostic retention must remain within the rolling storage plan')
        for field in ('binding_sha256', 'profile_sha256', 'execution_contract_sha256'):
            _hash(value.get(field), field)
        canonical_bytes(value)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ContractError('Diagnostic plan must be an object')
        try:
            return cls(canonical_bytes(value).decode())
        except (KeyError, TypeError) as exc:
            raise ContractError('Malformed diagnostic plan') from exc

    @property
    def data(self):
        return json.loads(self._json)

    @property
    def sha256(self):
        return digest(self.data)

    @property
    def limits(self):
        return DiagnosticLimits(**self.data['limits'])

    @property
    def selected_case_ids(self):
        return tuple(self.data['selected_case_ids'])

    @property
    def case_chain_slots(self):
        return self.data['case_chain_slots']

    def verify_inputs(self, prepared, binding, profile, package_root):
        value = self.data
        actual = make_d41_plan(prepared=prepared, binding=binding, profile=profile,
            package_root=package_root, mode=value['mode'],
            case_id=value['selected_case_ids'][0] if value['mode'] == 'single_case' else None,
            limits=self.limits)
        if actual.sha256 != self.sha256:
            raise ContractError('Diagnostic plan inputs or installation identity changed')


def _hash(value, name):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ContractError(name + ' requires a SHA-256 identity')


def _root(value):
    path = Path(value).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Diagnostic roots must not contain symlinks')
    return str(path.resolve(strict=True))


def make_d41_plan(*, prepared: PreparedD41, binding: TaskBinding, profile: TaskProfile,
                  package_root: Path, mode='single_case', case_id=None,
                  limits: DiagnosticLimits | None = None) -> DiagnosticPlan:
    """Static admission only: unresolved release/qualification evidence is retained.

    This deliberately uses validate_identity rather than validate_runtime. A new
    implementation may receive an engineering permit without prior end-to-end
    success. Complete runtime payload identity is checked here. The runner must
    reverify inputs before launch and verify installed dependencies, actual
    resource protections and current cluster admission.
    """
    if not isinstance(prepared, PreparedD41) or not isinstance(binding, TaskBinding) or not isinstance(profile, TaskProfile):
        raise ContractError('Explicit prepared, binding and profile identities required')
    if mode not in MODES:
        raise ContractError('Unsupported diagnostic mode')
    limits = limits or DiagnosticLimits()
    if not isinstance(limits, DiagnosticLimits):
        raise ContractError('Explicit diagnostic limits required')
    prepared.verify()
    runtime_check = _validate_source(prepared.source_root, verify_runtime_payload=True)
    if runtime_check['missing_runtime']:
        raise ContractError('Diagnostic runtime payload is incomplete')
    binding.validate_identity(profile)
    binding.verify(Path(package_root), profile)
    validate_d41_binding(prepared, binding)
    contract = prepared.contract
    if (binding.task_id != 'D4.1' or tuple(contract['cases']) != binding.case_ids
            or len(binding.case_ids) != 12 or contract['execution']['profile_sha256'] != profile.sha256):
        raise ContractError('Diagnostic source/profile/original twelve-case identity mismatch')
    if mode == 'single_case':
        if case_id not in binding.case_ids:
            raise ContractError('Single-case diagnostic requires an explicit bound case ID')
        selected = [case_id]
    else:
        if case_id is not None:
            raise ContractError('Full diagnostic modes do not accept a case override')
        selected = list(binding.case_ids)
    activity = {}
    for stage_id, kind, seconds in [('development', 'development', 3600),
                                    ('execution', 'simulator', 1200), ('judge', 'judge', 600)]:
        stages = [s.data for s in profile.stages if s.stage_id == stage_id]
        expected = _activity_resources()
        if len(stages) != 1 or stages[0]['resources'] != expected or stages[0]['active_seconds'] != seconds:
            raise ContractError('Diagnostic activity must preserve the selected D4.1 target resources/time')
        if stage_id != 'execution' and stages[0]['kind'] != kind:
            raise ContractError('Unexpected diagnostic stage kind')
        if stage_id == 'execution' and stages[0]['kind'] not in ('simulator', 'capture'):
            raise ContractError('Unexpected diagnostic execution kind')
        activity[stage_id] = dict(resources=expected, active_seconds=seconds)
    value = dict(schema_version=DIAGNOSTIC_SCHEMA, runtime_contract_version=RUNTIME_CONTRACT_VERSION,
        task_id='D4.1', diagnostic_only=True, primary_score_allowed=False,
        default_action='plan_only', mode=mode, case_chain_slots=MODES[mode],
        official_case_ids=list(binding.case_ids), selected_case_ids=selected,
        binding_sha256=binding.sha256, profile_sha256=profile.sha256,
        execution_contract_sha256=hashlib.sha256(prepared.contract_path.read_bytes()).hexdigest(),
        source_commit=binding.source_commit, source_identities=contract['source'],
        roots=dict(package_root=_root(package_root), source_root=_root(prepared.source_root),
            runtime_root=_root(prepared.runtime), public_root=_root(prepared.public)),
        activity=activity, limits=limits.to_dict(),
        retention=dict(mode='rolling_case_chain', remove_capture_copies_before_slot_release=True,
            retain_case_reports_and_hash_receipts=True),
        release_state=dict(runtime_ready=contract['runtime_ready'], prepared_blockers=contract['blockers'],
            profile_blockers=profile.blockers()),
        mandatory_runtime_gates=['explicit_launch_authorization', 'permit_identity_and_expiry',
            'input_reverification', 'full_runtime_payload_identity', 'installed_dependency_identity',
            'controller_protections_active', 'independent_queue_and_setup_deadlines',
            'transfer_cleanup_summary_deadlines', 'training_pool_and_kueue_admission'],
        required_enforcement=['cpu_affinity', 'per_process_address_space_limit',
            'per_file_size_limit', 'process_tree_rss_monitor', 'workdir_storage_monitor'],
        enforcement_semantics=dict(hard_cgroup_quota=False, exclusive_cpu=False,
            monitoring_can_overshoot=True, measured_enforcement=None,
            resource_failure_classification='infrastructure_error_no_primary_score'),
        observed=None, qualification_passed=False)
    return DiagnosticPlan.from_dict(value)


@dataclass(frozen=True)
class DiagnosticPermit:
    _json: str
    signature: str

    def __post_init__(self):
        _hash(self.signature, 'Permit signature')
        canonical_bytes(self.data)

    @property
    def data(self):
        return json.loads(self._json)

    def to_dict(self):
        return dict(payload=self.data, signature=self.signature)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != {'payload', 'signature'}:
            raise ContractError('Malformed diagnostic permit')
        return cls(canonical_bytes(value['payload']).decode(), value['signature'])


class DiagnosticAuthority:
    """Per-controller signing authority. Never export the key with run artifacts.

    Claim consumption is process-local. A persistent launcher must provide its own
    durable nonce ledger; reloading a key does not establish cross-process replay
    protection. An authorization reference is maintainer provenance, not evidence
    that a model or user granted permission by possessing this object.
    """
    def __init__(self, key: bytes | None = None):
        key = secrets.token_bytes(32) if key is None else key
        if not isinstance(key, bytes) or len(key) != 32:
            raise ContractError('A private 32-byte controller key is required')
        self.__key = key
        self.__consumed = set()

    def _sign(self, payload):
        return hmac.new(self.__key, canonical_bytes(payload), hashlib.sha256).hexdigest()

    def issue(self, plan: DiagnosticPlan, *, ttl_seconds=3600, now=None,
              launch_authorized=False, authorization_ref=None):
        now = time.time() if now is None else now
        positive(now, 'issue time', zero=True)
        positive(ttl_seconds, 'permit lifetime', integer=True)
        if ttl_seconds > 86400 or type(launch_authorized) is not bool:
            raise ContractError('Diagnostic permit lifetime or launch mode invalid')
        if launch_authorized and (not isinstance(authorization_ref, str) or not authorization_ref.strip()):
            raise ContractError('A launch permit requires explicit authorization provenance')
        # Revalidate even if the plan came from a serialized external artifact.
        DiagnosticPlan.from_dict(plan.data)
        payload = dict(schema_version=DIAGNOSTIC_SCHEMA, plan_sha256=plan.sha256,
            binding_sha256=plan.data['binding_sha256'], profile_sha256=plan.data['profile_sha256'],
            nonce=secrets.token_hex(32), issued_at=now, expires_at=now+ttl_seconds,
            launch_allowed=launch_authorized, authorization_ref=authorization_ref,
            diagnostic_only=True, primary_score_allowed=False)
        return DiagnosticPermit(canonical_bytes(payload).decode(), self._sign(payload))

    def verify(self, permit: DiagnosticPermit, plan: DiagnosticPlan, *, now=None, for_launch=False):
        now = time.time() if now is None else now
        positive(now, 'verification time', zero=True)
        if not isinstance(permit, DiagnosticPermit) or not isinstance(plan, DiagnosticPlan):
            raise ContractError('Explicit diagnostic permit and plan required')
        payload = permit.data
        if not hmac.compare_digest(self._sign(payload), permit.signature):
            raise ContractError('Diagnostic permit signature mismatch')
        if (payload['plan_sha256'] != plan.sha256
                or payload['binding_sha256'] != plan.data['binding_sha256']
                or payload['profile_sha256'] != plan.data['profile_sha256']):
            raise ContractError('Diagnostic permit input/selection identity mismatch')
        if now < payload['issued_at'] or now >= payload['expires_at']:
            raise ContractError('Diagnostic permit is not active or has expired')
        if for_launch and payload['launch_allowed'] is not True:
            raise ContractError('Plan-only permit does not authorize a launch')
        return payload

    def claim_launch(self, permit: DiagnosticPermit, plan: DiagnosticPlan, *, now=None):
        payload = self.verify(permit, plan, now=now, for_launch=True)
        if payload['nonce'] in self.__consumed:
            raise ContractError('Diagnostic launch permit already consumed')
        self.__consumed.add(payload['nonce'])
        return payload
