"""Exact D5.1/D5.3 original numerical runtimes for finite native diagnostics."""
from dataclasses import dataclass
import json
from pathlib import Path
import shutil

from .artifact_backend import _plain,_sha
from .c2_ordinary_runtime import driver,support_sources as ordinary_support_sources
from .schema import ContractError,FileIdentity,canonical_bytes,relative_path

VERSION='harbor-d5-ordinary-native-v1'
D53_VERSION='harbor-d53-ordinary-native-v2'
D53_DEVICE_POLICY='harbor-d53-assigned-gpu-v2'
TASKS=('D5.1','D5.3')
SHARED='e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
CHAIN='666b31c85947c2de33cb5cde64f89b8666ab04ae43b7e7d704aba8ff72f1c692'
SOURCES={'D5.1':('assets/runtimes/shared-cpu/runtime_manifest.json',SHARED),
         'D5.3':('assets/runtimes/D5.3-bundle_manifest.json',CHAIN)}


def support_sources():
    sources=ordinary_support_sources()
    sources['d5_worker.py']=Path(__file__).with_name('d5_native_worker.py')
    return sources


def version(task):
    if task not in TASKS:raise ContractError('Exact ordinary D5 task required')
    return D53_VERSION if task=='D5.3' else VERSION


def runtime_support_sources(task,kind):
    sources=dict(support_sources())
    if task=='D5.3' and kind==D53_VERSION:
        sources['d53_worker.py']=Path(__file__).with_name('d53_native_worker.py')
    return sources


def selected_profile(task):
    from .d5_time_policy import profiles as current_profiles
    if task not in TASKS:raise ContractError('Exact ordinary D5 task required')
    return current_profiles()[task]


def original_files(task,manifest):
    """Map only the exact original runtime, never bundle public/private files."""
    if task=='D5.1':return {'rootfs/'+n:sha for n,sha in manifest['files'].items()}
    if task!='D5.3':raise ContractError('Unknown original D5 runtime')
    files={}
    for name,sha in manifest.items():
        if name.startswith('runtime/rootfs/'):target=name.removeprefix('runtime/')
        elif name.startswith('runtime/extra/'):target='rootfs/opt/d53-extra/'+name.removeprefix('runtime/extra/')
        else:continue
        if target in files:raise ContractError('D5.3 original runtime mapping collision')
        files[target]=sha
    if files.get('rootfs/runtime_manifest.json')!=SHARED or not any(n.startswith('rootfs/opt/d53-extra/') for n in files):
        raise ContractError('Complete original D5.3 rootfs/extra inventory required')
    return files


def numerical_abi(value):
    if (not str(value.get('python','')).startswith('3.12.7') or value.get('numpy')!='1.26.4'
            or value.get('scipy')!='1.13.1'):
        raise ContractError('Original D5 numerical ABI changed')


def verify_binding_runtime(binding,runtime):
    """The native copy must derive from this exact original binding inventory."""
    task=binding.task_id
    if task not in TASKS:raise ContractError('Exact D5 runtime binding required')
    runtime.verify(full=False)
    source=json.loads((runtime.root/'source_manifest.json').read_bytes())
    name,sha=SOURCES[task];expected={name:sha}
    if task=='D5.1':expected.update({'assets/runtimes/shared-cpu/'+n:v for n,v in source['files'].items()})
    else:expected.update({'assets/runtimes/D5.3/'+n.removeprefix('runtime/'):v
        for n,v in source.items() if n.startswith('runtime/')})
    if {f.path:f.sha256 for f in binding.runtime_files}!=expected:
        raise ContractError('D5 runtime differs from complete original binding inventory')


