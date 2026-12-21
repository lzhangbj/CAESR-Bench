"""Finite native D6.2 first-case diagnostic with independent Pod recovery.

No model, development stage, retry, alternate candidate or qualification result.
The parent owns recovery even when the controller worker dies. Shared pipeline
receipts own stage deadlines and enforce execution release before the judge.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import sys
import time
import zlib

from .artifact_backend import _guarded_sandbox, controller_code_identity
from .d62_diagnostic import D62RuntimeBundle, diagnostic_profile, load_prepared_inputs, sha, _trusted, _write
from .diagnostics import DiagnosticLimits
from .schema import ContractError, canonical_bytes, digest
from .d62_recovery import SCHEMA as RECOVERY_BACKEND, released_execution, verify_released_resources

CASE='test_H1_a'
BACKEND='harbor-d62-native-v1'
SCHEDULED_BACKEND='harbor-d62-native-v2'
MANIFEST='57c01f2f021c7b7ddd3a45993546316e138c663517ff9bc9cc2ab863a4e92211'
LIMITS=DiagnosticLimits(queue_seconds=300,setup_seconds=600,transfer_seconds=600,cleanup_seconds=120,
    controller_cpu=2,controller_memory_mib=4096,controller_storage_bytes=256*1024**3,
    transfer_max_bytes=64*1024**3,transfer_max_entries=250000,transfer_max_metadata_bytes=128*1024**2)


def native_profile(stage):
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    selected=next(s for s in diagnostic_profile().stages if s.stage_id==stage)
    if stage not in ('execution','judge'):raise ContractError('Only execution and judge are admitted')
    selected.resource_request()
    row=selected.data['resources']
    return ExecutionProfile(cpu_cores=row['cpu_limit'],memory_mib=row['memory_limit_mib'],
        workspace_mib=row['workspace_mib'],gpu_count=row['gpu_count'],command_wall_seconds=selected.data['active_seconds'],
        runtime_storage_mib=row['runtime_mib'],workspace_medium='Disk',guest_processes=256,
        guest_open_files=1024,guest_file_bytes=row['workspace_mib']*1024**2)


def projection(data, destination):
    """D6's explicit namespace, including the original submission/upstream paths."""
    from .artifact_data import guest_path
    data.verify();root=_trusted(destination);root.mkdir(parents=True,exist_ok=False);seen=set();mounts=set()
    for item in data.inputs.values():
        target=guest_path(item.guest_path)
        allowed=(target.startswith('/public/') or target.startswith('/package/') or
                 item.source=='accepted' and target=='/work/submission' or item.source=='stage' and target=='/upstream')
        if not allowed:raise ContractError('Unsupported D6 projection namespace')
        mounts.add('/work/submission' if target=='/work/submission' else '/'+target.split('/')[1])
        for name,identity in item.files.items():
            guest=target if item.path and name==item.path else target+'/'+name.removeprefix(item.path+'/' if item.path else '')
            if guest in seen:raise ContractError('D6 projection collision')
            seen.add(guest);identity.verify(item.root);out=root/guest.lstrip('/');out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(item.root/name,out);out.chmod(0o444|((item.root/name).stat().st_mode&0o111))
            if sha(out)!=identity.sha256:raise ContractError('D6 projection hash drift')
        if not item.files:(root/target.lstrip('/')).mkdir(parents=True,exist_ok=True)
    for guest,raw in data.configs.items():
        if guest!='/stage/d6-judge.json':raise ContractError('Unexpected generated D6 config')
        out=root/guest.lstrip('/');out.parent.mkdir(parents=True,exist_ok=True)
        with out.open('xb') as stream:stream.write(raw)
        out.chmod(0o444);mounts.add('/stage')
    data.verify()
    return root,sorted(mounts)


