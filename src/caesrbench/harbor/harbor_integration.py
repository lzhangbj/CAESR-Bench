"""Trusted artifact jobs and a thin bridge to the original D2 implementation.

No Harbor import, launch side effect, inferred backend, or new scoring rule.
"""
from dataclasses import dataclass
import inspect
import json
from pathlib import Path

from .artifact import ArtifactRegistry, invocation_plan
from .schema import ContractError, digest


class D2ArtifactBridge:
    """Adapt the task's typed API; preserve its validator, command and decoder."""
    def __init__(self, adapter, accepted, development):
        from .tasks.d2_artifact import D2ArtifactAdapter
        if not isinstance(adapter, D2ArtifactAdapter):
            raise ContractError('Original D2ArtifactAdapter required')
        self.adapter, self.accepted, self.development = adapter, accepted, development

    def post_submit_stages(self, binding, accepted):
        if accepted != self.accepted.verify():
            raise ContractError('D2 acceptance Mapping changed')
        self.development.verify(binding,self.accepted)
        return self.adapter.post_submit_stages(binding,accepted)

    def decode_result(self, binding, reports, lifecycle_receipt):
        if (lifecycle_receipt.get('binding_sha256') != binding.sha256
                or lifecycle_receipt.get('accepted_receipt_sha256') != self.accepted.receipt_sha256):
            raise ContractError('D2 decoder lifecycle identity mismatch')
        return self.adapter.decode_result(binding,reports,lifecycle_receipt)


@dataclass(frozen=True)
class ArtifactJob:
    """Returned only by an explicitly trusted, side-effect-free provider.

    Providers construct registrations and exact existing receipts. They must not
    allocate resources or generate a fresh admission during verification.
    """
    registry: ArtifactRegistry
    binding: object
    package_root: Path
    accepted: object
    development: object
    controls: object
    admission: object
    case_chain_slots: int = 1
    launch_gate: object = None

    def identity(self):
        registration = self.registry.resolve(self.binding)
        self.binding.verify(self.package_root, registration.profile)
        self.accepted.verify()
        self.development.verify(self.binding, self.accepted)
        self.admission.validate(self.binding, registration.profile, self.controls)
        plan = invocation_plan(registration, self.accepted)
        sha = digest(plan)
        if registration.execution_resume is not None:
            registration.execution_resume.verify(binding=self.binding,profile=registration.profile,accepted=self.accepted,
                development=self.development,controls=self.controls,plan=plan,admission=self.admission,
                runtime=registration.resume_runtime_identity)
        if (sha != self.admission.data['invocation_sha256']
                or self.case_chain_slots != self.admission.data['case_chain_slots']
                or registration.backend_id != self.admission.data['backend_id']
                or registration.scope != self.admission.data['scope']):
            raise ContractError('Artifact job differs from admitted plan')
        return dict(binding_sha256=self.binding.sha256,
            profile_sha256=registration.profile.sha256,
            accepted_receipt_sha256=self.accepted.receipt_sha256,
            development_sha256=digest(self.development.cleanup),
            admission_sha256=self.admission.sha256, invocation_sha256=sha,
            selected_case_ids=list(self.admission.selected_case_ids),
            scope=registration.scope, backend_id=registration.backend_id,
            case_chain_slots=self.case_chain_slots,
            **({'execution_resume':registration.execution_resume.identity} if registration.execution_resume is not None else {}))


class EntryLaunchGate:
    """Native provider remains inert until the executing entry binds its check."""
    def __init__(self): self._check = None
    def arm(self, check):
        if self._check is not None or not callable(check):
            raise ContractError('Entry gate may be armed once with an explicit check')
        self._check = check
    def __call__(self):
        if self._check is None:
            raise ContractError('Native provider requires executing Harbor entry approval')
        result = self._check()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise ContractError('Native entry launch check must be synchronous')
        if result is not None and result is not True:
            raise ContractError('Native entry launch denied')
        return True


def job_inputs(config):
    """Exact portable input schema shared with task-specific trusted providers."""
    from .schema import TaskBinding, TaskProfile
    from .lifecycle import AcceptedArtifact, TransferProtection
    from .pipeline import ControlLimits, ReleasedDevelopment
    from .artifact_admission import ArtifactAdmission
    required = {'schema', 'package_root', 'binding', 'profile', 'accepted',
                'development', 'controls', 'admission', 'runtime'}
    if set(config) not in (required,required|{'resume'}) or config['schema'] != 'harbor-artifact-provider-v1':
        raise ContractError('Exact artifact provider configuration required')
    binding, profile = TaskBinding.from_dict(config['binding']), TaskProfile.from_dict(config['profile'])
    if 'resume' in config and binding.task_id not in ('D4.1','D4.2'):
        raise ContractError('Completed execution resume is only supported for D4.1/D4.2')
    accepted = AcceptedArtifact(Path(config['accepted']['directory']), config['accepted']['receipt_sha256'])
    development = ReleasedDevelopment(**config['development'])
    controls = dict(config['controls'])
    controls['transfer'] = TransferProtection(**controls['transfer'])
    return (binding, profile, accepted, development, ControlLimits(**controls),
            ArtifactAdmission(json.dumps(config['admission'])))

