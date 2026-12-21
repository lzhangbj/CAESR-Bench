"""Exact D5.5 current-lease development and same-ledger single-slot group continuation."""
from .d5_time_policy import EXECUTION_SECONDS
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
from dataclasses import asdict, dataclass
import math
import os
from pathlib import Path
import shutil
import time
from types import SimpleNamespace

from .artifact_admission import ArtifactAdmission
from .artifact_backend import RuntimeBundle,C2_KIND,_plain,_sha,execution_profile,controller_code_identity
from .owner_messages import write as _write
from .development_backend import D21DevelopmentBackend
from .d52_native import verify_bound_runtime
from .d55_native_transport import D55NativeTransport
from .d52_native import MANIFEST
from .d52_native_metric import verify_controller_numerics
from .d52_native_job import pinned_json
from .d55_native_owner import CASE_CHAIN_SLOTS,units,process_start
from .c2_public import PreparedC2Public,verify_public
from .schema import ContractError,canonical_bytes,digest
from .scheduling import SchedulingScope,PodCreationBudget

VERSION='harbor-d55-development-v1'
def layout_for_cases(cases):
    return [['D5.5','development'],*[[case,stage] for case in cases for stage in ('compile','execution','judge')]]


def installed_adapter(root,manifest,public,binding,profile):
    from .d55_native_binding import installed_adapter as original
    return original(root,binding,profile,pinned_json(manifest),PreparedC2Public(Path(public['path']),public['sha256']))


def post_capacity_preflight(binding,root,controls,report_bytes):
    """Known original inputs and conservative retained capacity, before claims.

    Stage-input unions are conservative for per-case execution controls. Candidate
    and generated output sizes stay unknown and retain each original transport
    protection; this does not create a scientific output limit.
    """
    from .d55_native_backend import controller_capacity
    controller=controller_capacity(binding,root,controls,report_bytes)
    runtime={f.path for f in binding.runtime_files}
    identities={f.path:f for f in (*binding.public_files,*binding.private_files)}
    stages={}
    for stage in ('development','compile','execution','judge'):
        files={};directories=set()
        for name in binding.stage_inputs[stage]:
            if name in runtime:continue
            f=identities[name];info=(root/name).stat()
            files[name]=dict(bytes=info.st_size,sha256=f.sha256,executable_bits=info.st_mode&0o111)
            directories.update(str(p) for p in Path(name).parents if str(p)!='.')
        inventory=dict(schema='harbor-file-stream-v1',directories=sorted(directories),files=dict(sorted(files.items())))
        metadata=len(canonical_bytes(inventory));payload=sum(f['bytes'] for f in files.values());entries=len(files)+len(directories)
        if (payload>controls.transfer.max_bytes or entries>controls.transfer.max_entries
                or metadata>controls.transfer.max_metadata_bytes):
            raise ContractError('D5.5 fixed '+stage+' inputs exceed controller transfer protection')
        stages[stage]=dict(payload_bytes=payload,files=len(files),entries=entries,metadata_bytes=metadata,
            inventory_sha256=digest(inventory))
    return dict(controller=controller,known_stage_inputs=stages,candidate_and_generated_sizes='unknown; original operation limits retained')


@dataclass(frozen=True)
class D55DevelopmentRecipe:
    _json: str
    @property
    def data(self):
        import json
        return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    @property
    def post_layout(self):return [list(row) for row in self.data['maximal_case_stages'][1:]]
    @property
    def post_template_id(self):return 'native-d55-development-template-v1:'+self.sha256


