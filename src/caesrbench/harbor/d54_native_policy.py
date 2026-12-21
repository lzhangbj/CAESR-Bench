"""D5.4's exact original learner ABI inside its separately owned container.

This constructs a task-specific OCI request. It is not an authorization gate or
evidence that a running kernel applied the request. In particular, native
admission also needs the split-Pod audit, pinned installation, live parent and
an actual pinned-runsc socket/seccomp boundary check.
"""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import dataclass
import errno
import hashlib
import json
from pathlib import Path
import stat

from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path

SCHEMA = 'harbor-d54-inner-policy-20261109-v2'
RUNSC_SHA256 = 'c0f4ec0ac1198975d5cf919a78f2302426de096f69eebd33e50125c3ca42d699'
LEARNER_MANIFEST = 'a2048188833afff82091e43f102480162a0b65713c816fba2692f06fd7ebfdbb'
SUPPORT_MANIFEST = 'b0130afab0614a33ac6659b2b953340b92e869a83d9dafadf668cdde3e169a91'
SOURCE_ROOT = 'src/caesrbench/tasks/d5_4_towing/'
SOURCE_PINS = (
    ('pilot.py', '6ded28f1f68f33f2bfa386f40fb48ea6fad5a984f44a6d354f1b27cf1fe4f453'),
    ('service.py', 'fae29706a2c842e1f876c86926dd601121d891f11fdc6af87460b7a487b129c1'),
    ('sdk.py', '37db5112e9a61e9a298d39353433f363ec895e9f4d07c9f609fa47a8ac0fcc3a'),
    ('runner.py', '82b13d8ad3c0d6bcc7564115f089e0e167e36f034b9345c77d8b82f76ea1ff01'),
    ('kernel.py', 'bcb91c71dbc5010c6eded968cbaffcf066c7630be212def123d9626f7504da4d'),
    ('host_runtime.py', 'a74af09c1560e12b6a0b261d286f0556b58af0bc0b7583d1ac88b2879370e8ce'),
    ('validation.py', 'd0c0fae5fc81c152ff5ddcd933938d53d5610d4bac5f2185c044c23531055851'),
    ('scoring.py', '35e24ebce6f31393d709b1ad31302ddbb8654a9d7641f4ea9cf5702643b580e5'),
)
DENIED_SYSCALLS = ('clone', 'clone3', 'fork', 'vfork', 'unshare', 'setns', 'ptrace',
    'process_vm_readv', 'process_vm_writev', 'mount', 'umount2', 'pivot_root',
    'open_by_handle_at', 'bpf', 'perf_event_open', 'keyctl')
RLIMITS = (('RLIMIT_AS', 2*1024**3), ('RLIMIT_CPU', EXECUTION_SECONDS),
    ('RLIMIT_FSIZE', 16*1024**2), ('RLIMIT_NOFILE', 64), ('RLIMIT_CORE', 0),
    ('RLIMIT_NPROC', 1))
ENVIRONMENT = ('PYTHONHOME=/opt/python', 'LD_LIBRARY_PATH=/opt/lib',
    'PYTHONPATH=/public:/submission', 'PATH=/opt/python/bin:/usr/bin:/bin',
    'PYTHONDONTWRITEBYTECODE=1', 'OPENBLAS_NUM_THREADS=1', 'OMP_NUM_THREADS=1',
    'HOME=/work', 'TMPDIR=/tmp', 'LANG=C.UTF-8')


def identity():
    return dict(schema=SCHEMA, original_sources=dict(SOURCE_PINS),
        learner_manifest_sha256=LEARNER_MANIFEST, support_manifest_sha256=SUPPORT_MANIFEST,
        runsc_sha256=RUNSC_SHA256, learner_cpu=1, learner_memory_bytes=2*1024**3,
        learner_gpu_devices=0, wall_seconds=EXECUTION_SECONDS, cpu_seconds=EXECUTION_SECONDS,
        scratch_and_tmp_shared_bytes=64*1024**2, work_files=128, file_bytes=16*1024**2,
        support_calls=500000, support_request_bytes=1024**2, support_socket_timeout_seconds=10,
        support_process_cpu=1, support_process_memory_bytes=2*1024**3,
        support_outer_cpu=15, support_outer_memory_bytes=30*1024**3,
        denied_syscalls=list(DENIED_SYSCALLS), rlimits=dict(RLIMITS),
        environment=list(ENVIRONMENT), host_uds='open', network='none',
        mounted_host_socket='/rpc/support.sock', arbitrary_execution_tool=False)


