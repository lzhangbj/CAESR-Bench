"""The same explicit D65 stop allowance for parent and both Harbor verifiers."""
from .schema import ContractError
from .d65_timeout_worker import STOP_SECONDS


def extra_seconds(job):
    from .harbor_integration import ArtifactJob
    from .development_run import DevelopmentJob
    from .artifact_development_backend import ArtifactDevelopmentFactory
    from .d65_artifact_backend import D65ArtifactFactory,CASES
    from .d65_native_runtime import D65ArtifactRuntime
    from .d65_native_profile import diagnostic_profile
    if type(job) is ArtifactJob:
        if job.binding.task_id!='D6.5':return 0
        registration=job.registry.resolve(job.binding);f=registration.backend_factory
        if type(f) is not D65ArtifactFactory or f.transport_factory is not None:return 0
        if (f.binding is not job.binding or f.runtime is None or type(f.runtime) is not D65ArtifactRuntime
                or f.process_stop_seconds!=STOP_SECONDS or f.case_ids!=job.admission.selected_case_ids
                or set(f.invocations)!={(c,s) for c in CASES for s in ('execution','judge')}
                or registration.execution_resume is not None):
            raise ContractError('D65 timeout budget differs from its exact native stage layout')
        profile=f.profile;cases=f.case_ids
    elif type(job) is DevelopmentJob:
        if job.binding.task_id!='D6.5':return 0
        f=job.backend_factory
        if type(f) is not ArtifactDevelopmentFactory or f.recording:return 0
        if (f.binding is not job.binding or type(f.post_runtime) is not D65ArtifactRuntime
                or f.case_ids!=job.case_ids or f.post_template_id!=job.post_backend_id):
            raise ContractError('D65 timeout budget differs from genuine development recipe')
        profile=f.profile;cases=f.case_ids
    else:return 0
    # The explicit resource revision has a separately reviewed 300-second
    # resource cleanup control. Both paths retain the original 30-second
    # process stop allowance, exact ordered cases, and finite parent envelope.
    revision = profile.data.get('execution_resource_revision')
    from .tasks.d6_resources import REVISION
    if revision not in (None, REVISION):
        raise ContractError('Unknown D65 timeout resource revision')
    cleanup_seconds = 120 if revision is None else 300
    if (profile.sha256!=diagnostic_profile(revision=revision).sha256 or not cases
            or tuple(cases)!=tuple(c for c in CASES if c in cases)
            or len(set(cases))!=len(cases) or job.controls.cleanup_seconds!=cleanup_seconds):
        raise ContractError('D65 original profile/cases/resource cleanup changed')
    return len(cases)*STOP_SECONDS
