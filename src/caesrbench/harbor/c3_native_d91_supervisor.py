"""Single-use, independently supervised D9.1 no-model development/six-case policy diagnostic.

Default CLI operation verifies only. Uses the sampled Linux controller limits,
not a cgroup or hostile-process containment claim. No generic C3 production gate.
"""
from __future__ import annotations
import argparse
import asyncio
from dataclasses import asdict
from pathlib import Path
import signal
import sys
import time

from .artifact_backend import controller_code_identity
from .c3_contract import C3ContractContext
from .c3_runtime_native_d91 import NativeD91Runtime,CASES,capacity_from_manifest
from .c3_session import C3SessionRequest
from .diagnostics import DiagnosticLimits
from .harbor_supervisor import (_read,_root,_sha,_write,_verify_worker_scope,
    safe_worker_error,recover_local_worker)
from .registry import load_profiles
from .schema import ContractError,TaskBinding,TaskProfile,digest
from .tasks.d9_adapter import D9PolicyAdapter

SPEC_NAME='c3_d91_supervisor.json'
LIMITS=DiagnosticLimits(queue_seconds=300,setup_seconds=3900,transfer_seconds=300,
    cleanup_seconds=180,summary_seconds=120,controller_cpu=2,controller_memory_mib=2048,
    controller_storage_bytes=4*1024**3,transfer_max_bytes=2*1024**3,
    transfer_max_entries=32,transfer_max_metadata_bytes=1024**2)
LAYOUT=[['development','development'],['development','development_simulator'],
    *[[case,role] for case in CASES for role in ('policy','final_simulator')]]
OUTER_SECONDS=41880


def create_plan(request,runtime,destination,*,source_inventory,expires_at=None):
    if not isinstance(request,C3SessionRequest) or type(runtime) is not NativeD91Runtime:
        raise ContractError('Typed D9.1 native request/runtime required')
    value=dict(schema='harbor-c3-d91-plan-v1',request=dict(binding=request.binding.to_dict(),
        profile=request.profile.data,context=request.context.data,package_root=str(_root(request.package_root)),
        controls=request.controls.to_dict()),runtime=dict(directory=str(_root(runtime.directory)),
        manifest_sha256=runtime.manifest_sha256),destination=str(_root(destination)),
        source_inventory=source_inventory,created_at=time.time(),
        expires_at=time.time()+18*3600 if expires_at is None else expires_at)
    rebuilt,_=_decode_plan(value)
    if rebuilt.identity!=request.identity:raise ContractError('Plan differs from exact native request/input plans')
    runtime.verify(full=False)
    return value


def _decode_plan(value):
    if not isinstance(value,dict) or set(value)!={'schema','request','runtime','destination','source_inventory','created_at','expires_at'} or value['schema']!='harbor-c3-d91-plan-v1':
        raise ContractError('Exact native D9.1 chain plan required')
    import math
    start,end=value['created_at'],value['expires_at']
    if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end))
            or not OUTER_SECONDS<=end-start<=86400 or not start<=time.time()<end):
        raise ContractError('D9 plan outside its pinned finite window')
    row=value['request'];runtime_row=value['runtime']
    if (not isinstance(row,dict) or set(row)!={'binding','profile','context','package_root','controls'}
            or not isinstance(runtime_row,dict) or set(runtime_row)!={'directory','manifest_sha256'}
            or row['controls']!=LIMITS.control_limits().to_dict()):
        raise ContractError('Exact D9.1 diagnostic controls and inputs required')
    profile=TaskProfile.from_dict(row['profile'])
    if profile.task_id!='D9.1' or profile.sha256!=load_profiles(revision='round7')['D9.1'].sha256:
        raise ContractError('Only the fixed D9.1 round7 profile is supported')
    binding=TaskBinding.from_dict(row['binding']);context=C3ContractContext.from_dict(row['context'])
    adapter=D9PolicyAdapter(binding,_root(row['package_root']),context,value['source_inventory'])
    request=adapter.development_request(LIMITS.control_limits())
    request.verify()
    for raw in (value['destination'],row['package_root'],runtime_row['directory']):
        if not isinstance(raw,str) or str(_root(raw))!=raw:
            raise ContractError('Native plan paths must be absolute and canonical')
    return request,NativeD91Runtime(_root(runtime_row['directory']),runtime_row['manifest_sha256'])


