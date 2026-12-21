"""Opt-in disposable-pod Blender GPU compatibility probe, not task acceptance.

Uses existing cluster access, creates one owned pod and always attempts cleanup.
No model calls, submitted code or publication. Optional reference scenes stay
inside the owned diagnostic pod and private archive. The legacy
memory-backed workspace is explicitly NOT the proposed D1.1 disk-backed profile.
"""
import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
import time
import uuid

from caesrbench.runtime.coding_controller import fixture_wheel
from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox

LAUNCHER='''import os
os.makedirs('/work/cuda-cache',exist_ok=True)
os.environ.update(CUDA_CACHE_DISABLE='0',CUDA_CACHE_PATH='/work/cuda-cache',
                  CUDA_CACHE_MAXSIZE='4294967296')
os.execv('/opt/blender/blender',['blender','--background','--factory-startup',
    '--disable-autoexec','--python-exit-code','2','--python','/public/interface/probe.py'])
'''

COMPARISON='''import bpy,json,time,sys,pathlib
sys.path.insert(0,'/public/interface')
from mesh_scene import parse_capture
from mesh_renderer import load_scene,render_camera
from png import decode_rgb_png
capture=parse_capture(pathlib.Path('/public/interface/capture.json').read_bytes(),
                      ['image_%02d'%i for i in range(6)])
scene=load_scene(capture)
camera=capture['cameras'][2]
results={}
images={}
for name,device in [('cpu','CPU'),('cuda_first','CUDA'),('cuda_repeat','CUDA')]:
    path=pathlib.Path('/work')/(name+'.png')
    started=time.monotonic()
    render_camera(scene,camera,path,device=device)
    results[name]=time.monotonic()-started
    images[name]=decode_rgb_png(path.read_bytes())
    print('CAESRBENCH_MATCHED_PHASE='+json.dumps({'phase':name,'seconds':results[name]}),flush=True)
reference=images['cpu'].pixels
errors={name:sum(abs(a-b) for a,b in zip(reference,image.pixels))/(len(reference)*255)
        for name,image in images.items() if name!='cpu'}
print('CAESRBENCH_COMPARISON='+json.dumps({'seconds':results,'mean_absolute_rgb':errors,
    'resolution':[512,512],'samples':64,'denoising':False,'same_camera':camera['id']}),flush=True)
'''

FRESH_LAUNCHER='''import os
os.environ.update(CUDA_CACHE_DISABLE='0',CUDA_CACHE_PATH='/work/cuda-cache',
                  CUDA_CACHE_MAXSIZE='4294967296')
os.execv('/opt/blender/blender',['blender','--background','--factory-startup',
    '--disable-autoexec','--python-exit-code','2','--python','/public/interface/compare.py'])
'''

PROBE='''import bpy,json,time,os,pathlib,resource
print('CAESRBENCH_CACHE_CONFIG='+json.dumps({'environment':{k:os.environ.get(k) for k in
    ('CUDA_CACHE_DISABLE','CUDA_CACHE_PATH','CUDA_CACHE_MAXSIZE')},
    'file_limit':resource.getrlimit(resource.RLIMIT_FSIZE)}),flush=True)
prefs=bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type='CUDA'
prefs.get_devices()
devices=[{'name':d.name,'type':d.type,'id':d.id} for d in prefs.devices]
gpus=[d for d in prefs.devices if d.type=='CUDA']
expected_gpu_count=globals().get('EXPECTED_GPU_COUNT',1)
if len(gpus)!=expected_gpu_count or any('H100' not in d.name for d in gpus):
    raise RuntimeError('Expected '+str(expected_gpu_count)+' CUDA H100 devices: '+json.dumps(devices))
for d in prefs.devices:d.use=d.type=='CUDA'
print('CAESRBENCH_GPU_DEVICES='+json.dumps(devices),flush=True)
s=bpy.context.scene
s.render.engine='CYCLES'
s.cycles.device='GPU'
s.cycles.samples=8
s.cycles.use_denoising=False
s.render.threads_mode='FIXED'
s.render.threads=globals().get('EXPECTED_CPU_THREADS',4)
s.render.resolution_x=s.render.resolution_y=64
s.render.resolution_percentage=100
t=time.monotonic()
assert bpy.ops.render.render()=={'FINISHED'}
cold=time.monotonic()-t
def cache_inventory():
    return [{'path':str(p.relative_to('/work/cuda-cache')),'bytes':p.stat().st_size}
        for p in pathlib.Path('/work/cuda-cache').rglob('*') if p.is_file()]
print('CAESRBENCH_COLD_RESULT='+json.dumps({'seconds':cold,'cache':cache_inventory()}),flush=True)
t=time.monotonic()
assert bpy.ops.render.render()=={'FINISHED'}
print('CAESRBENCH_GPU_RESULT='+json.dumps({'blender':bpy.app.version_string,'devices':devices,'cold_render_seconds':cold,'warm_render_seconds':time.monotonic()-t,'cache':cache_inventory()}),flush=True)
'''


def comparison_passed(result):
    """Require both actual GPU measurements; an empty error map is not parity."""
    errors=result.get('mean_absolute_rgb',{})
    seconds=result.get('seconds',{})
    return (set(errors)=={'cuda_first','cuda_repeat'}
            and set(seconds)=={'cpu','cuda_first','cuda_repeat'}
            and all(type(v) in (int,float) and math.isfinite(v) and 0<=v<1/255
                    for v in errors.values())
            and all(type(v) in (int,float) and math.isfinite(v) and v>0
                    for v in seconds.values()))


