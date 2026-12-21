"""Finite allocation authorization envelopes; never renew an active deadline.

Legacy identities retain their 24-hour cap. Split allocation declarations bind
an exact resource-plan envelope plus one fixed issuance-to-launch allowance.
Actual supervisors still require the remaining grant to cover their full run.
"""
import math

from .schema import ContractError

LEGACY_WINDOW_SECONDS = 86400
ISSUANCE_ALLOWANCE_SECONDS = 3600
DEFAULT_POD_CREATE_SECONDS = 900
DEFAULT_QUEUE_SECONDS = 86400
SCHEMA = 'harbor-allocation-authorization-v1'


def _count(value, name, *, positive=False):
    if type(value) is not int or value < (1 if positive else 0):
        raise ContractError('Explicit finite integer '+name+' required')
    return value


def authorization_envelope(controls, *, allocation_units, activity_seconds,
                           transfer_units, summary_seconds=120,
                           startup_seconds=120, extra_seconds=0, setup_units=None, cleanup_units=None):
    from .pipeline import ControlLimits
    if type(controls) is not ControlLimits:
        raise ContractError('Exact allocation controls required')
    setup_units=allocation_units if setup_units is None else setup_units
    cleanup_units=allocation_units if cleanup_units is None else cleanup_units
    plan = dict(setup_units=_count(setup_units,'setup units'),cleanup_units=_count(cleanup_units,'cleanup units'),allocation_units=_count(allocation_units,'allocation units',positive=True),
        activity_seconds=_count(activity_seconds,'activity seconds'),
        transfer_units=_count(transfer_units,'transfer units'),
        summary_seconds=_count(summary_seconds,'summary seconds'),
        startup_seconds=_count(startup_seconds,'startup seconds'),
        extra_seconds=_count(extra_seconds,'extra seconds'))
    parent = (startup_seconds+activity_seconds+extra_seconds+summary_seconds
        + allocation_units*controls.allocation_seconds+setup_units*controls.setup_seconds+cleanup_units*controls.cleanup_seconds
        + transfer_units*controls.transfer_seconds)
    split = controls.pod_create_seconds is not None
    allowance = ISSUANCE_ALLOWANCE_SECONDS if split else 0
    return dict(schema=SCHEMA,controls=controls.to_dict(),plan=plan,
        parent_envelope_seconds=parent,issuance_allowance_seconds=allowance,
        maximum_window_seconds=max(LEGACY_WINDOW_SECONDS,parent+allowance) if split else LEGACY_WINDOW_SECONDS)


def authorization_window_seconds(controls, **plan):
    return authorization_envelope(controls, **plan)['maximum_window_seconds']


def verify_authorization_envelope(value):
    from .pipeline import ControlLimits
    from .lifecycle import TransferProtection
    try:
        row=dict(value['controls']);row['transfer']=TransferProtection(**row['transfer'])
        controls=ControlLimits(**row)
        rebuilt=authorization_envelope(controls,**value['plan'])
    except (KeyError,TypeError,ValueError) as exc:
        raise ContractError('Malformed allocation authorization envelope') from exc
    if rebuilt!=value or controls.pod_create_seconds is None:
        raise ContractError('Allocation authorization envelope changed or lacks explicit split controls')
    return rebuilt['maximum_window_seconds']


def validate_authorization_window(not_before, expires_at, controls, **plan):
    maximum=authorization_window_seconds(controls,**plan)
    validate_window(not_before,expires_at,maximum)
    return maximum


def validate_window(not_before, expires_at, maximum=LEGACY_WINDOW_SECONDS):
    if (type(maximum) is not int or maximum<=0
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in (not_before,expires_at))
            or not not_before<expires_at or expires_at-not_before>maximum):
        raise ContractError('Authorization exceeds its finite declared allocation window')


