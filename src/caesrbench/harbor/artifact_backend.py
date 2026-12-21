"""Installed native artifact backend for D2 judges and D4.1/D4.2 diagnostics.

This module never grants allocation permission. The factory requires a separate
finite authorizer, an exact runtime descriptor and explicit binding allowlist.
Task commands/data plans come from registered maintainer adapters. No local task
execution, provider fallback, model call, implicit runtime download at planning,
or qualification promotion is provided.
"""
from __future__ import annotations
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs

import asyncio
from dataclasses import dataclass
import hashlib
import inspect
import json
import math
from pathlib import Path, PurePosixPath
import shutil
import time

from .artifact_data import ResolvedData, guest_path
from .pipeline import StageExecution
from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path

MIB = 1024**2
GIB = 1024**3
C1_KIND = 'harbor-d21-provisioning-v1'
C2_KIND = 'c2_shared_runtime'
from .d2_native_runtime import KIND as D2_OFFLINE_KIND
C1_KINDS = (C1_KIND, D2_OFFLINE_KIND)

WORKSPACE_STAGE_MARKER = r'''
import json,pathlib,sys
base=pathlib.Path('/workspace/session');marker=base/'harbor-stage-mounts.json'
value=json.loads(sys.argv[1])
if any(p.is_symlink() for p in (marker,*marker.parents)):raise ValueError('Linked staging marker')
if value['state']=='pending':
 with marker.open('x') as stream:json.dump(value,stream)
else:
 old=json.loads(marker.read_text())
 if old['state']!='pending':raise ValueError('Staging already finalized')
 for name in value['trees']:
  if name not in ('stage','package'):raise ValueError('Unsupported guest mount')
  source=base/'work/harbor-stage-inputs'/name
  if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):raise ValueError('Missing staged tree')
  target=pathlib.Path('/runtime')/name
  if target.is_symlink():raise ValueError('Linked guest mount point')
  target.mkdir(exist_ok=True)
  if any(target.iterdir()):raise ValueError('Guest mount would hide existing runtime inputs')
 temporary=marker.with_suffix('.tmp')
 with temporary.open('x') as stream:json.dump(value,stream)
 temporary.replace(marker)
print(json.dumps({'state':value['state'],'trees':value['trees']}))
'''


def _plain(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Backend paths must have trusted unlinked ancestors')
    return path


def _sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(MIB), b''): h.update(chunk)
    return h.hexdigest()


def controller_code_identity():
    from .verification import published_result
    return published_result('d54-controller', str(Path(__file__).parent.parent), _controller_code_identity)


def _controller_code_identity():
    """Bind all installed code/data, including any executable Python caches.

    ``-B`` prevents cache writes, but Python may still load an existing cache.
    Clean sealed installations omit caches; source-tree callers must bind every
    actual member so a later injection or replacement changes their identity.
    """
    root=_plain(Path(__file__).parent.parent)
    files={}
    for path in sorted(root.rglob('*')):
        if path.is_symlink(): raise ContractError('Controller installation contains a linked member')
        if path.is_file(): files[str(path.relative_to(root))]=_sha(path)
        elif not path.is_dir(): raise ContractError('Controller installation has nonregular data')
    return dict(root=str(root),files=files)


@dataclass(frozen=True)
class RuntimeBundle:
    root: Path
    manifest: FileIdentity
    kind: str

    @property
    def identity(self):
        return dict(root=str(_plain(self.root)), manifest=dict(path=self.manifest.path,sha256=self.manifest.sha256), kind=self.kind)

    def verify(self, *, full=True):
        from .verification import published_full_verification
        return published_full_verification('shared.runtime-bundle-v1',
            [str(self.root), self.kind, self.manifest.path, self.manifest.sha256], full, lambda flag: self._verify_static(full=flag))

    def _verify_static(self, *, full=True):
        root = _plain(self.root)
        self.manifest.verify(root)
        data = json.loads((root/self.manifest.path).read_text())
        if self.kind == C2_KIND:
            if self.manifest.path != 'runtime_manifest.json' or data.get('kind') != 'd4.3-development-v13':
                raise ContractError('D4.1/D4.2 require their original shared CPU runtime kind')
        elif self.kind == C1_KIND:
            if data.get('kind') != C1_KIND or data.get('task_id') != 'D2.1' or data.get('blender_version') != '4.5.3':
                raise ContractError('Incorrect D2.1 provisioning identity')
        elif self.kind == D2_OFFLINE_KIND:
            from .d2_native_runtime import validate_manifest
            validate_manifest(data)
        elif self.kind == 'harbor-c1-offline-provisioning-v1':
            from .c1_native_runtime import validate_manifest
            validate_manifest(data)
        else:
            raise ContractError('Unsupported explicit runtime kind')
        files = data.get('files')
        if not isinstance(files, dict) or not files:
            raise ContractError('Runtime requires a nonempty complete file inventory')
        identities = tuple(FileIdentity(name, sha) for name,sha in files.items())
        if self.manifest.path in files:
            raise ContractError('Runtime manifest cannot recursively hash itself')
        if full:
            actual = set()
            for path in root.rglob('*'):
                if path.is_symlink(): raise ContractError('Runtime contains a symlink')
                if path.is_file(): actual.add(str(path.relative_to(root)))
                elif not path.is_dir(): raise ContractError('Runtime contains a nonregular entry')
            if actual != set(files) | {self.manifest.path}:
                raise ContractError('Runtime missing or undeclared files')
            for file in identities: file.verify(root)
        return data