def verify_original_sources(root):
    for name, sha in SOURCE_PINS:
        FileIdentity(SOURCE_ROOT+name, sha).verify(root)
    return dict(SOURCE_PINS)


def _canonical(path, *, directory=True):
    p=Path(path)
    if not p.is_absolute() or p==Path('/') or p.resolve(strict=True)!=p:
        raise ContractError('D5.4 requires an explicit canonical installation path')
    if any(parent.is_symlink() for parent in (p,*p.parents)):
        raise ContractError('D5.4 path has a linked ancestor')
    if directory and not p.is_dir():raise ContractError('D5.4 directory missing')
    return p


def verify_runtime(root, role):
    """Fresh complete original bytes; no executable cache omission or fallback."""
    if role not in ('learner','support'):raise ContractError('Exact D5.4 runtime role required')
    root=_canonical(root);wanted=LEARNER_MANIFEST if role=='learner' else SUPPORT_MANIFEST
    FileIdentity('runtime_manifest.json',wanted).verify(root)
    manifest=json.loads((root/'runtime_manifest.json').read_bytes());files=manifest['files']
    if role=='learner' and manifest.get('allowed_packages')!=['numpy','scipy']:
        raise ContractError('Original D5.4 learner dependency allowlist changed')
    if role=='support' and (manifest.get('schema'),manifest.get('mujoco_version'),manifest.get('numpy_version')) != (
            'd54-trusted-host-runtime-1','3.3.7','1.26.4'):
        raise ContractError('Original D5.4 support dependency ABI changed')
    actual=set();directories=set();size=0
    for path in root.rglob('*'):
        info=path.lstat()
        if stat.S_ISDIR(info.st_mode):directories.add(path.relative_to(root).as_posix());continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
            raise ContractError('D5.4 runtime contains a link, socket or special file')
        name=path.relative_to(root).as_posix();actual.add(name)
        if name!='runtime_manifest.json':size+=info.st_size
    if actual != set(files)|{'runtime_manifest.json'}:
        raise ContractError('D5.4 runtime has missing or extra files, including executable bytecode')
    wanted_dirs={p.as_posix() for name in files for p in Path(name).parents if p!=Path('.')}
    if role=='learner':wanted_dirs.update(('dev','public','rpc','submission','sys','tmp','work'))
    if directories!=wanted_dirs:raise ContractError('D5.4 runtime directory inventory changed')
    for name, sha in files.items():FileIdentity(relative_path(name),sha).verify(root)
    FileIdentity('runtime_manifest.json',wanted).verify(root)
    return dict(role=role,manifest_sha256=wanted,files=len(files),bytes=size,
        inventory_sha256=digest(files),fresh_full_verification=True)


@dataclass(frozen=True)
class LearnerMounts:
    rootfs: Path
    public: Path
    submission: Path
    scratch: Path
    rpc_socket: Path

    def verify(self):
        roots=[_canonical(getattr(self,n)) for n in ('rootfs','public','submission','scratch')]
        if len(set(roots))!=4 or any(a.is_relative_to(b) for a in roots for b in roots if a!=b):
            raise ContractError('D5.4 learner mount sources must be disjoint trees')
        socket=_canonical(self.rpc_socket,directory=False)
        if socket.name!='support.sock' or not stat.S_ISSOCK(socket.lstat().st_mode):
            raise ContractError('D5.4 requires the actual sole support socket')
        if any(socket.is_relative_to(root) for root in roots):
            raise ContractError('D5.4 RPC socket cannot have another learner alias')
        # A host-uds=open guest must not receive any other socket, including one
        # hidden in an accepted directory. Static staging admits regular files
        # only; this independent check protects the OCI boundary too.
        for root in roots:
            for path in root.rglob('*'):
                mode=path.lstat().st_mode
                if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise ContractError('D5.4 learner tree contains a socket, link or special file')
        if list(self.scratch.iterdir()):raise ContractError('Fresh D5.4 learner scratch required')
        return self


