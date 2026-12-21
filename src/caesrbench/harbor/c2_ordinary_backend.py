"""Native original-case execution/judge pairs for ordinary C2 diagnostics."""
import asyncio
import json
import math
from pathlib import Path
import time

from .artifact_backend import ArtifactBackend, _plain, controller_code_identity
from .artifact_data import resolve_data
from .c1_native_backend import C1NativeTransport
from .c2_ordinary_runtime import OrdinaryRuntime, supported_tasks, selected_profile, execution_profile
from .c2_ordinary_projection import project, capacity
from .pipeline import StageExecution
from .c2_ordinary_resources import resource_revision
from .schema import ContractError, canonical_bytes, digest
from .scheduling import SchedulingScope, PodCreationBudget


class OrdinaryFactory:
    def __init__(self,runtime,*,binding,profile,invocations,case_ids,launch_check,scheduling,
                 creation_ledger,capture_bytes=None,transport_factory=None,continuation=None):
        if not isinstance(runtime,OrdinaryRuntime) or not callable(launch_check):raise ContractError('Native C2 runtime and launch gate required')
        if binding.task_id == 'D4.3':
            from .d43_case_native import D43CaseFactory
            if type(self) is not D43CaseFactory:raise ContractError('D43 requires typed per-case owner factory')
        manifest=runtime.verify(full=False)
        if manifest.get('profile_sha256')!=profile.sha256:raise ContractError('Ordinary runtime/profile identity differs')
        if binding.task_id not in supported_tasks(resource_revision(profile)) or profile.sha256!=selected_profile(binding.task_id, revision=resource_revision(profile)).sha256 or manifest['task_id']!=binding.task_id:
            raise ContractError('Exact original or versioned diagnostic ordinary C2 profile required')
        if continuation is not None:
            from .artifact_development_backend import ArtifactDevelopmentContinuation
            expected=ArtifactDevelopmentContinuation
            if binding.task_id == 'D4.3':
                from .d43_case_development import D43CaseContinuation
                expected=D43CaseContinuation
            if type(continuation) is not expected:
                raise ContractError('Exact authenticated development continuation required')
            continuation.verify_for(binding=binding,profile=profile,case_ids=case_ids,runtime=runtime,
                scheduling=scheduling,creation_ledger=creation_ledger,post_units=2*len(case_ids))
        if (not isinstance(scheduling,SchedulingScope) or scheduling.data['max_attempts']!=1
                or scheduling.data['units']!=2*len(case_ids)+(1 if continuation is not None else 0)):
            raise ContractError('Exact two-stage finite Pod creation scope required')
        if not case_ids or len(set(case_ids))!=len(case_ids) or not set(case_ids)<=set(binding.case_ids):
            raise ContractError('Selected cases must belong to exact original corpus')
        self.invocations={(i.case_key,i.stage_id):i for i in invocations}
        if (len(self.invocations)!=len(invocations) or set(self.invocations)!={(c,s) for c in binding.case_ids for s in ('execution','judge')}):
            raise ContractError('Complete original execution/judge case mapping required')
        if capture_bytes is not None and (type(capture_bytes) is not int or capture_bytes<=0):raise ContractError('Invalid original capture limit')
        self.runtime,self.binding,self.profile=runtime,binding,profile
        self.case_ids=tuple(case_ids);self.launch_check=launch_check;self.scheduling=scheduling
        self.creation_ledger=_plain(creation_ledger);self.creation_budget=None
        self.continuation=continuation
        self.capture_bytes=capture_bytes;self.transport_factory=transport_factory
        self.controller_sha=digest(controller_code_identity()) if transport_factory is None else None
        from .artifact_groups import invocation_data
        self.backend_id='native-ordinary-c2-v1:'+digest(dict(runtime=runtime.identity,binding_sha256=binding.sha256,
            profile_sha256=profile.sha256,selected_cases=list(case_ids),scheduling=scheduling.data,
            creation_ledger=str(self.creation_ledger),controller_code_sha256=self.controller_sha,
            capture_bytes=capture_bytes,recording_transport=transport_factory is not None,
            invocations=[dict(stage_id=i.stage_id,case_id=i.case_key,**invocation_data(i)) for i in invocations]))
        if continuation is not None:
            self.backend_id='native-ordinary-c2-development-continuation-v1:'+digest(dict(
                original_backend_id=self.backend_id,continuation=continuation.identity()))

    def verify_controller(self):
        if self.continuation is not None:
            self.continuation.verify_for(binding=self.binding,profile=self.profile,case_ids=self.case_ids,
                runtime=self.runtime,scheduling=self.scheduling,creation_ledger=self.creation_ledger,
                post_units=2*len(self.case_ids))
        if self.controller_sha is not None and digest(controller_code_identity())!=self.controller_sha:
            raise ContractError('Installed ordinary C2 controller changed')

    def budget(self):
        if self.continuation is not None:return self.continuation.budget()
        if self.creation_budget is None:
            self.creation_ledger.parent.mkdir(parents=True,exist_ok=True)
            self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.creation_ledger)
        return self.creation_budget

    def __call__(self,request):
        if (request.binding!=self.binding or request.profile.sha256!=self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id,request.invocation.stage_id))!=request.invocation):
            raise ContractError('Ordinary C2 request differs from admitted case/stage')
        return OrdinaryBackend(request,self)