def workspace_preflight(data):
    """Fixed candidate capacity, not a claim that every legal 5 GiB input fits."""
    payload=allocated=entries=0
    for item in data.inputs.values():
        for name,identity in item.files.items():
            identity.verify(item.root);row=(item.root/name).stat();payload+=row.st_size
            allocated+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096);entries+=1
    payload+=sum(map(len,data.configs.values()))
    allocated+=sum(((len(raw)+4095)//4096)*4096 for raw in data.configs.values())
    # Cover input directory metadata, bounded runsc/bootstrap, command logs and
    # transfer metadata without charging the separate rootfs runtime volume.
    overhead=256*1024**2; scratch=8*1024**3; capacity=13*1024**3
    required=allocated+overhead+scratch
    if required>capacity:raise ContractError('Fixed D6 inputs plus scratch/logs exceed original 13 GiB')
    return dict(projected_apparent_bytes=payload,projected_allocation_upper_bytes=allocated,
        projected_files=entries,scratch_allowance_bytes=scratch,bootstrap_logs_metadata_allowance_bytes=overhead,
        required_bytes=required,workspace_bytes=capacity,headroom_bytes=capacity-required,
        fixed_candidate_only=True,maximum_legal_candidate_capacity_proven=False,
        sampled_runtime_enforcement=True,hard_filesystem_quota=False)


BOOTSTRAP=r'''
import base64,hashlib,json,pathlib,sys,zlib
request=json.loads(sys.stdin.buffer.read(12*1024**2+1));base=pathlib.Path('/workspace/session');base.mkdir(exist_ok=False)
sources=json.loads(zlib.decompress(base64.b64decode(request['sources'])))
for name,source in sources.items():
 if name.startswith('/') or '..' in pathlib.PurePosixPath(name).parts:raise ValueError('Bootstrap source path')
 p=base/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(source)
sys.path.insert(0,str(base/'src'))
from caesrbench.runtime.probes import session_worker
(base/'profile.json').write_text(json.dumps(request['profile']))
for name in ('work','logs'):(base/name).mkdir()
session_worker.install_runtime()
pathlib.Path('/workspace/worker.py').write_text("import sys;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.d62_native_worker import main;main()\n")
print(json.dumps({'runsc_sha256':hashlib.sha256((base/'runtime/runsc').read_bytes()).hexdigest(),'host_os_files_added':0}))
'''


class D62NativeProvider:
    """One ordered execution/judge pair with one resource owner and no retry."""
    backend_id=BACKEND

    def __init__(self,runtime,launch_check,*,scheduling=None,creation_budget=None):
        if type(runtime) is not D62RuntimeBundle or runtime.manifest_sha256!=MANIFEST or not callable(launch_check):
            raise ContractError('Pinned D6 runtime and independent launch guard required')
        self.runtime=runtime;self.launch_check=launch_check;self.next_stage=0
        self.scheduling,self.creation_budget=scheduling,creation_budget

    def __call__(self,request):
        if self.next_stage>=2 or request.invocation.stage_id!=('execution','judge')[self.next_stage]:
            raise ContractError('D6 provider permits one serial execution/judge pair without retry')
        if request.invocation.stage_id=='judge':
            if request.upstream is None or request.upstream.verify().get('cleanup_confirmed') is not True:
                raise ContractError('Execution release required before constructing judge')
        options={} if self.scheduling is None else dict(scheduling=self.scheduling,creation_budget=self.creation_budget)
        backend=D62NativeBackend(request,self.runtime,self.launch_check,**options)
        self.next_stage+=1
        return backend


class D62NativeBackend:
    def __init__(self,request,runtime,launch_check,*,scheduling=None,creation_budget=None):
        self.request=request;self.runtime=runtime;self.launch_check=launch_check;self.sandbox=None;self.outcome=None
        self.scheduling,self.creation_budget=scheduling,creation_budget
        if (request.binding.task_id!='D6.2' or request.case_id!=CASE or request.invocation.case_key!=CASE
                or request.invocation.stage_id not in ('execution','judge')
                or request.profile.sha256!=diagnostic_profile().sha256 or request.data is None
                or request.controls!=LIMITS.control_limits()):raise ContractError('Exact scoped D6 native request required')
        from .artifact_data import resolve_data
        adapter,binding,accepted=load_prepared_inputs(Path(request.package_root).parent)
        if binding!=request.binding or accepted.receipt_sha256!=request.accepted.receipt_sha256:
            raise ContractError('Native D6 request differs from frozen fixed inputs')
        original=next(x for x in adapter.post_submit_stages(binding,accepted.verify())[:2] if x.stage_id==request.invocation.stage_id)
        if original!=request.invocation:raise ContractError('Native D6 original command or input plan changed')
        resolved=resolve_data(original.data_plan,binding=binding,profile=request.profile,invocation=original,
            package_root=adapter.root,accepted=accepted,case_id=CASE,predecessors=request.predecessors)
        if request.data.sha256!=resolved.sha256:raise ContractError('Native D6 resolved projection changed')
        request.data.verify()
        self.stage=request.invocation.stage_id;self.profile=native_profile(self.stage)
        if request.resource_request!=next(s for s in request.profile.stages if s.stage_id==self.stage).resource_request():
            raise ContractError('D6 resources changed')
        self.capacity=workspace_preflight(request.data) if self.stage=='execution' else None

    @property
    def setup_deadline(self):return getattr(self.sandbox,'setup_deadline',None)

    async def allocate(self):
        if self.sandbox is not None:raise ContractError('No D6 allocation retries')
        await asyncio.to_thread(self.runtime.verify)
        await self.launch_check()
        from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
        class Sandbox(_guarded_sandbox(KubernetesSandbox,self.launch_check,
                scheduling=self.scheduling,creation_budget=self.creation_budget)):
            def _transfer_command(self,argv,seconds):
                return ['kubectl','--kubeconfig',str(self.directory/'kubeconfig.json'),'--cache-dir',str(self.directory/'discovery'),
                    '--request-timeout='+str(int(seconds)+10)+'s','exec','-i',self.name,'--',*argv]
        self.sandbox=Sandbox(self.request.directory/'backend',phase_seconds=self.profile.command_wall_seconds,
            wheel=b'',profile=self.profile,queue_seconds=300)
        return await self.sandbox.prepare_allocation(setup_seconds=600,cleanup_seconds=120,transfer_seconds=600,training_pool=True)

    async def setup(self):
        from . import d62_native_worker,d62_native_stream
        from .artifact_stream import _pipe,transfer_tree
        from caesrbench.runtime.kubernetes_backend import verify_spec
        r,s=self.request,self.sandbox
        async def prepare():
            while True:
                pod=await s._api(s.api.pods+'/'+s.name);verify_spec(pod,s._allocation_spec);s._capture_ownership(pod)
                if pod.get('status',{}).get('phase') in ('Failed','Succeeded'):raise ContractError('Pod ended during D6 setup')
                statuses=pod.get('status',{}).get('containerStatuses',[])
                if statuses and statuses[0].get('ready'):s._record('running.json',pod);break
                await asyncio.sleep(.5)
            sources=json.loads(zlib.decompress(base64.b64decode(s._allocation_sources)))
            sources['src/caesrbench/harbor/__init__.py']=Path(__file__).with_name('__init__.py').read_text()
            sources['src/caesrbench/harbor/d62_native_worker.py']=Path(d62_native_worker.__file__).read_text()
            sources['src/caesrbench/runtime/probes/session_worker.py']=Path(__file__).parents[1].joinpath('runtime/probes/session_worker.py').read_text()
            body=dict(sources=base64.b64encode(zlib.compress(json.dumps(sources).encode())).decode(),profile=self.profile.to_dict())
            report={'bootstrap':json.loads(await s._exec(['/usr/bin/python3','-c',BOOTSTRAP],canonical_bytes(body),timeout=min(180,self.setup_deadline-time.monotonic())))}
            manifest=self.runtime.verify();metadata={k:manifest[k] for k in ('files','symlinks','oci','payload_bytes')}
            metadata_sha=digest(metadata);remaining=self.setup_deadline-time.monotonic()
            report['rootfs']=await _pipe([sys.executable,'-B',d62_native_stream.__file__,'send',str(self.runtime.directory),str(remaining)],
                s._transfer_command(['/usr/bin/python3','-c',Path(d62_native_stream.__file__).read_text(),'receive','/runtime/rootfs',str(remaining),metadata_sha],remaining),remaining)
            from .tasks import d6_runtime_probe
            probe_source=Path(d6_runtime_probe.__file__).read_text()
            probe_manifest={'files':[dict(path='/runtime/'+name.removeprefix('opt/d62/') if name.startswith('opt/d62/') else '/'+name,
                kind='file',**row) for name,row in manifest['files'].items()]}
            probe_payload=dict(source=probe_source,manifest=probe_manifest)
            writer="import json,pathlib,sys;v=json.load(sys.stdin);p=pathlib.Path('/runtime/probe');p.mkdir();(p/'probe.py').write_text(v['source']);(p/'manifest.json').write_text(json.dumps(v['manifest']));print('{}')"
            await s._exec(['/usr/bin/python3','-c',writer],canonical_bytes(probe_payload),timeout=min(30,self.setup_deadline-time.monotonic()))
            report['probe_identity']=dict(source_sha256=hashlib.sha256(probe_source.encode()).hexdigest(),
                installed_closure_sha256=digest(probe_manifest),runtime_manifest_sha256=self.runtime.manifest_sha256,
                scope='Original eight algebra comparisons and mapped-file verifier against newly sealed rootfs')
            projected,mounts=await asyncio.to_thread(projection,r.data,r.directory/'projection')
            remaining=min(600,self.setup_deadline-time.monotonic())
            report['inputs']=await transfer_tree(s,projected,'/workspace/session/work/staging',upload=True,
                max_bytes=13*1024**3 if self.stage=='execution' else 64*1024**3,protection=r.controls.transfer,seconds=remaining)
            code_sha=None;inventory_sha=None
            if self.stage=='judge':
                code=controller_code_identity();payload=r.directory/'judge-code';(payload/'caesrbench').mkdir(parents=True)
                for name,expected in code['files'].items():
                    source=Path(code['root'])/name;target=payload/'caesrbench'/name;target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(source,target)
                    if sha(target)!=expected:raise ContractError('Judge support code changed')
                code_sha=digest(code)
                inventory=payload/'controller-inventory.json'
                inventory.write_bytes(canonical_bytes(dict(files={'caesrbench/'+name:expected for name,expected in code['files'].items()},
                    controller_code_sha256=code_sha)))
                inventory_sha=sha(inventory)
                remaining=min(600,self.setup_deadline-time.monotonic())
                report['judge_code']=await transfer_tree(s,payload,'/workspace/session/work/code-staging',upload=True,
                    max_bytes=256*1024**2,protection=r.controls.transfer,seconds=remaining)
                mounts.append('/opt/vendor')
            finalize=r'''
import json,pathlib,sys
sys.path.insert(0,'/workspace/session/src')
from caesrbench.harbor.d62_native_worker import audit,install_controller
from caesrbench.runtime.execution_profiles import ExecutionProfile
b=pathlib.Path('/workspace/session');root=pathlib.Path('/runtime/rootfs');config=json.loads(sys.argv[1])
(b/'work/staging').rename(b/'inputs')
installed=None
if '/opt/vendor' in config['mounts']:
 installed=install_controller(b/'work/code-staging',pathlib.Path('/runtime/controller'),config['controller_inventory_sha256'])
for name in ('work','tmp','proc','probe',*map(lambda p:p.lstrip('/'),config['mounts'])):(root/name).mkdir(parents=True,exist_ok=True)
(b/'d62-stage.json').write_text(json.dumps(config))
report=audit(ExecutionProfile.from_dict(json.loads((b/'profile.json').read_text())),report_only=True)
report['controller_installation']=installed
print(json.dumps(report))
'''
            report['resources']=json.loads(await s._exec(['/usr/bin/python3','-c',finalize,json.dumps(dict(argv=list(r.invocation.argv),mounts=mounts,controller_inventory_sha256=inventory_sha))],
                timeout=min(30,self.setup_deadline-time.monotonic())))
            # Persist only bounded cgroup measurements even on rejection, before
            # setup cleanup removes the Pod. Never infer enforcement from limits.
            s._record('d62-resource-audit.json',report['resources'])
            if report['resources'].get('resource_limits_verified') is not True:
                raise ContractError(report['resources'].get('error','D6 resource audit failed'))
            report.update(fixed_capacity_preflight=self.capacity,judge_support_code_sha256=code_sha,qualification_passed=False)
            if self.stage=='judge':
                gpu=(await s._exec(['nvidia-smi','--query-gpu=name,uuid','--format=csv,noheader'],timeout=15)).decode('utf-8')
                if len(gpu.strip().splitlines())!=1 or 'H100' not in gpu:raise ContractError('Original judge requires one assigned H100')
                report['assigned_gpu']=gpu.strip()
            raw=await s._exec(['/usr/bin/python3','-c',
                "import sys,json;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.d62_native_worker import probe;print(json.dumps(probe()))"],
                timeout=min(70,self.setup_deadline-time.monotonic()))
            report['isolated_import_boundary_probe']=json.loads(raw)
            probe=report['isolated_import_boundary_probe']
            s._record('d62-setup-probe.json',probe)
            if probe.get('exit_code')!=0 or probe.get('cleanup_confirmed') is not True or probe.get('error'):
                raise ContractError('D6 isolated original runtime/setup boundary probe failed')
            s._record('d62-readiness.json',report)
            return report
        return await s.supervise_setup(prepare)

    async def execute(self,seconds):
        from .pipeline import StageExecution
        from .artifact_stream import program
        if self.outcome is not None:raise ContractError('No D6 command retries')
        started=time.monotonic()
        result=await self.sandbox.execute(list(self.request.invocation.argv),seconds)
        clean=result.get('cleanup_confirmed') is True
        status=('infrastructure_error' if result.get('error') or not clean else
                'completed' if result.get('exit_code')==0 else 'candidate_failed' if self.stage=='execution' else 'infrastructure_error')
        if status=='completed':
            remaining=seconds-(time.monotonic()-started)
            if remaining<=0:raise TimeoutError('Original D6 deadline exhausted before capture validation')
            checked=json.loads(await self.sandbox._exec(['/usr/bin/python3','-c',program(),'capture',
                '/workspace/session/work/output','/workspace/session/work/capture',
                json.dumps(list(self.request.invocation.expected_outputs)),str(64*1024**3)],timeout=min(30,remaining)))
            result['capture_validation']=checked
            if checked.get('valid') is not True:
                status='candidate_failed' if self.stage=='execution' else 'infrastructure_error'
        self.outcome=StageExecution(status,clean,dict(native=result,data_sha256=self.request.data.sha256,
            runtime_manifest_sha256=self.runtime.manifest_sha256,qualified=False))
        return self.outcome

    async def collect(self,destination):
        from .artifact_stream import transfer_tree
        if self.outcome is None or self.outcome.status not in ('completed','candidate_failed'):
            raise ContractError('Cannot collect uncertain D6 output')
        if self.outcome.status=='candidate_failed':Path(destination).mkdir(parents=True);return
        remote='/workspace/session/work/capture'
        await transfer_tree(self.sandbox,remote,destination,upload=False,max_bytes=64*1024**3,
            protection=self.request.controls.transfer,seconds=600)

    async def close(self):
        return dict(cleanup_confirmed=True if self.sandbox is None else await self.sandbox.close(),backend=BACKEND)


def load_plan(runtime,inputs,authorization_ref,not_before,expires_at,*,queue_start=None,released_execution_run=None):
    from .artifact_data import resolve_data
    if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (not_before,expires_at))
            or not 0<expires_at-not_before<=86400 or not isinstance(authorization_ref,str) or not authorization_ref.strip()):
        raise ContractError('Explicit finite original allocation window and authorization reference required')
    from importlib.metadata import version
    if version('harbor')!='0.25.0':raise ContractError('Pinned Harbor 0.25.0 controller required for the shared claim ledger')
    bundle=D62RuntimeBundle(_trusted(runtime),MANIFEST);bundle.verify()
    adapter,binding,accepted=load_prepared_inputs(inputs)
    plans=adapter.post_submit_stages(binding,accepted.verify())[:2]
    data=resolve_data(plans[0].data_plan,binding=binding,profile=diagnostic_profile(),invocation=plans[0],
        package_root=adapter.root,accepted=accepted,case_id=CASE,predecessors={})
    from .artifact_groups import invocation_data
    plan=dict(schema=BACKEND,runtime=str(bundle.directory),runtime_manifest_sha256=MANIFEST,inputs=str(_trusted(inputs)),
        binding_sha256=binding.sha256,accepted_receipt_sha256=accepted.receipt_sha256,profile_sha256=diagnostic_profile().sha256,
        controller_code_sha256=digest(controller_code_identity()),controls=LIMITS.to_dict(),authorization_ref=authorization_ref,
        controller_runtime=dict(executable=sys.executable,executable_sha256=sha(sys.executable),python=sys.version,harbor_version=version('harbor')),
        not_before=not_before,expires_at=expires_at,
        invocation_sha256=digest([dict(stage_id=x.stage_id,case_id=x.case_key,**invocation_data(x)) for x in plans]),capacity=workspace_preflight(data),
        stages=[dict(stage=x.stage_id,argv=list(x.argv),profile=asdict(native_profile(x.stage_id))) for x in plans],
        max_pods=2,model_calls=0,development_pods=0,retries=0,qualification_passed=False,primary_score=None)
    if queue_start is not None:
        from .scheduling import SchedulingScope
        plan.update(schema=SCHEDULED_BACKEND,scheduling=SchedulingScope.create(queue_start=queue_start,units=2,max_attempts=1).data)
    if released_execution_run is not None:
        if queue_start is None:raise ContractError('Judge recovery requires an explicit single-attempt queue scope')
        descriptor,_=released_execution(released_execution_run,binding=binding,profile=diagnostic_profile(),accepted=accepted)
        plan.update(schema=RECOVERY_BACKEND,released_execution=descriptor,max_pods=1,
            stages=[s for s in plan['stages'] if s['stage']=='judge'],
            scheduling=SchedulingScope.create(queue_start=queue_start,units=1,max_attempts=1).data)
    return plan


