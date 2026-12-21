"""Exact D54 split execution and original separate judge under an independent owner."""
from .d5_time_policy import EXECUTION_SECONDS
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
from dataclasses import asdict,replace
import inspect
from pathlib import Path
import time
from .artifact_backend import _plain,_guarded_sandbox,controller_code_identity
from .artifact_admission import ArtifactAdmission
from .budgets import Deadline
from .d54_native_driver import D54SplitDriver
from .d54_native_runtime import D54RoleRuntime
from .d54_native_inputs import verify_runtime,controller_capacity
from .d54_native_owner import OwnerClient,validate_release,units
from .d54_native_plan import factor,OperationPlan
from .d54_native_projection import project_execution
from .d54_split_pod import D54SplitSandbox
from .d54_judge_transport import D54JudgeTransport
from .pipeline import StageExecution
from .d5_time_policy import profiles as current_profiles
from .schema import ContractError,canonical_bytes,digest
from .scheduling import SchedulingScope,PodCreationBudget


def backend_identity(*,binding,profile,accepted,development,runtime,controller_sha,partition,controls,scheduling,
                     supervision_root,report_bytes,process_stop_seconds,invocations_sha,capacity,continuation=None,artifact_root=None):
    """Pure canonical derivation; callers independently authenticate every input.

    The standalone v2 byte protocol is unchanged. The independent genuine
    parent uses the same derivation without fabricating a live worker backend.
    """
    value='native-d54-split-v2:'+digest(dict(binding_sha256=binding.sha256,profile_sha256=profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,development_sha256=digest(development.cleanup),
        runtime=dict(directory=str(runtime.directory),receipt_sha256=runtime.receipt_sha256),
        controller_code_sha256=controller_sha,partition=partition.identity,controls=controls.to_dict(),
        scheduling=scheduling.data,supervision_root=str(supervision_root),report_bytes=report_bytes,process_stop_seconds=process_stop_seconds,
        invocations_sha256=invocations_sha,capacity=capacity))
    if continuation is not None:
        if artifact_root is None:raise ContractError('D54 genuine identity requires its exact artifact root')
        value='native-d54-genuine-post-v1:'+digest(dict(standalone_backend_id=value,
            continuation=continuation,artifact_root=str(artifact_root)))
    return value


