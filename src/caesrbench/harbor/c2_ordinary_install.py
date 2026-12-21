"""Trusted pod-side ordinary-C2 installer; all transfers enter monitored work."""


def linker_programs():
    """Read the original pinned stdlib programs without importing task solvers.

    The surrounding D43 controller module imports D4.1 numerical validators.
    Only its two literal installer programs belong in this controller closure;
    the complete installed source identity is bound by OrdinaryFactory/runtime.
    """
    import ast
    from pathlib import Path
    from .schema import ContractError
    path=Path(__file__).resolve().parents[1]/'tasks/d4_3_cloth/cluster_backend.py'
    tree=ast.parse(path.read_bytes());result={}
    for node in tree.body:
        if not isinstance(node,ast.Assign):continue
        for target in node.targets:
            if isinstance(target,ast.Name) and target.id in ('LINKER_CLOSURE','CUDA_LINKER_ALIASES'):
                if target.id in result:raise ContractError('Duplicate original linker program')
                value=ast.literal_eval(node.value)
                if not isinstance(value,str):raise ContractError('Original linker program must remain a literal')
                result[target.id]=value
    if set(result)!={'LINKER_CLOSURE','CUDA_LINKER_ALIASES'}:raise ContractError('Missing original linker programs')
    return result['LINKER_CLOSURE'],result['CUDA_LINKER_ALIASES']

INSTALL=r'''
import hashlib,json,pathlib,re,shutil,sys
bundle,expected,root,stage=sys.argv[1:];bundle=pathlib.Path(bundle);root=pathlib.Path(root);base=pathlib.Path('/workspace/session')
if stage not in ('execution','judge'):raise ValueError('Exact native stage required')
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  while b:=f.read(8388608):h.update(b)
 return h.hexdigest()
def safe(p):
 if any(a.is_symlink() for a in (p,*p.parents)):raise ValueError('Linked installer member')
 return p
if sha(bundle/'runtime_manifest.json')!=expected:raise ValueError('Runtime manifest changed')
m=json.loads((bundle/'runtime_manifest.json').read_bytes())
if m['schema'] not in ('harbor-c2-ordinary-diagnostic-v1','harbor-c2-ordinary-diagnostic-v1:harbor-d6-execution-20261109-v1','harbor-c2-ordinary-diagnostic-v1:d4-two-chain-v1'):raise ValueError('Unknown installer schema')
if (base/'ordinary-stage.json').exists():raise ValueError('Ordinary runtime already installed')
worker=safe(pathlib.Path('/workspace/worker.py'))
if sha(worker)!=m['files']['session_worker.py']['sha256']:raise ValueError('Original shared worker changed')
for name,row in m['files'].items():
 if name.startswith('/') or '..' in pathlib.PurePosixPath(name).parts:raise ValueError('Unsafe runtime member')
 p=safe(bundle/name)
 if not p.is_file() or p.stat().st_size!=row['bytes'] or sha(p)!=row['sha256']:raise ValueError('Runtime member drift')
 if name.startswith('rootfs/'):
  relative=name[len('rootfs/'):]
  if re.match(r'^(?:libcuda(?:\.|$)|libnvidia)',pathlib.Path(relative).name):raise ValueError('Controller driver forbidden')
  out=safe(root/relative)
 elif name.startswith('controller/'):
  if stage!='judge':continue
  out=safe(root/'opt/vendor'/name[len('controller/'):])
 else:continue
 out.parent.mkdir(parents=True,exist_ok=True)
 shutil.copyfile(p,out);out.chmod(row['mode'])
 if sha(out)!=row['sha256']:raise ValueError('Cross-volume runtime copy drift')
if stage=='execution' and (root/'opt/vendor/caesrbench').exists():raise ValueError('Trusted controller/scorer tree exposed to execution')
shutil.copyfile(bundle/'session_worker.py',base/'ordinary-session-worker.py')
shutil.copyfile(bundle/'ordinary_worker.py',worker)
task=m['task_id']
libs=['/opt/lib','/lib/x86_64-linux-gnu','/usr/lib/x86_64-linux-gnu']
if task=='D4.4':libs=['/opt/driver','/opt/cuda/lib64',*libs]
else:libs=[str(p.relative_to(root)) for p in sorted((root/'opt/python/lib/python3.12/site-packages/nvidia').glob('*/lib'))]+libs;libs=['/'+p if not p.startswith('/') else p for p in libs]
if task=='D6.4':libs.insert(0,'/opt/share/lib')
pythonpath='/public:/opt/packages:/opt/vendor' if task=='D4.4' else '/public:/public/sdk:/opt/vendor'
if task=='D6.4':pythonpath='/public:/opt/share:/opt/vendor'
threads='1' if task in ('D4.4','D6.3','D6.4') else str(json.loads((base/'profile.json').read_text())['cpu_cores'])
script='#!/bin/sh\nexport PYTHONHOME=/opt/python\nexport PYTHONPATH='+pythonpath+'\nexport LD_LIBRARY_PATH='+':'.join(libs)+'\nexport PATH=/public:/usr/bin:/bin:/opt/python/bin:/opt/cuda/bin\nexport OPENBLAS_NUM_THREADS='+threads+' OMP_NUM_THREADS='+threads+' MKL_NUM_THREADS='+threads+' NUMBA_NUM_THREADS='+threads+'\nexport NUMBA_CACHE_DIR=/work/.cache/numba TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor TRITON_CACHE_DIR=/work/.cache/triton TI_OFFLINE_CACHE_FILE_PATH=/work/.cache/taichi\nexport TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\nexec "$@"\n'
p=root/'usr/bin/ordinary-exec';p.write_text(script);p.chmod(0o755)
print(json.dumps(dict(method='stream-verified copy and destination hash, then staging deletion',stage_id=stage,controller_code_exposed=(stage=='judge'),original_manifest_sha256=m['source_manifest_sha256'],original_worker_sha256=m['files']['session_worker.py']['sha256'],launcher_sha256=sha(p),qualification_passed=False)))
'''

