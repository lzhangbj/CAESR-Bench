"""Measured immutable D5.4 role runtimes; no execution or resource dispatch."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile

from .d54_native_policy import verify_runtime,identity as policy_identity,RUNSC_SHA256,SOURCE_ROOT,SOURCE_PINS
from .schema import ContractError,FileIdentity,canonical_bytes,digest,relative_path

SCHEMA='harbor-d54-role-runtime-v1'
VALIDATION_SCHEMA='harbor-d54-role-runtime-v2'
ARCHIVE_SHA512='ff1c0577c8daa0e3511aedad554c3d5e20fa184b4ddd422454f573d60a8b9774f972755ca5c7f56588c5b4f42345b60b2ead077f35d7d3235e23f57c0fa194ca'
CONTROLLER_FILES=('__init__.py','runtime/__init__.py','runtime/cpu_isolation.py','runtime/gvisor_preflight.py',
    'harbor/__init__.py','harbor/schema.py','harbor/verification.py','harbor/d54_native_policy.py',
    'harbor/d5_time_policy.py','harbor/d54_native_worker.py','harbor/d54_native_support.py','harbor/d54_native_validation.py',
    'harbor/d54_native_daemon.py')


def validation_identity():
    return dict(schema='harbor-d54-outer-learner-validation-v1',directory='learner/original-validator',
        sources=dict(SOURCE_PINS),numpy='1.26.4',interpreter='CPython3.12',resource_role='learner',
        cpu_limit=1,memory_limit_mib=2048,guest_mounted=False)


def _plain(value):
    path=Path(value)
    if not path.is_absolute() or path==Path('/') or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('D5.4 runtime requires canonical unlinked paths')
    return path


def _hash(path,algorithm='sha256'):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,algorithm).hexdigest()


def _copy(source,target):
    before=source.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ContractError('D5.4 runtime source is linked or special')
    sha=_hash(source);target.parent.mkdir(parents=True,exist_ok=True)
    with source.open('rb') as incoming,target.open('xb') as output:shutil.copyfileobj(incoming,output,1024**2)
    if _hash(target)!=sha or _hash(source)!=sha:raise ContractError('D5.4 immutable runtime source changed during copy')
    target.chmod(0o444|(before.st_mode&0o111))


def _copy_runtime(source,target,role):
    verify_runtime(source,role);target.mkdir(parents=True)
    for path in sorted(source.rglob('*')):
        name=path.relative_to(source)
        if path.is_dir(): (target/name).mkdir(exist_ok=True)
        else:_copy(path,target/name)
    verify_runtime(source,role);verify_runtime(target,role)


def _tools(archive,target):
    if _hash(archive,'sha512')!=ARCHIVE_SHA512:raise ContractError('D5.4 runsc archive differs from pinned original release')
    target.mkdir(parents=True)
    names=set();total=0
    with tarfile.open(archive,'r:bz2') as stream:
        for member in stream:
            if member.name in ('.','./') and member.isdir():continue
            raw_name=member.name.removeprefix('./')
            name=relative_path(raw_name.rstrip('/') if member.isdir() else raw_name)
            if name in names:raise ContractError('Duplicate D5.4 gVisor archive member')
            names.add(name);path=target/name
            if member.isdir():path.mkdir(parents=True,exist_ok=True);continue
            if not member.isfile() or member.size<0:raise ContractError('D5.4 gVisor archive contains a link or special member')
            total+=member.size
            if total>2*1024**3 or len(names)>100:raise ContractError('D5.4 pinned tool archive exceeds installation protection')
            path.parent.mkdir(parents=True,exist_ok=True)
            with stream.extractfile(member) as incoming,path.open('xb') as output:shutil.copyfileobj(incoming,output,1024**2)
            if path.stat().st_size!=member.size:raise ContractError('D5.4 tool archive was truncated')
            path.chmod(0o444|(member.mode&0o111))
    if _hash(archive,'sha512')!=ARCHIVE_SHA512 or _hash(target/'runsc')!=RUNSC_SHA256:
        raise ContractError('D5.4 pinned runsc changed during installation')


def _inventory(root):
    root_info=root.lstat()
    if not stat.S_ISDIR(root_info.st_mode):raise ContractError('D5.4 role runtime root must be a real directory')
    files={};directories=[];allocated=max(root_info.st_size,root_info.st_blocks*512);size=0
    for path in sorted(root.rglob('*')):
        info=path.lstat();name=path.relative_to(root).as_posix();allocated+=max(info.st_size,info.st_blocks*512)
        if stat.S_ISDIR(info.st_mode):directories.append(name);continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_mode&0o222:
            raise ContractError('D5.4 installed role runtime is writable, linked or special')
        files[name]=dict(sha256=_hash(path),mode=stat.S_IMODE(info.st_mode),bytes=info.st_size);size+=info.st_size
    return dict(files=files,directories=directories,bytes=size,allocated_bytes=allocated)


def _capacity(partition,roles):
    from .d54_split_pod import D54Partition
    if type(partition) is not D54Partition or partition.learner_control_mib!=256:
        raise ContractError('D5.4 process owners require the explicit v2 control partition')
    limits=dict(learner=(partition.learner_runtime_mib-256)*1024**2,support=partition.support_runtime_mib*1024**2)
    for role,limit in limits.items():
        if roles[role]['allocated_bytes']>limit:raise ContractError('D5.4 measured role installation exceeds original runtime allocation')
    return dict(installation_allocated_bytes={r:roles[r]['allocated_bytes'] for r in limits},
        runtime_limits_bytes=limits,learner_control_bytes=256*1024**2,learner_scratch_bytes=64*1024**2,
        measurement='local allocated file/directory blocks; target volume requires independent post-transfer measurement',
        hard_directory_quota=False,maximum_legal_output_capacity_proven=False)


@dataclass(frozen=True)
class D54RoleRuntime:
    directory: Path
    receipt_sha256: str

    def verify(self):
        from .verification import published_result
        FileIdentity('runtime.json', self.receipt_sha256).verify(self.directory)
        return published_result('d54-runtime', [str(self.directory), self.receipt_sha256], self._verify)

    def _verify(self):
        root=_plain(self.directory);FileIdentity('runtime.json',self.receipt_sha256).verify(root)
        receipt=json.loads((root/'runtime.json').read_bytes())
        extra={'learner_validation'} if receipt.get('schema')==VALIDATION_SCHEMA else set()
        if (set(receipt)!={'schema','policy','partition','roles','capacity'}|extra or receipt['schema'] not in (SCHEMA,VALIDATION_SCHEMA)
                or receipt['policy']!=policy_identity() or set(receipt['roles'])!={'learner','support'}
                or {p.name for p in root.iterdir()}!={'learner','support','runtime.json'}):
            raise ContractError('D5.4 exact role runtime descriptor changed')
        if extra:
            if receipt['learner_validation']!=validation_identity():raise ContractError('D5.4 outer learner validator identity changed')
            for name,sha in SOURCE_PINS:FileIdentity(SOURCE_ROOT.removeprefix('src/')+name,sha).verify(root/'learner/original-validator')
        from .d54_split_pod import D54Partition
        fields=('learner_runtime_mib','support_runtime_mib','input_storage_mib','rpc_storage_mib','learner_control_mib')
        partition=D54Partition(**{k:receipt['partition'][k] for k in fields})
        if partition.identity!=receipt['partition']:raise ContractError('D5.4 runtime partition identity changed')
        roles={}
        for role in ('learner','support'):
            roles[role]=_inventory(root/role)
            # Local allocated blocks may differ after a verified copy. Content,
            # permissions and complete directory inventory remain byte-pinned.
            if {k:v for k,v in roles[role].items() if k!='allocated_bytes'}!={k:v for k,v in receipt['roles'][role].items() if k!='allocated_bytes'}:
                raise ContractError('D5.4 installed role inventory changed')
        verify_runtime(root/'learner/rootfs','learner');verify_runtime(root/'support/python','learner')
        verify_runtime(root/'support/dependencies','support')
        if _hash(root/'learner/tools/runsc')!=RUNSC_SHA256:raise ContractError('D5.4 installed runsc differs')
        _capacity(partition,roles)
        if receipt['capacity']!=_capacity(partition,receipt['roles']):raise ContractError('D5.4 measured installation receipt changed')
        FileIdentity('runtime.json',self.receipt_sha256).verify(root)
        return receipt

    @property
    def identity(self):
        return dict(directory=str(self.directory),receipt_sha256=self.receipt_sha256,installation=self.verify())


def install(*,learner_source,support_dependencies,runsc_archive,controller_source,destination,partition,original_source=None):
    learner=_plain(learner_source);support=_plain(support_dependencies);archive=_plain(runsc_archive)
    controller=_plain(controller_source);root=_plain(destination)
    if root.exists() or any(root.is_relative_to(p) or p.is_relative_to(root) for p in (learner,support,archive,controller)):
        raise ContractError('D5.4 installation requires a fresh independent destination')
    _capacity(partition,{role:dict(allocated_bytes=0) for role in ('learner','support')})
    root.mkdir(parents=True)
    _copy_runtime(learner,root/'learner/rootfs','learner')
    _copy_runtime(learner,root/'support/python','learner')
    _copy_runtime(support,root/'support/dependencies','support')
    _tools(archive,root/'learner/tools')
    for role in ('learner','support'):
        for name in CONTROLLER_FILES:_copy(controller/name,root/role/'controller/caesrbench'/name)
    if original_source is not None:
        original_source=_plain(original_source)
        if root.is_relative_to(original_source) or original_source.is_relative_to(root):raise ContractError('Original validator source must be independent')
        for name,sha in SOURCE_PINS:
            FileIdentity(SOURCE_ROOT+name,sha).verify(original_source)
            _copy(original_source/SOURCE_ROOT/name,root/'learner/original-validator'/SOURCE_ROOT.removeprefix('src/')/name)
            FileIdentity(SOURCE_ROOT+name,sha).verify(original_source)
    roles={r:_inventory(root/r) for r in ('learner','support')}
    receipt=dict(schema=VALIDATION_SCHEMA if original_source is not None else SCHEMA,policy=policy_identity(),partition=partition.identity,roles=roles,capacity=_capacity(partition,roles))
    if original_source is not None:receipt['learner_validation']=validation_identity()
    (root/'runtime.json').write_bytes(canonical_bytes(receipt));(root/'runtime.json').chmod(0o444)
    result=D54RoleRuntime(root,_hash(root/'runtime.json'));result.verify();return result
