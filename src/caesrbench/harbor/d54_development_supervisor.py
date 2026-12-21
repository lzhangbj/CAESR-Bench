"""Independent genuine D54 facade parent with one development and24 post leases."""
from .d5_time_policy import EXECUTION_SECONDS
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
from .d54_development_backend import D54DevelopmentFactory
from .d54_development_budget import parent_seconds
from .d54_development_imports import worker_environment,verify_loaded_modules
from .d54_development_owner import DevelopmentOwnerService,SCHEMA as OWNER_SCHEMA,SCOPE,audits_for
from .d54_native_owner import units,first_case_stop,validate_release
from .d43_native_owner import process_start,read
from .diagnostics import DiagnosticLimits
from .harbor_supervisor import _read,_root,_sha,_write,_verify_worker_scope,recover_local_worker,safe_worker_error
from .schema import ContractError,digest

SCHEMA='harbor-d54-development-supervisor-v1'
SPEC_NAME='d54_development_supervisor.json'


def scope_for(job,root,*,_verified=None,stop_after_first_case=False):
    if type(stop_after_first_case) is not bool:raise ContractError('Exact D54 diagnostic stop boolean required')
    if type(job) is not DevelopmentJob or type(job.backend_factory) is not D54DevelopmentFactory or job.scope!='cluster_diagnostic':
        raise ContractError('Exact genuine D54 original-facade DevelopmentJob required')
    if _verified is None:job.check()
    else:
        from .d54_development_verification import VerifiedJob
        if type(_verified) is not VerifiedJob:raise ContractError('Exact synchronous D54 verification required')
        _verified.check(job=job)
    f=job.backend_factory;root=_root(root);c=job.controls
    if f.supervision_root!=root or f.directory!=root/'development-backend' or f.creation_ledger!=root/'d54-development-pod-creations.json':
        raise ContractError('D54 genuine owner paths differ from its fixed controller root')
    limits=DiagnosticLimits(pod_create_seconds=c.pod_create_seconds,queue_seconds=c.queue_seconds,setup_seconds=c.setup_seconds,transfer_seconds=c.transfer_seconds,
        cleanup_seconds=c.cleanup_seconds,summary_seconds=f.summary_seconds,controller_cpu=c.controller_cpu,
        controller_memory_mib=c.controller_memory_mib,controller_storage_bytes=c.controller_storage_bytes,
        transfer_max_bytes=c.transfer.max_bytes,transfer_max_entries=c.transfer.max_entries,transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)
    seconds=parent_seconds(f)
    if stop_after_first_case:
        # Same full layout, shortened parent only; one development plus one pair.
        seconds-=11*(EXECUTION_SECONDS+600+120+2*(c.allocation_seconds+c.setup_seconds+c.transfer_seconds+c.cleanup_seconds))
    return limits,f.layout,tuple(map(Path,audits_for(f))),seconds


def imports_for(factory,*,_verified=None):
    environment=worker_environment(factory,_verified=_verified)
    return dict(schema='harbor-d54-genuine-controller-imports-v1',controller_code_sha256=factory.code_sha,
        environment=environment,interpreter=str(Path(sys.executable).resolve()),interpreter_sha256=_sha(Path(sys.executable).resolve()))


def owner_scope(job,identity,approval,root,*,stop_after_first_case=False):
    if type(stop_after_first_case) is not bool:raise ContractError('Exact D54 diagnostic stop boolean required')
    f=job.backend_factory;c=job.controls
    scope=dict(schema=OWNER_SCHEMA,job_sha256=digest(identity['job']),factory_sha256=digest(f.identity()),
        recipe_sha256=f.recipe.sha256,owner_pid=os.getpid(),owner_start=process_start(os.getpid()),
        case_ids=list(job.case_ids),audit_directories=audits_for(f),scheduling=f.scheduling.data,creation_ledger=str(f.creation_ledger),
        queue_seconds=c.queue_seconds,setup_seconds=c.setup_seconds,cleanup_seconds=c.cleanup_seconds,process_stop_seconds=120,
        not_before=max(approval['not_before'],job.authorization['not_before']),expires_at=min(approval['expires_at'],job.authorization['expires_at']))
    if f.development_seconds!=3600:
        scope['diagnostic_development_seconds']=f.development_seconds
    if stop_after_first_case:
        scope.update(stop_after_first_case=True,diagnostic_allowed_units=['case_00_execution','case_00_judge'])
    if c.pod_create_seconds is not None:
        scope['pod_create_seconds']=c.pod_create_seconds
    return scope


