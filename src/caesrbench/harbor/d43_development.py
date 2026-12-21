"""Genuine D4.3 development acceptance and the same-ledger native batch continuation."""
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
from .artifact_groups import _write
from .development_backend import D21DevelopmentBackend
from .d43_native import D43NativeTransport,backend_identity
from .d43_native_dependencies import MANIFEST,verify_controller_numerics
from .d43_native_job import D43NativeJob,installed_adapter
from .d43_native_queue import D43QueueAllowance
from .d43_native_owner import process_start
from .owner_messages import write as _owner_write
from .schema import ContractError,canonical_bytes,digest
from .scheduling import SchedulingScope,PodCreationBudget

VERSION='harbor-d43-development-v1'
LAYOUT=[['D4.3','development'],['batch','execution'],['batch','judge']]


@dataclass(frozen=True)
class D43DevelopmentRecipe:
    _json: str
    @property
    def data(self):
        import json
        return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    @property
    def post_layout(self):return [list(row) for row in LAYOUT[1:]]
    @property
    def post_template_id(self):return 'native-d43-development-template-v1:'+self.sha256


class D43DevelopmentFactory:
    recording=False
    def __init__(self,*,binding,profile,package_root,controls,runtime,directory,launch_check,
                 scheduling,creation_ledger,authorization,development_dependencies,scoring_dependencies,summary_seconds=120):
        from .registry import load_profiles
        if (binding.task_id!='D4.3' or profile.sha256!=load_profiles(revision='round2')['D4.3'].sha256
                or type(runtime) is not RuntimeBundle or runtime.kind!=C2_KIND or runtime.manifest.sha256!=MANIFEST
                or type(scheduling) is not SchedulingScope or scheduling.data['units']!=3
                or scheduling.data['max_attempts']!=1 or not callable(launch_check)):
            raise ContractError('Exact original three-role D4.3 development recipe required')
        from .c2_development_dependencies import PinnedDevelopmentDependencies
        if type(development_dependencies) is not PinnedDevelopmentDependencies:
            raise ContractError('Exact offline D4.3 development dependencies required')
        from .scoring_dependencies import PinnedScoringDependencies
        if type(scoring_dependencies) is not PinnedScoringDependencies:
            raise ContractError('Exact original D4.3 scorer dependency bundle required')
        self.scoring_dependencies=scoring_dependencies
        self.development_dependencies=development_dependencies
        self.binding,self.profile,self.controls=binding,profile,controls
        self.package_root,self.directory=_plain(package_root),_plain(directory)
        self.runtime=self.post_runtime=runtime;self.scheduling=scheduling;self.creation_ledger=_plain(creation_ledger)
        self.launch_check=launch_check;self.authorization=dict(authorization);self.summary_seconds=summary_seconds
        self.case_ids=tuple(binding.case_ids);self.public_prefix='public'
        a=self.authorization
        from .allocation_policy import authorization_window_seconds
        window_limit=authorization_window_seconds(controls,allocation_units=3,activity_seconds=6180,
            transfer_units=14,summary_seconds=summary_seconds,extra_seconds=0)
        if (set(a)!={'not_before','expires_at','authorization_ref'} or not isinstance(a['authorization_ref'],str)
                or not a['authorization_ref'] or any(type(a[k]) not in (int,float) or not math.isfinite(a[k]) for k in ('not_before','expires_at'))
                or not 0<a['expires_at']-a['not_before']<=window_limit or type(summary_seconds) is not int or summary_seconds<=0):
            raise ContractError('One fixed D4.3 finite development/continuation window required')
        if self.directory.name!='development-backend' or self.creation_ledger!=self.directory.parent/'pod-creation-ledger.json':
            raise ContractError('Exact D4.3 run-owned development directory and ledger required')
        self.stage=next(s for s in profile.stages if s.stage_id=='development')
        public=binding.stage_files('development')
        if (self.stage.data['active_seconds']!=3600 or public['private'] or public['metadata']
                or set(public['public'])!=set(binding.public_files) or len(self.case_ids)!=12):
            raise ContractError('D4.3 development exposes only its full public package under the original clock')
        self.execution_profile=execution_profile(self.stage.data,c1=False)
        verify_controller_numerics(runtime)
        self.adapter=installed_adapter(self.package_root)
        if self.adapter.plan.binding!=binding:raise ContractError('D4.3 original adapter differs from development binding')
        self.recipe=D43DevelopmentRecipe(canonical_bytes(dict(schema=VERSION,task_id='D4.3',binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,case_ids=list(self.case_ids),development_seconds=3600,
            maximal_case_stages=LAYOUT,scheduling=scheduling.data,creation_ledger=str(self.creation_ledger),
            authorization=a,runtime=runtime.identity,development_dependencies=development_dependencies.identity,scoring_dependencies=scoring_dependencies.identity,public_files=[asdict(f) for f in binding.public_files],
            original_batch=dict(case_seconds=180,execution_seconds=2280,judge_seconds=300,judge_pod_seconds=600))).decode())
        self.code_sha=digest(controller_code_identity());self._identity=self.identity()
        self.backend_id='native-d43-development-v1:'+digest(self._identity)
        self.created=False;self.backend=None;self.creation_budget=None;self._release=None;self._continuation=None
        self._post_job=None;self._accepted_receipt_sha=None;self.queue_allowance=D43QueueAllowance(controls.queue_seconds)
        self.verify()

    @property
    def layout(self):return [list(row) for row in LAYOUT]
    @property
    def post_template_id(self):return self.recipe.post_template_id
    def identity(self):
        return dict(schema='harbor-d43-development-factory-v1',recipe=self.recipe.data,directory=str(self.directory),
            controls=self.controls.to_dict(),summary_seconds=self.summary_seconds,controller_code_sha256=self.code_sha,
            production_transport=True,recording_transport=False,qualification_passed=False)
    def verify(self):
        self.binding.verify(self.package_root,self.profile);self.runtime.verify(full=False)
        if self.identity()!=self._identity or digest(controller_code_identity())!=self.code_sha:
            raise ContractError('D4.3 development identity/installed controller changed')
        r=self.recipe.data
        if (r['binding_sha256']!=self.binding.sha256 or r['profile_sha256']!=self.profile.sha256
                or r['runtime']!=self.runtime.identity or r['scheduling']!=self.scheduling.data
                or r['creation_ledger']!=str(self.creation_ledger) or r['authorization']!=self.authorization
                or r['development_dependencies']!=self.development_dependencies.identity
                or r['scoring_dependencies']!=self.scoring_dependencies.identity):
            raise ContractError('D4.3 original development recipe changed')
        verify_controller_numerics(self.runtime)
        if self.adapter.plan.binding!=self.binding:raise ContractError('D4.3 adapter identity changed')
    def verify_job(self,job):
        self.verify()
        if (job.backend_factory is not self or job.binding!=self.binding or job.profile.sha256!=self.profile.sha256
                or _plain(job.package_root)!=self.package_root or job.controls!=self.controls
                or job.backend_id!=self.backend_id or tuple(job.case_ids)!=self.case_ids
                or job.authorization!=self.authorization or job.launch_gate is not self.launch_check
                or job.validator!=self.validate_submission or job.post_submit_factory!=self.build_post_job
                or job.post_backend_id!=self.post_template_id or job.max_bytes!=5*1024**3 or job.max_entries is not None):
            raise ContractError('DevelopmentJob escaped its exact D4.3 batch recipe')
        return True
    def validate_submission(self,path):
        self.verify();return self.adapter.plan.validate_submission(path)
    def budget(self):
        self.verify()
        if self.creation_budget is None:self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger)
        return self.creation_budget
    def __call__(self):
        self.verify()
        if self.created:raise ContractError('D4.3 development cannot restart or retry')
        self.created=True;self.backend=D43DevelopmentBackend(self);return self.backend
    def _released(self,accepted,released):
        self.verify();receipt=accepted.verify();released.verify(self.binding,accepted)
        if (type(self.backend) is not D43DevelopmentBackend or self.backend.state!='closed' or self._release is None
                or canonical_bytes(released.cleanup)!=self._release or self._accepted_receipt_sha!=accepted.receipt_sha256
                or receipt['binding_sha256']!=self.binding.sha256 or receipt['profile_sha256']!=self.profile.sha256):
            raise ContractError('D4.3 continuation needs the current accepted snapshot and independent development release')
        from .d43_development_owner import validate_development_release
        validate_development_release(released.cleanup['independent_owner'],self.backend.owner.scope_sha256,
            accepted.receipt_sha256,self.backend.pod_uid)
    def _derive(self,accepted,released):
        self._released(accepted,released)
        if self._continuation is None:self._continuation=D43DevelopmentContinuation(self,accepted,released)
        else:self._continuation.verify(accepted,released)
        return self._continuation
    def expected_post_identity(self,accepted,released):return self._derive(accepted,released).expected_identity()
    def build_post_job(self,accepted,released):
        continuation=self._derive(accepted,released)
        if self._post_job is not None:raise ContractError('D4.3 development produces one batch continuation')
        from .diagnostics import DiagnosticLimits
        expected=continuation.expected_identity()
        admission=ArtifactAdmission.create(binding=self.binding,profile=self.profile,controls=self.controls,
            backend_id=expected['backend_id'],scope='cluster_diagnostic',authorization_ref=self.authorization['authorization_ref'],
            not_before=self.authorization['not_before'],expires_at=self.authorization['expires_at'],
            case_ids=self.case_ids,case_chain_slots=1,acknowledged_blockers=self.profile.blockers(),
            invocation_sha256=expected['invocation_sha256'],retained_output_bytes=16*1024**2)
        c=self.controls
        limits=DiagnosticLimits(pod_create_seconds=c.pod_create_seconds,queue_seconds=c.queue_seconds,setup_seconds=c.setup_seconds,transfer_seconds=c.transfer_seconds,
            cleanup_seconds=c.cleanup_seconds,summary_seconds=self.summary_seconds,controller_cpu=c.controller_cpu,
            controller_memory_mib=c.controller_memory_mib,controller_storage_bytes=c.controller_storage_bytes,
            transfer_max_bytes=c.transfer.max_bytes,transfer_max_entries=c.transfer.max_entries,
            transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)
        self._post_job=D43NativeJob(self.adapter,accepted,released,self.runtime,limits,admission,self.scheduling,
            self.creation_ledger,dict(package_root=str(self.package_root)),continuation,scoring_dependencies=self.scoring_dependencies)
        self._post_job.identity();return self._post_job


