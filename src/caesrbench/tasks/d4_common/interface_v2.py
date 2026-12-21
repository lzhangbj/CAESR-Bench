"""D4 native technical admission identity; no model or physical-score shortcut."""
import json
from pathlib import Path
from caesrbench.tasks.c2_visual.contract import digest, inventory


def native_identity(task,candidate):
    if task not in ('D4.3','D4.4'):raise ValueError('Native cloth/liquid identity required')
    from .current import execution_sources, ROOT
    candidate=Path(candidate)
    plan=json.loads((candidate/'plan.json').read_text())
    if plan.get('interface_version')!='c2-interface-v2':raise ValueError('Expected interface-v2 native candidate')
    result=dict(task=task,plan_sha256=digest(candidate/'plan.json'),
        corpus_sha256=digest(candidate/'corpus.json'),public=inventory(candidate/'public'),
        sources=execution_sources())
    if task=='D4.3':
        result.update(controls=inventory(candidate/'cases'),inputs=inventory(candidate/'inputs'),
            truth=inventory(candidate/'truth'),
            runtime_manifest=digest(ROOT/'artifacts/d4_3/current/runtime/runtime_manifest.json'))
    else:
        result.update(private=inventory(candidate/'private'),
            runtime_manifest=digest(candidate/'runtime_manifest.json'),seccomp=digest(candidate/'seccomp.bpf'))
    return result


def validate_launch(task,candidate,*,diagnostic):
    from caesrbench.tasks.c2_common.admission import validate
    candidate=Path(candidate);path=candidate/'qualification/technical_admission.json'
    receipt=json.loads(path.read_text())
    validate(receipt,native_identity(task,candidate),diagnostic=diagnostic)
    if task=='D4.4':
        runtime=json.loads((candidate/'runtime_manifest.json').read_text())
        profile=runtime.get('sandbox',{'backend':'bubblewrap'})
        if profile.get('backend')=='gvisor':
            from scripts.d4_4_pilot_v1.gvisor_sandbox import validate_profile
            validate_profile(profile)
        elif profile.get('backend')!='bubblewrap':raise ValueError('Unsupported explicit D4.4 sandbox backend')
        from scripts.d4_4_pilot_v1.gpu_binding import validate as validate_gpu
        validate_gpu(json.loads((candidate/'plan.json').read_text())['resources'])
        if digest(candidate/'seccomp.bpf')!=runtime['seccomp_sha256']:raise ValueError('Seccomp changed')
        for group,root in [('files',Path(runtime['base'])),('packages',candidate/'runtime/packages'),('drivers',Path('/'))]:
            for name,expected in runtime[group].items():
                if digest(root/name)!=expected:raise ValueError('Pinned liquid runtime changed: '+name)
    return receipt