def controller_numpy_identity(runtime):
    """Bind the controller's array codec to independently copied native bytes."""
    import numpy
    if numpy.__version__!='1.26.4':raise ContractError('Original controller NumPy 1.26.4 required')
    package=_root(Path(numpy.__file__).parent);base=package.parent
    native=runtime.verify(full=False)['files']
    prefix='payload/base_runtime/opt/python/lib/python3.12/site-packages/'
    expected={name.removeprefix(prefix):row['sha256'] for name,row in native.items()
        if name.startswith((prefix+'numpy/',prefix+'numpy.libs/'))}
    from .verification import shared_static_result
    return shared_static_result('shared.c3-numpy-files-v1', [str(base), digest(expected), numpy.__version__],
                                lambda: _numpy_files(base, package, expected, numpy.__version__))


def _numpy_files(base, package, expected, version):
    actual={}
    for folder in (package,base/'numpy.libs'):
        for path in sorted(folder.rglob('*')):
            if '__pycache__' in path.parts or path.suffix in ('.pyc','.pyo'):continue
            _root(path)
            if path.is_file():actual[path.relative_to(base).as_posix()]=_sha(path)
            elif not path.is_dir():raise ContractError('Nonregular controller NumPy member')
    if not expected or actual!=expected:raise ContractError('Controller NumPy differs from sealed original runtime')
    return dict(root=str(base),version=version,files=actual)


def load_plan(path,sha256,*,full_runtime=True):
    path=_root(path)
    value=_read(path)
    if _sha(path)!=sha256:raise ContractError('Native D9.1 chain plan SHA changed')
    request,runtime=_decode_plan(value)
    runtime.verify(full=full_runtime)
    from .c3_pair_transport import verify_runtime_request
    verify_runtime_request(request,runtime)
    identity=dict(schema='harbor-c3-native-launch-v1',allow_models=False,
        job=dict(scope='cluster_diagnostic',task_id='D9.1',case_ids=list(CASES),
            request_sha256=request.sha256,max_pods=14,max_concurrent_pods=2,allocation_retries=0),
        plan_sha256=sha256,destination=value['destination'],runtime=value['runtime'],
        controller_code_identity=controller_code_identity(),controller_numpy_identity=controller_numpy_identity(runtime),
        deployment_capacity=capacity_from_manifest(runtime.verify(full=False)),plan_expires_at=value['expires_at'],outer_seconds=OUTER_SECONDS)
    return request,runtime,identity


def _verify(root,spec,identity,approval):
    proof={'spec_sha256':_sha(root/SPEC_NAME)}
    return _verify_worker_scope(root,proof,identity=identity,approval=approval,claim=spec['claim'],
        limits=LIMITS,case_stages=LAYOUT,schema='harbor-c3-d91-supervisor-v1',spec_name=SPEC_NAME)


def supervise(*,plan_path,plan_sha256,approval_path,api_factory=None):
    from .harbor_entry import check_approval,claim_approval
    from .diagnostic_controller import run_controller
    from .c3_native_d91 import recover_d91
    plan_path=_root(plan_path);approval_path=_root(approval_path)
    request,runtime,identity=load_plan(plan_path,plan_sha256)
    approval=_read(approval_path);check_approval(approval,identity)
    if min(approval['expires_at'],identity['plan_expires_at'])-time.time()<OUTER_SECONDS:
        raise ContractError('Original finite D9 approval/plan must cover the complete fixed outer bound')
    root=_root(identity['destination'])
    if root.exists():raise ContractError('Native diagnostic destination must be new')
    root.mkdir(parents=True,mode=0o700)
    claim=claim_approval(approval,identity,root)
    argv=[sys.executable,'-B','-m','caesrbench.harbor.c3_native_d91_supervisor','_worker','--root',str(root)]
    spec=dict(schema='harbor-c3-d91-supervisor-v1',root=str(root),identity=identity,
        plan_path=str(plan_path),plan_sha256=plan_sha256,approval_path=str(approval_path),
        approval_sha256=digest(approval),claim=claim,limits=LIMITS.to_dict(),case_stages=LAYOUT,worker_argv=argv)
    _write(root/SPEC_NAME,spec)
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    interrupted=False
    def terminate(_signal,_frame):
        nonlocal interrupted
        if not interrupted:
            interrupted=True
            raise KeyboardInterrupt('Native D9.1 chain supervisor cancelled')
    for sig in previous:signal.signal(sig,terminate)
    try:
        result=run_controller(argv=argv,workdir=root,limits=LIMITS,
            wall_seconds=OUTER_SECONDS,
            cleanup_remote=lambda _:recover_d91(root/'chain',seconds=LIMITS.cleanup_seconds,api_factory=api_factory))
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)
    from .d41 import _summary_protection
    with _summary_protection(LIMITS.summary_seconds):
        clean=result.get('local_cleanup_confirmed') is True and result.get('remote_cleanup_confirmed') is True
        pending=None
        if clean and result['status']=='completed':
            try:pending=_read(root/'c3_native_pending.json')
            except (OSError,ValueError,ContractError):pass
        final=dict(schema='harbor-c3-native-result-v1',launch_sha256=digest(identity),primary_score=None,
            qualification_passed=False,scope='cluster_diagnostic',allow_models=False,
            status='diagnostic_completed' if clean and pending is not None else 'infrastructure_error',
            cleanup_confirmed=clean,local_cleanup_confirmed=result.get('local_cleanup_confirmed') is True,
            remote_cleanup_confirmed=result.get('remote_cleanup_confirmed') is True,pending=pending)
        _write(root/'c3_native_result.json',final)
        return final


