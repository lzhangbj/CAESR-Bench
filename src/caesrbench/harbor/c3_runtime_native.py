"""Offline D7.1 native service installation and pre-activation dependency proof.

The OCI image is the existing native backend's immutable image. System libraries
are a separately identified maintainer snapshot, NOT claimed to be OCI contents.
No function allocates a Pod, loads a GPU library or constructs a World.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
import zipfile

from .c3_runtime import (BoundedInstaller, C3RuntimeBundle, InstallLimits,
                         ROLE_LAYOUT, _json, _root)
from .schema import ContractError, FileIdentity, canonical_bytes, relative_path

VERSION = 'harbor-c3-native-installation-v2'
IMAGE = __import__('caesrbench.site_config', fromlist=['POD_IMAGE']).POD_IMAGE
DRIVER_VERSION = '580.105.08'
NATIVE = '/workspace/session/c3-native'
PRIVATE = '/workspace/session/c3-private'
REVIEWED_SOURCES = tuple('src/caesrbench/tasks/c3_common/'+name for name in
    ('wave1_profiles.py','contract_gateway.py','session.py','harbor_bridge.py','effective_contract.py'))
D81_REVIEWED_SOURCES = REVIEWED_SOURCES + tuple('src/caesrbench/tasks/'+name for name in
    ('c3_common/artifact_identity.py','c3_common/wave1_replay.py','d8_1_cable_assembly/submission.py'))
AGENT_REPLACEMENTS = ('session.py','harbor_bridge.py')
SEEDS = ('ld-linux-x86-64.so.2','libc.so.6','libm.so.6','libpthread.so.0',
    'libdl.so.2','librt.so.1','libutil.so.1','libEGL.so.1','libGLdispatch.so.0',
    'libEGL_nvidia.so.0','libcuda.so.1','libnvidia-ml.so.1',
    'libnvidia-eglcore.so.'+DRIVER_VERSION,'libnvidia-glsi.so.'+DRIVER_VERSION,
    'libnvidia-gpucomp.so.'+DRIVER_VERSION,'libnvidia-ptxjitcompiler.so.1','libnvidia-nvvm.so.4')
SYSTEM_DIRS = ('usr/lib/x86_64-linux-gnu','lib/x86_64-linux-gnu','lib64','usr/lib64')
ROLES = tuple(ROLE_LAYOUT)
PILLOW_SHA256 = '86dcb5a1eb778d8b25659d5e4341269e8590ad6b4e8b44d9f4b07f8d136c414a'
PILLOW_NAME = 'pillow-10.4.0-cp312-cp312-manylinux_2_28_x86_64.whl'
PROVISIONED = 'native/provisioned/guest/'
DRIVER = re.compile(r'^(?:libcuda(?:\.|$)|libnvidia)')
BLENDER_LIBRARIES = (NATIVE+'/lib:'+PRIVATE+'/blender/root/opt/blender/lib:'+
    PRIVATE+'/blender/root/lib/x86_64-linux-gnu:'+PRIVATE+'/blender/root/usr/lib/x86_64-linux-gnu')
# An explicitly invoked ELF loader owns /proc/self/exe. Blender consequently
# cannot discover its adjacent resources from its program path; --argv0 alone
# does not repair that. Point its supported resource selector at the unchanged
# exact 4.5.3 installation, including Python, scripts and color-management data.
BLENDER_RESOURCES = PRIVATE+'/blender/root/opt/blender/4.5'
BLENDER_WRAPPER = ('#!/bin/sh\nexport BLENDER_SYSTEM_RESOURCES='+BLENDER_RESOURCES+
    '\nexec '+NATIVE+'/lib/ld-linux-x86-64.so.2 --library-path '+
    BLENDER_LIBRARIES+' '+PRIVATE+'/blender/root/opt/blender/blender "$@"\n')


def startup_diagnostics_identity():
    from . import c3_startup_overlay
    return dict(schema='harbor-d71-startup-diagnostics-v1',
        original_source_sha256=c3_startup_overlay.ORIGINAL_SHA256,
        overlay_sha256=_sha(c3_startup_overlay.__file__),
        overlay_path='native/startup/harbor_c3_startup.py',
        original_renderer_connect_seconds=120, max_logs=4, max_log_bytes=1024**2)


def _sha(path, *, deadline=None):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(1024**2):
            if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('Native file verification deadline')
            h.update(block)
    return h.hexdigest()


def system_closure(system_root, *, seconds=60, max_entries=128, readelf='/usr/bin/readelf'):
    """Read DT_NEEDED, never ldd/execute libraries; preserve dlopen seed aliases."""
    root=_root(system_root);end=time.monotonic()+seconds;queue=list(SEEDS);rows={}
    while queue:
        if time.monotonic()>=end:raise TimeoutError('System library inspection deadline')
        name=queue.pop(0)
        if name in rows:continue
        if not re.fullmatch(r'[A-Za-z0-9_.+-]+',name) or len(rows)>=max_entries:
            raise ContractError('Unsafe or excessive system dependency')
        matches=[root/d/name for d in SYSTEM_DIRS if (root/d/name).exists()]
        if not matches:raise ContractError('Missing explicit system dependency: '+name)
        path=matches[0].resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ContractError('System dependency escapes source root')
        with path.open('rb') as stream:
            if stream.read(4)!=b'\x7fELF':raise ContractError('System dependency is not ELF: '+name)
        result=subprocess.run([readelf,'-d',str(path)],capture_output=True,text=True,
            timeout=max(.01,min(10,end-time.monotonic())),env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        if result.returncode or len(result.stdout)>1024**2:raise ContractError('Cannot inspect ELF dependency')
        needed=re.findall(r'\(NEEDED\).*?\[([^\]]+)\]',result.stdout)
        rows[name]=dict(source=path.relative_to(root).as_posix(),sha256=_sha(path,deadline=end),
                        bytes=path.stat().st_size,needed=needed)
        queue.extend(needed)
    return rows


# Executed only by a future trusted outer-Pod preparer. No ctypes, nvidia-smi,
# World, RPC, model, network or driver initialization. Result is not a GPU test.
PROBE = r'''import hashlib,json,pathlib,re,sys,time
seconds=int(sys.argv[4])
if not 1<=seconds<=3900:raise ValueError('finite deployment verification bound required')
end=time.monotonic()+seconds
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  while b:=f.read(1048576):
   if time.monotonic()>=end:raise TimeoutError('deployment verification deadline')
   h.update(b)
 return h.hexdigest()
metadata=pathlib.Path(sys.argv[1]);expected=sys.argv[2];role=sys.argv[3]
if metadata.stat().st_size>32*1024**2:raise ValueError('deployment metadata bound')
if digest(metadata)!=expected:raise ValueError('deployment metadata identity')
value=json.loads(metadata.read_text());rows=value['roles'][role];observed={}
if len(rows)>100000 or sum(r['bytes'] for r in rows.values())>16*1024**3:raise ValueError('deployment inventory bound')
for name,row in rows.items():
 p=pathlib.Path(name)
 if p.is_symlink() or not p.is_file() or any(x.is_symlink() for x in p.parents):raise ValueError('linked/missing deployment file: '+name)
 st=p.stat()
 if st.st_size!=row['bytes'] or st.st_mode&0o111!=row['executable_bits'] or digest(p)!=row['sha256']:raise ValueError('deployment file drift: '+name)
 observed[name]=row
driver=pathlib.Path('/proc/driver/nvidia/version').read_text()
match=re.search(r'Kernel Module for x86_64\s+(\d+\.\d+\.\d+)',driver)
if not match:raise ValueError('unrecognized NVIDIA kernel identity')
injected={}
for name in ('libcuda.so.1','libnvidia-ml.so.1','libEGL_nvidia.so.0'):
 paths=[pathlib.Path(d)/name for d in ('/usr/lib/x86_64-linux-gnu','/usr/local/nvidia/lib64','/lib/x86_64-linux-gnu')]
 paths=[p for p in paths if p.is_file()]
 if not paths:raise ValueError('NVIDIA injection missing: '+name)
 injected[name]=digest(paths[0])
raw=json.dumps(observed,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
print(json.dumps(dict(version=value['version'],role=role,files=len(observed),inventory_sha256=hashlib.sha256(raw).hexdigest(),driver_version=match.group(1),injected_driver_sha256=injected,gpu_initialized=False)))
'''


def _roles(task_id='D7.1'):
    roles=deepcopy(ROLE_LAYOUT)
    for role,mounts in roles.items():
        for row in mounts:
            row['source']='payload/'+row['source']
            if row['target']=='/public':row['target']='/runtime/public'
            if row['target']==PRIVATE+'/src':row['source']='services/'+role+'/src'
        mounts.append(dict(source='native',target=NATIVE,readonly=True))
    if task_id=='D8.1':roles['replay']=deepcopy(roles['development_simulator'])
    elif task_id!='D7.1':raise ContractError('Unsupported native task installation')
    return roles


@dataclass(frozen=True)
class NativeC3Runtime:
    directory: Path
    manifest_sha256: str

    def verify(self, *, full=True, limits=InstallLimits()):
        from dataclasses import asdict
        from .verification import published_full_verification
        return published_full_verification('shared.c3-native-runtime-v1',
            [str(self.directory), self.manifest_sha256, asdict(limits)], full,
            lambda flag: self._verify_static(full=flag, limits=limits))

    def _verify_static(self, *, full=True, limits=InstallLimits()):
        root=_root(self.directory);FileIdentity('manifest.json',self.manifest_sha256).verify(root)
        value=_json(root/'manifest.json')
        FileIdentity('payload/manifest.json',value.get('base_manifest_sha256','')).verify(root)
        task_id=_json(root/'payload/manifest.json')['task_id']
        if (value.get('version')!=VERSION or value.get('image')!=IMAGE or value.get('driver_version')!=DRIVER_VERSION
            or value.get('roles')!=_roles(task_id) or value.get('runtime_qualified') is not False
            or value.get('production_authorized') is not False):
            raise ContractError('Unsupported or falsely qualified native installation')
        if set(value.get('reviewed_sources',{}))!=set(D81_REVIEWED_SOURCES if task_id=='D8.1' else REVIEWED_SOURCES):
            raise ContractError('Incomplete reviewed service source closure')
        if value.get('provisioning',{}).get('pillow_sha256')!=PILLOW_SHA256:
            raise ContractError('Original Pillow installation identity missing')
        diagnostics=value.get('startup_diagnostics')
        if diagnostics is not None:
            expected=startup_diagnostics_identity()
            bridge='services/development_simulator/src/caesrbench/tasks/c3_common/blender_bridge.py'
            if (task_id!='D7.1' or diagnostics!=expected
                or value['files'].get(expected['overlay_path'],{}).get('sha256')!=expected['overlay_sha256']
                or value['files'].get(bridge,{}).get('sha256')!=expected['original_source_sha256']):
                raise ContractError('Startup diagnostics overlay/original source identity differs')
        for name in ('python','python3','d43-exec','awk','ffmpeg'):
            if PROVISIONED+'usr/bin/'+name not in value['files']:
                raise ContractError('Generated native launcher missing')
        if not set(SEEDS)<=set(value.get('system_libraries',{})):
            raise ContractError('Incomplete native system closure')
        for name,raw in (('native/probe.py',PROBE.encode()),('native/bin/blender',BLENDER_WRAPPER.encode())):
            if value['files'].get(name,{}).get('sha256')!=hashlib.sha256(raw).hexdigest():
                raise ContractError('Native trusted launcher/probe source differs')
        for name,row in value['system_libraries'].items():
            if any(n not in value['system_libraries'] for n in row['needed']):
                raise ContractError('Unresolved ELF dependency')
            if value['files'].get('native/lib/'+name,{}).get('sha256')!=row['sha256']:
                raise ContractError('System library identity differs')
        for role in ROLES:
            for source,sha in value['reviewed_sources'].items():
                name=source.rsplit('/',1)[-1]
                if role=='development' and name not in AGENT_REPLACEMENTS:continue
                path='services/'+role+'/src/'+source.removeprefix('src/')
                if value['files'].get(path,{}).get('sha256')!=sha:raise ContractError('Service replacement missing')
        if not full:return value
        end=time.monotonic()+limits.seconds;total=0;observed=set()
        for folder,dirs,names in os.walk(root,followlinks=False):
            for name in dirs+names:
                if time.monotonic()>=end:raise TimeoutError('Native runtime verification deadline')
                path=Path(folder)/name;relative=path.relative_to(root).as_posix()
                if path.is_symlink():raise ContractError('Linked native installation file')
                if path.is_dir():continue
                if relative=='manifest.json':continue
                row=value['files'].get(relative);st=path.stat()
                if (row is None or st.st_size>limits.max_bytes-total or not stat.S_ISREG(st.st_mode) or st.st_nlink!=1
                    or st.st_size!=row['bytes'] or st.st_mode&0o111!=row['executable_bits']
                    or _sha(path,deadline=end)!=row['sha256']):raise ContractError('Native payload drift: '+relative)
                observed.add(relative);total+=st.st_size
                if total>limits.max_bytes or len(observed)>limits.max_entries:raise ContractError('Native verification bounds')
        if observed!=set(value['files']) or total!=value['installed_bytes']:
            raise ContractError('Native runtime inventory incomplete')
        base=C3RuntimeBundle(root/'payload',value['base_manifest_sha256']).verify(limits=limits)
        for role,old in (('development','agent/src/'),('development_simulator','simulator/src/')):
            expected={name.removeprefix(old):row['sha256'] for name,row in base['files'].items() if name.startswith(old)}
            expected.update({name.removeprefix('src/'):sha for name,sha in value['reviewed_sources'].items()
                if role!='development' or name.rsplit('/',1)[-1] in AGENT_REPLACEMENTS})
            prefix='services/'+role+'/src/'
            actual={name.removeprefix(prefix):row['sha256'] for name,row in value['files'].items() if name.startswith(prefix)}
            if actual!=expected:raise ContractError('Unexpected/missing service source or private role leak')
        metadata=_json(root/'native/deployment.json')
        if metadata!=_deployment(value['files'],value['roles']):raise ContractError('Deployment projection differs')
        return value

    def role_layout(self,role):
        value=self.verify(full=False)
        if role not in value['roles']:raise ContractError('Installed native role required')
        return [dict(row,source_root=str(Path(self.directory)/row['source'])) for row in value['roles'][role]]

    def verify_host_preparation_sources(self):
        """Check original prepare's host tool inputs before any Pod allocation."""
        value=self.verify(full=False);record=value['provisioning']
        for name,path in record['host_executables'].items():
            found=shutil.which(name)
            if found is None or str(Path(found).resolve())!=path:
                raise ContractError('Host preparation executable changed: '+name)
        for name,sha in record['host_sources'].items():
            if _sha(name)!=sha:raise ContractError('Host preparation dependency changed: '+name)
        # Avoid ldd instrumentation changing the original ffmpeg closure.
        if os.environ.get('LD_PRELOAD') or os.environ.get('LD_AUDIT'):
            raise ContractError('Host preparation loader instrumentation is unsupported')
        return dict(host_sources_verified=len(record['host_sources']),runtime_qualified=False)

    def seed_dependency_cache(self,cache_root):
        """Use the sealed original wheel; no downloader or external cache escape."""
        value=self.verify(full=False);root=_root(cache_root);wheel=root/'wheels'/PILLOW_NAME
        source=Path(self.directory)/'native/provisioned'/PILLOW_NAME
        if _sha(source)!=PILLOW_SHA256:raise ContractError('Sealed Pillow wheel drift')
        root.mkdir(parents=True,exist_ok=True);(root/'wheels').mkdir(exist_ok=True)
        if wheel.is_symlink() or (root/'wheels').is_symlink():raise ContractError('Linked dependency cache')
        if wheel.exists():
            if _sha(wheel)!=PILLOW_SHA256:raise ContractError('Cached Pillow wheel differs')
        else:
            with source.open('rb') as src,wheel.open('xb') as dst:shutil.copyfileobj(src,dst,1024**2)
        return dict(path=str(wheel),bytes=wheel.stat().st_size,sha256=PILLOW_SHA256)

    def service_command(self,role,module,config):
        value=self.verify(full=False)
        if role not in value['roles'] or module!='caesrbench.tasks.c3_common.session':raise ContractError('Original C3 session service required')
        if not isinstance(config,str) or not config.startswith(PRIVATE+'/') or '..' in config.split('/'):
            raise ContractError('Trusted private service configuration required')
        libs=NATIVE+'/lib:/runtime/opt/lib'
        env=dict(PYTHONHOME='/runtime/opt/python',PYTHONPATH=PRIVATE+'/src',
            LD_LIBRARY_PATH=libs,PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',
            OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
            TMPDIR=PRIVATE+'/tmp',LC_ALL='C')
        if role in ('development_simulator','replay'):
            env.update(PYTHONPATH=PRIVATE+'/src:'+PRIVATE+'/site-packages',MUJOCO_GL='egl',
                       __EGL_VENDOR_LIBRARY_FILENAMES=NATIVE+'/egl_vendor.json')
        mode='proxy' if role=='development' else 'server'
        if role=='development_simulator' and value.get('startup_diagnostics'):
            env['PYTHONPATH'] = NATIVE+'/startup:'+env['PYTHONPATH']
            env['PYTHONSAFEPATH']='1'
            module='harbor_c3_startup'
        return dict(argv=[NATIVE+'/lib/ld-linux-x86-64.so.2','--library-path',libs,
            '/runtime/opt/python/bin/python','-m',module,mode,'--config',config],env=env)

    def patch_pod_spec(self,spec):
        self.verify(full=False);result=deepcopy(spec);containers=result['spec']['containers']
        if len(containers)!=1 or containers[0].get('image')!=IMAGE:raise ContractError('Fixed original native OCI image required')
        env=containers[0].setdefault('env',[])
        rows=[row for row in env if row.get('name')=='NVIDIA_DRIVER_CAPABILITIES']
        if len(rows)>1:raise ContractError('Duplicate NVIDIA capability declaration')
        if rows:rows[0]['value']='compute,utility,graphics'
        else:env.append(dict(name='NVIDIA_DRIVER_CAPABILITIES',value='compute,utility,graphics'))
        return result

    def blender_config(self):
        """Pass into original server config; renderer uses the pinned loader too."""
        self.verify(full=False)
        return dict(blender=NATIVE+'/bin/blender',blender_lib=NATIVE+'/lib')

    def probe_command(self,role,*,seconds=600):
        value=self.verify(full=False)
        if role not in value['roles'] or type(seconds) is not int or not 1<=seconds<=3900:
            raise ContractError('Unknown runtime role or unbounded verification')
        return ['python3',NATIVE+'/probe.py',NATIVE+'/deployment.json',
                value['files']['native/deployment.json']['sha256'],role,str(seconds)]

    def verify_deployment(self,observation,*,image_id):
        value=self.verify(full=False)
        # Kubernetes runtimes may prefix the immutable repository digest.
        if image_id not in (IMAGE,'docker-pullable://'+IMAGE):raise ContractError('Observed OCI identity differs')
        role=observation.get('role')
        if role not in value['roles']:raise ContractError('Observed role differs')
        FileIdentity('native/deployment.json',value['files']['native/deployment.json']['sha256']).verify(self.directory)
        metadata=_json(Path(self.directory)/'native/deployment.json');expected=metadata['roles'][role]
        injected={name:value['system_libraries'][name]['sha256'] for name in
                  ('libcuda.so.1','libnvidia-ml.so.1','libEGL_nvidia.so.0')}
        if observation!=dict(version=VERSION,role=role,files=len(expected),
                inventory_sha256=hashlib.sha256(canonical_bytes(expected)).hexdigest(),
                driver_version=DRIVER_VERSION,injected_driver_sha256=injected,gpu_initialized=False):
            raise ContractError('Native deployment identity/driver proof incomplete')
        return dict(dependencies_verified=True,role=role,runtime_qualified=False,
                    production_authorized=False,manifest_sha256=self.manifest_sha256)


