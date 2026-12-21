"""Admission of a new D6 release; receipts bind code, inputs, runtime and evidence."""
import hashlib
import json
import sys
import numpy as np
from pathlib import Path
from .errors import InfrastructureError
from .evaluation import file_hash

RECEIPT = 'MAINTENANCE_READY.json'

def tree(root):
    root=Path(root); result={}
    if not root.is_dir():raise InfrastructureError('Missing admission tree: '+str(root))
    for path in sorted(root.rglob('*')):
        if '__pycache__' in path.parts or path.suffix=='.pyc':continue
        name=path.relative_to(root).as_posix()
        if path.is_symlink():result[name]={'symlink':str(path.readlink())}
        elif path.is_file():result[name]=file_hash(path)
    if not result:raise InfrastructureError('Empty admission tree: '+str(root))
    return result

def judge_runtime():
    package=Path(np.__file__).parent
    native={p.relative_to(package).as_posix():file_hash(p) for p in sorted(package.rglob('*.so'))}
    libraries=package.parent/'numpy.libs'
    if libraries.is_dir():
        native.update({'numpy.libs/'+p.name:file_hash(p) for p in sorted(libraries.iterdir()) if p.is_file()})
    return dict(python=sys.version,executable_sha256=file_hash(sys.executable),numpy=np.__version__,native_libraries=native)


def routing(root):
    return {p.name:str(p.readlink()) for p in Path(root).iterdir() if p.is_symlink()}


def verify(base,source_root=None,*,receipt_name=RECEIPT,diagnostic=True):
    if receipt_name not in (RECEIPT,'METRIC_READY.json'):raise ValueError('Unknown admission kind')
    base=Path(base); p=json.loads((base/receipt_name).read_text())
    if p.get('schema')=='c2-technical-admission-2':
        from caesrbench.tasks.c2_common.admission import validate
        identity=p['identity']
        if identity.get('task')=='D6.1':
            from caesrbench.tasks.c2_common.contract import source_identity
            runtime=Path(json.loads((base/'interface_runtime.json').read_text())['runtime'])
            if not runtime.is_absolute():runtime=(base/runtime).resolve()
            return validate(p,source_identity(base,runtime),diagnostic=diagnostic)
        selected=source_root or identity['controller']
        return validate(p,technical_identity(base,selected,task=identity['task_id']),diagnostic=diagnostic)
    if p.get('schema_version')!=1 or not p.get('passed') or p.get('model_calls')!=0:
        raise InfrastructureError('Incomplete model-free admission')
    if source_root is not None and Path(p['source_root']).resolve()!=Path(source_root).resolve():
        raise InfrastructureError('Use the admitted controller: '+p['source_root'])
    if judge_runtime()!=p['judge_runtime']:
        raise InfrastructureError('Qualified host scoring runtime changed')
    if routing(p['source_root'])!=p['controller_routing']:
        raise InfrastructureError('Admitted controller routing changed')
    if 'package_routing' in p and routing(base)!=p['package_routing']:
        raise InfrastructureError('Admitted package routing changed')
    for label,group in p['trees'].items():
        if tree(group['root'])!=group['files']:raise InfrastructureError('Admission tree changed: '+label)
    for name,digest in p['evidence'].items():
        if file_hash(name)!=digest:raise InfrastructureError('Admission evidence changed: '+name)
    from .budget import validate_public_budget
    validate_public_budget(Path(p['public']))
    return p

def issue(base,*,task,source_root,public,trees,evidence,scope,receipt_name=RECEIPT):
    """Called only after explicit checks pass; never substitutes for running them."""
    if receipt_name not in (RECEIPT,'METRIC_READY.json'):raise ValueError('Unknown admission kind')
    base=Path(base);target=base/receipt_name
    if target.exists():raise FileExistsError(target)
    if not evidence:raise ValueError('Fresh verification evidence required')
    p=dict(schema_version=1,task_id=task,passed=True,model_calls=0,judge_runtime=judge_runtime(),
        admission_kind='metric_only' if receipt_name=='METRIC_READY.json' else 'maintenance',
        source_root=str(Path(source_root).resolve()),controller_routing=routing(source_root),package_routing=routing(base),public=str(Path(public).resolve()),scope=scope,
        trees={k:dict(root=str(Path(v).resolve()),files=tree(v)) for k,v in trees.items()},
        evidence={str(Path(f).resolve()):file_hash(f) for f in evidence})
    target.write_text(json.dumps(p,indent=2)+'\n')
    verify(base,source_root,receipt_name=receipt_name)
    return p


def technical_identity(base,source_root,*,task):
    """Recompute selected immutable trees, excluding only the receipt itself."""
    import hashlib
    base=Path(base).resolve();source_root=Path(source_root).resolve()
    package=tree(base);package.pop(RECEIPT,None);package.pop('METRIC_READY.json',None)
    groups={'package':package}
    runtime_paths={}
    if (base/'runtime').is_dir():runtime_paths['native_runtime']=base/'runtime'
    if task=='D6.3':
        runtime_paths.update(native_runtime=source_root/'artifacts/d4_3/current/runtime',runtime_extra=source_root/'artifacts/d6_3/current/runtime_extra',renderer=source_root/'.cache/c05v-blender-final/rootfs/opt/blender',renderer_libraries=source_root/'.cache/c05v-blender-final/rootfs/lib/x86_64-linux-gnu')
    for label,path in runtime_paths.items():groups[label]=tree(path.resolve())
    for name in ('src','scripts'):
        groups['controller_'+name]=tree(source_root/name)
    return dict(task_id=task,package=str(base),controller=str(source_root),trees={name:hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest() for name,value in groups.items()},judge_runtime=judge_runtime())


def issue_technical(base,source_root,*,task,evidence):
    from caesrbench.tasks.c2_common.admission import issue as common_issue
    target=Path(base)/RECEIPT
    if target.exists():raise FileExistsError(target)
    result=common_issue(technical_identity(base,source_root,task=task),evidence)
    target.write_text(json.dumps(result,indent=2)+'\n');return result


def require_launch(base,source_root,*,diagnostic_seconds=None):
    """Every new native launcher distinguishes diagnostic and formal admission."""
    if diagnostic_seconds is not None and (type(diagnostic_seconds) is not int or not 1<=diagnostic_seconds<=900):
        raise ValueError('Diagnostic duration must be 1..900 seconds')
    base=Path(base)
    if (base/RECEIPT).is_file():
        return verify(base,source_root,diagnostic=diagnostic_seconds is not None)
    if diagnostic_seconds is None:
        raise InfrastructureError('Formal launch requires an explicit admitted receipt')
    # Historical diagnostic callers retain their existing verification.
    return None
