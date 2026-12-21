"""Native D1/D3 stages with original adapters, clocks and terminal decisions.

No development, model route, host task execution or qualification promotion.
Unknown scientific limits remain unknown; wire/snapshot failures are operational.
"""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import shutil
import time

from .artifact_backend import (ArtifactBackend, NativeTransport, RuntimeBundle, _plain, _sha,
                               controller_code_identity, _guarded_sandbox)
from .artifact_data import ResolvedData, guest_path
from .c1_native_runtime import KIND, TASKS, stage_profile
from .pipeline import StageExecution
from .schema import ContractError, canonical_bytes, digest
from .scheduling import SchedulingScope, PodCreationBudget


def project_data(data,destination):
    if not isinstance(data,ResolvedData):raise ContractError('Resolved C1 stage data required')
    data.verify();root=_plain(destination);root.mkdir(parents=True,exist_ok=False);files={}
    def copy_path(guest,raw=None,source=None,sha=None):
        parts=PurePosixPath(guest_path(guest)).parts
        if len(parts)<3 or parts[1] not in ('public','stage','inputs'):
            raise ContractError('Unsupported native C1 input namespace')
        target=root/guest.lstrip('/')
        if target.exists() or guest in files:raise ContractError('C1 projection collision')
        target.parent.mkdir(parents=True,exist_ok=True)
        if source is None:target.write_bytes(raw)
        else:shutil.copyfile(source,target)
        target.chmod(0o444 | (source.stat().st_mode & 0o111 if source is not None else 0))
        actual=_sha(target)
        if sha is not None and actual!=sha:raise ContractError('C1 projection changed during copy')
        files[guest]=actual
    for item in data.inputs.values():
        _plain(item.root);target=guest_path(item.guest_path)
        if not item.files:(root/target.lstrip('/')).parent.mkdir(parents=True,exist_ok=True)
        for name,identity in item.files.items():
            if name!=identity.path:raise ContractError('C1 identity key mismatch')
            if item.path and name==item.path:guest=target
            else:
                prefix=item.path+'/' if item.path else ''
                if not name.startswith(prefix):raise ContractError('C1 input escapes prefix')
                guest=target+'/'+name[len(prefix):]
            identity.verify(item.root);copy_path(guest,source=item.root/name,sha=identity.sha256)
    for guest,raw in data.configs.items():
        if PurePosixPath(guest).parts[1]!='stage':raise ContractError('C1 config requires private stage namespace')
        copy_path(guest,raw=raw)
    data.verify();return root,files