@dataclass(frozen=True)
class D5Runtime:
    root: Path
    manifest: FileIdentity
    kind: str=VERSION

    @property
    def identity(self):
        return dict(root=str(self.root),manifest=dict(path=self.manifest.path,sha256=self.manifest.sha256),kind=self.kind)

    def verify(self,full=True):
        from .verification import published_full_verification
        return published_full_verification('shared.d5-runtime-v1',
            [str(self.root), self.kind, self.manifest.path, self.manifest.sha256], full, lambda flag: self._verify_static(full=flag))

    def _verify_static(self,full=True):
        if self.manifest.path!='runtime_manifest.json':raise ContractError('Exact D5 native manifest path required')
        root=_plain(self.root);self.manifest.verify(root)
        value=json.loads((root/self.manifest.path).read_bytes());task=value.get('task_id')
        if (task not in TASKS or self.kind not in ((VERSION,D53_VERSION) if task=='D5.3' else (VERSION,))
                or value.get('schema')!=self.kind
                or value.get('source_manifest_sha256')!=SOURCES[task][1]
                or value.get('profile_sha256')!=selected_profile(task).sha256
                or value.get('qualification_passed') is not False):
            raise ContractError('Exact versioned D5 native runtime required')
        FileIdentity('source_manifest.json',SOURCES[task][1]).verify(root)
        source=json.loads((root/'source_manifest.json').read_bytes());original=original_files(task,source)
        expected={n:sha for n,sha in original.items() if not driver(n)}
        expected['source_manifest.json']=SOURCES[task][1]
        if task=='D5.1':numerical_abi(source)
        else:
            FileIdentity('rootfs/runtime_manifest.json',SHARED).verify(root)
            numerical_abi(json.loads((root/'rootfs/runtime_manifest.json').read_bytes()))
        if self.kind==D53_VERSION and value.get('device_policy')!=D53_DEVICE_POLICY:
            raise ContractError('D5.3 target assigned-device policy missing')
        sources=runtime_support_sources(task,self.kind);expected.update({n:_sha(p) for n,p in sources.items()})
        files=value.get('files')
        if (not isinstance(files,dict) or not files or set(files)!=set(expected)
                or value.get('excluded_driver_files')!=sorted(n for n in original if driver(n))):
            raise ContractError('D5 native runtime inventory differs from original and installed helpers')
        for name,row in files.items():
            relative_path(name)
            if (set(row)!={'sha256','bytes','mode'} or row['sha256']!=expected[name]
                    or type(row['bytes']) is not int or row['bytes']<0
                    or type(row['mode']) is not int or not 0<=row['mode']<=0o777):
                raise ContractError('D5 native file identity/size/mode changed')
        if (value.get('payload_bytes')!=sum(row['bytes'] for row in files.values())
                or (value.get('terminal_python'),value.get('numpy'),value.get('scipy'))!=('3.12.7','1.26.4','1.13.1')
                or value.get('os_and_assigned_driver_sealed') is not False or value.get('hard_disk_quota') is not False):
            raise ContractError('D5 native runtime capacity/ABI evidence differs')
        if full:
            actual=set();directories=set()
            expected_directories={p.as_posix() for name in (*files,self.manifest.path) for p in Path(name).parents if str(p)!='.'}
            for path in root.rglob('*'):
                if path.is_symlink():raise ContractError('Linked D5 native runtime member')
                if path.is_file():actual.add(path.relative_to(root).as_posix())
                elif path.is_dir():directories.add(path.relative_to(root).as_posix())
                else:raise ContractError('Nonregular D5 native runtime member')
            if actual!=set(files)|{self.manifest.path}:raise ContractError('Extra or missing D5 native runtime member')
            if directories!=expected_directories:raise ContractError('Extra or missing D5 native runtime directory')
            from .verification import verify_files
            verify_files((FileIdentity(n,row['sha256']) for n,row in files.items()),root)
            for name,row in files.items():
                info=(root/name).stat()
                if info.st_size!=row['bytes'] or info.st_mode&0o777!=row['mode']:
                    raise ContractError('D5 native file size/mode drift')
        return value


def prepare_runtime(release_root,destination,task):
    """Fresh verified copies; original inventories and science bytes stay intact."""
    if task not in TASKS:raise ContractError('Exact ordinary D5 runtime task required')
    release=_plain(release_root);name,sha=SOURCES[task];FileIdentity(name,sha).verify(release)
    source=json.loads((release/name).read_bytes());original=original_files(task,source)
    if task=='D5.1':numerical_abi(source)
    else:
        p=release/'assets/runtimes/D5.3/rootfs/runtime_manifest.json'
        FileIdentity(p.name,SHARED).verify(p.parent);numerical_abi(json.loads(p.read_bytes()))
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False);files={}
    def copy(source,name,expected):
        source=_plain(source);relative_path(name);FileIdentity(source.name,expected).verify(source.parent)
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
        with source.open('rb') as incoming,target.open('xb') as outgoing:shutil.copyfileobj(incoming,outgoing,1024**2)
        target.chmod(source.stat().st_mode&0o777);FileIdentity(name,expected).verify(root)
        FileIdentity(source.name,expected).verify(source.parent)
        files[name]=dict(sha256=expected,bytes=target.stat().st_size,mode=target.stat().st_mode&0o777)
    copy(release/name,'source_manifest.json',sha)
    for target,expected in original.items():
        if driver(target):continue
        if task=='D5.1':source_path=release/'assets/runtimes/shared-cpu'/target.removeprefix('rootfs/')
        elif target.startswith('rootfs/opt/d53-extra/'):
            source_path=release/'assets/runtimes/D5.3/extra'/target.removeprefix('rootfs/opt/d53-extra/')
        else:source_path=release/'assets/runtimes/D5.3'/target
        copy(source_path,target,expected)
    kind=version(task)
    for target,path in runtime_support_sources(task,kind).items():copy(path,target,_sha(path))
    value=dict(schema=kind,task_id=task,profile_sha256=selected_profile(task).sha256,
        source_manifest_sha256=sha,files=files,excluded_driver_files=sorted(n for n in original if driver(n)),
        terminal_python='3.12.7',numpy='1.26.4',scipy='1.13.1',
        payload_bytes=sum(row['bytes'] for row in files.values()),qualification_passed=False,
        os_and_assigned_driver_sealed=False,hard_disk_quota=False,
        runtime_scope='Original D5 execution/judge only; no development, media, model or resource work')
    if task=='D5.3':value['device_policy']=D53_DEVICE_POLICY
    manifest=root/'runtime_manifest.json';manifest.write_bytes(canonical_bytes(value)+b'\n')
    runtime=D5Runtime(root,FileIdentity(manifest.name,_sha(manifest)),kind);runtime.verify();return runtime
