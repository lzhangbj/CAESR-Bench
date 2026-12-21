"""Exact native C3Job transport; recording flags cannot authorize allocations.

The factory is inert until C3Job binds its durable launch guard and one creation
ledger. The existing task adapters, C3Session clocks and mode/handoff pipeline
remain authoritative. Each task selects an exact sealed runtime, with no models or retries.
"""
from __future__ import annotations
import asyncio
from dataclasses import asdict
import inspect
import json
from pathlib import Path
import time

from .c3_session import C3Admission,C3SessionRequest,C3Resource,_root,_write
from .c3_runtime_native import NativeC3Runtime
from .c3_runtime_native_d91 import NativeD91Runtime
from .c3_native_handoff import verify_native_cleanup
from .schema import ContractError,canonical_bytes,digest

PURPOSE='bounded-c3-native-job-diagnostic'
SCOPE='cluster_diagnostic'


def runtime_type_for(task_id):
    if task_id in ('D7.1','D8.1'):return NativeC3Runtime
    if task_id=='D9.1':return NativeD91Runtime
    from .c3_runtime_projection import task_descriptor
    from .c3_runtime_variants import NativeVariantRuntime
    task_descriptor(task_id)
    return NativeVariantRuntime


def development_provenance(request):
    if request.mode=='online':return None
    cleanup=request.development.cleanup
    resources=cleanup.get('resources')
    development_resources={stage.stage_id:stage.data['resources'] for stage in request.profile.stages
        if stage.stage_id in ('development','development_simulator')}
    if (cleanup.get('cleanup_confirmed') is not True or not isinstance(resources,list) or len(resources)!=2
            or any(not isinstance(r,dict) for r in resources)
            or set(development_resources)!={'development','development_simulator'}
            or {r.get('role') for r in resources}!={'development','development_simulator'}
            or len({r.get('worker') for r in resources})!=2 or len({r.get('workspace_id') for r in resources})!=2
            or any(r.get('inference_pool_excluded') is not True or r.get('resources')!=development_resources[r['role']] for r in resources)):
        raise ContractError('Native final modes require both original actual development roles released')
    paths=verify_native_cleanup(resources,cleanup.get('native_backend',{}),cleanup.get('independent_api',{}))
    directories={_root(w['audit_directory']).parents[2] for w in cleanup['independent_api']['workloads']}
    if len(directories)!=1:raise ContractError('Native development roles need one exact original pair')
    root=directories.pop()
    from .harbor_supervisor import _read,_sha
    proof=_read(root/'resources.json')
    if proof.get('fixture_transport') is not False or proof.get('resources')!=resources:
        raise ContractError('Native development allocation proof is missing or a recording fixture')
    paths[str(root/'resources.json')]=_sha(root/'resources.json')
    return dict(cleanup_sha256=digest(cleanup),audit_files=paths,resources=resources)


class NativeC3Admission(C3Admission):
    """A finite original request set; the external supervisor still owns launch."""
    def __init__(self,factory,*,not_before,expires_at):
        if type(factory) is not NativeC3BackendFactory:raise ContractError('Exact native factory required')
        identity=factory.identity()
        from .allocation_policy import native_c3_envelope,validate_window
        window=native_c3_envelope(factory)
        validate_window(not_before,expires_at,window['maximum_window_seconds'])
        super().__init__(factory.requests,backend_id='harbor-c3-native-v1:'+digest(identity),not_before=not_before,
            expires_at=expires_at,purpose=PURPOSE)
        value=self.data;value.update(schema='harbor-c3-native-admission-v1',scope=SCOPE,
            factory_sha256=digest(identity),scheduling=factory.scheduling.data)
        if factory.requests[0].controls.pod_create_seconds is not None:
            value['allocation_authorization']=window
        self._data=canonical_bytes(value).decode()
        # One synchronous verified pass; never reused across launch checks.
        self._factory_identity=canonical_bytes(identity).decode()

    @property
    def factory_identity(self):return json.loads(self._factory_identity)


