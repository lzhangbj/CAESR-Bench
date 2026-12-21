"""Independent finite parent for the real Harbor D4.3 native batch Job."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time

from .d43_native_job import D43NativeJob
from .d43_native_owner import OwnerService,SCHEMA as OWNER_SCHEMA,process_start,read
from .harbor_supervisor import _read,_root,_sha,_write,_verify_worker_scope,recover_local_worker,safe_worker_error
from .schema import ContractError,digest

SCHEMA='harbor-d43-job-supervisor-v1'
SPEC_NAME='d43_job_supervisor.json'


def scope_for(job,root):
    if type(job) is not D43NativeJob or job.scope!='cluster_diagnostic' or job.allow_models is not False or job.continuation is not None:
        raise ContractError('Exact fixed-accepted D4.3 native Job required')
    identity=job.identity();root=_root(root)
    if (identity.get('production_transport') is not True or job.scheduling.data['max_attempts']!=1
            or job.scheduling.data['units']!=2 or job.scheduling.data['max_pod_creations']!=2
            or job.creation_ledger!=root/'pod-creation-ledger.json'):
        raise ContractError('D4.3 requires exactly two single-attempt roles and the owned run ledger')
    layout=[['batch','execution'],['batch','judge']]
    directories=tuple(root/'trials/d43/verifier/d43/batch'/(stage+'_backend')/'backend' for stage in ('execution','judge'))
    c=job.controls
    allocation=c.queue_seconds if c.pod_create_seconds is None else 2*c.allocation_seconds
    seconds=120+2280+300+allocation+2*(c.setup_seconds+c.cleanup_seconds)+14*c.transfer_seconds+job.limits.summary_seconds
    return job.limits,layout,directories,seconds


def verify_worker(root,proof,*,identity,job,approval,claim):
    root=_root(root);limits,layout,directories,seconds=scope_for(job,root)
    spec=_verify_worker_scope(root,proof,identity=identity,approval=approval,claim=claim,limits=limits,
        case_stages=layout,schema=SCHEMA,spec_name=SPEC_NAME)
    scope=read(root/'owner-scope.json')
    if (spec.get('audit_directories')!=list(map(str,directories)) or spec.get('wall_seconds')!=seconds
            or spec.get('owner_scope_sha256')!=digest(scope) or scope.get('job_sha256')!=digest(identity['job'])
            or scope.get('admission_sha256')!=job.admission.sha256 or scope.get('case_ids')!=list(job.binding.case_ids)
            or scope.get('audit_directories')!={stage:str(path) for stage,path in zip(('execution','judge'),directories)}):
        raise ContractError('D4.3 independent owner layout or activity scope changed')
    return spec


def supervise(*,launch,approval_path,destination,api_factory=None):
    from .harbor_entry import load_job,check_approval,claim_approval
    from .diagnostic_controller import run_controller
    job,identity=load_job(**launch)
    if identity.get('schema')!='harbor-d43-native-job-launch-v1':raise ContractError('D4.3 native launch required')
    approval_path=_root(approval_path);approval=_read(approval_path);check_approval(approval,identity)
    root=_root(destination);limits,layout,directories,seconds=scope_for(job,root)
    expires=min(approval['expires_at'],job.admission.data['expires_at'])
    if expires-time.time()<seconds:raise ContractError('Original D4.3 windows do not cover complete finite outer scope')
    if root.exists():raise ContractError('D4.3 supervisor requires a fresh controller root')
    ancestor=root.parent
    while not ancestor.exists():ancestor=ancestor.parent
    free=shutil.disk_usage(ancestor).free
    if free<limits.controller_storage_bytes:
        raise ContractError('Actual free storage below D4.3 complete retained/inflight controller envelope')
    claim=claim_approval(approval,identity,root);root.mkdir(parents=True,mode=0o700)
    owner_scope=dict(schema=OWNER_SCHEMA,job_sha256=digest(identity['job']),admission_sha256=job.admission.sha256,
        owner_pid=os.getpid(),owner_start=process_start(os.getpid()),case_ids=list(job.binding.case_ids),
        audit_directories={stage:str(path) for stage,path in zip(('execution','judge'),directories)},
        not_before=max(approval['not_before'],job.admission.data['not_before']),expires_at=expires,cleanup_seconds=limits.cleanup_seconds)
    _write(root/'owner-scope.json',owner_scope)
    argv=[sys.executable,'-B','-m','caesrbench.harbor.d43_job_supervisor','_worker','--root',str(root)]
    spec=dict(schema=SCHEMA,root=str(root),launch=launch,identity=identity,approval_path=str(approval_path),
        approval_sha256=digest(approval),claim=claim,limits=limits.to_dict(),case_stages=layout,
        audit_directories=list(map(str,directories)),wall_seconds=seconds,worker_argv=argv,
        owner_scope_sha256=digest(owner_scope),actual_free_bytes_before=free)
    _write(root/SPEC_NAME,spec)
    service=OwnerService(root,owner_scope,api_factory=api_factory)
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    interrupted=False;cleanup_started=False
    def terminate(_signal,_frame):
        nonlocal interrupted
        if cleanup_started:interrupted=True;return
        if not interrupted:
            interrupted=True;raise KeyboardInterrupt('D4.3 supervisor cancellation requested')
    def cleanup(path=None):
        nonlocal cleanup_started
        cleanup_started=True;result=service.cleanup(path)
        _write(root/'d43-owner-final-cleanup.json',result);return result
    for sig in previous:signal.signal(sig,terminate)
    try:
        service.start()
        receipt=run_controller(argv=argv,workdir=root,limits=limits,wall_seconds=seconds,cleanup_remote=cleanup)
    finally:
        try:
            if not cleanup_started:cleanup(root)
        finally:
            for sig,handler in previous.items():signal.signal(sig,handler)
    from .d41 import _summary_protection
    with _summary_protection(limits.summary_seconds):
        clean=receipt.get('local_cleanup_confirmed') is True and receipt.get('remote_cleanup_confirmed') is True
        pending=None
        if clean and receipt.get('status')=='completed':
            try:
                report=root/'trials/d43/verifier/d43/report.json';value=_read(report)
                wanted=dict(report_sha256=_sha(report),job_sha256=digest(identity['job']))
                if (_read(root/'d43-native-pending.json')==wanted and value.get('job_sha256')==wanted['job_sha256']
                        and value.get('scope')=='cluster_diagnostic' and value.get('cleanup_confirmed') is True
                        and value.get('production_transport') is True and value.get('primary_score') is None
                        and value.get('qualification_passed') is False and value.get('allow_models') is False
                        and service.released=={'execution','judge'}):pending=wanted
            except (OSError,ValueError,ContractError):pass
        final=dict(schema='harbor-d43-job-supervised-result-v1',launch_sha256=digest(identity),scope='cluster_diagnostic',
            primary_score=None,qualification_passed=False,allow_models=False,cleanup_confirmed=clean,
            status='diagnostic_completed' if pending is not None else 'infrastructure_error',report=pending,
            actual_free_bytes_before=free,controller_storage_protection_bytes=limits.controller_storage_bytes,
            sampled_storage_enforcement=True,hard_directory_quota=False)
        _write(root/'d43-native-result.json',final);return final



def worker(root):
    from .harbor_entry import load_job,run_trial
    root=_root(root)
    try:
        spec=_read(root/SPEC_NAME);job,identity=load_job(**spec['launch']);approval=_read(spec['approval_path'])
        proof=dict(spec_sha256=_sha(root/SPEC_NAME))
        verify_worker(root,proof,identity=identity,job=job,approval=approval,claim=spec['claim'])
        async def run():
            task=asyncio.current_task();asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,task.cancel)
            result=await run_trial(launch=spec['launch'],approval=spec['approval_path'],destination=root,_supervision=proof,_claim=spec['claim'])
            if result.exception_info is not None or result.verifier_result is None:
                raise ContractError('D4.3 actual Harbor Trial did not complete')
        asyncio.run(run());report=root/'trials/d43/verifier/d43/report.json';_read(report)
        _write(root/'d43-native-pending.json',dict(report_sha256=_sha(report),job_sha256=digest(identity['job'])))
        return 0
    except BaseException as exc:
        _write(root/'d43-native-worker-failure.json',dict(**safe_worker_error(exc),
            status='cancelled' if isinstance(exc,asyncio.CancelledError) else 'infrastructure_error',primary_score=None,cleanup_required=True))
        return 1


def recover(root,spec_sha256,*,api_factory=None):
    from .harbor_entry import verify_claim
    from .harbor_supervisor import cleanup_resources
    root=_root(root)
    if _sha(root/SPEC_NAME)!=spec_sha256:raise ContractError('D4.3 orphan supervisor scope changed')
    spec=_read(root/SPEC_NAME);scope=read(root/'owner-scope.json')
    if digest(scope)!=spec['owner_scope_sha256']:raise ContractError('D4.3 orphan owner identity changed')
    try:alive=process_start(scope['owner_pid'])==scope['owner_start']
    except OSError:alive=False
    if alive:raise ContractError('D4.3 recovery refuses a live original owner')
    verify_claim(spec['claim'],_read(spec['approval_path']),spec['identity'],root)
    local=recover_local_worker(root,seconds=spec['limits']['cleanup_seconds'])
    remote=cleanup_resources(root,(),seconds=spec['limits']['cleanup_seconds'],api_factory=api_factory,
        _audit_directories=spec['audit_directories'])
    result=dict(schema='harbor-d43-orphan-recovery-v1',local=local,remote=remote,
        cleanup_confirmed=local.get('local_cleanup_confirmed') is True and remote.get('cleanup_confirmed') is True,
        primary_score=None,qualification_passed=False)
    _write(root/('d43-orphan-recovery-'+str(time.time_ns())+'.json'),result);return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    run=sub.add_parser('run')
    for name in ('provider','allow-provider','config','config-sha256'):run.add_argument('--'+name,required=True)
    run.add_argument('--approval');run.add_argument('--destination');run.add_argument('--execute',action='store_true')
    child=sub.add_parser('_worker');child.add_argument('--root',required=True)
    recovery=sub.add_parser('recover');recovery.add_argument('--root',required=True);recovery.add_argument('--spec-sha256',required=True)
    args=p.parse_args(argv)
    if args.command=='_worker':return worker(args.root)
    if args.command=='recover':return 0 if recover(args.root,args.spec_sha256)['cleanup_confirmed'] else 1
    from .harbor_entry import load_job
    provider,sep,sha=args.allow_provider.partition('=')
    if not sep:p.error('Expected allow-provider=SHA256')
    launch=dict(provider=args.provider,allow_provider={provider:sha},config=str(_root(args.config)),config_sha256=args.config_sha256)
    _,identity=load_job(**launch)
    if identity.get('schema')!='harbor-d43-native-job-launch-v1':raise ContractError('Exact D4.3 native Job required')
    if not args.execute:print(json.dumps(dict(verified=True,identity=identity,launch_sha256=digest(identity))));return 0
    if not args.approval or not args.destination:p.error('Execute requires approval and destination')
    result=supervise(launch=launch,approval_path=args.approval,destination=args.destination)
    print(json.dumps(result));return 0 if result['status']=='diagnostic_completed' else 1


if __name__=='__main__':raise SystemExit(main())