class OrdinaryBackend(ArtifactBackend):
    def __init__(self,request,factory):
        self.factory=factory;self.request=request;self.runtime=factory.runtime;self.launch_check=factory.launch_check
        self.transport_factory=factory.transport_factory;self.transport=None;self.outcome=None;self._allocation_check=None
        self.controller_check=factory.verify_controller;self.directory=_plain(request.directory)
        self.stage=next(s for s in request.profile.stages if s.stage_id==request.invocation.stage_id)
        self.profile=execution_profile(self.stage,request.binding.task_id)
        if request.data is None or dict(request.resource_request)!=self.stage.resource_request():raise ContractError('Exact resolved C2 data/resources required')
        self.capture_bytes=factory.capture_bytes
        self.transfer_bytes=min(request.controls.transfer.max_bytes,self.capture_bytes) if self.capture_bytes else request.controls.transfer.max_bytes
        self.capacity=capacity(self.runtime,request.data,self.profile,request.binding.task_id,self.stage.stage_id)
        manifest=self.runtime.verify(full=False)
        runtime_payload=sum(row['bytes'] for row in manifest['files'].values())+(self.runtime.root/self.runtime.manifest.path).stat().st_size
        runtime_paths=set(manifest['files'])|{self.runtime.manifest.path}
        runtime_dirs={str(parent) for name in runtime_paths for parent in Path(name).parents if str(parent)!='.'}
        if (runtime_payload>request.controls.transfer.max_bytes
                or len(runtime_paths)+len(runtime_dirs)>request.controls.transfer.max_entries
                or self.capacity['immutable_input_allocation_upper_bytes']>request.controls.transfer.max_bytes):
            raise ContractError('Fixed runtime/input package exceeds admitted operational transfer capacity')
        self._verify()

    def _verify(self):
        super()._verify();r=self.request
        expected=resolve_data(r.invocation.data_plan,binding=r.binding,profile=r.profile,invocation=r.invocation,
            package_root=r.package_root,accepted=r.accepted,case_id=r.case_id,predecessors=r.predecessors)
        if expected.sha256!=r.data.sha256:raise ContractError('Ordinary C2 input mapping changed')
        if r.binding.task_id=='D6.4':
            extras={f.path.split('/tasks/D6.4/extra/',1)[1]:f.sha256 for f in r.binding.runtime_files if '/tasks/D6.4/extra/' in f.path}
            actual={n.removeprefix('rootfs/opt/d64-extra/'):v for n,v in self.runtime.verify(full=False)['supplements'].items()}
            if not extras or actual!=extras:raise ContractError('D6.4 extra runtime differs from original task binding')

    async def allocate(self):
        if self.transport is not None:raise ContractError('No ordinary C2 allocation retry')
        self._verify();await asyncio.to_thread(self.runtime.verify);await self._authorize()
        self.directory.mkdir(parents=True,exist_ok=False)
        if self.transport_factory is None:
            self.transport=OrdinaryTransport(self.request,self.runtime,self.profile,
                scheduling=self.factory.scheduling,creation_budget=self.factory.budget())
        else:self.transport=self.transport_factory(self.request,self.runtime,self.profile)
        if hasattr(self.transport,'set_allocation_check'):self.transport.set_allocation_check(self._authorize)
        return await self.transport.allocate()

    async def setup(self):
        if self.transport is None:raise ContractError('Ordinary C2 setup before allocation')
        self._verify();projection,mounts,files=await asyncio.to_thread(project,self.request.data,self.directory/'projection')
        (self.directory/'projection.json').write_bytes(canonical_bytes(dict(data_sha256=self.request.data.sha256,
            mounts=mounts,files=files,capacity=self.capacity))+b'\n')
        result=await self.transport.setup(projection,mounts,files);self._verify();return result

    async def execute(self,seconds):
        if self.transport is None or self.outcome is not None:raise ContractError('Ordinary C2 permits one command per stage')
        self._verify()
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=self.stage.data['active_seconds']:
            raise ContractError('Original ordinary C2 deadline exceeded')
        started=time.monotonic();result=await self.transport.execute(list(self.request.invocation.argv),seconds)
        clean=result.get('cleanup_confirmed') is True
        evidence=dict(native=result,capture_failures={},data_sha256=self.request.data.sha256,
            runtime_manifest_sha256=self.runtime.manifest.sha256,capacity_preflight=self.capacity,
            scientific_capture_bytes=self.capture_bytes,operational_transfer_bytes=self.transfer_bytes,qualification_passed=False)
        if not clean or type(result.get('exit_code')) is not int:status='unknown'
        elif result.get('error'):status='infrastructure_error'
        elif result['exit_code']!=0:status='candidate_failed' if self.stage.stage_id=='execution' else 'infrastructure_error'
        else:
            status='completed'
            remaining=seconds-(time.monotonic()-started)
            if remaining<=0:raise TimeoutError('Original activity exhausted before capture check')
            checked=await self.transport.validate_capture(self.request.invocation.expected_outputs,self.capture_bytes,remaining)
            evidence['capture_validation']=checked
            if checked.get('valid') is not True:
                if checked.get('valid') is not False or not checked.get('error'):raise ContractError('Unknown capture validation result')
                status='candidate_failed' if self.stage.stage_id=='execution' else 'infrastructure_error'
                if status=='candidate_failed':evidence['capture_failures'][self.request.case_id]=checked['error']
        if status=='candidate_failed':evidence['capture_failures'].setdefault(self.request.case_id,'Submission execution failed')
        self.outcome=StageExecution(status,clean,evidence);return self.outcome


