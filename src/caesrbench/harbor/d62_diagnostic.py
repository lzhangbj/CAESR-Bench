"""Offline, versioned D6.2 CPU diagnostic installation; no task/resource launch.

The original venv is checked against its frozen task manifest. Host OS additions
are explicit newly pinned input files, never a host /usr mount. A sealed rootfs
and OCI layout make the deployment bytes reviewable; neither grants qualification.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import subprocess
import tarfile
import time

from .registry import load_profiles
from .schema import ContractError, TaskProfile, canonical_bytes, digest, relative_path
from .tasks.d6 import RELEASE_SHA256, audit_profile

VERSION = 'harbor-d62-cpu-diagnostic-round9-v1'
RUNTIME_MANIFEST_SHA256 = '2562307d346ead7b5cd8462a25dfd5a06302d538cf59a76abc9f98bfbe01b7e8'
PYTHON_SHA256 = 'd6bca2b84e73c7775a0dd5e6a76899cfe4ee62863d7c8f88513811d1fda23f49'
INSTALL_LIMIT = 18 * 1024**3
BLOCKERS = (
    'Original 13312 MiB workspace capacity, scratch/public/log overlap and enforcement are not measured.',
    'Native D6.2 transport, fixed execution clock and independent owned-resource supervisor are not connected.',
    'Installed ELF imports are not original task numerical equivalence or full dlopen/tool/OS qualification.',
)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''): h.update(block)
    return h.hexdigest()


def _write(path, value):
    with Path(path).open('xb') as stream: stream.write(canonical_bytes(value) + b'\n')


def _trusted(path):
    path = Path(os.path.abspath(path))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Unlinked installation/metadata path required')
    return path


def diagnostic_profile():
    original = load_profiles(revision='round2')['D6.2']
    data = original.data
    for stage in data['stages']:
        if stage['stage_id'] == 'execution': stage['resources']['runtime_mib'] = 24576
    data['diagnostic_revision'] = VERSION
    data['diagnostic_parent_sha256'] = original.sha256
    data['unresolved'] = list(data.get('unresolved', [])) + list(BLOCKERS)
    profile = TaskProfile.from_dict(data)
    if audit_profile(profile)['errors']: raise ContractError('Original D6.2 profile invariant changed')
    return profile


def elf_info(path):
    with Path(path).open('rb') as stream:
        if stream.read(4) != b'\x7fELF': return None
    result = subprocess.run(['/usr/bin/readelf', '-d', '-l', str(path)],
                            capture_output=True, text=True, check=True, timeout=20)
    value = result.stdout
    return {'needed': re.findall(r'\(NEEDED\).*?\[([^]]+)\]', value),
            'search': [part for row in re.findall(r'\((?:RPATH|RUNPATH)\).*?\[([^]]+)\]', value)
                       for part in row.split(':')],
            'interpreter': re.findall(r'Requesting program interpreter: ([^\]]+)', value),
            'rpath': [part for row in re.findall(r'\(RPATH\).*?\[([^]]+)\]', value) for part in row.split(':')]}


class _Snapshot:
    def __init__(self, deadline):
        self.files = {}; self.links = {}; self.edges = {}; self.pending = []
        self.deadline = deadline; self.source_guests = {}; self.private_library_dirs = []

    def check(self):
        if time.monotonic() >= self.deadline: raise TimeoutError('Snapshot deadline exhausted')

    def add(self, source, guest, *, expected=None, origin='host_observed'):
        self.check(); relative_path(guest)
        source = Path(source).resolve(strict=True)
        if not source.is_file(): raise ContractError('Only explicit regular input files')
        if guest in self.files and self.files[guest]['source']==str(source): return
        actual = sha(source)
        if expected is not None and expected != actual: raise ContractError('Source hash drift: '+guest)
        row = dict(source=str(source),sha256=actual,bytes=source.stat().st_size,
                   mode=stat.S_IMODE(source.stat().st_mode) & 0o777,origin=origin)
        if guest in self.files:
            if self.files[guest]['sha256'] != actual: raise ContractError('Guest path collision: '+guest)
            return
        self.files[guest] = row
        self.source_guests.setdefault(str(source),guest)
        if len(self.files)%5000==0: print(json.dumps({'snapshotted_files':len(self.files)}),flush=True)
        info = elf_info(source)
        if info is not None: self.pending.append((guest,source,info))

    def tree(self, source, guest, *, origin):
        for directory, dirs, names in os.walk(source, followlinks=False):
            self.check()
            for name in list(dirs):
                p = Path(directory)/name
                if p.is_symlink(): raise ContractError('Unexpected host directory symlink: '+str(p))
            for name in sorted(names):
                p = Path(directory)/name
                self.add(p, str(PurePosixPath(guest)/p.relative_to(source).as_posix()), origin=origin)

    def close_elf(self):
        # DT_RPATH is inherited by transitive children; DT_RUNPATH is not.
        inherited={}; prior=None
        while True:
            missing=[]; changed=False
            for guest, source, info in self.pending:
                self.check(); resolved=[]
                def expand(raw):
                    result=[]
                    for path in raw:
                        expanded=path.replace('${ORIGIN}',str(source.parent)).replace('$ORIGIN',str(source.parent))
                        if '$' in expanded or not Path(expanded).is_absolute():
                            raise ContractError('Unsupported ELF search path: '+path)
                        result.append(Path(os.path.abspath(expanded)))
                    return result
                own=expand(info['search']); ancestors=inherited.setdefault(guest,[])
                inheritable=list(dict.fromkeys(expand(info.get('rpath',[]))+ancestors))
                paths=own+ancestors+[Path('/lib/x86_64-linux-gnu'),Path('/usr/lib/x86_64-linux-gnu')]
                for interpreter in info['interpreter']:
                    self.add(interpreter,interpreter.lstrip('/'))
                    resolved.append(dict(kind='interpreter',name=interpreter,guest=interpreter.lstrip('/')))
                for needed in info['needed']:
                    if '/' in needed: raise ContractError('Unsupported ELF NEEDED path')
                    target=next((base/needed for base in paths if (base/needed).is_file()),None)
                    resolution='elf_search'
                    if target is None:
                        target=next((base/needed for base in self.private_library_dirs if (base/needed).is_file()),None)
                        resolution='payload_only_private_library_not_loader_proof'
                    if target is None:
                        missing.append((guest,needed));continue
                    projected=self.source_guests.get(str(target.resolve()))
                    if projected is None:
                        projected=str(target).lstrip('/');self.add(target,projected)
                    child=inherited.setdefault(projected,[])
                    for path in inheritable:
                        if path not in child:child.append(path);changed=True
                    resolved.append(dict(kind='needed',name=needed,guest=projected,resolution=resolution))
                self.edges[guest]=dict(**info,resolved=resolved,inherited_rpath=[str(p) for p in ancestors])
            if not missing and not changed:break
            signature=(tuple(missing),sum(len(x) for x in inherited.values()),len(self.pending))
            if signature==prior:raise ContractError('Unresolved ELF dependency: '+str(missing[:8]))
            prior=signature


def snapshot(release_root, *, seconds=900):
    """Create a bounded input plan; reads original/runtime/explicit host bytes only."""
    release = _trusted(release_root)
    if sha(release/'release.json') != RELEASE_SHA256: raise ContractError('Frozen release identity mismatch')
    manifest_path = release/'tasks/D6.2/runtime_manifest.json'
    if sha(manifest_path) != RUNTIME_MANIFEST_SHA256: raise ContractError('Frozen runtime manifest mismatch')
    manifest = json.loads(manifest_path.read_text())
    runtime = release/'assets/runtimes/D6.2'
    if sha('/usr/bin/python3.10') != PYTHON_SHA256: raise ContractError('Original Python interpreter mismatch')
    observed_files=set(); observed_links={}
    for directory, dirs, names in os.walk(runtime, followlinks=False):
        for name in [*dirs,*names]:
            p=Path(directory)/name; rel=p.relative_to(runtime).as_posix()
            if p.is_symlink(): observed_links[rel]=os.readlink(p)
            elif p.is_file(): observed_files.add(rel)
            elif not p.is_dir(): raise ContractError('Special runtime input')
    if observed_links != manifest['symlinks'] or observed_files != set(manifest['files'])-set(observed_links):
        raise ContractError('Original runtime inventory changed')
    state=_Snapshot(time.monotonic()+seconds)
    for rel, expected in sorted(manifest['files'].items()):
        relative_path(rel)
        if rel in observed_links:
            if sha(runtime/rel)!=expected: raise ContractError('Original interpreter link drift')
        else: state.add(runtime/rel,'opt/d62/'+rel,expected=expected,origin='frozen_d62_runtime')
    state.links={'opt/d62/'+rel:target for rel,target in observed_links.items()}
    state.add('/usr/bin/python3.10','usr/bin/python3.10',expected=PYTHON_SHA256)
    state.links['usr/bin/python3']='python3.10'
    state.tree(Path('/usr/lib/python3.10'),'usr/lib/python3.10',origin='host_python_stdlib')
    for executable in ['ffmpeg','ffprobe','bwrap','taskset','prlimit','env']:
        state.add('/usr/bin/'+executable,'usr/bin/'+executable)
    state.add('/bin/sh','bin/sh')
    for path in ['/etc/os-release','/etc/nsswitch.conf']:
        state.add(path,path.lstrip('/'))
    state.private_library_dirs=[runtime/'lib/python3.10/site-packages/torch/lib']
    state.close_elf()
    total=sum(row['bytes'] for row in state.files.values())
    # Rootfs and uncompressed OCI layer coexist; budget includes tar headers/padding/metadata.
    estimate=2*total+len(state.files)*2048+64*1024**2
    if estimate>INSTALL_LIMIT: raise ContractError('18 GiB installation preflight exceeded')
    return dict(schema=VERSION,profile=diagnostic_profile().data,files=state.files,symlinks=state.links,
                elf=state.edges,payload_bytes=total,installation_upper_bound_bytes=estimate,
                install_limit_bytes=INSTALL_LIMIT,source_release_sha256=RELEASE_SHA256,
                source_runtime_manifest_sha256=RUNTIME_MANIFEST_SHA256,
                original_versions={k:manifest[k] for k in ['python','numpy','scipy','torch','psutil']},
                os_source='Explicit current host bytes pinned by this plan; new diagnostic image, not old release OS qualification',
                launch_blockers=list(BLOCKERS),model_calls=0,pod_calls=0,gpu_calls=0)


def _guest_target(link, target):
    resolved=posixpath.normpath(target if target.startswith('/') else '/'+posixpath.dirname(link)+'/'+target)
    if not resolved.startswith('/') or resolved.startswith('/../'): raise ContractError('Symlink escapes rootfs')
    return resolved.lstrip('/')


def validate_plan(plan):
    if plan.get('schema')!=VERSION or plan.get('profile')!=diagnostic_profile().data:
        raise ContractError('Diagnostic plan/profile mismatch')
    if plan.get('source_release_sha256')!=RELEASE_SHA256 or plan.get('source_runtime_manifest_sha256')!=RUNTIME_MANIFEST_SHA256:
        raise ContractError('Source authority mismatch')
    files=plan['files']; links=plan['symlinks']
    if not files or len(files)+len(links)>100000: raise ContractError('Invalid inventory size')
    for rel,row in files.items():
        relative_path(rel)
        if (not re.fullmatch('[0-9a-f]{64}',row['sha256']) or type(row['bytes']) is not int or row['bytes']<0
                or type(row['mode']) is not int or not 0<=row['mode']<=0o777):
            raise ContractError('Invalid file identity')
    for rel,target in links.items():
        relative_path(rel)
        if rel in files: raise ContractError('File/link collision')
        visited={rel}; dest=_guest_target(rel,target)
        while dest in links:
            if dest in visited: raise ContractError('Symlink cycle')
            visited.add(dest); dest=_guest_target(dest,links[dest])
        if dest not in files and not any(x.startswith(dest+'/') for x in files):
            raise ContractError('Unresolved rootfs symlink')
    for rel in [*files,*links]:
        if any(str(p) in links for p in PurePosixPath(rel).parents): raise ContractError('File descends through symlink')
    total=sum(row['bytes'] for row in files.values())
    estimate=2*total+len(files)*2048+64*1024**2
    if total!=plan['payload_bytes'] or estimate!=plan['installation_upper_bound_bytes'] or estimate>INSTALL_LIMIT:
        raise ContractError('Installation budget mismatch')


def _oci(root, files, links):
    layout=root/'oci';blobs=layout/'blobs/sha256';blobs.mkdir(parents=True)
    archive=layout/'layer.tmp'
    with tarfile.open(archive,'w',format=tarfile.PAX_FORMAT) as tar:
        for rel in sorted([*files,*links]):
            info=tarfile.TarInfo(rel);info.uid=info.gid=0;info.mtime=0
            if rel in links:
                info.type=tarfile.SYMTYPE;info.linkname=links[rel];info.mode=0o777;tar.addfile(info)
            else:
                info.size=files[rel]['bytes'];info.mode=files[rel]['mode'] & 0o777
                with (root/'rootfs'/rel).open('rb') as stream:tar.addfile(info,stream)
    layer_sha=sha(archive);size=archive.stat().st_size;archive.rename(blobs/layer_sha)
    config={'architecture':'amd64','os':'linux','config':{'Env':['PATH=/opt/d62/bin:/usr/bin:/bin','PYTHONDONTWRITEBYTECODE=1'], 'Entrypoint':['/opt/d62/bin/python']},
            'rootfs':{'type':'layers','diff_ids':['sha256:'+layer_sha]}}
    def blob(value):
        raw=canonical_bytes(value);h=hashlib.sha256(raw).hexdigest();(blobs/h).write_bytes(raw);return h,len(raw)
    c,cs=blob(config)
    manifest={'schemaVersion':2,'mediaType':'application/vnd.oci.image.manifest.v1+json',
              'config':{'mediaType':'application/vnd.oci.image.config.v1+json','digest':'sha256:'+c,'size':cs},
              'layers':[{'mediaType':'application/vnd.oci.image.layer.v1.tar','digest':'sha256:'+layer_sha,'size':size}]}
    m,ms=blob(manifest)
    _write(layout/'oci-layout',{'imageLayoutVersion':'1.0.0'})
    _write(layout/'index.json',{'schemaVersion':2,'manifests':[{'mediaType':manifest['mediaType'],'digest':'sha256:'+m,'size':ms}]})
    return dict(image_digest='sha256:'+m,config_sha256=c,layer_sha256=layer_sha,layer_bytes=size)


def install(plan_path,destination,*,expected_sha256,seconds=900):
    plan_path=_trusted(plan_path)
    if sha(plan_path)!=expected_sha256: raise ContractError('Pinned install plan changed')
    plan=json.loads(plan_path.read_text());validate_plan(plan)
    root=_trusted(destination)
    if root.exists(): raise ContractError('Fresh destination required')
    root.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(root.parent).free<plan['installation_upper_bound_bytes']:
        raise ContractError('Insufficient space for complete installation overlap')
    root.mkdir();(root/'rootfs').mkdir();end=time.monotonic()+seconds;count=0
    _write(root/'incomplete.json',dict(status='incomplete',plan_sha256=expected_sha256))
    for rel,row in sorted(plan['files'].items()):
        source=Path(row['source']);dst=root/'rootfs'/rel;dst.parent.mkdir(parents=True,exist_ok=True)
        h=hashlib.sha256();size=0
        with source.open('rb') as src,dst.open('xb') as out:
            while block:=src.read(1024**2):
                if time.monotonic()>=end: raise TimeoutError('Install deadline exhausted')
                size+=len(block)
                if size>row['bytes']: raise ContractError('Source size drift')
                h.update(block);out.write(block)
        if size!=row['bytes'] or h.hexdigest()!=row['sha256']: raise ContractError('Source bytes drift: '+rel)
        dst.chmod(row['mode'] & 0o777);count+=1
        if count%5000==0: print(json.dumps({'copied_files':count,'expected_files':len(plan['files'])}),flush=True)
    for rel,target in plan['symlinks'].items():
        dst=root/'rootfs'/rel;dst.parent.mkdir(parents=True,exist_ok=True);dst.symlink_to(target)
    oci=_oci(root,plan['files'],plan['symlinks'])
    if time.monotonic()>=end: raise TimeoutError('OCI creation exceeded original install deadline')
    actual=sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and not p.is_symlink())
    if actual>INSTALL_LIMIT: raise ContractError('Actual installation exceeded 18 GiB')
    receipt=dict(schema=VERSION,plan_sha256=expected_sha256,profile_sha256=diagnostic_profile().sha256,
        files={k:{f:r[f] for f in ['sha256','bytes','mode']} for k,r in plan['files'].items()},symlinks=plan['symlinks'],
        elf=plan['elf'],oci=oci,payload_bytes=plan['payload_bytes'],actual_install_bytes_before_manifest=actual,
        installation_upper_bound_bytes=plan['installation_upper_bound_bytes'],original_versions=plan['original_versions'],
        source_runtime_manifest_sha256=RUNTIME_MANIFEST_SHA256,launch_blockers=list(BLOCKERS),
        runtime_qualified=False,launch_ready=False,model_calls=0,pod_calls=0,gpu_calls=0)
    _write(root/'manifest.json',receipt);(root/'incomplete.json').unlink()
    return D62RuntimeBundle(root,sha(root/'manifest.json'))


@dataclass(frozen=True)
class D62RuntimeBundle:
    directory: Path
    manifest_sha256: str

    def verify(self):
        from .verification import shared_static_result
        return shared_static_result('shared.d62-sealed-v1',
            [str(self.directory), self.manifest_sha256], self._verify_static)

    def _verify_static(self):
        root=_trusted(self.directory)
        if (root/'incomplete.json').exists() or sha(root/'manifest.json')!=self.manifest_sha256:
            raise ContractError('Runtime incomplete or manifest drift')
        value=json.loads((root/'manifest.json').read_text());actual=set()
        for d,dirs,names in os.walk(root/'rootfs',followlinks=False):
            for name in [*dirs,*names]:
                path=Path(d)/name;rel=path.relative_to(root/'rootfs').as_posix()
                if path.is_symlink():
                    actual.add(rel)
                    if value['symlinks'].get(rel)!=os.readlink(path): raise ContractError('Runtime symlink drift')
                elif path.is_file():
                    actual.add(rel);row=value['files'].get(rel)
                    if row is None or sha(path)!=row['sha256'] or path.stat().st_size!=row['bytes'] or stat.S_IMODE(path.stat().st_mode)!=row['mode']:
                        raise ContractError('Runtime file drift: '+rel)
                elif not path.is_dir(): raise ContractError('Runtime special file')
        if actual!=set(value['files'])|set(value['symlinks']): raise ContractError('Runtime inventory drift')
        for field in ['layer_sha256','config_sha256']:
            h=value['oci'][field]
            if sha(root/'oci/blobs/sha256'/h)!=h: raise ContractError('OCI blob drift')
        h=value['oci']['image_digest'].split(':')[1]
        if sha(root/'oci/blobs/sha256'/h)!=h: raise ContractError('OCI manifest drift')
        image=json.loads((root/'oci/blobs/sha256'/h).read_text())
        index=json.loads((root/'oci/index.json').read_text())
        layout=json.loads((root/'oci/oci-layout').read_text())
        if (layout!={'imageLayoutVersion':'1.0.0'} or len(index.get('manifests',[]))!=1
                or index['manifests'][0].get('digest')!=value['oci']['image_digest']
                or image.get('config',{}).get('digest')!='sha256:'+value['oci']['config_sha256']
                or len(image.get('layers',[]))!=1
                or image['layers'][0].get('digest')!='sha256:'+value['oci']['layer_sha256']):
            raise ContractError('OCI descriptor identity drift')
        config=json.loads((root/'oci/blobs/sha256'/value['oci']['config_sha256']).read_text())
        if config.get('rootfs',{}).get('diff_ids')!=['sha256:'+value['oci']['layer_sha256']]:
            raise ContractError('OCI rootfs identity drift')
        return value

    def deployment(self, *, case_id='test_H1_a'):
        value=self.verify()
        if case_id!='test_H1_a': raise ContractError('Only first-case D6.2 diagnostic proposal')
        profile=diagnostic_profile();stage=next(s for s in profile.stages if s.stage_id=='execution')
        return dict(schema=VERSION,task_id='D6.2',case_id=case_id,profile_sha256=profile.sha256,
            image=value['oci']['image_digest'],runtime_manifest_sha256=self.manifest_sha256,
            runtime_root=str(self.directory/'rootfs'),host_mounts=[],resources=stage.resource_request(),
            command_prefix=['/opt/d62/bin/python'],activity_seconds=1200,judge_seconds=600,
            install_preflight_bytes=INSTALL_LIMIT,controller={'cpu':2,'memory_mib':4096,'storage_bytes':256*1024**3},
            launch_ready=False,launch_blockers=list(BLOCKERS),primary_score=None)

    def require_launch_ready(self):
        self.verify();raise ContractError('D6.2 native launch closed: '+'; '.join(BLOCKERS))


@dataclass(frozen=True)
class D62DiagnosticProvider:
    """Concrete original-adapter deployment preflight; deliberately no allocator.

    Receives a genuinely frozen artifact. Planning checks all twelve original
    cases but returns only the authorized first-case execution/judge proposal.
    This object cannot be passed off as NativeArtifactBackend or a launch permit.
    """
    runtime: D62RuntimeBundle

    def preflight(self, adapter, binding, accepted):
        from .tasks.d6_artifact import D6ArtifactAdapter
        from .artifact_data import plan_data
        from .lifecycle import AcceptedArtifact
        if type(adapter) is not D6ArtifactAdapter or type(accepted) is not AcceptedArtifact:
            raise ContractError('Original D6 adapter and authenticated accepted artifact required')
        profile=diagnostic_profile()
        if binding.task_id!='D6.2' or adapter.profiles['D6.2'].sha256!=profile.sha256:
            raise ContractError('Independent D6.2 diagnostic profile required')
        binding.verify(adapter.root,profile)
        receipt=accepted.verify()
        invocations=adapter.post_submit_stages(binding,receipt)
        if [(x.case_key,x.stage_id) for x in invocations] != [(c,s) for c in binding.case_ids for s in ('execution','judge')]:
            raise ContractError('Original twelve-case plan/order changed')
        if len(binding.case_ids)!=12 or binding.case_ids[0]!='test_H1_a':
            raise ContractError('Original D6.2 case identity changed')
        rows=[]
        for item in invocations[:2]:
            rows.append(dict(stage_id=item.stage_id,case_id=item.case_key,argv=list(item.argv),
                inputs=[dict(path=f.path,sha256=f.sha256) for f in item.inputs],
                expected_outputs=list(item.expected_outputs),failure_outputs=item.failure_outputs,
                data_plan=plan_data(item.data_plan)))
        deployment=self.runtime.deployment()
        return dict(**deployment,binding_sha256=binding.sha256,accepted_receipt_sha256=accepted.receipt_sha256,
            original_invocations=rows,invocations_sha256=digest(rows),
            execution_environment={'PATH':'/opt/d62/bin:/usr/bin:/bin','PYTHONDONTWRITEBYTECODE':'1'},
            projection='Only original StageDataPlan inputs; accepted /work/submission, output /work/output; no host /usr mounts',
            judge_runtime='Separate original judge resource profile and deployment remain required; CPU rootfs does not qualify GPU judge',
            max_task_pods=2,development_pods=0,retries=0,model_calls=0,pod_calls=0,gpu_calls=0)

    def __call__(self, request):
        self.runtime.require_launch_ready()

    def native(self, *, launch_check):
        """Explicit finite native path; default offline planning stays closed.

        The caller supplies the independently supervised live allocation guard.
        This neither changes the diagnostic profile nor qualifies the runtime.
        """
        from .d62_native import D62NativeProvider
        return D62NativeProvider(self.runtime,launch_check)


def prepare_inputs(source_root, inventory_path, destination, candidate_root, *, inventory_sha256):
    """Materialize a fresh original-case binding/new public/fixed acceptance offline.

    No task module or candidate is executed. The original adapter performs its
    existing structural submission check; this is not development qualification.
    """
    from . import c2_public
    from .schema import FileIdentity
    from .tasks import d6
    from .tasks.d6_artifact import D6ArtifactAdapter,TASK_CODE
    from .lifecycle import accept_artifact,TransferProtection
    from .budgets import Deadline
    source_root=_trusted(source_root);destination=_trusted(destination)
    inventory_path=_trusted(inventory_path)
    if sha(inventory_path)!=inventory_sha256:raise ContractError('D6 source inventory changed')
    if destination.exists():raise ContractError('Fresh D6.2 input destination required')
    inventory=json.loads(inventory_path.read_text());package=destination/'package'
    package.mkdir(parents=True)
    def copy(source,path,expected):
        relative_path(path);out=package/path;out.parent.mkdir(parents=True,exist_ok=True)
        if out.exists():
            if sha(out)!=expected:raise ContractError('Input identity collision')
            return
        if sha(source)!=expected:raise ContractError('Original input drift: '+path)
        with Path(source).open('rb') as src,out.open('xb') as dst:shutil.copyfileobj(src,dst,1024**2)
        if sha(out)!=expected:raise ContractError('Input copy drift')
    for path,row in inventory['tasks']['D6.2']['files'].items():
        name=d6.RELEASE_PREFIX+'/'+path;copy(source_root/name,name,row['sha256'])
    # Constructor reads this separate task's config to validate its inventory;
    # it is never projected into the D6.2 binding or included as a case.
    path='tasks/D6.1/task_config.json';name=d6.RELEASE_PREFIX+'/'+path
    copy(source_root/name,name,inventory['tasks']['D6.1']['files'][path]['sha256'])
    copy(source_root/d6.SELECTOR_PATH,d6.SELECTOR_PATH,d6.SELECTOR_SHA256)
    copy(source_root/d6.RELEASE_PREFIX/'release.json',d6.RELEASE_PREFIX+'/release.json',d6.RELEASE_SHA256)
    code=[]
    for path in TASK_CODE:
        installed=Path(__file__).resolve().parents[1]/path.removeprefix('src/caesrbench/')
        identity=FileIdentity(path,sha(installed));copy(installed,path,identity.sha256);code.append(identity)
    release=json.loads((package/d6.RELEASE_PREFIX/'release.json').read_text())
    selected=next(r for r in release['tasks'] if r['task']=='D6.2')
    name=d6.RELEASE_PREFIX+'/'+selected['admission']
    copy(source_root/name,name,selected['admission_sha256'])
    profiles=load_profiles(revision='round2');profiles['D6.2']=diagnostic_profile()
    adapter=D6ArtifactAdapter(package,inventory,task_code=tuple(code),profiles=profiles)
    old=next(b for b in adapter.bindings() if b.task_id=='D6.2')
    public=adapter.prepare_public_package(old,destination/'public')
    binding=adapter.bind_public(old,public,target_prefix='harbor_public/D6.2')
    binding.verify(package,profiles['D6.2'])
    accepted=accept_artifact(Path(candidate_root),destination/'accepted',task_id='D6.2',
        profile_sha256=binding.profile_sha256,binding_sha256=binding.sha256,
        deadline=Deadline.start(60,now=time.monotonic()),stop_writers=lambda:True,
        validator=lambda p:adapter.validate_submission(binding,p),max_bytes=5*1024**3,max_entries=None,
        protection=TransferProtection(1024**2,1000,1024**2))
    _write(destination/'binding.json',binding.to_dict())
    _write(destination/'profile.json',profiles['D6.2'].data)
    _write(destination/'inputs.json',dict(task_id='D6.2',binding_sha256=binding.sha256,
        profile_sha256=binding.profile_sha256,accepted_receipt_sha256=accepted.receipt_sha256,
        candidate_inventory_sha256=accepted.verify()['inventory_sha256'],source_inventory_sha256=inventory_sha256,
        public_receipt_sha256=public.receipt_sha256,model_calls=0,pod_calls=0,candidate_executed=False,
        scope='Static fixed maintainer candidate; no model development or native execution'))
    return adapter,binding,accepted


def load_prepared_inputs(directory):
    """Reopen the exact reviewed round9 binding without rebuilding its package.

    The original adapter's complete twelve-case planner still verifies the
    selected corpus and every static input. No adjacent source tree is searched.
    """
    from .schema import TaskBinding
    from .lifecycle import AcceptedArtifact
    from .tasks.d6_artifact import D6ArtifactAdapter, TASK_CODE
    root=_trusted(directory)
    binding=TaskBinding.from_dict(json.loads((root/'binding.json').read_bytes()))
    if binding.sha256!='7e1a1efec8644d8db3200b3276009d2e6456644f3f8b661b4c6a623fb16436e4':
        raise ContractError('Only the reviewed round9 D6.2 cold binding is supported')
    profile=diagnostic_profile();binding.verify(root/'package',profile)
    if json.loads((root/'profile.json').read_bytes())!=profile.data:
        raise ContractError('Prepared diagnostic profile changed')
    accepted=AcceptedArtifact(root/'accepted','d624e4b6dc3630a0cec948906dee106a773b5319440dece804fad3ff1f33d3bf')
    accepted.verify()
    for name in TASK_CODE:
        installed=Path(__file__).resolve().parents[1]/name.removeprefix('src/caesrbench/')
        if sha(installed)!=sha(root/'package'/name):raise ContractError('Original D6 adapter code drift')
    adapter=object.__new__(D6ArtifactAdapter)
    adapter.root=root/'package';adapter.profiles={'D6.2':profile};adapter._bindings={'D6.2':binding}
    adapter._public_prefixes={'D6.2':'harbor_public/D6.2'};adapter._public_packages={}
    corpus=json.loads((adapter.root/binding.entrypoints['corpus']).read_bytes())
    adapter.inventory={'tasks':{'D6.2':{'corpus':corpus}}}
    adapter.post_submit_stages(binding,accepted.verify())
    return adapter,binding,accepted


def verify_import_smoke(bundle, evidence_path):
    """Verify observed loader files against sealed bytes; not task qualification."""
    manifest=bundle.verify();evidence=json.loads(Path(evidence_path).read_text())
    if evidence.get('exit_code')!=0:raise ContractError('Isolated numerical import smoke did not complete')
    observed=json.loads(evidence['stdout'])
    if ({k:observed[k] for k in ['python','numpy','scipy']} !=
            {k:manifest['original_versions'][k] for k in ['python','numpy','scipy']}
            or observed['prefix']!='/opt/d62' or observed['solution']!=[2.0,3.0]):
        raise ContractError('Original interpreter/numerical identity mismatch')
    loaded={}
    for name in observed['loaded_libraries']:
        if name=='linux-vdso.so.1':continue  # kernel supplied, not a filesystem library
        if not name.startswith('/'):raise ContractError('Unresolved loaded library')
        relative=posixpath.normpath(name).lstrip('/')
        if relative not in manifest['files']:raise ContractError('Loaded library outside sealed inventory: '+name)
        loaded[relative]=manifest['files'][relative]['sha256']
    if not any('numpy.libs/libopenblas' in p for p in loaded) or not any('scipy.libs/libscipy_openblas' in p for p in loaded):
        raise ContractError('Original NumPy/SciPy OpenBLAS observation missing')
    return dict(evidence_sha256=sha(evidence_path),runtime_manifest_sha256=bundle.manifest_sha256,
                observed_versions={k:observed[k] for k in ['python','numpy','scipy']},loaded_files=loaded,
                numerical_fixture='2x2 solve/eigenvalues only; original candidate/solver not executed',
                task_qualified=False,workspace_capacity_verified=False)


def main(argv=None):
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('snapshot');p.add_argument('--release-root',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('install');p.add_argument('--plan',type=Path,required=True);p.add_argument('--plan-sha256',required=True);p.add_argument('--destination',type=Path,required=True)
    p=sub.add_parser('verify');p.add_argument('--directory',type=Path,required=True);p.add_argument('--manifest-sha256',required=True)
    args=parser.parse_args(argv)
    if args.command=='snapshot':
        _write(args.output,snapshot(args.release_root));print(json.dumps({'plan_sha256':sha(args.output)}))
    elif args.command=='install':
        bundle=install(args.plan,args.destination,expected_sha256=args.plan_sha256)
        print(json.dumps({'directory':str(bundle.directory),'manifest_sha256':bundle.manifest_sha256}))
    else: print(json.dumps(D62RuntimeBundle(args.directory,args.manifest_sha256).deployment()))


if __name__=='__main__': main()
