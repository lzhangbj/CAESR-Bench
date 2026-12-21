"""Bounded, offline D7.1 runtime payload installation; never constructs a World.

The installed tree contains actual bytes, not external-root pointers. Its exact
inventory is relocatable and verifiable. This is not a launch permit or proof of
GPU/ELF-loader compatibility, role isolation, resource peaks or physics validity.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import time

from .schema import ContractError, FileIdentity, canonical_bytes, relative_path

VERSION = 'harbor-c3-installed-runtime-v1'
PROFILE = 'd71-mixer-quick-service-dev-v1'
D81_PROFILE = 'd81-cable-assembly-offline-dev-v7'
SIMULATOR_PINS = {'mujoco':['mujoco','3.3.2'],'glfw':['glfw','2.11.0'],
    'OpenGL':['PyOpenGL','3.1.10'],'etils':['etils','1.14.0'],'absl':['absl-py','2.5.1'],
    'PIL':['pillow','10.4.0'],'pillow.libs':['pillow','10.4.0']}
AGENT_SERVICE_FILES = ('__init__.py','transport.py','session.py','startup_checks.py','startup_contract.py')
SIMULATOR_SUPPORT_FILES = ('src/caesrbench/__init__.py','src/caesrbench/tasks/__init__.py',
    'src/caesrbench/runtime/__init__.py','src/caesrbench/runtime/blender_version.py',
    'src/caesrbench/runtime/artifact_transport.py','src/caesrbench/runtime/c2_c3_instructions.py',
    'src/caesrbench/runtime/probes/blender_runtime.py','src/caesrbench/tasks/d1_common/__init__.py',
    'src/caesrbench/tasks/d1_common/oracle_scene.py')
def _mount(source,target):return dict(source=source,target=target,readonly=True)
ROLE_LAYOUT = {'development':[_mount('base_runtime','/runtime'),_mount('public','/public'),
        _mount('agent/src','/workspace/session/c3-private/src')],
    'development_simulator':[_mount('base_runtime','/runtime'),_mount('public','/public'),
        _mount('simulator/src','/workspace/session/c3-private/src'),
        _mount('simulator/site-packages','/workspace/session/c3-private/site-packages'),
        _mount('simulator/blender','/workspace/session/c3-private/blender')]}
LAUNCH_BLOCKERS = (
    'No pinned outer-container image/ELF-loader and injected NVIDIA/EGL dependency closure has been qualified.',
    'Role-private mounts, TLS/session configuration and the Harbor fixed-deadline transport are not deployed by this installer.',
    'No CUDA/Blender/MuJoCo World startup, numerical equivalence, resource peak or cleanup qualification was performed.',
)


@dataclass(frozen=True)
class InstallLimits:
    max_bytes: int = 16*1024**3
    max_entries: int = 100000
    seconds: int = 1800

    def __post_init__(self):
        if any(type(x) is not int or x <= 0 for x in (self.max_bytes,self.max_entries,self.seconds)):
            raise ContractError('Finite positive installation bounds required')


def _root(path):
    path = Path(path).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('Runtime installation paths require unlinked trusted ancestors')
    return path


def _json(path, *, maximum=32*1024**2):
    with Path(path).open('rb') as stream: raw=stream.read(maximum+1)
    if len(raw)>maximum: raise ContractError('Runtime metadata limit exceeded')
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result: raise ContractError('Duplicate runtime metadata key')
            result[key]=value
        return result
    value=json.loads(raw,object_pairs_hook=pairs);canonical_bytes(value)
    return value


class BoundedInstaller:
    """Copies only explicit manifest-selected regular bytes into one fresh tree."""
    def __init__(self, destination, limits=InstallLimits(), *, clock=time.monotonic):
        self.root=_root(destination);self.limits=limits;self.clock=clock;self.end=clock()+limits.seconds
        if self.root.exists(): raise ContractError('Fresh runtime installation required')
        self.root.parent.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(self.root.parent).free < limits.max_bytes:
            raise ContractError('Insufficient free space for the bounded runtime installation')
        self.root.mkdir();self.files={};self.total=0

    def check(self):
        if self.clock()>=self.end: raise TimeoutError('Original runtime installation deadline exhausted')

    def stream(self, incoming, target, *, expected_sha=None, size=None, executable_bits=0):
        self.check();relative_path(target)
        if target=='manifest.json' or target in self.files or len(self.files)>=self.limits.max_entries:
            raise ContractError('Reserved, duplicate or excessive installation entry')
        destination=self.root/target
        if destination.exists(): raise ContractError('Installation path collision')
        destination.parent.mkdir(parents=True,exist_ok=True)
        h=hashlib.sha256();count=0
        with destination.open('xb') as output:
            while block:=incoming.read(1024**2):
                self.check();count+=len(block);self.total+=len(block)
                if self.total>self.limits.max_bytes or size is not None and count>size:
                    raise ContractError('Runtime installation byte limit exceeded')
                h.update(block);output.write(block)
        sha=h.hexdigest()
        if size is not None and count!=size or expected_sha is not None and sha!=expected_sha:
            raise ContractError('Runtime source bytes differ from their pinned identity: '+target)
        destination.chmod(0o444 | (executable_bits & 0o111))
        self.files[target]=dict(sha256=sha,bytes=count,executable_bits=executable_bits & 0o111)

    def copy(self, root, source, target, expected_sha):
        relative_path(source);root=_root(root);path=root/source
        if any(p.is_symlink() for p in (path,*path.parents)):
            raise ContractError('Linked source runtime member')
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as incoming:
            before=os.fstat(incoming.fileno())
            if not stat.S_ISREG(before.st_mode): raise ContractError('Regular runtime source required')
            self.stream(incoming,target,expected_sha=expected_sha,size=before.st_size,executable_bits=before.st_mode & 0o111)
            after=os.fstat(incoming.fileno())
            if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                    after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                raise ContractError('Source changed during runtime installation')

    def manifest_tree(self, root, inventory, prefix):
        root=_root(root)
        expected=set(inventory)
        observed=set()
        for folder,dirs,names in os.walk(root,followlinks=False):
            self.check()
            for name in dirs+names:
                path=Path(folder)/name
                if path.is_symlink(): raise ContractError('Linked runtime payload')
                if path.is_file():observed.add(path.relative_to(root).as_posix())
                elif not path.is_dir():raise ContractError('Special runtime payload')
        if observed!=expected:raise ContractError('Runtime source inventory has missing or undeclared files')
        for name in sorted(expected):
            row=inventory[name];sha=row if isinstance(row,str) else row['sha256']
            self.copy(root,name,prefix+'/'+name,sha)

    def finish(self, *, provenance, components, roles, task_id='D7.1', profile=PROFILE):
        self.check()
        value=dict(version=VERSION,task_id=task_id,profile=profile,files=self.files,
            installed_bytes=self.total,provenance=provenance,components=components,roles=roles,
            payload_installed=True,runtime_qualified=False,launch_ready=False,launch_blockers=list(LAUNCH_BLOCKERS),
            world_constructions=0,gpu_work=0,model_calls=0,pod_calls=0)
        raw=canonical_bytes(value)+b'\n'
        with (self.root/'manifest.json').open('xb') as stream:stream.write(raw)
        (self.root/'manifest.json').chmod(0o444)
        return C3RuntimeBundle(self.root,hashlib.sha256(raw).hexdigest())


@dataclass(frozen=True)
class C3RuntimeBundle:
    directory: Path
    manifest_sha256: str

    def verify(self, *, limits=InstallLimits()):
        from dataclasses import asdict
        from .verification import published_full_verification
        return published_full_verification('shared.c3-payload-v1',
            [str(self.directory), self.manifest_sha256, asdict(limits)], True,
            lambda flag: self._verify_static(limits=limits))

    def _verify_static(self, *, limits=InstallLimits()):
        root=_root(self.directory);end=time.monotonic()+limits.seconds
        FileIdentity('manifest.json',self.manifest_sha256).verify(root)
        value=_json(root/'manifest.json')
        if (value.get('version')!=VERSION or (value.get('task_id'),value.get('profile')) not in (('D7.1',PROFILE),('D8.1',D81_PROFILE))
                or value.get('payload_installed') is not True or value.get('runtime_qualified') is not False
                or value.get('launch_ready') is not False or value.get('launch_blockers')!=list(LAUNCH_BLOCKERS)):
            raise ContractError('Unsupported or falsely qualified C3 runtime installation')
        expected=value['files'];observed=set();total=0
        if len(expected)>limits.max_entries:raise ContractError('Runtime verification entry limit')
        for folder,dirs,names in os.walk(root,followlinks=False):
            for name in dirs+names:
                if time.monotonic()>=end:raise TimeoutError('Runtime verification deadline')
                path=Path(folder)/name;relative=path.relative_to(root).as_posix()
                if path.is_symlink():raise ContractError('Linked installed runtime member')
                if path.is_dir():continue
                if relative=='manifest.json':continue
                if relative not in expected:raise ContractError('Undeclared installed runtime file')
                before=path.stat()
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
                    raise ContractError('Installed runtime requires independent regular files')
                row=expected[relative];total+=before.st_size
                if total>limits.max_bytes or before.st_size!=row['bytes'] or before.st_mode & 0o111!=row['executable_bits']:
                    raise ContractError('Installed runtime byte/mode bounds differ')
                h=hashlib.sha256()
                with path.open('rb') as stream:
                    while block:=stream.read(1024**2):
                        if time.monotonic()>=end:raise TimeoutError('Runtime verification deadline')
                        h.update(block)
                after=path.stat()
                if h.hexdigest()!=row['sha256'] or (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                    raise ContractError('Installed runtime payload drift: '+relative)
                observed.add(relative)
        if observed!=set(expected) or total!=value['installed_bytes']:
            raise ContractError('Installed runtime inventory is incomplete')
        if value['roles']!=ROLE_LAYOUT:raise ContractError('D7.1 role allowlists differ from the fixed installer layout')
        for role,mounts in value['roles'].items():
            if role not in ('development','development_simulator'):raise ContractError('Unknown D7.1 runtime role')
            for mount in mounts:
                relative_path(mount['source'])
                if (mount.get('readonly') is not True or not (root/mount['source']).is_dir()
                        or role=='development' and mount['source'].startswith('simulator/')):
                    raise ContractError('Runtime role isolation layout is invalid')
        self._verify_components(value)
        return value

    def _verify_components(self,value):
        from .c3_public import RELEASE_MANIFEST
        from caesrbench.runtime.probes.blender_runtime import ARCHIVE_SHA256
        root=Path(self.directory);files=value['files'];provenance=value['provenance']
        if value['task_id']=='D8.1':
            return _verify_d81_components(root,value)
        required={'base_runtime/runtime_manifest.json':'base_manifest_sha256',
            'provenance/release_manifest.json':'release_manifest_sha256',
            'provenance/simulator_manifest.json':'simulator_manifest_sha256',
            'provenance/robot_assets_manifest.json':'robot_manifest_sha256',
            'provenance/public_binding.json':'public_receipt_sha256'}
        for name,key in required.items():
            if files.get(name,{}).get('sha256')!=provenance.get(key):
                raise ContractError('Installed component source manifest identity missing/different')
        if provenance['release_manifest_sha256']!=RELEASE_MANIFEST.sha256 or provenance.get('blender_archive_sha256')!=ARCHIVE_SHA256:
            raise ContractError('Original C3 release or Blender pin changed')
        base=_json(root/'base_runtime/runtime_manifest.json')
        if not base.get('python','').startswith('3.12.7 ') or (base.get('numpy'),base.get('scipy'),base.get('torch'))!=('1.26.4','1.13.1','2.6.0+cu124'):
            raise ContractError('Installed base ABI differs from original runtime')
        def equal_tree(prefix,expected):
            actual={p.removeprefix(prefix):row['sha256'] for p,row in files.items() if p.startswith(prefix)}
            if actual!=expected:raise ContractError('Installed source component is incomplete: '+prefix)
        equal_tree('base_runtime/',{**base['files'],'runtime_manifest.json':provenance['base_manifest_sha256']})
        sim=_json(root/'provenance/simulator_manifest.json')
        if sim.get('python_abi')!='cp312' or sim.get('packages')!=SIMULATOR_PINS:
            raise ContractError('Private simulator ABI/pins changed')
        equal_tree('simulator/site-packages/',sim['files'])
        assets=_json(root/'provenance/robot_assets_manifest.json')
        equal_tree('simulator/src/caesrbench/tasks/d7_1_tool_assembly/assets/',
            {**assets['files'],'manifest.json':provenance['robot_manifest_sha256']})
        release=_json(root/'provenance/release_manifest.json')['files']
        generated='simulator/src/caesrbench/runtime/probes/__init__.py'
        for path,row in files.items():
            for prefix in ('agent/src/','simulator/src/'):
                if path.startswith(prefix) and '/assets/' not in path and path!=generated:
                    source='src/'+path.removeprefix(prefix)
                    if release.get(source,{}).get('sha256')!=row['sha256']:
                        raise ContractError('Scientific source differs from frozen release')
        if files.get(generated,{}).get('sha256')!=hashlib.sha256(b'').hexdigest():
            raise ContractError('Generated namespace marker changed')
        agent_prefix='agent/src/caesrbench/tasks/c3_common/'
        expected_agent={agent_prefix+n for n in AGENT_SERVICE_FILES}|{'agent/src/caesrbench/__init__.py','agent/src/caesrbench/tasks/__init__.py'}
        if {p for p in files if p.startswith('agent/src/')}!=expected_agent:
            raise ContractError('Agent service source allowlist changed')
        interface=root/'simulator/src/caesrbench/tasks/d7_1_tool_assembly/interface_mixer_quick.py'
        tree=ast.parse(interface.read_text())
        allow=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
                   and any(isinstance(t,ast.Name) and t.id=='SIMULATOR_SOURCE_FILES' for t in n.targets))
        source_paths={p for p in release if p.startswith('src/caesrbench/tasks/c3_common/') and p.endswith('.py')}
        source_paths.update(SIMULATOR_SUPPORT_FILES)
        source_paths.update('src/caesrbench/tasks/d7_1_tool_assembly/'+n for n in allow)
        expected_sim={'simulator/'+p for p in source_paths}|{generated}
        if {p for p in files if p.startswith('simulator/src/') and '/assets/' not in p}!=expected_sim:
            raise ContractError('Simulator source closure differs from its frozen allowlist')
        public=_json(root/'provenance/public_binding.json')
        equal_tree('public/',public['public_files'])
        if (public['context_sha256']!=provenance['context_sha256']
                or public['profile_sha256']!=provenance['profile_sha256']
                or files['provenance/context.json']['sha256']!=public['context_file_sha256']):
            raise ContractError('Installed public/context identity differs')
        for required_file in ('base_runtime/opt/python/bin/python','simulator/blender/root/opt/blender/blender'):
            if not files.get(required_file,{}).get('executable_bits'):
                raise ContractError('Required runtime executable is absent')

    def role_layout(self, role):
        value=self.verify()
        if role not in value['roles']:raise ContractError('Unknown D7.1 role')
        return tuple(dict(row,source_root=str(self.directory/row['source'])) for row in value['roles'][role])

    def require_launch_ready(self):
        self.verify()
        raise ContractError('C3 runtime is installed but role deployment/loader/GPU qualification remains blocked')


def _sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def install_d71_runtime(*, release_root, base_runtime, base_manifest_sha256,
        blender_archive, blender_system_root, public_package, profile, destination, limits=InstallLimits()):
    """Copy complete frozen payloads and the selected versioned public package.

    Source manifests, official archive and scientific files are immutable inputs.
    The archive is only decoded; no installer, ldd, renderer or engine is run.
    Original host system-library bytes from the existing Blender installation
    are bound separately, never presented as an NVIDIA/OS compatibility proof.
    """
    from .c3_public import RELEASE_MANIFEST
    from caesrbench.runtime.probes import blender_runtime
    release_root,base_runtime=_root(release_root),_root(base_runtime)
    blender_archive,blender_system_root=_root(blender_archive),_root(blender_system_root)
    if profile.task_id!='D7.1':raise ContractError('This installer is restricted to original D7.1')
    public_package.verify(profile)
    RELEASE_MANIFEST.verify(release_root)
    release=_json(release_root/'RELEASE_MANIFEST.json')['files']
    FileIdentity('runtime_manifest.json',base_manifest_sha256).verify(base_runtime)
    base=_json(base_runtime/'runtime_manifest.json')
    if (not base.get('python','').startswith('3.12.7 ') or base.get('numpy')!='1.26.4'
            or base.get('scipy')!='1.13.1' or base.get('torch')!='2.6.0+cu124'):
        raise ContractError('Original C3 base Python/numerical ABI mismatch')
    sim_name='data/c3/runtime/simulator/manifest.json'
    FileIdentity(sim_name,release[sim_name]['sha256']).verify(release_root)
    sim=_json(release_root/sim_name)
    if sim.get('python_abi')!='cp312' or sim.get('packages')!=SIMULATOR_PINS:
        raise ContractError('Original private simulator Python/package pins differ')
    if blender_archive.stat().st_size>500*1024**2 or _sha(blender_archive)!=blender_runtime.ARCHIVE_SHA256:
        raise ContractError('Blender 4.5.3 official archive identity mismatch')
    asset_name='data/c3/d71/robot_assets/manifest.json'
    FileIdentity(asset_name,release[asset_name]['sha256']).verify(release_root)
    assets=_json(release_root/asset_name)
    installer=BoundedInstaller(destination,limits)
    try:
        installer.manifest_tree(base_runtime,{**base['files'],'runtime_manifest.json':base_manifest_sha256},'base_runtime')
        installer.manifest_tree(release_root/'data/c3/runtime/simulator/site-packages',sim['files'],'simulator/site-packages')
        installer.copy(release_root,sim_name,'provenance/simulator_manifest.json',release[sim_name]['sha256'])
        installer.copy(release_root,asset_name,'provenance/robot_assets_manifest.json',release[asset_name]['sha256'])
        installer.copy(release_root,'RELEASE_MANIFEST.json','provenance/release_manifest.json',RELEASE_MANIFEST.sha256)
        common='src/caesrbench/tasks/c3_common/'
        interface='src/caesrbench/tasks/d7_1_tool_assembly/interface_mixer_quick.py'
        FileIdentity(interface,release[interface]['sha256']).verify(release_root)
        tree=ast.parse((release_root/interface).read_text())
        allow=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
                   and any(isinstance(t,ast.Name) and t.id=='SIMULATOR_SOURCE_FILES' for t in n.targets))
        selected=[name for name in release if name.startswith(common) and name.endswith('.py')]
        selected += ['src/caesrbench/tasks/d7_1_tool_assembly/'+name for name in allow]
        selected += list(SIMULATOR_SUPPORT_FILES)
        for name in sorted(set(selected)):
            if name not in release:raise ContractError('Frozen simulator source closure missing: '+name)
            installer.copy(release_root,name,'simulator/src/'+name.removeprefix('src/'),release[name]['sha256'])
        installer.stream(io.BytesIO(b''),'simulator/src/caesrbench/runtime/probes/__init__.py',size=0)
        for name in (*('src/caesrbench/__init__.py','src/caesrbench/tasks/__init__.py'),*(common+n for n in AGENT_SERVICE_FILES)):
            installer.copy(release_root,name,'agent/src/'+name.removeprefix('src/'),release[name]['sha256'])
        for name,sha in assets['files'].items():
            installer.copy(release_root,'data/c3/d71/robot_assets/'+name,
                'simulator/src/caesrbench/tasks/d7_1_tool_assembly/assets/'+name,sha)
        installer.copy(release_root,asset_name,'simulator/src/caesrbench/tasks/d7_1_tool_assembly/assets/manifest.json',release[asset_name]['sha256'])
        public_receipt=public_package.receipt()
        installer.manifest_tree(public_package.public,public_receipt['public_files'],'public')
        for name in ('public_binding.json','context.json'):
            installer.copy(public_package.directory,name,'provenance/'+name,_sha(public_package.directory/name))
        links=[];archive_count=0;archive_bytes=0
        with tarfile.open(blender_archive,'r:xz') as archive:
            for item in archive:
                installer.check();archive_count+=1
                if archive_count>50000:raise ContractError('Blender archive entry limit')
                parts=blender_runtime._member_parts(item)
                name='/'.join(parts[1:]).rstrip('/')
                if not name or item.isdir():continue
                relative_path(name)
                if item.issym():
                    if not item.linkname or '/' in item.linkname or '\\' in item.linkname or item.linkname in ('.','..'):
                        raise ContractError('Unsafe Blender archive link')
                    links.append((item,name));continue
                if not item.isfile():raise ContractError('Nonregular Blender archive member')
                archive_bytes+=item.size
                if archive_bytes>2500*1024**2:raise ContractError('Blender archive byte limit')
                with archive.extractfile(item) as stream:
                    installer.stream(stream,'simulator/blender/root/opt/blender/'+name,
                        size=item.size,executable_bits=item.mode & 0o111)
            for item,name in links:
                target=blender_runtime._regular_member(archive,item)
                archive_bytes+=target.size
                if archive_bytes>2500*1024**2:raise ContractError('Blender archive byte limit')
                source='simulator/blender/root/opt/blender/'+'/'.join(blender_runtime._member_parts(target)[1:])
                installer.copy(installer.root,source,'simulator/blender/root/opt/blender/'+name,installer.files[source]['sha256'])
        system_sources={}
        for prefix in ('lib','lib64','usr/lib'):
            root=blender_system_root/prefix
            if not root.is_dir():continue
            for path in sorted(root.rglob('*')):
                if path.is_symlink():raise ContractError('Linked external Blender dependency')
                if path.is_file():
                    name=path.relative_to(blender_system_root).as_posix();sha=_sha(path)
                    installer.copy(blender_system_root,name,'simulator/blender/root/'+name,sha)
                    system_sources[name]=sha
        result=installer.finish(provenance=dict(release_manifest_sha256=RELEASE_MANIFEST.sha256,
            base_manifest_sha256=base_manifest_sha256,simulator_manifest_sha256=release[sim_name]['sha256'],
            robot_manifest_sha256=release[asset_name]['sha256'],blender_archive_sha256=blender_runtime.ARCHIVE_SHA256,
            renderer_external_library_sha256=system_sources,public_receipt_sha256=public_package.receipt_sha256,
            context_sha256=public_package.context.sha256,profile_sha256=profile.sha256),
            components=dict(base_python='3.12.7',python_abi='cp312',simulator_packages=SIMULATOR_PINS,
                blender_version='4.5.3',agent_service_files=list(AGENT_SERVICE_FILES),simulator_task_sources=list(allow)),roles=ROLE_LAYOUT)
        result.verify(limits=limits)
        return result
    except BaseException:
        # An incomplete tree cannot acquire a success manifest or be mistaken
        # for a bundle. Keep no partial giant payload after a bounded failure.
        shutil.rmtree(installer.root)
        raise


def _d81_projection(release, interface):
    """Original simulator_tree allowlist, read statically without importing physics."""
    folder='src/caesrbench/tasks/d8_1_cable_assembly/'
    tree=ast.parse(interface)
    assignments={target.id:node.value for node in tree.body if isinstance(node,ast.Assign)
                 for target in node.targets if isinstance(target,ast.Name)}
    allowed=ast.literal_eval(assignments['SIMULATOR_SOURCE_FILES'])
    selected={name:'simulator/'+name for name in release
              if name.startswith('src/caesrbench/tasks/c3_common/') and name.endswith('.py')}
    selected.update({name:'simulator/'+name for name in SIMULATOR_SUPPORT_FILES})
    selected.update({folder+name:'simulator/'+folder+name for name in allowed})
    selected[folder+'contract.json']='simulator/'+folder+'contract.json'
    assets=assignments['SIMULATOR_ASSET_FILES']
    if not isinstance(assets,ast.Dict):raise ContractError('D8.1 original asset map required')
    for key,node in zip(assets.keys,assets.values):
        name=ast.literal_eval(key);relative_path(name)
        if (not isinstance(node,ast.BinOp) or not isinstance(node.op,ast.Div)
                or not isinstance(node.left,ast.Name) or node.left.id not in ('ROOT','HERE')):
            raise ContractError('Unsupported frozen D8.1 asset expression')
        source=ast.literal_eval(node.right);relative_path(source)
        if node.left.id=='HERE':source=folder+source
        if source in selected:raise ContractError('Duplicate D8.1 asset projection')
        selected[source]='simulator/'+folder+'assets/'+name
    if any(name not in release for name in selected):
        raise ContractError('Frozen release lacks required D8.1 simulator bytes')
    return selected


def _verify_d81_components(root,value):
    from .c3_public import RELEASE_MANIFEST
    files=value['files'];p=value['provenance']
    donor=_json(root/'provenance/donor_manifest.json')
    if (files['provenance/donor_manifest.json']['sha256']!=p['donor_manifest_sha256']
            or donor.get('task_id')!='D7.1' or donor.get('profile')!=PROFILE
            or donor.get('version')!=VERSION):raise ContractError('D8.1 dependency donor differs')
    prefixes=('base_runtime/','agent/','simulator/site-packages/','simulator/blender/')
    expected={name:row for name,row in donor['files'].items() if name.startswith(prefixes)}
    actual={name:row for name,row in files.items() if name.startswith(prefixes)}
    if actual!=expected:raise ContractError('D8.1 changed original dependency or agent isolation bytes')
    if (p['release_manifest_sha256']!=RELEASE_MANIFEST.sha256
            or files['provenance/release_manifest.json']['sha256']!=RELEASE_MANIFEST.sha256):
        raise ContractError('Original D8.1 release differs')
    release=_json(root/'provenance/release_manifest.json')['files']
    interface=root/'simulator/src/caesrbench/tasks/d8_1_cable_assembly/interface.py'
    projection=_d81_projection(release,interface.read_text())
    expected={target:release[source]['sha256'] for source,target in projection.items()}
    expected['simulator/src/caesrbench/runtime/probes/__init__.py']=hashlib.sha256(b'').hexdigest()
    actual={name:row['sha256'] for name,row in files.items() if name.startswith('simulator/src/')}
    if actual!=expected:raise ContractError('D8.1 scientific source/asset projection differs')
    public=_json(root/'provenance/public_binding.json')
    if ({name.removeprefix('public/'):row['sha256'] for name,row in files.items() if name.startswith('public/')}
            !=public['public_files'] or public['profile_sha256']!=p['profile_sha256']
            or public['context_sha256']!=p['context_sha256']
            or files['provenance/context.json']['sha256']!=public['context_file_sha256']):
        raise ContractError('D8.1 public/context provenance differs')
    from .c3_contract import C3ContractContext
    context=C3ContractContext.from_dict(_json(root/'provenance/context.json'))
    if context.sha256!=p['context_sha256'] or context.contract.task_id!='D8.1':
        raise ContractError('D8.1 explicit contract context differs')


def install_d81_runtime(*, dependency_bundle, release_root, public_package, profile,
                        destination, limits=InstallLimits()):
    """New D8.1 payload using a verified original D7 dependency installation.

    Only the unchanged base Python, private package ABI, Blender 4.5.3 and minimal
    agent service files are reused. D8 sources/assets come from its exact frozen
    simulator allowlist. Copies are independent files; no donor mutation/links.
    """
    from .c3_public import RELEASE_MANIFEST
    if profile.task_id!='D8.1':raise ContractError('Explicit D8.1 profile required')
    public_package.verify(profile)
    donor=dependency_bundle.verify(limits=limits)
    if donor['task_id']!='D7.1':raise ContractError('Original D7.1 dependency donor required')
    release_root=_root(release_root);RELEASE_MANIFEST.verify(release_root)
    release=_json(release_root/'RELEASE_MANIFEST.json')['files']
    interface='src/caesrbench/tasks/d8_1_cable_assembly/interface.py'
    FileIdentity(interface,release[interface]['sha256']).verify(release_root)
    projection=_d81_projection(release,(release_root/interface).read_text())
    installer=BoundedInstaller(destination,limits)
    try:
        for name,row in donor['files'].items():
            if name.startswith(('base_runtime/','agent/','simulator/site-packages/','simulator/blender/')):
                installer.copy(dependency_bundle.directory,name,name,row['sha256'])
        installer.copy(dependency_bundle.directory,'manifest.json','provenance/donor_manifest.json',dependency_bundle.manifest_sha256)
        installer.copy(release_root,'RELEASE_MANIFEST.json','provenance/release_manifest.json',RELEASE_MANIFEST.sha256)
        for source,target in projection.items():installer.copy(release_root,source,target,release[source]['sha256'])
        installer.stream(io.BytesIO(b''),'simulator/src/caesrbench/runtime/probes/__init__.py',size=0)
        receipt=public_package.receipt()
        installer.manifest_tree(public_package.public,receipt['public_files'],'public')
        for name in ('public_binding.json','context.json'):
            installer.copy(public_package.directory,name,'provenance/'+name,_sha(public_package.directory/name))
        result=installer.finish(task_id='D8.1',profile=D81_PROFILE,roles=ROLE_LAYOUT,
            components=donor['components']|{'simulator_task_sources':list(projection)},
            provenance=dict(donor_manifest_sha256=dependency_bundle.manifest_sha256,
                release_manifest_sha256=RELEASE_MANIFEST.sha256,profile_sha256=profile.sha256,
                context_sha256=public_package.context.sha256,public_receipt_sha256=public_package.receipt_sha256))
        result.verify(limits=limits)
        return result
    except BaseException:
        shutil.rmtree(installer.root)
        raise
