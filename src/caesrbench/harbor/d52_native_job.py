"""Pure installed D5.2 native Job identity and the original global consumer."""
from dataclasses import dataclass
import json
import inspect
from pathlib import Path
import shutil
import tempfile

from .artifact_admission import ArtifactAdmission
from .artifact_backend import RuntimeBundle,C2_KIND,_plain,controller_code_identity
from .artifact_groups import _write
from .c2_public import PreparedC2Public
from .diagnostics import DiagnosticLimits
from .d52_native import D52NativeFactory,backend_identity,MANIFEST,BUILD_CAPTURE_BYTES,verify_bound_runtime,scoring_identity
from .d52_native_metric import pinned_metric,verify_controller_numerics
from .d52_native_owner import OwnerClient,read
from .lifecycle import AcceptedArtifact
from .pipeline import ReleasedDevelopment
from .schema import ContractError,FileIdentity,TaskBinding,digest,canonical_bytes
from .scheduling import SchedulingScope
from .tasks.d5_bridge import D5RegisteredAdapter
from .tasks.d5_global import D52GlobalConsumer,bind_native_global_consumer,native_implementation_files,NATIVE_LEGACY_CONTRACT
from .verification import installation_verification

PURPOSE='bounded-d52-native-job-diagnostic'
LIMITS=DiagnosticLimits(queue_seconds=300,setup_seconds=600,transfer_seconds=600,cleanup_seconds=120,
    summary_seconds=120,controller_cpu=2,controller_memory_mib=4096,controller_storage_bytes=768*1024**3,
    transfer_max_bytes=50*1024**3,transfer_max_entries=250000,transfer_max_metadata_bytes=256*1024**2)


def pinned_json(descriptor,*,maximum=64*1024**2):
    if not isinstance(descriptor,dict) or set(descriptor)!={'path','sha256'}:raise ContractError('Exact installed input file pin required')
    path=_plain(descriptor['path'])
    if path.stat().st_size>maximum:raise ContractError('D5.2 installed input metadata exceeds protection')
    FileIdentity(path.name,descriptor['sha256']).verify(path.parent)
    return json.loads(path.read_bytes())


def reconstruct_registered(root,manifest):
    """Preserve original constructor checks after canonical public replacement.

    Only a small metadata view is temporary. Every byte comes from an explicit
    original identity, including the separately bound legacy D5.2 contract.
    No installed/public/source file is rewritten, and no payload executes.
    """
    root=_plain(root)
    selected={manifest['release_manifest']['path']:manifest['release_manifest']['sha256'],
        manifest['selector']['path']:manifest['selector']['sha256']}
    for row in manifest['tasks'].values():
        wanted={row['public_root']+'/contract.json',*(row['task_root']+'/'+n for n in ('corpus.json','cases.json','references.json'))}
        selected.update({f['path']:f['sha256'] for f in (*row['public_files'],*row['private_files'])
            if f['path'] in wanted or f['path'].startswith('assets/runtimes/')})
        if not wanted<=selected.keys():raise ContractError('D5.2 bootstrap metadata inventory incomplete')
    original=manifest['tasks']['D5.2']['public_root']+'/contract.json'
    with tempfile.TemporaryDirectory(prefix='harbor-d52-metadata-') as temporary:
        metadata=_plain(temporary)
        for name,sha in selected.items():
            source=NATIVE_LEGACY_CONTRACT if name==original else name
            identity=FileIdentity(source,sha);identity.verify(root)
            target=metadata/name;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(root/source,target);FileIdentity(name,sha).verify(metadata);identity.verify(root)
        registered=D5RegisteredAdapter(metadata,manifest)
        registered.task.root=root
    return registered


