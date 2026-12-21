"""Exact D54 original-facade development and current accepted post continuation.

The sole split development lease and24 separate original post leases share one
finite25-POST ledger. No shell/tool facade or imported historical acceptance can
satisfy this factory. Independent ownership remains mandatory before allocation.
"""
from .d5_time_policy import EXECUTION_SECONDS
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
from dataclasses import asdict,dataclass
import inspect
import json
import math
import os
from pathlib import Path
import time

from .artifact_backend import _plain,_guarded_sandbox,controller_code_identity
from .artifact_admission import ArtifactAdmission
from .budgets import Deadline
from .c2_public import PreparedC2Public
from .d54_development_context import D54DevelopmentContext
from .d54_development_driver import D54DevelopmentLease
from .d54_development_remote_client import D54RemoteFacadeClient
from .d54_development_remote_inputs import D54FacadeStaticInputs
from .d54_development_instruction import build as build_instruction
from .d54_native_adapter import D54NativeAdapter
from .d54_native_inputs import verify_runtime,controller_capacity
from .d54_native_runtime import D54RoleRuntime
from .d54_split_pod import D54SplitSandbox
from .owner_messages import write
from .pipeline import ControlLimits
from .schema import ContractError,canonical_bytes,digest
from .scheduling import SchedulingScope,PodCreationBudget
from .tasks.d5_bridge import D5RegisteredAdapter


def shell_support_capacity(static_bytes,capacity):
    """Reserve development editor storage inside the existing support volume."""
    from .d54_shell_guest import WORK_BYTES,SUBMISSION_BYTES,CONTROL_BYTES
    reserved=static_bytes+WORK_BYTES+SUBMISSION_BYTES+CONTROL_BYTES
    if reserved>=capacity:
        raise ContractError('D54 editor plus original inputs exceed support-work capacity')
    return dict(static_bytes=static_bytes,work_bytes=WORK_BYTES,submission_bytes=SUBMISSION_BYTES,
        control_bytes=CONTROL_BYTES,reserved_bytes=reserved,support_capacity_bytes=capacity,
        remaining_for_history_bytes=capacity-reserved)


@dataclass(frozen=True)
class D54DevelopmentRecipe:
    _json:str
    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    @property
    def post_layout(self):return [[case,stage] for case in self.data['case_ids'] for stage in ('execution','judge')]
    @property
    def post_template_id(self):return 'native-d54-genuine-post-template-v1:'+self.sha256


