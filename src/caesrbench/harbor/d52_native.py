"""Typed D5.2 native gate and case stages; no constructor allocates resources."""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
from dataclasses import replace
import asyncio
import json
import inspect
from pathlib import Path
import shutil
import time

from .artifact_backend import NativeTransport,RuntimeBundle,C2_KIND,_guarded_sandbox,_sha,controller_code_identity,execution_profile,WORKSPACE_STAGE_MARKER
from .artifact_groups import LeaseIdentity,LeaseRelease,invocation_data
from .artifact_global import D52CaseRequest
from .d43_native import TransportRequest
from .d52_native_owner import OwnerClient,validate_release,units
from .d52_native_projection import project,capacity,PUBLIC,RUNTIME,copy_file
from .pipeline import StageExecution
from .schema import ContractError,FileIdentity,digest
from .scheduling import SchedulingScope,PodCreationBudget

MANIFEST='e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
BUILD_CAPTURE_BYTES=32*1024**2


def scoring_identity(bundle,*,required=False):
    if bundle is None:
        if required:raise ContractError('D5.2 native allocation requires pinned scoring dependencies v2')
        return None
    from .scoring_dependencies import PinnedScoringDependencies
    if type(bundle) is not PinnedScoringDependencies:raise ContractError('Exact pinned D5.2 scoring dependency bundle required')
    return bundle.identity


def backend_identity(binding,runtime,scheduling,*,recording=False,scoring_dependencies=None,
                     continuation=None,creation_ledger=None):
    geometry=scoring_identity(scoring_dependencies)
    value=dict(binding_sha256=binding.sha256,runtime=runtime.identity,
        scheduling=scheduling.data,controller_code_sha256=digest(controller_code_identity()),recording_only=recording)
    if geometry is not None:value['scoring_dependencies']=geometry
    if continuation is not None:
        if (type(continuation) is not dict or continuation.get('schema')!='harbor-d52-development-continuation-v1'
                or creation_ledger is None or scheduling.data['units']!=26 or recording):
            raise ContractError('Exact D5.2 development continuation identity required')
        value.update(continuation=continuation,creation_ledger=str(Path(creation_ledger).absolute()))
        return 'harbor-d52-native-development-v1:'+digest(value)
    if creation_ledger is not None:raise ContractError('D5.2 external ledger requires authenticated development')
    return ('harbor-d52-native-v2:' if geometry is not None else 'harbor-d52-native-v1:')+digest(value)


def verify_bound_runtime(binding,package_root,runtime):
    from .verification import published_result
    return published_result('d5.bound-runtime-v1',
        [str(Path(package_root).absolute()), binding.sha256, runtime.identity],
        lambda: _verify_bound_runtime(binding,package_root,runtime))


def _verify_bound_runtime(binding,package_root,runtime):
    """Authenticate the complete runtime through the exact package operation."""
    from .verification import verify_files
    root=Path(package_root).absolute()
    if runtime.root.absolute()!=root/RUNTIME:raise ContractError('D5.2 runtime must be the exact bound installed tree')
    descriptor=runtime.verify(full=False)
    expected={FileIdentity(RUNTIME+'/'+name,sha) for name,sha in descriptor['files'].items()}
    expected.add(FileIdentity(RUNTIME+'/runtime_manifest.json',runtime.manifest.sha256))
    declared={f for f in binding.runtime_files if f.path.startswith(RUNTIME+'/')}
    if expected!=declared:raise ContractError('D5.2 runtime manifest and complete bound inventory differ')
    actual=set()
    for path in runtime.root.rglob('*'):
        if path.is_symlink():raise ContractError('D5.2 runtime contains a symlink')
        if path.is_file():actual.add(path.relative_to(root).as_posix())
        elif not path.is_dir():raise ContractError('D5.2 runtime contains a nonregular entry')
    if actual!={f.path for f in expected}:raise ContractError('D5.2 runtime contains missing or undeclared files')
    verify_files(expected,root)
    return descriptor


