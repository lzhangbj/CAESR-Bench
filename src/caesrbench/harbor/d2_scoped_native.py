"""Versioned, finite standalone D2.2–D2.5 judge allocation.

The original adapter, projection, provisioning and scoring stay unchanged.
Registration is inert and may be used before constructing an admission.
"""
from pathlib import Path

from .artifact import ArtifactRegistration, ArtifactRegistry
from .artifact_admission import ArtifactAdmission
from .artifact_backend import ArtifactBackend, NativeTransport, RuntimeBundle, _plain, controller_code_identity
from .c1_native_backend import C1NativeTransport
from .harbor_integration import ArtifactJob, D2ArtifactBridge, EntryLaunchGate, job_inputs
from .schema import ContractError, FileIdentity, canonical_bytes, digest
from .scheduling import SchedulingScope, PodCreationBudget

SCHEMA = 'harbor-d2-scoped-native-provider-v1'


def judge_envelope(profile, controls, case_ids):
    from .allocation_policy import authorization_envelope
    from .d2_native_runtime import TASKS
    post = [s for s in profile.stages if s.data['kind'] not in
            ('prepare', 'development', 'transfer', 'cleanup', 'summary')]
    if (profile.task_id not in TASKS or len(post) != 1 or post[0].stage_id != 'judge'
            or controls.pod_create_seconds is None):
        raise ContractError('Split standalone D2 judge plan required')
    return authorization_envelope(controls, allocation_units=len(case_ids),
        activity_seconds=len(case_ids)*post[0].data['active_seconds'], transfer_units=len(case_ids))


class D2ScopedAdmission(ArtifactAdmission):
    """Original admission checks with a versioned judge-only allocation scope.

    Inherited validate rebuilds via type(self).create, including this exact
    envelope and discriminator. The old base validator rejects these bytes.
    """
    @classmethod
    def create(cls, **kwargs):
        base = ArtifactAdmission.create(**kwargs)
        value = base.data
        if value['scope'] != 'cluster_diagnostic' or value['case_chain_slots'] != 1:
            raise ContractError('Standalone D2 requires a serial diagnostic admission')
        envelope = judge_envelope(kwargs['profile'], kwargs['controls'], base.selected_case_ids)
        from .allocation_policy import validate_window
        validate_window(value['not_before'], value['expires_at'], envelope['maximum_window_seconds'])
        value.update(allocation_scope='standalone-d2-judge-v1', allocation_authorization=envelope)
        return cls(canonical_bytes(value).decode())


class D2ScopedTransport(NativeTransport):
    # Only allocation is shared; retain the original D2 setup/execute/collect.
    def __init__(self, request, runtime, profile, *, scheduling, creation_budget):
        super().__init__(request, runtime, profile)
        self.scheduling, self.creation_budget = scheduling, creation_budget
    allocate = C1NativeTransport.allocate


class D2ScopedBackend(ArtifactBackend):
    async def _authorize(self):
        if self._allocation_check is None:
            raise ContractError('Scoped D2 requires the shared allocation guard')
        return await super()._authorize()