def verify_worker(root,proof,*,identity,job,approval,claim,_verified=None):
    if _verified is None:
        from .d54_development_verification import verified_job
        with verified_job(job) as current:
            return verify_worker(root,proof,identity=identity,job=job,approval=approval,claim=claim,_verified=current)
    root=_root(root);scope=read(root/SCOPE);limited=first_case_stop(scope)
    limits,layout,directories,seconds=scope_for(job,root,_verified=_verified,stop_after_first_case=limited)
    spec=_verify_worker_scope(root,proof,identity=identity,approval=approval,claim=claim,limits=limits,
        case_stages=layout,schema=SCHEMA,spec_name=SPEC_NAME)
    expected=owner_scope(job,identity,approval,root,stop_after_first_case=limited)
    expected.update(owner_pid=os.getppid(),owner_start=process_start(os.getppid()))
    imports=imports_for(job.backend_factory,_verified=_verified)
    if (scope!=expected or spec.get('owner_scope_sha256')!=digest(scope) or spec.get('wall_seconds')!=seconds
            or spec.get('audit_directories')!=list(map(str,directories)) or spec.get('controller_imports')!=imports):
        raise ContractError('D54 independent parent/import/finite scope changed')
    expected_root=Path(imports['environment']['PYTHONPATH'])/'caesrbench'
    verify_loaded_modules(expected_root)
    if any(os.environ.get(key)!=value for key,value in imports['environment'].items()):
        raise ContractError('D54 worker environment differs from its explicit installation')
    _verified.check(job=job)
    return spec


def supervise(*,launch,approval_path,destination,api_factory=None,stop_after_first_case=False):
    from .harbor_entry import load_job,check_approval,claim_approval
    from .diagnostic_controller import run_controller
    job,identity=load_job(**launch)
    if identity.get('schema')!='harbor-development-launch-v1':raise ContractError('Exact D54 native development launch required')
    approval_path=_root(approval_path);approval=_read(approval_path);check_approval(approval,identity)
    root=_root(destination)
    from .d54_development_verification import verified_job
    with verified_job(job) as current:
        limits,layout,directories,seconds=scope_for(job,root,_verified=current,stop_after_first_case=stop_after_first_case)
        if min(approval['expires_at'],job.authorization['expires_at'])-time.time()<seconds:
            raise ContractError('D54 finite authorization cannot cover all original development and post windows')
        imports=imports_for(job.backend_factory,_verified=current)
    if root.exists():raise ContractError('D54 genuine supervisor requires a fresh controller root')
    ancestor=root.parent
    while not ancestor.exists():ancestor=ancestor.parent
    free=shutil.disk_usage(ancestor).free
    if free<limits.controller_storage_bytes:raise ContractError('Actual free storage below D54 genuine retained/inflight envelope')
    claim=claim_approval(approval,identity,root);root.mkdir(parents=True,mode=0o700)
    scope=owner_scope(job,identity,approval,root,stop_after_first_case=stop_after_first_case);_write(root/SCOPE,scope)
    argv=[sys.executable,'-B','-m','caesrbench.harbor.d54_development_supervisor','_worker','--root',str(root)]
    spec=dict(schema=SCHEMA,root=str(root),launch=launch,identity=identity,approval_path=str(approval_path),approval_sha256=digest(approval),
        claim=claim,limits=limits.to_dict(),case_stages=layout,audit_directories=list(map(str,directories)),wall_seconds=seconds,
        worker_argv=argv,owner_scope_sha256=digest(scope),controller_imports=imports,actual_free_bytes_before=free)
    _write(root/SPEC_NAME,spec);service=DevelopmentOwnerService(root,scope,job,api_factory=api_factory)
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)};interrupted=False;cleaning=False
    def terminate(_signal,_frame):
        nonlocal interrupted
        if cleaning:interrupted=True;return
        if not interrupted:interrupted=True;raise KeyboardInterrupt('D54 genuine supervisor cancellation requested')
    def cleanup(path=None):
        nonlocal cleaning
        cleaning=True;result=service.cleanup(path);_write(root/'d54-development-final-cleanup.json',result);return result
    for sig in previous:signal.signal(sig,terminate)
    try:
        service.start();receipt=run_controller(argv=argv,workdir=root,limits=limits,wall_seconds=seconds,
            environment=imports['environment'],cleanup_remote=cleanup)
    finally:
        try:
            if not cleaning:cleanup(root)
        finally:
            for sig,handler in previous.items():signal.signal(sig,handler)
    from .d41 import _summary_protection
    with _summary_protection(limits.summary_seconds):
        clean=receipt.get('local_cleanup_confirmed') is True and receipt.get('remote_cleanup_confirmed') is True;pending=None
        if clean and receipt.get('status')=='completed':
            try:
                post=read(root/'d54-owner-scope.json');report=root/'trials/development/verifier/artifact/report.json';value=_read(report)
                wanted=dict(report_sha256=_sha(report),job_sha256=post['job_sha256'],development_job_sha256=digest(identity['job']))
                if (_read(root/'d54-development-pending.json')==wanted and post.get('development_owner_sha256')==digest(scope)
                        and service.release is not None and service.release.get('accepted_receipt_sha256') is not None
                        and service.post is not None and set(service.post.released)=={u['unit_id'] for u in units(job.case_ids)}
                        and value.get('backend_id')==post['backend_id'] and value.get('admission_sha256')==post['admission_sha256']
                        and value.get('scope')=='cluster_diagnostic' and value.get('primary_score') is None
                        and value.get('qualification_passed') is False and value.get('model_calls')==0
                        and value.get('result',{}).get('cleanup_confirmed') is True):pending=wanted
            except (OSError,ValueError,ContractError,KeyError):pass
        final=dict(schema='harbor-d54-development-supervised-result-v1',launch_sha256=digest(identity),scope='cluster_diagnostic',
            primary_score=None,qualification_passed=False,allow_models=identity['allow_models'],cleanup_confirmed=clean,
            status='diagnostic_completed' if pending is not None else 'infrastructure_error',report=pending,
            actual_free_bytes_before=free,controller_storage_protection_bytes=limits.controller_storage_bytes,
            sampled_storage_enforcement=True,hard_directory_quota=False)
        if stop_after_first_case:
            partial=first_case_result(root,job,scope,service,clean)
            _write(root/'d54-first-case-result.json',partial)
        _write(root/'d54-development-result.json',final);return final



