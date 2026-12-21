"""Offline development, accepted native capture and numeric judging for D3.

Engineering route only. Fresh sandboxes separate agent files from reference
answers. Budgets below are disclosed candidates, not official allocations.
"""
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import time
from caesrbench.runtime import d1_1_stages as shared
from caesrbench.runtime.d1_1_profiles import StageAllocation
from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, InvalidArtifact
from caesrbench.runtime.coding_controller import fixture_wheel
from caesrbench.runtime.d3_construction_stages import runtime_files, public_interface
from caesrbench.runtime.d3_construction_submission import worker_validator, inspect_snapshot, verify_bound_receipt
from caesrbench.tasks.d3_construction.contract import validate_contract, validate_queries, read_json
from caesrbench.tasks.d3_construction.case_audit import audit_public
from caesrbench.domains.construction_artifact import inspect_package


def allocation(spec, role, seconds=None):
    validate_contract(spec)
    if role not in ('development', 'capture', 'judge'): raise ValueError('Unknown construction role')
    seconds = seconds if seconds is not None else {'development':6000, 'capture':1800 if spec['profile']=='d3.2-workshop-interior-v2-candidate' else 1200, 'judge':1800}[role]
    gpu = int(role != 'judge' and spec['render']['device'] == 'CUDA')
    return StageAllocation(role, seconds, ExecutionProfile(cpu_cores=8 if role=='development' else 4,
        memory_mib=32768,workspace_mib=32768,workspace_medium='Disk',gpu_count=gpu,
        command_wall_seconds=seconds,guest_processes=256,guest_open_files=1024,
        guest_file_bytes=32*1024**3,guest_shm_mib=1024,cuda_cache_mib=4096 if gpu else 0,
        runtime_storage_mib=8192),snapshot_bytes=4*1024**3,submission_format=spec['profile'])