class D52NativeTransport(NativeTransport):
    def __init__(self,request,runtime,profile,*,scheduling,creation_budget,scoring_dependencies):
        super().__init__(request,runtime,profile)
        self.scheduling,self.creation_budget=scheduling,creation_budget
        self.scoring_dependencies=scoring_dependencies
        self.scoring_identity=scoring_identity(scoring_dependencies,required=True)
    async def allocate(self):
        from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
        if self._allocation_check is None:raise ContractError('D5.2 allocation requires the shared guard')
        await self._allocation_check();r=self.request
        if scoring_identity(self.scoring_dependencies,required=True)!=self.scoring_identity:
            raise ContractError('D5.2 scoring dependency identity changed before allocation')
        bundle=self.scoring_dependencies
        class BoundScoringSandbox(C2ClusterSandbox):
            def scoring_dependency_sources(self):return bundle.scoring_dependency_sources()
        resources=dict(cpu=self.profile.cpu_cores,ram_gib=self.profile.memory_mib//1024,gpu=1,
            storage_gib=self.profile.workspace_mib//1024,seconds=self.profile.command_wall_seconds,flexible_resources=True)
        self.sandbox=_guarded_sandbox(BoundScoringSandbox,self._allocation_check,scheduling=self.scheduling,
            creation_budget=self.creation_budget)(r.directory/'backend',role='scoring' if r.invocation.stage_id=='judge' else 'simulation',
            resources=resources,phase_seconds=self.profile.command_wall_seconds,queue_seconds=r.controls.queue_seconds)
        self.sandbox.dependency_cache_root=r.directory/'cache';self.sandbox.controller_cache_root=r.directory/'cache'
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
            cleanup_seconds=r.controls.cleanup_seconds,transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))
    async def helper(self,action,*args,seconds):
        from . import d52_native_guest
        if not self.sandbox.clean or self.sandbox._lock.locked():raise ContractError('D5.2 trusted projection requires quiescence')
        return json.loads(await self.sandbox.trusted_exec(['/usr/bin/python3','-c',Path(d52_native_guest.__file__).read_text(),action,*args],timeout=seconds))
    async def setup(self,projection):
        from .artifact_stream import transfer_tree
        s=self.sandbox;r=self.request
        report=await s.prepare_cluster(self.runtime.root,projection/'package'/PUBLIC,
            setup_seconds=r.controls.setup_seconds,training_pool=True)
        if scoring_identity(self.scoring_dependencies,required=True)!=self.scoring_identity:
            raise ContractError('D5.2 scoring dependency identity changed during setup')
        report['pinned_scoring_dependencies']=self.scoring_identity
        marker=dict(schema='harbor-workspace-stage-v1',state='pending',trees={})
        await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,json.dumps(marker)])
        end=min(s.setup_deadline,time.monotonic()+r.controls.transfer_seconds);transfers={}
        for name in ('package','stage'):
            remaining=end-time.monotonic()
            if remaining<=0:raise TimeoutError('D5.2 original setup transfer exhausted')
            transfers[name]=await transfer_tree(s,projection/name,'/workspace/session/work/harbor-stage-inputs/'+name,
                upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining)
            marker['trees'][name]=transfers[name]['inventory_sha256']
        marker['state']='ready'
        await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,json.dumps(marker)],timeout=max(.001,end-time.monotonic()))
        report['d52_aliases']=await self.helper('install',r.invocation.stage_id,seconds=max(.001,end-time.monotonic()))
        report['d52_transfers']=transfers
        return report
    async def install_gate_plugin(self,root,sha,seconds):
        from .artifact_stream import transfer_tree
        end=time.monotonic()+seconds
        await transfer_tree(self.sandbox,root,'/workspace/session/work/harbor-stage-inputs/stage/upstream',
            upload=True,max_bytes=self.request.controls.transfer.max_bytes,protection=self.request.controls.transfer,seconds=seconds)
        proof=await self.helper('plugin',sha,seconds=max(.001,end-time.monotonic()))
        await self.helper('reset',seconds=max(.001,end-time.monotonic()))
        return proof
    async def check_plugin(self,sha,seconds):return await self.helper('plugin',sha,seconds=seconds)
    async def capture_compile(self,destination,maximum):
        from .artifact_stream import transfer_tree
        if not self.sandbox.clean or self.sandbox._lock.locked():raise ContractError('D5.2 build capture requires terminated writers')
        # Original evaluator downloads the entire build before classifying a
        # confirmed nonzero compiler-helper exit. Missing compile.json after
        # its own 600s subprocess timeout is still a candidate compilation failure.
        return await transfer_tree(self.sandbox,'/workspace/session/work/output',destination,
            upload=False,max_bytes=maximum,protection=self.request.controls.transfer,
            seconds=self.request.controls.transfer_seconds)
    async def capture(self,names,stage,destination,maximum):
        from .artifact_stream import program,transfer_tree
        if not self.sandbox.clean or self.sandbox._lock.locked():raise ContractError('D5.2 capture requires terminated writers')
        remote='/workspace/session/work/harbor-d52-captures/'+stage
        end=time.monotonic()+self.request.controls.transfer_seconds
        result=json.loads(await self.sandbox.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work/output',remote,json.dumps(list(names)),str(maximum)],timeout=max(.001,end-time.monotonic())))
        if result.get('valid') is not True:
            # This is an engineering transfer/legality protection, never a new scientific candidate-zero rule.
            raise ContractError('D5.2 capture transfer/legality protection failed')
        await transfer_tree(self.sandbox,remote,destination,upload=False,max_bytes=maximum,
            protection=self.request.controls.transfer,seconds=max(.001,end-time.monotonic()))
        return result


class D52NativeFactory:
    def __init__(self,*,adapter,binding,profile,accepted,development,plan,runtime,controls,admission,
                 scheduling,owner,directory,launch_check,transport_factory=None,scoring_dependencies=None,continuation=None):
        from .tasks.d5_artifact import D5Artifact
        if not isinstance(adapter,D5Artifact) or binding.task_id!='D5.2' or not isinstance(runtime,RuntimeBundle) or runtime.kind!=C2_KIND:
            raise ContractError('Original D5.2 adapter and CPU/CUDA runtime required')
        self.continuation=continuation
        if continuation is not None:
            from .d52_development import D52DevelopmentContinuation
            if type(continuation) is not D52DevelopmentContinuation or transport_factory is not None:
                raise ContractError('Exact genuine D5.2 development continuation required')
            continuation.verify(accepted,development)
        if type(scheduling) is not SchedulingScope or scheduling.data['units']!=(26 if continuation is not None else 25) or scheduling.data['max_attempts']!=1:
            raise ContractError('D5.2 supports exactly25 single-attempt native units')
        self.recording_only=transport_factory is not None
        self.scoring_dependencies=scoring_dependencies
        self.scoring_identity=scoring_identity(scoring_dependencies,required=not self.recording_only)
        if (not self.recording_only and type(owner) is not OwnerClient
                or self.recording_only and getattr(owner,'recording_only',None) is not True):
            raise ContractError('D5.2 native owner or explicit recording owner required')
        if not self.recording_only and runtime.manifest.sha256!=MANIFEST:raise ContractError('D5.2 original pinned runtime required')
        self.adapter,self.binding,self.profile,self.accepted,self.development=adapter,binding,profile,accepted,development
        self.plan,self.runtime,self.controls,self.admission=plan,runtime,controls,admission
        self.scheduling,self.owner,self.directory,self.launch_check=scheduling,owner,Path(directory),launch_check
        self.transport_factory=transport_factory;self.backend_id=plan.backend_id;self.next_index=0;self.backends=[]
        self.creation_budget=None if continuation is None else continuation.budget()
        self.controller_sha=digest(controller_code_identity())
        expected=backend_identity(binding,runtime,scheduling,recording=self.recording_only,scoring_dependencies=scoring_dependencies,
            continuation=None if continuation is None else continuation.identity(),
            creation_ledger=None if continuation is None else continuation.owner.creation_ledger)
        if self.backend_id!=expected:raise ContractError('D5.2 backend identity differs from exact installed provider')
        self.verify()
    def verify(self):
        if self.continuation is not None:
            self.continuation.verify_for(binding=self.binding,profile=self.profile,accepted=self.accepted,released=self.development,
                runtime=self.runtime,scheduling=self.scheduling,creation_budget=self.creation_budget)
        if scoring_identity(self.scoring_dependencies,required=not self.recording_only)!=self.scoring_identity:
            raise ContractError('D5.2 pinned scoring dependencies changed')
        self.plan.verify_inputs(adapter=self.adapter,binding=self.binding,profile=self.profile,accepted=self.accepted,development=self.development)
        self.admission.validate(self.binding,self.profile,self.controls)
        if (self.admission.data['backend_id']!=self.backend_id or self.admission.data['invocation_sha256']!=self.plan.sha256
                or self.admission.data['scope']!=('model_free_fixture' if self.recording_only else 'cluster_diagnostic')):
            raise ContractError('D5.2 provider admission differs from original global plan')
        expected=FileIdentity(RUNTIME+'/runtime_manifest.json',self.runtime.manifest.sha256)
        if expected not in self.binding.runtime_files:raise ContractError('D5.2 runtime differs from installed binding')
        self.runtime.verify(full=False)
        if digest(controller_code_identity())!=self.controller_sha:raise ContractError('D5.2 installed controller code drift')
        if not self.recording_only and self.owner.scope.get('admission_sha256')!=self.admission.sha256:
            raise ContractError('D5.2 parent scope differs from finite admission')
    def check(self):
        self.verify();self.owner.check()
        result=self.launch_check()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):result.close()
            raise ContractError('D5.2 allocation guard must be synchronous')
        if result is not True:raise ContractError('D5.2 live Harbor launch denied')
        self.admission.check_allocation(backend_id=self.backend_id,scope=self.admission.data['scope'])
        return True
    def _next(self,unit):
        self.check();spec=units(self.binding.case_ids)
        if self.next_index>=len(spec) or spec[self.next_index]['unit_id']!=unit:
            raise ContractError('D5.2 original unit sequence or no-retry rule changed')
        if self.backends and not self.backends[-1].released:raise ContractError('D5.2 requires independently released previous unit')
        self.next_index+=1
    def gate(self):
        self._next('gate');backend=D52NativeGate(self);self.backends.append(backend);return backend
    def case(self,request):
        if not isinstance(request,D52CaseRequest):raise ContractError('Typed D5.2 case request required')
        index=self.binding.case_ids.index(request.stage.case_id);unit=f'case_{index:02d}_{request.stage.invocation.stage_id}'
        self._next(unit);backend=D52NativeCase(self,unit,request);self.backends.append(backend);return backend
    def transport(self,request,profile):
        if self.transport_factory is not None:return self.transport_factory(request,self.runtime,profile)
        if self.creation_budget is None:
            self.directory.mkdir(parents=True,exist_ok=True)
            self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.directory/'pod-creations.json')
        return D52NativeTransport(request,self.runtime,profile,scheduling=self.scheduling,creation_budget=self.creation_budget,
            scoring_dependencies=self.scoring_dependencies)