def prepare_d21_runtime(destination, profile):
    """Generate trusted provisioning files only; no network, Blender, or GPU use.

    Actual setup later uses original SHA-pinned renderer/scientific provisioners.
    This is a provisioning recipe, not an offline installed runtime certificate.
    """
    if profile.task_id != 'D2.1': raise ContractError('Only D2.1 provisioning is implemented')
    stage = next(s.data for s in profile.stages if s.stage_id == 'judge')
    from caesrbench.runtime.d2_reconstruction_stages import _provisioning_files
    from caesrbench.runtime.probes import blender_runtime
    if blender_runtime.VERSION != '4.5.3': raise ContractError('Blender 4.5.3 is required')
    payload = _provisioning_files('D2.1', 'judge')
    old = b'assert resource.getrlimit(resource.RLIMIT_FSIZE)==(34359738368,34359738368)'
    new_limit = stage['resources']['workspace_mib']*MIB
    if payload['warmup.py'].count(old) != 1:
        raise ContractError('Original D2.1 warmup shape changed; review before versioning')
    payload['warmup.py'] = payload['warmup.py'].replace(old,
        f'assert resource.getrlimit(resource.RLIMIT_FSIZE)==({new_limit},{new_limit})'.encode())
    root = _plain(destination)
    root.mkdir(parents=True, exist_ok=False)
    for name,raw in payload.items():
        relative_path(name)
        target = root/name; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(raw)
    manifest = dict(kind=C1_KIND, task_id='D2.1', profile_sha256=profile.sha256,
        blender_version=blender_runtime.VERSION, blender_archive_sha256=blender_runtime.ARCHIVE_SHA256,
        files={name:hashlib.sha256(raw).hexdigest() for name,raw in payload.items()},
        provisioning_network='original pinned trusted downloads during authorized setup only',
        source_warmup_fsize=34359738368, target_warmup_fsize=new_limit, qualified=False)
    path = root/'runtime_manifest.json'; path.write_bytes(canonical_bytes(manifest)+b'\n')
    result = RuntimeBundle(root, FileIdentity(path.name,_sha(path)), C1_KIND)
    result.verify()
    return result


def execution_profile(stage, *, c1):
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    r = stage['resources']
    if (any(r.get(k) is None for k in ('cpu_request','cpu_limit','memory_request_mib','memory_limit_mib',
            'gpu_count','runtime_mib','workspace_mib'))
            or r['cpu_request'] != r['cpu_limit'] or r['memory_request_mib'] != r['memory_limit_mib']
            or type(r['cpu_limit']) is not int or r['gpu_count'] != 1 or r.get('gpu_types') != ['H100 80GB']):
        raise ContractError('Backend requires exact known integer CPU/RAM and one H100 resource profile')
    return ExecutionProfile(cpu_cores=r['cpu_limit'], memory_mib=r['memory_limit_mib'],
        gpu_count=r['gpu_count'], workspace_mib=r['workspace_mib'], runtime_storage_mib=r['runtime_mib'],
        workspace_medium='Disk', command_wall_seconds=stage['active_seconds'], guest_processes=256,
        guest_open_files=1024, guest_file_bytes=r['workspace_mib']*MIB,
        guest_shm_mib=1024 if c1 else 256, cuda_cache_mib=4096 if c1 else 0)


def project_data(data, destination):
    """Copy only resolved authenticated payloads, never receipt/controller trees."""
    if not isinstance(data, ResolvedData): raise ContractError('Explicit resolved guest data required')
    data.verify()
    root = _plain(destination); root.mkdir(parents=True, exist_ok=False)
    projected = {}
    for item in data.inputs.values():
        _plain(item.root)
        target = guest_path(item.guest_path)
        if PurePosixPath(target).parts[1] not in ('public','stage','package'):
            raise ContractError('Native backend supports public/stage/package input namespaces only')
        if not item.files:
            # An explicitly allowed failed-stage payload stays absent; no fake
            # capture or file is manufactured. Parent directories support scorer IO.
            (root/target.lstrip('/')).parent.mkdir(parents=True,exist_ok=True)
        for name,identity in item.files.items():
            if name != identity.path: raise ContractError('Resolved file key differs from identity')
            if item.path and name == item.path:
                guest = target
            else:
                prefix = item.path+'/' if item.path else ''
                if not name.startswith(prefix): raise ContractError('Resolved file escapes projection prefix')
                guest = target+'/'+name[len(prefix):]
            if guest in projected: raise ContractError('Guest projection collision')
            identity.verify(item.root)
            dest = root/guest.lstrip('/'); dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(item.root/name,dest)
            # Preserve executable bits, not write permission or ownership.
            dest.chmod(0o444 | ((item.root/name).stat().st_mode & 0o111))
            if _sha(dest) != identity.sha256: raise ContractError('Projection changed during copy')
            projected[guest] = identity.sha256
    for guest,raw in data.configs.items():
        guest_path(guest)
        if PurePosixPath(guest).parts[1] not in ('stage','package'):
            raise ContractError('Generated controller config requires private stage/package namespace')
        target=root/guest.lstrip('/'); target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists(): raise ContractError('Generated config collides with payload')
        target.write_bytes(raw); target.chmod(0o444)
        projected[guest]=hashlib.sha256(raw).hexdigest()
    data.verify()
    return root,projected


