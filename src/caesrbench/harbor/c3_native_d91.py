"""D9.1 finite no-model native chain: development plus six fresh case pairs."""
from __future__ import annotations
import asyncio
import ast
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import time

from .c3_native_d81 import NativeDevelopment,development_script
from .c3_native_policy import evaluate_native_case
from .c3_pair_run import D71Services,STOP
from .c3_pair_transport import D91PairAllocation,D91PolicyAllocation,pair_audit_directories,recover_pair
from .c3_runtime_native_d91 import CASES
from .schema import ContractError,canonical_bytes
from .tasks.d9_adapter import D9PolicyAdapter


def audit_directories(root):
    root=Path(root)
    return (*pair_audit_directories(root/'development'),*(root/'cases'/case/'roles'/role/'backend'
        for case in CASES for role in ('policy','final_simulator')))


def recover_d91(root,*,seconds,api_factory=None):
    from .harbor_supervisor import cleanup_resources
    return cleanup_resources(root,(),seconds=seconds,api_factory=api_factory,_audit_directories=audit_directories(root))


def fixed_policy(adapter):
    source=adapter.root/'src/caesrbench/tasks/d9_1_inhand/interface.py'
    tree=ast.parse(source.read_text())
    template=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign)
        and any(isinstance(target,ast.Name) and target.id=='POLICY_TEMPLATE' for target in node.targets))
    if not isinstance(template,str) or len(template)>65536:raise ContractError('Original public D9.1 policy template required')
    return {'submission.json':dict(schema_version='c3-policy-v2',profile=adapter.profile.data['profile'],
                command=['python3','/submission/policy.py']),
            'policy.py':template,'summary.md':'Original public stop-policy template; model-free native transport diagnostic.\n'}


def policy_development_script(files):
    # Public SDK get_time/observe retains the same task visibility behavior.
    json_files={name:value for name,value in files.items() if not isinstance(value,str)}
    script=development_script(json_files)
    for name,value in files.items():
        if isinstance(value,str):script+='(root/'+repr(name)+').write_text('+repr(value)+')\n'
    return script


