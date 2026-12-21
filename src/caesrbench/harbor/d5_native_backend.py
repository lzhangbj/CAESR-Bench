"""Strict D5.1/D5.3 ordinary native stages on the original artifact pipeline."""
import asyncio
import json
from pathlib import Path
import time

from .artifact_backend import _plain,controller_code_identity
from .d5_native_plan import factor
from .c2_ordinary_backend import OrdinaryFactory,OrdinaryBackend,OrdinaryTransport
from .d5_native_runtime import D5Runtime,TASKS,selected_profile,verify_binding_runtime,D53_VERSION,D53_DEVICE_POLICY
from .schema import ContractError,digest
from .scheduling import SchedulingScope


def controller_capacity(binding,profile,root,controls,report_bytes):
    """Conservative bounded-transfer envelope; original capture limit is unknown.

    The generic chain prunes captures only after decoding each judge. Until
    then every occupied slot can retain an execution capture and a second copy
    in the judge projection, alongside both static projections and submission.
    This is a sampled operational protection, not maximum legal output capacity.
    """
    slots=profile.data['topology']['case_chain_slots'];root=_plain(root)
    static=0
    for f in (*binding.public_files,*binding.private_files):
        info=(root/f.path).stat();static+=max(info.st_blocks*512,((info.st_size+4095)//4096)*4096)+4096
    components=dict(concurrent_capture_and_judge_projection=slots*2*controls.transfer.max_bytes,
        concurrent_accepted_allowance=slots*5*1024**3,concurrent_static_projections=slots*2*static,
        twelve_reports=len(binding.case_ids)*report_bytes,runtime_upload_cache_allowance=24*1024**3,
        controller_logs_metadata_allowance=16*1024**3)
    required=sum(components.values())
    if required>controls.controller_storage_bytes:
        raise ContractError('D5 concurrent retained/projection envelope exceeds controller protection')
    return dict(components=components,required_bytes=required,controller_protection_bytes=controls.controller_storage_bytes,
        scientific_capture_bytes=None,operational_transfer_bytes=controls.transfer.max_bytes,
        operational_limit_failure='infrastructure_error',sampled_enforcement=True,hard_directory_quota=False,
        maximum_legal_output_capacity_proven=False,prune_only_after_decoded_judge_and_release=True)


class D5Factory(OrdinaryFactory):
    def __init__(self,runtime,*,binding,profile,invocations,case_ids,launch_check,scheduling,
                 creation_ledger,report_bytes,transport_factory=None,continuation=None):
        if type(runtime) is not D5Runtime or not callable(launch_check):raise ContractError('Exact D5 runtime and launch guard required')
        manifest=runtime.verify(full=False)
        if binding.task_id not in TASKS or profile.sha256!=selected_profile(binding.task_id).sha256 or manifest['task_id']!=binding.task_id:
            raise ContractError('Exact original D5 profile/runtime required')
        if binding.task_id=='D5.3' and (runtime.kind!=D53_VERSION or manifest.get('device_policy')!=D53_DEVICE_POLICY):
            raise ContractError('Historical CPU-only D5.3 runtime cannot authorize target-native admission')
        verify_binding_runtime(binding,runtime)
        if continuation is not None:
            from .d5_development import D5DevelopmentContinuation
            if type(continuation) is not D5DevelopmentContinuation:
                raise ContractError('Exact authenticated D5 development continuation required')
            continuation.verify_for(binding=binding,profile=profile,case_ids=case_ids,runtime=runtime,
                scheduling=scheduling,creation_ledger=creation_ledger,post_units=2*len(case_ids))
            if report_bytes!=continuation.context_identity['report_bytes']:
                raise ContractError('D5 continuation report protection changed')
        if (type(scheduling) is not SchedulingScope or scheduling.data['max_attempts']!=1
                or scheduling.data['units']!=2*len(case_ids)+(1 if continuation is not None else 0)):
            raise ContractError('D5 requires exactly two single-attempt units per admitted case')
        if not case_ids or len(set(case_ids))!=len(case_ids) or not set(case_ids)<=set(binding.case_ids):
            raise ContractError('Original D5 case selection required')
        if type(report_bytes) is not int or not 0<report_bytes<=16*1024**2:
            raise ContractError('Explicit D5 diagnostic report protection required')
        self.invocations={(i.case_key,i.stage_id):i for i in invocations}
        if len(self.invocations)!=len(invocations) or set(self.invocations)!={(c,s) for c in binding.case_ids for s in ('execution','judge')}:
            raise ContractError('Complete original D5 execution/judge mapping required')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.continuation=continuation
        self.case_ids=tuple(case_ids);self.launch_check=launch_check;self.scheduling=scheduling
        self.creation_ledger=_plain(creation_ledger);self.creation_budget=None
        self.capture_bytes=None;self.report_bytes=report_bytes;self.transport_factory=transport_factory
        self.controller_sha=digest(controller_code_identity()) if transport_factory is None else None
        self.backend_id=('native-d53-ordinary-v2:' if binding.task_id=='D5.3' else 'native-d5-ordinary-v1:')+digest(dict(runtime=runtime.identity,binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,selected_cases=list(case_ids),scheduling=scheduling.data,
            creation_ledger=str(self.creation_ledger),controller_code_sha256=self.controller_sha,
            original_capture_bytes=None,report_protection_bytes=report_bytes,recording_transport=transport_factory is not None,
            invocations=factor(binding,self.invocations)))
        if continuation is not None:
            self.backend_id='native-d5-development-continuation-v1:'+digest(dict(
                original_backend_id=self.backend_id,continuation=continuation.identity()))

    def __call__(self,request):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id,request.invocation.stage_id))!=request.invocation):
            raise ContractError('D5 request differs from exact admitted stage')
        return D5Backend(request,self)