class D55DevelopmentFactory:
    recording=False
    def __init__(self,*,binding,profile,package_root,controls,runtime,directory,launch_check,
                 scheduling,creation_ledger,authorization,development_dependencies,scoring_dependencies,manifest,public,report_bytes,summary_seconds=120):
        from .d5_time_policy import profiles as current_profiles
        if (binding.task_id!='D5.5' or profile.sha256!=current_profiles()['D5.5'].sha256
                or type(runtime) is not RuntimeBundle or runtime.kind!=C2_KIND or runtime.manifest.sha256!=MANIFEST
                or type(scheduling) is not SchedulingScope or scheduling.data['units']!=25
                or scheduling.data['max_attempts']!=1 or not callable(launch_check)):
            raise ContractError('Exact original development plus24-unit D5.5 recipe required')
        from .c2_development_dependencies import PinnedDevelopmentDependencies
        if type(development_dependencies) is not PinnedDevelopmentDependencies:
            raise ContractError('Exact offline D5.5 development dependencies required')
        from .scoring_dependencies import PinnedScoringDependencies
        if type(scoring_dependencies) is not PinnedScoringDependencies:
            raise ContractError('Exact original D5.5 scorer dependency bundle required')
        if type(report_bytes) is not int or not 0<report_bytes<=16*1024**2:
            raise ContractError('Exact D5.5 retained report protection required')
        self.report_bytes=report_bytes
        self.scoring_dependencies=scoring_dependencies
        self.development_dependencies=development_dependencies
        self.binding,self.profile,self.controls=binding,profile,controls
        self.package_root,self.directory=_plain(package_root),_plain(directory)
        self.runtime=self.post_runtime=runtime;self.scheduling=scheduling;self.creation_ledger=_plain(creation_ledger)
        self.launch_check=launch_check;self.authorization=dict(authorization);self.summary_seconds=summary_seconds
        self.case_ids=tuple(binding.case_ids)
        self.manifest_descriptor=dict(manifest);self.public_descriptor=dict(public)
        if set(self.public_descriptor)!={'path','sha256'}:raise ContractError('Exact D5.5 prepared public descriptor required')
        self.registered=installed_adapter(self.package_root,self.manifest_descriptor,self.public_descriptor,binding,profile)
        self.adapter=self.registered.task
        self.public_prefix=self.adapter.manifest['tasks']['D5.5']['public_root']
        a=self.authorization
        from .allocation_policy import authorization_window_seconds
        window_limit=authorization_window_seconds(controls,allocation_units=25,activity_seconds=25200,
            transfer_units=37,summary_seconds=summary_seconds,extra_seconds=0)
        if (set(a)!={'not_before','expires_at','authorization_ref'} or not isinstance(a['authorization_ref'],str)
                or not a['authorization_ref'] or any(type(a[k]) not in (int,float) or not math.isfinite(a[k]) for k in ('not_before','expires_at'))
                or not 0<a['expires_at']-a['not_before']<=window_limit or type(summary_seconds) is not int or summary_seconds<=0):
            raise ContractError('One fixed D5.5 finite development/continuation window required')
        if self.directory.name!='development-backend' or self.creation_ledger!=self.directory.parent/'pod-creation-ledger.json':
            raise ContractError('Exact D5.5 run-owned development directory and ledger required')
        self.stage=next(s for s in profile.stages if s.stage_id=='development')
        public=binding.stage_files('development')
        if (self.stage.data['active_seconds']!=3600 or public['private'] or public['metadata']
                or set(public['public'])!=set(binding.public_files) or len(self.case_ids)!=12):
            raise ContractError('D5.5 development exposes only its full public package under the original clock')
        self.execution_profile=execution_profile(self.stage.data,c1=False)
        verify_controller_numerics(runtime)
        verify_bound_runtime(binding,self.package_root,runtime)
        # The fixed post plan must fit before a development lease or acceptance
        # exists. Retain the prior conservative post capacity formula; execution is serial.
        self.capacity=post_capacity_preflight(binding,self.package_root,controls,report_bytes)
        self.recipe=D55DevelopmentRecipe(canonical_bytes(dict(schema=VERSION,task_id='D5.5',binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,case_ids=list(self.case_ids),development_seconds=3600,
            maximal_case_stages=layout_for_cases(self.case_ids),scheduling=scheduling.data,creation_ledger=str(self.creation_ledger),
            authorization=a,runtime=runtime.identity,development_dependencies=development_dependencies.identity,scoring_dependencies=scoring_dependencies.identity,public_files=[asdict(f) for f in binding.public_files],
            source_inputs=dict(manifest=self.manifest_descriptor,public=self.public_descriptor),
            post_controller_capacity=self.capacity,original_group=dict(shared_seconds=EXECUTION_SECONDS,compile_cap_seconds=EXECUTION_SECONDS,compiler_subprocess_seconds=600,execution_seconds=EXECUTION_SECONDS,judge_seconds=600,case_chain_slots=CASE_CHAIN_SLOTS),report_bytes=report_bytes)).decode())
        self.code_sha=digest(controller_code_identity());self._identity=self.identity()
        self.backend_id='native-d55-development-v1:'+digest(self._identity)
        self.created=False;self.backend=None;self.creation_budget=None;self._release=None;self._continuation=None
        self._post_job=None;self._accepted_receipt_sha=None;self._post_registration=None
        self.verify()

    @property
    def layout(self):return [list(row) for row in layout_for_cases(self.case_ids)]
    @property
    def post_template_id(self):return self.recipe.post_template_id
    def identity(self):
        return dict(schema='harbor-d55-development-factory-v1',recipe=self.recipe.data,directory=str(self.directory),
            controls=self.controls.to_dict(),summary_seconds=self.summary_seconds,controller_code_sha256=self.code_sha,
            production_transport=True,recording_transport=False,qualification_passed=False)
    def verify(self):
        self.binding.verify(self.package_root,self.profile);self.runtime.verify(full=False)
        from .d52_native_projection import RUNTIME
        if _plain(self.runtime.root)!=self.package_root/RUNTIME:
            raise ContractError('D5.5 development requires its exact bound original runtime tree')
        if self.identity()!=self._identity or digest(controller_code_identity())!=self.code_sha:
            raise ContractError('D5.5 development identity/installed controller changed')
        r=self.recipe.data
        if r['post_controller_capacity']!=post_capacity_preflight(self.binding,self.package_root,self.controls,self.report_bytes):
            raise ContractError('D5.5 post controller capacity changed')
        if (r['binding_sha256']!=self.binding.sha256 or r['profile_sha256']!=self.profile.sha256
                or r['runtime']!=self.runtime.identity or r['scheduling']!=self.scheduling.data
                or r['creation_ledger']!=str(self.creation_ledger) or r['authorization']!=self.authorization
                or r['development_dependencies']!=self.development_dependencies.identity
                or r['scoring_dependencies']!=self.scoring_dependencies.identity or r['report_bytes']!=self.report_bytes):
            raise ContractError('D5.5 original development recipe changed')
        verify_controller_numerics(self.runtime)
        self.adapter._row(self.binding)
        if self.recipe.data['source_inputs']!=dict(manifest=self.manifest_descriptor,public=self.public_descriptor):
            raise ContractError('D5.5 original source descriptors changed')
        pinned_json(self.manifest_descriptor)
        verify_public(PreparedC2Public(Path(self.public_descriptor['path']),self.public_descriptor['sha256']),self.profile)
    def verify_job(self,job):
        self.verify()
        if (job.backend_factory is not self or job.binding!=self.binding or job.profile.sha256!=self.profile.sha256
                or _plain(job.package_root)!=self.package_root or job.controls!=self.controls
                or job.backend_id!=self.backend_id or tuple(job.case_ids)!=self.case_ids
                or job.authorization!=self.authorization or job.launch_gate is not self.launch_check
                or job.validator!=self.validate_submission or job.post_submit_factory!=self.build_post_job
                or job.post_backend_id!=self.post_template_id or job.max_bytes!=5*1024**3 or job.max_entries is not None):
            raise ContractError('DevelopmentJob escaped its exact D5.5 batch recipe')
        return True
    def validate_submission(self,path):
        self.verify();return self.registered.validate_submission(self.binding,path)
    def budget(self):
        self.verify()
        if self.creation_budget is None:self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger)
        return self.creation_budget
    def __call__(self):
        self.verify()
        if self.created:raise ContractError('D5.5 development cannot restart or retry')
        self.created=True;self.backend=D55DevelopmentBackend(self);return self.backend
    def _released(self,accepted,released):
        self.verify();receipt=accepted.verify();released.verify(self.binding,accepted)
        if (type(self.backend) is not D55DevelopmentBackend or self.backend.state!='closed' or self._release is None
                or canonical_bytes(released.cleanup)!=self._release or self._accepted_receipt_sha!=accepted.receipt_sha256
                or receipt['binding_sha256']!=self.binding.sha256 or receipt['profile_sha256']!=self.profile.sha256):
            raise ContractError('D5.5 continuation needs the current accepted snapshot and independent development release')
        from .d55_development_owner import validate_development_release
        validate_development_release(released.cleanup['independent_owner'],self.backend.owner.scope_sha256,
            accepted.receipt_sha256,self.backend.pod_uid)
    def _derive(self,accepted,released):
        self._released(accepted,released)
        if self._continuation is None:self._continuation=D55DevelopmentContinuation(self,accepted,released)
        else:self._continuation.verify(accepted,released)
        return self._continuation
    def expected_post_identity(self,accepted,released):return self._derive(accepted,released).expected_identity()
    def post_registration(self,continuation):
        from .artifact import ArtifactRegistration
        from .d55_native_backend import D55Factory,D55NativeGroupFactory
        if type(continuation) is not D55DevelopmentContinuation or continuation.owner is not self:
            raise ContractError('Exact D5.5 development continuation required')
        continuation.verify()
        if self._post_registration is None:
            adapter=self.registered.resource_group_adapter(self.binding,continuation.accepted,continuation.released)
            invocations=adapter.post_submit_stages(self.binding,continuation.accepted.verify())
            branches=adapter.candidate_failure_invocations()
            factory=D55Factory(runtime=self.runtime,binding=self.binding,profile=self.profile,
                package_root=self.package_root,accepted=continuation.accepted,development=continuation.released,
                invocations=invocations,branches=branches,controls=self.controls,scheduling=self.scheduling,
                supervision_root=self.directory.parent,launch_check=self.launch_check,
                scoring_dependencies=self.scoring_dependencies,report_bytes=self.report_bytes,continuation=continuation)
            self._post_registration=ArtifactRegistration(self.binding,self.profile,adapter,factory.backend_id,factory,
                'cluster_diagnostic',{'judge':('report.json',)},self.launch_check,
                resource_group_factory=D55NativeGroupFactory(factory),candidate_failure_invocations=branches)
        return self._post_registration
    def build_post_job(self,accepted,released):
        from .artifact import ArtifactRegistry
        from .harbor_integration import ArtifactJob
        continuation=self._derive(accepted,released)
        if self._post_job is not None:raise ContractError('D5.5 development produces one original group continuation')
        expected=continuation.expected_identity();registration=self.post_registration(continuation)
        admission=ArtifactAdmission.create(binding=self.binding,profile=self.profile,controls=self.controls,
            backend_id=expected['backend_id'],scope='cluster_diagnostic',authorization_ref=self.authorization['authorization_ref'],
            not_before=self.authorization['not_before'],expires_at=self.authorization['expires_at'],
            case_ids=self.case_ids,case_chain_slots=CASE_CHAIN_SLOTS,acknowledged_blockers=self.profile.blockers(),
            invocation_sha256=expected['invocation_sha256'],retained_output_bytes=self.report_bytes)
        registration.backend_factory.bind_admission(admission)
        registry=ArtifactRegistry();registry.register(registration)
        self._post_job=ArtifactJob(registry,self.binding,self.package_root,accepted,released,self.controls,admission,CASE_CHAIN_SLOTS,self.launch_check)
        self._post_job.identity();return self._post_job



