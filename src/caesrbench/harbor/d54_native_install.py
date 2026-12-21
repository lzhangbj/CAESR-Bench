"""Trusted D54 split-volume runtime relocation, usable with stdlib Python only.

All uploads enter the monitored support workspace. A complete pinned receipt
and byte inventory is checked before copying across volume boundaries; no link
or second writable staging alias survives successful setup. No process starts.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time


def _json(raw):
    def pairs(rows):
        value={}
        for key,item in rows:
            if key in value:raise ValueError('Duplicate D54 installer key')
            value[key]=item
        return value
    return json.loads(raw,object_pairs_hook=pairs)


def _plain(path):
    path=Path(path)
    if (not path.is_absolute() or path==Path('/') or path.resolve()!=path
            or any(p.is_symlink() for p in (path,*path.parents))):
        raise ValueError('Canonical unlinked D54 installation paths required')
    return path


def _relative(name):
    if (type(name) is not str or not name or '\\' in name or '\0' in name
            or name.startswith('/') or any(p in ('','.','..') for p in name.split('/'))):
        raise ValueError('Noncanonical D54 runtime member')
    return name


def _check(end):
    if time.monotonic()>=end:raise TimeoutError('Original D54 static setup deadline exceeded')


def _hash(path,end):
    _check(end);_plain(path);h=hashlib.sha256()
    with path.open('rb') as stream:
        before=os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('Linked/special D54 runtime file')
        while chunk:=stream.read(1024**2):_check(end);h.update(chunk)
        after=os.fstat(stream.fileno())
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns,before.st_mode,before.st_nlink)!=(
            after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns,after.st_mode,after.st_nlink):
        raise ValueError('D54 runtime changed during verification')
    return h.hexdigest()


def _verify(root,expected,end):
    _plain(root)
    if not root.is_dir() or set(expected)!={'files','directories','bytes','allocated_bytes'}:
        raise ValueError('Exact D54 runtime role inventory required')
    files=expected['files'];dirs=expected['directories']
    if type(files) is not dict or type(dirs) is not list or len(set(dirs))!=len(dirs):raise ValueError('D54 runtime inventory shape')
    for name in [*files,*dirs]:_relative(name)
    found_files=set();found_dirs=set();size=0;allocated=root.stat().st_blocks*512
    for base,directories,names in os.walk(root,followlinks=False):
        for name in directories+names:
            _check(end);path=Path(base)/name;relative=path.relative_to(root).as_posix();info=path.lstat()
            allocated+=max(info.st_size,info.st_blocks*512)
            if stat.S_ISDIR(info.st_mode):found_dirs.add(relative);continue
            row=files.get(relative)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or type(row) is not dict
                    or set(row)!={'sha256','mode','bytes'} or info.st_mode&0o222
                    or type(row['bytes']) is not int or row['bytes']<0 or type(row['mode']) is not int
                    or row['mode'] not in (0o444,0o445,0o454,0o455,0o544,0o545,0o554,0o555)
                    or stat.S_IMODE(info.st_mode)!=row['mode'] or info.st_size!=row['bytes']
                    or _hash(path,end)!=row['sha256']):
                raise ValueError('D54 complete installed bytes/mode/link inventory differs')
            found_files.add(relative);size+=info.st_size
    if found_files!=set(files) or found_dirs!=set(dirs) or size!=expected['bytes']:
        raise ValueError('D54 installed role omitted or added members')
    return dict(files=len(files),bytes=size,allocated_bytes=allocated)


def _copy_role(source,target,expected,end):
    if not target.is_dir() or any(target.iterdir()):raise ValueError('D54 target volume must be empty')
    for name in expected['directories']:_check(end);(target/name).mkdir(parents=True,exist_ok=True)
    for name,row in expected['files'].items():
        _check(end);origin=source/name;out=target/name
        with origin.open('rb') as incoming,out.open('xb') as destination:
            while chunk:=incoming.read(1024**2):_check(end);destination.write(chunk)
        out.chmod(row['mode'])
    return _verify(target,expected,end)


def _remove(path,end):
    _check(end)
    if path.is_symlink():raise ValueError('D54 staging alias appeared during removal')
    if path.is_dir():
        for child in path.iterdir():_remove(child,end)
        path.rmdir()
    else:path.unlink()


def install(stage,receipt_sha256,*,seconds,learner_target=Path('/stage/learner-runtime'),support_target=Path('/runtime')):
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=3600:
        raise ValueError('Explicit original D54 setup remainder required')
    end=time.monotonic()+seconds;stage=_plain(stage);targets={'learner':_plain(learner_target),'support':_plain(support_target)}
    paths=[stage,*targets.values()]
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(paths) for b in paths[i+1:]):
        raise ValueError('D54 runtime staging/role destinations overlap')
    if {p.name for p in stage.iterdir()}!={'learner','support','runtime.json'}:
        raise ValueError('Exact D54 uploaded runtime inventory required')
    receipt_path=stage/'runtime.json'
    if receipt_path.stat().st_size>64*1024**2 or _hash(receipt_path,end)!=receipt_sha256:
        raise ValueError('Pinned D54 role-runtime receipt differs')
    receipt=_json(receipt_path.read_bytes())
    extra={'learner_validation'} if receipt.get('schema')=='harbor-d54-role-runtime-v2' else set()
    if (set(receipt)!={'schema','policy','partition','roles','capacity'}|extra
            or receipt['schema'] not in ('harbor-d54-role-runtime-v1','harbor-d54-role-runtime-v2')
            or set(receipt['roles'])!={'learner','support'} or receipt['partition'].get('schema')!='harbor-d54-split-pod-v2'
            or receipt['partition'].get('learner_control_mib')!=256):
        raise ValueError('D54 explicit split-v2 runtime descriptor required')
    limits=receipt['capacity']['runtime_limits_bytes'];measured={}
    for role,target in targets.items():
        original=_verify(stage/role,receipt['roles'][role],end)
        if type(limits.get(role)) is not int or limits[role]<=0 or original['allocated_bytes']>limits[role]:
            raise ValueError('D54 staging allocation exceeds bound role runtime capacity')
        measured[role]=_copy_role(stage/role,target,receipt['roles'][role],end)
        if measured[role]['allocated_bytes']>limits[role]:raise ValueError('D54 target volume allocation exceeds bound role capacity')
        _verify(stage/role,receipt['roles'][role],end)
    if _hash(receipt_path,end)!=receipt_sha256:raise ValueError('D54 runtime receipt changed during relocation')
    _remove(stage,end)
    if stage.exists():raise ValueError('D54 setup staging alias survived')
    return dict(schema='harbor-d54-runtime-relocation-v1',runtime_receipt_sha256=receipt_sha256,roles=measured,
        staging_alias_removed=True,independent_role_copies=True,activity_started=False,
        measurement='target allocated file/directory blocks',hard_directory_quota=False)


def program():
    return Path(__file__).read_text()+"\nimport sys\nprint(json.dumps(install(sys.argv[1],sys.argv[2],seconds=float(sys.argv[3]))))\n"


def install_projection(stage,identity,identity_sha256,*,seconds,input_bytes,support_bytes,
                       learner_target=Path('/stage/inputs/case'),support_target=Path('/workspace/case')):
    if (type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=3600
            or any(type(n) is not int or n<=0 for n in (input_bytes,support_bytes))):
        raise ValueError('Explicit original D54 projection capacity/deadline required')
    canonical=json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if hashlib.sha256(canonical).hexdigest()!=identity_sha256:raise ValueError('D54 case projection identity differs')
    keys={'schema','binding_sha256','accepted_receipt_sha256','case_id','learner_files','support_files',
        'learner_has_private_physics','learner_has_future_cases','scientific_sources_modified'}
    if (type(identity) is not dict or set(identity)!=keys or identity['schema']!='harbor-d54-case-projection-v1'
            or type(identity['case_id']) is not str or not identity['case_id'].isidentifier()
            or any(identity[k] is not False for k in ('learner_has_private_physics','learner_has_future_cases','scientific_sources_modified'))):
        raise ValueError('Exact current-case D54 projection descriptor required')
    return _relocate_projection(stage,identity,identity_sha256,end=time.monotonic()+seconds,
        input_bytes=input_bytes,support_bytes=support_bytes,learner_target=learner_target,support_target=support_target)


def _relocate_projection(stage,identity,identity_sha256,*,end,input_bytes,support_bytes,learner_target,support_target):
    """Byte-copy mechanism; callers first authenticate their distinct descriptor."""
    stage=_plain(stage)
    targets={'learner':_plain(learner_target),'support':_plain(support_target)}
    paths=[stage,*targets.values()]
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(paths) for b in paths[i+1:]):
        raise ValueError('D54 current-case roles alias staging or each other')
    if {p.name for p in stage.iterdir()}!={'learner','support'}:raise ValueError('D54 current-case staging inventory differs')
    measured={};limits={'learner':input_bytes,'support':support_bytes}
    for role,target in targets.items():
        if target.exists():raise ValueError('D54 current-case destination must be fresh')
        rows=identity[role+'_files']
        if type(rows) is not list:raise ValueError('D54 current-case inventory must be a list')
        files={};directories=set()
        for row in rows:
            if type(row) is not dict or set(row)!={'path','sha256'}:raise ValueError('D54 current-case file identity malformed')
            name=_relative(row['path']);prefix=Path(name).parts[0]
            if name in files or prefix not in (('public','submission') if role=='learner' else ('code','private')):
                raise ValueError('D54 duplicate or cross-role case member')
            if role=='learner' and name.startswith('public/demos/') and not name.startswith('public/demos/'+identity['case_id']+'/'):
                raise ValueError('D54 future case leaked into learner projection')
            path=stage/role/name;_plain(path);info=path.lstat()
            files[name]=dict(sha256=row['sha256'],mode=stat.S_IMODE(info.st_mode),bytes=info.st_size)
            directories.update(p.as_posix() for p in Path(name).parents if p!=Path('.'))
        expected=dict(files=files,directories=sorted(directories),bytes=sum(f['bytes'] for f in files.values()),allocated_bytes=0)
        before=_verify(stage/role,expected,end)
        if before['allocated_bytes']>limits[role]:raise ValueError('D54 current-case source exceeds bound role capacity')
        target.mkdir(parents=True)
        measured[role]=_copy_role(stage/role,target,expected,end)
        if measured[role]['allocated_bytes']>limits[role]:raise ValueError('D54 current-case target exceeds bound role capacity')
        _verify(stage/role,expected,end)
    _remove(stage,end)
    return dict(schema='harbor-d54-case-relocation-v1',projection_sha256=identity_sha256,
        case_id=identity['case_id'],roles=measured,staging_alias_removed=not stage.exists(),activity_started=False)


def projection_program():
    return Path(__file__).read_text()+'''\nimport sys
raw=sys.stdin.buffer.read(64*1024**2+1)
if len(raw)>64*1024**2:raise ValueError('Explicit D54 projection metadata protection exceeded')
print(json.dumps(install_projection(sys.argv[1],_json(raw),sys.argv[2],seconds=float(sys.argv[3]),
    input_bytes=int(sys.argv[4]),support_bytes=int(sys.argv[5]))))
'''