async def run(output, *, cold_start_seconds=300, case=None, factory=KubernetesSandbox):
    if type(cold_start_seconds) is not int or not 1<=cold_start_seconds<=1800:
        raise ValueError('Probe watchdog must be 1..1800 seconds')
    root=Path(output)/uuid.uuid4().hex
    root.mkdir(parents=True,exist_ok=False)
    root.chmod(0o700)
    profile=ExecutionProfile(cpu_cores=4,memory_mib=32768,workspace_mib=16384,
                             gpu_count=1,command_wall_seconds=cold_start_seconds,
                             guest_processes=256,guest_open_files=1024,
                             guest_file_bytes=2*1024**3)
    sandbox=factory(root/'backend',phase_seconds=max(1200,cold_start_seconds+600),wheel=fixture_wheel(),profile=profile)
    report={'benchmark_eligible':False,'status':'infrastructure_failed','profile':profile.to_dict(),
            'scope':'Blender CUDA diagnostic; memory-backed scratch, not final D1.1 profile',
            'probe_sha256':hashlib.sha256(PROBE.encode()).hexdigest(),
            'launcher_sha256':hashlib.sha256(LAUNCHER.encode()).hexdigest()}
    begin=time.monotonic()
    try:
        report['runtime']=await sandbox.prepare()
        report['renderer']=await sandbox.provision_renderer()
        public={'interface/probe.py':PROBE.encode(),'interface/start_probe.py':LAUNCHER.encode()}
        if case is not None:
            from caesrbench.domains.mesh_scene import parse_capture
            capture=(Path(case)/'private/reference/capture.json').read_bytes()
            parse_capture(capture,['image_%02d'%i for i in range(6)])
            domains=Path(__file__).resolve().parents[1]/'domains'
            perception=Path(__file__).resolve().parents[1]/'perception'
            public.update({'interface/capture.json':capture,'interface/compare.py':COMPARISON.encode(),
                           'interface/compare_start.py':FRESH_LAUNCHER.encode()})
            for name in ('mesh_scene.py','mesh_renderer.py','camera_projection.py','scene_limits.py'):
                public['interface/'+name]=(domains/name).read_bytes()
            # Stage the standard-library PNG codec without any task/generator imports.
            public['interface/png.py']=(perception/'png.py').read_bytes().replace(
                b'from .evidence import RGBImage',b'from evidence import RGBImage')
            public['interface/evidence.py']=(perception/'evidence.py').read_bytes()
            report['capture_sha256']=hashlib.sha256(capture).hexdigest()
        await sandbox.provision_public(public)
        response=await sandbox.execute(['python3','/public/interface/start_probe.py'],cold_start_seconds)
        report['execution']=response
        lines=[line for line in response.get('stdout','').splitlines() if line.startswith('CAESRBENCH_GPU_RESULT=')]
        if response.get('exit_code')==0 and response.get('cleanup_confirmed') is True and len(lines)==1:
            report['gpu']=json.loads(lines[0].split('=',1)[1])
            report['status']='gpu_smoke_passed'
            if case is not None:
                compared=await sandbox.execute(['python3','/public/interface/compare_start.py'],300)
                report['comparison_execution']=compared
                summaries=[line for line in compared.get('stdout','').splitlines()
                           if line.startswith('CAESRBENCH_COMPARISON=')]
                if compared.get('exit_code')==0 and compared.get('cleanup_confirmed') is True and len(summaries)==1:
                    report['comparison']=json.loads(summaries[0].split('=',1)[1])
                    report['status']='matched_render_passed' if comparison_passed(
                        report['comparison']) else 'matched_parity_failed'
                else:
                    report['status']='matched_render_failed'
        else:
            report['status']='gpu_smoke_failed'
    except Exception as exc:
        # Details stay in private archive; never print credentials or raw API bodies.
        report['error_type']=type(exc).__name__
        report['error']=str(exc)[:2000]
        if sandbox.uid is not None:
            try:
                os_release=await sandbox._exec(
                    ['/usr/bin/python3','-c',"from pathlib import Path; print(Path('/etc/os-release').read_text())"],timeout=15)
                report['pod_os_release']=os_release.decode('utf-8',errors='replace') if isinstance(os_release,bytes) else os_release
            except Exception:
                report['pod_os_release']='unavailable'
    finally:
        try:
            report['cleanup_confirmed']=await sandbox.close()
        except Exception as exc:
            report['cleanup_confirmed']=False
            report['cleanup_error_type']=type(exc).__name__
        if report['cleanup_confirmed'] is not True:
            report['status']='cleanup_unconfirmed'
        report['total_seconds']=time.monotonic()-begin
        (root/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'archive':str(root),'status':report['status'],
                      'cleanup_confirmed':report['cleanup_confirmed']}))
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--output',default='artifacts/d1_1/gpu-probe')
    parser.add_argument('--cold-start-seconds',type=int,default=300,
                        help='Diagnostic watchdog only; does not change agent or grading budgets')
    parser.add_argument('--case',help='Optional private case for matched CPU/CUDA comparison in a fresh process')
    args=parser.parse_args()
    if not args.execute:
        parser.error('--execute is required to create a disposable GPU pod')
    asyncio.run(run(args.output,cold_start_seconds=args.cold_start_seconds,case=args.case))


if __name__=='__main__':
    main()