def learner_spec(mounts,case):
    if type(mounts) is not LearnerMounts or not isinstance(case,str) or not case.isidentifier():
        raise ContractError('Exact D5.4 learner mounts and case identifier required')
    mounts.verify()
    args=['/opt/python/bin/python','-B','/public/runner.py','--case',f'/public/demos/{case}/task.json',
          '--solution','/submission/solution.py','--socket','/rpc/support.sock','--output','/work/prediction.npz']
    if not (mounts.public/'demos'/case/'task.json').is_file() or not (mounts.submission/'solution.py').is_file():
        raise ContractError('D5.4 current case or accepted solution is missing')
    binds=[('/public',mounts.public,True),('/submission',mounts.submission,True),
           ('/rpc/support.sock',mounts.rpc_socket,True),('/work',mounts.scratch,False),('/tmp',mounts.scratch,False)]
    return dict(ociVersion='1.0.2',root=dict(path=str(mounts.rootfs),readonly=True),
        process=dict(terminal=False,user=dict(uid=1000,gid=1000),args=args,cwd='/work',
            env=list(ENVIRONMENT),noNewPrivileges=True,
            capabilities={k:[] for k in ('bounding','effective','inheritable','permitted','ambient')},
            rlimits=[dict(type=name,soft=value,hard=value) for name,value in RLIMITS]),
        mounts=[dict(destination=target,type='bind',source=str(source),
            options=['bind','ro' if readonly else 'rw','nosuid','nodev']) for target,source,readonly in binds],
        linux=dict(namespaces=[dict(type=n) for n in ('network','pid','ipc','uts','mount','user')],
            uidMappings=[dict(containerID=1000,hostID=1000,size=1)],
            gidMappings=[dict(containerID=1000,hostID=1000,size=1)],devices=[],
            seccomp=dict(defaultAction='SCMP_ACT_ALLOW',architectures=['SCMP_ARCH_X86_64'],
                syscalls=[dict(names=list(DENIED_SYSCALLS),action='SCMP_ACT_ERRNO',errnoRet=errno.EPERM)])))


def command(runsc,bundle,mounts,case):
    """Write an exact task OCI bundle; callers supply no arbitrary guest argv."""
    runsc=_canonical(runsc,directory=False);bundle=_canonical(bundle)
    if type(mounts) is not LearnerMounts:raise ContractError('Exact D5.4 learner mounts required')
    for name in ('rootfs','public','submission','scratch'):
        root=getattr(mounts,name)
        if bundle.is_relative_to(root) or root.is_relative_to(bundle):
            raise ContractError('Trusted D5.4 OCI control state must be outside every learner mount')
    if not stat.S_ISREG(runsc.lstat().st_mode) or hashlib.sha256(runsc.read_bytes()).hexdigest()!=RUNSC_SHA256:
        raise ContractError('D5.4 requires the pinned runsc executable')
    # run_case creates its private bounded supervisor directories first. Their
    # empty contents are the only preexisting state this command accepts.
    for path in bundle.iterdir():
        if path.name not in ('tmp','xdg','state','shared') or path.is_symlink() or not path.is_dir() or any(path.iterdir()):
            raise ContractError('D5.4 requires a fresh trusted OCI bundle')
    spec=learner_spec(mounts,case)
    (bundle/'config.json').write_bytes(canonical_bytes(spec))
    return [str(runsc),'--ignore-cgroups','--root='+str(bundle/'state'),'--shared-root='+str(bundle/'shared'),
        '--host-settings=ignore','--network=none','--host-uds=open','--platform=systrap','--overlay2=none',
        '--oci-seccomp=true','run','--bundle='+str(bundle),'caesrbench-d54-learner']
