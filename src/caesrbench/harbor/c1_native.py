"""Installed fixed-candidate C1 providers; construction performs no allocation."""
from pathlib import Path

from .artifact import ArtifactRegistration, ArtifactRegistry
from .artifact_backend import RuntimeBundle
from .c1_native_backend import C1BackendFactory
from .harbor_integration import ArtifactJob, EntryLaunchGate, job_inputs
from .schema import ContractError, FileIdentity
from .scheduling import SchedulingScope


def d3_paths(task):
    from .tasks.d3_adapter import D3GuestPaths
    from .tasks.d3_artifact import execution_stages
    stages=execution_stages(task)
    return D3GuestPaths('/opt/blender/blender','/usr/bin/python3','/stage/submission',
        {stage:'/stage/runtime/'+stage+'.json' for stage in stages},
        {stage:'/work/results' for stage in stages},
        {stage:'/stage/capture/'+stage for stage in stages[:-1]})


def registration(*,binding,profile,package_root,accepted,runtime,scheduling,creation_ledger,
                 case_ids,gate,source_evidence=None,transport_factory=None):
    """Inspectable registration for admission construction; does not renew it."""
    if binding.task_id.startswith('D1.'):
        from .tasks.d1_adapter import D1Adapter
        if not isinstance(source_evidence,dict):raise ContractError('Bound D1 source evidence required')
        adapter=D1Adapter((binding,),source_evidence=source_evidence)
        reports=adapter.report_outputs;terminal=adapter.terminal_policy(binding)
    elif binding.task_id.startswith('D3.'):
        from .tasks.d3_adapter import D3ArtifactAdapter
        from .tasks.d3_artifact import PreparedD3, REPORT
        if source_evidence is not None:raise ContractError('Unexpected D3 source override')
        adapter=D3ArtifactAdapter(PreparedD3(Path(package_root),binding,profile),guest_paths=d3_paths(binding.task_id))
        reports={'judge':(REPORT,)};terminal=None
    else:raise ContractError('Native D1 or D3 registration required')
    factory=C1BackendFactory(runtime,binding=binding,profile=profile,
        invocations=adapter.post_submit_stages(binding,accepted.verify()),case_ids=case_ids,
        launch_check=gate,scheduling=scheduling,creation_ledger=creation_ledger,transport_factory=transport_factory)
    return ArtifactRegistration(binding,profile,adapter,factory.backend_id,factory,
                                'model_free_fixture' if transport_factory is not None else 'cluster_diagnostic',
                                reports,gate,terminal_policy=terminal)


def provider(config,*,family):
    from .published_release import consume_config
    config = consume_config(config)
    required={'schema','package_root','binding','profile','accepted','development','controls','admission','runtime',
              'scheduling','creation_ledger'} | ({'source_evidence'} if family=='D1' else set())
    if set(config)!=required or config['schema']!='harbor-c1-native-provider-v1':
        raise ContractError('Exact versioned C1 native provider configuration required')
    base={key:value for key,value in config.items() if key not in ('scheduling','creation_ledger','source_evidence')}
    base['schema']='harbor-artifact-provider-v1'
    binding,profile,accepted,development,controls,admission=job_inputs(base)
    if not binding.task_id.startswith(family+'.') or admission.data['scope']!='cluster_diagnostic':
        raise ContractError('Exact C1 native family and finite diagnostic admission required')
    descriptor=config['runtime']
    if set(descriptor)!={'root','manifest','kind'}:raise ContractError('Exact runtime descriptor required')
    runtime=RuntimeBundle(Path(descriptor['root']),FileIdentity(**descriptor['manifest']),descriptor['kind'])
    runtime.verify();gate=EntryLaunchGate()
    row=registration(binding=binding,profile=profile,package_root=Path(config['package_root']),accepted=accepted,
        runtime=runtime,scheduling=SchedulingScope.from_dict(config['scheduling']),creation_ledger=config['creation_ledger'],
        case_ids=admission.selected_case_ids,gate=gate,source_evidence=config.get('source_evidence'))
    registry=ArtifactRegistry();registry.register(row)
    job=ArtifactJob(registry,binding,Path(config['package_root']),accepted,development,controls,admission,
                    admission.data['case_chain_slots'],gate)
    job.identity();return job
