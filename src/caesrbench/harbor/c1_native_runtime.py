"""Versioned offline Blender/scientific inputs for native D1 and D3 stages.

This recipe does not seal the outer OS/driver or certify resource containment.
Original task sources remain exclusively in the authenticated task binding.
"""
from pathlib import Path
import hashlib
import shutil

from .schema import ContractError, FileIdentity, canonical_bytes

KIND = 'harbor-c1-offline-provisioning-v1'
TASKS = tuple(f'D{family}.{index}' for family in (1, 3) for index in range(1, 6))
SITE_CUSTOMIZE_BASE = b'''# install the apport exception handler if available
try:
    import apport_python_hook
except ImportError:
    pass
else:
    apport_python_hook.install()
'''
SITE_CUSTOMIZE = SITE_CUSTOMIZE_BASE+b'import sys\nif "/opt/vendor" not in sys.path: sys.path.append("/opt/vendor")\n'
CPU_WARMUP = '''import sys,resource,json,numpy,scipy,PIL
assert sys.version_info[:2]==(3,10)
assert (numpy.__version__,scipy.__version__,PIL.__version__)==('1.26.4','1.15.3','11.3.0')
assert resource.getrlimit(resource.RLIMIT_NOFILE)==(1024,1024)
assert resource.getrlimit(resource.RLIMIT_FSIZE)==(68719476736,68719476736)
import subprocess
subprocess.run(['/usr/bin/python3','-I','-B','-c','import numpy,scipy,PIL,fcl; assert numpy.__version__=="1.26.4" and scipy.__version__=="1.15.3" and PIL.__version__=="11.3.0" and fcl.__version__=="0.7.0.11"'],check=True,timeout=30)
print('CAESRBENCH_CPU_RESULT='+json.dumps(dict(numpy=numpy.__version__,scipy=scipy.__version__,pillow=PIL.__version__,isolated_numeric_abi='cp310')))
'''


def assets(task_id):
    if task_id not in TASKS: raise ContractError('Unsupported native C1 task')
    from .d2_native_runtime import assets as original
    return original('D2.2' if task_id.startswith('D3.') else 'D2.3')


def stage_profile(stage):
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    r=stage.data['resources']
    if (any(type(r.get(k)) is not int for k in ('cpu_request','cpu_limit','memory_request_mib',
            'memory_limit_mib','gpu_count','runtime_mib','workspace_mib'))
            or r['cpu_request']!=r['cpu_limit'] or r['memory_request_mib']!=r['memory_limit_mib']
            or r['gpu_count'] not in (0,1,2)
            or (r['gpu_count'] and r.get('gpu_types')!=['H100 80GB'])):
        raise ContractError('Exact original C1 CPU/RAM/zero, one or two H100 profile required')
    return ExecutionProfile(cpu_cores=r['cpu_limit'],memory_mib=r['memory_limit_mib'],
        gpu_count=r['gpu_count'],workspace_mib=r['workspace_mib'],runtime_storage_mib=r['runtime_mib'],
        workspace_medium='Disk',command_wall_seconds=stage.data['active_seconds'],guest_processes=256,
        guest_open_files=1024,guest_file_bytes=r['workspace_mib']*1024**2,
        guest_shm_mib=1024,cuda_cache_mib=4096 if r['gpu_count'] else 0)