class _NativeUnit:
    def __init__(self,provider,unit,invocation):
        self.provider,self.unit,self.invocation=provider,unit,invocation
        self.backend_id=provider.backend_id;self.recording_only=provider.recording_only
        self.stage=next(s for s in provider.profile.stages if s.stage_id==invocation.stage_id)
        self.profile=replace(execution_profile(self.stage.data,c1=False),command_wall_seconds=1200 if unit=='gate' else self.stage.data['active_seconds'])
        self.directory=provider.directory/unit;self.transport=None;self.lease=None;self.released=False;self.completed=False
        self.outcome=None;self.deadline=None;self.started=None;self.member_index=0;self.plugin_sha=None;self.plugin_root=None
    @property
    def setup_deadline(self):return getattr(self.transport,'setup_deadline',None)
    def bind_activity_deadline(self,started,deadline):
        self.started,self.deadline=started,deadline;self.provider.owner.budget(self.unit,started,deadline)
    async def authorize(self):return self.provider.check()
    async def allocate_projection(self,upstream_root=None,upstream_files=None):
        p=self.provider;p.check()
        if self.transport is not None:raise ContractError('D5.2 unit allocation cannot retry')
        await asyncio.to_thread(verify_bound_runtime,p.binding,p.adapter.root,p.runtime);p.check();self.directory.mkdir(parents=True,exist_ok=False)
        self.projection=await asyncio.to_thread(project,binding=p.binding,invocation=self.invocation,package_root=p.adapter.root,
            accepted=p.accepted,destination=self.directory/'projection',upstream_root=upstream_root,upstream_files=upstream_files)
        retained=sum(q.stat().st_size for q in p.directory.parent.rglob('*') if q.is_file())
        self.capacity=capacity(self.projection,workspace_mib=self.profile.workspace_mib,capture_bytes=p.controls.transfer.max_bytes,
            controller_bytes=p.controls.controller_storage_bytes,retained_bytes=retained)
        request=TransportRequest(p.binding,p.profile,self.invocation,self.invocation.case_key,p.adapter.root,p.accepted,self.directory,p.controls,None)
        self.transport=p.transport(request,self.profile);self.transport.set_allocation_check(self.authorize)
        allocation=await self.transport.allocate();uid=allocation.get('pod_uid')
        if not isinstance(uid,str) or not uid:raise ContractError('D5.2 exact allocated Pod UID missing')
        self.lease=LeaseIdentity(uid,digest(self.stage.resource_request()));return allocation
    async def setup_projection(self):
        self.provider.check();report=await self.transport.setup(self.projection);self.provider.check()
        return dict(native=report,capacity=self.capacity,recording_only=self.recording_only)
    async def execute_call(self,invocation,seconds):
        self.provider.check()
        if self.deadline is None:raise ContractError('D5.2 shared activity clock was not bound')
        end=min(self.member_deadline,time.monotonic()+seconds)
        if self.plugin_sha:
            proof=await self.transport.check_plugin(self.plugin_sha,max(.001,end-time.monotonic()))
            if proof!=dict(fixed_plugin_sha256=self.plugin_sha,plugin_readonly=True):raise ContractError('D5.2 immutable plugin proof changed')
        remaining=end-time.monotonic()
        if remaining<=0:raise TimeoutError('D5.2 original activity exhausted during plugin verification')
        result=await self.transport.execute(list(invocation.argv),remaining)
        clean=result.get('cleanup_confirmed') is True
        status=('infrastructure_error' if not clean or result.get('error') or type(result.get('exit_code')) is not int
            else 'completed' if result['exit_code']==0 else 'candidate_failed' if invocation.stage_id!='judge' else 'infrastructure_error')
        if self.plugin_sha and clean:
            remaining=end-time.monotonic()
            if remaining<=0:raise TimeoutError('D5.2 original activity expired before plugin recheck')
            proof=await self.transport.check_plugin(self.plugin_sha,remaining)
            if proof!=dict(fixed_plugin_sha256=self.plugin_sha,plugin_readonly=True):
                raise ContractError('D5.2 fixed plugin changed during candidate execution')
        evidence=dict(native=result,recording_only=self.recording_only,
            **(dict(fixed_plugin_sha256=self.plugin_sha,plugin_readonly=True) if self.plugin_sha else {}))
        self.provider.owner.end(self.unit,self.member_index,status,clean)
        self.outcome=StageExecution(status,clean,evidence);return self.outcome
    async def released_proof(self):
        if self.transport is not None:await self.transport.close()
        if self.lease is None:raise ContractError('D5.2 unknown allocation identity requires parent recovery')
        proof=await self.provider.owner.release(self.unit,self.lease.lease_id,activity_completed=self.completed)
        if self.recording_only:
            if proof.get('recording_only') is not True or proof.get('cleanup_confirmed') is not True:raise ContractError('Recording owner release unconfirmed')
        else:validate_release(proof,unit_id=self.unit,lease_id=self.lease.lease_id,
            scope_sha256=self.provider.owner.scope_sha256,admission_sha256=self.provider.admission.sha256,require_success=self.completed)
        self.released=True
        # Only expendable staging/cache copies; authenticated global and case
        # captures remain in the shared executor's separate receipt tree.
        for name in ('projection','cache','fixed-plugin'):
            path=self.directory/name
            if path.exists():shutil.rmtree(path)
        return dict(cleanup_confirmed=True,independent_owner=proof,recording_only=self.recording_only,
            native_owner_scope_sha256=None if self.recording_only else self.provider.owner.scope_sha256,unit_id=self.unit,
            temporary_projection_pruned_after_independent_release=True)


