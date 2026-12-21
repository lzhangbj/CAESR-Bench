"""Exact D54 trusted judge on the original runtime and separate600s allocation.

Reuses only the shared owned-process runner/resource observer. It does not
register D54 in the D6 CPU task gate or expose a development shell.
"""
import hashlib
import json
import math
from pathlib import Path
import shutil
import uuid

from .c2_cpu_worker import CPUExecutionContext,run_single

BASE=Path('/workspace/session')
SCHEMA='harbor-d54-judge-config-v1'


def validate_config(value,profile):
    fields={'schema','task_id','stage_id','profile','guest','guest_gpu_count','mounts','argv','probe_argv',
        'binding_sha256','runtime_receipt_sha256','case_id','invocation_sha256'}
    if type(value) is not dict or set(value)!=fields or value['schema']!=SCHEMA or value['task_id']!='D5.4' or value['stage_id']!='judge':
        raise ValueError('Exact D54 trusted judge config required')
    expected=(16,32768,1,65536,24576,'Disk',600)
    if ((profile.cpu_cores,profile.memory_mib,profile.gpu_count,profile.workspace_mib,profile.runtime_storage_mib,
            profile.workspace_medium,profile.command_wall_seconds)!=expected or value['profile']!=profile.to_dict()
            or type(value['guest_gpu_count']) is not int or value['guest_gpu_count']!=1):
        raise ValueError('D54 original judge resources and assigned device visibility differ')
    for key in ('binding_sha256','runtime_receipt_sha256','invocation_sha256'):
        text=value[key]
        if type(text) is not str or len(text)!=64 or any(c not in '0123456789abcdef' for c in text):
            raise ValueError('Exact D54 judge source identities required')
    case=value['case_id']
    if type(case) is not str or not case.isidentifier():raise ValueError('Original D54 judge case required')
    argv=['/opt/python/bin/python','/package/src/caesrbench/harbor/tasks/d5_stage.py','judge','--task','D5.4','--case',case,
        '--package','/package','--capture','/upstream','--output','/output/report.json']
    if value['argv'] not in (argv,argv+['--candidate-failed']):raise ValueError('D54 original judge argv/failed-case branch changed')
    mounts={'/package':'/workspace/session/inputs/package','/upstream':'/workspace/session/inputs/upstream',
        '/dependencies':'/runtime/dependencies','/opt/vendor':'/runtime/controller'}
    if value['mounts']!=mounts:raise ValueError('D54 judge cannot receive submission or future mutable namespace')
    guest=dict(python='/opt/python/bin/python',original_runtime_prefix='/opt/python',environment=dict(
        PATH='/opt/python/bin:/usr/bin:/bin',HOME='/work',TMPDIR='/tmp',PYTHONHOME='/opt/python',
        PYTHONPATH='/dependencies:/package/src:/opt/vendor',LD_LIBRARY_PATH='/opt/lib',LANG='C.UTF-8',
        PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1'))
    if value['guest']!=guest or value['probe_argv']!=['/opt/python/bin/python','/probe/check.py']:
        raise ValueError('D54 original judge interpreter/numerical environment changed')
    return value


def _config(worker):
    profile=worker.execution_profile();value=json.loads((BASE/'d54-judge.json').read_bytes())
    return profile,validate_config(value,profile)


def execute(request):
    from caesrbench.runtime.probes import session_worker as worker
    profile,config=_config(worker);worker.command_id(request.get('command_id'))
    probing=request.get('_probe') is True
    if 'gpu_devices' in request and request['gpu_devices'] is not True:
        raise ValueError('D54 judge assigned GPU cannot be silently disabled')
    if request.get('argv')!=(config['probe_argv'] if probing else config['argv']):
        raise ValueError('D54 judge accepts only its identity-bound original command')
    if probing and (type(request.get('seconds')) not in (int,float) or not 0<request['seconds']<=60):
        raise ValueError('Explicit finite D54 setup probe required')
    if not probing:
        proof=json.loads((BASE/'d54-judge-gpu-proof.json').read_bytes())
        if (proof.get('checks_passed') is not True or proof.get('cleanup_confirmed') is not True or proof.get('error')
                or proof.get('assigned')!=json.loads((BASE/'gpu.json').read_bytes())):
            raise ValueError('D54 judge assigned-device preparation is unconfirmed')
        with (BASE/'d54-judge-attempted').open('x'):pass
    context=CPUExecutionContext(request,config,profile,probing=probing)
    result=run_single(context,request['argv'],role='probe' if probing else 'command')
    return context.finish(result)


def prepare_assigned_gpu():
    """Exact assigned driver proof; never substitutes for original numerical ABI."""
    from caesrbench.runtime.probes import session_worker as worker
    from caesrbench.runtime.gpu_compatibility import probe_arguments,probe_passed
    from . import c2_cpu_worker
    profile,config=_config(worker)
    if (BASE/'d54-judge-gpu-proof.json').exists():raise ValueError('D54 assigned GPU preparation cannot replay')
    original=worker.ROOT
    try:worker.ROOT=c2_cpu_worker.ROOT;assigned=worker.prepare_gpu(1)
    finally:worker.ROOT=original
    probe_root=c2_cpu_worker.PROBE_ROOT;probe_root.mkdir(exist_ok=True)
    source=c2_cpu_worker.ROOT/'public/gpu_probe';target=probe_root/'gpu_probe'
    if target.exists():raise ValueError('D54 GPU probe destination is not fresh')
    shutil.copyfile(source,target);target.chmod(0o555);source.unlink()
    files={str(p.relative_to(BASE/'gpu-prepared/rootfs')):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((BASE/'gpu-prepared/rootfs').rglob('*')) if p.is_file()}
    context=CPUExecutionContext(dict(command_id=uuid.uuid4().hex,seconds=60,argv=[]),config,profile,probing=True)
    results={}
    for name,args,enabled in [('gpu-no-device',['no-device'],False),('gpu-cuda',probe_arguments(assigned),True)]:
        result=run_single(context,['/probe/gpu_probe',*args],role=name,gpu_enabled=enabled,wall_cap=12)
        result['probe_checks_passed']=probe_passed(result['stdout'],'cuda' if enabled else 'no-device',assigned['selected_uuid'] if enabled else None)
        results[name]=result
        if result['exit_code']!=0 or not result['cleanup_confirmed'] or not result['probe_checks_passed']:break
    passed=len(results)==2 and all(r['probe_checks_passed'] and r['cleanup_confirmed'] and r['exit_code']==0 for r in results.values())
    report=context.finish(dict(checks_passed=passed,cleanup_confirmed=all(r['cleanup_confirmed'] for r in results.values()),
        cases=results,assigned=assigned,driver_closure=files,original_numerical_runtime_unchanged=True,qualification_passed=False))
    (BASE/'d54-judge-gpu-proof.json').write_text(json.dumps(report))
    if not passed or report.get('error') or not report['cleanup_confirmed']:raise ValueError('D54 assigned GPU proof failed')
    return report


def probe():
    from caesrbench.runtime.probes import session_worker as worker
    _,value=_config(worker)
    return execute(dict(argv=value['probe_argv'],seconds=60,command_id=uuid.uuid4().hex,_probe=True))


def main():
    from caesrbench.runtime.probes import session_worker as worker
    worker.__file__='/workspace/worker.py';worker.execute=execute;worker.main()