def first_case_result(root,job,scope,service,clean):
    """A partial report never changes the incomplete original Trial result."""
    partial=dict(stop_after_first_case=True,first_case_completed=False,case_id=job.case_ids[0],
        remaining_cases_not_run=11,qualification_passed=False,primary_score=None,cleanup_confirmed=clean)
    try:
        if not first_case_stop(scope):raise ContractError('D54 partial result requires immutable restriction')
        post=read(root/'d54-owner-scope.json');stopped=_read(root/'d54-first-case-stop.json')
        path=job.backend_factory.artifact_root/job.case_ids[0]/'trusted_reports.json';reports=_read(path);releases={}
        from .d54_development_owner import validate_development_release
        release=service.release
        validate_development_release(release,digest(scope),release['accepted_receipt_sha256'],release['pod_uid'])
        if release['accepted_receipt_sha256'] is None:raise ContractError('D54 first case requires genuine accepted submission')
        for unit in scope['diagnostic_allowed_units']:
            proof=_read(root/'d54-owner'/unit/'release.json')
            validate_release(proof,unit_id=unit,lease_id=proof['lease_id'],scope_sha256=digest(post),
                admission_sha256=post['admission_sha256'],require_success=True)
            releases[unit]=digest(proof)
        if (clean and first_case_stop(post) and post.get('development_owner_sha256')==digest(scope)
                and service.post is not None and digest(post)==service.post.scope_sha256
                and set(service.post.released)==set(scope['diagnostic_allowed_units'])
                and stopped==dict(scope_sha256=digest(post),rejected_unit='case_01_execution',
                    reason='explicit_first_case_boundary',before_transport=True)
                and set(reports.get('reports',{}))=={job.case_ids[0]}):
            partial.update(first_case_completed=True,trusted_reports_sha256=_sha(path),release_sha256=releases,
                development_release_sha256=digest(release),trusted_reports=reports['reports'])
    except (OSError,ValueError,TypeError,KeyError,ContractError):pass
    return partial


