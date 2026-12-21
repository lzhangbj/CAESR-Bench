"""Installed ordinary D5 ArtifactJob provider; no allocation or admission issuance."""
import json
from contextlib import nullcontext
from pathlib import Path

from .artifact import ArtifactRegistration,ArtifactRegistry
from .artifact_backend import _plain
from .c2_public import PreparedC2Public
from .d5_native_backend import D5Factory
from .d5_native_binding import installed_adapter
from .d5_native_runtime import D5Runtime,VERSION,D53_VERSION,TASKS,selected_profile,version
from .harbor_integration import ArtifactJob,EntryLaunchGate,job_inputs
from .schema import ContractError,FileIdentity
from .scheduling import SchedulingScope
from .verification import installation_verification,current_verification


def pinned_manifest(value):
    if not isinstance(value,dict) or set(value)!={'path','sha256'}:raise ContractError('Exact D5 manifest pin required')
    path=_plain(value['path'])
    if path.stat().st_size>64*1024**2:raise ContractError('D5 manifest exceeds explicit metadata protection')
    FileIdentity(path.name,value['sha256']).verify(path.parent)
    return json.loads(path.read_bytes())


def registration(*,binding,profile,package_root,accepted,runtime,scheduling,creation_ledger,case_ids,gate,
                 manifest,public,report_bytes,transport_factory=None):
    if binding.task_id not in TASKS or profile.sha256!=selected_profile(binding.task_id).sha256:
        raise ContractError('Exact original ordinary D5 profile required')
    adapter=installed_adapter(package_root,binding,profile,manifest,public)
    factory=D5Factory(runtime,binding=binding,profile=profile,
        invocations=adapter.post_submit_stages(binding,accepted.verify()),case_ids=case_ids,
        launch_check=gate,scheduling=scheduling,creation_ledger=creation_ledger,report_bytes=report_bytes,
        transport_factory=transport_factory)
    return ArtifactRegistration(binding,profile,adapter,factory.backend_id,factory,
        'model_free_fixture' if transport_factory is not None else 'cluster_diagnostic',{'judge':('report.json',)},gate)


def make_job(config):
    required={'schema','package_root','binding','profile','accepted','development','controls','admission',
        'runtime','scheduling','creation_ledger','manifest','public','report_bytes'}
    if not isinstance(config,dict) or set(config)!=required or config['schema'] not in (VERSION,D53_VERSION):
        raise ContractError('Exact versioned ordinary D5 provider configuration required')
    base={k:v for k,v in config.items() if k not in ('scheduling','creation_ledger','manifest','public','report_bytes')}
    base['schema']='harbor-artifact-provider-v1'
    base['binding']=pinned_manifest(config['binding'])
    binding,profile,accepted,development,controls,admission=job_inputs(base)
    root=_plain(config['package_root']);operation=installation_verification(binding,root)
    current=current_verification()
    reuse=(current is not None and current._active and current.root==operation.root
        and current.identities==operation.identities)
    with nullcontext(current) if reuse else operation:
        # First access in a fresh reconstruction hashes the complete installed
        # inventory. Only the exact already-active one-Job snapshot may reuse.
        binding.verify(root,profile)
        return _make_bound_job(config,binding,profile,accepted,development,controls,admission)


def _make_bound_job(config,binding,profile,accepted,development,controls,admission):
    if config['schema']!=version(binding.task_id):raise ContractError('D5 provider target schema differs from task')
    if admission.data['scope']!='cluster_diagnostic':raise ContractError('Finite ordinary D5 diagnostic admission required')
    if config['report_bytes']!=admission.data['retained_output_bytes']:
        raise ContractError('D5 report protection differs from finite admission')
    descriptor=config['runtime']
    if not isinstance(descriptor,dict) or set(descriptor)!={'root','manifest','kind'}:
        raise ContractError('Exact ordinary D5 runtime descriptor required')
    runtime=D5Runtime(_plain(descriptor['root']),FileIdentity(**descriptor['manifest']),descriptor['kind'])
    public=config['public']
    if not isinstance(public,dict) or set(public)!={'path','sha256'}:raise ContractError('Exact canonical D5 public pin required')
    public=PreparedC2Public(_plain(public['path']),public['sha256']);gate=EntryLaunchGate()
    row=registration(binding=binding,profile=profile,package_root=_plain(config['package_root']),accepted=accepted,
        runtime=runtime,scheduling=SchedulingScope.from_dict(config['scheduling']),creation_ledger=config['creation_ledger'],
        case_ids=admission.selected_case_ids,gate=gate,manifest=pinned_manifest(config['manifest']),public=public,
        report_bytes=config['report_bytes'])
    registry=ArtifactRegistry();registry.register(row)
    job=ArtifactJob(registry,binding,Path(config['package_root']),accepted,development,controls,admission,
        admission.data['case_chain_slots'],gate)
    job.identity();return job