class D52NativeGate(_NativeUnit):
    def __init__(self,provider):super().__init__(provider,'gate',provider.plan.invocations[0])
    async def allocate(self):await self.allocate_projection();return self.lease
    async def setup(self,lease):
        if lease!=self.lease:raise ContractError('D5.2 gate lease changed')
        return await self.setup_projection()
    def bind_member_deadline(self,call,started,deadline):
        expected=self.provider.plan.invocations[self.member_index]
        if call!=expected:raise ContractError('D5.2 exact gate member order changed')
        self.member_deadline=deadline
        self.provider.owner.begin(self.unit,self.member_index,call.stage_id,started,deadline)
    def finish_activity_budget(self,finished):
        self.provider.owner.finish(self.unit,finished);self.completed=True
    async def execute_member(self,call,lease,seconds,*,upstream):
        if lease!=self.lease or call!=self.provider.plan.invocations[self.member_index]:raise ContractError('D5.2 gate member/lease changed')
        if self.member_index:
            if upstream is None:raise ContractError('D5.2 rollout needs original compile snapshot')
            upstream.verify()
            compiled=next((f for f in upstream.files if f.path=='candidate.so'),None)
            if compiled is None:raise ContractError('D5.2 gate plugin missing')
            self.plugin_root=self.directory/'fixed-plugin';self.plugin_root.mkdir()
            copy_file(upstream.directory,compiled,self.plugin_root/'candidate.so');self.plugin_sha=compiled.sha256
            await self.transport.install_gate_plugin(self.plugin_root,self.plugin_sha,max(.001,self.member_deadline-time.monotonic()))
        elif upstream is not None:raise ContractError('D5.2 compiler cannot inherit a prior plugin')
        return await self.execute_call(call,seconds)
    async def collect_member(self,call,lease,destination):
        if lease!=self.lease or self.outcome is None:raise ContractError('D5.2 capture requires exact quiescent gate member')
        maximum=self.provider.controls.transfer.max_bytes
        if call.stage_id=='gate_compile':maximum=min(maximum,BUILD_CAPTURE_BYTES)
        names=(('compile.json',) if self.outcome.status=='candidate_failed' and call.stage_id=='gate_compile'
            else () if self.outcome.status=='candidate_failed' else tuple(n for n in call.expected_outputs
                if not (call.stage_id=='gate_rollout' and n=='candidate.so')))
        if call.stage_id=='gate_compile':await self.transport.capture_compile(Path(destination),maximum)
        elif names:await self.transport.capture(names,call.stage_id,Path(destination),maximum)
        else:Path(destination).mkdir(parents=True,exist_ok=False)
        if call.stage_id=='gate_compile':
            path=Path(destination)/'compile.json'
            if self.outcome.status=='completed' or path.exists():
                report=json.loads(path.read_bytes())
                if type(report.get('exit_code')) is not int or report['exit_code']!=self.outcome.evidence['native']['exit_code']:
                    raise ContractError('D5.2 compiler completion report inconsistent')
        else:copy_file(self.plugin_root,FileIdentity('candidate.so',self.plugin_sha),Path(destination)/'candidate.so')
        self.member_index+=1;self.outcome=None
    async def release(self,lease):
        if lease!=self.lease:raise ContractError('D5.2 gate release lease changed')
        proof=await self.released_proof();return LeaseRelease(self.lease.lease_id,True,True,proof)


