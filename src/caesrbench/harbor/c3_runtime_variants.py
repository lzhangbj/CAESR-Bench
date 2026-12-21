"""Sealed task-selected native runtimes for D7/D8/D9 .2 through .5.

Only verified original dependency bytes and exact static task projections enter
these installations. No installer/verifier imports physics or launches a role.
Legacy .1 runtime schemas and files remain independent and unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import shutil
import stat
import time

from .c3_runtime import BoundedInstaller,InstallLimits,AGENT_SERVICE_FILES,_json,_root
from .c3_runtime_native import (NativeC3Runtime,IMAGE,DRIVER_VERSION,NATIVE,PRIVATE,PROBE,BLENDER_WRAPPER,
    REVIEWED_SOURCES,AGENT_REPLACEMENTS,_deployment,_sha,SEEDS,PILLOW_SHA256)
from .c3_runtime_native_d91 import NativeD91Runtime,SHARED,SHARED_FILES
from .c3_runtime_projection import project_task,task_descriptor
from .schema import ContractError,FileIdentity,canonical_bytes,digest

VERSION='harbor-c3-native-task-installation-v1'


def reviewed_sources_for(task):
    descriptor=task_descriptor(task);names=list(REVIEWED_SOURCES)
    if descriptor['mode']=='replay':names.extend('src/caesrbench/tasks/c3_common/'+n for n in ('artifact_identity.py','wave1_replay.py'))
    if descriptor['mode']=='policy':names.extend('src/caesrbench/tasks/c3_common/'+n for n in ('wave1_policy_outer.py','policy_runner.py'))
    if task=='D9.2':names.append('src/caesrbench/tasks/d9_2_load_passage/observation_options.py')
    return tuple(names)


def aliases_for(descriptor):
    mode=descriptor['mode'];roles=['development','development_simulator']
    if mode=='replay':roles.append('replay')
    if mode=='policy':roles.extend(['policy',*('final_simulator__'+case for case in descriptor['cases'])])
    return tuple(roles)


def roles_for(descriptor):
    roles={}
    for alias in aliases_for(descriptor):
        simulator=alias not in ('development','policy')
        rows=[dict(source='payload/base_runtime',target='/runtime',readonly=True),
            dict(source='payload/public',target='/runtime/public',readonly=True),
            dict(source='services/'+(alias if simulator else 'agent')+'/src',target=PRIVATE+'/src',readonly=True)]
        if simulator:
            rows.extend([dict(source='payload/simulator/site-packages',target=PRIVATE+'/site-packages',readonly=True),
                dict(source='payload/simulator/blender',target=PRIVATE+'/blender',readonly=True)])
        rows.extend([dict(source='native',target=NATIVE,readonly=True),
            dict(source='deployment/'+alias,target=PRIVATE+'/proof',readonly=True)])
        roles[alias]=rows
    return roles


def metadata_for(files,alias,descriptor):
    rows=[row for row in roles_for(descriptor)[alias] if not row['source'].startswith('deployment/')]
    value=_deployment(files,{alias:rows});value['version']=VERSION
    return value


def capacity_from_manifest(value):
    """Original role/controller storage bounds, including every phase's cache."""
    descriptor=value['descriptor'];files=value['files'];rows=[]
    for alias,layouts in roles_for(descriptor).items():
        runtime=private=archive=0
        for layout in layouts:
            selected=[r for n,r in files.items() if n.startswith(layout['source']+'/')]
            size=sum(r['bytes'] for r in selected)
            if layout['target'].startswith('/runtime'):runtime+=size
            else:private+=size
            if layout['target']!='/runtime':archive=max(archive,size+len(selected)*4096+64*1024**2)
        if 2*runtime>24*1024**3 or private+archive>64*1024**3:
            raise ContractError('Original variant role storage is insufficient for finite preparation')
        rows.append(dict(role=alias,runtime_bytes=runtime,runtime_stream_staging_upper=2*runtime,
            private_bytes=private,private_upload_upper=archive))
    phases={'online':1,'replay':2,'policy':7}[descriptor['mode']]
    wheel=files['native/provisioned/pillow-10.4.0-cp312-cp312-manylinux_2_28_x86_64.whl']['bytes']
    controller=max(row['private_upload_upper'] for row in rows)+phases*wheel+256*1024**2
    if controller>4*1024**3:raise ContractError('Variant serialized preparation exceeds original controller storage')
    return dict(base_runtime_controller_archive_bytes=0,private_uploads_serial=True,
        owned_dependency_cache_count=phases,persistent_wheel_bytes=phases*wheel,
        controller_preparation_storage_upper=controller,controller_storage_limit=4*1024**3,
        setup_seconds_per_phase=3900,setup_phases=phases,roles=rows)