class C1BackendFactory:
    def __init__(self,runtime,*,binding,profile,invocations,case_ids,launch_check,scheduling,
                 creation_ledger,transport_factory=None,continuation=None):
        if not isinstance(runtime,RuntimeBundle) or runtime.kind!=KIND or not callable(launch_check):
            raise ContractError('Native C1 runtime and independent launch gate required')
        manifest=runtime.verify(full=False)
        if binding.task_id not in TASKS or manifest['task_id']!=binding.task_id or manifest['profile_sha256']!=profile.sha256:
            raise ContractError('Native C1 runtime/profile identity mismatch')
        post_units=len(invocations)*len(case_ids)
        if continuation is not None:
            from .artifact_development_backend import ArtifactDevelopmentContinuation
            if type(continuation) is not ArtifactDevelopmentContinuation:
                raise ContractError('Exact authenticated development continuation required')
            continuation.verify_for(binding=binding,profile=profile,case_ids=case_ids,runtime=runtime,
                scheduling=scheduling,creation_ledger=creation_ledger,post_units=post_units)
        if (not isinstance(scheduling,SchedulingScope) or scheduling.data['max_attempts']!=1
                or scheduling.data['units']!=post_units+(1 if continuation is not None else 0)):
            raise ContractError('C1 requires exact finite stage creation scope, one queue attempt per stage')
        if not case_ids or not set(case_ids)<=set(binding.case_ids) or len(set(case_ids))!=len(case_ids):
            raise ContractError('Exact selected C1 case identities required')
        if len({i.stage_id for i in invocations})!=len(invocations):raise ContractError('Unique C1 stage plan required')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.invocations={i.stage_id:i for i in invocations};self.case_ids=tuple(case_ids)
        self.launch_check,self.scheduling=launch_check,scheduling
        self.creation_ledger=_plain(creation_ledger);self.creation_budget=None
        self.continuation=continuation
        self.transport_factory=transport_factory
        self.controller_sha=digest(controller_code_identity()) if transport_factory is None else None
        from .artifact_groups import invocation_data
        plan=[dict(stage_id=i.stage_id,case_id=i.case_key,**invocation_data(i)) for i in invocations]
        self.backend_id='native-c1-v1:'+digest(dict(runtime=runtime.identity,binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,case_ids=list(case_ids),invocations=plan,scheduling=scheduling.data,
            creation_ledger=str(self.creation_ledger),controller_code_sha256=self.controller_sha,
            recording_transport=transport_factory is not None))
        if continuation is not None:
            self.backend_id='native-c1-development-continuation-v1:'+digest(dict(
                original_backend_id=self.backend_id,continuation=continuation.identity()))

    def verify_controller(self):
        if self.continuation is not None:
            self.continuation.verify_for(binding=self.binding,profile=self.profile,case_ids=self.case_ids,
                runtime=self.runtime,scheduling=self.scheduling,creation_ledger=self.creation_ledger,
                post_units=len(self.invocations)*len(self.case_ids))
        if self.controller_sha is not None and digest(controller_code_identity())!=self.controller_sha:
            raise ContractError('Native C1 installed controller changed')

    def budget(self):
        if self.continuation is not None:return self.continuation.budget()
        if self.creation_budget is None:
            self.creation_ledger.parent.mkdir(parents=True,exist_ok=True)
            self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger)
        return self.creation_budget

    def __call__(self,request):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256
                or request.case_id not in self.case_ids or self.invocations.get(request.invocation.stage_id)!=request.invocation):
            raise ContractError('Native C1 request differs from exact admitted invocation')
        return C1Backend(request,self)