def plan_stages(plan):return ('judge',) if plan['schema']==RECOVERY_BACKEND else ('execution','judge')


def outer_seconds(plan):
    stages=plan_stages(plan)
    return len(stages)*(300+600+600+120)+sum(native_profile(s).command_wall_seconds for s in stages)+120+(120 if plan['schema']==RECOVERY_BACKEND else 0)


def audit_directories(root,stages=('execution','judge')):return tuple(Path(root)/'stages'/s/'backend' for s in stages)


def recover(root,stages=('execution','judge')):
    from .harbor_supervisor import cleanup_resources
    return cleanup_resources(root,(),seconds=120,_audit_directories=audit_directories(root,stages))


def launch_authorization(plan):
    """Record the already authorized exact finite scope for the shared ledger."""
    identity=dict(schema='harbor-artifact-launch-v1',job=dict(scope='cluster_diagnostic',backend_id=BACKEND),
        plan_sha256=digest(plan),allow_models=False,reused_accepted_candidate=True)
    approval=dict(schema='harbor-artifact-launch-approval-v1',launch_sha256=digest(identity),
        purpose='bounded-existing-artifact-verification',scope='cluster_diagnostic',allow_models=False,
        not_before=plan['not_before'],expires_at=plan['expires_at'])
    return identity,approval