def worker(root):
    from .harbor_entry import load_job,run_trial
    root=_root(root)
    try:
        spec=_read(root/SPEC_NAME);job,identity=load_job(**spec['launch']);approval=_read(spec['approval_path'])
        proof=dict(spec_sha256=_sha(root/SPEC_NAME))
        verify_worker(root,proof,identity=identity,job=job,approval=approval,claim=spec['claim'])
        async def run():
            task=asyncio.current_task();loop=asyncio.get_running_loop()
            for sig in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(sig,task.cancel)
            result=await run_trial(launch=spec['launch'],approval=spec['approval_path'],destination=root,_supervision=proof,_claim=spec['claim'])
            if result.exception_info is not None or result.verifier_result is None:raise ContractError('D54 genuine Harbor Trial incomplete')
        asyncio.run(run());report=root/'trials/development/verifier/artifact/report.json';_read(report)
        post=read(root/'d54-owner-scope.json')
        _write(root/'d54-development-pending.json',dict(report_sha256=_sha(report),job_sha256=post['job_sha256'],
            development_job_sha256=digest(identity['job'])));return 0
    except BaseException as exc:
        _write(root/'d54-development-worker-failure.json',dict(**safe_worker_error(exc),primary_score=None,cleanup_required=True));return 1


def recover(root,spec_sha256,*,api_factory=None):
    from .harbor_entry import verify_claim
    from .harbor_supervisor import cleanup_resources
    root=_root(root)
    if _sha(root/SPEC_NAME)!=spec_sha256:raise ContractError('D54 genuine orphan scope changed')
    spec=_read(root/SPEC_NAME);scope=read(root/SCOPE)
    if spec.get('schema')!=SCHEMA or digest(scope)!=spec.get('owner_scope_sha256'):raise ContractError('D54 genuine orphan owner differs')
    try:alive=process_start(scope['owner_pid'])==scope['owner_start']
    except OSError:alive=False
    if alive:raise ContractError('D54 genuine recovery refuses the live original parent')
    verify_claim(spec['claim'],_read(spec['approval_path']),spec['identity'],root)
    local=recover_local_worker(root,seconds=spec['limits']['cleanup_seconds'])
    remote=cleanup_resources(root,(),seconds=spec['limits']['cleanup_seconds'],api_factory=api_factory,
        _audit_directories=spec['audit_directories'])
    value=dict(schema='harbor-d54-development-orphan-recovery-v1',local=local,remote=remote,
        cleanup_confirmed=local.get('local_cleanup_confirmed') is True and remote.get('cleanup_confirmed') is True,
        primary_score=None,qualification_passed=False)
    _write(root/('d54-development-orphan-recovery-'+str(time.time_ns())+'.json'),value);return value


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    check=sub.add_parser('run')
    for name in ('provider','allow-provider','config','config-sha256'):check.add_argument('--'+name,required=True)
    check.add_argument('--approval');check.add_argument('--destination');check.add_argument('--execute',action='store_true');check.add_argument('--stop-after-first-case',action='store_true')
    child=sub.add_parser('_worker');child.add_argument('--root',required=True)
    recovery=sub.add_parser('recover');recovery.add_argument('--root',required=True);recovery.add_argument('--spec-sha256',required=True)
    args=p.parse_args(argv)
    if args.command=='_worker':return worker(args.root)
    if args.command=='recover':return 0 if recover(args.root,args.spec_sha256)['cleanup_confirmed'] else 1
    from .harbor_entry import load_job
    provider,sep,sha=args.allow_provider.partition('=')
    if not sep:p.error('Expected allow-provider=SHA256')
    launch=dict(provider=args.provider,allow_provider={provider:sha},config=str(_root(args.config)),config_sha256=args.config_sha256)
    job,identity=load_job(**launch)
    if type(job) is not DevelopmentJob or type(job.backend_factory) is not D54DevelopmentFactory:
        raise ContractError('Exact D54 genuine development provider required')
    if not args.execute:print(json.dumps(dict(verified=True,identity=identity,launch_sha256=digest(identity))));return 0
    if not args.approval or not args.destination:p.error('Execute requires approval and destination')
    result=supervise(launch=launch,approval_path=args.approval,destination=args.destination,stop_after_first_case=args.stop_after_first_case)
    print(json.dumps(result));return 0 if result['status']=='diagnostic_completed' else 1


if __name__=='__main__':raise SystemExit(main())