def capacity_plan(binding,root,controls,report_bytes):
    if controls.transfer.max_bytes>50*1024**3 or report_bytes>16*1024**2:
        raise ContractError('D5.2 capture/report protection exceeds original reviewed full scope')
    static_allocated=0
    for f in (*binding.public_files,*binding.private_files):
        row=(root/f.path).stat();static_allocated+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096)
    # One current projection, conservative directory metadata, and one bounded
    # runtime/upload cache. Per-lease staging is removed only after UID release.
    static_allocated+=4096*(len(binding.public_files)+len(binding.private_files)+1)
    components=dict(retained_gate_and_twelve_captures=13*controls.transfer.max_bytes,
        inflight_judge_capture_copy=controls.transfer.max_bytes,
        compiled_build_and_twelve_plugin_copies=13*BUILD_CAPTURE_BYTES,
        twelve_reports=12*report_bytes,accepted_submission_allowance=5*1024**3,
        current_static_projection=static_allocated,runtime_upload_cache_allowance=24*1024**3,
        controller_logs_metadata_allowance=16*1024**3)
    required=sum(components.values())
    if required>controls.controller_storage_bytes:raise ContractError('D5.2 complete retained/inflight envelope exceeds controller protection')
    return dict(components=components,required_bytes=required,controller_protection_bytes=controls.controller_storage_bytes,
        capture_protection_bytes=controls.transfer.max_bytes,build_protection_bytes=BUILD_CAPTURE_BYTES,
        protection_scope='complete_original_50GiB_handoff' if controls.transfer.max_bytes==50*1024**3 else 'explicit_smaller_engineering_diagnostic',
        operational_limit_failure='infrastructure_error',sampled_storage_enforcement=True,hard_directory_quota=False,
        maximum_legal_capacity_proven=False,temporary_staging_pruned_only_after_independent_release=True)