class D54DevelopmentFactory:
    recording=False
    def __init__(self,*,binding,profile,package_root,controls,runtime,directory,launch_check,scheduling,
                 creation_ledger,authorization,registered,public,context,inputs,report_bytes,summary_seconds=120,interface=None,
                 diagnostic_development_seconds=None,diagnostic_seed=None):
        from .d5_time_policy import profiles as current_profiles
        if (binding.task_id!='D5.4' or profile.sha256!=current_profiles()['D5.4'].sha256
                or type(runtime) is not D54RoleRuntime or type(controls) is not ControlLimits
                or type(scheduling) is not SchedulingScope or scheduling.data['units']!=25 or scheduling.data['max_attempts']!=1
                or controls.cleanup_seconds!=120 or type(registered) is not D5RegisteredAdapter
                or type(public) is not PreparedC2Public or type(context) is not D54DevelopmentContext
                or type(inputs) is not D54FacadeStaticInputs or not callable(launch_check)):
            raise ContractError('Exact D54 genuine original-facade25-unit recipe required')
        from .d54_shell_controller import CONTRACT as SHELL_CONTRACT,build_instruction as shell_instruction
        if interface not in (None,SHELL_CONTRACT):raise ContractError('Unknown D54 development interface')
        from .d54_development_budget import development_seconds
        seconds=development_seconds(diagnostic_development_seconds)
        if diagnostic_development_seconds is not None and interface!=SHELL_CONTRACT:
            raise ContractError('D54 short diagnostic requires the versioned shell interface')
        if diagnostic_seed is not None and (diagnostic_development_seconds is None or interface!=SHELL_CONTRACT):
            raise ContractError('D54 diagnostic seed requires an explicit short shell diagnostic')
        diagnostic={} if diagnostic_development_seconds is None else dict(diagnostic_development_seconds=diagnostic_development_seconds)
        if diagnostic_seed is not None:diagnostic['diagnostic_seed']=dict(diagnostic_seed)
        self.interface=interface
        self.binding,self.profile,self.controls,self.runtime=binding,profile,controls,runtime
        self.package_root,self.directory=_plain(package_root),_plain(directory);self.supervision_root=self.directory.parent
        self.scheduling=scheduling;self.creation_ledger=_plain(creation_ledger);self.launch_check=launch_check
        self.authorization=dict(authorization);self.registered=registered;self.adapter=D54NativeAdapter(registered)
        self.public,self.context,self.inputs=public,context,inputs
        self.case_ids=tuple(binding.case_ids);self.report_bytes=report_bytes;self.summary_seconds=summary_seconds;self.process_stop_seconds=120
        if (self.directory.name!='development-backend' or self.creation_ledger!=self.supervision_root/'d54-development-pod-creations.json'
                or len(self.case_ids)!=12 or len(set(self.case_ids))!=12
                or type(summary_seconds) is not int or not 0<summary_seconds<=120):
            raise ContractError('D54 exact run-owned development layout required')
        a=self.authorization
        from .allocation_policy import authorization_window_seconds
        stage_seconds={stage.stage_id:stage.data['active_seconds'] for stage in profile.stages}
        activity_seconds=seconds+len(self.case_ids)*(stage_seconds['execution']+stage_seconds['judge'])
        window_limit=authorization_window_seconds(controls,allocation_units=25,activity_seconds=activity_seconds,
            transfer_units=25,summary_seconds=summary_seconds,extra_seconds=1440)
        if (set(a)!={'authorization_ref','not_before','expires_at'} or type(a['authorization_ref']) is not str or not a['authorization_ref']
                or any(type(a[k]) not in (int,float) or not math.isfinite(a[k]) for k in ('not_before','expires_at'))
                or not 0<a['expires_at']-a['not_before']<=window_limit):raise ContractError('One finite D54 development/post window required')
        binding.verify(self.package_root,profile);context.verify(binding,self.package_root)
        self.runtime_value,self.partition=verify_runtime(binding,runtime)
        self.instruction=(build_instruction(public,**diagnostic) if interface is None else shell_instruction(public,**diagnostic));static=inputs.verify()
        if tuple(binding.public_files)!=public.public_files('tasks/D5.4/public'):
            raise ContractError('D54 facade public inputs differ from its exact canonical instruction package')
        if static['context_sha256']!=context.sha256 or static['binding_sha256']!=binding.sha256:
            raise ContractError('D54 static support/public inputs differ from genuine binding')
        self.stage=next(s for s in profile.stages if s.stage_id=='development');visible=binding.stage_files('development')
        if (self.stage.data['active_seconds']!=3600 or visible['private'] or visible['metadata']
                or set(visible['public'])!=set(binding.public_files) or binding not in registered.bindings()):
            raise ContractError('D54 agent exposes only original public facade under one3600s session')
        from .d54_development_submission import protection
        protection(controls.transfer.to_dict())
        self.post_capacity=post_capacity=controller_capacity(binding,self.package_root,self.runtime_value,controls,report_bytes)
        static_bytes=static['inventory']['allocated_bytes']
        components=dict(post_retention=post_capacity['required_bytes'],static_facade_inputs=static_bytes,
            stopped_submission_and_accepted_copy=2*5*1024**3,development_control_evidence=256*1024**2)
        if sum(components.values())>controls.controller_storage_bytes:
            raise ContractError('D54 genuine source/accepted/post capacity exceeds explicit controller protection')
        self.capacity=dict(schema='harbor-d54-genuine-controller-capacity-v1',components=components,
            required_bytes=sum(components.values()),controller_protection_bytes=controls.controller_storage_bytes,
            operational_failure='infrastructure_error',sampled_enforcement=True,hard_directory_quota=False)
        if interface is not None:
            # Shared support-work owns both the original history and new editor.
            # Real occupied bytes are checked remotely before/through/after exec.
            self.capacity['development_support_work']=shell_support_capacity(
                static_bytes,self.partition.support_work_mib*1024**2)
        self.code_sha=digest(controller_code_identity())
        self.recipe=D54DevelopmentRecipe(canonical_bytes(dict(schema='harbor-d54-genuine-development-v1',task_id='D5.4',
            binding_sha256=binding.sha256,profile_sha256=profile.sha256,context_sha256=context.sha256,
            runtime=dict(directory=str(runtime.directory),receipt_sha256=runtime.receipt_sha256),partition=self.partition.identity,
            inputs=dict(directory=str(inputs.directory),receipt_sha256=inputs.receipt_sha256),
            instruction=self.instruction.identity,public=dict(directory=str(public.directory),receipt_sha256=public.receipt_sha256),
            case_ids=list(self.case_ids),development_seconds=seconds,rollout_seconds=EXECUTION_SECONDS,process_stop_seconds=120,**diagnostic,
            scheduling=scheduling.data,creation_ledger=str(self.creation_ledger),authorization=a,
            tool_contract=interface or 'harbor-d54-original-tool-contract-v1',facade_workspace_owner='support-work',
            original_service_cpu=1,original_service_memory_bytes=2*1024**3)).decode())
        self._identity=canonical_bytes(self.identity());self.backend_id='native-d54-genuine-development-v1:'+digest(self.identity())
        self.created=False;self.backend=None;self.creation_budget=None;self._owner=None
        self._accepted_receipt_sha=None;self._release=None;self._continuation=None;self._post_job=None;self._post_factory=None
        self.verify()

    @property
    def development_seconds(self):
        from .d54_development_budget import development_seconds
        value=self.recipe.data
        seconds=development_seconds(value.get('diagnostic_development_seconds'))
        if value['development_seconds']!=seconds:raise ContractError('D54 development allowance identity changed')
        return seconds
    @property
    def artifact_root(self):return self.supervision_root/'trials/development/verifier/artifact'
    @property
    def layout(self):return [['D5.4','development'],*self.recipe.post_layout]
    @property
    def post_template_id(self):return self.recipe.post_template_id
    def identity(self):
        return dict(schema='harbor-d54-genuine-factory-v1',recipe=self.recipe.data,directory=str(self.directory),
            controls=self.controls.to_dict(),controller_code_sha256=self.code_sha,capacity=self.capacity,post_capacity=self.post_capacity,
            report_bytes=self.report_bytes,summary_seconds=self.summary_seconds,production_transport=True,
            recording_transport=False,qualification_passed=False)
    def verify(self):
        from .d54_development_verification import _reuse_factory_check
        if _reuse_factory_check(self):return
        self.binding.verify(self.package_root,self.profile);self.context.verify(self.binding,self.package_root)
        value,partition=verify_runtime(self.binding,self.runtime);static=self.inputs.verify();r=self.recipe.data
        self.instruction.verify(self.public)
        if (canonical_bytes(self.identity())!=self._identity or digest(controller_code_identity())!=self.code_sha
                or r['binding_sha256']!=self.binding.sha256 or r['profile_sha256']!=self.profile.sha256
                or r['tool_contract']!=(self.interface or 'harbor-d54-original-tool-contract-v1')
                or r['context_sha256']!=self.context.sha256 or r['partition']!=partition.identity
                or tuple(self.binding.public_files)!=self.public.public_files('tasks/D5.4/public')
                or r['runtime']!=dict(directory=str(self.runtime.directory),receipt_sha256=self.runtime.receipt_sha256)
                or r['inputs']!=dict(directory=str(self.inputs.directory),receipt_sha256=self.inputs.receipt_sha256)
                or static['context_sha256']!=self.context.sha256 or r['instruction']!=self.instruction.identity
                or r['public']!=dict(directory=str(self.public.directory),receipt_sha256=self.public.receipt_sha256)
                or r['scheduling']!=self.scheduling.data or r['creation_ledger']!=str(self.creation_ledger)
                or r['authorization']!=self.authorization or self.binding not in self.registered.bindings()
                or self.case_ids!=self.binding.case_ids or r['case_ids']!=list(self.case_ids)
                or self.partition.identity!=partition.identity or self.process_stop_seconds!=120
                or self.directory!=self.supervision_root/'development-backend'
                or self.creation_ledger!=self.supervision_root/'d54-development-pod-creations.json'):
            raise ContractError('D54 genuine original source/runtime/instruction identity changed')
    def verify_job(self,job):
        self.verify()
        return self._verify_job_structure(job)
    def _verify_job_structure(self,job):
        # Only a current synchronous VerifiedJob may reuse this part alone.
        from .development_run import DevelopmentJob
        from .d54_harness import CONTRACT,contract_identity
        if (type(job) is not DevelopmentJob or job.backend_factory is not self or job.binding is not self.binding
                or job.profile.sha256!=self.profile.sha256 or job.package_root!=self.package_root or job.controls!=self.controls
                or job.backend_id!=self.backend_id or job.case_ids!=self.case_ids or job.authorization!=self.authorization
                or job.launch_gate is not self.launch_check or job.validator!=self.validate_submission
                or job.post_submit_factory!=self.build_post_job or job.post_backend_id!=self.post_template_id
                or job.max_bytes!=5*1024**3 or job.max_entries is not None
                or job.harness.identity().get('tool_contract')!=(contract_identity(CONTRACT) if self.interface is None else None)):
            raise ContractError('D54 DevelopmentJob escaped its exact original facade contract')
        return True
    def validate_submission(self,path):
        self.verify();return self.registered.validate_submission(self.binding,path)
    def budget(self):
        self.verify()
        if self.creation_budget is None:self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger)
        return self.creation_budget
    def owner(self):
        if self._owner is None:
            from .d54_development_owner import DevelopmentOwnerClient
            self._owner=DevelopmentOwnerClient(self.supervision_root,self)
        return self._owner
    def __call__(self):
        self.verify()
        if self.created:raise ContractError('D54 genuine development cannot restart')
        self.created=True;self.backend=D54DevelopmentBackend(self);return self.backend
    def _released(self,accepted,released):
        from .lifecycle import AcceptedArtifact
        from .pipeline import ReleasedDevelopment
        if type(accepted) is not AcceptedArtifact or type(released) is not ReleasedDevelopment:
            raise ContractError('Exact D54 current acceptance and development release required')
        self.verify();receipt=accepted.verify();released.verify(self.binding,accepted)
        if (type(self.backend) is not D54DevelopmentBackend or self.backend.state!='closed' or self._release is None
                or canonical_bytes(released.cleanup)!=self._release or self._accepted_receipt_sha!=accepted.receipt_sha256
                or receipt['binding_sha256']!=self.binding.sha256 or receipt['profile_sha256']!=self.profile.sha256):
            raise ContractError('D54 continuation requires this current accepted snapshot and independent development release')
        from .d54_development_owner import validate_development_release
        validate_development_release(released.cleanup['independent_owner'],self.owner().scope_sha256,accepted.receipt_sha256,self.backend.pod_uid)
    def _derive(self,accepted,released):
        self._released(accepted,released)
        if self._continuation is None:self._continuation=D54DevelopmentContinuation(self,accepted,released)
        else:self._continuation.verify(accepted,released)
        if self._post_factory is None:
            from .d54_native_backend import D54Factory
            invocations=self.adapter.post_submit_stages(self.binding,accepted.verify())
            self._post_factory=D54Factory(binding=self.binding,profile=self.profile,package_root=self.package_root,
                accepted=accepted,development=released,runtime=self.runtime,invocations=invocations,controls=self.controls,
                scheduling=self.scheduling,supervision_root=self.supervision_root,launch_check=self.launch_check,
                report_bytes=self.report_bytes,process_stop_seconds=120,continuation=self._continuation)
        return self._post_factory
    def expected_post_identity(self,accepted,released):
        factory=self._derive(accepted,released)
        return dict(backend_id=factory.backend_id,invocation_sha256=digest(factory.plan()),continuation=self._continuation.identity())
    def build_post_job(self,accepted,released):
        from .artifact import ArtifactRegistration,ArtifactRegistry
        from .harbor_integration import ArtifactJob
        factory=self._derive(accepted,released)
        if self._post_job is not None:raise ContractError('D54 genuine development produces one post Job')
        a=self.authorization
        admission=ArtifactAdmission.create(binding=self.binding,profile=self.profile,controls=self.controls,
            backend_id=factory.backend_id,scope='cluster_diagnostic',authorization_ref=a['authorization_ref'],
            not_before=a['not_before'],expires_at=a['expires_at'],case_ids=self.case_ids,case_chain_slots=1,
            acknowledged_blockers=self.profile.blockers(),invocation_sha256=digest(factory.plan()),retained_output_bytes=self.report_bytes)
        factory.bind_admission(admission)
        row=ArtifactRegistration(self.binding,self.profile,self.adapter,factory.backend_id,factory,'cluster_diagnostic',
            {'judge':('report.json',)},self.launch_check,candidate_failure_invocations=factory.branches)
        registry=ArtifactRegistry();registry.register(row)
        self._post_job=ArtifactJob(registry,self.binding,self.package_root,accepted,released,self.controls,admission,1,self.launch_check)
        self._post_job.identity();return self._post_job
    async def prepare_post_owner(self,job):
        if job is not self._post_job or self._post_factory is None:raise ContractError('D54 parent handoff requires the same produced post Job')
        self._released(job.accepted,job.development)
        return await self.owner().prepare_post(job)