class NativeC3BackendFactory:
    def __init__(self,requests,runtime,*,scheduling,frozen=None,source_inventory=None,continuation=None):
        from .scheduling import SchedulingScope
        if type(scheduling) is not SchedulingScope:raise ContractError('Exact native scheduling scope required')
        self.requests=tuple(requests);self.runtime=runtime;self.scheduling=scheduling
        self.frozen=frozen;self.source_inventory=source_inventory;self.continuation=continuation
        self.bound=False;self.backends=[];self.queue_left=None;self.creation_budget=None
        self.verify()
        first=self.requests[0]
        if first.mode=='online':
            from .tasks.d7_online import D7OnlineAdapter
            self.adapter=D7OnlineAdapter(first.binding,first.package_root,first.context)
        elif first.mode=='replay':
            from .tasks.d8_replay import D8ReplayAdapter
            self.adapter=D8ReplayAdapter(first.binding,first.profile,first.package_root,first.context,repository=first.package_root)
        else:
            from .tasks.d9_adapter import D9PolicyAdapter
            self.adapter=D9PolicyAdapter(first.binding,first.package_root,first.context,source_inventory)
        self.verify()

    def verify(self):
        from .scheduling import SchedulingScope
        from .c3_pair_transport import verify_runtime_request
        if not self.requests or any(type(r) is not C3SessionRequest for r in self.requests):
            raise ContractError('Exact original native C3Job requests required')
        first=self.requests[0];expected=runtime_type_for(first.binding.task_id)
        if type(self.runtime) is not expected:raise ContractError('Native C3Job exact task runtime type required')
        scope=SchedulingScope.from_dict(self.scheduling.data).data
        extra=0
        if self.continuation is not None:
            from .c3_agent_continuation import NativeC3Continuation
            if (type(self.continuation) is not NativeC3Continuation or self.continuation.requests!=self.requests
                    or self.continuation.frozen!=self.frozen or self.continuation.job.runtime!=self.runtime
                    or self.continuation.job.source_inventory!=self.source_inventory
                    or self.continuation.job.scheduling!=self.scheduling):
                raise ContractError('Exact authenticated native development continuation required')
            self.continuation.verify();extra=2
        if scope['max_attempts']!=1 or scope['units']!=extra+sum(len(r.stage_ids) for r in self.requests):
            raise ContractError('Native C3Job requires one possible POST per exact original role')
        if tuple(r.case_id for r in self.requests)!=first.binding.case_ids:
            raise ContractError('Native C3Job requires complete original ordered cases')
        for request in self.requests:
            request.verify();verify_runtime_request(request,self.runtime)
            if (request.binding!=first.binding or request.context!=first.context or request.profile!=first.profile
                    or request.mode!=first.mode or request.accepted!=first.accepted or request.development!=first.development
                    or request.controls!=first.controls):raise ContractError('Native factory request set differs')
            development_provenance(request)
            if request.mode=='online':
                if self.frozen is not None:raise ContractError('Native online has no frozen artifact')
            else:
                from .c3_modes import C3FrozenArtifact
                if type(self.frozen) is not C3FrozenArtifact:raise ContractError('Actual shared/native frozen artifact required')
                self.frozen.verify(request)
        if hasattr(self,'adapter'):
            self.adapter.verify()
            if first.mode=='online':expected=(self.adapter.request(first.controls),)
            elif first.mode=='replay':
                self.adapter._same_request(first)
                if first.input_plans!=self.adapter.input_plans('replay',self.frozen):raise ContractError('Native replay input projection differs')
                expected=self.requests
            else:expected=self.adapter.policy_requests(self.frozen,first.development,first.controls)
            if tuple(r.sha256 for r in expected)!=tuple(r.sha256 for r in self.requests):
                raise ContractError('Native task adapter request identity differs')

    def identity(self):
        self.verify();first=self.requests[0]
        value=dict(schema='harbor-c3-native-backend-factory-v1',task_id=first.binding.task_id,
            requests=[r.sha256 for r in self.requests],runtime=dict(root=str(_root(self.runtime.directory)),
                manifest_sha256=self.runtime.manifest_sha256),scheduling=self.scheduling.data,
            development=development_provenance(first),native_freeze_sha256=self.frozen.native_receipt.sha256 if self.frozen else None,
            source_inventory_sha256=digest(self.source_inventory) if self.source_inventory is not None else None,
            production_transport=True,model_calls=0,allocation_retries=0)
        from .c3_controller_dependencies import controller_dependency_identity
        value['controller_preparation_dependencies']=controller_dependency_identity(self.runtime)
        if first.mode=='policy':
            from .c3_native_d91_supervisor import controller_numpy_identity
            value['controller_numpy_identity']=controller_numpy_identity(self.runtime)
        if self.continuation is not None:value['continuation']=self.continuation.identity()
        return value

    @property
    def backend_id(self):return 'harbor-c3-native-v1:'+digest(self.identity())

    def audit_directories(self,job_run_root):
        root=_root(job_run_root);first=self.requests[0]
        return tuple((root/'sessions'/r.case_id if first.mode=='policy' else root/'session')/'native'/'roles'/role/'backend'
            for r in self.requests for role in r.stage_ids)

    def bind_run(self,root,launch_check):
        from .scheduling import PodCreationBudget
        if self.bound or not callable(launch_check):raise ContractError('Native factory launch may be bound once')
        self.verify();self.root=_root(root);self.launch_check=launch_check
        if self.continuation is None:
            self.creation_budget=PodCreationBudget(self.scheduling,ledger_path=self.root/'pod-creation-budget.json')
            self.queue_left=self.requests[0].controls.queue_seconds
        else:
            self.continuation.verify()
            self.creation_budget=self.continuation.creation_budget
            if len(self.creation_budget.claims)!=2:raise ContractError('Native final continuation is single-use')
            self.queue_left=self.continuation.initial_queue_left
        self.bound=True

    def __call__(self,request):
        self.verify()
        if (not self.bound or len(self.backends)>=len(self.requests) or request!=self.requests[len(self.backends)]
                or any(b.request.sha256==request.sha256 for b in self.backends)
                or any(b.cleanup is None or b.cleanup.get('all_owned_accounted') is not True for b in self.backends)):
            raise ContractError('Native C3 request must use a fresh backend after observed prior release')
        backend=NativeC3Backend(self,request);self.backends.append(backend);return backend

    async def driver(self,session,frozen=None,**kwargs):
        if type(session.backend) is not NativeC3Backend or session.backend.factory is not self:
            raise ContractError('Native driver requires its exact owned backend/session')
        backend=session.backend
        if session.request.mode=='online':
            from .c3_pair_run import read_only_probe_script
            result=await session.execute(['python3','-c',read_only_probe_script(session.request.binding.task_id)],min(120.,session.remaining()))
            if result.get('exit_code')!=0 or result.get('cleanup_confirmed') is not True:
                raise ContractError('Native fixed SDK probe/process cleanup failed')
            observed={}
            for line in result.get('stdout','').splitlines():
                for name in ('TIME','OBSERVE'):
                    prefix='HARBOR_C3_'+name+'='
                    if line.startswith(prefix):
                        if name in observed:raise ContractError('Duplicate native SDK identity output')
                        observed[name]=json.loads(line[len(prefix):])
            if set(observed)!={'TIME','OBSERVE'} or any(value.get('ok') is not True
                    or value.get('protocol_version')!=session.request.context.contract.protocol_version
                    or value.get('contract_sha256')!=session.request.context.contract.digest for value in observed.values()):
                raise ContractError('Native fixed SDK context/contract handshake differs')
            remaining=observed['TIME'].get('remaining_seconds')
            if type(remaining) not in (int,float) or not 0<remaining<=3600 or observed['TIME'].get('control_ticks')!=0:
                raise ContractError('Native fixed SDK must preserve original clock and zero actions')
            _write(backend.directory/'sdk-probe.json',dict(result=result,observed=observed))
            return {'reason':'finish'}
        if frozen!=self.frozen:raise ContractError('Native driver cannot select another frozen artifact')
        if session.request.mode=='replay':
            if kwargs!={'twice':self.requests[0].binding.task_id!='D8.1','deadline':session.active_clock.deadline,'context':session.request.context.native}:
                raise ContractError('Native replay must use original multiplicity/context/issued clock')
            from .c3_native_replay import run_native_replay
            result=await run_native_replay(backend.pair,self.runtime,self.adapter,frozen,
                active_clock=session.active_clock,already_staged=True)
        else:
            if kwargs:raise ContractError('Native policy driver options are task-owned')
            from .c3_native_policy import evaluate_native_case
            result=await evaluate_native_case(backend.pair,backend.services,self.adapter,frozen,owner_session=session)
        backend.driver_evidence=result
        return result['report']

    def decode(self,requests,frozen,handoffs):
        if tuple(requests)!=self.requests or frozen!=self.frozen:raise ContractError('Native decoder request/program differs')
        if self.requests[0].mode=='online':return self.adapter.decode(handoffs[0])
        if self.requests[0].mode=='replay':return self.adapter.decode(requests[0],frozen,handoffs[0])
        return self.adapter.decode(requests,frozen,handoffs)