async def run_worker(root,plan):
    from .artifact import BackendRequest
    from .artifact_admission import ArtifactAdmission
    from .artifact_data import resolve_data
    from .pipeline import run_stage,ReleasedDevelopment
    from .harbor_entry import check_approval
    from .harbor_supervisor import _verify_worker_scope
    root=_trusted(root)
    spec=json.loads((root/'d62_supervisor.json').read_bytes());proof={'spec_sha256':sha(root/'d62_supervisor.json')}
    identity,approval=launch_authorization(plan)
    def guard():
        check_approval(approval,identity)
        _verify_worker_scope(root,proof,identity=identity,approval=approval,claim=spec['claim'],limits=LIMITS,
            case_stages=[[CASE,s] for s in plan_stages(plan)],schema='harbor-d62-native-supervisor-v1',spec_name='d62_supervisor.json')
        if digest(controller_code_identity())!=plan['controller_code_sha256']:raise ContractError('Controller installation changed')
        return True
    guard();adapter,binding,accepted=load_prepared_inputs(plan['inputs']);profile=diagnostic_profile();controls=LIMITS.control_limits()
    invocations=adapter.post_submit_stages(binding,accepted.verify())[:2]
    admission=ArtifactAdmission.create(binding=binding,profile=profile,controls=controls,backend_id=BACKEND,scope='cluster_diagnostic',
        authorization_ref=plan['authorization_ref'],not_before=plan['not_before'],expires_at=plan['expires_at'],
        invocation_sha256=plan['invocation_sha256'],case_ids=(CASE,),acknowledged_blockers=profile.blockers())
    _write(root/'admission.json',admission.data)
    released=ReleasedDevelopment(binding.sha256,accepted.receipt_sha256,dict(cleanup_confirmed=True,allocated=False,
        reason='Fixed maintainer acceptance; no development resources were allocated'))
    previous={};upstream=None
    recovery=plan['schema']==RECOVERY_BACKEND
    if recovery:
        descriptor,upstream=released_execution(plan['released_execution']['root'],binding=binding,
            profile=profile,accepted=accepted,expected=plan['released_execution'])
        # Fresh independent API observations are recorded in the new diagnostic;
        # the failed original run and its receipts are never rewritten.
        released_source=await asyncio.to_thread(verify_released_resources,root,descriptor)
        if released_source.get('confirmed') is not True:
            raise ContractError('Original execution/failed judge release independently unconfirmed')
        previous['execution']=upstream
        invocations=tuple(x for x in invocations if x.stage_id=='judge')
    async def authorize():
        guard();admission.validate(binding,profile,controls,CASE)
        admission.check_allocation(backend_id=BACKEND,scope='cluster_diagnostic')
    options={}
    if plan['schema'] in (SCHEDULED_BACKEND,RECOVERY_BACKEND):
        from .scheduling import SchedulingScope, PodCreationBudget
        scope=SchedulingScope.from_dict(plan['scheduling'])
        count=len(plan_stages(plan))
        if scope.data['units']!=count or scope.data['max_pod_creations']!=count or scope.data['max_attempts']!=1:
            raise ContractError('D6 scheduling must preserve the exact possible Pod creations')
        options=dict(scheduling=scope,creation_budget=PodCreationBudget(scope,ledger_path=root/'pod_creations.json'))
    runtime=D62RuntimeBundle(Path(plan['runtime']),MANIFEST)
    provider=None if recovery else D62NativeProvider(runtime,authorize,**options)
    for invocation in invocations:
        if upstream:upstream.verify()
        if invocation.stage_id=='judge' and not recovery:
            cleaned=await asyncio.to_thread(recover,root)
            if not cleaned['cleanup_confirmed']:raise ContractError('Execution resource release independently unconfirmed')
        data=resolve_data(invocation.data_plan,binding=binding,profile=profile,invocation=invocation,package_root=adapter.root,
            accepted=accepted,case_id=CASE,predecessors=previous)
        stage=next(s for s in profile.stages if s.stage_id==invocation.stage_id)
        request=BackendRequest(binding,profile,invocation,CASE,adapter.root,accepted,upstream,root/'stages'/invocation.stage_id,
            controls,{f.path:f for f in invocation.inputs},stage.resource_request(),previous.copy(),data)
        backend=D62NativeBackend(request,runtime,authorize,**options) if recovery else provider(request)
        upstream=await run_stage(binding=binding,profile=profile,package_root=adapter.root,accepted=accepted,
            stage_id=invocation.stage_id,case_id=CASE,destination=root/'receipts'/invocation.stage_id,controls=controls,
            factory=lambda:backend,upstream=upstream,development=released,diagnostic_plan=admission,
            data_predecessors=previous.copy(),resolved_data=data)
        previous[invocation.stage_id]=upstream
    _write(root/'pending_result.json',dict(schema=BACKEND,task_id='D6.2',case_id=CASE,qualification_passed=False,primary_score=None,
        stage_receipts={k:v.receipt_sha256 for k,v in previous.items()},native=json.loads((upstream.directory/'outputs/native.json').read_bytes()),
        recovered_execution=plan.get('released_execution')))


