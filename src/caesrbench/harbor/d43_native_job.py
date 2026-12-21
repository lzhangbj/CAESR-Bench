"""Exact D4.3 native Harbor batch; genuine development uses a typed continuation."""
from dataclasses import dataclass, asdict
import inspect
import json
from pathlib import Path
import shutil

from .artifact_admission import ArtifactAdmission
from .artifact_backend import RuntimeBundle, C2_KIND, _plain, controller_code_identity
from .artifact_batch import run_artifact_batch
from .artifact_groups import _write
from .diagnostics import DiagnosticLimits
from .d43_native import D43NativeProvider, backend_identity
from .d43_native_dependencies import MANIFEST, verify_controller_numerics
from .d43_native_owner import OwnerClient, read
from .lifecycle import AcceptedArtifact
from .pipeline import ReleasedDevelopment
from .schema import ContractError, FileIdentity, canonical_bytes, digest
from .scheduling import SchedulingScope, PodCreationBudget
from .verification import installation_verification

PURPOSE='bounded-d43-native-job-diagnostic'
LIMITS=DiagnosticLimits(queue_seconds=300,setup_seconds=3900,transfer_seconds=600,cleanup_seconds=180,
    summary_seconds=120,controller_cpu=2,controller_memory_mib=4096,controller_storage_bytes=128*1024**3,
    transfer_max_bytes=8*1024**3,transfer_max_entries=250000,transfer_max_metadata_bytes=256*1024**2)
FIXED_RELEASE=dict(cleanup_confirmed=True,allocated=False,provenance='fixed_accepted_diagnostic',model_calls=0)


def pinned_json(descriptor):
    if type(descriptor) is not dict or set(descriptor)!={'path','sha256'}:
        raise ContractError('Exact D4.3 installed metadata pin required')
    path=_plain(descriptor['path'])
    if path.stat().st_size>64*1024**2:raise ContractError('D4.3 input metadata exceeds its bound')
    FileIdentity(path.name,descriptor['sha256']).verify(path.parent)
    return json.loads(path.read_bytes())


def installed_adapter(root):
    from .registry import load_profiles
    from .tasks.d4_artifact import D4ArtifactPlan
    from .tasks.d4_adapter import D4ArtifactAdapter
    profile=load_profiles(revision='round2')['D4.3']
    task=D4ArtifactPlan.installed(root,profile)
    if task.binding.task_id!='D4.3':raise ContractError('Exact original D4.3 installed adapter required')
    return D4ArtifactAdapter(task)


def stage_directories(directory):
    return {stage:_plain(directory)/'batch'/(stage+'_backend') for stage in ('execution','judge')}


def identity_document(job,provenance,backend):
    """Pure document builder shared by already-authenticated worker and parent."""
    numerics=verify_controller_numerics(job.runtime);installation=controller_code_identity()
    return dict(schema='harbor-d43-native-job-v1',scope=job.scope,allow_models=False,production_transport=True,
        primary_score_allowed=False,qualification_passed=False,binding_sha256=job.binding.sha256,
        profile_sha256=job.profile.sha256,accepted_receipt_sha256=job.accepted.receipt_sha256,
        development_sha256=digest(asdict(job.development)),development_provenance=provenance,
        admission_sha256=job.admission.sha256,invocation_sha256=job.admission.data['invocation_sha256'],
        backend_id=backend,selected_case_ids=list(job.binding.case_ids),case_chain_slots=1,
        runtime=job.runtime.identity,controller_numerics=numerics,scheduling=job.scheduling.data,
        scoring_dependencies=job.scoring_dependencies.identity,
        creation_ledger=str(_plain(job.creation_ledger)),controls=job.limits.to_dict(),
        controller_installation=dict(root=installation['root'],sha256=digest(installation)),inputs=job.input_identity,
        original_clocks=dict(execution_seconds=2280,case_seconds=180,judge_seconds=300,judge_pod_phase_seconds=600))