@dataclass(frozen=True)
class D52NativeJob:
    adapter: object
    binding: object
    accepted: object
    development: object
    consumer: object
    runtime: object
    limits: DiagnosticLimits
    admission: ArtifactAdmission
    scheduling: SchedulingScope
    input_identity: dict
    scoring_dependencies: object=None
    scope: str='cluster_diagnostic'
    allow_models: bool=False
    continuation: object=None

    @property
    def controls(self):return self.limits.control_limits()
    @property
    def profile(self):return self.adapter.profiles['D5.2']
    @property
    def package_root(self):return self.adapter.root

    @classmethod
    def from_config(cls,config):
        required={'schema','package_root','manifest','binding','public','accepted','development','runtime_root','limits','admission','scheduling'}
        version=config.get('schema') if isinstance(config,dict) else None
        if version=='harbor-d52-native-job-inputs-v2':required=required|{'scoring_dependencies'}
        if not isinstance(config,dict) or set(config)!=required or version not in ('harbor-d52-native-job-inputs-v1','harbor-d52-native-job-inputs-v2'):
            raise ContractError('Exact installed D5.2 native Job configuration required')
        geometry=None
        if version=='harbor-d52-native-job-inputs-v2':
            from .scoring_dependencies import PinnedScoringDependencies
            descriptor=config['scoring_dependencies']
            if not isinstance(descriptor,dict) or set(descriptor)!={'directory','receipt_sha256'}:
                raise ContractError('Exact D5.2 pinned scoring descriptor required')
            geometry=PinnedScoringDependencies(_plain(descriptor['directory']),descriptor['receipt_sha256'])
            scoring_identity(geometry,required=True)
        root=_plain(config['package_root']);manifest=pinned_json(config['manifest']);declared=TaskBinding.from_dict(pinned_json(config['binding']))
        registered=reconstruct_registered(root,manifest)
        old=next(b for b in registered.bindings() if b.task_id=='D5.2')
        public=PreparedC2Public(_plain(config['public']['path']),config['public']['sha256'])
        bound=bind_native_global_consumer(registered.task,registered.bind_public(old,public))
        if bound!=declared:raise ContractError('D5.2 installed binding differs from original reconstructed adapter')
        accepted=AcceptedArtifact(_plain(config['accepted']['path']),config['accepted']['sha256'])
        d=config['development']
        if not isinstance(d,dict) or set(d)!={'binding_sha256','accepted_receipt_sha256','cleanup'}:
            raise ContractError('Explicit D5.2 development release provenance required')
        development=ReleasedDevelopment(**d)
        runtime=RuntimeBundle(_plain(config['runtime_root']),FileIdentity('runtime_manifest.json',MANIFEST),C2_KIND)
        limits=DiagnosticLimits(**config['limits']);scheduling=SchedulingScope.from_dict(config['scheduling'])
        if scheduling.data['units']!=25 or scheduling.data['max_attempts']!=1:raise ContractError('D5.2 native scope has exactly25 single-attempt units')
        admission=ArtifactAdmission(canonical_bytes(config['admission']).decode())
        with installation_verification(bound,root):
            verify_bound_runtime(bound,root,runtime);backend=backend_identity(bound,runtime,scheduling,scoring_dependencies=geometry)
            consumer=D52GlobalConsumer.create(registered.task,bound,accepted,development,backend_id=backend)
            job=cls(registered.task,bound,accepted,development,consumer,runtime,limits,admission,scheduling,
                {k:config[k] for k in ('manifest','binding','public','accepted')},scoring_dependencies=geometry)
            job.identity()
        return job

    def identity(self):
        provenance=None
        if self.continuation is not None:
            from .d52_development import D52DevelopmentContinuation
            if type(self.continuation) is not D52DevelopmentContinuation:
                raise ContractError('Exact D5.2 genuine development continuation required')
            self.continuation.verify_for(binding=self.binding,profile=self.profile,accepted=self.accepted,released=self.development,
                runtime=self.runtime,scheduling=self.scheduling,creation_budget=self.continuation.budget())
            provenance=self.continuation.identity()
        if (self.scope!='cluster_diagnostic' or self.allow_models is not False
                or type(self.scheduling) is not SchedulingScope or self.scheduling.data['units']!=(26 if provenance is not None else 25)
                or self.scheduling.data['max_attempts']!=1):raise ContractError('Closed D5.2 native Job scope required')
        self.consumer.plan.verify_inputs(adapter=self.adapter,binding=self.binding,profile=self.profile,
            accepted=self.accepted,development=self.development)
        if not set(native_implementation_files())<=set(self.binding.private_files):raise ContractError('D5.2 native implementation is not bound')
        self.admission.validate(self.binding,self.profile,self.controls)
        if (self.admission.data['scope']!=self.scope or self.admission.data['backend_id']!=self.consumer.plan.backend_id
                or self.admission.data['invocation_sha256']!=self.consumer.plan.sha256
                or self.admission.selected_case_ids!=self.binding.case_ids or self.admission.data['case_chain_slots']!=1):
            raise ContractError('D5.2 Job differs from finite original full-corpus admission')
        self.runtime.verify(full=False)
        geometry=scoring_identity(self.scoring_dependencies)
        if geometry is not None and self.consumer.plan.backend_id!=backend_identity(self.binding,self.runtime,self.scheduling,
                scoring_dependencies=self.scoring_dependencies,continuation=provenance,
                creation_ledger=None if provenance is None else self.continuation.owner.creation_ledger):
            raise ContractError('D5.2 scoring dependency/continuation identity differs from admitted backend')
        return identity_document(self,provenance)

    def admission_claim(self):
        self.identity();data=self.admission.data
        identity=dict(schema='harbor-d52-native-admission-claim-v1',job=dict(scope=self.scope,admission=data),allow_models=False)
        approval=dict(schema='harbor-artifact-launch-approval-v1',launch_sha256=digest(identity),purpose=PURPOSE,
            scope=self.scope,allow_models=False,not_before=data['not_before'],expires_at=data['expires_at'])
        return identity,approval

    async def run(self,*,directory,launch_check,supervision_root):
        directory=_plain(directory);supervision_root=_plain(supervision_root)
        if directory.exists() or not callable(launch_check):raise ContractError('D5.2 Job needs a fresh directory and live launch guard')
        def authorize():
            result=launch_check()
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):result.close()
                raise ContractError('D5.2 launch guard must be synchronous')
            if result is not None and result is not True:raise ContractError('D5.2 live Harbor launch denied')
        authorize()
        scoring_identity(self.scoring_dependencies,required=True)
        if shutil.disk_usage(directory.parent).free<self.controls.controller_storage_bytes:
            raise ContractError('D5.2 actual free storage is below its complete declared controller envelope')
        with installation_verification(self.binding,self.package_root):
            identity=self.identity()
            if self.continuation is not None:await self.continuation.authorize_global(self,supervision_root)
            scope=read(supervision_root/'d52-owner-scope.json')
            if scope.get('job_sha256')!=digest(identity):raise ContractError('D5.2 parent owns another Job')
            owner=OwnerClient(supervision_root,digest(scope));owner.check()
            def check():
                authorize()
                if self.identity()!=identity:raise ContractError('D5.2 Job/installation changed during evaluation')
                return True
            provider=D52NativeFactory(adapter=self.adapter,binding=self.binding,profile=self.profile,accepted=self.accepted,
                development=self.development,plan=self.consumer.plan,runtime=self.runtime,controls=self.controls,
                admission=self.admission,scheduling=self.scheduling,owner=owner,directory=directory/'native',launch_check=check,
                scoring_dependencies=self.scoring_dependencies,continuation=self.continuation)
            directory.mkdir(parents=True)
            with pinned_metric(self.binding,self.package_root):
                result=await self.consumer.evaluate_native(admission=self.admission,controls=self.controls,
                    destination=directory/'global',provider=provider)
                converted=self.consumer.read(result,admission=self.admission)
            report=dict(schema='harbor-d52-native-job-result-v1',job_sha256=digest(identity),scope=self.scope,
                production_transport=True,cleanup_confirmed=True,primary_score=None,qualification_passed=False,allow_models=False,
                global_result_sha256=result.receipt_sha256,global_gate_receipt_sha256=result.gate.receipt_sha256,
                task_result=converted,case_ids=list(self.binding.case_ids),admission_sha256=self.admission.sha256,
                owner_scope_sha256=owner.scope_sha256,retention_capacity=identity['retention_capacity'])
            if self.continuation is not None:report['development_provenance']=self.continuation.identity()
            _write(directory/'report.json',report);return report