class ArtifactBackendFactory:
    """Explicit installable factory; transport override is for labelled tests only."""
    def __init__(self, runtime, *, allowed_bindings, launch_check, capture_bytes=None, transport_factory=None):
        if not isinstance(runtime, RuntimeBundle) or not callable(launch_check):
            raise ContractError('Runtime identity and independent launch authorizer required')
        if not isinstance(allowed_bindings, tuple) or not allowed_bindings or len(set(allowed_bindings)) != len(allowed_bindings):
            raise ContractError('Explicit unique binding allowlist required')
        for sha in allowed_bindings: FileIdentity('binding.json',sha)
        runtime.verify(full=False)
        if runtime.kind==C2_KIND and (type(capture_bytes) is not int or capture_bytes<=0):
            raise ContractError('C2 requires explicit original task capture byte limit')
        self.runtime,self.allowed_bindings,self.launch_check=runtime,allowed_bindings,launch_check
        self.capture_bytes=capture_bytes
        self.transport_factory=transport_factory
        self.controller_code_sha256=digest(controller_code_identity()) if transport_factory is None else None
        self.backend_id='native-artifact-v1:'+digest(dict(runtime=runtime.identity, bindings=list(allowed_bindings),
            module_sha256=_sha(Path(__file__)), capture_bytes=capture_bytes,
            controller_code_sha256=self.controller_code_sha256,
            recording_transport=transport_factory is not None))

    def verify_controller(self):
        if self.controller_code_sha256 is not None and digest(controller_code_identity())!=self.controller_code_sha256:
            raise ContractError('Installed controller/native transport code or data changed')

    def __call__(self, request):
        if request.binding.sha256 not in self.allowed_bindings:
            raise ContractError('Production backend binding is not explicitly allowed')
        return ArtifactBackend(request,self.runtime,self.launch_check,self.transport_factory,self.capture_bytes,self.verify_controller)


