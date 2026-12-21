"""D54 v2 static-ready/start handshake inside one owned role worker.

Only complete immutable input verification runs before static-ready. The
original support service/model creation and learner execution begin only after
the nonce/PID-bound start message issues their common original rollout clock.
No successful byte cache leaves this process or survives another prepare.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import time

from . import d54_native_policy as policy,d54_native_worker as learner,d54_native_support as support
from .schema import ContractError,FileIdentity,canonical_bytes,digest
from .verification import InstallationVerification

SCHEMA='harbor-d54-static-ready-process-v2'
VALIDATION_SCHEMA='harbor-d54-static-ready-process-v3'


def _check_prepare(value):
    keys={'schema','role','request','directory','setup_seconds','setup_expires_at_unix'}
    if type(value) is dict and value.get('schema')==VALIDATION_SCHEMA:keys=keys|{'validation'}
    if type(value) is not dict or set(value)!=keys or value['schema'] not in (SCHEMA,VALIDATION_SCHEMA) or value['role'] not in ('learner','support'):
        raise ContractError('Exact D5.4 v2 static preparation request required')
    import math
    for key in ('setup_seconds','setup_expires_at_unix'):
        if type(value[key]) not in (int,float) or not math.isfinite(value[key]) or value[key]<=0:
            raise ContractError('Explicit finite D5.4 static preparation protection required')
    if value['setup_seconds']>3600:raise ContractError('D5.4 static setup protection exceeds one hour')
    request=value['request'];expected=learner.SCHEMA if value['role']=='learner' else support.SCHEMA
    if (type(request) is not dict or request.get('schema')!=expected or 'seconds' in request or 'expires_at_unix' in request
            or request.get('policy_sha256')!=digest(policy.identity())):
        raise ContractError('D5.4 static request must not contain activity authority')
    request_id=request.get('request_id')
    if type(request_id) is not str or len(request_id)!=32 or any(c not in '0123456789abcdef' for c in request_id):
        raise ContractError('Exact fresh D5.4 worker nonce required')
    directory=Path(value['directory'])
    if (not directory.is_absolute() or directory==Path('/') or directory.resolve()!=directory
            or any(p.is_symlink() for p in (directory,*directory.parents)) or directory.exists()):
        raise ContractError('D5.4 static preparation requires a fresh canonical private control directory')
    for key in ('rootfs','public','submission','scratch','python_root','dependencies','code','model_root','rpc_socket','control_directory'):
        if key not in request:continue
        p=Path(request[key]);p=p.parent if key=='rpc_socket' else p
        if not p.is_absolute() or p.resolve()!=p or any(x.is_symlink() for x in (p,*p.parents)):
            raise ContractError('D5.4 static input path is not canonical')
        if directory.is_relative_to(p) or p.is_relative_to(directory):
            raise ContractError('D5.4 static control aliases role inputs or activity control')
    if value['schema']==VALIDATION_SCHEMA:
        validation=value['validation']
        if value['role']!='learner' or type(validation) is not dict or set(validation)!={'code','guest_mounted'} or validation['guest_mounted'] is not False:
            raise ContractError('D54 outer validation requires an exact learner-only unmounted closure')
        code=Path(validation['code'])
        if not code.is_absolute() or code.resolve()!=code or any(p.is_symlink() for p in (code,*code.parents)):
            raise ContractError('D54 original validator code path changed')
        for name in ('rootfs','public','submission','scratch','rpc_socket','control_directory'):
            root=Path(request[name]);root=root.parent if name=='rpc_socket' else root
            if code.is_relative_to(root) or root.is_relative_to(code):raise ContractError('D54 validator aliases a guest mount')
    return value


def _runtime_context(request,role):
    root=Path(request['rootfs'] if role=='learner' else request['python_root'])
    manifest=FileIdentity('runtime_manifest.json',policy.LEARNER_MANIFEST);manifest.verify(root)
    data=json.loads((root/'runtime_manifest.json').read_bytes())
    return InstallationVerification(root,(manifest,*(FileIdentity(name,sha) for name,sha in data['files'].items())))


def _static_verify(request,role):
    root=Path(request['rootfs'] if role=='learner' else request['python_root'])
    policy.verify_runtime(root,'learner')
    if role=='learner':learner.verify_inputs(request)
    else:
        policy.verify_runtime(Path(request['dependencies']),'support')
        support._tree(request['code'],{policy.SOURCE_ROOT.removeprefix('src/')+name:sha for name,sha in policy.SOURCE_PINS})
        support._tree(request['model_root'],{f['path']:f['sha256'] for f in request['model_files']})


def _validation_static(value):
    if value['schema']!=VALIDATION_SCHEMA:return
    from .d54_native_validation import verify_learner_dependencies
    verify_learner_dependencies(value['request']['rootfs'])
    support._tree(value['validation']['code'],{policy.SOURCE_ROOT.removeprefix('src/')+name:sha for name,sha in policy.SOURCE_PINS})


def run(value):
    value=_check_prepare(value)
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D5.4 static worker requires nonroot1000')
    role=value['role'];request=value['request'];schema=value['schema'];directory=Path(value['directory']);directory.mkdir(parents=False)
    started=time.monotonic();setup_end=min(started+value['setup_seconds'],started+value['setup_expires_at_unix']-time.time())
    identity=dict(pid=os.getpid(),start=learner.process_start(os.getpid()))
    if identity['start'] is None:raise ContractError('D5.4 static worker process identity unavailable')
    prepare_sha=digest(value);cancelled=False;activity_started=False
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    def cancel(*_):
        nonlocal cancelled
        cancelled=True
    for sig in previous:signal.signal(sig,cancel)
    try:
        if setup_end<=time.monotonic():raise TimeoutError('Original D5.4 static setup allowance expired')
        with _runtime_context(request,role) as operation:
            _static_verify(request,role);_validation_static(value)
            if cancelled or setup_end<=time.monotonic():raise TimeoutError('D5.4 static preparation was cancelled or expired')
            ready=dict(schema=schema,role=role,prepare_sha256=prepare_sha,request_id=request['request_id'],
                lease_id=request['lease_id'],worker_process=identity,policy_sha256=request['policy_sha256'],
                static_input_sha256=digest(request),fresh_byte_hashes=operation.hash_checks,
                service_started=False,model_loaded=False,learner_started=False,activity_clock_issued=False)
            if schema==VALIDATION_SCHEMA:ready['validation_scope_sha256']=digest(value['validation'])
            learner.publish(directory/'static-ready.json',ready)
            while not (directory/'start.json').exists():
                if cancelled:raise ContractError('D5.4 static worker cancelled before activity')
                if time.monotonic()>=setup_end:raise TimeoutError('D5.4 setup expired waiting for original activity clock')
                time.sleep(.05)
            message=learner.read(directory/'start.json')
            if (set(message)!={'schema','prepare_sha256','ready_sha256','worker_process','request'} or message['schema']!=schema
                    or message['prepare_sha256']!=prepare_sha or message['ready_sha256']!=digest(ready)
                    or message['worker_process']!=identity or type(message['request']) is not dict):
                raise ContractError('D5.4 start message belongs to another worker or static snapshot')
            active=message['request'];static={k:v for k,v in active.items() if k not in ('seconds','expires_at_unix')}
            if static!=request:raise ContractError('D5.4 active request changes prepared immutable inputs')
            (learner.check_request if role=='learner' else support.check_request)(active)
            if cancelled or time.monotonic()>=setup_end or active['expires_at_unix']<=time.time():
                raise TimeoutError('Original D5.4 setup/activity scope expired before start')
            issued_sha=digest(active)
            active_end=time.monotonic()+min(active['seconds'],active['expires_at_unix']-time.time())
            # Fresh fingerprints/ancestors under the exact same live byte witness.
            # This does not execute or preload the original support service/model.
            _static_verify(request,role);_validation_static(value)
            remaining=min(active_end-time.monotonic(),active['expires_at_unix']-time.time())
            if cancelled or remaining<=0:raise TimeoutError('D5.4 activity expired during immutable input recheck')
            # Rechecking immutable metadata after the start message consumes the
            # issued clock. The effective worker request can only shorten it.
            active=dict(active,seconds=min(active['seconds'],remaining))
            learner.publish(directory/'activity-started.json',dict(schema=schema,prepare_sha256=prepare_sha,
                issued_request_sha256=issued_sha,effective_request=active,
                request_sha256=digest(active),worker_process=identity,initial_byte_hashes=operation.hash_checks,
                metadata_rechecks=operation.reuse_checks,original_activity_seconds=active['seconds'],
                original_expires_at_unix=active['expires_at_unix']))
            activity_started=True
            result=(learner.run_learner if role=='learner' else support.run_support)(active)
            if schema==VALIDATION_SCHEMA and result.get('status')=='output_pending':
                from .d54_native_validation import validate_learner_prediction
                if time.monotonic()>=active_end:raise TimeoutError('Original D54 activity expired before output validation')
                validation=validate_learner_prediction(rootfs=active['rootfs'],code=value['validation']['code'],
                    prediction=Path(active['scratch'])/'prediction.npz')
                validated=time.monotonic()
                if cancelled or validated>=active_end:raise TimeoutError('Original D54 output validation completed after activity or cancellation')
                result=dict(result,original_validation=validation,validation_finished_monotonic=validated,
                    validation_activity_deadline_monotonic=active_end,validator_resource_role='learner',
                    validation_within_activity=True)
            learner.publish(directory/'finished.json',dict(schema=schema,prepare_sha256=prepare_sha,
                request_sha256=digest(active),worker_process=identity,result=result,
                cleanup_confirmed=result.get('cleanup_confirmed') is True))
            return result
    except BaseException as exc:
        learner.publish(directory/'failed.json',dict(schema=schema,prepare_sha256=prepare_sha,worker_process=identity,
            error_type=type(exc).__name__,activity_started=activity_started,cleanup_confirmed=not activity_started,
            cleanup_basis='no_activity_process_started' if not activity_started else 'independent_owner_required'))
        raise
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--request',type=Path,required=True);p.add_argument('--sha256',required=True)
    args=p.parse_args(argv)
    if hashlib.sha256(args.request.read_bytes()).hexdigest()!=args.sha256:raise ContractError('D5.4 static prepare request changed')
    print(json.dumps(run(learner.read(args.request))))


if __name__=='__main__':main()