class D55DevelopmentTransport(D55NativeTransport):
    def __init__(self,*args,development_dependencies,**kwargs):
        super().__init__(*args,**kwargs);self.development_dependencies=development_dependencies
    async def allocate(self):
        from .artifact_backend import _guarded_sandbox
        from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
        if self._allocation_check is None:raise ContractError('D5.5 development needs the shared allocation guard')
        await self._allocation_check();r=self.request;p=self.profile
        development=self.development_dependencies;scoring=self.scoring_dependencies
        development.verify();scoring.verify()
        class OfflineSandbox(C2ClusterSandbox):
            def prepare_media_bundle(self,directory):return development.prepare_media_bundle(directory)
            def prepare_pillow_wheel(self):return development.prepare_pillow_wheel()
            def scoring_dependency_sources(self):return scoring.scoring_dependency_sources()
        self.sandbox=_guarded_sandbox(OfflineSandbox,self._allocation_check,scheduling=self.scheduling,
            creation_budget=self.creation_budget)(r.directory/'backend',role='development',
            resources=dict(cpu=p.cpu_cores,ram_gib=p.memory_mib//1024,gpu=p.gpu_count,
                storage_gib=p.workspace_mib//1024,seconds=p.command_wall_seconds,flexible_resources=True),
            phase_seconds=p.command_wall_seconds,queue_seconds=r.controls.queue_seconds)
        self.sandbox.controller_cache_root=r.directory/'cache'
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
            cleanup_seconds=r.controls.cleanup_seconds,transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))
    async def setup(self,projection):
        public=Path(projection)/'public'
        if not public.is_dir() or set(p.name for p in Path(projection).iterdir())!={'public'}:
            raise ContractError('D5.5 development projection must contain only public inputs')
        self.development_dependencies.verify();self.scoring_dependencies.verify()
        result=await self.sandbox.prepare_cluster(self.runtime.root,public,
            setup_seconds=self.request.controls.setup_seconds,training_pool=True)
        self.development_dependencies.verify();self.scoring_dependencies.verify();return result