class ArtifactBackend:
    def __init__(self, request, runtime, launch_check, transport_factory=None, capture_bytes=None, controller_check=None):
        self.request,self.runtime,self.launch_check=request,runtime,launch_check
        self.transport_factory,self.transport,self.outcome=transport_factory,None,None
        self._allocation_check=None
        self.controller_check=controller_check
        self.directory=_plain(request.directory)
        self.stage=next(s for s in request.profile.stages if s.stage_id==request.invocation.stage_id)
        task,stage=request.binding.task_id,request.invocation.stage_id
        if not ((runtime.kind==C2_KIND and task in ('D4.1','D4.2') and stage in ('execution','judge'))
                or (runtime.kind==C1_KIND and task=='D2.1' and stage=='judge')
                or (runtime.kind==D2_OFFLINE_KIND and task in ('D2.2','D2.3','D2.4','D2.5') and stage=='judge')):
            raise ContractError('Native artifact backend does not support this exact task/stage/runtime')
        if request.case_id not in request.binding.case_ids or request.invocation.case_key not in (None,request.case_id):
            raise ContractError('Native backend case differs from bound invocation')
        if request.data is None or request.invocation.data_plan is None:
            raise ContractError('Native backend requires admission-bound explicit StageDataPlan')
        if dict(request.resource_request)!=self.stage.resource_request():
            raise ContractError('Backend resource request differs from admitted stage')
        self.profile=execution_profile(self.stage.data,c1=runtime.kind in C1_KINDS)
        cap=capture_bytes if runtime.kind==C2_KIND else request.profile.data.get('limits',{}).get('capture_bytes')
        if type(cap) is not int or cap<=0: raise ContractError('Original task capture bound is unknown')
        # Candidate legality uses only the original task cap. Operational wire
        # protection is independent and cannot turn a valid artifact into zero.
        self.capture_bytes=cap
        self.transfer_bytes=min(cap,request.controls.transfer.max_bytes)
        if runtime.kind in C1_KINDS:
            manifest=runtime.verify(full=False)
            if manifest.get('profile_sha256')!=request.profile.sha256 or manifest.get('task_id')!=task:
                raise ContractError('D2 provisioning was generated for another task or resource profile')
        if runtime.kind==D2_OFFLINE_KIND:
            transferred=sum((runtime.root/name).stat().st_size for name in manifest['files'])+(runtime.root/runtime.manifest.path).stat().st_size
            if transferred>request.controls.transfer.max_bytes or transferred>self.profile.workspace_mib*MIB:
                raise ContractError('Offline D2 installer exceeds admitted transfer/workspace capacity')
        if runtime.kind==C2_KIND and self.profile.runtime_storage_mib!=24576:
            raise ContractError('C2 runtime needs the declared 24 GiB runtime volume')
        expected='/work/capture' if stage=='execution' else '/work/results'
        if request.data.output_root!=expected:
            raise ContractError('Output root differs from supported original task ABI')
        static={f.path for f in request.invocation.inputs}
        projected={i.path for i in request.data.inputs.values() if i.source=='static'}
        if not projected<=static or request.binding.entrypoints[stage] not in projected:
            raise ContractError('Native stage entrypoint must be explicitly projected from bound inputs')
        entry=[i.guest_path for i in request.data.inputs.values() if i.source=='static' and i.path==request.binding.entrypoints[stage]]
        if (len(entry)!=1 or len(request.invocation.argv)<2 or request.invocation.argv[0] not in ('python3','/usr/bin/python3')
                or request.invocation.argv[1]!=entry[0]):
            raise ContractError('Native argv must invoke the exact bound Python entrypoint directly')
        public={f.path for f in request.binding.public_files}
        for item in request.data.inputs.values():
            parts=PurePosixPath(guest_path(item.guest_path)).parts
            if parts[1] not in ('public','stage','package'):
                raise ContractError('Unsupported native guest input namespace')
            if parts[1]=='public' and not (item.source=='static' and item.path in public):
                raise ContractError('Only selected public identities may enter public namespace')
            if runtime.kind in C1_KINDS and parts[1]!='public':
                if len(parts)<4 or parts[1]!='stage' or parts[2] not in ('submission','capture','private','runtime','models','query','reference'):
                    # Whole accepted root is the one legitimate /stage/submission directory.
                    if not (item.source=='accepted' and item.guest_path=='/stage/submission'):
                        raise ContractError('Unsupported D2.1 immutable input slot')
        for path in request.data.configs:
            parts=PurePosixPath(path).parts
            if runtime.kind in C1_KINDS and (len(parts)<4 or parts[1]!='stage' or parts[2] not in ('private','runtime','query','reference')):
                raise ContractError('Unsupported D2.1 generated config slot')
        self._verify()

    def _verify(self):
        if self.controller_check is not None: self.controller_check()
        r=self.request
        r.binding.verify(r.package_root,r.profile)
        receipt=r.accepted.verify()
        if (receipt['binding_sha256'],receipt['profile_sha256'],receipt['task_id'])!=(r.binding.sha256,r.profile.sha256,r.binding.task_id):
            raise ContractError('Backend acceptance identity changed')
        for handoff in r.predecessors.values(): handoff.verify()
        r.data.verify()
        self.runtime.verify(full=False)

    @property
    def setup_deadline(self):
        return getattr(self.transport,'setup_deadline',None)

    def set_allocation_check(self, check):
        if self._allocation_check is not None or not callable(check) or self.transport is not None:
            raise ContractError('Shared allocation check may be bound exactly once before allocation')
        self._allocation_check=check

    async def _authorize(self):
        authorized=self.launch_check()
        if inspect.isawaitable(authorized): authorized=await authorized
        if authorized is not True: raise ContractError('Independent artifact allocation denied')
        if self._allocation_check is None:
            if self.transport_factory is None:
                raise ContractError('Production backend requires the shared stop/deadline allocation guard')
        else:
            result=self._allocation_check()
            if inspect.isawaitable(result): result=await result
            if result is False: raise ContractError('Shared artifact allocation denied')

    async def allocate(self):
        if self.transport is not None: raise ContractError('A stage cannot allocate twice')
        self._verify()
        await asyncio.to_thread(self.runtime.verify)
        await self._authorize()  # Recheck after the runtime verifier yielded.
        self.directory.mkdir(parents=True,exist_ok=False)
        transport_factory=self.transport_factory or NativeTransport
        self.transport=transport_factory(self.request,self.runtime,self.profile)
        if hasattr(self.transport,'set_allocation_check'):
            self.transport.set_allocation_check(self._authorize)
        return await self.transport.allocate()

    async def setup(self):
        if self.transport is None: raise ContractError('Setup requires completed allocation')
        self._verify()
        projection,files=await asyncio.to_thread(project_data,self.request.data,self.directory/'projection')
        (self.directory/'projection.json').write_bytes(canonical_bytes(dict(
            resolved_sha256=self.request.data.sha256,files=files,runtime=self.runtime.identity))+b'\n')
        result=await self.transport.setup(projection)
        self._verify()
        return result

    async def prepare(self):
        allocation=await self.allocate()
        return dict(allocation=allocation,readiness=await self.setup())

    async def execute(self, seconds):
        if self.transport is None or self.outcome is not None: raise ContractError('Stage is not ready for one execution')
        self._verify()
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=self.stage.data['active_seconds']:
            raise ContractError('Activity bound differs from original stage deadline')
        start=time.monotonic()
        argv=list(self.request.invocation.argv)
        if '--seconds' in argv:
            at=argv.index('--seconds')+1
            argv[at]=str(min(float(argv[at]),max(.001,seconds-2)))
        result=await self.transport.execute(argv,seconds)
        evidence=dict(native=result,capture_failures={},data_sha256=self.request.data.sha256,
                      runtime_manifest_sha256=self.runtime.manifest.sha256)
        clean=result.get('cleanup_confirmed') is True
        if not clean or type(result.get('exit_code')) is not int:
            status='unknown'
        elif result.get('error'):
            status='infrastructure_error'
        elif result['exit_code']!=0:
            status='candidate_failed' if self.stage.stage_id=='execution' else 'infrastructure_error'
            if status=='candidate_failed': evidence['capture_failures'][self.request.case_id]='Submission execution failed'
        else:
            status='completed'
            if self.stage.stage_id=='execution':
                remaining=seconds-(time.monotonic()-start)
                if remaining<=0: raise TimeoutError('Original execution deadline exhausted before capture check')
                checked=await asyncio.wait_for(self.transport.validate_capture(
                    self.request.invocation.expected_outputs,self.capture_bytes,remaining),remaining)
                evidence['capture_validation']=checked
                if checked.get('valid') is False:
                    if not isinstance(checked.get('error'),str) or not checked['error']:
                        raise ContractError('Capture validator rejection lacks a valid reason')
                    status='candidate_failed'
                    evidence['capture_failures'][self.request.case_id]=checked['error']
                elif checked.get('valid') is not True:
                    raise ContractError('Capture validator returned an unknown result')
        self.outcome=StageExecution(status,clean,evidence)
        return self.outcome

    async def collect(self,destination):
        if self.outcome is None or self.outcome.status not in ('completed','candidate_failed'):
            raise ContractError('Cannot collect uncertain or infrastructure-failed output')
        if self.outcome.status=='candidate_failed':
            Path(destination).mkdir(parents=True,exist_ok=False)
            return  # Explicit empty failure handoff; no synthetic NPZ or report.
        await self.transport.collect(Path(destination),self.request.data.output_root,
                                     self.transfer_bytes)
        from .lifecycle import inventory
        inventory(Path(destination),max_bytes=self.capture_bytes,max_entries=None,
                  protection=self.request.controls.transfer)
        self._verify()

    async def close(self):
        if self.transport is None: return dict(cleanup_confirmed=True,allocated=False)
        clean=await self.transport.close()
        return dict(cleanup_confirmed=clean is True,backend='native-artifact-v1',
                    task_id=self.request.binding.task_id,stage_id=self.stage.stage_id,case_id=self.request.case_id)