def artifact_envelope(task_id, profile, controls, case_ids, *, summary_seconds=120):
    """Complete original development/post envelope, including continuation grants.

    Post admission retains the original development grant's endpoints. This cap
    therefore includes that declared development phase; it never authorizes a
    new development allocation or changes a post job's exact creation ledger.
    """
    cases=tuple(case_ids)
    if not cases or len(cases)!=len(set(cases)):
        raise ContractError('Exact nonempty case set required for allocation window')
    n=len(cases)
    stages=[s.data for s in profile.stages if s.data['kind'] not in
            ('prepare','development','transfer','cleanup','summary')]
    development=[s.data for s in profile.stages if s.data['kind']=='development']
    dev=sum(_count(s['active_seconds'],'development activity') for s in development)
    from .tasks.d4_case_config import VERSION as d4_revision, case_profile
    if task_id == 'D4.3' and profile.data.get('topology', {}).get('schema') == d4_revision:
        from .registry import load_profiles
        if n != 12 or profile.sha256 != case_profile(load_profiles(revision='round2')['D4.3']).sha256:
            raise ContractError('Exact twelve-case D43 per-case profile required')
        units,activity,transfers,extra=len(development)+n*len(stages),dev+n*sum(_count(s['active_seconds'],'post activity') for s in stages),len(development)+n*len(stages),0
    elif task_id=='D4.3':
        if n!=12:raise ContractError('Original D43 batch must retain twelve cases')
        units,activity,transfers,extra=3,dev+2280+300,14,0
    elif task_id=='D5.2':units,activity,transfers,extra=2+2*n,dev+1200+1800*n,3+2*n,0
    elif task_id=='D5.4':units,activity,transfers,extra=1+2*n,dev+1500*n,1+2*n,120*n
    elif task_id=='D5.5':units,activity,transfers,extra=1+2*n,dev+1800*n,1+3*n,0
    else:
        units=len(development)+n*len(stages)
        activity=dev+n*sum(_count(s['active_seconds'],'post activity') for s in stages)
        transfers=units;extra=30*n if task_id=='D6.5' else 0
    return authorization_envelope(controls,allocation_units=units,activity_seconds=activity,
        transfer_units=transfers,summary_seconds=summary_seconds,extra_seconds=extra)


def c3_envelope(requests, *, agent_layout=None, final_cases=0):
    requests=tuple(requests)
    if not requests:raise ContractError('Explicit C3 requests required')
    c=requests[0].controls
    if any(r.controls!=c for r in requests):raise ContractError('One C3 controls identity required')
    if agent_layout is None:
        units=sum(len(r.stage_ids) for r in requests)
        activity=sum(r.active_seconds for r in requests)
        transfers=len(requests);summary=sum(r.summary_seconds for r in requests)
    else:
        units=len(agent_layout);activity=3600+1200*_count(final_cases,'final cases')
        transfers=1+final_cases;summary=120*(1+final_cases)
    return authorization_envelope(c,allocation_units=units,activity_seconds=activity,
        transfer_units=transfers,summary_seconds=summary,setup_units=transfers,cleanup_units=transfers)


def new_build_controls(raw):
    """New build requests get defaults; old provider configurations never call this."""
    if type(raw) is not dict:raise ContractError('Explicit build controls required')
    value=dict(raw)
    value.setdefault('queue_seconds',DEFAULT_QUEUE_SECONDS)
    value.setdefault('pod_create_seconds',DEFAULT_POD_CREATE_SECONDS)
    if value['pod_create_seconds'] is None:
        raise ContractError('New build requests require explicit split allocation controls')
    return value


def approval_window_seconds(identity):
    """Read only an envelope already bound into the verified launch/inner claim."""
    value=identity.get('allocation_authorization')
    if value is None:
        job=identity.get('job',{})
        value=job.get('allocation_authorization')
        if value is None:value=job.get('admission',{}).get('allocation_authorization')
    return LEGACY_WINDOW_SECONDS if value is None else verify_authorization_envelope(value)


def bind_launch_window(job, identity):
    value=identity['job'].get('allocation_authorization')
    if value is None and getattr(job,'admission',None) is not None:
        value=job.admission.data.get('allocation_authorization')
    if value is not None:
        verify_authorization_envelope(value)
        identity=dict(identity,allocation_authorization=value)
    return job,identity


def native_c3_envelope(factory):
    continuation=factory.continuation
    if continuation is None:return c3_envelope(factory.requests)
    from .c3_agent_continuation import NativeC3Continuation
    if type(continuation) is not NativeC3Continuation:
        raise ContractError('Exact authenticated C3 continuation required')
    job=continuation.job
    finals=0 if job.mode=='online' else 1 if job.request.context.mode=='replay' else len(job.request.binding.case_ids)
    return c3_envelope((job.request,),agent_layout=job.layout(),final_cases=finals)
