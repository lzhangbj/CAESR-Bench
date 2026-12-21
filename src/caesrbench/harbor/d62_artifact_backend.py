"""Full original D6.2 case mapping through actual finite ArtifactJob stages."""

from .artifact_backend import _plain,controller_code_identity
from .c2_ordinary_backend import OrdinaryFactory
from .d62_artifact_runtime import D62ArtifactRuntime,selected_profile
from .c2_ordinary_resources import resource_revision
from .schema import ContractError,digest
from .scheduling import SchedulingScope

CASES=('test_H1_a','test_H1_b','test_H2_a','test_H2_b','test_L1_a','test_L1_b',
       'test_L2_a','test_L2_b','test_S1_a','test_S1_b','test_S2_a','test_S2_b')


class D62ArtifactFactory(OrdinaryFactory):
    def __init__(self,runtime,*,binding,profile,invocations,case_ids,launch_check,scheduling,
                 creation_ledger,transport_factory=None,continuation=None):
        if type(runtime) is not D62ArtifactRuntime or not callable(launch_check):
            raise ContractError('Exact D6.2 runtime and independent launch gate required')
        manifest=runtime.verify(full=False)
        if (binding.task_id!='D6.2' or profile.sha256!=selected_profile(revision=resource_revision(profile)).sha256
                or manifest['profile_sha256']!=profile.sha256 or tuple(binding.case_ids)!=CASES):
            raise ContractError('Complete original D6.2 case/profile identity required')
        if not case_ids or len(set(case_ids))!=len(case_ids) or not set(case_ids)<=set(CASES):
            raise ContractError('Exact selected original D6.2 cases required')
        if continuation is not None:
            from .artifact_development_backend import ArtifactDevelopmentContinuation
            if type(continuation) is not ArtifactDevelopmentContinuation:
                raise ContractError('Exact current accepted/released development continuation required')
            continuation.verify_for(binding=binding,profile=profile,case_ids=case_ids,runtime=runtime,
                scheduling=scheduling,creation_ledger=creation_ledger,post_units=2*len(case_ids))
        if (type(scheduling) is not SchedulingScope or scheduling.data['max_attempts']!=1
                or scheduling.data['units']!=2*len(case_ids)+(1 if continuation is not None else 0)):
            raise ContractError('Exact finite D6.2 execution/judge creation scope required')
        self.invocations={(i.case_key,i.stage_id):i for i in invocations}
        if len(self.invocations)!=len(invocations) or set(self.invocations)!={(c,s) for c in CASES for s in ('execution','judge')}:
            raise ContractError('Original full D6.2 commands required even for selected-case scope')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.case_ids=tuple(case_ids);self.launch_check=launch_check;self.scheduling=scheduling
        self.creation_ledger=_plain(creation_ledger);self.creation_budget=None
        self.continuation=continuation;self.capture_bytes=None;self.transport_factory=transport_factory
        self.controller_sha=digest(controller_code_identity()) if transport_factory is None else None
        from .artifact_groups import invocation_data
        self.backend_id='native-d62-artifact-v1:'+digest(dict(runtime=runtime.identity,binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,selected_cases=list(case_ids),scheduling=scheduling.data,
            creation_ledger=str(self.creation_ledger),controller_code_sha256=self.controller_sha,
            scientific_capture_bytes=None,recording_transport=transport_factory is not None,
            invocations=[dict(stage_id=i.stage_id,case_id=i.case_key,**invocation_data(i)) for i in invocations],
            continuation=continuation.identity() if continuation is not None else None))

    def __call__(self,request):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id,request.invocation.stage_id))!=request.invocation):
            raise ContractError('D6.2 request differs from admitted original case/stage')
        return D62ArtifactBackend(request,self)


from .c2_cpu_backend import CPUArtifactBackend as D62ArtifactBackend