class C1Backend(ArtifactBackend):
    def __init__(self,request,factory):
        self.factory=factory;self.request=request;self.runtime=factory.runtime;self.launch_check=factory.launch_check
        self.transport_factory=factory.transport_factory;self.transport=None;self.outcome=None;self._allocation_check=None
        self.controller_check=factory.verify_controller;self.directory=_plain(request.directory)
        self.stage=next(s for s in request.profile.stages if s.stage_id==request.invocation.stage_id)
        self.profile=stage_profile(self.stage)
        if (request.data is None or request.invocation.data_plan is None or request.data.output_root!='/work/results'
                or dict(request.resource_request)!=self.stage.resource_request()):
            raise ContractError('Exact resolved C1 data and resources required')
        limits=request.profile.data['limits'];self.capture_bytes=limits.get('capture_bytes')
        if request.binding.task_id.startswith('D3.'):
            if self.capture_bytes is not None:raise ContractError('Original D3 capture cap must stay unknown')
            snapshot=limits['snapshot_bytes']
        else:snapshot=self.capture_bytes
        if type(snapshot) is not int or snapshot<=0:raise ContractError('Original operational snapshot ceiling required')
        self.transfer_bytes=min(snapshot,request.controls.transfer.max_bytes)
        manifest=self.runtime.verify(full=False)
        installer_bytes=sum((self.runtime.root/name).stat().st_size for name in manifest['files'])+(self.runtime.root/self.runtime.manifest.path).stat().st_size
        input_bytes=sum((item.root/name).stat().st_size for item in request.data.inputs.values() for name in item.files)
        input_bytes+=sum(len(raw) for raw in request.data.configs.values())
        if installer_bytes>request.controls.transfer.max_bytes or installer_bytes+input_bytes>self.profile.workspace_mib*1024**2:
            raise ContractError('C1 offline installer and immutable projections exceed admitted capacity')
        self._verify()

    def _verify(self):
        super()._verify()
        from .artifact_data import resolve_data
        r=self.request
        expected=resolve_data(r.invocation.data_plan,binding=r.binding,profile=r.profile,
            invocation=r.invocation,package_root=r.package_root,accepted=r.accepted,case_id=r.case_id,
            predecessors=r.predecessors)
        if expected.sha256!=r.data.sha256:
            raise ContractError('Native C1 resolved projection differs from admitted data plan')

    async def allocate(self):
        if self.transport is not None:raise ContractError('C1 stage already allocated')
        self._verify();await asyncio.to_thread(self.runtime.verify);await self._authorize()
        self.directory.mkdir(parents=True,exist_ok=False)
        if self.transport_factory is None:
            self.transport=C1NativeTransport(self.request,self.runtime,self.profile,
                scheduling=self.factory.scheduling,creation_budget=self.factory.budget())
        else:self.transport=self.transport_factory(self.request,self.runtime,self.profile)
        if hasattr(self.transport,'set_allocation_check'):self.transport.set_allocation_check(self._authorize)
        return await self.transport.allocate()

    async def setup(self):
        if self.transport is None:raise ContractError('C1 setup before allocation')
        self._verify();projection,files=await asyncio.to_thread(project_data,self.request.data,self.directory/'projection')
        (self.directory/'projection.json').write_bytes(canonical_bytes(dict(resolved_sha256=self.request.data.sha256,
            files=files,runtime=self.runtime.identity))+b'\n')
        result=await self.transport.setup(projection);self._verify();return result

    async def execute(self,seconds):
        if self.transport is None or self.outcome is not None:raise ContractError('C1 stage is not ready for one execution')
        self._verify()
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=self.stage.data['active_seconds']:
            raise ContractError('C1 activity exceeds original stage deadline')
        result=await self.transport.execute(list(self.request.invocation.argv),seconds)
        clean=result.get('cleanup_confirmed') is True
        if not clean or type(result.get('exit_code')) is not int:status='unknown'
        elif result.get('error'):status='infrastructure_error'
        elif result['exit_code']!=0:
            candidate=self.stage.stage_id=='build' or self.stage.stage_id.startswith('capture_')
            status='candidate_failed' if candidate else 'infrastructure_error'
        else:status='completed'
        self.outcome=StageExecution(status,clean,dict(native=result,data_sha256=self.request.data.sha256,
            runtime_manifest_sha256=self.runtime.manifest.sha256,scientific_capture_bytes=self.capture_bytes,
            operational_transfer_bytes=self.transfer_bytes))
        return self.outcome

    async def collect(self,destination):
        if self.outcome is None or self.outcome.status not in ('completed','candidate_failed'):
            raise ContractError('C1 output writer or execution is uncertain')
        if self.outcome.status=='candidate_failed':
            Path(destination).mkdir(parents=True,exist_ok=False);return
        await self.transport.collect(Path(destination),self.request.data.output_root,self.transfer_bytes)
        from .lifecycle import inventory
        inventory(Path(destination),max_bytes=self.capture_bytes,max_entries=None,protection=self.request.controls.transfer)
        self._verify()


