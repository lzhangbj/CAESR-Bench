"""Exact D5.5 shared compile/execution group and independently released judge."""
import asyncio
import inspect
from dataclasses import replace,asdict
from pathlib import Path
import shutil
import time
from .artifact_backend import RuntimeBundle,C2_KIND,_plain,controller_code_identity,execution_profile
from .artifact_admission import ArtifactAdmission
from .artifact_groups import LeaseIdentity,LeaseRelease
from .d43_native import TransportRequest
from .d52_native import MANIFEST,verify_bound_runtime,scoring_identity
from .d55_native_owner import CASE_CHAIN_SLOTS,OwnerClient,validate_release,units
from .d55_native_plan import factor,D55GroupPlan,OperationPlanWitness
from .d55_native_projection import group_projection,judge_projection,capacity,RUNTIME
from .d55_native_transport import D55NativeTransport
from .d52_native_metric import verify_controller_numerics
from .pipeline import StageExecution
from .d5_time_policy import profiles as current_profiles
from .schema import ContractError,digest,canonical_bytes
from .scheduling import SchedulingScope,PodCreationBudget


def controller_capacity(binding,root,controls,report_bytes):
    static=0
    for f in (*binding.public_files,*binding.private_files):
        row=(root/f.path).stat();static+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096)+4096
    # Retain the already-reviewed conservative three-chain storage allowance;
    # the user-selected execution concurrency is now one, without lowering any
    # capacity protection in this scheduling-only change. A chain retains compile output and execution capture while either an
    # execution plugin projection or judge capture projection is still present.
    components=dict(three_chains_three_transfer_copies=9*controls.transfer.max_bytes,
        three_chains_two_accepted_copies=6*5*1024**3,three_chains_three_static_projections=9*static,
        runtime_upload_caches=3*24*1024**3,twelve_reports=12*report_bytes,logs_metadata=16*1024**3)
    required=sum(components.values())
    if required>controls.controller_storage_bytes:raise ContractError('D5.5 concurrent retained/projection envelope exceeds controller protection')
    return dict(components=components,required_bytes=required,controller_protection_bytes=controls.controller_storage_bytes,
        original_scientific_capture_bytes=None,operational_transfer_bytes=controls.transfer.max_bytes,
        operational_limit_failure='infrastructure_error',sampled_enforcement=True,hard_directory_quota=False,
        maximum_legal_output_capacity_proven=False)


def backend_identity(*,runtime,binding,profile,accepted,development,invocations_sha,scheduling,supervision_root,
                     controls,report_bytes,controller_sha,scoring_dependencies,numerics,recording_only,continuation=None):
    identity=dict(case_chain_slots=CASE_CHAIN_SLOTS,runtime=runtime.identity,binding_sha256=binding.sha256,
        profile_sha256=profile.sha256,accepted_receipt_sha256=accepted.receipt_sha256,
        development_sha256=digest(development.cleanup),invocations_sha256=invocations_sha,
        scheduling=scheduling.data,supervision_root=str(supervision_root),controls=controls.to_dict(),
        report_bytes=report_bytes,controller_code_sha256=controller_sha,
        scoring_dependencies=scoring_dependencies,controller_numerics=numerics,recording_only=recording_only)
    if continuation is not None:identity['development_continuation']=continuation
    return 'native-d55-group-v1:'+digest(identity)


