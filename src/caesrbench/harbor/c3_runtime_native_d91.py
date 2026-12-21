"""D9.1 sealed native roles with case-specific private projections.

Reuses only independently copied, verified original dependency bytes. Each role
gets one bounded deployment inventory; metadata caps are never multiplied into
one oversized JSON. No constructor, installer or verifier starts physics.
"""
from __future__ import annotations
import ast
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import shutil
import stat
import time

from .c3_runtime import BoundedInstaller,InstallLimits,SIMULATOR_SUPPORT_FILES,AGENT_SERVICE_FILES,_json,_root
from .c3_runtime_native import (NativeC3Runtime,IMAGE,DRIVER_VERSION,NATIVE,PRIVATE,PROBE,BLENDER_WRAPPER,
    REVIEWED_SOURCES,AGENT_REPLACEMENTS,_deployment,_sha,SEEDS,PILLOW_SHA256)
from .schema import ContractError,FileIdentity,canonical_bytes

VERSION='harbor-c3-native-d91-installation-v1'
PROFILE='d91-inhand-policy'
CASES=('dev_1','dev_2','dev_3','heldout_1','heldout_2','heldout_3')
REVIEWED=REVIEWED_SOURCES+('src/caesrbench/tasks/c3_common/wave1_policy_outer.py',)
AGENT_FILES=AGENT_SERVICE_FILES+('wave1_policy_outer.py','d9_feedback.py','scoring_disclosure.py')
SHARED=('payload/base_runtime/','payload/simulator/site-packages/','payload/simulator/blender/',
        'native/provisioned/','native/lib/','native/bin/')
SHARED_FILES=('native/probe.py','native/egl_vendor.json')
ALIASES=('development','development_simulator','policy',*('final_simulator__'+case for case in CASES))


def _source_projection(release,interface):
    folder='src/caesrbench/tasks/d9_1_inhand/'
    tree=ast.parse(interface)
    allow=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='SIMULATOR_SOURCE_FILES' for t in node.targets))
    names={name for name in release if name.startswith('src/caesrbench/tasks/c3_common/') and name.endswith('.py')}
    names.update(SIMULATOR_SUPPORT_FILES)
    names.update(folder+name for name in allow)
    names.update(name for name in release if name.startswith(folder+'assets/'))
    if any(name not in release for name in names):raise ContractError('Original D9.1 simulator closure missing')
    # The original ASSETS.rglob projection includes every frozen asset. Each
    # role later removes only unselected original case-directory payloads.
    return {name:name.removeprefix('src/') for name in names}


def _allowed_case(name,alias):
    marker='caesrbench/tasks/d9_1_inhand/assets/cases/'
    if marker not in name:return True
    case=name.split(marker,1)[1].split('/',1)[0]
    allowed=CASES[:3] if alias=='development_simulator' else (alias.split('__',1)[1],)
    return case not in CASES or case in allowed


def _roles():
    roles={}
    for alias in ALIASES:
        simulator=alias not in ('development','policy')
        source='services/'+(alias if simulator else 'agent')+'/src'
        rows=[dict(source='payload/base_runtime',target='/runtime',readonly=True),
              dict(source='payload/public',target='/runtime/public',readonly=True),
              dict(source=source,target=PRIVATE+'/src',readonly=True)]
        if simulator:
            rows.extend([dict(source='payload/simulator/site-packages',target=PRIVATE+'/site-packages',readonly=True),
                         dict(source='payload/simulator/blender',target=PRIVATE+'/blender',readonly=True)])
        rows.extend([dict(source='native',target=NATIVE,readonly=True),
            dict(source='deployment/'+alias,target=PRIVATE+'/proof',readonly=True)])
        roles[alias]=rows
    return roles


def _metadata(files,alias):
    # The selected proof file authenticates itself via the command SHA argument;
    # it cannot recursively inventory its own hash. No other role proof is sent.
    rows=[row for row in _roles()[alias] if not row['source'].startswith('deployment/')]
    value=_deployment(files,{alias:rows});value['version']=VERSION
    return value


