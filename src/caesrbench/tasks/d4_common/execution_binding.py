"""Verify a maintained corpus against its separately frozen execution admission."""
import json
from pathlib import Path
from caesrbench.tasks.c2_visual.contract import digest, inventory

def verify(candidate, task, binding):
    candidate=Path(candidate);controller=Path(binding['controller']);receipt_path=Path(binding['admission']);runtime=Path(binding['runtime'])
    if digest(controller/'controller_manifest.json')!=binding['controller_manifest_sha256']:raise ValueError('Execution controller index changed')
    controller_manifest=json.loads((controller/'controller_manifest.json').read_text())
    for name,expected in controller_manifest['files'].items():
        if digest(controller/name)!=expected:raise ValueError('Frozen execution controller changed: '+name)
    if digest(receipt_path)!=binding['admission_sha256']:raise ValueError('Execution admission changed')
    receipt=json.loads(receipt_path.read_text())
    if receipt.get('schema')=='c2-technical-admission-2':
        from caesrbench.tasks.c2_common.admission import validate
        if task in ('D4.1','D4.2','D4.5'):
            from caesrbench.tasks.c2_visual.contract import source_identity
            expected=source_identity(candidate,runtime)
        else:
            from .interface_v2 import native_identity
            expected=native_identity(task,candidate)
        validate(receipt,expected,diagnostic=True)
        return dict(passed=True,controller=str(controller),admission=str(receipt_path),runtime=str(runtime),
            model_calls=0,scope='Evidence-bound interface migration technical admission; agent smoke and formal launch remain separate',
            qualification=receipt['qualification'])
    if receipt.get('passed') is not True or receipt.get('model_calls')!=0 or receipt.get('complete_corpus') is not True:raise ValueError('Missing complete model-free corpus admission')
    if task in ('D4.1','D4.2','D4.5'):
        identity=receipt['identity']
        if identity['config_sha256']!=digest(candidate/'task_config.json') or identity['package_sha256']!=digest(candidate/'package/manifest.json'):raise ValueError('Admission package/config differs')
        if identity['runtime_sha256']!=digest(runtime/'runtime_manifest.json'):raise ValueError('Execution runtime manifest differs')
        for name,expected in identity['sources'].items():
            if digest(controller/name)!=expected:raise ValueError('Admitted source differs: '+name)
        for name,expected in identity['candidate_code'].items():
            if inventory(candidate/name)!=expected:raise ValueError('Admitted stage differs')
        if len(json.loads((candidate/'task_config.json').read_text())['cases'])!=12:raise ValueError('Wrong core corpus')
    elif task=='D4.3':
        identity=receipt['identity']
        for key,folder in [('public','public'),('controls','cases'),('truth','truth')]:
            if inventory(candidate/folder)!=identity[key]:raise ValueError('Cloth admission inputs changed: '+key)
        if identity['runtime_manifest']!=digest(runtime/'runtime_manifest.json'):raise ValueError('Cloth runtime manifest differs')
        for key,prefix in [('shared_source','src/caesrbench'),('task_source','src/caesrbench/tasks/d4_3_cloth'),('source','scripts/d4_3_pilot')]:
            for name,expected in identity[key].items():
                if digest(controller/prefix/name)!=expected:raise ValueError('Cloth admitted source differs')
    else:
        for key,file in [('plan_sha256','plan.json'),('private_manifest_sha256','private_manifest.json'),('runtime_manifest_sha256','runtime_manifest.json')]:
            if digest(candidate/file)!=receipt[key]:raise ValueError('Liquid admission identity differs: '+key)
        if inventory(candidate/'public')!=receipt['public_manifest']:raise ValueError('Liquid public changed')
        if inventory(candidate/'private')!=json.loads((candidate/'private_manifest.json').read_text()):raise ValueError('Liquid private changed')
        if receipt['native_case_count']!=12 or any(not r['valid'] or not r['score']>99.999 for r in receipt['witness']['results']):raise ValueError('Incomplete strict liquid witness')
        for name,expected in receipt['execution_sources'].items():
            if digest(controller/name)!=expected:raise ValueError('Liquid admitted source differs')
    return dict(passed=True,controller=str(controller),admission=str(receipt_path),runtime=str(runtime),model_calls=0,scope='Frozen execution bytes and complete corpus admission; does not run an agent')
