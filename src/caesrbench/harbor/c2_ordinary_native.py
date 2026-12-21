"""Installed ArtifactJob providers for finite ordinary C2 native diagnostics.

This module never creates admission windows, development receipts or resources.
Its registration constructor is also usable by an independent finite supervisor
when preparing the exact invocation/backend identity before issuing admission.
"""
import json
from pathlib import Path

from .artifact import ArtifactRegistration, ArtifactRegistry
from .c2_ordinary_backend import OrdinaryFactory
from .c2_ordinary_runtime import OrdinaryRuntime, VERSION, TASKS, supported_tasks, selected_profile
from .harbor_integration import ArtifactJob, EntryLaunchGate, job_inputs
from .c2_ordinary_resources import resource_revision
from .schema import ContractError, FileIdentity
from .scheduling import SchedulingScope


def installed_adapter(root,binding,profile):
    root=Path(root);binding.verify(root,profile)
    if binding.task_id.startswith('D4.'):
        from .tasks.d4_artifact import D4ArtifactPlan
        from .tasks.d4_adapter import D4ArtifactAdapter
        plan=D4ArtifactPlan.installed(root,profile)
        if plan.binding!=binding:raise ContractError('Installed D4 plan differs from bound original')
        return D4ArtifactAdapter(plan),plan.task_limits()['capture_bytes'],{'judge':('report.json',)}
    from .tasks.d6_artifact import D6ArtifactAdapter,TASK_CODE
    from .tasks import d6
    # Reopen only this verified installation. Do not regenerate corpus, search
    # another checkout or infer public paths from ambient source directories.
    for name in TASK_CODE:
        current=Path(__file__).resolve().parents[1]/name.removeprefix('src/caesrbench/')
        from .artifact_backend import _sha
        if _sha(current)!=_sha(root/name):raise ContractError('Installed D6 adapter helper differs from binding')
    prefixes={str(Path(f.path).parent) for f in binding.public_files if Path(f.path).name=='TASK.md'}
    if len(prefixes)!=1:raise ContractError('Exact canonical D6 public root required')
    adapter=object.__new__(D6ArtifactAdapter);adapter.root=root;adapter.profiles={binding.task_id:profile}
    adapter._bindings={binding.task_id:binding};adapter._public_prefixes={binding.task_id:prefixes.pop()};adapter._public_packages={}
    corpus=json.loads((root/binding.entrypoints['corpus']).read_bytes());d6.validate_corpus(binding.task_id,corpus)
    if tuple(corpus['cases'])!=binding.case_ids:raise ContractError('Original D6 case set changed')
    adapter.inventory={'tasks':{binding.task_id:{'corpus':corpus}}}
    return adapter,profile.data['limits'].get('capture_bytes'),{'judge':('native.json',)}


def registration(*,binding,profile,package_root,accepted,runtime,scheduling,creation_ledger,case_ids,gate,
                 transport_factory=None):
    if binding.task_id not in supported_tasks(resource_revision(profile)) or profile.sha256!=selected_profile(binding.task_id, revision=resource_revision(profile)).sha256:
        raise ContractError('Exact ordinary C2 diagnostic profile required')
    if binding.task_id=='D4.3':raise ContractError('D43 requires dedicated case registration and owner')
    adapter,capture,reports=installed_adapter(package_root,binding,profile)
    factory=OrdinaryFactory(runtime,binding=binding,profile=profile,
        invocations=adapter.post_submit_stages(binding,accepted.verify()),case_ids=case_ids,
        launch_check=gate,scheduling=scheduling,creation_ledger=creation_ledger,capture_bytes=capture,
        transport_factory=transport_factory)
    return ArtifactRegistration(binding,profile,adapter,factory.backend_id,factory,
        'model_free_fixture' if transport_factory is not None else 'cluster_diagnostic',reports,gate)


def provider(config):
    from .published_release import consume_config
    config = consume_config(config)
    required={'schema','package_root','binding','profile','accepted','development','controls','admission','runtime','scheduling','creation_ledger'}
    if set(config)!=required or config['schema']!=VERSION:raise ContractError('Exact versioned ordinary C2 provider configuration required')
    base={k:v for k,v in config.items() if k not in ('scheduling','creation_ledger')};base['schema']='harbor-artifact-provider-v1'
    binding,profile,accepted,development,controls,admission=job_inputs(base)
    if admission.data['scope']!='cluster_diagnostic':raise ContractError('Finite ordinary C2 diagnostic admission required')
    descriptor=config['runtime']
    if set(descriptor)!={'root','manifest','kind'}:raise ContractError('Exact ordinary C2 runtime descriptor required')
    runtime=OrdinaryRuntime(Path(descriptor['root']),FileIdentity(**descriptor['manifest']),descriptor['kind'])
    runtime.verify(full=False);gate=EntryLaunchGate()
    row=registration(binding=binding,profile=profile,package_root=Path(config['package_root']),accepted=accepted,
        runtime=runtime,scheduling=SchedulingScope.from_dict(config['scheduling']),creation_ledger=config['creation_ledger'],
        case_ids=admission.selected_case_ids,gate=gate)
    registry=ArtifactRegistry();registry.register(row)
    job=ArtifactJob(registry,binding,Path(config['package_root']),accepted,development,controls,admission,
        admission.data['case_chain_slots'],gate)
    job.identity();return job