def capacity_from_manifest(value):
    """Conservative preflight of serialized uploads and seven owned cache roots.

    Base runtime is a bounded gzip pipe, with zero controller archive bytes.
    Private tarballs are serialized and deleted by their original temporary
    context; only one exists at a time. This is a preflight, while the existing
    independent supervisor still samples actual disk and resident memory use.
    """
    files=value['files'];rows=[]
    for alias,layouts in _roles().items():
        runtime_bytes=private_bytes=peak_archive=0
        for layout in layouts:
            prefix=layout['source']+'/'
            selected=[r for n,r in files.items() if n.startswith(prefix)]
            size=sum(r['bytes'] for r in selected)
            if layout['target'].startswith('/runtime'):runtime_bytes+=size
            else:private_bytes+=size
            if layout['target']!='/runtime':
                # Tar/PAX/alignment and gzip overhead plus bounded inventory.
                upper=size+len(selected)*4096+64*1024**2
                peak_archive=max(peak_archive,upper)
        if 2*runtime_bytes>24*1024**3 or private_bytes+peak_archive>64*1024**3:
            raise ContractError('Original D9 role storage cannot hold finite preparation')
        rows.append(dict(role=alias,runtime_bytes=runtime_bytes,runtime_stream_staging_upper=2*runtime_bytes,
            private_bytes=private_bytes,private_upload_upper=peak_archive))
    wheel=files['native/provisioned/pillow-10.4.0-cp312-cp312-manylinux_2_28_x86_64.whl']['bytes']
    controller=max(row['private_upload_upper'] for row in rows)+7*wheel+256*1024**2
    if controller>4*1024**3:raise ContractError('D9 serialized preparation exceeds controller storage bound')
    return dict(base_runtime_controller_archive_bytes=0,private_uploads_serial=True,
        owned_dependency_cache_count=7,persistent_wheel_bytes=7*wheel,
        controller_preparation_storage_upper=controller,controller_storage_limit=4*1024**3,
        setup_seconds_per_phase=3900,setup_phases=7,roles=rows)