def _deployment(files,roles):
    result={}
    for role,mounts in roles.items():
        rows={}
        for mount in mounts:
            prefix=mount['source']+'/'
            for name,row in files.items():
                if name.startswith(prefix) and name!='native/deployment.json':
                    if mount['source']=='payload/base_runtime':
                        relative=name.removeprefix(prefix)
                        if (relative=='runtime_manifest.json' or DRIVER.match(Path(relative).name)
                                or PROVISIONED+relative in files):continue
                    target=mount['target']+'/'+name.removeprefix(prefix)
                    if target in rows:raise ContractError('Overlapping role deployment')
                    rows[target]=dict(sha256=row['sha256'],bytes=row['bytes'],executable_bits=row['executable_bits'])
        for name,row in files.items():
            if name.startswith(PROVISIONED):
                rows['/runtime/'+name.removeprefix(PROVISIONED)]=dict(
                    sha256=row['sha256'],bytes=row['bytes'],executable_bits=row['executable_bits'])
        result[role]=rows
    return dict(version=VERSION,roles=result)


def install_native_d71(*,base_bundle,reviewed_source_root,reviewed_sources,system_root,
                       destination,pillow_wheel,awk_bundle,media_bundle,host_sources,host_executables,
                       limits=InstallLimits(),startup_diagnostics=False):
    """Materialize a new self-contained deployment; original bundle stays intact."""
    base=base_bundle.verify(limits=limits)
    if type(startup_diagnostics) is not bool:raise ContractError('Explicit startup diagnostics selection required')
    diagnostics=startup_diagnostics_identity() if startup_diagnostics else None
    if diagnostics:
        bridge='simulator/src/caesrbench/tasks/c3_common/blender_bridge.py'
        if base['task_id']!='D7.1' or base['files'].get(bridge,{}).get('sha256')!=diagnostics['original_source_sha256']:
            raise ContractError('Exact original D7.1 Blender bridge required for diagnostics')
    selected=D81_REVIEWED_SOURCES if base['task_id']=='D8.1' else REVIEWED_SOURCES
    if set(reviewed_sources)!=set(selected):raise ContractError('Exact reviewed source inventory required')
    for name,sha in reviewed_sources.items():FileIdentity(name,sha).verify(reviewed_source_root)
    closure=system_closure(system_root);source=_root(system_root)
    if _sha(pillow_wheel)!=PILLOW_SHA256:raise ContractError('Pinned original Pillow wheel required')
    if set(host_executables)!={'awk','ffmpeg'} or not host_sources:
        raise ContractError('Explicit host preparation closure required')
    for name,sha in host_sources.items():
        if not Path(name).is_absolute() or _sha(name)!=sha:raise ContractError('Host preparation source drift')
    installer=BoundedInstaller(destination,limits)
    try:
        installer.manifest_tree(base_bundle.directory,
            {**base['files'],'manifest.json':base_bundle.manifest_sha256},'payload')
        for role,old in (('development','agent/src/'),('development_simulator','simulator/src/')):
            replaced={name.removeprefix('src/'):sha for name,sha in reviewed_sources.items()
                if role!='development' or name.rsplit('/',1)[-1] in AGENT_REPLACEMENTS}
            for name,row in base['files'].items():
                if name.startswith(old) and name.removeprefix(old) not in replaced:
                    installer.copy(base_bundle.directory,name,'services/'+role+'/src/'+name.removeprefix(old),row['sha256'])
            for name,sha in replaced.items():
                installer.copy(reviewed_source_root,'src/'+name,'services/'+role+'/src/'+name,sha)
        for name,row in closure.items():installer.copy(source,row['source'],'native/lib/'+name,row['sha256'])
        for tool,tree in (('c2-tools',awk_bundle),('d42-media',media_bundle)):
            tree=_root(tree)
            inventory={p.relative_to(tree).as_posix():_sha(p) for p in tree.rglob('*') if p.is_file()}
            installer.manifest_tree(tree,inventory,PROVISIONED+'opt/'+tool)
        wheel=Path(pillow_wheel).resolve();installer.copy(wheel.parent,wheel.name,'native/provisioned/'+PILLOW_NAME,PILLOW_SHA256)
        with zipfile.ZipFile(wheel) as archive:
            total=0
            if len(archive.infolist())>2000:raise ContractError('Pillow archive entry bound')
            for info in archive.infolist():
                if info.is_dir():continue
                relative_path(info.filename)
                if (info.filename.split('/')[0] not in ('PIL','pillow.libs','pillow-10.4.0.dist-info')
                        or stat.S_ISLNK(info.external_attr>>16)):
                    raise ContractError('Unexpected original Pillow member')
                total+=info.file_size
                if total>64*1024**2:raise ContractError('Pillow expansion bound')
                with archive.open(info) as incoming:installer.stream(incoming,
                    PROVISIONED+'opt/python/lib/python3.12/site-packages/'+info.filename,size=info.file_size)
        for name,content in launcher_contents(Path(base_bundle.directory)/'base_runtime',awk_bundle,media_bundle).items():
            installer.stream(io.BytesIO(content.encode()),PROVISIONED+'usr/bin/'+name,executable_bits=0o111)
        icd=canonical_bytes(dict(file_format_version='1.0.0',ICD=dict(library_path=NATIVE+'/lib/libEGL_nvidia.so.0')))
        installer.stream(io.BytesIO(icd),'native/egl_vendor.json')
        installer.stream(io.BytesIO(PROBE.encode()),'native/probe.py')
        installer.stream(io.BytesIO(BLENDER_WRAPPER.encode()),'native/bin/blender',executable_bits=0o111)
        if diagnostics:
            from . import c3_startup_overlay
            overlay=Path(c3_startup_overlay.__file__)
            installer.copy(overlay.parent,overlay.name,diagnostics['overlay_path'],diagnostics['overlay_sha256'])
        roles=_roles(base['task_id']);metadata=canonical_bytes(_deployment(installer.files,roles))
        installer.stream(io.BytesIO(metadata),'native/deployment.json')
        value=dict(version=VERSION,image=IMAGE,driver_version=DRIVER_VERSION,roles=roles,
            base_manifest_sha256=base_bundle.manifest_sha256,reviewed_sources=reviewed_sources,
            system_libraries=closure,system_source='explicit maintainer system-root snapshot; not an OCI export',
            provisioning=dict(pillow_sha256=PILLOW_SHA256,host_sources=host_sources,host_executables=host_executables,
                cpu_threads=16,original_prepare_preserved=True,public_outer_path='/runtime/public'),
            files=installer.files,installed_bytes=installer.total,runtime_qualified=False,production_authorized=False,
            unresolved=['Remote image/driver/deployment proof must pass before service startup.',
                'GPU/EGL/World startup and numerical/cleanup qualification not performed.'])
        if diagnostics:value['startup_diagnostics']=diagnostics
        raw=canonical_bytes(value)+b'\n';path=installer.root/'manifest.json';path.write_bytes(raw);path.chmod(0o444)
        return NativeC3Runtime(installer.root,hashlib.sha256(raw).hexdigest())
    except BaseException:
        shutil.rmtree(installer.root)
        raise