class D52NativeCase(_NativeUnit):
    def __init__(self,provider,unit,request):
        super().__init__(provider,unit,request.stage.invocation);self.request=request;self.allocation_check=None
    def set_allocation_check(self,check):self.allocation_check=check
    async def authorize(self):
        if self.allocation_check is None:raise ContractError('D5.2 shared allocation guard missing')
        await self.allocation_check();return self.provider.check()
    async def allocate(self):
        self.request.verify_plugin()
        if self.invocation.stage_id=='execution':
            self.plugin_root=self.request.plugin_root;self.plugin_sha=self.request.global_gate.verify()['plugin_sha256']
            return await self.allocate_projection(self.plugin_root,{'candidate.so':self.plugin_sha})
        parent=self.request.stage.upstream;row=parent.verify()
        return await self.allocate_projection(parent.directory/'outputs',row['outputs'])
    async def setup(self):return await self.setup_projection()
    def bind_activity_deadline(self,started,deadline):
        super().bind_activity_deadline(started,deadline);self.member_deadline=deadline
        self.provider.owner.begin(self.unit,0,self.invocation.stage_id,started,deadline)
    async def execute(self,seconds):
        result=await self.execute_call(self.invocation,seconds)
        if result.status in ('completed','candidate_failed') and result.process_cleanup_confirmed:
            self.provider.owner.finish(self.unit,time.monotonic());self.completed=True
        return result
    async def collect(self,destination):
        if self.outcome is None:raise ContractError('D5.2 capture requires exact quiescent outcome')
        if self.outcome.status=='candidate_failed':Path(destination).mkdir(parents=True,exist_ok=False)
        else:
            maximum=self.provider.controls.transfer.max_bytes
            if self.invocation.stage_id=='judge':maximum=min(maximum,self.provider.admission.data['retained_output_bytes'])
            await self.transport.capture(self.invocation.expected_outputs,self.invocation.stage_id,Path(destination),maximum)
    async def close(self):return await self.released_proof()