def _owned_workload_identity(workload, *, namespace, pod_name, pod_uid):
    """Authenticate a positive standalone-Pod Workload observation, never absence."""
    if not isinstance(workload,dict):raise ContractError('Invalid owned Workload response')
    metadata=workload.get('metadata',{})
    name=metadata.get('name');uid=metadata.get('uid')
    if (not isinstance(name,str) or not isinstance(uid,str) or not uid
            or metadata.get('namespace')!=namespace
            or metadata.get('labels',{}).get('kueue.x-k8s.io/job-uid')!=pod_uid
            or not any(isinstance(owner,dict) and owner.get('kind')=='Pod'
                and owner.get('name')==pod_name and owner.get('uid')==pod_uid
                for owner in metadata.get('ownerReferences',[]))):
        raise ContractError('Workload does not belong to the exact Pod UID')
    relative_path(name)
    if '/' in name:raise ContractError('Invalid Workload name')
    return name,uid


def _guarded_sandbox(base, check, *, scheduling=None, creation_budget=None):
    """Recheck after async dryRun, immediately before the actual create request."""
    from .scheduling import SchedulingScope, PodCreationBudget
    scope=SchedulingScope.create() if scheduling is None else scheduling
    if not isinstance(scope,SchedulingScope):raise ContractError('Explicit scheduling scope required')
    SchedulingScope.from_dict(scope.data)
    if scheduling is not None and (not isinstance(creation_budget,PodCreationBudget) or creation_budget.scope!=scope):
        raise ContractError('Versioned scheduling requires its shared creation ledger')
    class GuardedSandbox(base):
        def __init__(self,*args,**kwargs):
            expected=scope.data
            if kwargs.get('queue_start') not in (None,expected['queue_order'][0]) or kwargs.get('max_queue_attempts') not in (None,expected['max_attempts']):
                raise ContractError('Sandbox scheduling arguments differ from bound scope')
            if base.__init__ is not object.__init__:
                kwargs.update(queue_start=expected['queue_order'][0],max_queue_attempts=expected['max_attempts'])
            super().__init__(*args,**kwargs)
            self._harbor_creation_budget=creation_budget
            self._harbor_workload=None
            self._harbor_workload_absent_before=False
            self._harbor_close_deadline=None
            self._harbor_close_confirmed=False

        async def _create(self, spec):
            try:
                if await check() is False:raise ContractError('Harbor launch denied')
                from caesrbench.runtime.scheduling import scheduling_errors
                queue=spec.get('metadata',{}).get('labels',{}).get('kueue.x-k8s.io/queue-name')
                meta=spec.get('metadata',{})
                if meta.get('name')!=self.name or meta.get('namespace')!=self.api.namespace or meta.get('labels',{}).get('caesrbench-owner')!=self.owner:
                    raise ContractError('Actual POST differs from owned Pod identity')
                if scheduling_errors(spec) or queue not in scope.data['attempt_order']:
                    raise ContractError('Actual Pod queue/priority differs from bound scope')
                timing=getattr(self,'_allocation_timing',None)
                if timing is not None:timing.check()
                if self._harbor_creation_budget is None:
                    self._harbor_creation_budget=PodCreationBudget(scope,ledger_path=self.directory/'harbor-pod-creations.json')
                self._harbor_creation_budget.claim(unit=self.owner,pod=self.name,namespace=self.api.namespace,queue=queue)
            except BaseException:
                # This override has not called the actual POST. Definitive
                # noncreation is distinct from an ambiguous transport failure.
                self._creation_rejected=True
                self._record('harbor-allocation-denied.json',dict(api_create_started=False))
                self._record('creation-error.json',dict(definitive_rejection=True,
                    api_create_started=False,reason='harbor_allocation_guard_denied'))
                raise
            return await super()._create(spec)

        def _capture_ownership(self, pod):
            super()._capture_ownership(pod)
            # Preserve the authoritative Workload annotation even when a Pod
            # never schedules and allocated.json is consequently absent.
            self._record('harbor-owned-pod.json',pod)

        async def _observe_workload(self):
            if getattr(self,'uid',None) and not getattr(self,'closed',False):
                try:
                    pod=await self._api(self.api.pods+'/'+self.name)
                    if pod.get('api_error') != 404:
                        self._capture_ownership(pod)
                    # Capture before native.close deletes the Pod: Kueue may
                    # garbage-collect a pending Workload before recovery runs.
                    from urllib.parse import quote
                    selector=quote('kueue.x-k8s.io/job-uid='+self.uid,safe='')
                    route='/apis/kueue.x-k8s.io/v1beta1/namespaces/'+self.api.namespace+'/workloads'
                    matches=await self._api(route+'?labelSelector='+selector)
                    if matches.get('api_error') is not None or not isinstance(matches.get('items'),list):
                        raise ContractError('Workload observation API failed')
                    items=matches['items']
                    if not items:
                        self._harbor_workload_absent_before=True
                        self._record('harbor-workload-before-delete.json',dict(pod_uid=self.uid,
                            exact_uid_selector_empty=True,cleanup_confirmed=False))
                        self._record('harbor-close-observation-error.json',dict(error_type='ContractError',
                            reason='initial_absence_is_not_cleanup_proof'))
                        return
                    if len(items)!=1:raise ContractError('Unknown pre-deletion Workload identity')
                    _owned_workload_identity(items[0],namespace=self.api.namespace,
                        pod_name=self.name,pod_uid=self.uid)
                    self._record('harbor-owned-workload.json',items[0])
                    self._harbor_workload=items[0]
                except Exception as exc:
                    # Observation failure must not suppress native UID-guarded
                    # deletion. Independent recovery retains any identity gap.
                    try:
                        self._record('harbor-close-observation-error.json',
                                     dict(error_type=type(exc).__name__))
                    except Exception:pass
        async def _before_pod_delete(self):
            # Native deletion has now awaited an in-flight POST and reconciled
            # its exact UID. Observing earlier can skip a not-yet-known Pod and
            # lose its Workload identity when native deletion completes.
            await super()._before_pod_delete()
            await self._observe_workload()

        async def _delete_current_pod(self):
            # Preserve legacy/custom base behavior; current native bases invoke
            # the post-reconciliation hook within the existing cleanup deadline.
            if not hasattr(super(),'_before_pod_delete'):await self._observe_workload()
            return await super()._delete_current_pod()

        async def _confirm_replacement_cleanup(self):
            await super()._confirm_replacement_cleanup()
            if self.uid is None and (not self._creation_attempted or self._creation_rejected):return True
            workload=self._harbor_workload
            if workload is None:
                if not self._harbor_workload_absent_before:
                    raise ContractError('Prior owned Workload identity is unknown')
                pod=await self._api(self.api.pods+'/'+self.name)
                if pod.get('api_error')!=404:raise ContractError('Prior exact Pod deletion is unconfirmed')
                from urllib.parse import quote
                route='/apis/kueue.x-k8s.io/v1beta1/namespaces/'+self.api.namespace+'/workloads'
                selector=quote('kueue.x-k8s.io/job-uid='+self.uid,safe='')
                for index in range(2):
                    after=await self._api(route+'?labelSelector='+selector)
                    if after.get('api_error') is not None or after.get('items')!=[]:
                        raise ContractError('Post-deletion Workload absence is unconfirmed')
                    if index==0:await asyncio.sleep(.01)
                self._record('harbor-replacement-cleanup.json',dict(pod_uid=self.uid,
                    pod_observed_404=True,post_deletion_empty_uid_selector_checks=2,
                    initial_missing_workload_alone_used=False,cleanup_confirmed=True))
                return True
            name,uid=_owned_workload_identity(workload,namespace=self.api.namespace,pod_name=self.name,pod_uid=self.uid)
            route='/apis/kueue.x-k8s.io/v1beta1/namespaces/'+self.api.namespace+'/workloads/'+name
            current=await self._api(route)
            if current.get('api_error')!=404:
                # Do not silently delete a replacement with a reused name, or
                # infer disappearance from an empty selector result.
                if _owned_workload_identity(current,namespace=self.api.namespace,pod_name=self.name,pod_uid=self.uid)!=(name,uid):
                    raise ContractError('Owned Workload identity changed')
                response=await self._api(route,'DELETE',dict(apiVersion='v1',kind='DeleteOptions',preconditions={'uid':uid}))
                if response.get('api_error') not in (None,404):raise ContractError('Owned Workload deletion failed')
                for _ in range(30):
                    current=await self._api(route)
                    if current.get('api_error')==404:break
                    if _owned_workload_identity(current,namespace=self.api.namespace,pod_name=self.name,pod_uid=self.uid)!=(name,uid):
                        raise ContractError('Owned Workload changed during deletion')
                    await asyncio.sleep(.1)
                else:raise ContractError('Owned Workload deletion unconfirmed')
            self._record('harbor-replacement-cleanup.json',dict(pod_uid=self.uid,workload_uid=uid,
                workload_name=name,cleanup_confirmed=True))
            return True

        async def close(self):
            # The base receipt proves Pod deletion only. Normal stage release
            # must also confirm its exact Workload before the next allocation.
            # Legacy unsplit preparation already budgets 60s in the Pod spec;
            # split native preparation supplies its original cleanup allowance.
            if self._harbor_close_confirmed:return True
            loop=asyncio.get_running_loop()
            if self._harbor_close_deadline is None:
                seconds=getattr(self,'_cleanup_seconds',60)
                if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0:
                    raise ContractError('Invalid Harbor cleanup allowance')
                self._harbor_close_deadline=loop.time()+seconds
            deadline=self._harbor_close_deadline
            try:
                if loop.time()>=deadline:raise TimeoutError('Harbor cleanup deadline expired')
                async with asyncio.timeout_at(deadline):
                    if not hasattr(super(),'_delete_current_pod'):await self._observe_workload()
                    result=await super().close()
                    if result is not True:raise ContractError('Prior Pod cleanup unconfirmed')
                    await self._confirm_replacement_cleanup()
                    # Immediate/fake API responses need not yield to the timer.
                    if loop.time()>=deadline:raise TimeoutError('Harbor cleanup deadline expired')
                    self._record('harbor-close-result.json',dict(
                        cleanup_confirmed=True,pod_uid=self.uid,
                        workload_uid=(self._harbor_workload or {}).get('metadata',{}).get('uid'),
                        cleanup_deadline_monotonic=deadline,deadline_renewed=False))
                    self._harbor_close_confirmed=True
                    return True
            except BaseException as exc:
                # A closed base Pod must never turn a failed Workload check into
                # success on a later close. Keep the same absolute deadline.
                try:
                    self._record('harbor-close-result.json',dict(
                        cleanup_confirmed=False,pod_uid=getattr(self,'uid',None),
                        cleanup_deadline_monotonic=deadline,deadline_renewed=False,
                        error_type=type(exc).__name__))
                except Exception:pass
                raise

        def _reset_allocation(self):
            super()._reset_allocation()
            self._harbor_workload=None
            self._harbor_workload_absent_before=False
    return GuardedSandbox


