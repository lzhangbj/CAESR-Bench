"""Explicit ordinary-C2 diagnostic runtime recipes; no allocation or qualification.

The original scientific profiles remain immutable. Unknown D6 resources are
filled only in these versioned engineering profiles, with their preimages kept.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil

from .schema import ContractError, FileIdentity, TaskProfile, canonical_bytes, relative_path

VERSION='harbor-c2-ordinary-diagnostic-v1'
TASKS=('D4.4','D4.5','D6.1','D6.3','D6.4')
SHARED='e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
D4_TASKS=tuple(f'D4.{n}' for n in range(1,6))

def supported_tasks(revision=None):
    from .tasks.d4_case_config import VERSION as d4_revision
    return D4_TASKS if revision == d4_revision else TASKS

SOURCES={
 'D4.1':('shared-cpu',SHARED),'D4.2':('shared-cpu',SHARED),'D4.3':('shared-cpu',SHARED),
 'D4.4':('D4.4-gpu','3884deea2d763d7b6e76059417aa231cdbd8567da8523732a042d1afb4a82e8d'),
 'D4.5':('shared-cpu',SHARED),
 'D6.1':('D6.1','b444e203bc4636a8d7bd9cde5fcefd3a2290d387767a10640fc49ba9d8f589b1'),
 'D6.3':('shared-cpu',SHARED),'D6.4':('D6.4',SHARED)}
D44_EXTRA='9c0fa17541ca1f24ac5b1a47212bf7d6965ae2b1970b0103a11eedfff697a149'
D44_BOOT='8aa42eb01f7d2b223bc0726f5caad302ef103b66a5d5d1fbcdbd14d6c1610b4f'
D44_SECCOMP='88759d9ae09143c3b37141f1d72890a371e2682ea0a6550c6f4bdef85b8beb2f'


def selected_profile(task, *, revision=None):
    from .c2_ordinary_resources import runtime_kind
    runtime_kind(VERSION, revision)
    from .tasks.d4_case_config import VERSION as d4_revision, case_profile
    if revision == d4_revision:
        from .registry import load_profiles
        if task not in D4_TASKS:raise ContractError('D4 revision requires D4 task')
        return case_profile(load_profiles(revision='round2')[task])
    if revision is not None:
        from .tasks.d6_resources import selected_profile as revised
        if task not in TASKS:raise ContractError('Unsupported ordinary C2 task')
        return revised(task)
    from .registry import load_profiles
    if task not in TASKS:raise ContractError('Unsupported ordinary C2 task')
    original=load_profiles(revision='round2')[task]
    if task not in ('D6.3','D6.4'):return original
    data=original.data
    execution=next(s for s in data['stages'] if s['stage_id']=='execution')
    before=dict(execution['resources'])
    selected={'runtime_mib':24576}
    if task=='D6.4':selected.update(cpu_request=8,cpu_limit=8,memory_request_mib=16384,
                                  memory_limit_mib=16384,workspace_mib=16384)
    if any(before[key] is not None for key in selected):raise ContractError('Original unknown resource preimage changed')
    execution['resources'].update(selected)
    data.update(diagnostic_revision=VERSION,diagnostic_parent_sha256=original.sha256,
        diagnostic_resources=dict(original=before,engineering_selection=selected,qualification_passed=False,
            maximum_legal_candidate_capacity_proven=False))
    data['unresolved']=list(data.get('unresolved',[]))+[
        'Engineering allocation only; original unknown resources and general candidate capacity remain unqualified.']
    return TaskProfile.from_dict(data)


def execution_profile(stage,task):
    from .c1_native_runtime import stage_profile
    from dataclasses import replace
    result=replace(stage_profile(stage),guest_shm_mib=256,cuda_cache_mib=0)
    # Original D4.4 accepted inputs are readonly; its per-file bound applies to
    # scratch only. The guest rlimit cannot constrain already accepted weights.
    if task=='D4.4' and stage.stage_id=='execution':
        result=replace(result,guest_processes=128,guest_file_bytes=512*1024**2)
    if task=='D6.3' and stage.stage_id=='execution':
        result=replace(result,guest_processes=128,guest_file_bytes=1024**3)
    return result


def sha(path):
    from .artifact_backend import _sha
    return _sha(path)


def driver(name):
    return re.match(r'^(?:libcuda(?:\.|$)|libnvidia)',Path(name).name) is not None


def support_sources():
    from caesrbench.runtime.probes import session_worker
    from .artifact_backend import controller_code_identity
    code=controller_code_identity()
    sources={'session_worker.py':Path(session_worker.__file__),
             'ordinary_worker.py':Path(__file__).with_name('c2_ordinary_worker.py')}
    sources.update({'controller/caesrbench/'+name:Path(code['root'])/name for name in code['files']})
    return sources


@dataclass(frozen=True)
class OrdinaryRuntime:
    root: Path
    manifest: FileIdentity
    kind: str=VERSION

    @property
    def identity(self):
        return dict(root=str(self.root),manifest=dict(path=self.manifest.path,sha256=self.manifest.sha256),kind=self.kind)

    def verify(self,full=True):
        from .verification import published_full_verification
        return published_full_verification('shared.ordinary-runtime-v1',
            [str(self.root), self.kind, self.manifest.path, self.manifest.sha256], full, lambda flag: self._verify_static(full=flag))

    def _verify_static(self,full=True):
        from .artifact_backend import _plain
        root=_plain(self.root);self.manifest.verify(root)
        m=json.loads((root/self.manifest.path).read_bytes());task=m.get('task_id')
        from .c2_ordinary_resources import runtime_revision
        revision=runtime_revision(self.kind, VERSION)
        if (m.get('schema')!=self.kind or task not in supported_tasks(revision)
                or m.get('source_manifest_sha256')!=SOURCES[task][1]
                or m.get('profile_sha256')!=selected_profile(task, revision=revision).sha256
                or m.get('qualification_passed') is not False):
            raise ContractError('Exact ordinary C2 diagnostic runtime required')
        original=json.loads((root/'source_manifest.json').read_bytes())
        if sha(root/'source_manifest.json')!=SOURCES[task][1]:raise ContractError('Original runtime manifest changed')
        effective=original['files']
        extra={}
        if task=='D4.4':
            if sha(root/'supplement_manifest.json')!=D44_EXTRA:raise ContractError('D4.4 selected task runtime manifest changed')
            supplement=json.loads((root/'supplement_manifest.json').read_bytes());effective=supplement['files']
            extra={'rootfs/opt/packages/'+n:h for n,h in supplement.get('packages',{}).items()}
            # Tiny synthetic test manifests omit these explicitly; real task
            # manifest bytes above always contain the pinned seccomp identity.
            if 'seccomp_sha256' in supplement:
                if supplement['seccomp_sha256']!=D44_SECCOMP:raise ContractError('Original D4.4 seccomp changed')
                extra.update({'rootfs/trusted/gvisor_exec.py':D44_BOOT,'rootfs/trusted/seccomp.bpf':D44_SECCOMP})
            extra['supplement_manifest.json']=D44_EXTRA
        if task=='D6.4':extra.update(m['supplements'])
        expected={'rootfs/'+name:value for name,value in effective.items() if not driver(name)}
        expected.update(extra);expected['source_manifest.json']=SOURCES[task][1]
        if any(m['files'].get(name,{}).get('sha256')!=value for name,value in expected.items()):
            raise ContractError('Original runtime inventory changed')
        if m['excluded_driver_files']!=sorted(name for name in effective if driver(name)):
            raise ContractError('Assigned driver exclusion policy changed')
        sources=support_sources()
        for name,source in sources.items():
            if m['files'].get(name,{}).get('sha256')!=sha(source):raise ContractError('Installed controller/runtime wrapper changed')
        if set(m['files'])!=set(expected)|set(sources):raise ContractError('Runtime contains undeclared additional files')
        if not isinstance(m.get('files'),dict) or not m['files']:raise ContractError('Complete ordinary runtime inventory required')
        for name,row in m['files'].items():
            relative_path(name)
            if set(row)!={'sha256','bytes','mode'} or type(row['bytes']) is not int or row['bytes']<0:
                raise ContractError('Malformed runtime inventory')
            if not name.startswith(('rootfs/','controller/')) and name not in ('source_manifest.json','session_worker.py','ordinary_worker.py','supplement_manifest.json'):
                raise ContractError('Unexpected runtime namespace')
        if full:
            actual={str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
            if any(p.is_symlink() for p in root.rglob('*')) or actual!=set(m['files'])|{self.manifest.path}:
                raise ContractError('Ordinary runtime file set changed')
            from .verification import verify_files
            verify_files((FileIdentity(name,row['sha256']) for name,row in m['files'].items()),root)
            for name,row in m['files'].items():
                p=root/name
                if p.stat().st_size!=row['bytes'] or p.stat().st_mode&0o777!=row['mode']:
                    raise ContractError('Runtime size/mode drift')
        return m


def prepare_runtime(release_root,destination,task, *, revision=None):
    """Copy original offline bytes. Never edit frozen runtime or borrow host libs."""
    from .artifact_backend import _plain
    if task not in supported_tasks(revision):raise ContractError('Unsupported C2 runtime task')
    from .c2_ordinary_resources import runtime_kind
    kind=runtime_kind(VERSION, revision)
    selected_profile(task, revision=revision)
    release=_plain(release_root);source=release/'assets/runtimes'/SOURCES[task][0]
    FileIdentity('runtime_manifest.json',SOURCES[task][1]).verify(source)
    original=json.loads((source/'runtime_manifest.json').read_bytes())
    if not str(original.get('python','')).startswith('3.12.7') or original.get('numpy')!='1.26.4' or original.get('scipy')!='1.13.1':
        raise ContractError('Original numerical ABI changed')
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False);files={}
    def copy(src,name,expected=None):
        _plain(src);relative_path(name)
        if not src.is_file():raise ContractError('Missing original runtime file')
        actual=sha(src)
        if expected is not None and actual!=expected:raise ContractError('Original runtime source drift: '+name)
        out=root/name;out.parent.mkdir(parents=True,exist_ok=True)
        if out.exists():raise ContractError('Runtime projection collision: '+name)
        shutil.copyfile(src,out);out.chmod(src.stat().st_mode&0o777)
        if sha(out)!=actual:raise ContractError('Runtime copy drift')
        files[name]=dict(sha256=actual,bytes=out.stat().st_size,mode=out.stat().st_mode&0o777)
    copy(source/'runtime_manifest.json','source_manifest.json',SOURCES[task][1])
    effective=original['files']
    if task=='D4.4':
        # The task's later, independently pinned complete inventory records its
        # CUDA/CuPy additions and the replaced libgomp. The older base manifest
        # is retained as provenance, never misrepresented as the final file set.
        p=release/'tasks/D4.4/runtime_manifest.json'
        FileIdentity('runtime_manifest.json',D44_EXTRA).verify(p.parent)
        effective=json.loads(p.read_bytes())['files']
    for name,value in effective.items():
        if not driver(name):copy(source/name,'rootfs/'+name,value)
    supplements={}
    if task=='D4.4':
        p=release/'tasks/D4.4/runtime_manifest.json'
        copy(p,'supplement_manifest.json',D44_EXTRA);supplements['manifest_sha256']=D44_EXTRA
        extra=json.loads(p.read_bytes())
        for name,value in extra['packages'].items():copy(release/'tasks/D4.4/runtime/packages'/name,'rootfs/opt/packages/'+name,value)
        copy(release/'scripts/d4_4_pilot_v1/gvisor_exec.py','rootfs/trusted/gvisor_exec.py',D44_BOOT)
        copy(release/'tasks/D4.4/seccomp.bpf','rootfs/trusted/seccomp.bpf',D44_SECCOMP)
    if task=='D6.4':
        # D6.4's selected source inventory binds all extra decoder files. Keep a
        # complete explicit supplement inventory, never import from the host.
        extra=release/'tasks/D6.4/extra'
        for p in sorted(extra.rglob('*')):
            if p.is_symlink():raise ContractError('Linked D6.4 extra')
            if p.is_file():
                name='rootfs/opt/d64-extra/'+str(p.relative_to(extra));copy(p,name);supplements[name]=files[name]['sha256']
    for name,path in support_sources().items():copy(path,name)
    m=dict(schema=kind,task_id=task,profile_sha256=selected_profile(task, revision=revision).sha256,
        source_manifest_sha256=SOURCES[task][1],files=files,supplements=supplements,
        excluded_driver_files=sorted(name for name in effective if driver(name)),
        terminal_python='3.12.7',numpy='1.26.4',scipy='1.13.1',
        payload_bytes=sum(row['bytes'] for row in files.values()),qualification_passed=False,
        os_and_assigned_driver_sealed=False,hard_disk_quota=False,
        runtime_scope='original execution/judge numerical commands; development and media are not allocated',
        unresolved_dependencies=(['D6.3 selected-release admission pins runtime_extra, renderer and renderer_libraries; these development-only dependencies are separately installed by the typed development recipe. This numerical post runtime does not include them. Arbitrary candidate dependency coverage unqualified.'] if task=='D6.3' else []))
    manifest=root/'runtime_manifest.json';manifest.write_bytes(canonical_bytes(m)+b'\n')
    runtime=OrdinaryRuntime(root,FileIdentity(manifest.name,sha(manifest)),kind);runtime.verify();return runtime