def agent_files(descriptor):
    extra=('wave1_policy_outer.py','d9_feedback.py','scoring_disclosure.py') if descriptor['mode']=='policy' else ()
    return (*('src/caesrbench/__init__.py','src/caesrbench/tasks/__init__.py'),
        *('src/caesrbench/tasks/c3_common/'+name for name in (*AGENT_SERVICE_FILES,*extra)))


def role_sources(projection,alias,reviewed,release):
    if alias=='agent':
        expected={name.removeprefix('src/'):release[name]['sha256'] for name in agent_files(projection.descriptor)}
        replacements={name:sha for name,sha in reviewed.items() if name.rsplit('/',1)[-1] in (*AGENT_REPLACEMENTS,'wave1_policy_outer.py')}
    else:
        expected={target:release[source]['sha256'] for target,source in projection.sources.items()}
        expected['caesrbench/runtime/probes/__init__.py']=hashlib.sha256(b'').hexdigest()
        replacements=reviewed
    expected.update({name.removeprefix('src/'):sha for name,sha in replacements.items()})
    return expected,replacements


@dataclass(frozen=True)
class NativeVariantRuntime(NativeD91Runtime):
    def verify(self,*,full=True,limits=InstallLimits()):
        from dataclasses import asdict
        from .verification import published_full_verification
        return published_full_verification('shared.c3-variant-runtime-v1',
            [str(self.directory), self.manifest_sha256, asdict(limits)], full,
            lambda flag: self._verify_static(full=flag, limits=limits))

    def _verify_static(self,*,full=True,limits=InstallLimits()):
        from .c3_public import RELEASE_MANIFEST
        from .c3_contract import C3ContractContext
        root=_root(self.directory);FileIdentity('manifest.json',self.manifest_sha256).verify(root)
        value=_json(root/'manifest.json');descriptor=task_descriptor(value.get('task_id'))
        if (value.get('version')!=VERSION or value.get('descriptor')!=descriptor
                or value.get('profile')!=descriptor['profile'] or value.get('roles')!=roles_for(descriptor)
                or value.get('image')!=IMAGE or value.get('driver_version')!=DRIVER_VERSION
                or value.get('runtime_qualified') is not False or value.get('production_authorized') is not False
                or set(value.get('reviewed_sources',{}))!=set(reviewed_sources_for(descriptor['task_id']))):
            raise ContractError('Exact task-selected native runtime descriptor/roles required')
        files=value['files'];provenance=value['provenance']
        if value.get('provisioning',{}).get('pillow_sha256')!=PILLOW_SHA256 or not set(SEEDS)<=set(value['system_libraries']):
            raise ContractError('Original native dependency/preparation closure missing')
        for name,raw in [('native/probe.py',PROBE.encode()),('native/bin/blender',BLENDER_WRAPPER.encode())]:
            if files.get(name,{}).get('sha256')!=hashlib.sha256(raw).hexdigest():raise ContractError('Native probe/launcher drift')
        # These small original authorities are sufficient to recompute the exact
        # task projection. All selected payload bytes are checked below in full.
        projection=project_task(root/'provenance/original',descriptor['task_id'])
        if value.get('task_projection')!=projection.identity:raise ContractError('Task source/asset/dependency projection changed')
        context=C3ContractContext.from_dict(_json(root/'payload/provenance/context.json'))
        if (context.contract.task_id!=descriptor['task_id'] or context.sha256!=provenance['context_sha256']
                or provenance['profile_sha256']!=descriptor['profile_sha256']
                or provenance['release_manifest_sha256']!=RELEASE_MANIFEST.sha256):
            raise ContractError('Original task runtime context/profile/release differs')
        public=_json(root/'payload/provenance/public_binding.json')
        if ({n.removeprefix('payload/public/'):r['sha256'] for n,r in files.items() if n.startswith('payload/public/')}!=public['public_files']
                or public['context_sha256']!=context.sha256 or public['profile_sha256']!=descriptor['profile_sha256']):
            raise ContractError('Task public projection differs')
        capacity_from_manifest(value)
        if not full:return value
        end=time.monotonic()+limits.seconds;observed=set();total=0
        for path in root.rglob('*'):
            if time.monotonic()>=end:raise TimeoutError('Original task runtime verification deadline')
            if path.is_symlink():raise ContractError('Linked task runtime member')
            if path.is_dir():continue
            name=path.relative_to(root).as_posix()
            if name=='manifest.json':continue
            row=files.get(name);st=path.stat();total+=st.st_size;observed.add(name)
            if (row is None or not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size!=row['bytes']
                    or st.st_mode&0o111!=row['executable_bits'] or total>limits.max_bytes or len(observed)>limits.max_entries
                    or _sha(path,deadline=end)!=row['sha256']):raise ContractError('Task runtime payload drift: '+name)
        if observed!=set(files) or total!=value['installed_bytes']:raise ContractError('Task runtime inventory incomplete')
        FileIdentity('provenance/donor_native_manifest.json',provenance['donor_native_manifest_sha256']).verify(root)
        donor=_json(root/'provenance/donor_native_manifest.json')
        release=_json(root/'provenance/original/RELEASE_MANIFEST.json')['files']
        selected=lambda rows:{n:r['sha256'] for n,r in rows.items() if n.startswith(SHARED) or n in SHARED_FILES}
        expected=selected(donor['files'])
        for target,source in projection.dependencies.items():
            name='payload/simulator/site-packages/'+target
            if name in expected:raise ContractError('Extra task dependency collides with original base')
            expected[name]=release[source]['sha256']
        if selected(files)!=expected:raise ContractError('Task runtime altered original dependency bytes')
        for alias in ('agent',*(r for r in aliases_for(descriptor) if r not in ('development','policy'))):
            expected,_=role_sources(projection,alias,value['reviewed_sources'],release)
            prefix='services/'+alias+'/src/'
            actual={n.removeprefix(prefix):r['sha256'] for n,r in files.items() if n.startswith(prefix)}
            if actual!=expected:raise ContractError('Task role has missing/private/unselected source: '+alias)
        for alias in aliases_for(descriptor):
            name='deployment/'+alias+'/inventory.json'
            if files[name]['bytes']>32*1024**2 or _json(root/name)!=metadata_for(files,alias,descriptor):
                raise ContractError('Task per-role deployment proof differs/exceeds metadata bound')
        return value

    def verify_deployment(self,observation,*,image_id):
        value=self.verify(full=False);role=observation.get('role')
        if image_id not in (IMAGE,'docker-pullable://'+IMAGE) or role not in value['roles']:
            raise ContractError('Observed task image/role differs')
        name='deployment/'+role+'/inventory.json';FileIdentity(name,value['files'][name]['sha256']).verify(self.directory)
        expected=_json(Path(self.directory)/name)['roles'][role]
        injected={n:value['system_libraries'][n]['sha256'] for n in ('libcuda.so.1','libnvidia-ml.so.1','libEGL_nvidia.so.0')}
        if observation!=dict(version=VERSION,role=role,files=len(expected),inventory_sha256=digest(expected),
                driver_version=DRIVER_VERSION,injected_driver_sha256=injected,gpu_initialized=False):
            raise ContractError('Task remote byte/driver verification incomplete')
        return dict(dependencies_verified=True,role=role,runtime_qualified=False,production_authorized=False,manifest_sha256=self.manifest_sha256)