class D55DevelopmentBackend(D21DevelopmentBackend):
    async def authorize(self):
        from types import MethodType
        # Fast negative only: standalone/non-Harbor callers retain the original
        # path without importing the optional Harbor application dependency.
        if (type(self.guard) is MethodType
                and type(self.guard.__self__).__module__ == 'caesrbench.harbor.harbor_development'):
            from .harbor_development import _same_d55_development_check
            if _same_d55_development_check(self):
                # The exact gate runs the same live bound guard now. No result
                # survives this synchronous call or any await boundary.
                if self.factory.launch_check() is False:
                    raise ContractError('Development allocation denied')
                return
        return await super().authorize()

    async def allocate(self):
        if self.state!='new':raise ContractError('D5.5 development allocation is single-use')
        self.state='allocating';f=self.factory;f.verify()
        await asyncio.to_thread(f.runtime.verify);await self.authorize()
        f.directory.mkdir(parents=True,exist_ok=False)
        from .d55_development_owner import DevelopmentOwnerClient
        self.owner=DevelopmentOwnerClient(f.directory.parent);self.owner.check()
        request=SimpleNamespace(binding=f.binding,profile=f.profile,controls=f.controls,directory=f.directory,
            invocation=SimpleNamespace(stage_id='development'))
        self.transport=D55DevelopmentTransport(request,f.runtime,f.execution_profile,scheduling=f.scheduling,
            creation_budget=f.budget(),development_dependencies=f.development_dependencies,scoring_dependencies=f.scoring_dependencies)
        self.transport.set_allocation_check(self.authorize)
        allocation=await self.transport.allocate();self.pod_uid=allocation.get('pod_uid')
        if not self.pod_uid:raise ContractError('D5.5 development allocation has no owned UID')
        return allocation
    async def setup(self):
        if self.state!='allocating':raise ContractError('D5.5 development setup needs its one allocation')
        f=self.factory;f.verify();root=f.directory/'projection';public=root/'public';public.mkdir(parents=True)
        for item in f.binding.public_files:
            if not item.path.startswith(f.public_prefix+'/'):raise ContractError('D5.5 public namespace changed')
            item.verify(f.package_root);target=public/item.path.removeprefix(f.public_prefix+'/')
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(f.package_root/item.path,target)
            target.chmod(0o444|((f.package_root/item.path).stat().st_mode&0o111))
            if _sha(target)!=item.sha256:raise ContractError('D5.5 public projection changed')
        result=await self.transport.setup(root);f.verify();self.state='active';return result
    def bind_development_clock(self,session):
        from .development import DevelopmentSession
        if type(session) is not DevelopmentSession or getattr(self,'_clock',None) is not None:
            raise ContractError('D5.5 binds the one already-issued DevelopmentSession clock')
        self._ready('active')
        if session.binding!=self.factory.binding or session.profile.sha256!=self.factory.profile.sha256:
            raise ContractError('Foreign development clock')
        if session.start_receipt.get('development_seconds')!=3600:raise ContractError('D5.5 original development allowance changed')
        self._clock=session.deadline
        self.owner.budget(session.deadline.end-3600,session.deadline.end)
    async def collect_submission(self,destination,protection,seconds):
        self._stopped_snapshot=None
        await super().collect_submission(destination,protection,seconds)
        from .lifecycle import inventory
        files=await asyncio.to_thread(inventory,destination,max_bytes=None,max_entries=None,protection=protection)
        self._ready('paused');self._stopped_snapshot=canonical_bytes(files)
    async def resume_writers(self,seconds):
        result=await super().resume_writers(seconds);self._stopped_snapshot=None;return result
    def bind_accepted(self,accepted):
        self._ready('paused');f=self.factory;receipt=accepted.verify()
        files=canonical_bytes({row['path']:row['sha256'] for row in receipt['files']})
        if (f.backend is not self or f._accepted_receipt_sha is not None or getattr(self,'_stopped_snapshot',None)!=files
                or receipt['binding_sha256']!=f.binding.sha256 or receipt['profile_sha256']!=f.profile.sha256
                or receipt['task_id']!='D5.5' or getattr(self,'_clock',None) is None):
            raise ContractError('D5.5 acceptance must match this stopped snapshot exactly once')
        if self._clock.remaining(now=time.monotonic())<=0:raise TimeoutError('Original D5.5 submission deadline exhausted')
        _write(f.directory/'accepted-development.json',dict(accepted_receipt_sha256=accepted.receipt_sha256,
            snapshot_inventory_sha256=digest(receipt['files']),recipe_sha256=f.recipe.sha256,pod_uid=self.pod_uid,
            worker_pid=os.getpid(),worker_start=process_start(os.getpid())))
        f._accepted_receipt_sha=accepted.receipt_sha256
    async def close(self):
        if self.state=='closed' and self.factory._release is not None:
            import json
            return json.loads(self.factory._release)
        self.state='closing';clean=True if self.transport is None else await self.transport.close()
        proof=None
        if getattr(self,'pod_uid',None):
            proof=await self.owner.release(self.pod_uid,accepted_sha=self.factory._accepted_receipt_sha,backend_closed=clean is True)
            clean=proof['cleanup_confirmed'] is True
        self.state='closed' if clean is True else 'unknown'
        value=dict(cleanup_confirmed=clean is True,backend=self.factory.backend_id,task_id='D5.5',
            recipe_sha256=self.factory.recipe.sha256,independent_owner=proof)
        if clean is True:self.factory._release=canonical_bytes(value)
        return value


