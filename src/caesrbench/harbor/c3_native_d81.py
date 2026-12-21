"""Finite D8.1 development/freeze/release/fresh-replay diagnostic, no model.

The same original task adapter validates and freezes actual guest-written data.
A separate supervisor authorizes each POST and reconciles all three resources.
"""
from __future__ import annotations
import asyncio
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time

from .c3_pair_run import D71Services, STOP, PRIVATE
from .c3_pair_transport import D81PairAllocation,D81ReplayAllocation,pair_audit_directories,recover_pair
from .c3_native_replay import run_native_replay
from .schema import ContractError,canonical_bytes
from .tasks.d8_replay import D8ReplayAdapter
from .tasks.d8 import task_spec,case_report


def audit_directories(root):
    root=Path(root)
    return (*pair_audit_directories(root/'development'),root/'replay/roles/replay/backend')


def recover_d81(root,*,seconds,api_factory=None):
    from .harbor_supervisor import cleanup_resources
    return cleanup_resources(root,(),seconds=seconds,api_factory=api_factory,
        _audit_directories=audit_directories(root))


def fixed_submission(adapter):
    """One reviewed, deterministic midpoint row; never a solver/agent artifact."""
    spec=task_spec(adapter.binding.task_id,adapter.repository)
    row=[field.allowed_values[0] if field.allowed_values else (low+high)/2
        for field in spec.actions for low,high in zip(field.low,field.high)]
    spec.validate_action(spec.action_dict(row))
    return {'submission.json':dict(schema_version='c3-plan-v2',profile=adapter.profile.data['profile'],actions='actions.json'),
            'actions.json':dict(control_dt_s=spec.control_dt_s,columns=spec.action_columns,actions=[row])}


def development_script(files):
    return ("import json,pathlib,sys\nsys.path.insert(0,'/public')\nfrom c3_client import Client\n"
        "c=Client();t=c.get_time();o=c.observe(include_images=False)\n"
        "assert t.get('ok') is True and o.get('ok') is True\n"
        "root=pathlib.Path('/work/submission');root.mkdir(exist_ok=False)\n"
        "files=json.loads("+repr(json.dumps(files))+ ")\n"
        "for name,value in files.items():(root/name).write_text(json.dumps(value,sort_keys=True)+'\\n')\n"
        "print('HARBOR_D81='+json.dumps({'time':t,'observe':{'ok':o.get('ok'),"
        "'protocol_version':o.get('protocol_version'),'contract_sha256':o.get('contract_sha256')}}))\n")


class NativeDevelopment:
    """Minimal actual-session view consumed by the existing task freeze adapter."""
    def __init__(self,pair,services,*,recovery=None):
        self.request=pair.request;self.pair=pair;self.active_clock=services.clock
        self.state='active';self.clock=time.monotonic;self.wall_clock=time.time;self.recovery=recovery or recover_pair
        self.cleanup=None
    def remaining(self):return max(0.,self.active_clock.deadline.end-self.clock())
    async def close(self):
        if self.cleanup is not None:return self.cleanup
        local=await self.pair.close()
        remote=await asyncio.to_thread(self.recovery,self.pair.directory,seconds=self.request.controls.cleanup_seconds)
        self.cleanup=dict(cleanup_confirmed=local['local_backend_cleanup_confirmed'] and remote['cleanup_confirmed'],
            native_backend=local,independent_api=remote,
            resources=[asdict(r) for r in self.pair.resources])
        self.state='closed' if self.cleanup['cleanup_confirmed'] else 'unknown'
        return self.cleanup