class NativeC3Backend:
    recording_only=False
    def __init__(self,factory,request):
        if type(factory) is not NativeC3BackendFactory:raise ContractError('Exact native factory required')
        self.factory=factory;self.request=request;self.backend_id=factory.backend_id
        self.owner=None;self.pair=None;self.services=None;self.cleanup=None;self.reports={};self.last_complete_action=None

    def bind_session(self,session,admission):
        if self.owner is not None or type(admission) is not NativeC3Admission:raise ContractError('Exact single native session admission required')
        if admission.data['factory_sha256']!=digest(self.factory.identity()):raise ContractError('Native factory/admission differ')
        self.owner=session;self.directory=session.directory/'native'

    async def _guard(self):
        self.factory.verify();self.owner.verify_inputs()
        value=self.factory.launch_check()
        if inspect.isawaitable(value):value=await value
        if value is False:raise ContractError('Native C3Job launch refused')

    async def allocate(self,request,session_id):
        from .c3_pair_transport import D71PairAllocation,D81ReplayAllocation,D91PolicyAllocation
        if request!=self.request or session_id!=self.owner.session_id or self.pair is not None:
            raise ContractError('Native allocation identity/reuse refused')
        from .c3_runtime_variants import NativeVariantRuntime
        from .c3_pair_transport import VariantOnlineAllocation,VariantReplayAllocation,VariantPolicyAllocation
        classes=({'online':VariantOnlineAllocation,'replay':VariantReplayAllocation,'policy':VariantPolicyAllocation}
            if type(self.factory.runtime) is NativeVariantRuntime else
            {'online':D71PairAllocation,'replay':D81ReplayAllocation,'policy':D91PolicyAllocation})
        cls=classes[request.mode]
        self.pair=cls(request,self.directory,runtime=self.factory.runtime,launch_check=self._guard,
            scheduling=self.factory.scheduling,creation_budget=self.factory.creation_budget)
        if request.controls.pod_create_seconds is None:
            self.pair.queue_allowance=self.factory.queue_left
        await self.pair.allocate()
        if request.controls.pod_create_seconds is None:
            self.factory.queue_left-=self.pair.queue_elapsed
        current=await self.pair.snapshot_scheduled_resources()
        old=[asdict(r) for backend in self.factory.backends if backend is not self and backend.pair is not None for r in backend.pair.resources]
        released=development_provenance(request)
        if released is not None:old.extend(released['resources'])
        if any(getattr(r,field)==previous.get(field) for r in current for previous in old
                for field in ('uid','workload_uid','workspace_id')):
            raise ContractError('Native C3 cannot reuse a development/previous case allocation or workspace')
        return current

    def owned_resources(self):return self.pair.resources if self.pair is not None else ()

    async def prepare(self,request):
        await self.pair.provision()
        remaining=self.pair.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Native original setup clock exhausted')
        async with asyncio.timeout(remaining):
            if request.mode=='replay':
                from .c3_native_replay import stage_native_replay
                await stage_native_replay(self.pair,self.factory.frozen)
            else:
                from .c3_pair_run import D71Services
                self.services=D71Services(self.pair,self.factory.runtime,session_id=self.owner.session_id)
                await self.services.prepare()
                if request.mode=='policy':
                    self.factory.frozen.verify(request)
                    await self.services.agent.put_directory(self.factory.frozen.accepted.directory/'artifact',
                        '/workspace/session/work/submission',max_bytes=request.controls.transfer.max_bytes,exclude_python_cache=False)
        return dict(ready=True,actions_enabled=False,context_sha256=request.context.sha256)

    async def activate(self,wire):
        active=self.owner.active_clock
        if wire!=active.wire or active.session_id!=self.owner.session_id:raise ContractError('Native activation requires issued session clock')
        await self._guard()
        if self.services is not None:await self.services.activate(active_clock=active)
        _write(self.directory/'active-clock.json',wire)
        return dict(activated=True,clock_sha256=digest(wire),context_sha256=self.request.context.sha256)

    async def execute(self,argv,seconds):
        if self.request.mode!='online':raise ContractError('Final modes use only original replay/policy driver')
        return await self.services.agent.execute(list(argv),min(seconds,self.owner.remaining()))

    async def status(self):
        if self.request.mode!='online':raise ContractError('Native online status requires online mode')
        from caesrbench.tasks.c3_common.session import PairedSession
        result=await PairedSession.online_status(self.services)
        return dict(result,session_id=self.owner.session_id,context_sha256=self.request.context.sha256,last_complete_action=self.last_complete_action)

    def record_native_report(self,name,report):
        expected='replay.json' if self.request.mode=='replay' else 'case.json'
        if name!=expected or self.reports or getattr(self,'driver_evidence',{}).get('report')!=report:
            raise ContractError('Native report must come from this exact original driver')
        self.reports[name]=json.loads(canonical_bytes(report))

    async def finalize(self,reason):
        if self.request.mode=='online':
            from .c3_pair_run import STOP
            process=self.services.processes['proxy']
            stopped=json.loads(await self.services.agent.trusted_exec(['/usr/bin/python3','-c',STOP,json.dumps(process)],timeout=12))
            if stopped.get('stopped') is not True or any(stopped.get(k)!=process[k] for k in ('pid','start')):
                raise ContractError('Native proxy writer cleanup unconfirmed')
            self.services.agent.c3_required_service_pid=None
            result=await self.services.control(dict(op='__terminate',reason=reason,session_id=self.owner.session_id,
                protocol_version=self.request.context.contract.protocol_version,contract_sha256=self.request.context.contract.digest))
            terminal=result.get('terminal')
            if result.get('ok') is not True or not isinstance(terminal,dict):raise ContractError('Native terminal unavailable')
            ticks=terminal.get('control_ticks')
            if type(ticks) is not int or ticks<0:raise ContractError('Native completed action count unavailable')
            self.last_complete_action=ticks if ticks else None
            self.terminal_report=terminal;reason=terminal.get('termination_reason')
        elif not self.reports:raise ContractError('Native final mode has no original driver report')
        return dict(session_id=self.owner.session_id,context_sha256=self.request.context.sha256,
            terminal=True,writers_stopped=True,reason=reason,last_complete_action=self.last_complete_action)

    async def collect(self,destination):
        destination.mkdir(parents=True,exist_ok=False)
        if self.request.mode=='online':
            from .c3_modes import _report_limits
            for name,limit in _report_limits(self.request).items():
                await self.services.simulator.get_file('/workspace/session/c3-private/'+name,destination/name,max_bytes=limit,
                    timeout=self.request.controls.transfer_seconds)
            if json.loads((destination/'world-result.json').read_bytes())!=self.terminal_report:
                raise ContractError('Native online terminal changed during collection')
        else:
            for name,value in self.reports.items():_write(destination/name,value)
        return dict(session_id=self.owner.session_id,context_sha256=self.request.context.sha256,
            last_complete_action=self.last_complete_action,files=sorted(p.name for p in destination.iterdir()))

    async def close(self):
        if self.cleanup is not None:return self.cleanup
        if self.pair is None:
            self.cleanup=dict(all_owned_accounted=True,resources=[]);return self.cleanup
        from .harbor_supervisor import cleanup_resources,_sha
        cleanup_end=time.monotonic()+self.request.controls.cleanup_seconds
        local=await self.pair.close()
        paths=tuple(self.directory/'roles'/role/'backend' for role in self.request.stage_ids)
        remaining=cleanup_end-time.monotonic()
        if remaining<=0:raise TimeoutError('Original native cleanup budget exhausted')
        independent=await asyncio.to_thread(cleanup_resources,self.directory,(),seconds=remaining,_audit_directories=paths)
        resources=[asdict(r) for r in self.pair.resources]
        complete=local.get('local_backend_cleanup_confirmed') is True and independent.get('cleanup_confirmed') is True
        audit_files=verify_native_cleanup(resources,local,independent) if resources and complete else {}
        self.cleanup=dict(all_owned_accounted=complete,resources=[dict(uid=r['uid'],workload_uid=r['workload_uid'],
            resource_deleted=complete,workload_deleted=complete,processes_stopped=complete) for r in resources])
        if resources and complete:
            proof=dict(schema='harbor-c3-native-owner-proof-v1',request_sha256=self.request.sha256,
                binding_sha256=self.request.binding.sha256,context_sha256=self.request.context.sha256,mode=self.request.mode,case_id=self.request.case_id,
                accepted_receipt_sha256=self.request.accepted.receipt_sha256 if self.request.accepted else None,
                clock=self.owner.active_clock.wire if self.owner.active_clock else None,resources=resources,
                native_backend=local,independent_api=independent,audit_files=audit_files,fixture_transport=False,
                runtime_manifest_sha256=self.factory.runtime.manifest_sha256)
            path=self.directory/'owner-proof.json';_write(path,proof)
            self.cleanup['native_evidence']=dict(path=str(path),sha256=_sha(path))
        return self.cleanup