@dataclass(frozen=True)
class NativeD91Runtime(NativeC3Runtime):
    def verify(self,*,full=True,limits=InstallLimits()):
        from dataclasses import asdict
        from .verification import published_full_verification
        return published_full_verification('shared.c3-policy-runtime-v1',
            [str(self.directory), self.manifest_sha256, asdict(limits)], full,
            lambda flag: self._verify_static(full=flag, limits=limits))

    def _verify_static(self,*,full=True,limits=InstallLimits()):
        root=_root(self.directory);FileIdentity('manifest.json',self.manifest_sha256).verify(root)
        value=_json(root/'manifest.json')
        if (value.get('version')!=VERSION or value.get('task_id')!='D9.1' or value.get('profile')!=PROFILE
                or value.get('image')!=IMAGE or value.get('driver_version')!=DRIVER_VERSION
                or value.get('roles')!=_roles() or value.get('cases')!=list(CASES)
                or value.get('runtime_qualified') is not False or value.get('production_authorized') is not False
                or set(value.get('reviewed_sources',{}))!=set(REVIEWED)):
            raise ContractError('Exact unqualified D9.1 native installation required')
        files=value['files'];provenance=value['provenance']
        if value.get('provisioning',{}).get('pillow_sha256')!=PILLOW_SHA256 or not set(SEEDS)<=set(value['system_libraries']):
            raise ContractError('Original D9.1 dependency/preparation closure missing')
        for path,raw in [('native/probe.py',PROBE.encode()),('native/bin/blender',BLENDER_WRAPPER.encode())]:
            if files.get(path,{}).get('sha256')!=hashlib.sha256(raw).hexdigest():raise ContractError('D9.1 native probe/launcher drift')
        capacity_from_manifest(value)
        if not full:return value
        end=time.monotonic()+limits.seconds;observed=set();total=0
        for folder,dirs,names in os.walk(root,followlinks=False):
            for name in dirs+names:
                path=Path(folder)/name;relative=path.relative_to(root).as_posix()
                if time.monotonic()>=end:raise TimeoutError('Original D9.1 verification deadline')
                if path.is_symlink():raise ContractError('Linked D9.1 native member')
                if path.is_dir():continue
                if relative=='manifest.json':continue
                row=files.get(relative);st=path.stat();total+=st.st_size;observed.add(relative)
                if (row is None or not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size!=row['bytes']
                        or st.st_mode&0o111!=row['executable_bits'] or total>limits.max_bytes
                        or len(observed)>limits.max_entries or _sha(path,deadline=end)!=row['sha256']):
                    raise ContractError('D9.1 native payload drift: '+relative)
        if observed!=set(files) or total!=value['installed_bytes']:raise ContractError('D9.1 native inventory incomplete')
        FileIdentity('provenance/donor_native_manifest.json',provenance['donor_native_manifest_sha256']).verify(root)
        donor=_json(root/'provenance/donor_native_manifest.json')
        shared=lambda rows:{n:r for n,r in rows.items() if n.startswith(SHARED) or n in SHARED_FILES}
        if shared(files)!=shared(donor['files']):raise ContractError('D9.1 altered original dependency bytes')
        from .c3_public import RELEASE_MANIFEST
        FileIdentity('provenance/release_manifest.json',RELEASE_MANIFEST.sha256).verify(root)
        release=_json(root/'provenance/release_manifest.json')['files']
        interface=root/'services/development_simulator/src/caesrbench/tasks/d9_1_inhand/interface.py'
        projection=_source_projection(release,interface.read_text())
        reviewed=value['reviewed_sources']
        for alias in ('agent','development_simulator',*ALIASES[3:]):
            if alias=='agent':
                names=['src/caesrbench/__init__.py','src/caesrbench/tasks/__init__.py',
                    *('src/caesrbench/tasks/c3_common/'+name for name in AGENT_FILES)]
                expected={name.removeprefix('src/'):release[name]['sha256'] for name in names}
                expected.update({name.removeprefix('src/'):sha for name,sha in reviewed.items()
                    if name.rsplit('/',1)[-1] in (*AGENT_REPLACEMENTS,'wave1_policy_outer.py')})
            else:
                expected={target:release[source]['sha256'] for source,target in projection.items() if _allowed_case(target,alias)}
                expected['caesrbench/runtime/probes/__init__.py']=hashlib.sha256(b'').hexdigest()
                expected.update({name.removeprefix('src/'):sha for name,sha in reviewed.items()})
            prefix='services/'+alias+'/src/'
            actual={name.removeprefix(prefix):row['sha256'] for name,row in files.items() if name.startswith(prefix)}
            if actual!=expected:raise ContractError('D9.1 role has missing/private/unselected source bytes: '+alias)
        for alias in ALIASES:
            path='deployment/'+alias+'/inventory.json'
            if files[path]['bytes']>32*1024**2 or _json(root/path)!=_metadata(files,alias):
                raise ContractError('D9.1 per-role deployment projection differs/exceeds cap')
        return value

    def role_layout(self,role):
        value=self.verify(full=False)
        if role not in value['roles']:raise ContractError('Exact D9.1 runtime role/case required')
        return [dict(row,source_root=str(Path(self.directory)/row['source'])) for row in value['roles'][role]]

    def service_command(self,role,module,config):
        value=self.verify(full=False)
        if (role not in value['roles'] or module!='caesrbench.tasks.c3_common.session'
                or not isinstance(config,str) or not config.startswith(PRIVATE+'/') or '..' in config.split('/')):
            raise ContractError('Exact trusted D9.1 service command required')
        libs=NATIVE+'/lib:/runtime/opt/lib';simulator=role not in ('development','policy')
        env=dict(PYTHONHOME='/runtime/opt/python',PYTHONPATH=PRIVATE+'/src',LD_LIBRARY_PATH=libs,
            PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',
            MKL_NUM_THREADS='1',TMPDIR=PRIVATE+'/tmp',LC_ALL='C')
        if simulator:env.update(PYTHONPATH=PRIVATE+'/src:'+PRIVATE+'/site-packages',MUJOCO_GL='egl',
            __EGL_VENDOR_LIBRARY_FILENAMES=NATIVE+'/egl_vendor.json')
        return dict(argv=[NATIVE+'/lib/ld-linux-x86-64.so.2','--library-path',libs,'/runtime/opt/python/bin/python',
            '-m',module,'server' if simulator else 'proxy','--config',config],env=env)

    def probe_command(self,role,*,seconds=600):
        value=self.verify(full=False)
        if role not in value['roles'] or type(seconds) is not int or not 1<=seconds<=3900:
            raise ContractError('Exact D9.1 role and finite probe clock required')
        return ['python3',NATIVE+'/probe.py',PRIVATE+'/proof/inventory.json',
            value['files']['deployment/'+role+'/inventory.json']['sha256'],role,str(seconds)]

    def verify_deployment(self,observation,*,image_id):
        value=self.verify(full=False);role=observation.get('role')
        if image_id not in (IMAGE,'docker-pullable://'+IMAGE) or role not in value['roles']:
            raise ContractError('D9.1 remote image/role differs')
        path='deployment/'+role+'/inventory.json';FileIdentity(path,value['files'][path]['sha256']).verify(self.directory)
        expected=_json(Path(self.directory)/path)['roles'][role]
        injected={name:value['system_libraries'][name]['sha256'] for name in ('libcuda.so.1','libnvidia-ml.so.1','libEGL_nvidia.so.0')}
        if observation!=dict(version=VERSION,role=role,files=len(expected),inventory_sha256=hashlib.sha256(canonical_bytes(expected)).hexdigest(),
                driver_version=DRIVER_VERSION,injected_driver_sha256=injected,gpu_initialized=False):
            raise ContractError('D9.1 remote byte/driver verification incomplete')
        return dict(dependencies_verified=True,role=role,runtime_qualified=False,production_authorized=False,manifest_sha256=self.manifest_sha256)


