"""Identity-bound development allowance plus unchanged original post stages."""
from .d5_time_policy import EXECUTION_SECONDS
from .d54_native_budget import original_post_components
from .schema import ContractError


def development_seconds(diagnostic=None):
    if diagnostic is None:return 3600
    if type(diagnostic) is not int or not 1<=diagnostic<=1800:
        raise ContractError('Explicit D54 diagnostic development seconds must be an integer in 1..1800')
    return diagnostic


def components(factory):
    from .d54_development_backend import D54DevelopmentFactory
    if (type(factory) is not D54DevelopmentFactory or factory.binding.task_id!='D5.4'
            or len(factory.case_ids)!=12 or factory.case_ids!=factory.binding.case_ids
            or factory.scheduling.data['units']!=25 or factory.scheduling.data['max_attempts']!=1
            or factory.process_stop_seconds!=120 or factory.recipe.data['development_seconds']!=development_seconds(factory.recipe.data.get('diagnostic_development_seconds'))
            or {s.stage_id:s.data['active_seconds'] for s in factory.profile.stages if s.data['active_seconds'] is not None}!=dict(development=3600,execution=EXECUTION_SECONDS,judge=600)):
        raise ContractError('Exact D54 original development plus24 post-stage envelope required')
    c=factory.controls
    result=dict(development=factory.development_seconds,development_queue=c.queue_seconds,development_setup=c.setup_seconds,
        development_transfer=c.transfer_seconds,development_resource_release=c.cleanup_seconds,
        **{'post_'+k:v for k,v in original_post_components(c).items()})
    if c.pod_create_seconds is not None:
        result['development_pod_creation']=c.pod_create_seconds
    return result


def verifier_seconds(factory):
    # Development itself is the Harbor agent phase. Its verifier only performs
    # the authenticated parent handoff and the same complete original post job.
    components(factory)
    return sum(original_post_components(factory.controls).values())


def parent_seconds(factory):return sum(components(factory).values())+factory.summary_seconds