class D54Factory:
    def __init__(self,*,binding,profile,package_root,accepted,development,runtime,invocations,controls,
                 scheduling,supervision_root,launch_check,report_bytes,process_stop_seconds,continuation=None):
        if (binding.task_id!='D5.4' or profile.sha256!=current_profiles()['D5.4'].sha256
                or type(runtime) is not D54RoleRuntime or not callable(launch_check)):
            raise ContractError('Exact D54 native source profile/runtime/guard required')
        if continuation is not None:
            from .d54_development_backend import D54DevelopmentContinuation
            if type(continuation) is not D54DevelopmentContinuation:raise ContractError('Exact D54 genuine development continuation required')
        self.continuation=continuation
        if (type(scheduling) is not SchedulingScope or scheduling.data['units']!=(24 if continuation is None else 25)
                or scheduling.data['max_attempts']!=1 or controls.cleanup_seconds!=120
                or type(process_stop_seconds) is not int or process_stop_seconds!=120):
            raise ContractError('D5424 single-attempt leases and original120s cleanup required')
        self.binding,self.profile,self.runtime=binding,profile,runtime
        self.package_root=_plain(package_root);self.accepted,self.development=accepted,development
        self.controls,self.scheduling=controls,scheduling;self.supervision_root=_plain(supervision_root)
        self.launch_check=launch_check;self.report_bytes=report_bytes;self.recording_only=False;self.process_stop_seconds=process_stop_seconds
        self.invocations={(i.case_key,i.stage_id):i for i in invocations}
        if len(self.invocations)!=len(invocations):raise ContractError('D54 duplicate invocation')
        self.branches={key:replace(i,argv=i.argv+('--candidate-failed',)) for key,i in self.invocations.items() if key[1]=='judge'}
        self.invocations_sha=digest(factor(binding,self.invocations,self.branches))
        self.runtime_value,self.partition=verify_runtime(binding,runtime)
        self._partition_sha=self.partition.sha256
        self.capacity=controller_capacity(binding,self.package_root,self.runtime_value,controls,report_bytes)
        self.controller_sha=digest(controller_code_identity());self._runtime_sha=runtime.receipt_sha256;self._runtime_root=runtime.directory
        self.backend_id=backend_identity(binding=binding,profile=profile,accepted=accepted,development=development,
            runtime=runtime,controller_sha=self.controller_sha,partition=self.partition,controls=controls,scheduling=scheduling,
            supervision_root=self.supervision_root,report_bytes=report_bytes,process_stop_seconds=process_stop_seconds,
            invocations_sha=self.invocations_sha,capacity=self.capacity,
            continuation=None if continuation is None else continuation.identity(),artifact_root=self.artifact_root)
        self.admission=None;self._owner=None;self.creation_budget=None;self.used=set();self.backends=[]
        self.witness=OperationPlan(binding,self.package_root,self.invocations,self.branches,self.invocations_sha)

    @property
    def artifact_root(self):
        if self.continuation is None:return self.supervision_root/'trials/artifact/verifier/artifact'
        return self.continuation.owner.artifact_root

    def plan(self):
        return dict(**factor(self.binding,self.invocations,self.branches),binding_sha256=self.binding.sha256,
            profile_sha256=self.profile.sha256,accepted_receipt_sha256=self.accepted.receipt_sha256,backend_id=self.backend_id)

    def bind_admission(self,admission):
        if self.admission is not None or type(admission) is not ArtifactAdmission:raise ContractError('D54 admission binds once')
        admission.validate(self.binding,self.profile,self.controls)
        if (admission.data['backend_id']!=self.backend_id or admission.data['invocation_sha256']!=digest(self.plan())
                or admission.selected_case_ids!=self.binding.case_ids or admission.data['case_chain_slots']!=1
                or admission.data['scope']!='cluster_diagnostic' or admission.data['retained_output_bytes']!=self.report_bytes):
            raise ContractError('D54 admission differs from complete original split plan')
        self.admission=admission;self.witness.bind(admission)

    def verify(self):
        if self.admission is None:raise ContractError('D54 native admission is not bound')
        self.admission.validate(self.binding,self.profile,self.controls)
        if (type(self.process_stop_seconds) is not int or self.process_stop_seconds!=120 or self.partition.sha256!=self._partition_sha
                or self.report_bytes!=self.admission.data['retained_output_bytes']):
            raise ContractError('D54 original process-stop/partition/report protections changed')
        self.development.verify(self.binding,self.accepted)
        if self.continuation is not None:self.continuation.verify_for(self)
        self.witness.verify(self.binding,self.package_root,self.invocations,self.branches,self.admission)
        if (self.runtime.receipt_sha256!=self._runtime_sha or self.runtime.directory!=self._runtime_root
                or digest(controller_code_identity())!=self.controller_sha):
            raise ContractError('D54 native worker/controller source changed')

    def owner(self):
        if self._owner is None:
            from .d43_native_owner import read
            scope=read(self.supervision_root/'d54-owner-scope.json')
            audits=[str(self.artifact_root/u['case_id']/(u['members'][0]+'_backend')/'backend')
                for u in units(self.binding.case_ids)]
            if (scope.get('admission_sha256')!=self.admission.sha256 or scope.get('backend_id')!=self.backend_id
                    or scope.get('units')!=units(self.binding.case_ids) or scope.get('audit_directories')!=audits
                    or scope.get('case_ids')!=list(self.binding.case_ids) or scope.get('process_stop_seconds')!=self.process_stop_seconds):
                raise ContractError('D54 independent owner scope differs')
            self._owner=OwnerClient(self.supervision_root,digest(scope))
        return self._owner

    def check(self):
        self.verify();value=self.launch_check()
        if inspect.isawaitable(value):
            if inspect.iscoroutine(value):value.close()
            raise ContractError('D54 launch guard must be synchronous')
        if value is not True:raise ContractError('D54 live Harbor launch denied')
        self.owner().check();self.admission.check_allocation(backend_id=self.backend_id,scope='cluster_diagnostic')
        return True

    def budget(self):
        if self.continuation is not None:return self.continuation.owner.budget()
        if self.creation_budget is None:self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.supervision_root/'d54-pod-creations.json')
        return self.creation_budget

    def __call__(self,request):
        stage=request.invocation.stage_id;key=(request.case_id,stage)
        if (request.binding is not self.binding or request.profile.sha256!=self.profile.sha256
                or request.package_root!=self.package_root or request.accepted!=self.accepted or request.controls!=self.controls
                or request.invocation!=self.invocations.get(key) or request.data is not None
                or request.directory!=self.artifact_root/request.case_id/(stage+'_backend')):
            raise ContractError('D54 request differs from exact original admitted stage')
        self.check();unit=f'case_{self.binding.case_ids.index(request.case_id):02d}_{stage}'
        if unit in self.used:raise ContractError('D54 original allocation cannot retry')
        self.used.add(unit);backend=D54Backend(self,request,unit);self.backends.append(backend);return backend