def install_native_d91(*,dependency_runtime,release_root,public_package,profile,reviewed_source_root,
                       reviewed_sources,destination,limits=InstallLimits()):
    from .c3_public import RELEASE_MANIFEST
    if type(dependency_runtime) is not NativeC3Runtime or profile.task_id!='D9.1' or set(reviewed_sources)!=set(REVIEWED):
        raise ContractError('Exact original dependency runtime, D9.1 public profile and reviewed sources required')
    donor=dependency_runtime.verify();dependency_runtime.verify_host_preparation_sources();public_package.verify(profile)
    release_root=_root(release_root);RELEASE_MANIFEST.verify(release_root)
    release=_json(release_root/'RELEASE_MANIFEST.json')['files']
    interface='src/caesrbench/tasks/d9_1_inhand/interface.py'
    FileIdentity(interface,release[interface]['sha256']).verify(release_root)
    projection=_source_projection(release,(release_root/interface).read_text())
    for name,sha in reviewed_sources.items():FileIdentity(name,sha).verify(reviewed_source_root)
    installer=BoundedInstaller(destination,limits)
    try:
        for name,row in donor['files'].items():
            if name.startswith(SHARED) or name in SHARED_FILES:installer.copy(dependency_runtime.directory,name,name,row['sha256'])
        installer.copy(dependency_runtime.directory,'manifest.json','provenance/donor_native_manifest.json',dependency_runtime.manifest_sha256)
        installer.copy(release_root,'RELEASE_MANIFEST.json','provenance/release_manifest.json',RELEASE_MANIFEST.sha256)
        for alias in ('agent','development_simulator',*ALIASES[3:]):
            sources=({'src/caesrbench/__init__.py':'caesrbench/__init__.py','src/caesrbench/tasks/__init__.py':'caesrbench/tasks/__init__.py',
                **{'src/caesrbench/tasks/c3_common/'+name:'caesrbench/tasks/c3_common/'+name for name in AGENT_FILES}}
                if alias=='agent' else {source:target for source,target in projection.items() if _allowed_case(target,alias)})
            replaced={name:sha for name,sha in reviewed_sources.items() if alias!='agent' or name.rsplit('/',1)[-1] in (*AGENT_REPLACEMENTS,'wave1_policy_outer.py')}
            for source,target in sources.items():
                if source not in replaced:installer.copy(release_root,source,'services/'+alias+'/src/'+target,release[source]['sha256'])
            for source,sha in replaced.items():installer.copy(reviewed_source_root,source,'services/'+alias+'/src/'+source.removeprefix('src/'),sha)
            if alias!='agent':installer.stream(io.BytesIO(b''),'services/'+alias+'/src/caesrbench/runtime/probes/__init__.py')
        receipt=public_package.receipt();installer.manifest_tree(public_package.public,receipt['public_files'],'payload/public')
        for name in ('context.json','public_binding.json'):
            installer.copy(public_package.directory,name,'payload/provenance/'+name,_sha(public_package.directory/name))
        provenance=dict(release_manifest_sha256=RELEASE_MANIFEST.sha256,profile_sha256=profile.sha256,
            context_sha256=public_package.context.sha256,donor_native_manifest_sha256=dependency_runtime.manifest_sha256)
        installer.stream(io.BytesIO(canonical_bytes(dict(schema='harbor-d91-native-payload-provenance-v1',task_id='D9.1',provenance=provenance))), 'payload/manifest.json')
        for alias in ALIASES:
            raw=canonical_bytes(_metadata(installer.files,alias))
            if len(raw)>32*1024**2:raise ContractError('D9.1 per-role metadata bound exceeded')
            installer.stream(io.BytesIO(raw),'deployment/'+alias+'/inventory.json')
        value=dict(version=VERSION,task_id='D9.1',profile=PROFILE,image=IMAGE,driver_version=DRIVER_VERSION,
            cases=list(CASES),roles=_roles(),reviewed_sources=reviewed_sources,provenance=provenance,
            system_libraries=donor['system_libraries'],provisioning=donor['provisioning'],files=installer.files,
            installed_bytes=installer.total,runtime_qualified=False,production_authorized=False)
        raw=canonical_bytes(value)+b'\n';(installer.root/'manifest.json').write_bytes(raw);(installer.root/'manifest.json').chmod(0o444)
        runtime=NativeD91Runtime(installer.root,hashlib.sha256(raw).hexdigest());runtime.verify(limits=limits)
        return runtime
    except BaseException:
        shutil.rmtree(installer.root)
        raise
