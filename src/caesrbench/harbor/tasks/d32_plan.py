"""Task-owned D3.2 context/sidecar projection over the existing three-stage ABI."""
from dataclasses import asdict,replace
import hashlib
import json
from pathlib import Path

from caesrbench.harbor.artifact import static_mounts
from caesrbench.harbor.artifact_data import ConfigFile,DataInput,InputPath,ReceiptValue,StageDataPlan,plan_data
from caesrbench.harbor.d3_component_capture_job import CONTEXT,REQUIRED,relevant,canonical,sha
from caesrbench.harbor.schema import ContractError,canonical_bytes

PREFIX='release/components/d31-d32/runtime/src/'


def plan(adapter,acceptance,legacy,*,trusted):
    prepared=adapter.prepared;binding=prepared.binding;paths=adapter.guest_paths
    if binding.task_id!='D3.2' or len(legacy)!=3:raise ContractError('D3.2 three original post stages required')
    files={f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
    sources={}
    for f in binding.runtime_files:
        if not f.path.startswith(PREFIX) or not f.path.endswith('.py'):continue
        name=f.path.removeprefix(PREFIX).removesuffix('.py').replace('/','.')
        if name.endswith('.__init__'):name=name.removesuffix('.__init__')
        if relevant(name):sources[name]=f.path
    if not set(REQUIRED)<=set(sources):raise ContractError('D3.2 component helper closure incomplete')
    guest={p.stage_id:{f.path:path for path,f in static_mounts(binding,p.stage_id,p.inputs).items()} for p in legacy}
    names=dict(contract='public/scene_contract.json',schedule='public/evaluation_schedule.json',
        task_policy='public/task_policy.json',policy='public/submission_policy.json')
    for path in (*sources.values(),*names.values()):
        if any(guest[p.stage_id].get(path)!=guest[legacy[0].stage_id].get(path) for p in legacy) or path not in guest[legacy[0].stage_id]:
            raise ContractError('Component static origin differs between stages')
    generated=dict(trusted_source=asdict(trusted),profile=prepared.profile.data,accepted=dict(acceptance))
    base=paths.configs['capture_geometry']+'.component'
    configs=[];inputs={}
    for name,value in generated.items():
        path=base+'.'+name+'.json';inputs[name]=dict(path=path,sha256=sha(canonical_bytes(value)+b'\n'))
        template={k:ReceiptValue('accepted',(k,)) for k in value} if name=='accepted' else value
        configs.append(ConfigFile(path,template))
    inputs.update({n:dict(path=guest[legacy[0].stage_id][p],sha256=files[p].sha256) for n,p in names.items()})
    runtime={n:dict(path=guest[legacy[0].stage_id][p],sha256=files[p].sha256) for n,p in sources.items()}
    templates={p.stage_id:dict(p.data_plan.configs[0].template) for p in legacy}
    contexts={};pairs={}
    for stage,kind in [('capture_geometry','geometry'),('capture_appearance','appearance')]:
        output=paths.outputs[stage]+('/capture' if kind=='geometry' else '/raw')
        context=dict(schema=CONTEXT,task_id='D3.2',stage_kind=kind,binding_sha256=binding.sha256,
            submission=paths.accepted_artifact,output=output,sidecar=output+'.component-binding.json',
            job_sha256=sha(canonical(templates[stage]['job'])),inputs=inputs,runtime_files=runtime,
            geometry=None,paired_output=None)
        if kind=='appearance':
            context.update(geometry=dict(capture=paths.captures['capture_geometry'],
                sidecar=paths.configs[stage]+'.geometry-sidecar.json',context_sha256=pairs['capture_geometry'][1]),
                paired_output=paths.outputs[stage])
        path=paths.configs[stage]+'.component-context.json';pin=sha(canonical_bytes(context)+b'\n')
        contexts[stage]=context;pairs[stage]=(path,pin);configs.append(ConfigFile(path,context))
    result=[]
    for original in legacy:
        stage=original.stage_id;template=templates[stage];projected=list(original.data_plan.inputs);argv=original.argv
        if stage=='capture_geometry':
            template['output']=contexts[stage]['output'];outputs=('capture','capture.component-binding.json')
        elif stage=='capture_appearance':
            projected=[replace(v,path='capture') if v.name=='geometry' else v for v in projected]
            projected.append(DataInput('geometry_sidecar','stage','capture.component-binding.json',
                contexts[stage]['geometry']['sidecar'],'capture_geometry'))
            outputs=('appearance','binding.json','component-binding.json')
        else:
            projected=[replace(v,path='capture') if v.name=='geometry' else v for v in projected]
            gs=paths.configs[stage]+'.geometry-sidecar.json';ps=paths.configs[stage]+'.paired-sidecar.json'
            projected.extend((DataInput('geometry_sidecar','stage','capture.component-binding.json',gs,'capture_geometry'),
                DataInput('paired_sidecar','stage','component-binding.json',ps,'capture_appearance')))
            template['component_capture']=dict(context_path=pairs['capture_appearance'][0],context_sha256=pairs['capture_appearance'][1],
                job=templates['capture_appearance']['job'],geometry_sidecar=InputPath('geometry_sidecar'),
                geometry_sidecar_sha256=ReceiptValue('stage',('outputs','capture.component-binding.json'),'capture_geometry'),
                paired_sidecar=InputPath('paired_sidecar'),
                paired_sidecar_sha256=ReceiptValue('stage',('outputs','component-binding.json'),'capture_appearance'))
            # This task's frozen reference_package uses hashlib.file_digest (Python>=3.11).
            # Same qualified Blender4.5.3 runtime bundles cp311 scientific dependencies.
            argv=('/opt/blender/4.5/python/bin/python3.11',*argv[1:]);outputs=original.expected_outputs
        if stage!='judge':argv=(*argv,'--component-context',pairs[stage][0],'--component-context-sha256',pairs[stage][1])
        data=StageDataPlan(tuple(projected),tuple(configs)+(ConfigFile(paths.configs[stage],template),),paths.outputs[stage])
        plan_data(data);result.append(replace(original,argv=argv,expected_outputs=outputs,data_plan=data))
    return tuple(result)
