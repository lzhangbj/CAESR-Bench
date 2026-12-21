"""D4.3 native batch provider: one execution lease, then one batch judge.

Constructors do not allocate resources. Native mode requires the independent
parent owner; transport overrides are explicitly recording-only test seams.
"""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
from dataclasses import dataclass, replace
import asyncio
import json
import math
from pathlib import Path
import time

from .artifact_backend import (RuntimeBundle, NativeTransport, C2_KIND, _plain, _sha,
    execution_profile, controller_code_identity)
from .artifact_data import resolve_data
from .artifact_groups import LeaseIdentity, LeaseRelease, invocation_data
from .artifact_batch import BatchJudgeInputs
from .d43_native_owner import OwnerClient, validate_release
from .d43_native_projection import project, capacity
from .pipeline import StageExecution
from .schema import ContractError, digest
from .scheduling import SchedulingScope, PodCreationBudget


@dataclass(frozen=True)
class TransportRequest:
    binding: object
    profile: object
    invocation: object
    case_id: str | None
    package_root: Path
    accepted: object
    directory: Path
    controls: object
    data: object


class D43NativeTransport(NativeTransport):
    """Existing C2 Pod/runtime transport plus exact per-case host projection."""
    def __init__(self,request,runtime,profile,*,scheduling=None,creation_budget=None,queue_allowance=None,scoring_dependencies=None):
        super().__init__(request,runtime,profile)
        self.scheduling,self.creation_budget=scheduling,creation_budget
        self.queue_allowance=queue_allowance;self.scoring_dependencies=scoring_dependencies

    def sandbox_class(self):
        from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
        if self.scheduling is None:return C2ClusterSandbox
        from .scoring_dependencies import PinnedScoringDependencies
        dependencies=self.scoring_dependencies
        if type(dependencies) is not PinnedScoringDependencies:raise ContractError('Pinned original scorer dependencies required')
        dependencies.verify()
        class PinnedScoringSandbox(C2ClusterSandbox):
            def scoring_dependency_sources(self):return dependencies.scoring_dependency_sources()
        return PinnedScoringSandbox

    async def allocate(self):
        if self.scheduling is None:return await super().allocate()
        from .artifact_backend import _guarded_sandbox
        if self._allocation_check is None:raise ContractError('D4.3 scoped allocation requires its live guard')
        await self._allocation_check();r=self.request
        phases={'development':3600,'execution':2280,'judge':600}
        if r.invocation.stage_id not in phases:raise ContractError('Unknown original D4.3 role')
        phase=phases[r.invocation.stage_id]
        resources=dict(cpu=self.profile.cpu_cores,ram_gib=self.profile.memory_mib//1024,gpu=self.profile.gpu_count,
            storage_gib=self.profile.workspace_mib//1024,seconds=phase,flexible_resources=True)
        from .d43_native_queue import D43QueueAllowance
        if type(self.queue_allowance) is not D43QueueAllowance:raise ContractError('Original D4.3 queue owner required')
        split=r.controls.pod_create_seconds is not None
        remaining=r.controls.queue_seconds if split else self.queue_allowance.begin()
        try:
            self.sandbox=_guarded_sandbox(self.sandbox_class(),self._allocation_check,scheduling=self.scheduling,
                creation_budget=self.creation_budget)(r.directory/'backend',
                role={'development':'development','execution':'simulation','judge':'scoring'}[r.invocation.stage_id],resources=resources,
                phase_seconds=phase,queue_seconds=remaining)
            self.sandbox.dependency_cache_root=r.directory/'cache';self.sandbox.controller_cache_root=r.directory/'cache'
            return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
                cleanup_seconds=r.controls.cleanup_seconds,transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))
        finally:
            if not split:self.queue_allowance.finish()

    async def setup_batch(self,projections,cases):
        from .artifact_stream import transfer_tree
        from . import d43_native_guest
        if len(projections)!=12:raise ContractError('D4.3 requires twelve setup projections')
        report=await super().setup(projections[0][0])
        s=self.sandbox;r=self.request
        remaining=self.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('D4.3 setup expired before hidden staging')
        await s.trusted_exec(['/usr/bin/python3','-c',Path(d43_native_guest.__file__).read_text(),'pending'],timeout=remaining)
        public={p:sha for p,sha in projections[0][1].items() if p.startswith('/public/')}
        config=dict(schema='harbor-d43-projection-v1',cases=list(cases),stage_files={})
        transfers=[]
        for index,(case,(root,files,aliases)) in enumerate(zip(cases,projections)):
            if aliases!={'/submission':'/stage/submission'}:
                raise ContractError('D4.3 immutable submission alias changed')
            if {p:sha for p,sha in files.items() if p.startswith('/public/')}!=public:
                raise ContractError('D4.3 public input differs across cases')
            config['stage_files'][case]={p.removeprefix('/stage/'):sha for p,sha in files.items() if p.startswith('/stage/')}
            if index:
                remaining=min(r.controls.transfer_seconds,self.setup_deadline-time.monotonic())
                if remaining<=0:raise TimeoutError('D4.3 original setup deadline exhausted')
                transfers.append(await transfer_tree(s,root/'stage','/workspace/session/work/harbor-d43-incoming/'+case+'/stage',
                    upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining))
        remaining=self.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('D4.3 setup expired before immutable projection seal')
        report['batch_projection']=json.loads(await s.trusted_exec(
            ['/usr/bin/python3','-c',Path(d43_native_guest.__file__).read_text(),'install',json.dumps(config)],timeout=remaining))
        report['hidden_case_transfers']=transfers
        return report

    async def setup_judge(self,projection):return await super().setup(projection[0])

    async def select_case(self,case,seconds):
        from . import d43_native_guest
        if not self.sandbox.clean or self.sandbox._lock.locked():
            raise ContractError('D4.3 next case requires confirmed previous process termination')
        return json.loads(await self.sandbox.trusted_exec(
            ['/usr/bin/python3','-c',Path(d43_native_guest.__file__).read_text(),'activate',case],timeout=seconds))

    async def validate_member_capture(self,case,names,max_bytes,seconds):
        from .artifact_stream import program
        if not self.sandbox.clean or self.sandbox._lock.locked():
            raise ContractError('D4.3 capture requires confirmed process termination')
        self.capture_root='/workspace/session/work/harbor-d43-captures/'+case
        return json.loads(await self.sandbox.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work',self.capture_root,json.dumps(list(names)),str(max_bytes)],timeout=seconds))


def backend_identity(binding,runtime,controller_sha,*,recording=False,scheduling=None,continuation=None,creation_ledger=None,scoring_dependencies=None):
    value=dict(binding=binding.sha256,runtime=runtime.identity,
        implementation_sha256=_sha(Path(__file__)),controller_code_sha256=controller_sha,
        recording_transport=recording)
    if scheduling is not None:
        value.update(scheduling=scheduling.data,continuation=continuation,creation_ledger=str(_plain(creation_ledger)),
            scoring_dependencies=None if scoring_dependencies is None else scoring_dependencies.identity)
    return ('native-d43-batch-job-v1:' if scheduling is not None else 'native-d43-batch-v1:')+digest(value)


class D43NativeProvider:
    def __init__(self,*,adapter,plan,binding,profile,accepted,development,package_root,runtime,controls,
                 directory,owner,transport_factory=None,scheduling=None,creation_budget=None,
                 continuation=None,launch_check=None,stage_directories=None,queue_allowance=None,scoring_dependencies=None):
        from .tasks.d4_adapter import D4ArtifactAdapter
        if (not isinstance(adapter,D4ArtifactAdapter) or binding.task_id!='D4.3'
                or not isinstance(runtime,RuntimeBundle) or runtime.kind!=C2_KIND):
            raise ContractError('Original D4.3 adapter and shared CPU runtime required')
        if transport_factory is None and not isinstance(owner,OwnerClient):
            raise ContractError('Native D4.3 requires an independently supervised owner')
        if transport_factory is not None and getattr(owner,'recording_only',None) is not True:
            raise ContractError('A recording transport requires an explicitly recording owner')
        self.adapter,self.plan,self.binding,self.profile=adapter,plan,binding,profile
        self.accepted,self.development=accepted,development
        self.root=_plain(package_root);self.directory=_plain(directory)
        self.runtime,self.controls,self.owner=runtime,controls,owner
        self.transport_factory=transport_factory;self.recording_only=transport_factory is not None
        self.scheduling,self.creation_budget,self.continuation=scheduling,creation_budget,continuation
        self.queue_allowance=queue_allowance;self.scoring_dependencies=scoring_dependencies
        self.launch_check=launch_check
        self.stage_directories=stage_directories or {stage:self.directory/stage for stage in ('execution','judge')}
        if set(self.stage_directories)!={'execution','judge'}:raise ContractError('Exact D4.3 stage directories required')
        if scheduling is not None:
            from .scoring_dependencies import PinnedScoringDependencies
            if type(scoring_dependencies) is not PinnedScoringDependencies:
                raise ContractError('Exact offline D4.3 scorer dependency bundle required')
            self.scoring_identity=scoring_dependencies.identity
            if (type(scheduling) is not SchedulingScope or type(creation_budget) is not PodCreationBudget
                    or creation_budget.scope!=scheduling or scheduling.data['max_attempts']!=1
                    or not callable(launch_check)):
                raise ContractError('Exact D4.3 scheduling scope, shared ledger and live guard required')
            expected=2 if continuation is None else 3
            if scheduling.data['units']!=expected:raise ContractError('D4.3 original finite role layout changed')
            from .d43_native_queue import D43QueueAllowance
            if type(queue_allowance) is not D43QueueAllowance or queue_allowance.initial!=controls.queue_seconds:
                raise ContractError('D4.3 original shared queue allowance changed')
            if continuation is not None:
                from .d43_development import D43DevelopmentContinuation
                if type(continuation) is not D43DevelopmentContinuation:raise ContractError('Exact D4.3 development continuation required')
                continuation.verify_for(binding=binding,profile=profile,accepted=accepted,released=development,
                    runtime=runtime,scheduling=scheduling,creation_budget=creation_budget)
        self.controller_sha=None if self.recording_only else digest(controller_code_identity())
        self.backend_id=backend_identity(binding,runtime,self.controller_sha,recording=self.recording_only,
            scheduling=scheduling,continuation=None if continuation is None else continuation.identity(),
            creation_ledger=None if creation_budget is None else creation_budget.path,scoring_dependencies=scoring_dependencies)
        self.admission=None;self.execution=None;self._judge=None
        self.verify()

    def verify(self):
        self.plan.validate(self.binding,self.profile)
        self.binding.verify(self.root,self.profile);self.development.verify(self.binding,self.accepted)
        accepted=self.accepted.verify()
        if self.adapter.batch_plan(self.binding,accepted)!=self.plan:
            raise ContractError('D4.3 native plan differs from original adapter')
        expected=next((f for f in self.binding.runtime_files if f.path=='runtime/runtime_manifest.json'),None)
        if expected is None or expected.sha256!=self.runtime.manifest.sha256:
            raise ContractError('Native D4.3 runtime differs from the bound descriptor')
        self.runtime.verify(full=False)
        if self.controller_sha is not None and digest(controller_code_identity())!=self.controller_sha:
            raise ContractError('D4.3 installed controller changed')
        if self.scheduling is not None and self.scoring_dependencies.identity!=self.scoring_identity:
            raise ContractError('D4.3 scoring dependencies changed')
        if self.continuation is not None:self.continuation.verify(self.accepted,self.development)

    def bind_admission(self,admission):
        if self.admission is not None:raise ContractError('D4.3 admission cannot be rebound')
        admission.validate(self.binding,self.profile,self.controls)
        scope='model_free_fixture' if self.recording_only else 'cluster_diagnostic'
        if (admission.data['scope']!=scope or admission.data['backend_id']!=self.backend_id
                or admission.data['invocation_sha256']!=digest(self.plan.identity(
                    self.binding,self.profile,self.accepted,self.backend_id))):
            raise ContractError('D4.3 native admission differs from exact provider plan')
        if not self.recording_only and self.owner.scope.get('admission_sha256')!=admission.sha256:
            raise ContractError('D4.3 owner does not bind this exact finite admission')
        self.admission=admission
        self.execution=D43NativeBackend(self,'execution')
        return self.execution

    def check(self):
        if self.admission is None:raise ContractError('D4.3 provider needs finite admission before allocation')
        self.verify();self.owner.check()
        if self.launch_check is not None:
            import inspect
            allowed=self.launch_check()
            if inspect.isawaitable(allowed):
                if inspect.iscoroutine(allowed):allowed.close()
                raise ContractError('D4.3 scoped launch guard must be synchronous')
            if allowed is False:raise ContractError('D4.3 scoped live launch denied')
        self.admission.check_allocation(backend_id=self.backend_id,
            scope='model_free_fixture' if self.recording_only else 'cluster_diagnostic')
        return True

    def judge(self,projection):
        if (self._judge is not None or self.execution is None or not self.execution.released
                or not isinstance(projection,BatchJudgeInputs)):
            raise ContractError('D4.3 requires one independently released execution before one judge')
        row=projection.execution.verify()
        if (row['lease']['lease_id']!=self.execution.lease.lease_id
                or row['binding_sha256']!=self.binding.sha256
                or row['accepted_receipt_sha256']!=self.accepted.receipt_sha256):
            raise ContractError('D4.3 judge projection belongs to another execution')
        projection.verify();self.check()
        self._judge=D43NativeBackend(self,'judge',projection)
        return self._judge


class D43NativeBackend:
    def __init__(self,provider,stage,judge=None):
        self.provider=provider;self.stage=stage;self.judge=judge
        self.recording_only=provider.recording_only;self.backend_id=provider.backend_id
        self.calls=provider.plan.executions if stage=='execution' else (provider.plan.judge,)
        self.resource=next(s for s in provider.profile.stages if s.stage_id==stage)
        self.profile=replace(execution_profile(self.resource.data,c1=False),
            command_wall_seconds=2280 if stage=='execution' else 300)
        self.directory=_plain(provider.stage_directories[stage])
        self.transport=None;self.lease=None;self.index=0;self.outcome=None;self.released=False
        self.activity_completed=False;self.member_deadline=None;self.projections=None

    @property
    def setup_deadline(self):return getattr(self.transport,'setup_deadline',None)

    def bind_activity_deadline(self,started,deadline):
        self.provider.owner.budget(self.stage,started,deadline)

    def bind_member_deadline(self,call,started,deadline):
        if self.index>=len(self.calls) or call!=self.calls[self.index]:raise ContractError('D4.3 call order changed')
        self.member_deadline=deadline
        self.provider.owner.begin(self.stage,self.index,call.case_key,started,deadline)

    def finish_activity_budget(self,finished):
        if (self.index!=len(self.calls) and not (self.stage=='judge' and self.index==0
                and self.outcome is not None and self.outcome.status=='completed')):
            raise ContractError('D4.3 activity finished before its original endpoint')
        self.provider.owner.finish(self.stage,finished);self.activity_completed=True

    async def authorize(self):self.provider.check();return True

    async def allocate(self):
        p=self.provider
        if self.transport is not None:raise ContractError('D4.3 allocation cannot retry')
        p.check();await asyncio.to_thread(p.runtime.verify);p.check()
        self.directory.mkdir(parents=True,exist_ok=False)
        resolved=[];projections=[]
        for index,call in enumerate(self.calls):
            data=resolve_data(call.data_plan,binding=p.binding,profile=p.profile,invocation=call,
                package_root=p.root,accepted=p.accepted,case_id=call.case_key,predecessors={})
            resolved.append(data)
            projections.append(await asyncio.to_thread(project,data,self.directory/'projections'/str(index),judge=self.judge))
        self.projections=projections
        self.capacity=capacity(projections,workspace_mib=self.profile.workspace_mib,judge=self.stage=='judge')
        if self.capacity['required_bytes']>p.controls.controller_storage_bytes:
            raise ContractError('D4.3 projected payload exceeds controller storage protection')
        request=TransportRequest(p.binding,p.profile,self.calls[0],self.calls[0].case_key,p.root,p.accepted,
            self.directory,p.controls,resolved[0])
        if p.transport_factory is not None:self.transport=p.transport_factory(request,p.runtime,self.profile)
        else:self.transport=D43NativeTransport(request,p.runtime,self.profile,
            scheduling=p.scheduling,creation_budget=p.creation_budget,queue_allowance=p.queue_allowance,scoring_dependencies=p.scoring_dependencies)
        self.transport.set_allocation_check(self.authorize)
        p.check();allocation=await self.transport.allocate()
        uid=allocation.get('pod_uid')
        if not isinstance(uid,str) or not uid:raise ContractError('D4.3 allocation lacks actual Pod UID')
        self.lease=LeaseIdentity(uid,digest(self.resource.resource_request()))
        return self.lease

    async def setup(self,lease):
        if lease!=self.lease:raise ContractError('D4.3 setup lease changed')
        self.provider.check()
        report=(await self.transport.setup_batch(self.projections,self.provider.binding.case_ids)
                if self.stage=='execution' else await self.transport.setup_judge(self.projections[0]))
        self.provider.check()
        return dict(native=report,capacity=self.capacity,runtime_manifest_sha256=self.provider.runtime.manifest.sha256,
            recording_only=self.recording_only,qualification_passed=False)

    async def execute_member(self,call,lease,seconds,*,upstream):
        p=self.provider;p.check()
        if (lease!=self.lease or self.index>=len(self.calls) or call!=self.calls[self.index]
                or self.outcome is not None or self.member_deadline is None
                or (upstream is not None if self.stage=='execution' else upstream is not self.judge)
                or type(seconds) not in (int,float) or not math.isfinite(seconds)
                or not 0<seconds<=self.resource.data['active_seconds']):
            raise ContractError('D4.3 exact ordered member/lease/deadline required')
        if self.judge:self.judge.verify()
        deadline=min(self.member_deadline,time.monotonic()+seconds)
        evidence=dict(recording_only=self.recording_only,capture_failures={},
            runtime_manifest_sha256=p.runtime.manifest.sha256,invocation_sha256=digest(invocation_data(call)))
        if self.stage=='execution':
            evidence['projection']=await self.transport.select_case(call.case_key,max(.001,deadline-time.monotonic()))
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('D4.3 case deadline exhausted during projection')
        result=await self.transport.execute(list(call.argv),remaining)
        evidence['native']=result
        clean=result.get('cleanup_confirmed') is True
        status=('infrastructure_error' if not clean or result.get('error') or type(result.get('exit_code')) is not int
                else 'completed' if result['exit_code']==0
                else 'candidate_failed' if self.stage=='execution' else 'infrastructure_error')
        if status=='completed' and self.stage=='execution':
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('D4.3 case deadline exhausted before capture validation')
            checked=await self.transport.validate_member_capture(call.case_key,call.expected_outputs,8*1024**2,remaining)
            evidence['capture_validation']=checked
            if checked.get('valid') is False and isinstance(checked.get('error'),str) and checked['error']:
                status='candidate_failed';evidence['capture_failures'][call.case_key]=checked['error']
            elif checked.get('valid') is not True:raise ContractError('D4.3 capture validity is unknown')
        if status=='candidate_failed' and call.case_key not in evidence['capture_failures']:
            evidence['capture_failures'][call.case_key]='Submission execution failed'
        self.provider.owner.end(self.stage,self.index,clean=clean)
        self.outcome=StageExecution(status,clean,evidence)
        return self.outcome

    async def collect_member(self,call,lease,destination):
        if (lease!=self.lease or call!=self.calls[self.index] or self.outcome is None
                or self.outcome.status not in ('completed','candidate_failed')):
            raise ContractError('D4.3 collection requires a known quiescent member')
        if self.outcome.status=='candidate_failed':Path(destination).mkdir(parents=True,exist_ok=False)
        else:
            limit=8*1024**2 if self.stage=='execution' else 16*1024**2
            await self.transport.collect(Path(destination),call.data_plan.output_root,
                min(limit,self.provider.controls.transfer.max_bytes))
        self.provider.check();self.index+=1;self.outcome=None;self.member_deadline=None

    async def release(self,lease):
        closed=True if self.transport is None else await self.transport.close()
        if lease is None:raise ContractError('D4.3 lease creation identity is unknown; parent recovery required')
        proof=await self.provider.owner.release(self.stage,lease.lease_id,backend_closed=closed is True,
            activity_completed=self.activity_completed)
        if not self.recording_only:
            validate_release(proof,stage=self.stage,lease_id=lease.lease_id,
                scope_sha256=self.provider.owner.scope_sha256,admission_sha256=self.provider.admission.sha256,
                require_success=self.activity_completed)
        elif proof.get('recording_only') is not True or proof.get('cleanup_confirmed') is not True:
            raise ContractError('Recording owner release was not confirmed')
        self.released=True
        return LeaseRelease(lease.lease_id,True,True,dict(independent_owner=proof,backend_closed=closed is True,
            recording_only=self.recording_only))