def main(argv=None):
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    q=sub.add_parser('plan');q.add_argument('--runtime',required=True);q.add_argument('--inputs',required=True)
    q.add_argument('--authorization-ref',required=True);q.add_argument('--output',required=True,type=Path)
    q.add_argument('--not-before',required=True,type=float);q.add_argument('--expires-at',required=True,type=float)
    q.add_argument('--queue-start',default='training',choices=('training'))
    q.add_argument('--released-execution-run',type=Path)
    for name in ('run','worker'):
        q=sub.add_parser(name);q.add_argument('--plan',required=True,type=Path);q.add_argument('--plan-sha256',required=True)
        q.add_argument('--output',required=True,type=Path)
    args=p.parse_args(argv)
    if args.action=='plan':
        plan=load_plan(args.runtime,args.inputs,args.authorization_ref,args.not_before,args.expires_at,
            queue_start=args.queue_start,released_execution_run=args.released_execution_run);_write(args.output,plan)
        print(json.dumps(dict(plan_sha256=sha(args.output),capacity=plan['capacity'])));return
    if sha(args.plan)!=args.plan_sha256:raise ContractError('Pinned launch plan changed')
    plan=json.loads(args.plan.read_bytes())
    if plan.get('schema') not in (BACKEND,SCHEDULED_BACKEND,RECOVERY_BACKEND):raise ContractError('Unknown D6 plan version')
    queue_start=None
    if plan['schema'] in (SCHEDULED_BACKEND,RECOVERY_BACKEND):
        from .scheduling import SchedulingScope
        queue_start=SchedulingScope.from_dict(plan['scheduling']).data['queue_order'][0]
    released_run=plan['released_execution']['root'] if plan['schema']==RECOVERY_BACKEND else None
    if load_plan(plan['runtime'],plan['inputs'],plan['authorization_ref'],plan['not_before'],plan['expires_at'],
            queue_start=queue_start,released_execution_run=released_run)!=plan:
        raise ContractError('Launch inputs or installation changed')
    if args.action=='worker':asyncio.run(run_worker(args.output,plan));return
    from .diagnostic_controller import run_controller
    from .harbor_entry import claim_approval
    from .d41 import _summary_protection
    identity,approval=launch_authorization(plan)
    args.output.mkdir(parents=True,exist_ok=False)
    claim=claim_approval(approval,identity,args.output)
    argv=[sys.executable,'-B','-m','caesrbench.harbor.d62_native','worker','--plan',str(args.plan.absolute()),
        '--plan-sha256',args.plan_sha256,'--output',str(args.output.absolute())]
    _write(args.output/'d62_supervisor.json',dict(schema='harbor-d62-native-supervisor-v1',root=str(args.output.absolute()),
        identity=identity,approval_sha256=digest(approval),claim=claim,limits=LIMITS.to_dict(),
        case_stages=[[CASE,s] for s in plan_stages(plan)],worker_argv=argv))
    old={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    interrupted=False
    def terminate(_signal,_frame):
        nonlocal interrupted
        if not interrupted:interrupted=True;raise KeyboardInterrupt('D6 supervisor cancelled')
    for sig in old:signal.signal(sig,terminate)
    try:
        result=run_controller(argv=argv,workdir=args.output,limits=LIMITS,
            wall_seconds=outer_seconds(plan),cleanup_remote=lambda r:recover(r,plan_stages(plan)))
    finally:
        for sig,handler in old.items():signal.signal(sig,handler)
    with _summary_protection(120):
        clean=result.get('local_cleanup_confirmed') is True and result.get('remote_cleanup_confirmed') is True
        pending=None
        if clean and result['status']=='completed':pending=json.loads((args.output/'pending_result.json').read_bytes())
        final=dict(schema=RECOVERY_BACKEND if released_run else BACKEND,status='diagnostic_completed' if pending is not None else 'infrastructure_error',
            cleanup_confirmed=clean,qualification_passed=False,primary_score=None,pending=pending)
        _write(args.output/'result.json',final)
    print(json.dumps(final));return 0 if pending is not None else 1


if __name__=='__main__':raise SystemExit(main())
