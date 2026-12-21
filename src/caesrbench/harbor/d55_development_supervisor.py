"""Independent parent for genuine D5.5 development and its original batch continuation."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time

from .development_run import DevelopmentJob
from .d55_development import D55DevelopmentFactory
from .d55_development_owner import DevelopmentOwnerService,SCHEMA as OWNER_SCHEMA,SCOPE
from .diagnostics import DiagnosticLimits
from .d55_native_owner import process_start,read,units
from .harbor_supervisor import _read,_root,_sha,_write,_verify_worker_scope,recover_local_worker,safe_worker_error
from .schema import ContractError,digest

SCHEMA='harbor-d55-development-supervisor-v1'
SPEC_NAME='d55_development_supervisor.json'


def scope_for(job,root,*,expected_identity=None):
    if type(job) is not DevelopmentJob or type(job.backend_factory) is not D55DevelopmentFactory or job.scope!='cluster_diagnostic':
        raise ContractError('Exact genuine D5.5 development Job required')
    identity=job.check();f=job.backend_factory
    if expected_identity is not None and identity!=expected_identity:
        raise ContractError('D5.5 development job differs from current launch identity')
    # Exact DevelopmentJob.check already verifies this factory/job in this same
    # synchronous operation. Live owner/proof checks below remain independent.
    if identity.get('d55_development') != f.identity():
        raise ContractError('D5.5 development identity changed during scope verification')
    root=_root(root);c=job.controls
    if f.directory!=root/'development-backend' or f.creation_ledger!=root/'pod-creation-ledger.json':
        raise ContractError('D5.5 development escaped the supervised paths')
    limits=DiagnosticLimits(pod_create_seconds=c.pod_create_seconds,queue_seconds=c.queue_seconds,setup_seconds=c.setup_seconds,transfer_seconds=c.transfer_seconds,
        cleanup_seconds=c.cleanup_seconds,summary_seconds=f.summary_seconds,controller_cpu=c.controller_cpu,
        controller_memory_mib=c.controller_memory_mib,controller_storage_bytes=c.controller_storage_bytes,
        transfer_max_bytes=c.transfer.max_bytes,transfer_max_entries=c.transfer.max_entries,transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)
    layout=f.layout
    directories=(root/'development-backend/backend',*(root/'trials/development/verifier/artifact'/row['case_id']/
        ('execution_backend' if row['members'][0]=='compile' else 'judge_backend')/'backend' for row in units(job.case_ids)))
    seconds=120+3600+12*(1200+600)+25*(c.allocation_seconds+c.setup_seconds+c.cleanup_seconds)+37*c.transfer_seconds+f.summary_seconds
    return limits,layout,directories,seconds


def verify_worker(root,proof,*,identity,job,approval,claim):
    if type(identity.get('job')) is not dict:
        raise ContractError('D5.5 worker requires the expected launch job identity')
    root=_root(root);limits,layout,directories,seconds=scope_for(job,root,expected_identity=identity['job'])
    spec=_verify_worker_scope(root,proof,identity=identity,approval=approval,claim=claim,limits=limits,
        case_stages=layout,schema=SCHEMA,spec_name=SPEC_NAME)
    scope=read(root/SCOPE)
    if (spec.get('audit_directories')!=list(map(str,directories)) or spec.get('wall_seconds')!=seconds
            or spec.get('owner_scope_sha256')!=digest(scope) or scope.get('job_sha256')!=digest(identity['job'])
            or scope.get('recipe_sha256')!=job.backend_factory.recipe.sha256
            or scope.get('audit_directories')!=list(map(str,directories))):
        raise ContractError('D5.5 independent development owner scope changed')
    return spec


def supervise(*,launch,approval_path,destination,api_factory=None):
    from .harbor_entry import load_job,check_approval,claim_approval
    from .diagnostic_controller import run_controller
    job,identity=load_job(**launch)
    if identity.get('schema')!='harbor-development-launch-v1':raise ContractError('D5.5 native launch required')
    approval_path=_root(approval_path);approval=_read(approval_path);check_approval(approval,identity)
    root=_root(destination);limits,layout,directories,seconds=scope_for(job,root)
    from .d55_controller_imports import worker_environment
    environment=worker_environment(job.backend_factory)
    expires=min(approval['expires_at'],job.authorization['expires_at'])
    if expires-time.time()<seconds:raise ContractError('Original D5.5 windows do not cover complete finite outer scope')
    if root.exists():raise ContractError('D5.5 supervisor requires a fresh controller root')
    ancestor=root.parent
    while not ancestor.exists():ancestor=ancestor.parent
    free=shutil.disk_usage(ancestor).free
    if free<limits.controller_storage_bytes:
        raise ContractError('Actual free storage below D5.5 complete retained/inflight controller envelope')
    claim=claim_approval(approval,identity,root);root.mkdir(parents=True,mode=0o700)
    owner_scope=dict(schema=OWNER_SCHEMA,job_sha256=digest(identity['job']),recipe_sha256=job.backend_factory.recipe.sha256,
        owner_pid=os.getpid(),owner_start=process_start(os.getpid()),case_ids=list(job.case_ids),
        audit_directories=list(map(str,directories)),not_before=max(approval['not_before'],job.authorization['not_before']),
        expires_at=expires,cleanup_seconds=limits.cleanup_seconds)
    _write(root/SCOPE,owner_scope)
    argv=[sys.executable,'-B','-m','caesrbench.harbor.d55_development_supervisor','_worker','--root',str(root)]
    spec=dict(schema=SCHEMA,root=str(root),launch=launch,identity=identity,approval_path=str(approval_path),
        approval_sha256=digest(approval),claim=claim,limits=limits.to_dict(),case_stages=layout,
        audit_directories=list(map(str,directories)),wall_seconds=seconds,worker_argv=argv,
        owner_scope_sha256=digest(owner_scope),actual_free_bytes_before=free)
    _write(root/SPEC_NAME,spec)
    service=DevelopmentOwnerService(root,owner_scope,job,api_factory=api_factory)
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    interrupted=False;cleanup_started=False
    def terminate(_signal,_frame):
        nonlocal interrupted
        if cleanup_started:interrupted=True;return
        if not interrupted:
            interrupted=True;raise KeyboardInterrupt('D5.5 supervisor cancellation requested')
    def cleanup(path=None):
        nonlocal cleanup_started
        cleanup_started=True;result=service.cleanup(path)
        _write(root/'d55-development-final-cleanup.json',result);return result
    for sig in previous:signal.signal(sig,terminate)
    try:
        service.start()
        receipt=run_controller(argv=argv,workdir=root,limits=limits,wall_seconds=seconds,environment=environment,cleanup_remote=cleanup)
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
                report=root/'trials/development/verifier/artifact/report.json';value=_read(report)
                post_scope=read(root/'d55-owner-scope.json')
                wanted=dict(report_sha256=_sha(report),job_sha256=post_scope['job_sha256'],development_job_sha256=digest(identity['job']))
                if (_read(root/'d55-development-pending.json')==wanted
                        and value.get('backend_id')==post_scope['backend_id']
                        and value.get('admission_sha256')==post_scope['admission_sha256']
                        and value.get('scope')=='cluster_diagnostic'
                        and value.get('result',{}).get('cleanup_confirmed') is True
                        and value.get('primary_score') is None and value.get('qualification_passed') is False
                        and value.get('model_calls')==0 and service.release is not None and service.batch is not None
                        and set(service.batch.released)=={row['unit_id'] for row in units(job.case_ids)}
                        and len(service.batch.released)==24
                        and post_scope.get('development_owner_sha256')==digest(owner_scope)):
                    pending=wanted
            except (OSError,ValueError,ContractError):pass
        final=dict(schema='harbor-d55-development-supervised-result-v1',launch_sha256=digest(identity),scope='cluster_diagnostic',
            primary_score=None,qualification_passed=False,allow_models=identity['allow_models'],cleanup_confirmed=clean,
            status='diagnostic_completed' if pending is not None else 'infrastructure_error',report=pending,
            actual_free_bytes_before=free,controller_storage_protection_bytes=limits.controller_storage_bytes,
            sampled_storage_enforcement=True,hard_directory_quota=False)
        _write(root/'d55-development-result.json',final);return final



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
            if result.exception_info is not None or result.verifier_result is None:raise ContractError('D5.5 actual development Trial did not complete')
        asyncio.run(run());report=root/'trials/development/verifier/artifact/report.json';value=_read(report)
        _write(root/'d55-development-pending.json',dict(report_sha256=_sha(report),job_sha256=read(root/'d55-owner-scope.json')['job_sha256'],development_job_sha256=digest(identity['job'])))
        return 0
    except BaseException as exc:
        _write(root/'d55-development-worker-failure.json',dict(**safe_worker_error(exc),
            status='cancelled' if isinstance(exc,asyncio.CancelledError) else 'infrastructure_error',primary_score=None,cleanup_required=True))
        return 1


def recover(root,spec_sha256,*,api_factory=None):
    from .harbor_entry import verify_claim
    from .harbor_supervisor import cleanup_resources
    root=_root(root)
    if _sha(root/SPEC_NAME)!=spec_sha256:raise ContractError('D5.5 orphan supervisor scope changed')
    spec=_read(root/SPEC_NAME);scope=read(root/SCOPE)
    if digest(scope)!=spec['owner_scope_sha256']:raise ContractError('D5.5 orphan owner identity changed')
    try:alive=process_start(scope['owner_pid'])==scope['owner_start']
    except OSError:alive=False
    if alive:raise ContractError('D5.5 recovery refuses a live original owner')
    verify_claim(spec['claim'],_read(spec['approval_path']),spec['identity'],root)
    local=recover_local_worker(root,seconds=spec['limits']['cleanup_seconds'])
    remote=cleanup_resources(root,(),seconds=spec['limits']['cleanup_seconds'],api_factory=api_factory,
        _audit_directories=spec['audit_directories'])
    result=dict(schema='harbor-d55-development-orphan-recovery-v1',local=local,remote=remote,
        cleanup_confirmed=local.get('local_cleanup_confirmed') is True and remote.get('cleanup_confirmed') is True,
        primary_score=None,qualification_passed=False)
    _write(root/('d55-development-orphan-recovery-'+str(time.time_ns())+'.json'),result);return result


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
    if identity.get('schema')!='harbor-development-launch-v1':raise ContractError('Exact D5.5 native Job required')
    if not args.execute:print(json.dumps(dict(verified=True,identity=identity,launch_sha256=digest(identity))));return 0
    if not args.approval or not args.destination:p.error('Execute requires approval and destination')
    result=supervise(launch=launch,approval_path=args.approval,destination=args.destination)
    print(json.dumps(result));return 0 if result['status']=='diagnostic_completed' else 1


if __name__=='__main__':raise SystemExit(main())