def retention_capacity(job,provenance=None):
    result=capacity_plan(job.binding,job.package_root,job.controls,job.admission.data['retained_output_bytes'])
    if provenance is not None:
        public=sum(max((job.package_root/f.path).stat().st_blocks*512,((job.package_root/f.path).stat().st_size+4095)//4096*4096)+4096 for f in job.binding.public_files)
        result['components'].update(development_stopped_snapshot_allowance=5*1024**3,retained_development_public_projection=public)
        result['required_bytes']=sum(result['components'].values())
        if result['required_bytes']>job.controls.controller_storage_bytes:
            raise ContractError('D5.2 development and post retention exceed controller protection')
    return result


def identity_document(job,provenance=None):
    numerics=verify_controller_numerics(job.runtime)
    installation=controller_code_identity()
    geometry=scoring_identity(job.scoring_dependencies)
    return dict(schema='harbor-d52-native-development-job-v1' if provenance is not None else 'harbor-d52-native-job-v2' if geometry is not None else 'harbor-d52-native-job-v1',
        **({'scoring_dependencies':geometry} if geometry is not None else {}),
        **({'development_continuation':provenance} if provenance is not None else {}),scope=job.scope,allow_models=False,production_transport=True,
        primary_score_allowed=False,qualification_passed=False,binding_sha256=job.binding.sha256,
        profile_sha256=job.profile.sha256,accepted_receipt_sha256=job.accepted.receipt_sha256,
        development_sha256=digest(job.development.cleanup),admission_sha256=job.admission.sha256,
        invocation_sha256=job.consumer.plan.sha256,backend_id=job.consumer.plan.backend_id,
        selected_case_ids=list(job.binding.case_ids),case_chain_slots=1,
        runtime=job.runtime.identity,controller_numerics=numerics,scheduling=job.scheduling.data,controls=job.limits.to_dict(),
        controller_installation=dict(root=installation['root'],sha256=digest(installation)),inputs=job.input_identity,
        retention_capacity=retention_capacity(job,provenance))
