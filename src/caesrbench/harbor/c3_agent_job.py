"""Separately admitted native C3 agent Job using the original session clocks.

Construction is inert. Only the independently supervised entry may supply the
live launch check; this class does not authorize model calls or allocations.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict,replace
import inspect
from pathlib import Path
import time

from .c3_session import C3Admission,C3Session,C3SessionRequest,_root,_write
from .schema import ContractError,canonical_bytes,digest

PURPOSE='bounded-c3-native-agent-diagnostic'
SCOPE='cluster_diagnostic'


class NativeC3AgentAdmission(C3Admission):
    def __init__(self,job):
        if type(job) is not NativeC3AgentJob:raise ContractError('Exact native agent Job required')
        identity=job.identity()
        super().__init__((job.request,),backend_id=job.backend_id,not_before=job.not_before,
            expires_at=job.expires_at,purpose=PURPOSE)
        value=self.data;value.update(schema='harbor-c3-agent-admission-v1',scope=SCOPE,
            agent_job_sha256=digest(identity),scheduling=job.scheduling.data,allow_models=True)
        self._data=canonical_bytes(value).decode()


class NativeC3AgentJob:
    scope=SCOPE
    allow_models=True
    def __init__(self,request,runtime,harness,*,scheduling,not_before,expires_at,source_inventory=None):
        self.request=request;self.runtime=runtime;self.harness=harness;self.scheduling=scheduling
        self.not_before=not_before;self.expires_at=expires_at;self.source_inventory=source_inventory
        self._bound=False;self.identity()
        self.admission=NativeC3AgentAdmission(self)

    @property
    def controls(self):return self.request.controls
    @property
    def mode(self):return self.request.mode
    @property
    def backend_id(self):return 'harbor-c3-agent-v1:'+digest(self.identity())

    def adapter(self):
        r=self.request
        if r.binding.task_id.startswith('D7.'):
            from .tasks.d7_online import D7OnlineAdapter
            return D7OnlineAdapter(r.binding,r.package_root,r.context)
        if r.binding.task_id.startswith('D8.'):
            from .tasks.d8_replay import D8ReplayAdapter
            return D8ReplayAdapter(r.binding,r.profile,r.package_root,r.context,repository=r.package_root)
        from .tasks.d9_adapter import D9PolicyAdapter
        return D9PolicyAdapter(r.binding,r.package_root,r.context,self.source_inventory)

    def layout(self):
        r=self.request;rows=[(r.case_id,role) for role in r.stage_ids]
        if r.context.mode=='replay':rows.append((r.case_id,'replay'))
        elif r.context.mode=='policy':rows.extend((case,role) for case in r.binding.case_ids for role in ('policy','final_simulator'))
        return tuple(rows)

    def identity(self):
        from .artifact_backend import controller_code_identity
        from .c3_controller_dependencies import controller_dependency_identity
        from .c3_native_backend import runtime_type_for
        from .c3_pair_transport import verify_runtime_request
        from .scheduling import SchedulingScope
        from .native_harness import ClaudeNativeHarness
        from .codex_harness import CodexNativeHarness
        from .hosted_harness import HostedDevelopmentHarness
        from .c3_agent_tools import native_tools,hosted_tools_for_mode
        r=self.request
        if (type(r) is not C3SessionRequest or r.mode not in ('online','development')
                or type(self.runtime) is not runtime_type_for(r.binding.task_id)
                or type(self.scheduling) is not SchedulingScope
                or type(self.harness) not in (ClaudeNativeHarness,CodexNativeHarness,HostedDevelopmentHarness)
                or self.harness.allow_live is not True):
            raise ContractError('Exact native agent request, runtime, scope and harness required')
        r.verify();verify_runtime_request(r,self.runtime)
        from .allocation_policy import c3_envelope,validate_window
        finals=0 if self.mode=='online' else 1 if r.context.mode=='replay' else len(r.binding.case_ids)
        window=c3_envelope((r,),agent_layout=self.layout(),final_cases=finals)
        validate_window(self.not_before,self.expires_at,window['maximum_window_seconds'])
        if (type(self.not_before) not in (int,float) or type(self.expires_at) not in (int,float)
                or not 0<=self.not_before<self.expires_at):
            raise ContractError('Native agent admission requires a finite window of at most 24 hours')
        scope=SchedulingScope.from_dict(self.scheduling.data).data
        if scope['units']!=len(self.layout()) or scope['max_attempts']!=1:
            raise ContractError('One original run-wide role ledger without retries required')
        a=self.adapter();a.verify()
        expected=a.request(r.controls) if r.mode=='online' else a.development_request(r.controls)
        if expected.sha256!=r.sha256:raise ContractError('Native agent original development request differs')
        if r.context.mode!='policy' and self.source_inventory is not None:
            raise ContractError('Only policy tasks carry an original policy source inventory')
        for name in ('max_bytes','max_entries','max_metadata_bytes'):
            if getattr(r.controls.transfer,name) is None:raise ContractError('Finite native agent transfer protection required')
        tools=hosted_tools_for_mode(r.mode) if type(self.harness) is HostedDevelopmentHarness else native_tools(mode=r.mode)
        installation=controller_code_identity()
        return dict(schema='harbor-c3-agent-job-v1',scope=SCOPE,allow_models=True,production_transport=True,
            request=r.identity,request_sha256=r.sha256,runtime=dict(directory=str(_root(self.runtime.directory)),
                manifest_sha256=self.runtime.manifest_sha256),scheduling=scope,role_layout=[list(row) for row in self.layout()],
            harness=self.harness.identity(),tools_sha256=digest(tools),
            admission=dict(not_before=self.not_before,expires_at=self.expires_at,purpose=PURPOSE),
            controller_installation=dict(root=installation['root'],sha256=digest(installation)),
            controller_preparation_dependencies=controller_dependency_identity(self.runtime),
            source_inventory_sha256=digest(self.source_inventory) if self.source_inventory is not None else None,
            development_seconds=3600,final_case_seconds=1200,primary_score_allowed=False,
            **({'allocation_authorization':window} if r.controls.pod_create_seconds is not None else {}))

    def admission_claim(self):
        value=self.identity()
        inner=dict(schema='harbor-c3-agent-admission-claim-v1',job=dict(scope=SCOPE,admission=self.admission.data,
            agent_job_sha256=digest(value)),allow_models=True,
            **({'allocation_authorization':value['allocation_authorization']} if 'allocation_authorization' in value else {}))
        approval=dict(schema='harbor-artifact-launch-approval-v1',launch_sha256=digest(inner),purpose=PURPOSE,
            scope=SCOPE,allow_models=True,not_before=self.not_before,expires_at=self.expires_at)
        return inner,approval

    def audit_directories(self,root):
        root=_root(root);r=self.request
        first=tuple(root/'development/native/roles'/role/'backend' for role in r.stage_ids)
        if r.context.mode=='replay':return (*first,root/'final/session/native/roles/replay/backend')
        if r.context.mode=='policy':return (*first,*(root/'final/sessions'/case/'native/roles'/role/'backend'
            for case in r.binding.case_ids for role in ('policy','final_simulator')))
        return first

    async def run(self,*,directory,launch_check):
        from .c3_agent_backend import NativeC3AgentBackend
        from .c3_agent_controller import C3AgentController
        from .scheduling import PodCreationBudget
        from .c3_modes import run_online,read_native_reports,_fail
        if self._bound or not callable(launch_check):raise ContractError('Single fresh native agent run required')
        identity=self.identity();directory=_root(directory)
        if directory.exists():raise ContractError('Native agent requires a fresh result directory')
        def check():
            result=launch_check()
            if result is False or inspect.isawaitable(result):
                if inspect.iscoroutine(result):result.close()
                raise ContractError('Native agent requires a synchronous live independent parent check')
            if self.identity()!=identity:raise ContractError('Native agent immutable launch identity changed')
        check();self._bound=True
        budget=PodCreationBudget(self.scheduling,ledger_path=directory/'pod-creation-budget.json')
        backend=NativeC3AgentBackend(self,launch_check=check,creation_budget=budget)
        controller=None;harness_finished=False
        async def drive(session):
            nonlocal controller,harness_finished
            root=directory/'harness';root.mkdir()
            controller=C3AgentController(self,session,root)
            # Original task prose remains in its bound public files, read through
            # the same guest tools as the SDK and observations.
            instruction=('Read /public/TASK.md, /public/INTERFACE.md, /public/AGENT_INSTRUCTIONS.md '
                'and /public/EVALUATION.md first. Work through the public SDK in the isolated guest. '
                'Use get_time for the fixed deadline. Finish with the explicit submit tool as described.')
            try:
                await self.harness.run(controller,instruction,root,controller.initial_notices())
                if not controller.accepted_event.is_set():raise ContractError('Native harness ended without explicit completion')
                harness_finished=True
                return dict(reason='finish')
            finally:_write(root/'controller.json',controller.receipt())
        if self.mode=='online':
            handoff=await run_online(self.request,drive,admission=self.admission,backend=backend,
                directory=directory/'development')
            projection=self.adapter().decode(handoff)
            records=[dict(receipt=handoff.verify(),receipt_sha256=handoff.receipt_sha256,
                directory=str(handoff.directory),reports=read_native_reports(handoff))]
            continuation=None
        else:
            session=C3Session(self.request,admission=self.admission,backend=backend,directory=directory/'development')
            task=None
            try:
                await session.prepare();await session.activate(session.new_clock())
                task=asyncio.create_task(drive(session));session.register_local_task(task)
                await session._bounded(task,session.remaining())
                if controller.frozen is None:raise ContractError('Native program mode ended without actual freeze')
                frozen=controller.frozen;a=self.adapter()
                if self.request.context.mode=='replay':
                    provisional=await a.release_to_replay(session,frozen);released=provisional.development
                else:released=await a.release_development(session,frozen)
                from .c3_agent_continuation import NativeC3Continuation,authenticate_release
                release=authenticate_release(self,session,frozen,released)
                if self.request.context.mode=='replay':requests=(replace(provisional,development=release),)
                else:requests=a.policy_requests(frozen,release,self.controls)
                continuation=NativeC3Continuation(self,session,frozen,release,requests,budget,backend.queue_left)
                from .c3_native_backend import NativeC3BackendFactory,NativeC3Admission
                from .c3_job import C3Job
                factory=NativeC3BackendFactory(requests,self.runtime,scheduling=self.scheduling,frozen=frozen,
                    source_inventory=self.source_inventory,continuation=continuation)
                final=C3Job(requests,NativeC3Admission(factory,not_before=self.not_before,expires_at=self.expires_at),
                    factory,factory.driver,frozen,scope=SCOPE,decoder=factory.decode)
                result=await final.run(directory=directory/'final',launch_check=check)
                records=result['handoffs'];projection=result['task_projection']['result']
            except BaseException as exc:
                return await _fail(session,exc)
        if self.identity()!=identity:raise ContractError('Native agent changed before report publication')
        report=dict(schema='harbor-c3-agent-result-v1',job_sha256=digest(identity),scope=SCOPE,
            production_transport=True,allow_models=True,primary_score=None,qualification_passed=False,
            cleanup_confirmed=True,harness=self.harness.identity(),harness_receipt=self.harness.last_receipt,
            protocol_completed=harness_finished,controller=None if controller is None else controller.receipt(),
            continuation=None if continuation is None else continuation.identity(),
            handoffs=records,task_projection=dict(scope=SCOPE,scientific_result=False,primary_score=None,result=projection))
        _write(directory/'report.json',report);return report


def configuration(job):
    """No credentials are read, copied or serialized; only existing route paths."""
    from .native_harness import ClaudeNativeHarness
    from .codex_harness import CodexNativeHarness
    from .hosted_harness import HostedDevelopmentHarness
    if type(job) is not NativeC3AgentJob:raise ContractError('Exact native agent Job required')
    identity=job.identity();h=job.harness;r=job.request
    if type(h) is ClaudeNativeHarness:
        kind='claude';fields=dict(binary=str(h.binary),executable_sha256=h.executable_sha256,model=h.model,route=h.route)
        if h.credential_file is not None:
            fields['credential_file']=str(h.credential_file)
    elif type(h) is CodexNativeHarness:
        kind='codex';fields=dict(binary=str(h.binary),executable_sha256=h.executable_sha256,model=h.model,route=h.route,
            reasoning_effort=h.reasoning_effort,credential_file=str(h.credential_file))
        if h.credential_key!='OPENAI_API_KEY':
            fields['credential_key']=h.credential_key
    elif type(h) is HostedDevelopmentHarness:
        kind='hosted';fields=dict(provider=h.route,model=h.requested_model,reasoning_effort=h.reasoning_effort,
            credential_file=str(h.credential_file))
    else:raise ContractError('Exact existing harness required')
    value = dict(schema='harbor-c3-agent-config-v1',task_id=r.binding.task_id,package_root=str(_root(r.package_root)),
        binding_sha256=r.binding.sha256,context_sha256=r.context.sha256,runtime=identity['runtime'],
        controls=r.controls.to_dict(),scheduling=job.scheduling.data,source_inventory=job.source_inventory,
        harness=dict(kind=kind,arguments=fields),admission=dict(not_before=job.not_before,expires_at=job.expires_at),
        job_sha256=digest(identity))
    descriptor = getattr(job, '_published_release', None)
    if descriptor is not None:
        from .published_release import consume_config
        value['published_release'] = dict(descriptor)
        consume_config(value)
    return value


def from_configuration(config):
    return _from_configuration(config, check_identity=True)


def prepare_published_configuration(descriptor, dynamic_config):
    """Bind fresh per-run inputs and compute their identity without running a job."""
    from .published_release import bind_run
    if 'job_sha256' in dynamic_config:
        raise ContractError('Published preparation computes a new job identity')
    config = bind_run(descriptor, dynamic_config)
    if 'job_sha256' in config:
        raise ContractError('Run job identity cannot be a published static field')
    return configuration(_from_configuration(config, check_identity=False))


def _from_configuration(config, *, check_identity):
    import json
    from .published_release import consume_config
    from .c3_contract import C3ContractContext
    from .c3_native_backend import runtime_type_for
    from .lifecycle import TransferProtection
    from .pipeline import ControlLimits
    from .schema import TaskBinding
    from .registry import load_profiles
    from .scheduling import SchedulingScope
    descriptor = config.get('published_release') if isinstance(config, dict) else None
    config = consume_config(config)
    fields={'schema','task_id','package_root','binding_sha256','context_sha256','runtime','controls','scheduling',
        'source_inventory','harness','admission','job_sha256'}
    if not check_identity:
        fields.remove('job_sha256')
    if (not isinstance(config,dict) or set(config)!=fields or config['schema']!='harbor-c3-agent-config-v1'
            or set(config['admission'])!={'not_before','expires_at'} or set(config['harness'])!={'kind','arguments'}
            or set(config['runtime'])!={'directory','manifest_sha256'}):
        raise ContractError('Exact inert native agent configuration required')
    root=_root(config['package_root']);binding=TaskBinding.from_dict(json.loads((root/'binding.json').read_bytes()))
    context=C3ContractContext.from_dict(json.loads((root/'metadata/c3_context.json').read_bytes()))
    if (binding.task_id!=config['task_id'] or binding.sha256!=config['binding_sha256'] or context.sha256!=config['context_sha256']):
        raise ContractError('Native agent configured package identity changed')
    controls=dict(config['controls']);controls['transfer']=TransferProtection(**controls['transfer']);controls=ControlLimits(**controls)
    if binding.task_id.startswith('D7.'):
        from .tasks.d7_online import D7OnlineAdapter
        request=D7OnlineAdapter(binding,root,context).request(controls)
    elif binding.task_id.startswith('D8.'):
        from .tasks.d8_replay import D8ReplayAdapter
        request=D8ReplayAdapter(binding,load_profiles(revision='round7')[binding.task_id],root,context,repository=root).development_request(controls)
    else:
        from .tasks.d9_adapter import D9PolicyAdapter
        request=D9PolicyAdapter(binding,root,context,config['source_inventory']).development_request(controls)
    kind=config['harness']['kind'];arguments=config['harness']['arguments']
    from .native_harness import ClaudeNativeHarness
    from .codex_harness import CodexNativeHarness
    from .hosted_harness import HostedDevelopmentHarness
    classes={'claude':(ClaudeNativeHarness,{'binary','executable_sha256','model','route'}),
        'codex':(CodexNativeHarness,{'binary','executable_sha256','model','route','reasoning_effort','credential_file'}),
        'hosted':(HostedDevelopmentHarness,{'provider','model','reasoning_effort','credential_file'})}
    optional={'claude':{'credential_file'},'codex':{'credential_key'},'hosted':set()}
    if kind not in classes or set(arguments)-optional[kind]!=classes[kind][1]:raise ContractError('Exact native harness route identity required')
    harness=classes[kind][0](**arguments,allow_live=True)
    runtime=runtime_type_for(binding.task_id)(_root(config['runtime']['directory']),config['runtime']['manifest_sha256'])
    job=NativeC3AgentJob(request,runtime,harness,scheduling=SchedulingScope.from_dict(config['scheduling']),
        source_inventory=config['source_inventory'],**config['admission'])
    if check_identity and digest(job.identity())!=config['job_sha256']:raise ContractError('Native agent configured identity changed')
    if descriptor is not None:
        job._published_release = dict(descriptor)
    return job