# Controller supplied state is never writable from the guest. Marker publication
# follows stream inventory verification, and precedes the first setup command.
INSTALL_WRAPPER = r'''
import hashlib,json,pathlib,shutil,sys
bundle,expected,root=sys.argv[1:];b=pathlib.Path(bundle);base=pathlib.Path('/workspace/session');root=pathlib.Path(root)
raw=(b/'runtime_manifest.json').read_bytes()
if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('C1 manifest drift')
m=json.loads(raw)
for name in ('c1_worker.py','session_worker.py','sitecustomize.py'):
 if hashlib.sha256((b/name).read_bytes()).hexdigest()!=m['files'][name]:raise ValueError('C1 worker drift')
if any((base/n).exists() for n in ('agent-started','setup-started','harbor-c1-inputs.json')):raise ValueError('C1 already released')
worker=pathlib.Path('/workspace/worker.py')
if hashlib.sha256(worker.read_bytes()).hexdigest()!=m['files']['session_worker.py']:raise ValueError('Outer worker differs from frozen original')
shutil.copyfile(b/'session_worker.py',base/'c1-session-worker.py')
shim=root/'usr/lib/python3.10/sitecustomize.py'
if (shim.is_symlink() or not shim.is_file() or hashlib.sha256(shim.read_bytes()).hexdigest()!=m['sitecustomize_preimage_sha256']):raise ValueError('Isolated Python shim preimage differs from pinned Ubuntu source')
shim.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(b/'sitecustomize.py',shim)
temporary=worker.with_suffix('.c1-new');shutil.copyfile(b/'c1_worker.py',temporary);temporary.replace(worker)
(base/'harbor-c1-inputs.json').write_text(json.dumps(dict(schema='harbor-c1-workspace-inputs-v1',state='pending',trees={})))
print(json.dumps(dict(original_worker_sha256=m['files']['session_worker.py'],wrapper_sha256=m['files']['c1_worker.py'],isolated_python_shim_sha256=m['files']['sitecustomize.py'])))
'''
PUBLISH = r'''
import json,pathlib,sys
base=pathlib.Path('/workspace/session');root=pathlib.Path(sys.argv[1]);value=json.loads(sys.argv[2]);marker=base/'harbor-c1-inputs.json'
if json.loads(marker.read_text())['state']!='pending':raise ValueError('C1 projection already released')
if value['schema']!='harbor-c1-workspace-inputs-v1' or value['state']!='ready' or not set(value['trees'])<={'public','stage','inputs'}:raise ValueError('Invalid C1 projection')
for name in value['trees']:
 source=base/'work/harbor-c1-inputs'/name
 if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):raise ValueError('Missing C1 inputs')
 target=root/name
 if target.is_symlink():raise ValueError('Linked C1 mount target')
 target.mkdir(exist_ok=True)
 if name!='public' and any(target.iterdir()):raise ValueError('C1 mount hides runtime files')
temporary=marker.with_suffix('.new');temporary.write_text(json.dumps(value));temporary.replace(marker)
(base/'public-provisioned.json').write_text(json.dumps(dict(kind='c1-exact-readonly-projection',trees=value['trees'])))
print(json.dumps(value))
'''
FREEZE = r'''
import json,os,pathlib,sys
source=pathlib.Path('/workspace/session/work/results');target=pathlib.Path('/workspace/session/work/harbor-c1-output')
if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):raise ValueError('Missing/linked C1 output')
if target.exists() or source.stat().st_dev!=target.parent.stat().st_dev:raise ValueError('C1 freeze identity')
os.rename(source,target)
print(json.dumps(dict(method='same_filesystem_directory_rename',duplicate_payload_bytes=0)))
'''


def resource_audit(gpu):
    from caesrbench.runtime.d1_1_stages import RESOURCE_AUDIT
    # Preserve exact original quota-or-cpuset/RAM observations for both roles.
    audit=RESOURCE_AUDIT.replace('print(json.dumps({','result={').replace(']}))',']}')
    if not gpu:
        left=audit.index("subprocess.run(['/usr/bin/nvidia-smi'")
        right=audit.index('.stdout.strip()',left)+len('.stdout.strip()')
        audit=audit[:left]+"''"+audit[right:]
    return audit+"""
def allocated_bytes(root):
 total=0
 for base,dirs,files in os.walk(root,followlinks=False):
  for name in dirs+files:
   p=pathlib.Path(base)/name
   total+=p.lstat().st_blocks*512
 return total
result['storage_observation']={'method':'lstat st_blocks traversal, not hard quota or peak',
 'runtime_allocated_bytes':allocated_bytes('/runtime'),
 'workspace_allocated_bytes':allocated_bytes('/workspace')}
print(json.dumps(result))
"""