class D55Factory:
    def __init__(self,*,runtime,binding,profile,package_root,accepted,development,invocations,branches,
                 controls,scheduling,supervision_root,launch_check,scoring_dependencies,report_bytes,
                 transport_factory=None,owner_fixture=None,continuation=None):
        if (binding.task_id!='D5.5' or profile.sha256!=current_profiles()['D5.5'].sha256
                or type(runtime) is not RuntimeBundle or runtime.kind!=C2_KIND):
            raise ContractError('Exact original D5.5 profile and runtime required')
        self.continuation=continuation
        if continuation is not None:
            from .d55_development import D55DevelopmentContinuation
            if type(continuation) is not D55DevelopmentContinuation:
                raise ContractError('Exact D5.5 current-development continuation required')
            continuation.verify_for(binding=binding,profile=profile,accepted=accepted,released=development,
                runtime=runtime,scheduling=scheduling,supervision_root=supervision_root)
        if type(scheduling) is not SchedulingScope or scheduling.data['units']!=(25 if continuation is not None else 24) or scheduling.data['max_attempts']!=1:
            raise ContractError('D5.5 requires24 single-attempt units and one Harbor case slot')
        if type(report_bytes) is not int or not 0<report_bytes<=16*1024**2 or not callable(launch_check):
            raise ContractError('Explicit D5.5 report protection and launch guard required')
        self.recording_only=transport_factory is not None
        if self.recording_only!=(getattr(owner_fixture,'recording_only',None) is True):
            raise ContractError('Exact independent owner or explicit recording endpoints required')
        if not self.recording_only and runtime.manifest.sha256!=MANIFEST:raise ContractError('Original D5.5 runtime manifest required')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.package_root=_plain(package_root);self.accepted,self.development=accepted,development
        self.invocations={(i.case_key,i.stage_id):i for i in invocations};self.branches=dict(branches)
        if len(self.invocations)!=len(invocations):raise ContractError('Duplicate D5.5 invocation')
        self.controls,self.scheduling=controls,scheduling;self.supervision_root=_plain(supervision_root)
        self.launch_check=launch_check;self.scoring_dependencies=scoring_dependencies
        self.scoring_identity=scoring_identity(scoring_dependencies,required=not self.recording_only)
        self.report_bytes=report_bytes;self.transport_factory=transport_factory;self._owner=owner_fixture
        self.admission=None;self.creation_budget=None if continuation is None else continuation.budget();self.used=set();self.backends=[]
        self.numerics=None if self.recording_only else verify_controller_numerics(runtime)
        self.controller_sha=digest(controller_code_identity())
        self.invocations_sha=digest(factor(binding,self.invocations,self.branches))
        self.backend_id=backend_identity(runtime=runtime,binding=binding,profile=profile,accepted=accepted,development=development,
            invocations_sha=self.invocations_sha,scheduling=scheduling,supervision_root=self.supervision_root,controls=controls,
            report_bytes=report_bytes,controller_sha=self.controller_sha,scoring_dependencies=self.scoring_identity,
            numerics=self.numerics,recording_only=self.recording_only,
            continuation=None if continuation is None else continuation.identity())
        self.capacity=controller_capacity(binding,self.package_root,controls,report_bytes)
        self._plan_witness=OperationPlanWitness(binding,self.package_root,self.invocations,self.branches,self.invocations_sha)

    @property
    def artifact_root(self):
        if self.continuation is None:return self.supervision_root/'trials/artifact/verifier/artifact'
        from .d55_development import D55DevelopmentContinuation
        if type(self.continuation) is not D55DevelopmentContinuation:
            raise ContractError('Exact D5.5 current-development continuation required')
        self.continuation._verify_post_budget(binding=self.binding,profile=self.profile,accepted=self.accepted,released=self.development,
            runtime=self.runtime,scheduling=self.scheduling,supervision_root=self.supervision_root,
            creation_budget=self.creation_budget)
        return self.supervision_root/'trials/development/verifier/artifact'

    def plan(self):
        return dict(**factor(self.binding,self.invocations,self.branches),binding_sha256=self.binding.sha256,
            profile_sha256=self.profile.sha256,accepted_receipt_sha256=self.accepted.receipt_sha256,backend_id=self.backend_id)

    def bind_admission(self,admission):
        if self.admission is not None or type(admission) is not ArtifactAdmission:raise ContractError('D5.5 admission binds exactly once')
        admission.validate(self.binding,self.profile,self.controls)
        if (admission.data['backend_id']!=self.backend_id or admission.data['invocation_sha256']!=digest(self.plan())
                or admission.selected_case_ids!=self.binding.case_ids or admission.data['case_chain_slots']!=CASE_CHAIN_SLOTS
                or admission.data['scope']!=('model_free_fixture' if self.recording_only else 'cluster_diagnostic')
                or admission.data['retained_output_bytes']!=self.report_bytes):
            raise ContractError('D5.5 admission differs from exact full-corpus plan')
        self.admission=admission
        self._plan_witness.bind(admission)

    def verify_runtime(self):
        if any(not f.path.startswith(RUNTIME+'/') for f in self.binding.runtime_files):
            raise ContractError('D5.5 runtime inventory extends beyond its exact original runtime')
        descriptor=verify_bound_runtime(self.binding,self.package_root,self.runtime)
        names=[f.path.removeprefix(RUNTIME+'/') for f in self.binding.runtime_files]
        expected={p.as_posix() for name in names for p in Path(name).parents if str(p)!='.'}
        actual={p.relative_to(self.runtime.root).as_posix() for p in self.runtime.root.rglob('*') if p.is_dir()}
        if actual!=expected:raise ContractError('D5.5 runtime directory inventory changed')
        return descriptor

    def verify(self):
        if self.admission is None:raise ContractError('D5.5 explicit finite admission is not bound')
        self.admission.validate(self.binding,self.profile,self.controls)
        self.development.verify(self.binding,self.accepted)
        if self.continuation is not None:self.artifact_root
        self._plan_witness.verify(self.binding,self.package_root,self.invocations,self.branches,self.admission)
        if (digest(controller_code_identity())!=self.controller_sha
                or scoring_identity(self.scoring_dependencies,required=not self.recording_only)!=self.scoring_identity):
            raise ContractError('D5.5 pinned provider inputs changed')
        self.runtime.verify(full=False)
        if not self.recording_only and verify_controller_numerics(self.runtime)!=self.numerics:
            raise ContractError('D5.5 original controller numerical closure changed')

    def owner(self):
        if self._owner is None:
            from .d43_native_owner import read
            scope=read(self.supervision_root/'d55-owner-scope.json')
            artifact_root=self.artifact_root
            audits=[str(artifact_root/u['case_id']/
                ('execution_backend' if u['members'][0]=='compile' else 'judge_backend')/'backend') for u in units(self.binding.case_ids)]
            if (scope.get('admission_sha256')!=self.admission.sha256 or scope.get('backend_id')!=self.backend_id
                    or scope.get('units')!=units(self.binding.case_ids) or scope.get('audit_directories')!=audits
                    or scope.get('case_chain_slots')!=CASE_CHAIN_SLOTS or scope.get('case_ids')!=list(self.binding.case_ids)):
                raise ContractError('D5.5 independent owner scope differs')
            self._owner=OwnerClient(self.supervision_root,digest(scope))
        return self._owner

    def check(self):
        self.verify();result=self.launch_check()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):result.close()
            raise ContractError('D5.5 launch guard must be synchronous')
        if result is not True:raise ContractError('D5.5 live Harbor launch denied')
        self.owner().check();self.admission.check_allocation(backend_id=self.backend_id,scope=self.admission.data['scope'])
        return True

    def verify_request(self,request,stage):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256 or request.controls!=self.controls
                or request.package_root!=self.package_root or request.accepted!=self.accepted
                or request.case_id not in self.binding.case_ids or request.invocation.stage_id!=stage
                or request.invocation not in (self.invocations[request.case_id,stage],self.branches.get((request.case_id,stage)))):
            raise ContractError('D5.5 request differs from exact admitted original stage')
        expected=self.artifact_root/request.case_id/(stage+'_backend')
        if _plain(request.directory)!=expected:raise ContractError('D5.5 stage audit path differs from independent owner scope')
        return self.binding.case_ids.index(request.case_id)

    def take(self,unit):
        self.check()
        if unit in self.used:raise ContractError('D5.5 unit cannot retry or replace its original allocation')
        self.used.add(unit)

    def __call__(self,request):
        index=self.verify_request(request,'judge');unit=f'case_{index:02d}_judge';self.take(unit)
        backend=D55NativeJudge(self,request,unit);self.backends.append(backend);return backend

    def transport(self,request,profile):
        if self.transport_factory is not None:return self.transport_factory(request,self.runtime,profile)
        if self.creation_budget is None:self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.supervision_root/'d55-pod-creations.json')
        return D55NativeTransport(request,self.runtime,profile,scheduling=self.scheduling,creation_budget=self.creation_budget,
            scoring_dependencies=self.scoring_dependencies)