def session_public(source, output, role, seconds=None):
    """Copy reviewed public evidence; only the copy gains tools and budget text."""
    source=Path(source);output=Path(output)
    audit=audit_public(source)
    if not audit['passed']: raise ValueError('Invalid public evidence: '+str(audit['problems']))
    spec=validate_contract(read_json(source/'scene_contract.json'))
    shutil.copytree(source,output)
    if audit_public(output)['files']!=audit['files']:raise ValueError('Public evidence changed while copying session')
    files=public_interface(spec['task_id'],spec)
    files['interface/blender_submission.py']=worker_validator(spec)
    # The public validator also serves checkpoint collection in the supervisor.
    from caesrbench.runtime.d3_construction_stages import modules
    files.update(modules(('runtime/d3_construction_submission.py',),'interface/'))
    for name,data in files.items():
        p=output/name;p.parent.mkdir(parents=True,exist_ok=True)
        if p.exists() and p.read_bytes()!=data: raise ValueError('Public interface collision')
        p.write_bytes(data)
    budgets={r:allocation(spec,r,seconds if r==role else None).disclosure() for r in ('development','capture','judge')}
    (output/'budget.json').write_text(json.dumps(dict(stages=budgets,network='offline',benchmark_eligible=False,
        qualification='engineering_unqualified',submission_format='scene.blend + mapping.json + summary.md',
        development_seconds=budgets['development']['active_seconds'],agent_time_policy='periodic-20m-final-10m-v1',
        reminder_interval_seconds=1200,finalization_warning_seconds=600,extra_five_minute_warning=False),indent=2)+'\n')
    from .scene_instructions import with_quality_guidance
    task=output/'TASK.md';task.write_text(with_quality_guidance(task.read_text())+'\nDevelopment is offline. Read budget.json and interface/README.md.\nOnly an explicit accepted submit selects the final artifact; packaging alone does not submit.\n')
    # Preserve source provenance explicitly; session additions are not source qualification.
    manifest={p.relative_to(output).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(output.rglob('*')) if p.is_file() and p.name!='public_manifest.json'}
    (output/'public_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return spec,audit


def provisioning(spec,role):
    files=runtime_files(spec['task_id'],role,spec)
    if role in ('capture','judge'):
        # Some qualified hosts predate cgroup-v2 memory.peak. Keep an exact
        # Linux child-process high-water RSS alongside the cgroup limit/events.
        files['stage_monitor.py']=b'''import json,resource,subprocess,sys,time
role=sys.argv[1]
if role not in ('capture','judge'):raise ValueError('Unknown monitored stage')
start=time.monotonic()
result=subprocess.run([sys.executable,'/stage/runtime/'+role+'.py'])
usage=resource.getrusage(resource.RUSAGE_CHILDREN)
print('D3_STAGE_RESOURCES='+json.dumps({'method':'linux_wait4_child_maxrss','child_max_rss_bytes':int(usage.ru_maxrss)*1024,'child_seconds':time.monotonic()-start,'child_exit_code':result.returncode}),file=sys.stderr,flush=True)
raise SystemExit(result.returncode)
'''
    scientific=(Path(__file__).parent/'probes/scientific_runtime.py').read_text()
    wheel=('cp310','bf/a4/d9cf98b28370dd98ac36468e20a516987d34267d4127b286665147bf44c9/python_fcl-0.7.0.11-cp310-cp310-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl','f12e028d8de44f9aa6a3b34d44ca6757c9ef9f252aa477161559fe2a91d5a47c')
    scientific=scientific.replace("if __name__ == '__main__':",'WHEELS += '+repr((wheel,))+"\n\nif __name__ == '__main__':")
    scientific+='\nimport shutil\nroot=Path("/runtime" if os.environ.get("CAESRBENCH_RUNTIME_VOLUME")=="1" else "/workspace/session/rootfs")\nshutil.rmtree(root/"public/wheels",ignore_errors=True)\n(root/"usr/bin/caesrbench-scene").unlink(missing_ok=True)\n'
    files['scientific_runtime.py']=scientific.encode()
    files['warmup.py']=b'''import json,os,resource,socket
import numpy,scipy,PIL,fcl
assert resource.getrlimit(resource.RLIMIT_NOFILE)==(1024,1024)
assert resource.getrlimit(resource.RLIMIT_FSIZE)==(32*1024**3,)*2
s=os.statvfs('/dev/shm');assert s.f_blocks*s.f_frsize==1024**3
assert not os.path.exists('/stage/reference') or os.path.exists('/stage/capture')
try:
 connection=socket.create_connection(('1.1.1.1',443),timeout=2)
except OSError:
 print('D3_OFFLINE_EGRESS_BLOCKED',flush=True)
else:
 connection.close();raise RuntimeError('Unexpected guest network egress')
assert not os.path.exists('/var/run/secrets/kubernetes.io/serviceaccount/token')
print('D3_OFFLINE_PACKAGES='+json.dumps(dict(numpy=numpy.__version__,scipy=scipy.__version__,pillow=PIL.__version__,fcl=fcl.__version__)),flush=True)
'''
    if role!='judge':
        files['warmup.py']+=b'''import subprocess
r=subprocess.run(['/opt/blender/blender','--background','--threads','4','--factory-startup','--disable-autoexec','--python-exit-code','1','--python','/stage/runtime/warmup_blender.py'],check=True)
'''
        files['warmup_blender.py']=('import bpy\nassert bpy.app.version==(4,5,3)\nbpy.ops.mesh.primitive_cube_add()\ns=bpy.context.scene\ns.render.engine="CYCLES"\ns.cycles.samples=1\ns.cycles.use_denoising=False\ns.cycles.use_adaptive_sampling=False\ns.render.threads_mode="FIXED"\ns.render.threads=4\ns.render.resolution_x=16\ns.render.resolution_y=16\ns.render.resolution_percentage=100\n'+
            ('from caesrbench.domains.mesh_renderer import configure_cuda_devices\nconfigure_cuda_devices(1)\ns.cycles.device="GPU"\n' if spec['render']['device']=='CUDA' else 's.cycles.device="CPU"\n')+
            'bpy.ops.render.render()\nprint("D3_BLENDER_WARMUP=4.5.3")\n').encode()
        # CUDA warmup imports the curated worker helpers, never source geometry.
        files['warmup_blender.py']=b'import sys\nsys.path.insert(0,"/public/interface")\n'+files['warmup_blender.py']
    if role=='capture':
        files['capture.py']=b'''import os
os.execv('/opt/blender/blender',['blender','--background','--threads','CPU_THREADS','--factory-startup','--disable-autoexec','--python-exit-code','1','--python','/stage/runtime/capture_blender.py'])
'''.replace(b'CPU_THREADS',str(spec['render']['cpu_threads']).encode())
        files['capture_blender.py']=b'''import json,runpy,sys
sys.path.insert(0,'/stage/runtime')
from caesrbench.domains.construction_artifact import verify_receipt
job=json.load(open('/stage/query/job.json'))
verify_receipt('/stage/submission',job['contract'],job['accepted_receipt'])
sys.argv=['construction_worker','--','--package','/stage/submission','--job','/stage/query/job.json','--output','/work/capture']
runpy.run_module('caesrbench.domains.construction_worker',run_name='__main__')
'''
    return files


async def prepare_stage(root,public,role,*,inputs=None,seconds=None,factory=KubernetesSandbox,setup_seconds=1200,expected_binding=None):
    root=Path(root);root.mkdir(parents=True,exist_ok=False);root.chmod(0o700)
    spec,audit=session_public(public,root/'public',role,seconds)
    from caesrbench.tasks.d3_construction.scoring_policy import contract_policy_digest
    binding={'scoring_policy_sha256':contract_policy_digest(spec),'contract_sha256':hashlib.sha256(json.dumps(spec,sort_keys=True,allow_nan=False).encode()).hexdigest(),'public_source_sha256':hashlib.sha256(json.dumps(audit['files'],sort_keys=True).encode()).hexdigest()}
    if expected_binding is not None and binding!=expected_binding:raise ValueError('Public evidence changed after acceptance validation')
    allowed={'development':set(),'capture':{'submission','query'},'judge':{'capture','reference','query'}}[role]
    if set(inputs or {})!=allowed:raise ValueError('Stage input boundary mismatch')
    budget=allocation(spec,role,seconds)
    from caesrbench.runtime.public_stream import inventory
    inventory(root/'public',spec['profile'])
    backend=factory(root/'backend',phase_seconds=setup_seconds+budget.active_seconds+2520,wheel=fixture_wheel(),profile=budget.execution)
    report={'task_id':spec['task_id'],'role':role,'allocation':budget.disclosure(),'benchmark_eligible':False,
            'network':'offline','source_public_sha256':hashlib.sha256(json.dumps(audit['files'],sort_keys=True).encode()).hexdigest()}
    start=time.monotonic()
    async def setup():
        report['runtime']=await backend.prepare();report['renderer']=await backend.provision_renderer()
        files=provisioning(spec,role)
        report['runtime_files']={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
        await backend.stage_directory(shared.write_bundle(root/'runtime-bundle',files),slot='runtime',compressed=True)
        for slot,directory in (inputs or {}).items():await backend.stage_directory(directory,slot=slot,compressed=True)
        report['public']=await backend.provision_public_directory(root/'public',task_id=spec['profile'])
        report['scientific_packages']=json.loads(await backend._exec(['/usr/bin/python3',backend.rootfs_path+'/stage/runtime/scientific_runtime.py'],timeout=240))
        from caesrbench.runtime.construction_resources import resource_audit,queue_wait_seconds
        report['resources']=json.loads(await backend._exec(['/usr/bin/python3','-c',resource_audit('D3.5' if budget.execution.gpu_count else 'D3.1')],timeout=15))
        report['resource_enforcement']=shared.verify_resources(report['resources'],budget.execution)
        report['warmup']=await backend.execute_setup(['python3','/stage/runtime/warmup.py'],min(setup_seconds,1200))
        if report['warmup'].get('exit_code')!=0 or report['warmup'].get('cleanup_confirmed') is not True:raise RuntimeError('Construction stage warmup failed')
        report.update(ready=True,setup_wall_seconds=time.monotonic()-start,queue_wait_seconds=queue_wait_seconds(root))
        (root/'setup.json').write_text(json.dumps(report,indent=2)+'\n')
        backend._construction_spec=spec;backend._construction_allocation=budget;backend._construction_public=root/'public'
        backend._construction_binding=binding
        return backend,report
    try:return await asyncio.wait_for(setup(),setup_seconds+getattr(backend,'queue_seconds',0))
    except BaseException:
        report.update(ready=False,cleanup_confirmed=await backend.close(),setup_wall_seconds=time.monotonic()-start)
        (root/'setup.json').write_text(json.dumps(report,indent=2)+'\n');raise


async def run_stage(root,public,role,*,submission=None,job=None,capture=None,reference=None,accepted_receipt=None,
                    seconds=None,samples=1024,task_policy=None,visual_review=None,factory=KubernetesSandbox,setup_seconds=1200):
    """Run one isolated stage; controller handles opaque receipts, not scene semantics."""
    root=Path(root);spec=validate_contract(read_json(Path(public)/'scene_contract.json'))
    if role not in ('capture','judge'):raise ValueError('Use development adapter for coding')
    expected_binding=accepted_receipt.get('binding') if isinstance(accepted_receipt,dict) else None
    accepted_receipt=verify_bound_receipt(accepted_receipt,public)
    from caesrbench.tasks.d3_construction.evaluation_schedule import bind_public_schedule, capture_views
    supplied_schedule=(job or {}).get('evaluation_schedule') if role=='capture' else (task_policy or {}).get('evaluation_schedule')
    bind_public_schedule(public,spec,supplied_schedule)
    if role=='judge':
        from caesrbench.tasks.d3_construction.workshop_interior import bind_public_policy, is_interior
        bind_public_policy(public,spec,task_policy)
        if visual_review is not None and is_interior(spec):
            from caesrbench.tasks.d3_construction.interior_metrics import visual_checks
            # A malformed trusted review is an infrastructure error, not a
            # failed submission. Validate before entering the stage handler.
            visual_checks(visual_review,capture,spec)
    if role=='capture':capture_views(job)
    query=root.parent/(root.name+'-query');query.mkdir(parents=True,exist_ok=False)
    if role=='capture':
        receipt,_=inspect_package(submission,spec)
        if accepted_receipt is None or receipt!=accepted_receipt:raise ValueError('Accepted native receipt required')
        if job['contract']!=spec:raise ValueError('Capture/public contract mismatch')
        validate_queries(job['queries'],spec)
        (query/'job.json').write_text(json.dumps(dict(job,accepted_receipt=receipt),allow_nan=False))
        inputs={'submission':submission,'query':query}
    else:
        if accepted_receipt is None or reference is None or capture is None:raise ValueError('Judge requires receipt and paired captures')
        if type(samples) is not int or not 32<=samples<=8192:raise ValueError('Geometry sampling budget')
        (query/'policy.json').write_text(json.dumps(dict(samples=samples,contract=spec,task_metrics={} if task_policy is None else task_policy,visual_review=visual_review,accepted_receipt=accepted_receipt,canonical_rig_required=spec['canonical_rig'] is not None,contract_sha256=hashlib.sha256(json.dumps(spec,sort_keys=True,allow_nan=False).encode()).hexdigest())))
        inputs={'capture':capture,'reference':reference,'query':query}
    backend,setup=await prepare_stage(root,public,role,inputs=inputs,seconds=seconds,factory=factory,setup_seconds=setup_seconds,expected_binding=expected_binding)
    report={'role':role,'task_id':spec['task_id'],'status':'infrastructure_failed','benchmark_eligible':False,'setup':setup};timer=None
    try:
        result,timer=await shared.run_active(backend,['python3','/stage/runtime/stage_monitor.py',role],allocation(spec,role,seconds).active_seconds)
        report['execution']=result
        measurements=[line.removeprefix('D3_STAGE_RESOURCES=') for line in result.get('stderr','').splitlines()
                      if line.startswith('D3_STAGE_RESOURCES=')]
        if measurements:report['process_resources']=json.loads(measurements[-1])
        # Successful workload qualification needs measured peaks too. CPU-only
        # stages must not run the shared GPU-specific resource probe.
        from caesrbench.runtime.construction_resources import resource_audit
        try:
            report['final_resources']=json.loads(await backend._exec(
                ['/usr/bin/python3','-c',resource_audit('D3.5' if allocation(spec,role,seconds).execution.gpu_count else 'D3.1')],timeout=15))
        except Exception as error:
            report['final_resources']={'unavailable':type(error).__name__}
        if result.get('cleanup_confirmed') is not True:raise RuntimeError('Stage writers not stopped')
        if result.get('exit_code')!=0:report.update(shared.stage_failure(result,setup,report['final_resources'],untrusted_builder=role=='capture'))
        else:
            output='capture' if role=='capture' else 'results'
            report['artifact']=await asyncio.wait_for(backend.collect_directory(root/output,source=output,compressed=True),2400)
            report['status']='captured' if role=='capture' else 'evaluated'
            if role=='judge':report['diagnostics']=read_json(root/output/'report.json')
    except InvalidArtifact:
        report.update(status='submission_failed' if role=='capture' else 'infrastructure_failed',reason='invalid_stage_artifact')
    finally:
        try:report['cleanup_confirmed']=await backend.close()
        except Exception as error:report.update(cleanup_confirmed=False,cleanup_error=type(error).__name__)
        if timer:timer.cleaned();report['timing']=timer.report()
        if not report['cleanup_confirmed']:report['status']='infrastructure_failed'
        (root/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    return report