class OrdinaryTransport(C1NativeTransport):
    async def setup(self,projection,mounts,files):
        from .artifact_stream import transfer_tree
        from .c2_ordinary_install import INSTALL,PUBLISH,PROBE,linker_programs
        LINKER_CLOSURE,CUDA_LINKER_ALIASES=linker_programs()
        r,s=self.request,self.sandbox
        report=dict(runtime=await s.prepare())
        end=min(time.monotonic()+r.controls.transfer_seconds,s.setup_deadline)
        def remaining():
            seconds=end-time.monotonic()
            if seconds<=0:raise TimeoutError('Original C2 transfer/setup allowance exhausted')
            return seconds
        async def trusted(argv):return await s.trusted_exec(argv,timeout=remaining())
        remote='/workspace/session/work/ordinary-runtime-staging'
        report['runtime_transfer']=await transfer_tree(s,self.runtime.root,remote,upload=True,
            max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
        report['install']=json.loads(await trusted(['/usr/bin/python3','-c',INSTALL,remote,self.runtime.manifest.sha256,s.rootfs_path,r.invocation.stage_id]))
        await trusted(['/usr/bin/python3','-c','import shutil;shutil.rmtree("/workspace/session/work/ordinary-runtime-staging")'])
        if r.binding.task_id!='D4.4':
            report['linker']=json.loads(await trusted(['/usr/bin/python3','-c',LINKER_CLOSURE,s.rootfs_path]))
        if self.profile.gpu_count:
            report['assigned_driver_aliases']=json.loads(await trusted(['/usr/bin/python3','-c',CUDA_LINKER_ALIASES,s.rootfs_path]))
        report['setup_runtime_capacity']=await self.audit_resources(timeout=remaining())
        report['input_transfer']=await transfer_tree(s,projection,'/workspace/session/work/ordinary-input-staging',upload=True,
            max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining())
        if r.binding.task_id=='D6.4':mounts=dict(mounts,**{'/opt/share':'_extra'})
        value=dict(resource_revision=resource_revision(r.profile),task_id=r.binding.task_id,stage_id=r.invocation.stage_id,argv=list(r.invocation.argv),mounts=mounts,files=files)
        report['projection']=json.loads(await trusted(['/usr/bin/python3','-c',PUBLISH,s.rootfs_path,json.dumps(value)]))
        s._public_provisioned=True
        report['active_capacity']=await self.audit_resources(timeout=remaining())
        seconds=min(60,s.setup_deadline-time.monotonic())
        if seconds<=0:raise TimeoutError('Original C2 setup exhausted before numerical import probe')
        probe=await s.execute_setup(['python3','-c',PROBE],seconds)
        if probe.get('exit_code')!=0 or probe.get('cleanup_confirmed') is not True or probe.get('error'):
            raise ContractError('Original cp312 numerical setup closure failed')
        report.update(probe=probe,qualification_passed=False,outer_os_driver_sealed=False)
        s._record('ordinary-readiness.json',report);return report

    async def validate_capture(self,names,max_bytes,seconds):
        from .artifact_stream import program
        s=self.sandbox
        if not s.clean or s._lock.locked():raise ContractError('Capture requires confirmed writer cleanup')
        self.capture_root='/workspace/session/work/ordinary-capture'
        # Unknown scientific capture bounds remain unknown. Operational transfer
        # protection is enforced later as infrastructure failure, never score zero.
        ceiling=max_bytes if max_bytes is not None else 2**63-1
        raw=await s.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session'+self.request.data.output_root,self.capture_root,json.dumps(list(names)),str(ceiling)],timeout=seconds)
        return json.loads(raw)

    async def collect(self,destination,output_root,max_bytes):
        from .artifact_stream import transfer_tree
        s=self.sandbox
        if not self.capture_root or not s.clean or s._lock.locked():raise ContractError('No quiescent ordinary C2 capture')
        return await transfer_tree(s,self.capture_root,destination,upload=False,max_bytes=max_bytes,
            protection=self.request.controls.transfer,seconds=self.request.controls.transfer_seconds)