class D54DevelopmentContinuation:
    def __init__(self,owner,accepted,released):
        if type(owner) is not D54DevelopmentFactory:raise ContractError('Exact D54 genuine continuation owner required')
        owner._released(accepted,released);self.owner,self.accepted,self.released=owner,accepted,released
        self.accepted_sha=accepted.receipt_sha256;self.release_sha=digest(asdict(released));self._identity=canonical_bytes(self.identity())
    def identity(self):
        f=self.owner
        return dict(schema='harbor-d54-genuine-continuation-v1',recipe_sha256=f.recipe.sha256,accepted_receipt_sha256=self.accepted_sha,
            released_development_sha256=self.release_sha,authorization=f.authorization,scheduling=f.scheduling.data,
            creation_ledger=str(f.creation_ledger),artifact_root=str(f.artifact_root),original_post_units=24,total_units=25)
    def verify(self,accepted,released):
        if (type(self.owner) is not D54DevelopmentFactory or accepted is not self.accepted or released is not self.released
                or accepted.receipt_sha256!=self.accepted_sha or digest(asdict(released))!=self.release_sha
                or canonical_bytes(self.identity())!=self._identity):raise ContractError('D54 current continuation changed')
        self.owner._released(accepted,released)
    def verify_for(self,factory):
        from .d54_native_backend import D54Factory
        self.verify(factory.accepted,factory.development);f=self.owner
        if (type(factory) is not D54Factory or factory is not f._post_factory or factory.continuation is not self or factory.binding is not f.binding
                or factory.profile.sha256!=f.profile.sha256 or factory.runtime is not f.runtime or factory.controls!=f.controls
                or factory.scheduling.data!=f.scheduling.data or factory.supervision_root!=f.supervision_root
                or factory.launch_check is not f.launch_check):raise ContractError('D54 post factory escaped current original development')


