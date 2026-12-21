"""Pure verification of a D65 timeout. Normal late output is never admitted."""
from .d65_timeout_worker import FINISHED, STARTED, STOP_SECONDS, ROLES, digest, finite, scope
from .schema import ContractError


def require(condition, message):
    if not condition:raise ContractError('D65 timeout proof: '+message)


def started_receipt(issued, request, observation):
    scope(issued)
    require(observation.get('request')==request and request.get('d65_scope')==issued,'issued request changed')
    started=observation.get('started');live=observation.get('live_worker')
    require(type(started) is dict and started.get('schema')==STARTED,'missing start receipt')
    worker=started.get('worker')
    require(type(worker) is dict and set(worker)=={'pid','start'} and all(type(v) is int for v in worker.values())
        and worker['pid']>0 and worker['start']>=0,'invalid worker identity')
    require(type(live) is dict and live.get('pid')==worker['pid'] and live.get('start')==worker['start']
        and live.get('state') not in ('Z','X'),'worker identity not observed live')
    require(started.get('command_id')==issued['command_id'] and started.get('nonce')==issued['nonce']
        and started.get('scope_sha256')==digest(issued) and started.get('request_sha256')==digest(request)
        and started.get('clock_domain')=='Pod host monotonic','start binding changed')
    begin=started.get('started_monotonic');end=started.get('activity_deadline_monotonic');seconds=started.get('effective_seconds')
    require(all(finite(x) for x in (begin,end,seconds)) and 0<seconds<=request['seconds']<=1200
        and end==begin+seconds,'remote activity clock changed')
    return started


def timeout_receipt(issued, request, started, observation, *, stop, parent_observed):
    """Caller owns/authenticates started, stop, observation and parent clock.

    Remote monotonic values are compared only with remote values. Parent values
    are compared only with the controller's original operation deadline.
    """
    scope(issued);end=issued['controller_deadline_monotonic']
    require(finite(parent_observed) and end<=parent_observed<end+STOP_SECONDS,'parent control interval exhausted')
    require(observation.get('request')==request and observation.get('started')==started,'issued handshake changed')
    state=observation.get('result')
    require(type(state) is dict and state.get('id')==issued['command_id'] and state.get('status')=='finished','no durable finished command')
    result=state.get('result')
    require(type(result) is dict and result.get('status')=='timeout' and type(result.get('exit_code')) is int
        and result['exit_code']==124 and result.get('cleanup_confirmed') is True
        and not result.get('error') and not result.get('errors') and not result.get('task_resource_limit'),
        'result is not a clean original deadline failure')
    receipt=result.get('d65_completion')
    require(type(receipt) is dict and receipt.get('schema')==FINISHED
        and receipt.get('scope_sha256')==digest(issued) and receipt.get('started_sha256')==digest(started)
        and receipt.get('command_id')==issued['command_id'] and receipt.get('nonce')==issued['nonce']
        and receipt.get('worker')==started['worker'] and receipt.get('clock_domain')=='Pod host monotonic'
        and receipt.get('activity_deadline_monotonic')==started['activity_deadline_monotonic']
        and receipt.get('cleanup_confirmed') is True and receipt.get('errors')==[], 'stopped receipt changed')
    seen=receipt.get('cause_observed_monotonic');stopped=receipt.get('process_stop_observed_monotonic')
    require(finite(seen) and finite(stopped) and started['started_monotonic']<=seen<=stopped,'remote stop order changed')
    require(receipt.get('stop_request')==stop,'controller stop message changed')
    if stop is not None:
        expected=dict(command_id=issued['command_id'],nonce=issued['nonce'],scope_sha256=digest(issued),started_sha256=digest(started))
        require(type(stop) is dict and set(stop)==set(expected)|{'reason','controller_observed_monotonic'}
            and all(stop.get(k)==v for k,v in expected.items()) and stop.get('reason')=='controller_deadline'
            and finite(stop.get('controller_observed_monotonic'))
            and end<=stop['controller_observed_monotonic']<=parent_observed,'external or foreign cancellation')
    cause=receipt.get('deadline_cause')
    require(cause in ('worker_deadline','controller_deadline'),'unrecognized deadline cause')
    if cause=='worker_deadline':require(seen>=started['activity_deadline_monotonic'],'remote deadline not reached')
    else:require(stop is not None,'controller deadline lacks issued stop')
    require(type(receipt.get('role_identities')) is dict and set(receipt['role_identities'])==set(ROLES)
        and type(receipt.get('roles')) is dict and set(receipt['roles'])==set(ROLES),'both role identities required')
    resources=result.get('resources',{})
    require(resources.get('roles')==sorted(ROLES) and resources.get('role_cleanup')==dict.fromkeys(ROLES,True)
        and resources.get('deadline_reset') is False and resources.get('gpu_devices_exposed')==0,'final aggregate audit missing')
    protocol=result.get('protocol',{})
    require(protocol.get('both_guest_cleanups_confirmed') is True and protocol.get('guest_process_limit')==128
        and type(protocol.get('peak_guest_processes')) is int and 0<protocol['peak_guest_processes']<=128
        and protocol.get('deadline_reset') is False,'guest process/relay aggregate not proved')
    for role in ROLES:
        ids=receipt['role_identities'][role];row=receipt['roles'][role]
        require(type(ids) is dict and ids and all(type(p) is str and p.isdigit() and int(p)>0
            and type(t) is int and t>=0 for p,t in ids.items()),'invalid role PID/start set')
        require(type(row) is dict and row.get('cleanup_confirmed') is True and row.get('cleanup_errors')==[]
            and row.get('launched') is True and row.get('process_identity_captured') is True
            and row.get('surviving_host_processes')==[] and row.get('pipe_eof') is True,'guest stop/EOF unknown')
        channel=row.get('protocol',{})
        require(channel.get('parent_endpoints_closed') is True and channel.get('owned_guest_processes_stopped') is True
            and channel.get('protocol_cleanup_confirmed') is True,'anonymous protocol descriptors not closed')
        require(row.get('status') in ('finished','timeout','cancelled'),'guest execution failed as infrastructure')
        require(finite(row.get('execution_wall_limit_seconds')) and 0<row['execution_wall_limit_seconds']<=started['effective_seconds']
            and finite(row.get('elapsed_seconds')) and row['elapsed_seconds']>=0,'guest original wall interval missing')
        require(result.get('roles',{}).get(role) is not None and all(result['roles'][role].get(k)==v for k,v in row.items()),'role receipt differs from result')
    require(receipt['roles']['solver']['status'] in ('timeout','cancelled'),'late normal solver completion is not admitted')
    return dict(schema='harbor-d65-authenticated-timeout-v1',scope_sha256=digest(issued),started_sha256=digest(started),
        result_sha256=digest(state),parent_clock_domain='controller host monotonic',
        activity_deadline_monotonic=end,parent_observed_monotonic=parent_observed,
        process_stop_deadline_monotonic=end+STOP_SECONDS,remote_receipt_sha256=digest(receipt),
        original_exit_code=124,normal_output_accepted=False,resource_release_pending=True)