class D5Backend(OrdinaryBackend):
    def __init__(self,request,factory):
        if request.data is None or request.data.output_root!='/output':raise ContractError('Original D5 output namespace required')
        super().__init__(request,factory)
        self.capacity['controller']=controller_capacity(request.binding,request.profile,request.package_root,
            request.controls,factory.report_bytes)
        if self.stage.stage_id=='judge':self.transfer_bytes=min(self.transfer_bytes,factory.report_bytes)

    async def allocate(self):
        if self.transport is not None:raise ContractError('No D5 native allocation retry')
        self._verify();await asyncio.to_thread(self.runtime.verify);await self._authorize()
        self.directory.mkdir(parents=True,exist_ok=False)
        self.transport=(D5Transport(self.request,self.runtime,self.profile,scheduling=self.factory.scheduling,
            creation_budget=self.factory.budget(),report_bytes=self.factory.report_bytes) if self.transport_factory is None
            else self.transport_factory(self.request,self.runtime,self.profile))
        if hasattr(self.transport,'set_allocation_check'):self.transport.set_allocation_check(self._authorize)
        return await self.transport.allocate()


class D5Transport(OrdinaryTransport):
    def __init__(self,*args,report_bytes,**kwargs):
        super().__init__(*args,**kwargs)
        if type(report_bytes) is not int or not 0<report_bytes<=16*1024**2:
            raise ContractError('Exact D5 report transfer protection required')
        self.report_bytes=report_bytes

    async def setup(self,projection,mounts,files):
        from .artifact_stream import transfer_tree
        from .d5_native_install import installer_program,PUBLISH,probe_program,linker_programs
        from . import d5_native_guest
        r,s=self.request,self.sandbox;report=dict(runtime=await s.prepare())
        end=min(time.monotonic()+r.controls.transfer_seconds,s.setup_deadline)
        def remaining():
            left=end-time.monotonic()
            if left<=0:raise TimeoutError('Original D5 setup/transfer allowance exhausted')
            return left
        async def trusted(argv):return await s.trusted_exec(argv,timeout=remaining())
        remote='/workspace/session/work/ordinary-runtime-staging'
        report['runtime_transfer']=await transfer_tree(s,self.runtime.root,remote,upload=True,
            max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
        report['install']=json.loads(await trusted(['/usr/bin/python3','-c',installer_program(),remote,
            self.runtime.manifest.sha256,s.rootfs_path,r.invocation.stage_id]))
        await trusted(['/usr/bin/python3','-c','import shutil;shutil.rmtree("/workspace/session/work/ordinary-runtime-staging")'])
        linker,driver_aliases=linker_programs()
        report['linker']=json.loads(await trusted(['/usr/bin/python3','-c',linker,s.rootfs_path]))
        report['assigned_driver_aliases']=json.loads(await trusted(['/usr/bin/python3','-c',driver_aliases,s.rootfs_path]))
        report['setup_capacity']=await self.audit_resources(timeout=remaining())
        report['input_transfer']=await transfer_tree(s,projection,'/workspace/session/work/ordinary-input-staging',
            upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
        report['aliases']=json.loads(await trusted(['/usr/bin/python3','-c',Path(d5_native_guest.__file__).read_text(),
            r.binding.task_id,r.invocation.stage_id]))
        value=dict(task_id=r.binding.task_id,stage_id=r.invocation.stage_id,argv=list(r.invocation.argv),mounts=mounts,files=files)
        report['projection']=json.loads(await trusted(['/usr/bin/python3','-c',PUBLISH,s.rootfs_path,json.dumps(value)]))
        s._public_provisioned=True;report['active_capacity']=await self.audit_resources(timeout=remaining())
        seconds=min(60,s.setup_deadline-time.monotonic())
        if seconds<=0:raise TimeoutError('Original D5 setup exhausted before import probe')
        probe=await s.execute_setup(['python3','-c',probe_program(r.binding.task_id,target_gpu=r.binding.task_id=='D5.3')],seconds)
        if probe.get('exit_code')!=0 or probe.get('cleanup_confirmed') is not True or probe.get('error'):
            raise ContractError('Original D5 numerical/namespace setup closure failed')
        report.update(probe=probe,qualification_passed=False,outer_os_driver_sealed=False)
        s._record('d5-native-readiness.json',report);return report

    async def validate_capture(self,names,max_bytes,seconds):
        from .artifact_stream import program
        s=self.sandbox
        if not s.clean or s._lock.locked():raise ContractError('D5 capture requires terminated writers')
        self.capture_root='/workspace/session/work/d5-native-capture'
        ceiling=max_bytes if max_bytes is not None else 2**63-1
        if self.request.invocation.stage_id=='judge':ceiling=min(ceiling,self.report_bytes)
        raw=await s.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work/output',self.capture_root,json.dumps(list(names)),str(ceiling)],timeout=seconds)
        return json.loads(raw)