class C1NativeTransport(NativeTransport):
    def __init__(self,request,runtime,profile,*,scheduling,creation_budget):
        super().__init__(request,runtime,profile)
        self.scheduling,self.creation_budget=scheduling,creation_budget

    async def allocate(self):
        if self._allocation_check is None:raise ContractError('C1 shared launch guard required')
        await self._allocation_check()
        from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
        from caesrbench.runtime.coding_controller import fixture_wheel
        r=self.request
        self.sandbox=_guarded_sandbox(KubernetesSandbox,self._allocation_check,
            scheduling=self.scheduling,creation_budget=self.creation_budget)(r.directory/'backend',
            phase_seconds=self.profile.command_wall_seconds,wheel=fixture_wheel(),profile=self.profile,
            queue_seconds=r.controls.queue_seconds)
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
            cleanup_seconds=r.controls.cleanup_seconds,transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))

    async def setup(self,projection):
        from .artifact_stream import transfer_tree
        from .d2_native_install import VERIFY_AND_INSTALL
        r,s=self.request,self.sandbox;m=self.runtime.verify(full=False)
        report=dict(runtime=await s.prepare())
        end=min(time.monotonic()+r.controls.transfer_seconds,s.setup_deadline)
        def remaining():
            left=end-time.monotonic()
            if left<=0:raise TimeoutError('Original C1 transfer/setup deadline exhausted')
            return left
        async def trusted(argv):
            left=s.setup_deadline-time.monotonic()
            if left<=0:raise TimeoutError('Original C1 setup deadline exhausted')
            return await s.trusted_exec(argv,timeout=left)
        remote='/workspace/session/work/harbor-offline-runtime'
        report['offline_transfer']=await transfer_tree(s,self.runtime.root,remote,upload=True,
            max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
        args=[remote,self.runtime.manifest.sha256,'/workspace/session',s.rootfs_path]
        report['renderer']=json.loads(await trusted(['/usr/bin/python3','-c',VERIFY_AND_INSTALL,'renderer',*args]))
        report['scientific']=json.loads(await trusted(['/usr/bin/python3','-c',VERIFY_AND_INSTALL,'scientific',*args]))
        report['worker']=json.loads(await trusted(['/usr/bin/python3','-c',INSTALL_WRAPPER,remote,self.runtime.manifest.sha256,s.rootfs_path]))
        warmup=projection/'stage/runtime';warmup.mkdir(parents=True,exist_ok=True)
        prefix='stages/'+r.invocation.stage_id+'/'
        for name,sha in m['files'].items():
            if not name.startswith(prefix):continue
            target=warmup/name[len(prefix):]
            if target.exists():raise ContractError('C1 generic warmup collides with bound task data')
            shutil.copyfile(self.runtime.root/name,target);target.chmod(0o444)
            if _sha(target)!=sha:raise ContractError('C1 warmup changed during copy')
        marker=dict(schema='harbor-c1-workspace-inputs-v1',state='ready',trees={});transfers={}
        # Transfer clock counts actual transfer operations plus intervening setup,
        # and never renews when switching from offline assets to task projections.
        for name in ('stage','inputs','public'):
            if not (projection/name).exists():continue
            transfers[name]=await transfer_tree(s,projection/name,'/workspace/session/work/harbor-c1-inputs/'+name,
                upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
            marker['trees'][name]=transfers[name]['inventory_sha256']
        report['projection']=dict(transfers=transfers,mounts=json.loads(await trusted(
            ['/usr/bin/python3','-c',PUBLISH,s.rootfs_path,json.dumps(marker)])),readonly_work_alias=True)
        s._public_provisioned=True
        await trusted(['/usr/bin/python3','-c','import shutil;shutil.rmtree("/workspace/session/work/harbor-offline-runtime")'])
        report['resources']=await self.audit_resources(timeout=max(.001,s.setup_deadline-time.monotonic()))
        seconds=min(1200,s.setup_deadline-time.monotonic())
        if seconds<=0:raise TimeoutError('C1 setup deadline exhausted before warmup')
        report['warmup']=await s.execute_setup(['python3','/stage/runtime/warmup.py'],seconds)
        w=report['warmup']
        if w.get('exit_code')!=0 or w.get('cleanup_confirmed') is not True:raise ContractError('C1 trusted generic warmup failed')
        prefix='CAESRBENCH_GPU_RESULT=' if self.profile.gpu_count else 'CAESRBENCH_CPU_RESULT='
        records=[json.loads(line[len(prefix):]) for line in w.get('stdout','').splitlines() if line.startswith(prefix)]
        if len(records)!=1 or (self.profile.gpu_count and records[0].get('blender') not in ('4.5.3','4.5.3 LTS')):
            raise ContractError('C1 generic warmup evidence missing')
        report.update(qualification_passed=False,outer_os_driver_sealed=False)
        return report

    async def audit_resources(self,*,timeout):
        from caesrbench.runtime.d1_1_stages import verify_resources
        report=json.loads(await self.sandbox.trusted_exec(['/usr/bin/python3','-c',resource_audit(self.profile.gpu_count)],timeout=timeout))
        # Retain measurements even when the exact resource check rejects setup.
        self.sandbox._record('c1-resources-'+str(time.monotonic_ns())+'.json',report)
        report['cpu_enforcement']=verify_resources(report,self.profile)
        storage=report['storage_observation']
        if (storage['runtime_allocated_bytes']>self.profile.runtime_storage_mib*1024**2
                or storage['workspace_allocated_bytes']>self.profile.workspace_mib*1024**2):
            raise ContractError('Observed C1 storage exceeds original profile capacity')
        return report

    async def execute(self,argv,seconds):
        began=time.monotonic()
        # KubernetesSandbox already reserves ten seconds for stopped-result
        # transport/cleanup. Share that original envelope with the final audit;
        # never pass the grace to command execution or renew it after return.
        cleanup=self.request.controls.cleanup_seconds
        command_seconds=min(seconds,self.profile.command_wall_seconds,self.sandbox.phase_seconds)
        end=began+command_seconds+min(10,cleanup)
        result=await self.sandbox.execute(argv,seconds)
        if result.get('cleanup_confirmed') is True:
            now=time.monotonic();audit_end=min(end,now+cleanup);remaining=audit_end-now
            if remaining<=0:raise TimeoutError('C1 active deadline exhausted before final resources')
            async with asyncio.timeout(remaining):
                result['final_resources']=await self.audit_resources(timeout=remaining)
            if time.monotonic()>=audit_end:raise TimeoutError('C1 final resources returned after audit deadline')
        return result

    async def collect(self,destination,output_root,max_bytes):
        from .artifact_stream import transfer_tree
        s=self.sandbox
        if output_root!='/work/results' or not s.clean or s._lock.locked():
            raise ContractError('C1 collection requires exact output and confirmed writer quiescence')
        await s.trusted_exec(['/usr/bin/python3','-c',FREEZE],timeout=min(30,self.request.controls.transfer_seconds))
        # Inventory/stream size exceptions propagate as infrastructure failures.
        # In particular the D3 snapshot ceiling is never candidate invalidity.
        return await transfer_tree(s,'/workspace/session/work/harbor-c1-output',destination,upload=False,
            max_bytes=max_bytes,protection=self.request.controls.transfer,seconds=self.request.controls.transfer_seconds)