class D2ScopedFactory:
    def __init__(self, *, runtime, binding, profile, invocations, case_ids, controls,
                 scheduling, creation_ledger, gate):
        from .d2_native_runtime import KIND, TASKS
        from .artifact_groups import invocation_data
        if type(runtime) is not RuntimeBundle or runtime.kind != KIND or binding.task_id not in TASKS:
            raise ContractError('Scoped D2 requires its original offline judge runtime')
        manifest = runtime.verify(full=False)
        if manifest.get('task_id') != binding.task_id or manifest.get('profile_sha256') != profile.sha256:
            raise ContractError('Scoped D2 runtime/profile mismatch')
        cases = tuple(case_ids)
        if not cases or len(set(cases)) != len(cases) or not set(cases) <= set(binding.case_ids):
            raise ContractError('Exact D2 case subset required')
        invocations = tuple(invocations)
        if len(invocations) != 1 or invocations[0].stage_id != 'judge':
            raise ContractError('Standalone D2 admits exactly one judge stage')
        if type(scheduling) is not SchedulingScope:
            raise ContractError('Explicit D2 scheduling scope required')
        SchedulingScope.from_dict(scheduling.data)
        if scheduling.data['units'] != len(cases) or scheduling.data['max_attempts'] != 1:
            raise ContractError('D2 requires one finite Pod creation per selected judge case')
        if controls.pod_create_seconds is None or not callable(gate):
            raise ContractError('Split allocation controls and launch gate required')
        self.runtime, self.binding, self.profile = runtime, binding, profile
        self.invocations, self.case_ids, self.controls = invocations, cases, controls
        self.scheduling, self.creation_ledger = scheduling, _plain(creation_ledger)
        self.launch_check, self.creation_budget = gate, None
        self.controller_sha = digest(controller_code_identity())
        self.allocation_authorization = judge_envelope(profile, controls, cases)
        self.backend_id = 'native-d2-scoped-v1:' + digest(dict(runtime=runtime.identity,
            binding_sha256=binding.sha256, profile_sha256=profile.sha256, case_ids=list(cases),
            invocations=[dict(stage_id=i.stage_id, case_id=i.case_key, **invocation_data(i))
                         for i in invocations], scheduling=scheduling.data,
            creation_ledger=str(self.creation_ledger), controller_code_sha256=self.controller_sha,
            allocation_authorization=self.allocation_authorization))

    def verify_controller(self):
        if digest(controller_code_identity()) != self.controller_sha:
            raise ContractError('Scoped D2 controller installation changed')

    def budget(self):
        if self.creation_budget is None:
            self.creation_budget = PodCreationBudget(self.scheduling, ledger_path=self.creation_ledger)
        return self.creation_budget

    def transport(self, request, runtime, profile):
        return D2ScopedTransport(request, runtime, profile,
            scheduling=self.scheduling, creation_budget=self.budget())

    def __call__(self, request):
        if (request.binding != self.binding or request.profile.sha256 != self.profile.sha256
                or request.case_id not in self.case_ids or request.invocation not in self.invocations
                or request.controls != self.controls):
            raise ContractError('Scoped D2 request differs from admitted plan')
        return D2ScopedBackend(request, self.runtime, self.launch_check,
            transport_factory=self.transport, controller_check=self.verify_controller)


def registration(*, binding, profile, package_root, accepted, development, runtime,
                 controls, scheduling, creation_ledger, case_ids, gate):
    """Build a native registration; use its backend_id/plan to issue admission."""
    from .tasks.d2_artifact import D2ArtifactAdapter
    adapter = D2ArtifactBridge(D2ArtifactAdapter(Path(package_root), (binding,),
        profiles={binding.task_id: profile}), accepted, development)
    factory = D2ScopedFactory(runtime=runtime, binding=binding, profile=profile,
        invocations=adapter.post_submit_stages(binding, accepted.verify()), case_ids=case_ids,
        controls=controls, scheduling=scheduling, creation_ledger=creation_ledger, gate=gate)
    return ArtifactRegistration(binding, profile, adapter, factory.backend_id, factory,
        'cluster_diagnostic', {'judge': ('report.json',)}, gate)


def provider(config):
    required = {'schema', 'package_root', 'binding', 'profile', 'accepted', 'development',
                'controls', 'admission', 'runtime', 'scheduling', 'creation_ledger'}
    if set(config) != required or config['schema'] != SCHEMA:
        raise ContractError('Exact scoped D2 provider configuration required')
    base = {k: v for k, v in config.items() if k not in ('scheduling', 'creation_ledger')}
    base['schema'] = 'harbor-artifact-provider-v1'
    binding, profile, accepted, development, controls, admission = job_inputs(base)
    admission = D2ScopedAdmission(canonical_bytes(config['admission']).decode())
    if (admission.data.get('allocation_scope') != 'standalone-d2-judge-v1'
            or admission.data['scope'] != 'cluster_diagnostic' or admission.data['case_chain_slots'] != 1):
        raise ContractError('Standalone D2 requires a serial diagnostic admission')
    descriptor = config['runtime']
    if set(descriptor) != {'root', 'manifest', 'kind'}:
        raise ContractError('Exact runtime descriptor required')
    runtime = RuntimeBundle(Path(descriptor['root']), FileIdentity(**descriptor['manifest']), descriptor['kind'])
    runtime.verify()
    gate = EntryLaunchGate()
    row = registration(binding=binding, profile=profile, package_root=config['package_root'],
        accepted=accepted, development=development, controls=controls, runtime=runtime,
        scheduling=SchedulingScope.from_dict(config['scheduling']), creation_ledger=config['creation_ledger'],
        case_ids=admission.selected_case_ids, gate=gate)
    if admission.data.get('allocation_authorization') != row.backend_factory.allocation_authorization:
        raise ContractError('Scoped D2 admission allocation plan differs from factory')
    from .allocation_policy import validate_window
    validate_window(admission.data['not_before'], admission.data['expires_at'],
        row.backend_factory.allocation_authorization['maximum_window_seconds'])
    registry = ArtifactRegistry()
    registry.register(row)
    job = ArtifactJob(registry, binding, Path(config['package_root']), accepted, development,
        controls, admission, 1, gate)
    job.identity()
    return job
