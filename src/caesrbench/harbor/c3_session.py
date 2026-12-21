"""C3 recording-only resource/session protocol; no production transport fallback.

The task gateway, scientific action loop, TLS/mailbox and native sandbox remain
their existing authorities. This controller specifies their injection boundary.
Recording acknowledgements are protocol tests, never isolation qualification.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import inspect
from pathlib import Path
import time
from typing import Mapping, Protocol
import uuid

from .artifact_data import StageDataPlan, plan_data
from .budgets import Deadline
from .lifecycle import AcceptedArtifact
from .pipeline import ControlLimits, ReleasedDevelopment
from .schema import ContractError, TaskBinding, TaskProfile, canonical_bytes, digest, positive


def _write(path, value):
    from .diagnostic_controller import _write_json
    _write_json(path, value)


def _root(path):
    path = Path(path).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('C3 controller paths require unlinked trusted ancestors')
    return path


@dataclass(frozen=True)
class C3SessionRequest:
    binding: TaskBinding
    profile: TaskProfile
    package_root: Path
    context: object
    mode: str
    case_id: str
    controls: ControlLimits
    input_plans: Mapping[str, StageDataPlan] = field(default_factory=dict)
    accepted: AcceptedArtifact | None = None
    development: ReleasedDevelopment | None = None
    summary_seconds: int = 120

    @property
    def stage_ids(self):
        if self.mode == 'replay': return ('replay',)
        if self.mode == 'policy': return ('policy','final_simulator')
        return ('development','development_simulator')

    @property
    def active_seconds(self):
        return 3600 if self.mode in ('online','development') else 1200

    @property
    def resources(self):
        stages = {s.stage_id:s for s in self.profile.stages}
        return {name:stages[name].data['resources'] for name in self.stage_ids}

    @property
    def peak(self):
        rows = list(self.resources.values())
        return {key:sum(row[key] for row in rows) for key in
                ('cpu_request','cpu_limit','memory_request_mib','memory_limit_mib','gpu_count','workspace_mib','runtime_mib')}

    @property
    def identity(self):
        return dict(schema='harbor-c3-session-request-v1',binding_sha256=self.binding.sha256,
            profile_sha256=self.profile.sha256,context_sha256=self.context.sha256,
            mode=self.mode,case_id=self.case_id,active_seconds=self.active_seconds,
            summary_seconds=self.summary_seconds,
            controls=self.controls.to_dict(),resources=self.resources,peak=self.peak,
            input_plans={stage:plan_data(plan) for stage,plan in sorted(self.input_plans.items())},
            accepted_receipt_sha256=self.accepted.receipt_sha256 if self.accepted else None,
            development_sha256=digest(self.development.cleanup) if self.development else None)

    @property
    def sha256(self): return digest(self.identity)

    def verify(self):
        from .c3_contract import C3ContractContext
        if not isinstance(self.context,C3ContractContext) or not isinstance(self.controls,ControlLimits):
            raise ContractError('Explicit C3 contract context and finite controls required')
        positive(self.summary_seconds,'C3 summary seconds',integer=True)
        self.binding.validate_identity(self.profile)
        self.binding.verify(_root(self.package_root),self.profile)
        self.context.verify(profile=self.profile,binding=self.binding)
        family = self.binding.task_id[:2]
        expected = {'D7':'online','D8':'replay','D9':'policy'}.get(family)
        if self.context.mode != expected or self.mode not in (expected,'development'):
            raise ContractError('C3 mode differs from its bound task contract')
        if family == 'D7' and self.mode != 'online': raise ContractError('D7 has one live online episode')
        # C3ContractContext authenticates each task's original private names;
        # D9.2/.5 use hidden_*, D9.4 uses test_*. Never rename them to D9.1's.
        cases = ('live_episode',) if family=='D7' else ('fixed_scene',) if family=='D8' else self.binding.case_ids
        if self.binding.case_ids != cases or self.case_id not in cases:
            raise ContractError('C3 requires the complete original ordered case set')
        if self.mode=='development' and family=='D9' and self.case_id not in cases[:3]:
            raise ContractError('Private policy cases are unavailable during development')
        expected_resource = dict(cpu_request=16,cpu_limit=16,memory_request_mib=32768,
            memory_limit_mib=32768,gpu_count=1,gpu_types=['H100 80GB'],workspace_mib=65536,runtime_mib=24576)
        stages = {s.stage_id:s for s in self.profile.stages}
        for stage in self.stage_ids:
            if self.resources[stage] != expected_resource or stages[stage].data['active_seconds'] != self.active_seconds:
                raise ContractError('C3 role requires its exact target resource and activity budget')
        if self.mode in ('online','development'):
            if self.accepted is not None or self.development is not None:
                raise ContractError('Live development does not take a fabricated accepted artifact')
        else:
            if not isinstance(self.accepted,AcceptedArtifact) or not isinstance(self.development,ReleasedDevelopment):
                raise ContractError('Final C3 evaluation requires frozen acceptance and released development')
            receipt = self.accepted.verify()
            if (receipt['task_id'],receipt['profile_sha256'],receipt['binding_sha256']) != (
                    self.binding.task_id,self.profile.sha256,self.binding.sha256):
                raise ContractError('Frozen candidate differs from the C3 binding')
            self.development.verify(self.binding,self.accepted)
        if not isinstance(self.input_plans,Mapping) or set(self.input_plans)-set(self.stage_ids):
            raise ContractError('C3 input plans must name only the current session roles')
        public = {f.path for f in self.binding.public_files}
        for stage,plan in self.input_plans.items():
            if not isinstance(plan,StageDataPlan): raise ContractError('Typed guest data plan required')
            allowed = set(self.binding.stage_inputs[stage])
            for item in plan.inputs:
                if item.source=='stage': raise ContractError('C3 sessions require explicit frozen inputs, not artifact stage aliases')
                if item.source=='accepted' and self.accepted is None: raise ContractError('No accepted input exists')
                if item.source=='static' and (item.path not in allowed or
                        (stage in ('development','policy') and item.path not in public)):
                    raise ContractError('C3 guest projection would expose unbound or private control data')
        canonical_bytes(self.identity)


class C3Admission:
    """Finite, single-use, serial recording admission. Not a native launch permit."""
    def __init__(self, requests, *, backend_id, not_before, expires_at, purpose):
        requests = tuple(requests)
        if not requests or not backend_id or not isinstance(purpose,str) or not purpose:
            raise ContractError('Explicit finite C3 recording purpose and backend required')
        positive(not_before,'not_before',zero=True);positive(expires_at,'expires_at')
        if expires_at<=not_before: raise ContractError('Finite C3 admission window required')
        for request in requests: request.verify()
        if len({r.sha256 for r in requests})!=len(requests) or len({r.binding.sha256 for r in requests})!=1:
            raise ContractError('Unique requests for one exact C3 binding required')
        self._data = canonical_bytes(dict(schema='harbor-c3-recording-admission-v1',
            scope='model_free_recording',backend_id=backend_id,purpose=purpose,
            requests=[r.sha256 for r in requests],binding_sha256=requests[0].binding.sha256,
            not_before=not_before,expires_at=expires_at,case_chain_slots=1,
            acknowledged_blockers=list(requests[0].profile.blockers()))).decode()
        self._used=set();self._active=None

    @property
    def data(self):
        import json
        return json.loads(self._data)

    @property
    def sha256(self): return digest(self.data)

    def check(self, request, backend_id, *, now):
        d=self.data
        if (request.sha256 not in d['requests'] or backend_id!=d['backend_id']
                or not d['not_before']<=now<d['expires_at']):
            raise ContractError('C3 recording admission identity or finite window rejected')

    def claim(self, request, backend_id, *, now):
        self.check(request,backend_id,now=now)
        if self._active is not None or request.sha256 in self._used:
            raise ContractError('C3 admission forbids overlapping or repeated sessions')
        self._used.add(request.sha256);self._active=request.sha256

    def release(self, request):
        if self._active!=request.sha256: raise ContractError('C3 admission release differs from active session')
        self._active=None


@dataclass(frozen=True)
class C3Resource:
    role: str
    uid: str
    workload_uid: str
    worker: str
    workspace_id: str
    resources: dict
    inference_pool_excluded: bool

    def __post_init__(self):
        for value in (self.role,self.uid,self.workload_uid,self.worker,self.workspace_id):
            if not isinstance(value,str) or not value: raise ContractError('Explicit C3 resource identity required')
        canonical_bytes(asdict(self))


@dataclass(frozen=True)
class C3ActiveClock:
    session_id: str
    request_sha256: str
    clock_id: str
    started: float
    deadline: Deadline
    issued_unix: float
    expires_unix: float

    @property
    def wire(self):
        # Host monotonic coordinates must never be compared across machines.
        return dict(session_id=self.session_id,request_sha256=self.request_sha256,clock_id=self.clock_id,
            issued_unix=self.issued_unix,expires_unix=self.expires_unix,
            active_seconds=self.deadline.end-self.started)


class C3RecordingBackend(Protocol):
    recording_only: bool
    backend_id: str
    async def allocate(self, request: C3SessionRequest, session_id: str) -> tuple[C3Resource,...]: ...
    def owned_resources(self) -> tuple[C3Resource,...]: ...
    async def prepare(self, request: C3SessionRequest) -> dict: ...
    async def activate(self, clock: dict) -> dict: ...
    async def execute(self, argv, seconds: float) -> dict: ...
    async def status(self) -> dict: ...
    async def finalize(self, reason: str) -> dict: ...
    async def collect(self, destination: Path) -> dict: ...
    async def close(self) -> dict: ...


class RecordingC3Backend:
    """Callable protocol example. Supplied reports are fixtures, never simulation.

    It executes no command and creates no process, Pod, renderer, or model.
    Resource identifiers deliberately carry a ``recording-`` prefix.
    """
    recording_only=True
    backend_id='harbor-c3-explicit-recording-v1'

    def __init__(self, *, reports=None):
        import json
        self.reports=json.loads(canonical_bytes(reports or {}))
        self.events=[];self._owned=();self.ended=False;self.reason=None;self.last_complete_action=None

    async def allocate(self, request, session_id):
        self.request,self.session_id=request,session_id
        self.events.append('allocate')
        self._owned=tuple(C3Resource(role,'recording-pod-'+uuid.uuid4().hex,
            'recording-workload-'+uuid.uuid4().hex,'recording-worker-'+str(i),
            'recording-workspace-'+uuid.uuid4().hex,request.resources[role],True)
            for i,role in enumerate(request.stage_ids))
        return self._owned

    def owned_resources(self): return self._owned

    async def prepare(self, request):
        self.events.append('prepare')
        return dict(ready=True,actions_enabled=False,context_sha256=request.context.sha256)

    async def activate(self, clock):
        self.events.append('activate');self.active_clock=dict(clock)
        return dict(activated=True,clock_sha256=digest(clock),context_sha256=self.request.context.sha256)

    async def execute(self, argv, seconds):
        self.events.append(('recorded_command',list(argv),seconds))
        return dict(recording_only=True,executed=False,argv=list(argv),seconds=seconds)

    def finish(self, reason='finish', *, last_complete_action=None):
        self.ended=True;self.reason=reason;self.last_complete_action=last_complete_action

    async def status(self):
        return dict(session_id=self.session_id,context_sha256=self.request.context.sha256,
            ended=self.ended,valid=True,reason=self.reason,last_complete_action=self.last_complete_action)

    async def finalize(self, reason):
        self.events.append('finalize')
        if not self.ended:self.finish(reason,last_complete_action=self.last_complete_action)
        return dict(session_id=self.session_id,context_sha256=self.request.context.sha256,
            terminal=True,writers_stopped=True,reason=self.reason,last_complete_action=self.last_complete_action)

    async def collect(self, destination):
        from .schema import relative_path
        self.events.append('collect');destination.mkdir(parents=True)
        for name,value in self.reports.items():
            relative_path(name)
            path=destination/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(canonical_bytes(value)+b'\n')
        return dict(recording_only=True,session_id=self.session_id,context_sha256=self.request.context.sha256,
            last_complete_action=self.last_complete_action,files=sorted(self.reports))

    def record_native_report(self, name, report):
        import json
        from .schema import relative_path
        relative_path(name)
        self.reports[name]=json.loads(canonical_bytes(report))

    async def close(self):
        self.events.append('close')
        return dict(all_owned_accounted=True,resources=[dict(uid=r.uid,workload_uid=r.workload_uid,
            resource_deleted=True,workload_deleted=True,processes_stopped=True) for r in self._owned])


class C3Session:
    def __init__(self, request, *, admission, backend, directory, clock=time.monotonic, wall_clock=time.time):
        if not isinstance(request,C3SessionRequest) or not isinstance(admission,C3Admission):
            raise ContractError('Typed C3 request and recording admission required')
        native=False
        if backend is None or getattr(backend,'recording_only',None) is not True:
            from .c3_native_backend import NativeC3Backend,NativeC3Admission
            from .c3_agent_backend import NativeC3AgentBackend
            from .c3_agent_job import NativeC3AgentAdmission
            exact_final=type(backend) is NativeC3Backend and type(admission) is NativeC3Admission
            exact_agent=type(backend) is NativeC3AgentBackend and type(admission) is NativeC3AgentAdmission
            if not (exact_final or exact_agent):
                raise ContractError('Production C3 transport and independent pair cleanup are not wired')
            if clock is not time.monotonic or wall_clock is not time.time:
                raise ContractError('Native C3 session requires actual controller clocks')
            native=True
        for name in ('allocate','owned_resources','prepare','activate','execute','status','finalize','collect','close'):
            if not callable(getattr(backend,name,None)): raise ContractError('Incomplete C3 recording protocol: '+name)
        request.verify();admission.check(request,backend.backend_id,now=wall_clock())
        self.request,self.admission,self.backend=request,admission,backend
        self.scope='cluster_diagnostic' if native else 'model_free_recording'
        self.production_transport=native
        self.directory=_root(directory)
        if self.directory.exists(): raise ContractError('C3 session requires a new controller directory')
        self.directory.mkdir(parents=True)
        self.clock,self.wall_clock=clock,wall_clock
        self._request_sha=request.sha256
        self.session_id=uuid.uuid4().hex
        self.state='new';self.active_clock=None;self._issued_clock=None;self._issued_clock_sha=None
        self.owned={};self.cleanup=None;self._claimed=False;self._local_tasks=set()
        self._close_task=None;self._action_lock=asyncio.Lock();self._close_lock=asyncio.Lock()
        if native:backend.bind_session(self,admission)
        _write(self.directory/'request.json',dict(identity=request.identity,admission_sha256=admission.sha256,
            session_id=self.session_id,scope=self.scope,production_transport=self.production_transport))

    async def _bounded(self, operation, seconds):
        try:
            if type(seconds) in (int,float) and seconds<=0:raise TimeoutError('C3 activity deadline expired')
            positive(seconds,'C3 phase allowance')
        except BaseException:
            if inspect.iscoroutine(operation):operation.close()
            raise
        end=self.clock()+seconds
        async with asyncio.timeout(seconds): value=await operation
        if self.clock()>=end: raise TimeoutError('C3 phase completed after its original deadline')
        return value

    def _snapshot(self):
        import json
        values=tuple(self.backend.owned_resources())
        for resource in values:
            if not isinstance(resource,C3Resource): raise ContractError('Trusted typed C3 resource identity required')
            old=self.owned.get(resource.uid)
            if old is not None and old!=resource: raise ContractError('C3 resource identity changed')
            self.owned[resource.uid]=C3Resource(**json.loads(canonical_bytes(asdict(resource))))
        return values

    def verify_inputs(self):
        self.request.verify()
        if self.request.sha256!=self._request_sha: raise ContractError('C3 session inputs changed after admission')

    async def prepare(self):
        if self.state!='new': raise ContractError('C3 preparation may run only once')
        self.state='preparing'
        try:
            self.verify_inputs()
            self.admission.claim(self.request,self.backend.backend_id,now=self.wall_clock());self._claimed=True
            if self.request.controls.pod_create_seconds is None:
                allocated=await self._bounded(self.backend.allocate(self.request,self.session_id),self.request.controls.queue_seconds)
            else:
                from caesrbench.runtime.allocation_timing import allocation_scope
                async with allocation_scope(self.request.controls,clock=self.clock):
                    allocated=await self.backend.allocate(self.request,self.session_id)
            owned=self._snapshot()
            if tuple(allocated)!=owned or len(owned)!=len(self.request.stage_ids):
                raise ContractError('C3 allocation does not cover its complete peak')
            if ({r.role for r in owned}!=set(self.request.stage_ids)
                    or len({r.uid for r in owned})!=len(owned)
                    or len({r.workload_uid for r in owned})!=len(owned)
                    or len({r.workspace_id for r in owned})!=len(owned)
                    or len({r.worker for r in owned})!=len(owned)
                    or any(r.resources!=self.request.resources[r.role] or r.inference_pool_excluded is not True for r in owned)):
                raise ContractError('C3 roles/resources must be distinct, fully provisioned and outside inference workers')
            prepared=await self._bounded(self.backend.prepare(self.request),self.request.controls.setup_seconds)
            if (prepared.get('ready') is not True or prepared.get('actions_enabled') is not False
                    or prepared.get('context_sha256')!=self.request.context.sha256):
                raise ContractError('C3 prepare must attest readiness without activating actions')
            self.verify_inputs();self.state='prepared';self.prepared_at=self.clock()
            _write(self.directory/'prepared.json',dict(session_id=self.session_id,resources=[asdict(r) for r in owned],
                peak=self.request.peak,ready=True,actions_enabled=False,scope=self.scope))
            return prepared
        except BaseException:
            self.state='failed'
            await self.close()
            raise

    def new_clock(self):
        if self.state!='prepared' or self.active_clock is not None or self._issued_clock is not None:
            raise ContractError('C3 clock starts only at prepared readiness')
        now,wall=self.clock(),self.wall_clock()
        self._issued_clock=C3ActiveClock(self.session_id,self.request.sha256,uuid.uuid4().hex,now,
            Deadline.start(self.request.active_seconds,now=now),wall,wall+self.request.active_seconds)
        self._issued_clock_sha=digest(self._issued_clock.wire)
        return self._issued_clock

    async def activate(self, active_clock):
        if self.state!='prepared' or self.active_clock is not None:
            raise ContractError('A C3 session cannot activate twice or recover an unknown activation')
        if (not isinstance(active_clock,C3ActiveClock) or active_clock is not self._issued_clock
                or digest(active_clock.wire)!=self._issued_clock_sha or active_clock.session_id!=self.session_id
                or active_clock.request_sha256!=self.request.sha256
                or active_clock.started<self.prepared_at or active_clock.started>self.clock()
                or active_clock.deadline.end-active_clock.started!=self.request.active_seconds
                or active_clock.expires_unix-active_clock.issued_unix!=self.request.active_seconds):
            raise ContractError('C3 activation requires the one unchanged session-owned clock')
        self.active_clock=active_clock;self.state='activating'
        try:
            self.verify_inputs()
            self.admission.check(self.request,self.backend.backend_id,now=self.wall_clock())
            ack=await self._bounded(self.backend.activate(active_clock.wire),self.remaining())
            if ack!=dict(activated=True,clock_sha256=digest(active_clock.wire),context_sha256=self.request.context.sha256):
                raise ContractError('C3 activation identity or remote deadline acknowledgement is unknown')
            self.state='active'
            if self.request.mode in ('online','development'):
                from caesrbench.runtime.agent_time import AgentTimeBudget
                self.agent_time=AgentTimeBudget(3600,deadline=active_clock.deadline.end,
                    clock=self.clock,submission=self.request.mode!='online')
            _write(self.directory/'activated.json',dict(clock=active_clock.wire,ack=ack))
            return ack
        except BaseException:
            self.state='failed';await self.close();raise

    def remaining(self):
        if self.active_clock is None: raise ContractError('C3 activity clock has not started')
        return self.active_clock.deadline.remaining(now=self.clock())

    def get_time(self):
        return dict(remaining_seconds=self.remaining(),clock_id=self.active_clock.clock_id,
            deadline_utc_unix=self.active_clock.expires_unix)

    def time_context(self):
        """Caller consumes/delivers these original AgentTimeBudget notices.

        This API owns no model or notification loop. Calls never renew time.
        """
        if self.request.mode not in ('online','development') or self.active_clock is None:
            raise ContractError('Development timing notices require an active development clock')
        return self.agent_time.context()

    async def execute(self, argv, seconds=None):
        async with self._action_lock:
            if self.state!='active': raise ContractError('C3 session no longer accepts actions')
            self.verify_inputs()
            if not isinstance(argv,(tuple,list)) or not argv or any(not isinstance(v,str) or not v for v in argv):
                raise ContractError('Explicit guest command required')
            limit=self.remaining() if seconds is None else min(seconds,self.remaining())
            if limit<=0:raise TimeoutError('C3 activity deadline expired')
            operation=asyncio.create_task(self.backend.execute(tuple(argv),limit))
            self.register_local_task(operation)
            # The native agent command supervisor enforces limit itself and
            # already owns ten seconds of stopped-result transport grace. The
            # outer wait must allow that proof, within the original activity end.
            from .c3_agent_backend import NativeC3AgentBackend
            wait_limit=(min(self.remaining(),limit+min(10,self.request.controls.cleanup_seconds))
                if type(self.backend) is NativeC3AgentBackend else limit)
            result=await self._bounded(operation,wait_limit)
            if self.state not in ('active','terminal'):
                raise ContractError('C3 command finished after action admission closed')
            return result

    def register_local_task(self, task):
        if not isinstance(task,asyncio.Task) or self.state!='active':
            raise ContractError('Only an active session may register its owned local operation')
        self._local_tasks.add(task)

    async def status(self):
        if self.state!='active': raise ContractError('C3 status requires an active session')
        value=await self._bounded(self.backend.status(),min(self.remaining(),self.request.controls.transfer_seconds))
        if (not isinstance(value,dict) or type(value.get('ended')) is not bool
                or value.get('session_id')!=self.session_id or value.get('context_sha256')!=self.request.context.sha256):
            raise ContractError('C3 terminal status identity missing')
        if value['ended']: self.state='terminal'
        return value

    async def online_status(self): return await self.status()

    async def finalize(self, reason):
        if self.state not in ('active','terminal'): raise ContractError('C3 finalization has no active episode')
        self.state='finalizing'
        value=await self._bounded(self.backend.finalize(reason),self.request.controls.transfer_seconds)
        if (value.get('session_id')!=self.session_id or value.get('context_sha256')!=self.request.context.sha256
                or value.get('writers_stopped') is not True or value.get('terminal') is not True):
            raise ContractError('C3 finalization and writer termination are unconfirmed')
        self.state='finalized';self.terminal=value
        _write(self.directory/'terminal.json',value)
        return value

    async def collect(self, destination):
        if self.state!='finalized': raise ContractError('Collect only a finalized C3 episode')
        result=await self._bounded(self.backend.collect(_root(destination)),self.request.controls.transfer_seconds)
        self.verify_inputs()
        return result

    async def close(self):
        async with self._close_lock:
            return await self._close_once()

    async def _close_once(self):
        if self.cleanup is not None: return self.cleanup
        self.state='closing'  # Shut action admission before the first await.
        error=None
        try:self._snapshot()
        except BaseException as exc:error=exc
        if self._close_task is None:
            self._close_task=asyncio.create_task(self.backend.close())
            self._cleanup_end=time.monotonic()+self.request.controls.cleanup_seconds
        cancelled=None
        value=None
        try:
            while not self._close_task.done():
                remaining=self._cleanup_end-time.monotonic()
                if remaining<=0: raise TimeoutError('C3 cleanup deadline exhausted')
                try:await asyncio.wait_for(asyncio.shield(self._close_task),remaining)
                except asyncio.CancelledError as exc:cancelled=exc
            value=self._close_task.result()
            if time.monotonic()>=self._cleanup_end: raise TimeoutError('C3 cleanup returned late')
            rows=value.get('resources',[]) if isinstance(value,dict) else []
            if (error is not None or len(rows)!=len(self.owned) or {r.get('uid') for r in rows}!=set(self.owned)
                    or any(r.get('workload_uid')!=self.owned[r['uid']].workload_uid
                           or any(r.get(k) is not True for k in ('processes_stopped','resource_deleted','workload_deleted')) for r in rows)
                    or not isinstance(value,dict) or value.get('all_owned_accounted') is not True):
                raise ContractError('Every owned C3 resource and Workload must be released')
            confirmed=True
        except BaseException as exc:
            error=exc;confirmed=False
        # A cancel request is not termination. Recording backends have no
        # independent kill boundary, so retain/join each exact owned task. A
        # hostile coroutine can keep this pending; production remains disabled.
        tasks={self._close_task,*self._local_tasks}
        current=asyncio.current_task()
        if current in tasks:
            error=ContractError('An owned operation cannot attest its own termination')
            confirmed=False;tasks.remove(current)
        for task in tasks:
            if not task.done() and not task.cancelling():task.cancel()
        pending={task for task in tasks if not task.done()}
        while pending and time.monotonic()<self._cleanup_end:
            try:
                _,pending=await asyncio.wait(pending,timeout=max(0.,self._cleanup_end-time.monotonic()))
            except asyncio.CancelledError as exc:cancelled=exc
        pending_receipt_error=None
        if pending:
            error=TimeoutError('C3 owned tasks exceeded the original cleanup deadline');confirmed=False
            pending_path=self.directory/'cleanup-pending.json'
            try:
                if not pending_path.exists():
                    _write(pending_path,dict(cleanup_confirmed=False,local_tasks_terminated=False,
                        pending_task_count=len(pending),production_transport=self.production_transport,session_id=self.session_id))
            except OSError as receipt_error:
                # A failed audit write cannot detach an owned live operation.
                pending_receipt_error=type(receipt_error).__name__
            while pending:
                task=next(iter(pending))
                try:await asyncio.shield(task)
                except asyncio.CancelledError as exc:
                    if not task.done():cancelled=exc
                except BaseException:pass
                pending={t for t in pending if not t.done()}
            _write(self.directory/'cleanup-drained.json',dict(local_tasks_terminated=True,
                cleanup_confirmed=False,original_cleanup_deadline_exhausted=True))
        for task in tasks:
            if task.done() and not task.cancelled():task.exception()
        self.cleanup=dict(cleanup_confirmed=confirmed,resources=value,scope=self.scope,
            session_id=self.session_id,backend_task_done=self._close_task.done(),
            local_tasks_terminated=all(task.done() for task in self._local_tasks),
            pending_receipt_error_type=pending_receipt_error,
            error_type=type(error).__name__ if error else None)
        self.state='closed' if confirmed else 'cleanup_unknown'
        _write(self.directory/'cleanup.json',self.cleanup)
        if confirmed and self._claimed:self.admission.release(self.request)
        if cancelled is not None:raise cancelled
        return self.cleanup