def supports_inner_isolation(registration):
    from .artifact import ArtifactRegistration
    if type(registration) is not ArtifactRegistration or type(registration.backend_factory) is not D54Factory:return False
    f=registration.backend_factory
    if (registration.binding is not f.binding or registration.profile.sha256!=f.profile.sha256
            or registration.backend_id!=f.backend_id or registration.scope!='cluster_diagnostic'
            or registration.resource_group_factory is not None or registration.execution_resume is not None
            or registration.terminal_policy is not None or registration.candidate_failure_invocations!=f.branches):
        raise ContractError('D54 native isolation registration differs from exact factory')
    return True


class D54Backend:
    def __init__(self,factory,request,unit):
        self.factory,self.request,self.unit=factory,request,unit
        self.stage=request.invocation.stage_id;self.directory=_plain(request.directory)
        self.backend_id=factory.backend_id;self.recording_only=False;self.allocation_check=None
        self.sandbox=None;self.transport=None;self.driver=None;self.lease_id=None;self.deadline=None;self.started=None
        self.proof=None;self.outcome=None;self.completed=False;self.released=False;self._proof_json=None

    @property
    def setup_deadline(self):return getattr(self.sandbox,'setup_deadline',None)

    def set_allocation_check(self,check):
        if self.allocation_check is not None or not callable(check):raise ContractError('D54 shared allocation guard binds once')
        self.allocation_check=check

    async def authorize(self):
        if self.allocation_check is None:raise ContractError('D54 shared allocation guard is required')
        result=self.allocation_check()
        if inspect.isawaitable(result):result=await result
        if result is not None and result is not True:
            if inspect.iscoroutine(result):result.close()
            raise ContractError('D54 shared allocation guard refused')
        return self.factory.check()

    async def allocate(self):
        p=self.factory;r=self.request
        if self.sandbox is not None or self.transport is not None:raise ContractError('D54 native allocation is one-use')
        p.verify();verify_runtime(p.binding,p.runtime);await self.authorize()
        self.directory.mkdir(parents=True,exist_ok=False)
        if self.stage=='execution':
            self.projection=project_execution(p.binding,r.invocation,p.package_root,p.accepted,self.directory/'projection')
            self.projection.capacity(p.partition)
        else:
            from .d54_judge_projection import project
            self.projection,self.mounts,self.files=project(p.binding,r.invocation,p.package_root,p.accepted,r.upstream,self.directory/'projection')
        await self.authorize();p.owner().claim_allocation(self.unit)
        if self.stage=='execution':
            Sandbox=_guarded_sandbox(D54SplitSandbox,self.authorize,scheduling=p.scheduling,creation_budget=p.budget())
            self.sandbox=Sandbox(self.directory/'backend',partition=p.partition,phase_seconds=EXECUTION_SECONDS,
                queue_seconds=p.controls.queue_seconds,transfer_seconds=p.controls.transfer_seconds,cleanup_seconds=p.controls.cleanup_seconds)
            result=await self.sandbox.prepare_allocation(setup_seconds=p.controls.setup_seconds,cleanup_seconds=p.controls.cleanup_seconds,
                transfer_seconds=p.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(p.controls))
        else:
            invocation=p.branches[r.case_id,'judge'] if r.upstream.verify()['status']=='candidate_failed' else r.invocation
            self.transport=D54JudgeTransport(replace(r,invocation=invocation),p.runtime,scheduling=p.scheduling,creation_budget=p.budget())
            self.transport.set_allocation_check(self.authorize);result=await self.transport.allocate();self.sandbox=self.transport.sandbox
        self.lease_id=result.get('pod_uid')
        if type(self.lease_id) is not str or not self.lease_id:raise ContractError('D54 owned Pod UID missing')
        return result

    async def setup(self):
        p=self.factory
        if self.stage=='execution':
            self.driver=D54SplitDriver(sandbox=self.sandbox,runtime=p.runtime,projection=self.projection,
                transfer=p.controls.transfer,setup_seconds=p.controls.setup_seconds,transfer_seconds=p.controls.transfer_seconds,
                cleanup_seconds=p.process_stop_seconds)
            native=await self.driver.prepare()
        else:native=await self.transport.setup(self.projection,self.mounts,self.files)
        return dict(native=native,capacity=p.capacity)

    def bind_activity_deadline(self,started,deadline):
        self.factory.verify()
        seconds=EXECUTION_SECONDS if self.stage=='execution' else 600
        if self.deadline is not None or deadline!=started+seconds:raise ContractError('D54 original stage deadline cannot renew')
        self.started,self.deadline=started,deadline
        if self.stage=='execution':
            self.driver.bind_activity_deadline(Deadline(deadline))
            self._prepared_pair=self.driver.pair;self._issued_driver=self.driver
        self.factory.owner().budget(self.unit,started,deadline,pair_sha256=self.driver.pair.sha256 if self.driver else None)
        self.factory.owner().begin(self.unit,0,self.stage,started,deadline)

    async def execute(self,seconds):
        if self.deadline is None or self.outcome is not None:raise ContractError('D54 activity requires one issued original clock')
        if self.stage=='execution':
            proof=await self.driver.execute();self.proof=proof;self._proof_json=canonical_bytes(proof)
            clean=proof.get('process_writers_stopped') is True
            status='completed' if proof.get('status')=='valid' else 'candidate_failed' if proof.get('status') in (
                'timeout','workspace_budget','submission_error','invalid_submission') else 'infrastructure_error'
            evidence=dict(native_status=proof.get('status'),support_healthy=clean,learner_cleanup=clean,support_cleanup=clean,
                d54_completion=proof,pair_sha256=self.driver.pair.sha256)
            if proof.get('schema') in ('harbor-d54-bounded-timeout-proof-v1','harbor-d54-bounded-validated-completion-v1'):
                self.factory.owner().completion(self.unit,proof)
        else:
            remaining=min(seconds,self.deadline-time.monotonic())
            if remaining<=0:raise TimeoutError('Original D54 judge activity expired')
            result=await self.transport.execute(list(self.transport.request.invocation.argv),remaining)
            clean=result.get('cleanup_confirmed') is True
            status='completed' if clean and result.get('exit_code')==0 and not result.get('error') else 'infrastructure_error'
            evidence=dict(native=result)
        self.outcome=StageExecution(status,clean,evidence)
        self.factory.owner().end(self.unit,0,status,clean)
        if clean and status in ('completed','candidate_failed'):
            self.factory.owner().finish(self.unit,time.monotonic());self.completed=True
        return self.outcome

    async def collect(self,destination):
        if self.outcome is None or not self.outcome.process_cleanup_confirmed:raise ContractError('D54 capture requires stopped processes')
        if self.stage=='execution':
            if canonical_bytes(self.proof)!=self._proof_json:raise ContractError('D54 sealed proof changed before capture')
            return await self.driver.capture(self.proof,destination)
        return await self.transport.collect(destination,'/output',min(self.factory.report_bytes,self.factory.controls.transfer.max_bytes))

    async def close(self):
        if self.released:raise ContractError('D54 owned resource cannot be released twice')
        if self.sandbox is not None:await self.sandbox.close()
        if self.lease_id is None:raise ContractError('D54 unknown allocation requires independent parent recovery')
        p=self.factory;owner=p.owner();proof=await owner.release(self.unit,self.lease_id,activity_completed=self.completed)
        validate_release(proof,unit_id=self.unit,lease_id=self.lease_id,scope_sha256=owner.scope_sha256,
            admission_sha256=p.admission.sha256,require_success=self.completed)
        self.released=True
        return dict(cleanup_confirmed=True,independent_owner=proof,unit_id=self.unit,native_owner_scope_sha256=owner.scope_sha256)