class D43DevelopmentTransport(D43NativeTransport):
    def __init__(self,*args,development_dependencies,**kwargs):
        super().__init__(*args,**kwargs);self.development_dependencies=development_dependencies

    def sandbox_class(self):
        Base=super().sandbox_class()
        dependencies=self.development_dependencies;dependencies.verify()
        class PinnedDevelopmentSandbox(Base):
            def prepare_media_bundle(self,directory):return dependencies.prepare_media_bundle(directory)
            def prepare_pillow_wheel(self):return dependencies.prepare_pillow_wheel()
        return PinnedDevelopmentSandbox

    async def setup(self,projection):
        public=Path(projection)/'public'
        if not public.is_dir() or set(p.name for p in Path(projection).iterdir())!={'public'}:
            raise ContractError('D4.3 development projection must contain only public inputs')
        self.development_dependencies.verify()
        result=await self.sandbox.prepare_cluster(self.runtime.root,public,
            setup_seconds=self.request.controls.setup_seconds,training_pool=True)
        self.development_dependencies.verify();return result


class D43DevelopmentBackend(D21DevelopmentBackend):
    async def allocate(self):
        if self.state!='new':raise ContractError('D4.3 development allocation is single-use')
        self.state='allocating';f=self.factory;f.verify()
        await asyncio.to_thread(f.runtime.verify);await self.authorize()
        f.directory.mkdir(parents=True,exist_ok=False)
        from .d43_development_owner import DevelopmentOwnerClient
        self.owner=DevelopmentOwnerClient(f.directory.parent);self.owner.check()
        request=SimpleNamespace(binding=f.binding,profile=f.profile,controls=f.controls,directory=f.directory,
            invocation=SimpleNamespace(stage_id='development'))
        self.transport=D43DevelopmentTransport(request,f.runtime,f.execution_profile,scheduling=f.scheduling,
            creation_budget=f.budget(),queue_allowance=f.queue_allowance,development_dependencies=f.development_dependencies,scoring_dependencies=f.scoring_dependencies)
        self.transport.set_allocation_check(self.authorize)
        allocation=await self.transport.allocate();self.pod_uid=allocation.get('pod_uid')
        if not self.pod_uid:raise ContractError('D4.3 development allocation has no owned UID')
        return allocation
    async def setup(self):
        if self.state!='allocating':raise ContractError('D4.3 development setup needs its one allocation')
        f=self.factory;f.verify();root=f.directory/'projection';public=root/'public';public.mkdir(parents=True)
        for item in f.binding.public_files:
            if not item.path.startswith('public/'):raise ContractError('D4.3 public namespace changed')
            item.verify(f.package_root);target=public/item.path.removeprefix('public/')
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(f.package_root/item.path,target)
            target.chmod(0o444|((f.package_root/item.path).stat().st_mode&0o111))
            if _sha(target)!=item.sha256:raise ContractError('D4.3 public projection changed')
        result=await self.transport.setup(root);f.verify();self.state='active';return result
    def bind_development_clock(self,session):
        from .development import DevelopmentSession
        if type(session) is not DevelopmentSession or getattr(self,'_clock',None) is not None:
            raise ContractError('D4.3 binds the one already-issued DevelopmentSession clock')
        self._ready('active')
        if session.binding!=self.factory.binding or session.profile.sha256!=self.factory.profile.sha256:
            raise ContractError('Foreign development clock')
        if session.start_receipt.get('development_seconds')!=3600:raise ContractError('D4.3 original development allowance changed')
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
                or receipt['task_id']!='D4.3' or getattr(self,'_clock',None) is None):
            raise ContractError('D4.3 acceptance must match this stopped snapshot exactly once')
        if self._clock.remaining(now=time.monotonic())<=0:raise TimeoutError('Original D4.3 submission deadline exhausted')
        _owner_write(f.directory/'accepted-development.json',dict(accepted_receipt_sha256=accepted.receipt_sha256,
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
            proof=await self.owner.release(self.pod_uid,accepted_sha=self.factory._accepted_receipt_sha,backend_closed=clean is True,
                remaining_queue=self.factory.queue_allowance.remaining)
            clean=proof['cleanup_confirmed'] is True
        self.state='closed' if clean is True else 'unknown'
        value=dict(cleanup_confirmed=clean is True,backend=self.factory.backend_id,task_id='D4.3',
            recipe_sha256=self.factory.recipe.sha256,independent_owner=proof)
        if clean is True:self.factory._release=canonical_bytes(value)
        return value


class D43DevelopmentContinuation:
    def __init__(self,owner,accepted,released):
        if type(owner) is not D43DevelopmentFactory:raise ContractError('Exact D4.3 development owner required')
        owner._released(accepted,released)
        self.owner,self.accepted,self.released=owner,accepted,released
        self.accepted_sha=accepted.receipt_sha256;self.release_sha=digest(asdict(released))
        self.initial_queue_remaining=released.cleanup['independent_owner']['remaining_queue_seconds']
        if self.initial_queue_remaining!=owner.queue_allowance.remaining:
            raise ContractError('D4.3 queue continuation differs from the independent release')
    def identity(self):
        f=self.owner
        return dict(schema='harbor-d43-development-continuation-v1',recipe_sha256=f.recipe.sha256,
            accepted_receipt_sha256=self.accepted_sha,released_development_sha256=self.release_sha,
            authorization=f.authorization,scheduling=f.scheduling.data,creation_ledger=str(f.creation_ledger),
            initial_remaining_queue_seconds=self.initial_queue_remaining,maximal_case_stages=f.layout,
            development_seconds=3600,development_deadline_reset=False)
    def verify(self,accepted=None,released=None):
        accepted=self.accepted if accepted is None else accepted;released=self.released if released is None else released
        self.owner._released(accepted,released)
        if accepted.receipt_sha256!=self.accepted_sha or digest(asdict(released))!=self.release_sha:
            raise ContractError('D4.3 accepted identity or independent release changed')
        if not 0<=self.owner.queue_allowance.remaining<=self.initial_queue_remaining:
            raise ContractError('D4.3 continuation renewed its original queue allowance')
    def verify_for(self,*,binding,profile,accepted,released,runtime,scheduling,creation_budget):
        self.verify(accepted,released);f=self.owner
        if (binding!=f.binding or profile.sha256!=f.profile.sha256 or runtime.identity!=f.runtime.identity
                or scheduling!=f.scheduling or creation_budget is not f.creation_budget):
            raise ContractError('D4.3 continuation changed original runtime, scope or ledger')
    def budget(self):self.verify();return self.owner.budget()
    def expected_identity(self):
        self.verify();f=self.owner
        backend=backend_identity(f.binding,f.runtime,f.code_sha,scheduling=f.scheduling,
            continuation=self.identity(),creation_ledger=f.creation_ledger,scoring_dependencies=f.scoring_dependencies)
        plan=f.adapter.batch_plan(f.binding,self.accepted.verify())
        return dict(backend_id=backend,invocation_sha256=digest(plan.identity(f.binding,f.profile,self.accepted,backend)),
            continuation=self.identity())
    async def authorize_batch(self,job,root):
        self.verify()
        if _plain(root)!=self.owner.directory.parent or job.continuation is not self:
            raise ContractError('D4.3 post batch escaped original development supervision')
        await self.owner.backend.owner.open_batch(job)
