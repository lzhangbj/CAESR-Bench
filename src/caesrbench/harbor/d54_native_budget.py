"""One pure D54 post envelope, shared by Harbor verifier and native parent.

Callers first verify the actual job/factory installation. This function checks
the exact admitted controls/layout and counts process stops separately from
resource releases; it never authorizes allocation or changes activity clocks.
"""
from .d5_time_policy import EXECUTION_SECONDS
from .artifact_admission import ArtifactAdmission
from .pipeline import ControlLimits
from .schema import ContractError


def components(factory):
    from .d54_native_backend import D54Factory
    if (type(factory) is not D54Factory or type(factory.controls) is not ControlLimits
            or type(factory.admission) is not ArtifactAdmission or factory.binding.task_id!='D5.4'
            or type(factory.process_stop_seconds) is not int or factory.process_stop_seconds!=120
            or factory.controls.cleanup_seconds!=120 or factory.recording_only):
        raise ContractError('Exact admitted D54 native controls and separate120s process stop required')
    factory.admission.validate(factory.binding,factory.profile,factory.controls)
    cases=factory.binding.case_ids
    stages={stage.stage_id:stage.data['active_seconds'] for stage in factory.profile.stages}
    if (len(cases)!=12 or factory.admission.selected_case_ids!=cases
            or factory.admission.data['backend_id']!=factory.backend_id
            or set(factory.invocations)!={(case,stage) for case in cases for stage in ('execution','judge')}
            or stages.get('execution')!=EXECUTION_SECONDS or stages.get('judge')!=600):
        raise ContractError('D54 original complete24-stage activity layout changed')
    return original_post_components(factory.controls)


def original_post_components(controls):
    """Pure original fixed corpus envelope; this alone grants no capability."""
    if type(controls) is not ControlLimits or controls.cleanup_seconds!=120:
        raise ContractError('Original D54 controls require independent120s resource release')
    c=controls
    result=dict(parent_start=120,execution=12*EXECUTION_SECONDS,judge=12*600,process_stop=12*120,
        queue=24*c.queue_seconds,setup=24*c.setup_seconds,transfer=24*c.transfer_seconds,
        resource_release=24*c.cleanup_seconds)
    if c.pod_create_seconds is not None:
        result['pod_creation']=24*c.pod_create_seconds
    return result


def verifier_seconds(factory):return sum(components(factory).values())