def launcher_contents(base_runtime,awk_bundle,media_bundle):
    """Exact output of original D43 -> C2(16 CPUs) -> C3 launcher transforms."""
    root=Path(base_runtime)
    libs=['/'+p.relative_to(root).as_posix() for p in sorted((root/'opt/python/lib/python3.12/site-packages/nvidia').glob('*/lib'))]
    libs+=['/opt/lib','/usr/lib/x86_64-linux-gnu','/lib/x86_64-linux-gnu']
    script='#!/bin/sh\nexport PYTHONHOME=/opt/python\nexport PYTHONPATH=/public/sdk:/public:/work:/work/submission:/submission\nexport LD_LIBRARY_PATH='+':'.join(libs)+'\nexport PATH=/usr/bin:/bin:/opt/python/bin\nexport OPENBLAS_NUM_THREADS=16 OMP_NUM_THREADS=16 MKL_NUM_THREADS=16 NUMBA_NUM_THREADS=16\nexport TORCHINDUCTOR_COMPILE_THREADS=16\nexport TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\nexport NUMBA_CACHE_DIR=/work/.cache/numba TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor TRITON_CACHE_DIR=/work/.cache/triton\nexec /opt/python/bin/python "$@"\n'
    result=dict(python=script,python3=script)
    result['d43-exec']=script.replace('exec /opt/python/bin/python "$@"','exec "$@"')
    for name,tree,guest in (('awk',awk_bundle,'c2-tools'),('ffmpeg',media_bundle,'d42-media')):
        loaders=list((Path(tree)/'lib').glob('ld-linux*'))
        if len(loaders)!=1:raise ContractError('Exactly one sealed tool loader required')
        result[name]='#!/bin/sh\nexec /opt/'+guest+'/lib/'+loaders[0].name+' --library-path /opt/'+guest+'/lib /opt/'+guest+'/bin/'+name+' "$@"\n'
    return result


def install_native_d81(**kwargs):
    """Explicit D8.1 native installation; keeps the existing D7 entry compatible."""
    bundle=kwargs.get('base_bundle')
    if not isinstance(bundle,C3RuntimeBundle):raise ContractError('Typed D8.1 bundle required')
    FileIdentity('manifest.json',bundle.manifest_sha256).verify(bundle.directory)
    if _json(Path(bundle.directory)/'manifest.json').get('task_id')!='D8.1':
        raise ContractError('D8.1 native installer requires a D8.1 payload')
    return install_native_d71(**kwargs)