class D55NativeGroupFactory:
    def __init__(self,factory):
        if type(factory) is not D55Factory:raise ContractError('Exact D5.5 native factory required')
        self.factory=factory
    def __call__(self,request):
        if len(request.members)!=2 or request.backend_id!=self.factory.backend_id:raise ContractError('D5.5 original shared member pair required')
        first,second=request.members;index=self.factory.verify_request(first,'compile')
        if self.factory.verify_request(second,'execution')!=index:raise ContractError('D5.5 group case differs')
        if _plain(request.directory)!=_plain(second.directory):raise ContractError('D5.5 group must use its exact execution audit directory')
        unit=f'case_{index:02d}_group';self.factory.take(unit)
        backend=D55NativeGroup(self.factory,request,unit);self.factory.backends.append(backend);return backend


class _Unit:
    def __init__(self,factory,request,unit,invocation,directory):
        self.factory,self.request,self.unit,self.invocation=factory,request,unit,invocation
        self.directory=_plain(directory);self.stage=next(s for s in factory.profile.stages if s.stage_id==invocation.stage_id)
        self.profile=replace(execution_profile(self.stage.data,c1=False),command_wall_seconds=1200 if unit.endswith('_group') else 600)
        self.transport=None;self.lease=None;self.released=False;self.completed=False;self.outcome=None
        self.deadline=None;self.member_deadline=None;self.member_index=0;self.plugin_sha=None;self.allocation_check=None
        self.backend_id=factory.backend_id;self.recording_only=factory.recording_only
    @property
    def setup_deadline(self):return getattr(self.transport,'setup_deadline',None)
    def set_allocation_check(self,check):
        if self.allocation_check is not None or not callable(check):raise ContractError('D5.5 allocation guard binds once')
        self.allocation_check=check
    async def authorize(self):
        if self.allocation_check is None:raise ContractError('Shared D5.5 allocation guard required')
        if await self.allocation_check() is False:raise ContractError('Shared D5.5 allocation denied')
        return self.factory.check()
    def bind_activity_deadline(self,started,deadline):
        if self.deadline is not None:raise ContractError('D5.5 original activity deadline cannot reset')
        self.deadline=deadline;self.factory.owner().budget(self.unit,started,deadline)
    async def allocate_projection(self,projection):
        p=self.factory;await self.authorize()
        if self.transport is not None:raise ContractError('D5.5 allocation cannot repeat')
        self.capacity=capacity(projection,workspace_mib=self.profile.workspace_mib,capture_bytes=p.controls.transfer.max_bytes,
            controller_bytes=p.controls.controller_storage_bytes)
        p.owner().claim_allocation(self.unit)
        request=TransportRequest(p.binding,p.profile,self.invocation,self.invocation.case_key,p.package_root,p.accepted,
            self.directory,p.controls,None)
        self.transport=p.transport(request,self.profile);self.transport.set_allocation_check(self.authorize)
        allocated=await self.transport.allocate();uid=allocated.get('pod_uid')
        if not isinstance(uid,str) or not uid:raise ContractError('D5.5 exact allocated Pod UID missing')
        self.lease=LeaseIdentity(uid,digest(self.stage.resource_request()));return allocated
    async def verify_plugin(self,end):
        remaining=end-time.monotonic()
        if remaining<=0:raise TimeoutError('Original D5.5 member deadline expired before plugin verification')
        proof=await self.transport.check_plugin(self.plugin_sha,remaining)
        if proof!=dict(plugin_inventory_sha256=self.plugin_sha,plugin_readonly=True):
            raise ContractError('D5.5 authenticated readonly plugin proof differs')

    async def execute_call(self,invocation,seconds):
        self.factory.check()
        if self.member_deadline is None:raise ContractError('Original D5.5 member deadline not bound')
        end=min(self.member_deadline,time.monotonic()+seconds)
        if self.plugin_sha:await self.verify_plugin(end)
        remaining=end-time.monotonic()
        if remaining<=0:raise TimeoutError('Original D5.5 member deadline expired')
        result=await self.transport.execute(list(invocation.argv),remaining);clean=result.get('cleanup_confirmed') is True
        status=('infrastructure_error' if not clean or result.get('error') or type(result.get('exit_code')) is not int
            or invocation.stage_id=='compile' and result['exit_code'] in (125,127)
            else 'completed' if result['exit_code']==0 else 'candidate_failed' if invocation.stage_id!='judge' else 'infrastructure_error')
        if self.plugin_sha and clean:await self.verify_plugin(end)
        self.factory.owner().end(self.unit,self.member_index,status,clean)
        self.outcome=StageExecution(status,clean,dict(native=result,recording_only=self.recording_only,
            plugin_inventory_sha256=self.plugin_sha,plugin_readonly=self.plugin_sha is not None))
        return self.outcome
    async def released_proof(self):
        if self.transport is not None:await self.transport.close()
        if self.lease is None:raise ContractError('Unknown D5.5 allocation requires independent parent recovery')
        p=self.factory;proof=await p.owner().release(self.unit,self.lease.lease_id,activity_completed=self.completed)
        if self.recording_only:
            if proof.get('cleanup_confirmed') is not True or proof.get('recording_only') is not True:raise ContractError('Recording D5.5 release unconfirmed')
        else:validate_release(proof,unit_id=self.unit,lease_id=self.lease.lease_id,scope_sha256=p.owner().scope_sha256,
            admission_sha256=p.admission.sha256,require_success=self.completed)
        self.released=True
        for name in ('compile-projection','execution-projection','judge-projection','cache'):
            path=self.directory/name
            if path.exists():shutil.rmtree(path)
        return dict(cleanup_confirmed=True,independent_owner=proof,recording_only=self.recording_only,unit_id=self.unit,
            native_owner_scope_sha256=None if self.recording_only else p.owner().scope_sha256)