def verify_case_release(request,frozen,release_path,release_sha,prior_receipts):
    request.verify();frozen.verify(request)
    raw=Path(release_path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=release_sha or json.loads(raw)!=asdict(request.development):
        raise ContractError('D9.1 original development release changed')
    cleanup=request.development.cleanup
    if (cleanup.get('cleanup_confirmed') is not True or cleanup.get('independent_api',{}).get('cleanup_confirmed') is not True
            or cleanup.get('native_backend',{}).get('local_backend_cleanup_confirmed') is not True
            or len(cleanup.get('resources',[]))!=2):raise ContractError('Both D9 development roles require observed release')
    expected=CASES[:CASES.index(request.case_id)]
    if tuple(row['case_id'] for row in prior_receipts)!=expected:raise ContractError('D9.1 cannot skip/reorder/retry original cases')
    for row in prior_receipts:
        raw=Path(row['path']).read_bytes();value=json.loads(raw)
        if (hashlib.sha256(raw).hexdigest()!=row['sha256'] or value.get('cleanup_confirmed') is not True
                or value.get('case_id')!=row['case_id'] or value.get('accepted_receipt_sha256')!=frozen.accepted.receipt_sha256):
            raise ContractError('Previous D9 case pair release/accepted program changed')


async def run_native_d91(request,runtime,directory,*,source_inventory,launch_check):
    root=Path(directory);root.mkdir(parents=True,exist_ok=False)
    adapter=D9PolicyAdapter(request.binding,request.package_root,request.context,source_inventory)
    if (request.binding.task_id!='D9.1' or request.case_id!='dev_1' or
            request.identity!=adapter.development_request(request.controls,case='dev_1').identity):
        raise ContractError('Exact D9.1 fixed development request required')
    development=D91PairAllocation(request,root/'development',runtime=runtime,launch_check=launch_check)
    pairs=[];receipts=[];case_evidence=[]
    try:
        await development.allocate();await development.provision()
        services=D71Services(development,runtime)
        remaining=development.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Original D9 development setup exhausted')
        async with asyncio.timeout(remaining):await services.prepare()
        await services.activate()
        session=NativeDevelopment(development,services,recovery=recover_pair)
        files=fixed_policy(adapter);script=policy_development_script(files)
        remaining=min(120.,session.remaining())
        if remaining<=0:raise TimeoutError('Original D9 development clock exhausted')
        result=await services.agent.execute(['python3','-c',script],remaining)
        if result.get('exit_code')!=0 or result.get('cleanup_confirmed') is not True:
            raise ContractError('D9 fixed guest packaging/cleanup failed')
        sdk=[json.loads(line.split('=',1)[1]) for line in result.get('stdout','').splitlines() if line.startswith('HARBOR_D81=')]
        if len(sdk)!=1:raise ContractError('Single native development SDK receipt required')
        for value in sdk[0].values():
            if (value.get('ok') is not True or value.get('protocol_version')!=request.context.contract.protocol_version
                    or value.get('contract_sha256')!=request.context.contract.digest):raise ContractError('D9 development SDK identity differs')
        observed=sdk[0]['time'].get('remaining_seconds')
        if (type(observed) not in (int,float) or not math.isfinite(observed) or not 0<observed<=3600
                or sdk[0]['time'].get('control_ticks')!=0):raise ContractError('D9 development original clock/zero-action proof differs')
        source=root/'candidate';source.mkdir()
        end=min(session.active_clock.deadline.end,time.monotonic()+request.controls.transfer_seconds)
        for name,value in files.items():
            remaining=end-time.monotonic()
            if remaining<=0:raise TimeoutError('Original D9 candidate transfer exhausted')
            await services.agent.get_file('/workspace/session/work/submission/'+name,source/name,max_bytes=65536,timeout=remaining)
            observed=(source/name).read_text() if isinstance(value,str) else json.loads((source/name).read_bytes())
            if observed!=value:raise ContractError('D9 fixed candidate bytes differ')
        expected=services.processes['proxy']
        stopped=json.loads(await services.agent.trusted_exec(['/usr/bin/python3','-c',STOP,json.dumps(expected)],timeout=12))
        def quiescent():return (result.get('exit_code')==0 and result.get('cleanup_confirmed') is True
            and stopped.get('stopped') is True and all(stopped.get(key)==expected[key] for key in ('pid','start')))
        if not quiescent():raise ContractError('D9 actual development writers did not stop')
        (root/'writer-quiescence.json').write_bytes(canonical_bytes(dict(guest_exit_code=result['exit_code'],
            guest_cleanup_confirmed=result['cleanup_confirmed'],proxy_expected=expected,proxy_stop=stopped,
            quiescent=quiescent()))+b'\n')
        services.agent.c3_required_service_pid=None
        frozen=adapter.freeze(session,source,root/'freeze',stop_writers=quiescent)
        released=await adapter.release_development(session,frozen)
        release_path=root/'development-release.json';release_path.write_bytes(canonical_bytes(asdict(released))+b'\n')
        release_sha=hashlib.sha256(release_path.read_bytes()).hexdigest()
        requests=adapter.policy_requests(frozen,released,request.controls)
        if tuple(r.case_id for r in requests)!=CASES:raise ContractError('Original six D9.1 cases required')
        queue_left=request.controls.queue_seconds-development.queue_elapsed
        used={field:{getattr(r,field) for r in development.resources} for field in ('uid','workload_uid','workspace_id')}
        (root/'cases').mkdir()
        for final in requests:
            async def guarded(final=final):
                value=launch_check()
                import inspect
                if inspect.isawaitable(value):value=await value
                if value is False:raise ContractError('D9 case launch denied')
                verify_case_release(final,frozen,release_path,release_sha,receipts)
            pair=D91PolicyAllocation(final,root/'cases'/final.case_id,runtime=runtime,launch_check=guarded)
            pairs.append(pair);pair.queue_allowance=queue_left
            await pair.allocate();queue_left-=pair.queue_elapsed
            await pair.provision()
            for field in used:
                current={getattr(r,field) for r in pair.resources}
                if len(current)!=2 or current&used[field]:raise ContractError('D9 reused an earlier role allocation/workspace')
                used[field].update(current)
            services=D71Services(pair,runtime)
            remaining=pair.setup_deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('Original D9 case setup exhausted')
            async with asyncio.timeout(remaining):
                await services.prepare()
                frozen.verify(final)
                await services.agent.put_directory(frozen.accepted.directory/'artifact','/workspace/session/work/submission',
                    max_bytes=final.controls.transfer.max_bytes,exclude_python_cache=False)
            await services.activate()
            case=await evaluate_native_case(pair,services,adapter,frozen)
            output=pair.directory/'case.json';output.write_bytes(canonical_bytes(case['report'])+b'\n')
            if output.stat().st_size>4*1024**2:raise ContractError('D9 native case report transfer bound exceeded')
            local=await pair.close()
            cleanup=await asyncio.to_thread(recover_d91,root,seconds=request.controls.cleanup_seconds)
            if local['local_backend_cleanup_confirmed'] is not True or cleanup['cleanup_confirmed'] is not True:
                raise ContractError('D9 case resources were not independently released')
            value=dict(case_id=final.case_id,request_sha256=final.sha256,cleanup_confirmed=True,
                accepted_receipt_sha256=frozen.accepted.receipt_sha256,resources=[asdict(r) for r in pair.resources],
                native_backend=local,independent_api=cleanup,clock=services.clock.wire,report_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
            path=pair.directory/'release.json';path.write_bytes(canonical_bytes(value)+b'\n')
            receipts.append(dict(case_id=final.case_id,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            case_evidence.append(case)
        frozen.verify(requests[-1])
        converted=adapter.decoder.decode_case_reports('D9.1',[case['report'] for case in case_evidence],cleanup_confirmed=True)
        result=dict(scope='cluster_diagnostic',primary_score=None,qualification_passed=False,model_calls=0,
            allocation_retries=0,case_count=6,cases=case_evidence,diagnostic_projection=converted,
            accepted_receipt_sha256=frozen.accepted.receipt_sha256,native_freeze_sha256=frozen.native_receipt.sha256,
            development_release_sha256=release_sha,case_release_receipts=receipts,queue_seconds_remaining=queue_left)
        raw=canonical_bytes(result)+b'\n'
        if len(raw)>4*1024**2:raise ContractError('D9 aggregate controller receipt bound exceeded')
        (root/'d91-pending.json').write_bytes(raw)
        return result
    finally:
        for pair in reversed(pairs):await pair.close()
        await development.close()