def verify_release_gate(request,frozen,release_path,release_sha256,development_resources):
    """Every replay POST consumes the unchanged acceptance and observed release."""
    request.verify();frozen.verify(request)
    raw=Path(release_path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=release_sha256:raise ContractError('Development release receipt changed')
    value=json.loads(raw)
    expected=[asdict(r) for r in development_resources]
    if (value!=asdict(request.development) or value['cleanup'].get('cleanup_confirmed') is not True
            or value['cleanup'].get('resources')!=expected
            or value['cleanup'].get('independent_api',{}).get('cleanup_confirmed') is not True
            or value['cleanup'].get('native_backend',{}).get('local_backend_cleanup_confirmed') is not True
            or len(expected)!=2):raise ContractError('Both original development resources must be released')


async def run_native_d81(request,runtime,directory,*,launch_check):
    root=Path(directory);root.mkdir(parents=True,exist_ok=False)
    adapter=D8ReplayAdapter(request.binding,request.profile,request.package_root,request.context,repository=request.package_root)
    adapter.verify()
    if request.identity!=adapter.development_request(request.controls).identity:
        raise ContractError('Exact D8.1 development adapter request required')
    pair=D81PairAllocation(request,root/'development',runtime=runtime,launch_check=launch_check)
    replay=None
    try:
        await pair.allocate();await pair.provision()
        services=D71Services(pair,runtime)
        remaining=pair.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Original development setup deadline exhausted')
        async with asyncio.timeout(remaining):await services.prepare()
        await services.activate()
        session=NativeDevelopment(pair,services)
        files=fixed_submission(adapter);script=development_script(files)
        remaining=min(120,session.remaining())
        if remaining<=0:raise TimeoutError('Original development activity exhausted')
        result=await services.agent.execute(['python3','-c',script],remaining)
        if result.get('exit_code')!=0 or result.get('cleanup_confirmed') is not True:
            raise ContractError('Fixed D8.1 SDK/packaging command did not stop cleanly')
        rows=[json.loads(line.split('=',1)[1]) for line in result.get('stdout','').splitlines() if line.startswith('HARBOR_D81=')]
        if len(rows)!=1:raise ContractError('Single native SDK observation required')
        for response in rows[0].values():
            if (response.get('ok') is not True or response.get('protocol_version')!=request.context.contract.protocol_version
                    or response.get('contract_sha256')!=request.context.contract.digest):
                raise ContractError('D8.1 SDK contract differs')
        remaining=rows[0]['time'].get('remaining_seconds')
        if type(remaining) not in (int,float) or not 0<remaining<=3600:raise ContractError('D8.1 SDK clock differs')
        source=root/'candidate';source.mkdir()
        end=min(session.active_clock.deadline.end,time.monotonic()+request.controls.transfer_seconds)
        for name,value in files.items():
            remaining=end-time.monotonic()
            if remaining<=0:raise TimeoutError('Development candidate transfer exhausted original deadline')
            await services.agent.get_file('/workspace/session/work/submission/'+name,source/name,max_bytes=1024**2,timeout=remaining)
            if json.loads((source/name).read_bytes())!=value:raise ContractError('Guest candidate differs from fixed diagnostic')
        stopped=json.loads(await services.agent.trusted_exec(['/usr/bin/python3','-c',STOP,
            json.dumps(services.processes['proxy'])],timeout=12))
        expected_proxy=services.processes['proxy']
        quiescence=dict(guest_exit_code=result.get('exit_code'),guest_cleanup_confirmed=result.get('cleanup_confirmed'),
            proxy_stop=stopped,expected_proxy=dict(expected_proxy),writers_may_resume=False)
        def stopped_writers():
            return (quiescence['guest_exit_code']==0 and quiescence['guest_cleanup_confirmed'] is True
                and quiescence['writers_may_resume'] is False and stopped.get('stopped') is True
                and all(stopped.get(key)==expected_proxy[key] for key in ('pid','start')))
        if not stopped_writers():raise ContractError('Development writer/proxy stop unconfirmed')
        services.agent.c3_required_service_pid=None
        (root/'writer-quiescence.json').write_bytes(canonical_bytes(quiescence)+b'\n')
        frozen=adapter.freeze(session,source=source,destination=root/'freeze',stop_writers=stopped_writers)
        final_request=await adapter.release_to_replay(session,frozen)
        release_path=root/'development-release.json';release_path.write_bytes(canonical_bytes(asdict(final_request.development))+b'\n')
        release_sha=hashlib.sha256(release_path.read_bytes()).hexdigest()
        async def replay_launch():
            value=launch_check()
            import inspect
            if inspect.isawaitable(value):value=await value
            if value is False:raise ContractError('Replay launch guard denied')
            verify_release_gate(final_request,frozen,release_path,release_sha,pair.resources)
        replay=D81ReplayAllocation(final_request,root/'replay',runtime=runtime,launch_check=replay_launch)
        replay.queue_allowance=request.controls.queue_seconds-pair.queue_elapsed
        await replay.allocate();await replay.provision()
        for field in ('uid','workload_uid','workspace_id'):
            if getattr(replay.resources[0],field) in {getattr(r,field) for r in pair.resources}:
                raise ContractError('Final replay reused a development allocation')
        report=await run_native_replay(replay,runtime,adapter,frozen)
        closed=await replay.close()
        cleanup=await asyncio.to_thread(recover_d81,root,seconds=request.controls.cleanup_seconds)
        if not closed['local_backend_cleanup_confirmed'] or not cleanup['cleanup_confirmed']:
            raise ContractError('D8.1 replay cleanup remains unknown')
        native=frozen.verify(final_request)
        original=report['report']
        legacy=dict(task_id='D8.1',status='evaluated',cleanup_confirmed=True,
            score=original.get('result',{}).get('score'),result=original.get('result'),
            evaluation=dict(status='passed',cleanup_confirmed=True,frozen=native,replay=original))
        decoded=case_report('D8.1',legacy)
        evidence=dict(scope='cluster_diagnostic',primary_score=None,qualification_passed=False,
            model_calls=0,allocation_retries=0,development_clock=services.clock.wire,replay=report,
            diagnostic_case=decoded.data,development_release_sha256=release_sha,
            accepted_receipt_sha256=frozen.accepted.receipt_sha256,native_freeze_sha256=frozen.native_receipt.sha256,
            sdk=rows[0],writer_quiescence=quiescence,script_sha256=hashlib.sha256(script.encode()).hexdigest(),
            resources=[asdict(r) for r in (*pair.resources,*replay.resources)],cleanup=cleanup)
        (root/'d81-pending.json').write_bytes(canonical_bytes(evidence)+b'\n')
        return evidence
    finally:
        if replay is not None:await replay.close()
        await pair.close()