def worker(root):
    from .harbor_entry import check_approval
    root=_root(root)
    try:
        spec=_read(root/SPEC_NAME)
        request,runtime,identity=load_plan(spec['plan_path'],spec['plan_sha256'],full_runtime=False)
        def launch_check():
            _,_,current=load_plan(spec['plan_path'],spec['plan_sha256'],full_runtime=False)
            if current!=identity:raise ContractError('Native installation/plan changed')
            approval=_read(spec['approval_path']);check_approval(approval,identity)
            _verify(root,spec,identity,approval)
        launch_check()
        async def run():
            task=asyncio.current_task()
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,task.cancel)
            from .c3_native_d91 import run_native_d91
            report=await run_native_d91(request,runtime,root/'chain',launch_check=launch_check,
                source_inventory=_read(spec['plan_path'])['source_inventory'])
            _write(root/'c3_native_pending.json',report)
        asyncio.run(run())
        return 0
    except BaseException as exc:
        _write(root/'c3_native_worker_failure.json',dict(**safe_worker_error(exc),
            status='cancelled' if isinstance(exc,asyncio.CancelledError) else 'infrastructure_error',
            primary_score=None,cleanup_required=True))
        return 1


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    run=sub.add_parser('run');run.add_argument('--plan',required=True);run.add_argument('--plan-sha256',required=True)
    run.add_argument('--approval');run.add_argument('--execute',action='store_true')
    child=sub.add_parser('_worker');child.add_argument('--root',required=True)
    recover=sub.add_parser('recover');recover.add_argument('--root',required=True);recover.add_argument('--spec-sha256',required=True)
    args=p.parse_args(argv)
    if args.command=='_worker':return worker(args.root)
    if args.command=='recover':
        from .harbor_entry import verify_claim
        from .c3_native_d91 import recover_d91
        root=_root(args.root)
        if _sha(root/SPEC_NAME)!=args.spec_sha256:raise ContractError('Recovery spec differs')
        spec=_read(root/SPEC_NAME);approval=_read(spec['approval_path'])
        verify_claim(spec['claim'],approval,spec['identity'],root)
        local=recover_local_worker(root,seconds=LIMITS.cleanup_seconds)
        _write(root/('c3_native_local_recovery_'+str(time.time_ns())+'.json'),local)
        if not local['local_cleanup_confirmed']:return 1
        remote=recover_d91(root/'chain',seconds=LIMITS.cleanup_seconds)
        _write(root/('c3_native_remote_recovery_'+str(time.time_ns())+'.json'),remote)
        return 0 if remote['cleanup_confirmed'] else 1
    if args.execute:
        if args.approval is None:raise ContractError('Exact finite native authorization required')
        value=supervise(plan_path=args.plan,plan_sha256=args.plan_sha256,approval_path=args.approval)
        return 0 if value['status']=='diagnostic_completed' else 1
    _,_,identity=load_plan(args.plan,args.plan_sha256)
    import json
    print(json.dumps(dict(verified=True,identity=identity,launch_sha256=digest(identity),allocated=False)))
    return 0


if __name__=='__main__':raise SystemExit(main())