PUBLISH=r'''
import hashlib,json,pathlib,shutil,sys
root=pathlib.Path(sys.argv[1]);value=json.loads(sys.argv[2]);base=pathlib.Path('/workspace/session');source=base/'work/ordinary-input-staging'
if value.get('resource_revision') not in (None,'harbor-d6-execution-20261109-v1','d4-two-chain-v1'):raise ValueError('Unknown ordinary resource revision')
if value['stage_id'] not in ('execution','judge'):raise ValueError('Exact stage required')
value['input_storage']='runtime' if value['stage_id']=='execution' and value.get('resource_revision') is None else 'workspace'
destination=root/'harbor-inputs' if value['input_storage']=='runtime' else base/'ordinary-inputs'
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  while b:=f.read(8388608):h.update(b)
 return h.hexdigest()
if destination.exists() or (base/'ordinary-stage.json').exists():raise ValueError('Inputs already published')
actual={str(p.relative_to(source)) for p in source.rglob('*') if p.is_file()}
if any(p.is_symlink() for p in source.rglob('*')) or actual!=set(value['files']):raise ValueError('Input set drift')
for name,expected in value['files'].items():
 if sha(source/name)!=expected:raise ValueError('Input source drift')
if value['input_storage']=='runtime':
 shutil.copytree(source,destination)
 for name,expected in value['files'].items():
  if sha(destination/name)!=expected:raise ValueError('Cross-volume input copy drift')
 shutil.rmtree(source)
else:
 if source.stat().st_dev!=destination.parent.stat().st_dev:raise ValueError('Judge readonly input relocation requires one workspace volume')
 source.rename(destination)
for target in value['mounts']:
 p=root/target.lstrip('/')
 if any(a.is_symlink() for a in (p,*p.parents)):raise ValueError('Linked guest mount target')
 p.mkdir(parents=True,exist_ok=True)
revision=value.pop('resource_revision',None)
if revision not in (None,'harbor-d6-execution-20261109-v1','d4-two-chain-v1'):raise ValueError('Unknown ordinary resource revision')
schema={None:'harbor-c2-ordinary-inputs-v1','harbor-d6-execution-20261109-v1':'harbor-c2-ordinary-inputs-d6-20261109-v1','d4-two-chain-v1':'harbor-c2-ordinary-inputs-d4-two-chain-v1'}[revision]
value.pop('files');value.update(schema=schema,state='ready')
(base/'ordinary-stage.json').write_text(json.dumps(value))
(base/'public-provisioned.json').write_text(json.dumps(dict(kind=value['schema'],mounts=value['mounts'])))
print(json.dumps(dict(mounts=value['mounts'],input_storage=value['input_storage'],readonly=True,workspace_input_staging_removed=True)))
'''

PROBE="""import json,sys,numpy,scipy
assert sys.version_info[:3]==(3,12,7)
assert numpy.__version__=='1.26.4' and scipy.__version__=='1.13.1'
from scipy.linalg import solve
assert numpy.allclose(solve([[2.,0.],[0.,3.]],[4.,9.]),[2.,3.])
print('CAESRBENCH_ORDINARY_C2='+json.dumps(dict(python=sys.version.split()[0],numpy=numpy.__version__,scipy=scipy.__version__,task_execution=False)))
"""