class NativeTransport:
    """Actual existing Kubernetes/C2 operations; constructor performs no API IO."""
    def __init__(self,request,runtime,profile):
        self.request,self.runtime,self.profile=request,runtime,profile
        self.sandbox=None
        self.capture_root=None
        self._allocation_check=None

    def set_allocation_check(self,check):
        if self._allocation_check is not None or not callable(check):
            raise ContractError('Native allocation check may be bound once')
        self._allocation_check=check

    @property
    def setup_deadline(self): return getattr(self.sandbox,'setup_deadline',None)

    async def allocate(self):
        r=self.request
        if self._allocation_check is None: raise ContractError('Native transport needs shared launch guard')
        await self._allocation_check()
        if self.runtime.kind==C2_KIND:
            if self.profile.runtime_storage_mib!=24576 or self.profile.memory_mib%1024 or self.profile.workspace_mib%1024:
                raise ContractError('C2 runtime requires the supported exact GiB resource envelope')
            from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
            resources=dict(cpu=self.profile.cpu_cores,ram_gib=self.profile.memory_mib//1024,gpu=self.profile.gpu_count,
                storage_gib=self.profile.workspace_mib//1024,seconds=self.profile.command_wall_seconds,flexible_resources=True)
            self.sandbox=_guarded_sandbox(C2ClusterSandbox,self._allocation_check)(r.directory/'backend',role='simulation' if r.invocation.stage_id=='execution' else 'scoring',
                resources=resources,phase_seconds=self.profile.command_wall_seconds,queue_seconds=r.controls.queue_seconds)
            self.sandbox.dependency_cache_root=r.directory/'cache'
            self.sandbox.controller_cache_root=r.directory/'cache'
        else:
            from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
            from caesrbench.runtime.coding_controller import fixture_wheel
            self.sandbox=_guarded_sandbox(KubernetesSandbox,self._allocation_check)(r.directory/'backend',phase_seconds=self.profile.command_wall_seconds,
                wheel=fixture_wheel(),profile=self.profile,queue_seconds=r.controls.queue_seconds)
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
            cleanup_seconds=r.controls.cleanup_seconds,transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))

    async def setup(self,projection):
        r,s=self.request,self.sandbox
        if self.runtime.kind==C2_KIND:
            from .artifact_stream import transfer_tree
            public=projection/'public'
            if not public.is_dir(): public=projection/'stage/package/public'
            if not public.is_dir(): raise ContractError('C2 runtime requires explicitly selected bound public files')
            report=await s.prepare_cluster(self.runtime.root,public,setup_seconds=r.controls.setup_seconds,training_pool=True)
            marker=dict(schema='harbor-workspace-stage-v1',state='pending',trees={})
            await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,json.dumps(marker)])
            transfers={}
            end=min(time.monotonic()+r.controls.transfer_seconds,s.setup_deadline)
            for name in ('stage','package'):
                if (projection/name).exists():
                    remaining=end-time.monotonic()
                    if remaining<=0:raise TimeoutError('Workspace input transfer deadline exhausted')
                    transfers[name]=await transfer_tree(s,projection/name,
                        '/workspace/session/work/harbor-stage-inputs/'+name,upload=True,
                        max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining)
                    marker['trees'][name]=transfers[name]['inventory_sha256']
            marker['state']='ready'
            await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,json.dumps(marker)],
                                 timeout=max(.001,end-time.monotonic()))
            report['harbor_workspace_projection']=dict(transfers=transfers,guest_mounts=marker,
                readonly_work_alias=True,remote_archives=False,full_capacity_qualified=False)
            if r.invocation.stage_id=='execution':
                from caesrbench.tasks.c2_visual.session import SUBMISSION_ALIAS
                await s.trusted_exec(['/usr/bin/python3','-c',SUBMISSION_ALIAS])
            return report
        manifest=self.runtime.verify(full=False)
        if manifest.get('profile_sha256')!=r.profile.sha256:
            raise ContractError('D2.1 provisioning was generated for another resource profile')
        report=dict(runtime=await s.prepare())
        offline=self.runtime.kind==D2_OFFLINE_KIND
        if offline:
            from .artifact_stream import transfer_tree
            remote='/workspace/session/work/harbor-offline-runtime'
            end=min(time.monotonic()+r.controls.transfer_seconds,s.setup_deadline)
            report['offline_transfer']=await transfer_tree(s,self.runtime.root,remote,upload=True,
                max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,
                seconds=max(.001,end-time.monotonic()))
            from .d2_native_install import VERIFY_AND_INSTALL
            installer=['/usr/bin/python3','-c',VERIFY_AND_INSTALL]
            arguments=[remote,self.runtime.manifest.sha256,'/workspace/session',s.rootfs_path]
            report['renderer']=json.loads(await s.trusted_exec(installer+['renderer']+arguments,
                timeout=max(.001,min(240,s.setup_deadline-time.monotonic()))))
            if report['renderer'].get('version')!='4.5.3':raise ContractError('Offline renderer version mismatch')
        else:
            report['renderer']=await s.provision_renderer()
        if r.invocation.stage_id=='development':
            report['development']=await s.provision_development(source_policy='d2')
        stage=projection/'stage'; stage.mkdir(exist_ok=True)
        runtime=stage/'runtime'; runtime.mkdir(exist_ok=True)
        for name,sha in manifest['files'].items():
            if offline and name not in manifest['provisioning_files']:continue
            target=runtime/name
            if target.exists(): raise ContractError('Provisioner collides with bound judge payload')
            target.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(self.runtime.root/name,target)
            if _sha(target)!=sha: raise ContractError('Provisioner changed during projection')
        slots={'submission','capture','private','runtime','models','query','reference'}
        if any(not path.is_dir() or path.name not in slots for path in stage.iterdir()):
            raise ContractError('D2.1 guest stage layout is unsupported by native immutable slots')
        for path in sorted(stage.iterdir()): await s.stage_directory(path,slot=path.name,compressed=True)
        await s.provision_public_directory(projection/'public',task_id=r.binding.task_id)
        if offline:
            report['scientific_packages']=json.loads(await s.trusted_exec(installer+['scientific']+arguments,
                timeout=max(.001,min(240,s.setup_deadline-time.monotonic()))))
            await s.trusted_exec(['/usr/bin/python3','-c',
                'import shutil;shutil.rmtree("/workspace/session/work/harbor-offline-runtime")'],
                timeout=max(.001,min(30,s.setup_deadline-time.monotonic())))
        else:
            report['scientific_packages']=json.loads(await s._exec(
                ['/usr/bin/python3',s.rootfs_path+'/stage/runtime/scientific_runtime.py'],timeout=240))
        from caesrbench.runtime.d1_1_stages import RESOURCE_AUDIT,verify_resources
        report['resources']=json.loads(await s._exec(['/usr/bin/python3','-c',RESOURCE_AUDIT],timeout=15))
        report['cpu_enforcement']=verify_resources(report['resources'],self.profile)
        warmup=await s.execute_setup(['python3','/stage/runtime/warmup.py'],min(1200,r.controls.setup_seconds))
        if warmup.get('exit_code')!=0 or warmup.get('cleanup_confirmed') is not True:
            raise ContractError('Original D2.1 generic warmup failed')
        records=[line.split('=',1)[1] for line in warmup.get('stdout','').splitlines() if line.startswith('CAESRBENCH_GPU_RESULT=')]
        if len(records)!=1 or json.loads(records[0]).get('blender') not in ('4.5.3','4.5.3 LTS'):
            raise ContractError('D2.1 warmup lacks exact Blender 4.5.3 GPU evidence')
        report['warmup']=warmup
        report['qualification_passed']=False
        return report

    async def execute(self,argv,seconds): return await self.sandbox.execute(argv,seconds)

    async def validate_capture(self,names,max_bytes,seconds):
        from .artifact_stream import program
        for name in names: relative_path(name)
        if not self.sandbox.clean or self.sandbox._lock.locked():
            raise ContractError('Capture move requires confirmed writer quiescence')
        self.capture_root='/workspace/session/work/harbor-artifact-capture'
        raw=await self.sandbox.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work/capture',self.capture_root,
            json.dumps(list(names)),str(max_bytes)],timeout=min(30,seconds))
        return json.loads(raw)

    async def collect(self,destination,output_root,max_bytes):
        if self.runtime.kind==C2_KIND:
            from .artifact_stream import transfer_tree
            remote=self.capture_root if self.request.invocation.stage_id=='execution' else '/workspace/session'+output_root
            if remote is None: raise ContractError('Missing authenticated capture snapshot')
            if not self.sandbox.clean or self.sandbox._lock.locked():
                raise ContractError('Collection requires confirmed writer quiescence')
            return await transfer_tree(self.sandbox,remote,destination,upload=False,max_bytes=max_bytes,
                protection=self.request.controls.transfer,seconds=self.request.controls.transfer_seconds)
        if output_root!='/work/results': raise ContractError('Unsupported D2.1 output root')
        return await self.sandbox.collect_directory(destination,source='results',freeze=True,compressed=True)

    async def close(self):
        return True if self.sandbox is None else await self.sandbox.close()