class D54DevelopmentBackend:
    def __init__(self,factory):
        if type(factory) is not D54DevelopmentFactory:raise ContractError('Exact D54 original facade factory required')
        self.factory=factory;self.state='new';self.guard=None;self.lock=asyncio.Lock()
        self.sandbox=None;self.lease=None;self.client=None;self.scorer=None;self.pod_uid=None;self._session=None
        self._stopped_snapshot=None;self._accepted=None;self._job=None;self.cleanup=None;self.shell=None
    @property
    def setup_deadline(self):return getattr(self.sandbox,'setup_deadline',None)
    def set_allocation_check(self,check):
        if self.guard is not None or self.state!='new' or not callable(check):raise ContractError('D54 allocation guard binds once')
        self.guard=check
    def verify_controller(self,job):
        if type(self) is not D54DevelopmentBackend or self.factory.backend is not self:
            raise ContractError('D54 facade controller has a substituted backend')
        self.factory.verify_job(job)
        if self._job is not None and self._job is not job:raise ContractError('D54 controller changed its original Job instance')
        self._job=job
    async def authorize(self):
        from types import MethodType
        f=self.factory;same=False
        # Do not import the optional Harbor package for standalone callers.
        if (type(self.guard) is MethodType
                and type(self.guard.__self__).__module__=='caesrbench.harbor.harbor_development'):
            from .harbor_development import _same_d54_development_check
            same=_same_d54_development_check(self)
        if same:
            # The exact gate runs the original environment recheck, including
            # one fresh full Job/runtime verification. There is no await here.
            guard=self.guard;env=guard.__self__;controller=env.controller;job=env.job;gate=f.launch_check
            owner=f._owner
            if (gate() is not True or not _same_d54_development_check(self)
                    or self.factory is not f or self.guard!=guard or f.launch_check is not gate
                    or env.controller is not controller or env.job is not job or f._owner is not owner):
                raise ContractError('D54 synchronous Harbor authorization changed')
            f.owner().check()
            return
        f.verify()
        value=f.launch_check()
        if inspect.isawaitable(value):
            if inspect.iscoroutine(value):value.close()
            raise ContractError('D54 launch guard must be synchronous')
        if value is not True:raise ContractError('D54 genuine launch guard refused')
        if self.guard is None:raise ContractError('D54 exact Harbor allocation check required')
        value=self.guard()
        if inspect.isawaitable(value):value=await value
        if value is not None and value is not True:raise ContractError('D54 Harbor allocation guard refused')
        f.owner().check()
    async def allocate(self):
        if self.state!='new':raise ContractError('D54 genuine development allocation cannot retry')
        self.state='allocating';f=self.factory;await self.authorize()
        f.directory.mkdir(parents=True,exist_ok=False);f.owner().claim_allocation()
        Sandbox=_guarded_sandbox(D54SplitSandbox,self.authorize,scheduling=f.scheduling,creation_budget=f.budget())
        self.sandbox=Sandbox(f.directory/'backend',partition=f.partition,phase_seconds=f.development_seconds,
            queue_seconds=f.controls.queue_seconds,transfer_seconds=f.controls.transfer_seconds,cleanup_seconds=f.controls.cleanup_seconds)
        result=await self.sandbox.prepare_allocation(setup_seconds=f.controls.setup_seconds,cleanup_seconds=f.controls.cleanup_seconds,
            transfer_seconds=f.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(f.controls))
        self.pod_uid=result.get('pod_uid')
        if type(self.pod_uid) is not str or not self.pod_uid:raise ContractError('D54 original development allocation has no owned UID')
        return result
    async def setup(self):
        if self.state!='allocating' or self.sandbox is None:raise ContractError('D54 genuine setup requires its one original allocation')
        f=self.factory;f.verify()
        self.lease=D54DevelopmentLease(sandbox=self.sandbox,runtime=f.runtime,transfer=f.controls.transfer,
            package_root=f.package_root,context=f.context,development_seconds=f.development_seconds)
        runtime=await self.lease.prepare();self.client=D54RemoteFacadeClient(lease=self.lease,inputs=f.inputs)
        facade=await self.client.prepare();f.verify();self.state='active'
        if f.interface is not None:
            from .d54_shell_transport import D54ShellTransport
            self.shell=D54ShellTransport(self)
        return dict(runtime=runtime,facade=facade,capacity=f.capacity,activity_started=False)
    def bind_development_clock(self,session):
        from .development import DevelopmentSession
        if (type(session) is not DevelopmentSession or self._session is not None or self.state!='active'
                or session.binding is not self.factory.binding or session.profile.sha256!=self.factory.profile.sha256
                or session.start_receipt.get('development_seconds')!=self.factory.development_seconds):
            raise ContractError('D54 facade binds only its current identity-bound session')
        self.lease.bind_session(session);self.client.bind_session(session);self._session=session
        self.factory.owner().budget(session.deadline.end-self.factory.development_seconds,session.deadline.end)
    def _active(self,state='active'):
        if self.state!=state or self._session is None or self._accepted is not None:
            raise ContractError('D54 original facade is not in its required current state')
        self.factory.verify();seconds=self._session.deadline.remaining(now=time.monotonic())
        if seconds<=0:raise TimeoutError('Original D54 development deadline expired')
        return seconds
    async def facade_call(self,name,arguments,seconds):
        self._active()
        if self.lock.locked():raise ContractError('D54 original facade dispatch remains serial')
        async with self.lock:
            try:
                async with asyncio.timeout(min(seconds,self._active())):
                    value=await self.client.call(name,arguments)
                    if value.get('kind')!='suspended':return value
                    if value['request']['kind']=='check_output':return await self.client.check_output_current()
                    if value['request']['kind']!='run_development':raise ContractError('Unknown original D54 scientific suspension')
                    from .d54_development_remote_driver import D54RemoteDevelopmentDriver
                    from .d54_development_remote_scoring import D54RemoteScoringClient
                    await self.client.project_current();driver=D54RemoteDevelopmentDriver(client=self.client)
                    await driver.prepare();self.scorer=D54RemoteScoringClient(driver);await self.scorer.start()
                    while await self.scorer.observe_ready() is None:await asyncio.sleep(min(.05,self._active()))
                    await driver.execute();await driver.archive_current()
                    reservation=await self.client.reserve_current(driver);await driver.relay_current(reservation)
                    await self.client.publish_current(driver);await self.scorer.resume()
                    while await self.scorer.observe_result() is None:await asyncio.sleep(min(.05,self._active()))
                    await driver.retire_current(self.scorer)
                    result=await self.client.complete_current(driver,self.scorer);self.scorer=None;return result
            except BaseException:
                self.state='failed'
                raise
    async def execute(self,argv,seconds):
        from .d54_shell_controller import CONTRACT,virtual_call
        if self.factory.interface!=CONTRACT or self.shell is None:
            raise ContractError('D54 legacy facade does not expose exec')
        self._active();self.shell.stopped();call=virtual_call(argv)
        if call is not None:
            # No backend lock is held while the original facade takes its lock.
            # Every previous guest command has already proved all writers stopped.
            value=await self.facade_call(*call,seconds)
            if type(value) is not dict or value.get('kind') not in ('tool_result','tool_error'):
                raise ContractError('D54 public action lacks original facade result')
            if value['kind']=='tool_result':
                if set(value)!={'kind','value'}:raise ContractError('D54 original result envelope changed')
                output=value['value'];code=0
            else:
                if (set(value)!={'kind','error_type','error','repairable'} or value['repairable'] is not True
                        or value['error_type'] not in ('ValueError','SyntaxError')):
                    raise ContractError('D54 original repairable error envelope changed')
                output=value;code=1
            raw=canonical_bytes(output)
            if len(raw)>64*1024**2:raise ContractError('D54 public feedback exceeds explicit64MiB transport protection')
            return dict(exit_code=code,stdout=raw.decode(),stderr='',cleanup_confirmed=True,
                d54_public_action=call[0],original_feedback_complete=True)
        if self.lock.locked():raise ContractError('D54 public guest commands remain serial')
        async with self.lock:return await self.shell.execute(argv,min(seconds,self._active()))
    async def read_image(self,path,max_bytes,seconds):
        if self.shell is None:raise ContractError('D54 legacy facade does not expose image reads')
        self._active();self.shell.stopped()
        if self.lock.locked():raise ContractError('D54 public guest commands remain serial')
        async with self.lock:return await self.shell.read_image(path,max_bytes,min(seconds,self._active()))
    async def stop_writers(self,seconds):
        self._active()
        if self.shell is not None:self.shell.stopped()
        if self.lock.locked():raise ContractError('D54 submit cannot race an original facade tool')
        async with self.lock:
            async with asyncio.timeout(min(seconds,self._active())):await self.client.pause_tools()
            self.state='paused';self._stopped_snapshot=None;return True
    async def collect_submission(self,destination,protection,seconds):
        self._active('paused')
        if protection!=self.factory.controls.transfer or self._stopped_snapshot is not None:
            raise ContractError('D54 stopped submission copy uses its exact original transfer protection once')
        async with asyncio.timeout(min(seconds,self._active('paused'))):snapshot=await self.client.collect_submission(destination)
        from .lifecycle import inventory
        files=inventory(destination,max_bytes=5*1024**3,max_entries=None,protection=protection)
        if files!={name:row['sha256'] for name,row in snapshot['inventory']['files'].items()}:
            raise ContractError('D54 controller accepted-copy bytes differ from current stopped support submission')
        self._active('paused');self._stopped_snapshot=canonical_bytes(files)
    async def resume_writers(self,seconds):
        self._active('paused')
        async with asyncio.timeout(min(seconds,self._active('paused'))):result=await self.client.resume_tools()
        if result is not True:raise ContractError('D54 original rejected submission did not restore its facade')
        self._stopped_snapshot=None;self.state='active';return True
    def bind_accepted(self,accepted):
        self._active('paused');f=self.factory;receipt=accepted.verify()
        if (f._accepted_receipt_sha is not None or self._stopped_snapshot is None
                or canonical_bytes({row['path']:row['sha256'] for row in receipt['files']})!=self._stopped_snapshot
                or receipt['task_id']!='D5.4' or receipt['binding_sha256']!=f.binding.sha256
                or receipt['profile_sha256']!=f.profile.sha256 or self.client.paused_snapshot is None):
            raise ContractError('D54 acceptance is not this exact current stopped original submission')
        from .d43_native_owner import process_start
        self._active('paused')
        write(f.directory/'accepted-development.json',dict(schema='harbor-d54-current-development-acceptance-v1',
            recipe_sha256=f.recipe.sha256,accepted_receipt_sha256=accepted.receipt_sha256,snapshot_files_sha256=digest(receipt['files']),
            paused_snapshot_sha256=digest(json.loads(self.client.paused_snapshot)),facade_claim_sha256=digest(json.loads(self.client.claim)),
            pod_uid=self.pod_uid,worker_pid=os.getpid(),worker_start=process_start(os.getpid())))
        self._accepted=accepted;f._accepted_receipt_sha=accepted.receipt_sha256
    async def _stop_processes(self,end):
        if self.lease is None or self.lease.session is None:return dict(process_stop_confirmed=False,reason='activity_never_started')
        from . import d54_development_worker as learner,d54_development_scoring_control as scoring
        self.sandbox.bind_control(end);tasks=[]
        driver=self.lease.current
        if driver is not None and driver.pair is not None:
            for role in driver.launches:
                nonce=driver.pair.data['prepares'][role]['request']['request_id']
                tasks.append(self.sandbox.control_role(role)._exec(['/usr/bin/python3','-c',learner.control_program(),'stop',role,nonce],
                    data=canonical_bytes({'reason':'controller_cancel'}),timeout=end.remaining(now=time.monotonic())))
        if self.scorer is not None and self.scorer.launched is not None and not self.scorer.closed:
            tasks.append(self.sandbox.control_role('support')._exec(['/usr/bin/python3','-c',self.scorer._control,'cancel',
                self.scorer.request['request_nonce']],data=canonical_bytes({'request_sha256':digest(self.scorer.request)}),
                timeout=end.remaining(now=time.monotonic())))
        if self.client is not None and self.client._owned is not None:
            tasks.append(self.client.close_process(end))
        results=await asyncio.gather(*tasks,return_exceptions=True)
        return dict(stop_requests=len(tasks),request_errors=[type(r).__name__ for r in results if isinstance(r,BaseException)],
            facade=None if self.client is None or self.client.stopped is None else json.loads(self.client.stopped),
            resource_release_confirmed=False)
    async def close(self):
        if self.cleanup is not None:return json.loads(self.cleanup)
        self.state='closing';f=self.factory;end=Deadline(time.monotonic()+f.controls.cleanup_seconds);stop=None;error=None
        try:
            async with asyncio.timeout(max(.001,end.remaining(now=time.monotonic()))):
                try:stop=await self._stop_processes(end)
                except Exception as exc:error=type(exc).__name__
                if self.sandbox is not None:await self.sandbox.close()
                proof=None
                if self.pod_uid is not None:proof=await f.owner().release(self.pod_uid,accepted_sha=f._accepted_receipt_sha)
                if end.remaining(now=time.monotonic())<=0:raise TimeoutError('D54 final development release exceeded original cleanup')
        except BaseException:
            self.state='unknown'
            raise
        if self.lease is not None:self.lease.close_tools()
        self.state='closed';value=dict(cleanup_confirmed=True,backend=f.backend_id,task_id='D5.4',recipe_sha256=f.recipe.sha256,
            independent_owner=proof,process_stop=stop,process_stop_request_error=error,
            final_process_release_basis='independent_exact_pod_and_workload_absence' if proof is not None else 'no_owned_allocation')
        if self.shell is not None:
            value['public_shell']=dict(commands=self.shell.sequence,
                process_stop_confirmed=not self.shell.failed and not self.shell.running,
                transport_failure=self.shell.failed,final_release_basis=value['final_process_release_basis'])
        self.cleanup=canonical_bytes(value);f._release=self.cleanup;return value
