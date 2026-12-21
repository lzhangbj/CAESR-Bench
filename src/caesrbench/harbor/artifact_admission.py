"""Exact, finite maintainer-side artifact diagnostic scope.

This is not a task qualification or a credential. A cluster backend additionally
requires its trusted allocation authorizer; fixture scopes cannot select it.
No catalog flags or historical bindings are changed to admit a diagnostic.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import re
import time

from .schema import ContractError, canonical_bytes, digest


@dataclass(frozen=True)
class ArtifactAdmission:
    _json: str

    @classmethod
    def create(cls, *, binding, profile, controls, backend_id, scope,
               authorization_ref, not_before, expires_at, invocation_sha256, case_ids=None,
               acknowledged_blockers=(), case_chain_slots=1, retained_output_bytes=None):
        binding.validate_identity(profile)
        if profile.data['execution_mode'] != 'artifact':
            raise ContractError('Artifact admission cannot authorize online/replay/policy')
        if scope not in ('model_free_fixture', 'cluster_diagnostic'):
            raise ContractError('Explicit artifact diagnostic scope required')
        if type(case_chain_slots) is not int or not 1 <= case_chain_slots <= 3:
            raise ContractError('Explicit one, two or three case-chain slots required')
        if case_chain_slots == 3:
            active = [s for s in profile.stages if s.data['kind'] not in
                      ('prepare', 'development', 'transfer', 'cleanup', 'summary')]
            if not active or any(s.data['concurrency'] < 3 for s in active):
                raise ContractError('Three slots require the original profile to declare at least three for every case stage')
        if not isinstance(invocation_sha256, str) or not re.fullmatch('[0-9a-f]{64}', invocation_sha256):
            raise ContractError('Exact accepted invocation plan identity required')
        if not isinstance(backend_id, str) or not backend_id.strip():
            raise ContractError('Explicit backend identity required')
        if not isinstance(authorization_ref, str) or not authorization_ref.strip():
            raise ContractError('Explicit authorization reference required')
        for value in (not_before, expires_at):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ContractError('Finite allocation window required')
        cases = tuple(binding.case_ids if case_ids is None else case_ids)
        if not cases or len(set(cases)) != len(cases) or not set(cases) <= set(binding.case_ids):
            raise ContractError('Diagnostic cases must be an exact nonempty binding subset')
        from .allocation_policy import artifact_envelope,validate_window
        window = artifact_envelope(binding.task_id,profile,controls,cases) if controls.pod_create_seconds is not None else None
        validate_window(not_before,expires_at,window['maximum_window_seconds'] if window else 86400)
        if retained_output_bytes is None:
            retained_output_bytes = min(16 * 1024**2, controls.transfer.max_bytes)
        if (type(retained_output_bytes) is not int or retained_output_bytes <= 0
                or retained_output_bytes > controls.transfer.max_bytes
                or retained_output_bytes * len(cases) > controls.controller_storage_bytes):
            raise ContractError('Retained judge outputs exceed explicit controller storage protection')
        blockers = profile.blockers()
        if sorted(acknowledged_blockers) != sorted(blockers):
            raise ContractError('All unresolved profile evidence must be explicitly acknowledged')
        activity = {}
        for stage in profile.stages:
            if stage.data['kind'] in ('prepare', 'transfer', 'cleanup', 'summary'):
                continue  # Controller protections are bound separately, never task Pods.
            stage.resource_request()  # Unknown resources cannot be acknowledged away.
            if stage.data['active_seconds'] is None:
                raise ContractError('Unknown activity budget cannot be admitted')
            activity[stage.stage_id] = stage.data
        value = dict(schema='harbor-artifact-admission-v1', task_id=binding.task_id,
            binding_sha256=binding.sha256, profile_sha256=profile.sha256,
            official_case_ids=list(binding.case_ids), selected_case_ids=list(cases),
            controls=controls.to_dict(), activity=activity, backend_id=backend_id,
            scope=scope, authorization_ref=authorization_ref, not_before=not_before,
            expires_at=expires_at, acknowledged_blockers=blockers,
            case_chain_slots=case_chain_slots, invocation_sha256=invocation_sha256,
            retained_output_bytes=retained_output_bytes,
            diagnostic_only=True, allow_models=False)
        if window is not None:value['allocation_authorization']=window
        return cls(canonical_bytes(value).decode())

    @property
    def data(self):
        return json.loads(self._json)

    @property
    def sha256(self):
        return digest(self.data)

    @property
    def selected_case_ids(self):
        return tuple(self.data['selected_case_ids'])

    def validate(self, binding, profile, controls=None, case_id=None):
        data = self.data
        if data.get('schema') != 'harbor-artifact-admission-v1':
            raise ContractError('Unsupported artifact admission')
        # Rebuild rather than trusting a directly constructed frozen instance.
        from .lifecycle import TransferProtection
        from .pipeline import ControlLimits
        raw_controls = dict(data['controls'])
        raw_controls['transfer'] = TransferProtection(**raw_controls['transfer'])
        bound_controls = ControlLimits(**raw_controls)
        rebuilt = type(self).create(binding=binding, profile=profile, controls=bound_controls,
            backend_id=data['backend_id'], scope=data['scope'],
            authorization_ref=data['authorization_ref'], not_before=data['not_before'],
            expires_at=data['expires_at'], case_ids=data['selected_case_ids'],
            invocation_sha256=data['invocation_sha256'],
            acknowledged_blockers=data['acknowledged_blockers'], case_chain_slots=data['case_chain_slots'],
            retained_output_bytes=data['retained_output_bytes'])
        if rebuilt.data != data:
            raise ContractError('Artifact admission identity or stage resources changed')
        if controls is not None and controls != bound_controls:
            raise ContractError('Artifact admission control protections changed')
        if case_id is not None and case_id not in self.selected_case_ids:
            raise ContractError('Case outside artifact diagnostic scope')

    def check_allocation(self, *, backend_id, scope, now=None):
        data = self.data
        if data['backend_id'] != backend_id or data['scope'] != scope:
            raise ContractError('Backend identity or capability outside diagnostic scope')
        current = time.time() if now is None else now
        if not data['not_before'] <= current < data['expires_at']:
            raise ContractError('Artifact diagnostic allocation window is not active')