def provisioning(profile):
    from caesrbench.runtime.d1_1_stages import WARMUP
    from caesrbench.runtime.d1_1_gpu_probe import PROBE
    from caesrbench.runtime.probes import scientific_runtime, blender_runtime, session_worker
    from caesrbench.runtime.d2_reconstruction_stages import FCL_WHEEL
    scientific=Path(scientific_runtime.__file__).read_bytes()
    if profile.task_id.startswith('D3.'):
        marker=b"if __name__ == '__main__':"
        if scientific.count(marker)!=1:raise ContractError('Original scientific installer changed')
        scientific=scientific.replace(marker,('WHEELS += '+repr((FCL_WHEEL,))+'\n\n').encode()+marker)
    scientific += b'\nif __name__ == "__main__":\n import shutil\n runtime_root=Path("/runtime" if os.environ.get("CAESRBENCH_RUNTIME_VOLUME")=="1" else "/workspace/session/rootfs")\n shutil.rmtree(runtime_root/"public/wheels",ignore_errors=True)\n (runtime_root/"usr/bin/caesrbench-scene").unlink(missing_ok=True)\n'
    payload={'scientific_runtime.py':scientific,
        'offline_renderer.py':Path(blender_runtime.__file__).read_bytes(),
        'offline_install.py':Path(__file__).with_name('d2_native_install.py').read_bytes(),
        'c1_worker.py':Path(__file__).with_name('c1_native_worker.py').read_bytes(),
        'session_worker.py':Path(session_worker.__file__).read_bytes(),
        'sitecustomize.py':SITE_CUSTOMIZE}
    stages={}
    for stage in profile.stages:
        if stage.stage_id!='build' and not stage.stage_id.startswith(('judge','capture_')):continue
        p=stage_profile(stage);prefix='stages/'+stage.stage_id+'/'
        warmup=WARMUP.replace('2147483648',str(p.guest_file_bytes)) if p.gpu_count else CPU_WARMUP
        payload[prefix+'warmup.py']=warmup.encode()
        if p.gpu_count:
            payload[prefix+'warmup_blender.py']=(f'EXPECTED_GPU_COUNT={p.gpu_count}\nEXPECTED_CPU_THREADS={p.cpu_cores}\n'+PROBE+
                "\nimport scipy,PIL\nassert bpy.app.version_string.startswith('4.5.3')\nassert scipy.__version__=='1.15.3' and PIL.__version__=='11.3.0'\n").encode()
        stages[stage.stage_id]=p.to_dict()
    return payload,stages


def prepare_c1_runtime(destination,profile,*,asset_cache):
    from .artifact_backend import RuntimeBundle, _plain, _sha
    catalogue=assets(profile.task_id);cache=_plain(asset_cache)
    for sha,row in catalogue.items():
        FileIdentity(sha,sha).verify(cache)
        if (cache/sha).stat().st_size>row['max_bytes']:raise ContractError('Oversized offline asset')
    payload,stages=provisioning(profile)
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False)
    for name,raw in payload.items():
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
    (root/'assets').mkdir()
    for sha in catalogue:shutil.copyfile(cache/sha,root/'assets'/sha)
    from caesrbench.runtime.probes import blender_runtime
    manifest=dict(kind=KIND,task_id=profile.task_id,profile_sha256=profile.sha256,stages=stages,
        blender_version='4.5.3',blender_archive_sha256=blender_runtime.ARCHIVE_SHA256,
        assets=catalogue,files={str(p.relative_to(root)):_sha(p) for p in root.rglob('*') if p.is_file()},
        provisioning_files=sorted(payload),qualified=False,os_and_gpu_driver_sealed=False,
        projection_schema='harbor-c1-workspace-inputs-v1',terminal_python='cp310',blender_python='cp311',
        sitecustomize_preimage_sha256=hashlib.sha256(SITE_CUSTOMIZE_BASE).hexdigest(),
        isolated_python_vendor='runtime-owned sitecustomize.py; original -I retained',
        provisioning_network='offline exact URL allowlist; no download fallback')
    path=root/'runtime_manifest.json';path.write_bytes(canonical_bytes(manifest)+b'\n')
    bundle=RuntimeBundle(root,FileIdentity(path.name,_sha(path)),KIND);bundle.verify();return bundle


def validate_manifest(data):
    if (data.get('kind')!=KIND or data.get('task_id') not in TASKS or data.get('blender_version')!='4.5.3'
            or data.get('assets')!=assets(data['task_id']) or data.get('qualified') is not False
            or data.get('sitecustomize_preimage_sha256')!=hashlib.sha256(SITE_CUSTOMIZE_BASE).hexdigest()
            or data.get('projection_schema')!='harbor-c1-workspace-inputs-v1'):
        raise ContractError('Invalid native C1 provisioning identity')
    from .registry import load_profiles
    profile=load_profiles(revision='round2')[data['task_id']]
    payload,stages=provisioning(profile)
    expected={name:hashlib.sha256(raw).hexdigest() for name,raw in payload.items()}
    expected.update({'assets/'+sha:sha for sha in data['assets']})
    if (data.get('profile_sha256')!=profile.sha256 or data.get('stages')!=stages
            or data.get('files')!=expected or data.get('provisioning_files')!=sorted(payload)):
        raise ContractError('Native C1 runtime differs from exact original profile/provisioner sources')


if __name__=='__main__':
    import argparse,json
    p=argparse.ArgumentParser();p.add_argument('--task',required=True,choices=TASKS)
    p.add_argument('--cache',required=True);p.add_argument('--output',required=True);a=p.parse_args()
    from .registry import load_profiles
    print(json.dumps(prepare_c1_runtime(a.output,load_profiles(revision='round2')[a.task],asset_cache=a.cache).identity))