def completion_after_deadline(backend,*,binding,profile,accepted,stage_id,case_id,started,deadline,observed,outcome):
    """Only this exact prepared native pair can finish original bounded cleanup.

    The driver authenticated original worker nonce/PID/start/input/output and
    deadline receipts before returning. This gate binds that exact driver and
    immutable result to the shared stage invocation; JSON alone is no authority.
    """
    from .artifact import _AuthorizedBackend
    if type(backend) is not _AuthorizedBackend or type(backend.backend) is not D54Backend:return False
    value=backend.backend;p=value.factory
    if type(p) is not D54Factory or stage_id!='execution':return False
    task=asyncio.current_task()
    if task is not None and task.cancelling():raise asyncio.CancelledError()
    value.factory.verify()
    if (value.request.binding is not binding or profile.sha256!=p.profile.sha256 or accepted!=p.accepted
            or value.request.case_id!=case_id or value.stage!='execution' or value.started!=started or value.deadline!=deadline
            or value.outcome is not outcome or type(value.driver) is not D54SplitDriver
            or value.driver is not value._issued_driver or value.driver.pair is not value._prepared_pair
            or value.driver.deadline.end!=deadline or value.driver.pair.deadline!=deadline
            or not value.completed or not outcome.process_cleanup_confirmed
            or canonical_bytes(value.proof)!=value._proof_json
            or canonical_bytes(outcome.evidence.get('d54_completion'))!=value._proof_json):
        raise ContractError('D54 completion does not belong to this exact issued native stage')
    proof=value.proof
    if (proof.get('schema') not in ('harbor-d54-bounded-timeout-proof-v1','harbor-d54-bounded-validated-completion-v1')
            or proof.get('prepared_pair_sha256')!=value._prepared_pair.sha256 or proof.get('lease_id')!=value.lease_id
            or proof.get('case_id')!=case_id or proof.get('activity_deadline_monotonic')!=deadline
            or proof.get('activity_transport_closed_monotonic')!=value.driver.closed_activity
            or proof.get('process_writers_stopped') is not True or proof.get('resource_lease_released') is not False
            or proof.get('judge_authorized') is not False
            or not deadline<=observed<proof['cleanup_deadline_monotonic']<=deadline+p.process_stop_seconds
            or not started<=proof['parent_observed_monotonic']<=observed):
        raise ContractError('D54 late completion exceeds original cleanup or lost its pair identity')
    if proof['schema']=='harbor-d54-bounded-timeout-proof-v1':
        if proof['status']!='timeout' or outcome.status!='candidate_failed' or proof.get('normal_output_accepted') is not False:
            raise ContractError('D54 original timeout cannot supply normal output')
    elif (not started<=proof['validation_parent_observed_monotonic']<deadline
            or (proof['status']=='valid')!=(outcome.status=='completed')):
        raise ContractError('D54 original validation was not sealed before the activity deadline')
    return True
