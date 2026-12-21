"""Exact original D6.5 case factory for the shared native ArtifactJob pipeline."""
from .artifact_backend import _plain,controller_code_identity
from .c2_ordinary_backend import OrdinaryFactory
from .c2_cpu_backend import CPUArtifactBackend
from .d65_cpu_inner import original_arguments
from .d65_native_profile import diagnostic_profile
from .d65_native_runtime import D65ArtifactRuntime
from .c2_ordinary_resources import resource_revision
from .schema import ContractError,digest
from .scheduling import SchedulingScope

CASES=tuple('N'+str(i) for i in range(1,7))+tuple('C'+str(i) for i in range(1,7))


def supports_inner_isolation(registration):
    """Exact authored native capability, never a registration boolean."""
    from .artifact import ArtifactRegistration
    from .d65_native_runtime import extension_identity
    if type(registration) is not ArtifactRegistration:
        return False
    factory=registration.backend_factory
    if (type(factory) is not D65ArtifactFactory or factory.transport_factory is not None
            or factory.controller_sha is None):
        return False
    if (factory.binding!=registration.binding or factory.profile.sha256!=registration.profile.sha256
            or registration.profile.sha256!=diagnostic_profile(revision=resource_revision(registration.profile)).sha256
            or registration.backend_id!=factory.backend_id or type(factory.runtime) is not D65ArtifactRuntime
            or tuple(factory.binding.case_ids)!=CASES
            or set(factory.invocations)!={(c,s) for c in CASES for s in ('execution','judge')}):
        raise ContractError('D65 inner isolation factory/binding/profile mapping changed')
    manifest=factory.runtime.verify(full=False)
    if (manifest.get('task_id')!='D6.5' or manifest.get('profile_sha256')!=factory.profile.sha256
            or manifest.get('task_extension')!=extension_identity(revision=resource_revision(factory.profile))):
        raise ContractError('D65 inner isolation runtime/extension changed')
    for case in CASES:
        invocation=factory.invocations[(case,'execution')]
        if (invocation.case_key!=case or invocation.stage_id!='execution'
                or original_arguments(list(invocation.argv))!='/public/cases/'+case+'/inputs.json'):
            raise ContractError('D65 inner isolation original command changed')
    factory.verify_controller()
    return True


class D65ArtifactFactory(OrdinaryFactory):
    """No arbitrary runtime callback, new ledger, or reordered final corpus."""
    def __init__(self,runtime,*,binding,profile,invocations,case_ids,launch_check,scheduling,
                 creation_ledger,transport_factory=None,continuation=None):
        if type(runtime) is not D65ArtifactRuntime or not callable(launch_check):
            raise ContractError('Exact D65 runtime and independent launch gate required')
        manifest=runtime.verify(full=False)
        if (binding.task_id!='D6.5' or profile.sha256!=diagnostic_profile(revision=resource_revision(profile)).sha256
                or manifest['profile_sha256']!=profile.sha256 or tuple(binding.case_ids)!=CASES):
            raise ContractError('Complete original D65 case/profile identity required')
        if (not case_ids or len(set(case_ids))!=len(case_ids)
                or tuple(case_ids)!=tuple(c for c in CASES if c in case_ids)):
            raise ContractError('Selected D65 cases must retain original corpus order')
        if continuation is not None:
            from .artifact_development_backend import ArtifactDevelopmentContinuation
            if type(continuation) is not ArtifactDevelopmentContinuation:
                raise ContractError('Exact accepted/released current development continuation required')
            continuation.verify_for(binding=binding,profile=profile,case_ids=case_ids,runtime=runtime,
                scheduling=scheduling,creation_ledger=creation_ledger,post_units=2*len(case_ids))
        if (type(scheduling) is not SchedulingScope or scheduling.data['max_attempts']!=1
                or scheduling.data['units']!=2*len(case_ids)+(1 if continuation is not None else 0)):
            raise ContractError('D65 requires one original finite stage creation ledger')
        self.invocations={(i.case_key,i.stage_id):i for i in invocations}
        if (len(self.invocations)!=len(invocations)
                or set(self.invocations)!={(c,s) for c in CASES for s in ('execution','judge')}):
            raise ContractError('Complete original D65 twelve-pair mapping required')
        for case in CASES:
            expected='/public/cases/'+case+'/inputs.json'
            if original_arguments(list(self.invocations[(case,'execution')].argv))!=expected:
                raise ContractError('D65 execution does not use its exact public review controls')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.case_ids=tuple(case_ids);self.launch_check=launch_check;self.scheduling=scheduling
        self.creation_ledger=_plain(creation_ledger);self.creation_budget=None
        self.continuation=continuation;self.capture_bytes=None;self.transport_factory=transport_factory
        self.process_stop_seconds=30 if transport_factory is None else 0
        self.controller_sha=digest(controller_code_identity()) if transport_factory is None else None
        from .artifact_groups import invocation_data
        self.backend_id='native-d65-artifact-v1:'+digest(dict(runtime=runtime.identity,
            binding_sha256=binding.sha256,profile_sha256=profile.sha256,selected_cases=list(case_ids),
            scheduling=scheduling.data,creation_ledger=str(self.creation_ledger),
            controller_code_sha256=self.controller_sha,scientific_capture_bytes=None,
            recording_transport=transport_factory is not None,
            **({"process_stop_seconds":30} if transport_factory is None else {}),
            invocations=[dict(stage_id=i.stage_id,case_id=i.case_key,**invocation_data(i)) for i in invocations],
            continuation=continuation.identity() if continuation is not None else None))

    def verify_controller(self):
        if self.process_stop_seconds!=(30 if self.transport_factory is None else 0):
            raise ContractError("D65 separate process-stop protection changed")
        super().verify_controller()

    def __call__(self,request):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id,request.invocation.stage_id))!=request.invocation):
            raise ContractError('D65 request differs from admitted original case/stage')
        if self.transport_factory is None and request.invocation.stage_id=="execution":
            from .d65_timeout_backend import D65CompletionBackend
            return D65CompletionBackend(request,self)
        return CPUArtifactBackend(request,self)