class D55NativeGroup(_Unit):
    def __init__(self,factory,request,unit):
        super().__init__(factory,request,unit,request.members[0].invocation,request.directory)
        self.members=tuple(r.invocation for r in request.members)
    def admitted_plan(self,plan):
        from .d55_native_plan import D55EvaluationPlan
        if type(plan) is D55EvaluationPlan:
            if plan.factory is not self.factory:raise ContractError('D5.5 evaluation belongs to another factory')
            return plan.group(self.members)
        if canonical_bytes(plan)!=canonical_bytes(self.factory.plan()):raise ContractError('D5.5 admitted compact plan changed')
        return D55GroupPlan.create(plan,self.factory.binding,self.members)
    async def allocate(self):
        p=self.factory;self.directory.mkdir(parents=True,exist_ok=False)
        # The exact installation context belongs to this synchronous controller
        # operation. A to_thread copy would share its mutable ancestor batch
        # across successive case chains. Recheck before any resource await.
        p.verify_runtime()
        self.projection,_=group_projection(p.binding,self.members[0],p.package_root,p.accepted,self.directory/'compile-projection')
        await self.allocate_projection(self.projection);return self.lease
    async def setup(self,lease):
        if lease!=self.lease:raise ContractError('D5.5 setup lease changed')
        return dict(native=await self.transport.setup(self.projection),capacity=self.capacity)
    def bind_member_deadline(self,invocation,started,deadline):
        if invocation!=self.members[self.member_index]:raise ContractError('D5.5 original member order changed')
        self.member_deadline=deadline;self.factory.owner().begin(self.unit,self.member_index,invocation.stage_id,started,deadline)
    def finish_activity_budget(self,finished):self.factory.owner().finish(self.unit,finished);self.completed=True
    async def execute_member(self,invocation,lease,seconds,*,upstream):
        if lease!=self.lease or invocation!=self.members[self.member_index]:raise ContractError('D5.5 exact member/lease required')
        if self.member_index:
            p=self.factory
            projection,self.plugin_sha=group_projection(p.binding,invocation,p.package_root,p.accepted,
                self.directory/'execution-projection',upstream=upstream)
            capacity(projection,workspace_mib=self.profile.workspace_mib,capture_bytes=p.controls.transfer.max_bytes,
                controller_bytes=p.controls.controller_storage_bytes)
            remaining=self.member_deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('Original D5.5 execution deadline expired during projection')
            activation=await self.transport.activate_execution(projection,self.plugin_sha,remaining)
            if activation.get('plugin')!=dict(plugin_inventory_sha256=self.plugin_sha,plugin_readonly=True):
                raise ContractError('D5.5 execution activation lacks exact readonly plugin proof')
        elif upstream is not None:raise ContractError('D5.5 compile cannot inherit output')
        return await self.execute_call(invocation,seconds)
    async def collect_member(self,invocation,lease,destination):
        if (lease!=self.lease or self.outcome is None or self.member_index>=len(self.members)
                or invocation!=self.members[self.member_index]):raise ContractError('D5.5 capture requires stopped exact member')
        await self.transport.capture_member(invocation,self.outcome.status,destination,self.factory.controls.transfer.max_bytes)
        self.member_index+=1;self.outcome=None
    async def release(self,lease):
        if self.lease is None or lease!=self.lease:raise ContractError('D5.5 release lease changed')
        return LeaseRelease(self.lease.lease_id,True,True,await self.released_proof())


class D55NativeJudge(_Unit):
    def __init__(self,factory,request,unit):super().__init__(factory,request,unit,request.invocation,request.directory)
    async def allocate(self):
        p=self.factory;self.directory.mkdir(parents=True,exist_ok=False)
        p.verify_runtime()
        self.projection=judge_projection(self.request.data,self.directory/'judge-projection')
        return await self.allocate_projection(self.projection)
    async def setup(self):return dict(native=await self.transport.setup(self.projection),capacity=self.capacity)
    def bind_activity_deadline(self,started,deadline):
        super().bind_activity_deadline(started,deadline);self.member_deadline=deadline
        self.factory.owner().begin(self.unit,0,'judge',started,deadline)
    async def execute(self,seconds):
        outcome=await self.execute_call(self.invocation,seconds)
        if outcome.status=='completed' and outcome.process_cleanup_confirmed:
            self.factory.owner().finish(self.unit,time.monotonic());self.completed=True
        return outcome
    async def collect(self,destination):
        if self.outcome is None:raise ContractError('D5.5 judge capture requires stopped process')
        await self.transport.capture_member(self.invocation,self.outcome.status,destination,min(self.factory.report_bytes,self.factory.controls.transfer.max_bytes))
    async def close(self):return await self.released_proof()