def native_configuration(factory,*,not_before,expires_at):
    """Serialize only already-bound source/runtime/frozen inputs; no allocation."""
    if type(factory) is not NativeC3BackendFactory:raise ContractError('Exact native factory required')
    factory.verify();r=factory.requests[0];frozen=factory.frozen
    value = dict(schema='harbor-c3-native-job-config-v1',task_id=r.binding.task_id,
        package_root=str(_root(r.package_root)),binding_sha256=r.binding.sha256,context_sha256=r.context.sha256,
        runtime=dict(directory=str(_root(factory.runtime.directory)),manifest_sha256=factory.runtime.manifest_sha256),
        controls=r.controls.to_dict(),scheduling=factory.scheduling.data,
        source_inventory=factory.source_inventory,
        frozen=None if frozen is None else dict(accepted=dict(directory=str(_root(frozen.accepted.directory)),
            receipt_sha256=frozen.accepted.receipt_sha256),native=dict(directory=str(_root(frozen.native_directory)),
            receipt=asdict(frozen.native_receipt)),development=asdict(r.development)),
        admission=dict(not_before=not_before,expires_at=expires_at),factory_sha256=digest(factory.identity()))
    descriptor = getattr(factory, '_published_release', None)
    if descriptor is not None:
        from .published_release import consume_config
        value['published_release'] = dict(descriptor)
        consume_config(value)
    return value