class D55DevelopmentContinuation:
    def __init__(self,owner,accepted,released):
        if type(owner) is not D55DevelopmentFactory:raise ContractError('Exact D5.5 development owner required')
        owner._released(accepted,released)
        self.owner,self.accepted,self.released=owner,accepted,released
        self.accepted_sha=accepted.receipt_sha256;self.release_sha=digest(asdict(released))
    def identity(self):
        f=self.owner
        return dict(schema='harbor-d55-development-continuation-v1',recipe_sha256=f.recipe.sha256,
            accepted_receipt_sha256=self.accepted_sha,released_development_sha256=self.release_sha,
            authorization=f.authorization,scheduling=f.scheduling.data,creation_ledger=str(f.creation_ledger),
            maximal_case_stages=f.layout,
            development_seconds=3600,development_deadline_reset=False)
    def verify(self,accepted=None,released=None):
        accepted=self.accepted if accepted is None else accepted;released=self.released if released is None else released
        self.owner._released(accepted,released)
        if accepted.receipt_sha256!=self.accepted_sha or digest(asdict(released))!=self.release_sha:
            raise ContractError('D5.5 accepted identity or independent release changed')
    def verify_for(self,*,binding,profile,accepted,released,runtime,scheduling,supervision_root):
        self.verify(accepted,released);f=self.owner
        if (binding!=f.binding or profile.sha256!=f.profile.sha256 or runtime.identity!=f.runtime.identity
                or scheduling is not f.scheduling or _plain(supervision_root)!=f.directory.parent):
            raise ContractError('D5.5 continuation changed original runtime, scope or controller root')
    def _verify_post_budget(self,*,creation_budget,**binding):
        # One synchronous composition, never a reusable verification token. This
        # retains current accepted bytes, release bytes and independent owner
        # proof through verify_for -> verify -> owner._released -> owner.verify.
        if type(self) is not D55DevelopmentContinuation or type(self.owner) is not D55DevelopmentFactory:
            raise ContractError('Exact D5.5 continuation and development owner required')
        self.verify_for(**binding)
        owner=self.owner
        if (type(creation_budget) is not PodCreationBudget or creation_budget is not owner.creation_budget
                or creation_budget.scope is not owner.scheduling
                or _plain(creation_budget.path)!=owner.creation_ledger):
            raise ContractError('D5.5 continuation ledger object, scope or path changed')
        # claim() still reads and compares the durable ledger immediately before
        # each actual POST. No claim or authorization result is cached here.
    def budget(self):self.verify();return self.owner.budget()
    def expected_identity(self):
        from .artifact import invocation_plan
        self.verify();registration=self.owner.post_registration(self)
        return dict(backend_id=registration.backend_id,invocation_sha256=digest(invocation_plan(registration,self.accepted)),
            continuation=self.identity())
    async def authorize_post(self,job,root):
        self.verify()
        if _plain(root)!=self.owner.directory.parent or job is not self.owner._post_job:
            raise ContractError('D5.5 post groups escaped original development supervision')
        await self.owner.backend.owner.open_post(job)
