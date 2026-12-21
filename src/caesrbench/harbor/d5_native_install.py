"""D5-specific environment atop the existing verified cross-volume installer."""
from .c2_ordinary_install import INSTALL as ORDINARY_INSTALL,PUBLISH,linker_programs
from .d5_native_runtime import VERSION,D53_VERSION,D53_DEVICE_POLICY
from .schema import ContractError


ENVIRONMENT=r'''
task=m['task_id']
if task not in ('D5.1','D5.3'):raise ValueError('Exact original D5 environment required')
shutil.copyfile(bundle/'ordinary_worker.py',base/'d5-ordinary-worker.py')
shutil.copyfile(bundle/'d5_worker.py',worker)
if task=='D5.3' and m['schema']=='harbor-d53-ordinary-native-v2':
 if m.get('device_policy')!='harbor-d53-assigned-gpu-v2':raise ValueError('Missing D5.3 target device policy')
 shutil.copyfile(bundle/'d5_worker.py',base/'d53-legacy-worker.py')
 shutil.copyfile(bundle/'d53_worker.py',worker)
if task=='D5.3':
 if sha(bundle/'source_manifest.json')!='666b31c85947c2de33cb5cde64f89b8666ab04ae43b7e7d704aba8ff72f1c692':raise ValueError('Original D5.3 release descriptor changed')
 source=json.loads((bundle/'source_manifest.json').read_bytes())
 extra={n[len('runtime/extra/'):]:v for n,v in source.items() if n.startswith('runtime/extra/')}
 raw=json.dumps(extra,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
 if hashlib.sha256(raw).hexdigest()!='6eeb225b4de38abfbe39c22083c6517a36ed987d08c3a8fabdd28c0d671f5b9d':raise ValueError('Original D5.3 extra inventory changed')
 with (base/'d53-extra-files.json').open('xb') as stream:stream.write(raw)
 (base/'d53-extra-files.json').chmod(0o444)
 libs=['/opt/lib','/opt/share/lib'];pythonpath='/public:/opt/share:/opt/vendor';threads='1'
 pythonhome='unset PYTHONHOME\n';path='/usr/bin:/bin';numba='/work/.numba'
 threadenv='export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1\nunset MKL_NUM_THREADS NUMBA_NUM_THREADS\n'
 cacheenv='unset TORCHINDUCTOR_CACHE_DIR TRITON_CACHE_DIR TI_OFFLINE_CACHE_FILE_PATH TRITON_LIBCUDA_PATH\n'
else:
 libs=['/'+str(p.relative_to(root)) for p in sorted((root/'opt/python/lib/python3.12/site-packages/nvidia').glob('*/lib'))]
 libs+=['/opt/lib','/lib/x86_64-linux-gnu','/usr/lib/x86_64-linux-gnu']
 pythonpath='/public:/public/sdk:/opt/vendor';threads=str(json.loads((base/'profile.json').read_text())['cpu_cores'])
 pythonhome='export PYTHONHOME=/opt/python\n';path='/public:/usr/bin:/bin:/opt/python/bin:/opt/cuda/bin';numba='/work/.cache/numba'
 threadenv='export OPENBLAS_NUM_THREADS='+threads+' OMP_NUM_THREADS='+threads+' MKL_NUM_THREADS='+threads+' NUMBA_NUM_THREADS='+threads+'\n'
 cacheenv='export TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor TRITON_CACHE_DIR=/work/.cache/triton TI_OFFLINE_CACHE_FILE_PATH=/work/.cache/taichi TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\n'
script='#!/bin/sh\n'+pythonhome+'export PYTHONPATH='+pythonpath+'\nexport LD_LIBRARY_PATH='+':'.join(libs)+'\nexport PATH='+path+'\n'+threadenv+'export PYTHONDONTWRITEBYTECODE=1 NUMBA_CACHE_DIR='+numba+'\n'+cacheenv+'exec "$@"\n'
p=root/'usr/bin/ordinary-exec';p.write_text(script);p.chmod(0o755)
print(json.dumps(dict(method='verified stream and cross-volume source/destination hashes',task_id=task,
 stage_id=stage,controller_code_exposed=False,original_manifest_sha256=m['source_manifest_sha256'],
 original_worker_sha256=m['files']['session_worker.py']['sha256'],launcher_sha256=sha(p),
 original_guest_gpu_devices=0 if task=='D5.3' else 1,
 target_guest_gpu_devices=1 if m['schema']=='harbor-d53-ordinary-native-v2' else 0 if task=='D5.3' else 1,
 device_policy=m.get('device_policy','historical-v1'),outer_gpu_reservation=1,qualification_passed=False)))
'''


def installer_program():
    """Reuse only the exact shared copy verifier; fail if its preimage changes."""
    schema="if m['schema']!='harbor-c2-ordinary-diagnostic-v1':raise ValueError('Unknown installer schema')"
    private=" elif name.startswith('controller/'):\n  if stage!='judge':continue\n  out=safe(root/'opt/vendor'/name[len('controller/'):])"
    marker="task=m['task_id']\n"
    if any(ORDINARY_INSTALL.count(value)!=1 for value in (schema,private,marker)):
        raise ContractError('Original ordinary installer preimage changed; review D5 derivation')
    program=ORDINARY_INSTALL.replace(schema,"if m['schema'] not in ('"+VERSION+"','"+D53_VERSION+"') or m['schema']=='"+D53_VERSION+"' and m['task_id']!='D5.3':raise ValueError('Unknown D5 installer schema')")
    program=program.replace(private," elif name.startswith('controller/'):\n  continue")
    return program.split(marker,1)[0]+ENVIRONMENT


PROBE=r'''import json,os,pathlib,sys,numpy,scipy
assert sys.version_info[:3]==(3,12,7)
assert numpy.__version__=='1.26.4' and scipy.__version__=='1.13.1'
assert pathlib.Path('/public/TASK.md').is_file()
assert not pathlib.Path('/workspace/worker.py').exists()
from scipy.linalg import solve
assert numpy.allclose(solve([[2.,0.],[0.,3.]],[4.,9.]),[2.,3.])
print('CAESRBENCH_D5_NATIVE='+json.dumps(dict(python=sys.version.split()[0],numpy=numpy.__version__,
 scipy=scipy.__version__,gpu_devices=sorted(p.name for p in pathlib.Path('/dev').glob('nvidia*')),
 task_execution=False,qualification_passed=False)))
'''


def probe_program(task,*,target_gpu=False):
    if task not in ('D5.1','D5.3'):raise ContractError('Exact D5 setup probe required')
    extra="\nassert not list(pathlib.Path('/dev').glob('nvidia*'))\nimport PIL.Image\nassert os.environ['OPENBLAS_NUM_THREADS']=='1'\n" if task=='D5.3' else ''
    if target_gpu:
        if task!='D5.3':raise ContractError('Only D5.3 uses the explicit v2 target probe')
        extra=extra.replace("assert not list(pathlib.Path('/dev').glob('nvidia*'))","assert pathlib.Path('/dev/nvidiactl').exists() and pathlib.Path('/dev/nvidia-uvm').exists()\nassert len([p for p in pathlib.Path('/dev').glob('nvidia*') if p.name[6:].isdigit()])==1")
    return PROBE+extra