@dataclass(frozen=True)
class D43NativeJob:
    adapter: object
    accepted: AcceptedArtifact
    development: ReleasedDevelopment
    runtime: RuntimeBundle
    limits: DiagnosticLimits
    admission: ArtifactAdmission
    scheduling: SchedulingScope
    creation_ledger: Path
    input_identity: dict
    continuation: object=None
    scope: str='cluster_diagnostic'
    allow_models: bool=False
    scoring_dependencies: object=None

    @property
    def binding(self):return self.adapter.plan.binding
    @property
    def profile(self):return self.adapter.plan.profile
    @property
    def package_root(self):return Path(self.input_identity['package_root'])
    @property
    def controls(self):return self.limits.control_limits()
    @property
    def plan(self):return self.adapter.batch_plan(self.binding,self.accepted.verify())
    @property
    def backend_id(self):
        return backend_identity(self.binding,self.runtime,digest(controller_code_identity()),
            scheduling=self.scheduling,creation_ledger=self.creation_ledger,
            continuation=None if self.continuation is None else self.continuation.identity(),scoring_dependencies=self.scoring_dependencies)

    @classmethod
    def from_config(cls,config):
        fields={'schema','package_root','binding','accepted','development','runtime_root','limits','admission','scheduling','creation_ledger','scoring_dependencies'}
        if type(config) is not dict or set(config)!=fields or config['schema']!='harbor-d43-native-job-inputs-v1':
            raise ContractError('Exact installed fixed-accepted D4.3 native Job inputs required')
        from .scoring_dependencies import PinnedScoringDependencies
        descriptor=config['scoring_dependencies']
        if type(descriptor) is not dict or set(descriptor)!={'directory','receipt_sha256'}:
            raise ContractError('Pinned D4.3 scorer dependency descriptor required')
        scoring=PinnedScoringDependencies(**descriptor)
        runtime=RuntimeBundle(_plain(config['runtime_root']),FileIdentity('runtime_manifest.json',MANIFEST),C2_KIND)
        verify_controller_numerics(runtime)
        root=_plain(config['package_root']);adapter=installed_adapter(root)
        if pinned_json(config['binding'])!=adapter.plan.binding.to_dict():
            raise ContractError('Installed D4.3 binding differs from original adapter')
        accepted=AcceptedArtifact(_plain(config['accepted']['path']),config['accepted']['sha256'])
        development=ReleasedDevelopment(**config['development'])
        job=cls(adapter,accepted,development,runtime,DiagnosticLimits(**config['limits']),
            ArtifactAdmission(canonical_bytes(config['admission']).decode()),SchedulingScope.from_dict(config['scheduling']),
            _plain(config['creation_ledger']),{k:config[k] for k in ('package_root','binding','accepted')},scoring_dependencies=scoring)
        with installation_verification(job.binding,root):job.identity()
        return job

    def identity(self):
        from .scoring_dependencies import PinnedScoringDependencies
        if type(self.scoring_dependencies) is not PinnedScoringDependencies:
            raise ContractError('Original pinned D4.3 scoring dependency closure required')
        if (self.scope!='cluster_diagnostic' or self.allow_models is not False
                or type(self.scheduling) is not SchedulingScope or self.scheduling.data['max_attempts']!=1
                or type(self.runtime) is not RuntimeBundle or self.runtime.kind!=C2_KIND
                or self.runtime.manifest.sha256!=MANIFEST):
            raise ContractError('Exact D4.3 native Job scope required')
        self.binding.verify(self.package_root,self.profile);self.development.verify(self.binding,self.accepted)
        expected=next((f for f in self.binding.runtime_files if f.path=='runtime/runtime_manifest.json'),None)
        if expected is None or expected.sha256!=MANIFEST:raise ContractError('Original D4.3 runtime descriptor is not bound')
        if self.continuation is None:
            if self.scheduling.data['units']!=2 or self.development.cleanup!=FIXED_RELEASE:
                raise ContractError('Fixed-accepted diagnostic is not a genuine development release')
            provenance=dict(kind='fixed_accepted_diagnostic',development_executed=False)
        else:
            from .d43_development import D43DevelopmentContinuation
            if type(self.continuation) is not D43DevelopmentContinuation or self.scheduling.data['units']!=3:
                raise ContractError('Exact three-role genuine D4.3 continuation required')
            self.continuation.verify_for(binding=self.binding,profile=self.profile,accepted=self.accepted,
                released=self.development,runtime=self.runtime,scheduling=self.scheduling,
                creation_budget=self.continuation.budget())
            provenance=self.continuation.identity()
        self.admission.validate(self.binding,self.profile,self.controls)
        plan=self.plan;plan.validate(self.binding,self.profile);backend=self.backend_id
        if (self.admission.data['scope']!=self.scope or self.admission.data['backend_id']!=backend
                or self.admission.data['invocation_sha256']!=digest(plan.identity(self.binding,self.profile,self.accepted,backend))
                or self.admission.selected_case_ids!=self.binding.case_ids or self.admission.data['case_chain_slots']!=1):
            raise ContractError('D4.3 admission differs from the complete original batch')
        return identity_document(self,provenance,backend)

    def admission_claim(self):
        self.identity();data=self.admission.data
        identity=dict(schema='harbor-d43-native-job-admission-claim-v1',job=dict(scope=self.scope,admission=data),allow_models=False)
        approval=dict(schema='harbor-artifact-launch-approval-v1',launch_sha256=digest(identity),purpose=PURPOSE,
            scope=self.scope,allow_models=False,not_before=data['not_before'],expires_at=data['expires_at'])
        return identity,approval

    async def run(self,*,directory,launch_check,supervision_root):
        directory=_plain(directory);supervision_root=_plain(supervision_root)
        if directory.exists() or not callable(launch_check):raise ContractError('D4.3 Job requires a fresh directory and live guard')
        def authorize():
            result=launch_check()
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):result.close()
                raise ContractError('D4.3 Job launch guard must be synchronous')
            if result is False:raise ContractError('D4.3 live launch denied')
        authorize()
        if shutil.disk_usage(directory.parent).free<self.controls.controller_storage_bytes:
            raise ContractError('D4.3 free controller storage is below its declared protection')
        if self.continuation is not None:await self.continuation.authorize_batch(self,supervision_root)
        with installation_verification(self.binding,self.package_root):
            identity=self.identity();scope=read(supervision_root/'owner-scope.json')
            if scope.get('job_sha256')!=digest(identity):raise ContractError('D4.3 parent owns another Job')
            owner=OwnerClient(supervision_root,digest(scope));owner.check()
            def check():
                authorize()
                if self.identity()!=identity:raise ContractError('D4.3 Job changed during evaluation')
                return True
            budget=(PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger) if self.continuation is None
                    else self.continuation.budget())
            from .d43_native_queue import D43QueueAllowance
            queue=(D43QueueAllowance(self.controls.queue_seconds) if self.continuation is None
                   else self.continuation.owner.queue_allowance)
            provider=D43NativeProvider(adapter=self.adapter,plan=self.plan,binding=self.binding,profile=self.profile,
                accepted=self.accepted,development=self.development,package_root=self.package_root,runtime=self.runtime,
                controls=self.controls,directory=directory/'batch',owner=owner,scheduling=self.scheduling,
                creation_budget=budget,continuation=self.continuation,launch_check=check,stage_directories=stage_directories(directory),
                queue_allowance=queue,scoring_dependencies=self.scoring_dependencies)
            execution=provider.bind_admission(self.admission)
            result=await run_artifact_batch(adapter=self.adapter,plan=self.plan,binding=self.binding,profile=self.profile,
                accepted=self.accepted,development=self.development,package_root=self.package_root,destination=directory/'batch',
                controls=self.controls,admission=self.admission,backend_id=provider.backend_id,execution_backend=execution,
                judge_backend_factory=provider.judge,mode=self.scope,prune=False)
            report=dict(schema='harbor-d43-native-job-result-v1',job_sha256=digest(identity),scope=self.scope,
                production_transport=True,cleanup_confirmed=True,primary_score=None,qualification_passed=False,allow_models=False,
                execution_receipt_sha256=result.execution.receipt_sha256,judge_receipt_sha256=result.judge.receipt_sha256,
                task_results={case:value.data for case,value in result.decoded.items()},case_ids=list(self.binding.case_ids),
                admission_sha256=self.admission.sha256,owner_scope_sha256=owner.scope_sha256,
                development_provenance=identity['development_provenance'])
            _write(directory/'report.json',report);return report
