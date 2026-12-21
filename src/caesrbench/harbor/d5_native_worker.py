"""Standalone D5 wrapper: original D5.3 guest has no GPU device bindings.

Use the existing trusted worker's device-denial request, while retaining the
original outer allocation, audits, deadline and assigned-GPU cleanup.
"""
import importlib.util
import hashlib
import json
import stat
from pathlib import Path

BASE=Path('/workspace/session')
EXTRA_INVENTORY_SHA256='6eeb225b4de38abfbe39c22083c6517a36ed987d08c3a8fabdd28c0d671f5b9d'
PUBLIC={'D5.1':'tasks/D5.1/package/public','D5.3':'tasks/D5.3/public'}


def extra_mount(base,runtime):
    source=runtime/'opt/d53-extra';descriptor=base/'d53-extra-files.json'
    if any(p.is_symlink() for path in (source,descriptor) for p in (path,*path.parents)):
        raise ValueError('Linked D5.3 extra inventory or root')
    descriptor_info=descriptor.stat()
    if not stat.S_ISREG(descriptor_info.st_mode) or descriptor_info.st_nlink!=1 or descriptor_info.st_size>1024**2:
        raise ValueError('D5.3 extra inventory metadata protection')
    files=json.loads(descriptor.read_bytes())
    raw=json.dumps(files,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest()!=EXTRA_INVENTORY_SHA256:
        raise ValueError('D5.3 extra inventory differs from original release')
    expected_dirs={str(p) for name in files for p in Path(name).parents if str(p)!='.'}
    actual={};directories=set()
    for path in source.rglob('*'):
        if path.is_symlink():raise ValueError('Linked D5.3 extra member')
        row=path.stat();name=path.relative_to(source).as_posix()
        if stat.S_ISDIR(row.st_mode):directories.add(name);continue
        if not stat.S_ISREG(row.st_mode) or row.st_nlink!=1:raise ValueError('D5.3 extra member must be independently regular')
        actual[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    if actual!=files or directories!=expected_dirs:raise ValueError('D5.3 extra bytes or directory inventory changed')
    return dict(destination='/opt/share',type='bind',source=str(source),options=['rbind','ro','nosuid','nodev'])


def stage_mounts(ordinary,*,base=BASE,runtime=Path('/runtime')):
    value=ordinary.config();task=value['task_id']
    if task not in PUBLIC:raise ValueError('Exact D5 public namespace required')
    mounts=ordinary.stage_mounts()
    package=[row for row in mounts if row['destination']=='/package']
    if len(package)!=1 or any(row['destination'] in ('/public','/opt/share') for row in mounts):
        raise ValueError('Exact D5 package/public mount declaration required')
    source=Path(package[0]['source'])/PUBLIC[task]
    if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):
        raise ValueError('Missing or linked original D5 public projection')
    mounts.append(dict(destination='/public',type='bind',source=str(source),
        options=['rbind','ro','nosuid','nodev']))
    if task=='D5.3':mounts.append(extra_mount(base,runtime))
    return sorted(mounts,key=lambda row:len(Path(row['destination']).parts))


def execute(worker,ordinary,request):
    value=ordinary.config()
    if value['task_id'] not in ('D5.1','D5.3') or value['stage_id'] not in ('execution','judge'):
        raise ValueError('Exact ordinary D5 task/stage required')
    profile=worker.execution_profile()
    if profile.gpu_count!=1:raise ValueError('Original D5 outer H100 reservation changed')
    exposed=value['task_id']=='D5.1'
    if 'gpu_devices' in request and request['gpu_devices'] is not exposed:
        raise ValueError('Original D5 guest device view cannot be overridden')
    result=ordinary.execute(worker,dict(request,gpu_devices=exposed))
    result['d5_guest_namespace']=dict(task_id=value['task_id'],outer_gpu_reserved=1,
        guest_gpu_devices_exposed=0 if value['task_id']=='D5.3' else 1,
        original_activity_deadline_unchanged=True,qualification_passed=False)
    return result


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def main():
    ordinary=load('d5_original_ordinary_worker',BASE/'d5-ordinary-worker.py')
    worker=load('d5_original_session_worker',BASE/'ordinary-session-worker.py')
    worker.__file__='/workspace/worker.py';worker.harbor_stage_mounts=lambda:stage_mounts(ordinary)
    worker._ordinary_original_execute=worker.execute
    worker.execute=lambda request:execute(worker,ordinary,request)
    worker.main()


if __name__=='__main__':main()