def native_provider(config):
    """Installed Harbor load_job provider. Never writes a ledger or starts a role."""
    return _native_provider(config, check_identity=True)


def prepare_published_native_configuration(descriptor, dynamic_config):
    """Rebind an independently admitted post run with its actual frozen inputs."""
    from .published_release import bind_run
    if 'factory_sha256' in dynamic_config:
        raise ContractError('Published preparation computes a new factory identity')
    config = bind_run(descriptor, dynamic_config)
    job = _native_provider(config, check_identity=False)
    return native_configuration(job.backend_factory, **config['admission'])


def _native_provider(config, *, check_identity):
    from .published_release import consume_config
    descriptor = config.get('published_release') if isinstance(config, dict) else None
    config = consume_config(config)
    from dataclasses import replace
    from .c3_job import C3Job
    from .c3_contract import C3ContractContext
    from .c3_modes import C3FrozenArtifact
    from .lifecycle import AcceptedArtifact,TransferProtection
    from .pipeline import ControlLimits,ReleasedDevelopment
    from .registry import load_profiles
    from .scheduling import SchedulingScope
    from .schema import TaskBinding,FileIdentity
    fields={'schema','task_id','package_root','binding_sha256','context_sha256','runtime','controls',
            'scheduling','source_inventory','frozen','admission','factory_sha256'}
    if not check_identity:
        fields.remove('factory_sha256')
    if (not isinstance(config,dict) or set(config)!=fields or config['schema']!='harbor-c3-native-job-config-v1'
            or set(config['admission'])!={'not_before','expires_at'}):
        raise ContractError('Exact installed native C3Job configuration required')
    root=_root(config['package_root'])
    binding=TaskBinding.from_dict(json.loads((root/'binding.json').read_bytes()))
    context=C3ContractContext.from_dict(json.loads((root/'metadata/c3_context.json').read_bytes()))
    if (binding.task_id!=config['task_id'] or binding.sha256!=config['binding_sha256'] or context.sha256!=config['context_sha256']):
        raise ContractError('Native configured package/binding/context differs')
    raw=dict(config['controls']);raw['transfer']=TransferProtection(**raw['transfer']);controls=ControlLimits(**raw)
    runtime_row=config['runtime']
    if set(runtime_row)!={'directory','manifest_sha256'}:raise ContractError('Exact native runtime pointer required')
    runtime_type=runtime_type_for(binding.task_id)
    runtime=runtime_type(_root(runtime_row['directory']),runtime_row['manifest_sha256'])
    frozen=None;development=None
    if config['frozen'] is not None:
        row=config['frozen']
        if set(row)!={'accepted','native','development'}:raise ContractError('Exact native frozen/released inputs required')
        accepted=AcceptedArtifact(_root(row['accepted']['directory']),row['accepted']['receipt_sha256'])
        frozen=C3FrozenArtifact(accepted,_root(row['native']['directory']),FileIdentity(**row['native']['receipt']),binding.sha256,context.sha256)
        development=ReleasedDevelopment(**row['development'])
    if binding.task_id.startswith('D7.'):
        from .tasks.d7_online import D7OnlineAdapter
        if frozen is not None or config['source_inventory'] is not None:raise ContractError('Online native config has no accepted program/inventory')
        requests=(D7OnlineAdapter(binding,root,context).request(controls),)
    elif binding.task_id.startswith('D8.'):
        from .tasks.d8_replay import D8ReplayAdapter
        if frozen is None or config['source_inventory'] is not None:raise ContractError('Native replay requires existing native freeze/release only')
        adapter=D8ReplayAdapter(binding,load_profiles(revision='round7')[binding.task_id],root,context,repository=root)
        request=adapter.development_request(controls)
        requests=(replace(request,mode='replay',accepted=frozen.accepted,development=development,input_plans=adapter.input_plans('replay',frozen)),)
    else:
        from .tasks.d9_adapter import D9PolicyAdapter
        if frozen is None or not isinstance(config['source_inventory'],dict):raise ContractError('Native policy requires original source inventory/freeze/release')
        requests=D9PolicyAdapter(binding,root,context,config['source_inventory']).policy_requests(frozen,development,controls)
    factory=NativeC3BackendFactory(requests,runtime,scheduling=SchedulingScope.from_dict(config['scheduling']),
        frozen=frozen,source_inventory=config['source_inventory'])
    if check_identity and digest(factory.identity())!=config['factory_sha256']:raise ContractError('Native configured factory/input identity changed')
    if descriptor is not None:
        factory._published_release = dict(descriptor)
    admission=NativeC3Admission(factory,**config['admission'])
    return C3Job(requests,admission,factory,factory.driver,frozen,scope=SCOPE,decoder=factory.decode)