def install_native_variant(*,dependency_runtime,release_root,public_package,profile,reviewed_source_root,
        reviewed_sources,destination,limits=InstallLimits()):
    from .c3_public import RELEASE_MANIFEST
    descriptor=task_descriptor(profile.task_id)
    if type(dependency_runtime) is not NativeC3Runtime or set(reviewed_sources)!=set(reviewed_sources_for(profile.task_id)):
        raise ContractError('Exact original dependency donor and reviewed task service closure required')
    donor=dependency_runtime.verify();dependency_runtime.verify_host_preparation_sources();public_package.verify(profile)
    if _json(Path(dependency_runtime.directory)/'payload/manifest.json')['task_id']!='D7.1':
        raise ContractError('Original D7.1 dependency donor required')
    release_root=_root(release_root);projection=project_task(release_root,profile.task_id)
    release=_json(release_root/'RELEASE_MANIFEST.json')['files']
    for name,sha in reviewed_sources.items():FileIdentity(name,sha).verify(reviewed_source_root)
    installer=BoundedInstaller(destination,limits)
    try:
        for name,row in donor['files'].items():
            if name.startswith(SHARED) or name in SHARED_FILES:installer.copy(dependency_runtime.directory,name,name,row['sha256'])
        installer.copy(dependency_runtime.directory,'manifest.json','provenance/donor_native_manifest.json',dependency_runtime.manifest_sha256)
        installer.copy(release_root,'RELEASE_MANIFEST.json','provenance/original/RELEASE_MANIFEST.json',RELEASE_MANIFEST.sha256)
        for name,sha in projection.authority_files.items():installer.copy(release_root,name,'provenance/original/'+name,sha)
        for target,source in projection.dependencies.items():
            installer.copy(release_root,source,'payload/simulator/site-packages/'+target,release[source]['sha256'])
        for alias in ('agent',*(r for r in aliases_for(descriptor) if r not in ('development','policy'))):
            _,replacements=role_sources(projection,alias,reviewed_sources,release)
            sources=({name.removeprefix('src/'):name for name in agent_files(descriptor)} if alias=='agent' else projection.sources)
            for target,source in sources.items():
                if source not in replacements:installer.copy(release_root,source,'services/'+alias+'/src/'+target,release[source]['sha256'])
            for source,sha in replacements.items():
                installer.copy(reviewed_source_root,source,'services/'+alias+'/src/'+source.removeprefix('src/'),sha)
            if alias!='agent':installer.stream(io.BytesIO(b''),'services/'+alias+'/src/caesrbench/runtime/probes/__init__.py')
        receipt=public_package.receipt();installer.manifest_tree(public_package.public,receipt['public_files'],'payload/public')
        for name in ('context.json','public_binding.json'):
            installer.copy(public_package.directory,name,'payload/provenance/'+name,_sha(public_package.directory/name))
        provenance=dict(release_manifest_sha256=RELEASE_MANIFEST.sha256,profile_sha256=profile.sha256,
            context_sha256=public_package.context.sha256,donor_native_manifest_sha256=dependency_runtime.manifest_sha256)
        installer.stream(io.BytesIO(canonical_bytes(dict(schema='harbor-c3-native-task-payload-v1',task_id=profile.task_id,
            provenance=provenance))),'payload/manifest.json')
        for alias in aliases_for(descriptor):
            raw=canonical_bytes(metadata_for(installer.files,alias,descriptor))
            if len(raw)>32*1024**2:raise ContractError('Task per-role metadata bound exceeded')
            installer.stream(io.BytesIO(raw),'deployment/'+alias+'/inventory.json')
        value=dict(version=VERSION,task_id=profile.task_id,profile=descriptor['profile'],descriptor=descriptor,
            task_projection=projection.identity,image=IMAGE,driver_version=DRIVER_VERSION,roles=roles_for(descriptor),
            reviewed_sources=reviewed_sources,provenance=provenance,system_libraries=donor['system_libraries'],
            provisioning=donor['provisioning'],files=installer.files,installed_bytes=installer.total,
            runtime_qualified=False,production_authorized=False)
        capacity_from_manifest(value)
        raw=canonical_bytes(value)+b'\n';(installer.root/'manifest.json').write_bytes(raw);(installer.root/'manifest.json').chmod(0o444)
        runtime=NativeVariantRuntime(installer.root,hashlib.sha256(raw).hexdigest());runtime.verify(limits=limits)
        return runtime
    except BaseException:
        shutil.rmtree(installer.root)
        raise
