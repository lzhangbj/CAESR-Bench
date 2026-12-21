"""Maintainer-only D7.1 native service configuration; no resource allocation.

Separate from recording C3Session and C3Job: this does not authorize a production
transport or claim a pair is isolated. Inputs must be actual owned allocations.
"""
import math

from .c3_session import C3ActiveClock,C3Resource,C3SessionRequest
from .schema import ContractError
from caesrbench.tasks.c3_common.harbor_bridge import NativeServiceBridge,SCHEMA,POLICY_SCHEMA,TASK_SCHEMA,TASK_SERVICES


def service_configs(request,resources,*,session_id,variant_runtime=None):
    if not isinstance(request,C3SessionRequest):raise ContractError('Typed C3 request required')
    request.verify()
    variant=request.binding.task_id in TASK_SERVICES
    if variant:
        from .c3_runtime_variants import NativeVariantRuntime
        from .c3_pair_transport import verify_runtime_request
        if type(variant_runtime) is not NativeVariantRuntime:
            raise ContractError('Exact sealed task runtime required for variant service configuration')
        verify_runtime_request(request,variant_runtime)
        if variant_runtime.verify(full=False)['task_id']!=request.binding.task_id:
            raise ContractError('Variant service runtime belongs to another task')
    elif variant_runtime is not None:
        raise ContractError('Legacy native services keep their original runtime route')
    if not variant and (request.binding.task_id,request.mode) not in (('D7.1','online'),('D8.1','development'),('D9.1','development'),('D9.1','policy')):
        raise ContractError('Native service bridge requires an explicit supported task/mode')
    resources=tuple(resources)
    if len(resources)!=2 or any(not isinstance(r,C3Resource) for r in resources):
        raise ContractError('Exact typed allocated pair required')
    role_names=(dict(policy='agent',final_simulator='simulator') if request.mode=='policy'
                else dict(development='agent',development_simulator='simulator'))
    if (set(r.role for r in resources)!=set(role_names)
            or any(r.resources!=request.resources[r.role] or r.inference_pool_excluded is not True for r in resources)):
        raise ContractError('Native pair role resources differ from the request')
    roles={role_names[r.role]:dict(role=role_names[r.role],uid=r.uid,workload_uid=r.workload_uid,
        worker=r.worker,workspace_id=r.workspace_id) for r in resources}
    result={}
    for role in ('agent','simulator'):
        value=dict(schema=SCHEMA,task_id=request.binding.task_id,profile=request.profile.data['profile'],
            session_id=session_id,request_sha256=request.sha256,context_sha256=request.context.sha256,
            contract_sha256=request.context.contract.digest,effective_contract=request.context.contract.public(),
            roles=roles,role=role,setup_seconds=request.controls.setup_seconds)
        if variant:
            value.update(schema=TASK_SCHEMA,session_mode=request.mode,case_id=request.case_id,active_seconds=request.active_seconds)
        elif request.binding.task_id=='D9.1':
            value.update(schema=POLICY_SCHEMA,session_mode=request.mode,case_id=request.case_id,active_seconds=request.active_seconds)
        NativeServiceBridge(value,role=role)
        result[role]=value
    return result


def activation_request(active_clock,sample,*,received_monotonic,service_config):
    """Call immediately after receiving this service's trusted prepare sample.

    ``received_monotonic`` and ``active_clock`` use the same controller clock;
    remote monotonic values are only echoed, never compared with host values.
    Read each sample only after the original active clock starts. The remote
    sample can precede that read, which conservatively subtracts its age.
    """
    bridge=NativeServiceBridge(service_config,role=service_config['role'])
    seconds=bridge.active_seconds
    expected=dict(schema='harbor-c3-clock-sample-v1',session_id=service_config['session_id'],
        request_sha256=service_config['request_sha256'],context_sha256=service_config['context_sha256'],
        role=service_config['role'],resource_uid=service_config['roles'][service_config['role']]['uid'])
    if (not isinstance(sample,dict) or set(sample)!=set(expected)|{'nonce','remote_monotonic'}
            or any(sample[k]!=v for k,v in expected.items())
            or not isinstance(sample['nonce'],str) or not sample['nonce']
            or type(sample['remote_monotonic']) not in (int,float) or not math.isfinite(sample['remote_monotonic'])
            or type(received_monotonic) not in (int,float) or not math.isfinite(received_monotonic)
            or not isinstance(active_clock,C3ActiveClock)
            or active_clock.session_id!=service_config['session_id']
            or active_clock.request_sha256!=service_config['request_sha256']
            or active_clock.deadline.end-active_clock.started!=seconds):
        raise ContractError('Original clock and trusted role sample required')
    remaining=active_clock.deadline.end-received_monotonic
    if received_monotonic<active_clock.started or not 0<remaining<=seconds:
        raise ContractError('Expired original clock or stale preparation sample')
    activation=dict(schema='harbor-c3-native-activation-v1',sample=dict(sample),
        clock=active_clock.wire,remaining_at_receipt=remaining)
    return dict(op='__activate',session_id=service_config['session_id'],
        protocol_version=service_config['effective_contract']['protocol_version'],
        contract_sha256=service_config['contract_sha256'],harbor_activation=activation)


def preparation_request(service_config):
    NativeServiceBridge(service_config,role=service_config['role'])
    return dict(op='__harbor_prepare',session_id=service_config['session_id'],
        protocol_version=service_config['effective_contract']['protocol_version'],
        contract_sha256=service_config['contract_sha256'])
