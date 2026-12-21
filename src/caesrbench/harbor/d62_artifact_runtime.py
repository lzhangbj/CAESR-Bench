"""New all-case D6.2 runtime descriptor; historical diagnostics stay frozen."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import time

from .c2_ordinary_resources import runtime_kind, runtime_revision
from .schema import ContractError, FileIdentity, TaskProfile, canonical_bytes
from .d62_diagnostic import D62RuntimeBundle, _Snapshot, _trusted, sha

KIND = 'harbor-d62-artifact-runtime-v1'
SEALED_SHA = '57c01f2f021c7b7ddd3a45993546316e138c663517ff9bc9cc2ab863a4e92211'
PROBE = b'''import json,os,pathlib,socket,sys
import numpy as np,scipy,scipy.linalg,torch
assert sys.version_info[:3]==(3,10,12)
assert (np.__version__,scipy.__version__,torch.__version__)==('1.23.5','1.15.3','2.5.1+cpu')
assert sys.prefix=='/opt/d62' and os.getuid()==1000
assert np.allclose(scipy.linalg.solve([[2.,0.],[0.,3.]],[4.,9.]),[2.,3.])
for p in ('/workspace/worker.py','/var/run/secrets/kubernetes.io/serviceaccount/token'):
 assert not pathlib.Path(p).exists()
for p in ('/public/.d62-write-check','/opt/d62/.d62-write-check'):
 try:pathlib.Path(p).write_text('probe')
 except OSError:pass
 else:raise ValueError('Writable immutable projection')
with socket.socket() as s:
 s.settimeout(.5)
 try:s.connect(('192.0.2.1',443))
 except OSError as e:assert e.errno==101
 else:raise ValueError('Guest network reachable')
print(json.dumps(dict(python=sys.version.split()[0],numpy=np.__version__,scipy=scipy.__version__,torch=torch.__version__,
 uid=os.getuid(),readonly_runtime=True,readonly_public=True,network_isolated=True,qualification_passed=False)))
'''


def selected_profile(*, revision=None):
    from .tasks.d6_resources import REVISION
    if revision not in (None, REVISION):raise ContractError('Unknown CPU execution resource revision')
    if revision is not None:
        from .tasks.d6_resources import selected_profile as revised
        return revised('D6.2')
    from .registry import load_profiles
    from .tasks.d6 import audit_profile
    original = load_profiles(revision='round2')['D6.2']
    data = original.data
    for stage in data['stages']:
        if stage['stage_id'] == 'execution':
            if stage['resources']['runtime_mib'] is not None:
                raise ContractError('Original D6.2 runtime unknown changed')
            stage['resources']['runtime_mib'] = 24576
    data['diagnostic_revision'] = KIND
    data['diagnostic_parent_sha256'] = original.sha256
    data['unresolved'] = [*data.get('unresolved',[]),
        'D6.2 all-case runtime24GiB is an explicit engineering allocation, not an original scientific cap.',
        'Sampled storage and fixed actual input capacity do not qualify every legal candidate or hard disk containment.']
    profile = TaskProfile.from_dict(data)
    if audit_profile(profile)['errors']:
        raise ContractError('Original D6.2 constraints changed')
    return profile


def guest():
    return dict(python='/opt/d62/bin/python', original_runtime_prefix='/opt/d62', environment={
        'PATH':'/opt/d62/bin:/usr/bin:/bin', 'HOME':'/work', 'TMPDIR':'/tmp',
        'PYTHONPATH':'/public', 'LD_LIBRARY_PATH':'/opt/d62/lib:/usr/lib/x86_64-linux-gnu/blas:/usr/lib/x86_64-linux-gnu/lapack',
        'PYTHONDONTWRITEBYTECODE':'1', 'LANG':'C.UTF-8', 'OPENBLAS_NUM_THREADS':'1',
        'OMP_NUM_THREADS':'1', 'MKL_NUM_THREADS':'1', 'CUDA_CACHE_DISABLE':'1',
        'PIP_NO_INDEX':'1', 'PIP_DISABLE_PIP_VERSION_CHECK':'1'})


def stage_profile(stage):
    from dataclasses import replace
    from .c1_native_runtime import stage_profile as original
    return replace(original(stage),guest_shm_mib=0,cuda_cache_mib=0,
                   guest_processes=128 if stage.stage_id=='execution' else 256)


@dataclass(frozen=True)
class D62ArtifactRuntime:
    root: Path
    manifest: FileIdentity
    kind: str = KIND

    @property
    def identity(self):
        return dict(root=str(_trusted(self.root)), manifest=dict(path=self.manifest.path,sha256=self.manifest.sha256),kind=self.kind)

    def verify(self, full=True):
        from .verification import published_result
        return published_result('d62.runtime-static-v1',
            [str(_trusted(self.root)), self.manifest.path, self.manifest.sha256,
             self.kind, selected_profile(revision=runtime_revision(self.kind,KIND)).sha256, bool(full)],
            lambda: self._verify_static(full=full))

    def _verify_static(self, full=True):
        root = _trusted(self.root);self.manifest.verify(root)
        value = json.loads((root/self.manifest.path).read_bytes())
        revision=runtime_revision(self.kind,KIND)
        if (value.get('kind') != self.kind or value.get('task_id') != 'D6.2'
                or value.get('profile_sha256') != selected_profile(revision=revision).sha256 or value.get('guest') != guest()
                or value.get('task_extension') != {} or value.get('qualification_passed') is not False):
            raise ContractError('Exact original D6.2 artifact runtime required')
        sealed = value.get('sealed')
        if type(sealed) is not dict or set(sealed) != {'root','manifest'} or sealed['manifest'] != dict(path='manifest.json',sha256=SEALED_SHA):
            raise ContractError('Exact historical sealed D6.2 numerical runtime required')
        source = _trusted(sealed['root'])
        if not source.is_absolute():
            raise ContractError('Explicit sealed D6.2 root required')
        FileIdentity('manifest.json',SEALED_SHA).verify(source)
        if value.get('probe') != dict(path='probe.py',sha256=hashlib.sha256(PROBE).hexdigest()):
            raise ContractError('Original D6.2 isolated ABI probe changed')
        files = value.get('files')
        if type(files) is not dict or files.get('probe.py') != value['probe']['sha256']:
            raise ContractError('D6.2 supplement inventory missing')
        if any(name != 'probe.py' and not name.startswith('rootfs/') for name in files):
            raise ContractError('Foreign D6.2 runtime supplement')
        tools = value.get('tool_sources')
        if type(tools) is not dict or not {'rootfs/bin/ls','rootfs/bin/mkdir','rootfs/bin/cp'} <= set(files):
            raise ContractError('Explicit original development toolbox closure required')
        if set(tools) != set(files)-{'probe.py'} or any(row.get('sha256') != files[name] for name,row in tools.items()):
            raise ContractError('Development toolbox provenance changed')
        if full:
            D62RuntimeBundle(source,SEALED_SHA).verify()
            actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
            if any(p.is_symlink() for p in root.rglob('*')) or actual != set(files)|{self.manifest.path}:
                raise ContractError('D6.2 installed supplement inventory changed')
            for name,expected in files.items():
                FileIdentity(name,expected).verify(root)
                if (root/name).stat().st_nlink != 1:
                    raise ContractError('D6.2 supplement must be independently copied')
        return value


def prepare(*, sealed_root, destination, revision=None):
    selected_profile(revision=revision)
    kind=runtime_kind(KIND, revision)
    sealed_root, destination = _trusted(sealed_root), _trusted(destination)
    original = D62RuntimeBundle(sealed_root,SEALED_SHA).verify()
    snapshot = _Snapshot(time.monotonic()+180)
    for executable in ('/bin/sh','/usr/bin/env','/bin/ls','/bin/mkdir','/bin/cp'):
        snapshot.add(executable,executable.lstrip('/'),origin='explicit_original_development_tool')
    snapshot.close_elf()
    destination.mkdir(parents=True,exist_ok=False);files={};sources={}
    for name,row in snapshot.files.items():
        if name in original['files']:
            if original['files'][name]['sha256'] != row['sha256']:
                raise ContractError('Development tool conflicts with sealed original runtime: '+name)
            continue
        out=destination/'rootfs'/name;out.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(row['source'],out);out.chmod(row['mode'])
        if sha(out) != row['sha256']:
            raise ContractError('Tool changed during independent copy')
        files['rootfs/'+name]=row['sha256'];sources['rootfs/'+name]=row
    (destination/'probe.py').write_bytes(PROBE);files['probe.py']=hashlib.sha256(PROBE).hexdigest()
    value=dict(kind=kind,task_id='D6.2',profile_sha256=selected_profile(revision=revision).sha256,
        sealed=dict(root=str(sealed_root),manifest=dict(path='manifest.json',sha256=SEALED_SHA)),
        guest=guest(),files=files,probe=dict(path='probe.py',sha256=files['probe.py']),
        tool_sources=sources,task_extension={},qualification_passed=False)
    manifest=destination/'manifest.json';manifest.write_bytes(canonical_bytes(value)+b'\n')
    runtime=D62ArtifactRuntime(destination,FileIdentity('manifest.json',sha(manifest)),kind)
    runtime.verify()
    return runtime
