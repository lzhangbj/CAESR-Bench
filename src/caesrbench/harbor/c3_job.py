"""Source-pinned recording and exact native C3 jobs, separate from artifact jobs."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import inspect
import json
from pathlib import Path
from typing import Callable

from .artifact_backend import controller_code_identity
from .c3_modes import C3FrozenArtifact, read_native_reports, run_online, run_replay, run_policy_cases
from .c3_session import C3Admission, C3SessionRequest, _root, _write
from .schema import ContractError, canonical_bytes, digest

PURPOSE='bounded-c3-recording-verification'
SCOPE='model_free_recording'


def _callable_identity(value):
    if not callable(value): raise ContractError('Explicit trusted C3 callable required')
    target=value.__func__ if inspect.ismethod(value) else value if inspect.isfunction(value) or inspect.isclass(value) else type(value)
    source=inspect.getsourcefile(target)
    if not source: raise ContractError('C3 callable needs inspectable pinned source')
    path=_root(source)
    if not path.is_file(): raise ContractError('C3 callable source missing')
    return dict(module=target.__module__,qualname=target.__qualname__,path=str(path),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


@dataclass(frozen=True)
class C3Job:
    """A trusted provider constructs this without starting any session.

    Drivers consume the existing public mode APIs. They are trusted pinned
    controller code, never candidate-selected Python. No scientific decoder is
    inferred from task names and no recording report becomes a Harbor reward.
    """
    requests: tuple[C3SessionRequest,...]
    admission: C3Admission
    backend_factory: Callable
    driver: Callable
    frozen: C3FrozenArtifact | None = None
    scope: str = SCOPE
    allow_models: bool = False
    decoder: Callable | None = None

    def __post_init__(self):
        if self.allow_models is not False or self.scope not in (SCOPE,'cluster_diagnostic'):
            raise ContractError('C3 production and model-backed entry remain closed')
        if self.scope=='cluster_diagnostic':self._native_types()
        if not isinstance(self.requests,tuple) or not self.requests:
            raise ContractError('Explicit immutable C3 request sequence required')

    def _native_types(self):
        from .c3_native_backend import NativeC3Admission,NativeC3BackendFactory
        if (type(self.admission) is not NativeC3Admission or type(self.backend_factory) is not NativeC3BackendFactory
                or self.backend_factory.requests!=self.requests or self.backend_factory.frozen!=self.frozen
                or getattr(self.driver,'__self__',None) is not self.backend_factory
                or getattr(self.driver,'__func__',None) is not NativeC3BackendFactory.driver
                or getattr(self.decoder,'__self__',None) is not self.backend_factory
                or getattr(self.decoder,'__func__',None) is not NativeC3BackendFactory.decode):
            raise ContractError('Native C3Job requires exact factory/admission/task-owned driver and decoder')
        return self.backend_factory

    @property
    def mode(self): return self.requests[0].mode

    def identity(self):
        native=self.scope=='cluster_diagnostic'
        factory=self._native_types() if native else None
        if self.scope not in (SCOPE,'cluster_diagnostic') or self.allow_models is not False or not isinstance(self.admission,C3Admission):
            raise ContractError('Explicit model-free C3 admission required')
        first=self.requests[0]
        for r in self.requests:
            if not isinstance(r,C3SessionRequest): raise ContractError('Typed C3 session request required')
            r.verify()
            if (r.mode!=first.mode or r.binding!=first.binding or r.profile!=first.profile
                    or r.context!=first.context or r.package_root!=first.package_root
                    or r.controls!=first.controls or r.accepted!=first.accepted or r.development!=first.development):
                raise ContractError('C3 job must keep one exact original task/context/candidate')
        if self.mode not in ('online','replay','policy'):
            raise ContractError('C3 job only supports explicit terminal online/replay/policy modes')
        if tuple(r.case_id for r in self.requests)!=first.binding.case_ids or (
                len(self.requests)!=(6 if self.mode=='policy' else 1)):
            raise ContractError('C3 job requires its complete original ordered case set')
        if self.mode=='online':
            if self.frozen is not None or first.accepted is not None or first.development is not None:
                raise ContractError('Online C3 job never fabricates acceptance')
        else:
            if not isinstance(self.frozen,C3FrozenArtifact): raise ContractError('Native and shared frozen C3 identity required')
            for request in self.requests:self.frozen.verify(request)
        data=self.admission.data
        purpose='bounded-c3-native-job-diagnostic' if native else PURPOSE
        from .allocation_policy import c3_envelope,native_c3_envelope,validate_window
        window=native_c3_envelope(factory) if native else c3_envelope(self.requests)
        validate_window(data['not_before'],data['expires_at'],window['maximum_window_seconds'])
        if (data.get('scope')!=self.scope or data.get('purpose')!=purpose):
            raise ContractError('C3 entry requires its exact purpose and at most 24-hour window')
        if native:
            from .c3_native_backend import NativeC3Admission
            rebuilt=NativeC3Admission(factory,not_before=data['not_before'],expires_at=data['expires_at'])
        else:
            rebuilt=C3Admission(self.requests,backend_id=data['backend_id'],not_before=data['not_before'],
                expires_at=data['expires_at'],purpose=PURPOSE)
        if rebuilt.data!=data: raise ContractError('C3 admission differs from complete job requests')
        installation=controller_code_identity()
        value=dict(schema='harbor-c3-native-job-v1' if native else 'harbor-c3-job-v1',scope=self.scope,mode=self.mode,allow_models=False,
            production_transport=native,binding_sha256=first.binding.sha256,profile_sha256=first.profile.sha256,
            context_sha256=first.context.sha256,requests=[r.identity for r in self.requests],
            admission_sha256=self.admission.sha256,backend_id=data['backend_id'],
            accepted_receipt_sha256=first.accepted.receipt_sha256 if first.accepted else None,
            native_freeze_sha256=self.frozen.native_receipt.sha256 if self.frozen else None,
            controller_installation=dict(root=installation['root'],sha256=digest(installation)),
            backend_factory=_callable_identity(self.backend_factory),driver=_callable_identity(self.driver),
            decoder=_callable_identity(self.decoder) if self.decoder is not None else None,
            acknowledged_blockers=list(first.profile.blockers()),primary_score_allowed=False)
        if native:value['native_factory']=rebuilt.factory_identity
        return value

    def admission_claim(self):
        """Deterministic reservation namespace, independent of launch/config copies.

        This is an internal single-use reservation, not additional permission.
        The real external launch approval is validated and claimed separately.
        """
        self.identity()
        data=self.admission.data
        native=self.scope=='cluster_diagnostic'
        identity=dict(schema='harbor-c3-native-admission-claim-v1' if native else 'harbor-c3-admission-claim-v1',
            job=dict(scope=self.scope,admission=data),allow_models=False)
        approval=dict(schema='harbor-artifact-launch-approval-v1',launch_sha256=digest(identity),
            purpose='bounded-c3-native-job-diagnostic' if native else PURPOSE,scope=self.scope,allow_models=False,
            not_before=data['not_before'],expires_at=data['expires_at'])
        return identity,approval

    async def run(self, *, directory, launch_check):
        if not callable(launch_check): raise ContractError('C3 execution requires durable entry authorization')
        identity=self.identity();directory=_root(directory);native=self.scope=='cluster_diagnostic'
        if directory.exists(): raise ContractError('C3 execution requires a fresh result directory')
        def check():
            value=launch_check()
            if native and (value is False or inspect.isawaitable(value)):
                if inspect.iscoroutine(value):value.close()
                raise ContractError('Native C3Job needs a live synchronous durable launch check')
            if self.identity()!=identity: raise ContractError('C3 job or installation changed during execution')
        check()
        if native:self.backend_factory.bind_run(directory,check)
        used=[]
        def backend(request):
            check()
            result=self.backend_factory(request)
            if native:
                from .c3_native_backend import NativeC3Backend
                if type(result) is not NativeC3Backend or result.factory is not self.backend_factory:
                    raise ContractError('Native C3Job refuses an untyped/substituted backend')
            if (getattr(result,'recording_only',None) is not (not native)
                    or getattr(result,'backend_id',None)!=identity['backend_id']):
                raise ContractError('C3 backend differs from exact recording admission')
            if any(result is previous for previous in used): raise ContractError('C3 case backend cannot be reused')
            used.append(result)
            return result if native else _GuardedRecordingBackend(result,check)
        first=self.requests[0]
        if self.mode=='online':
            handoffs=(await run_online(first,self.driver,admission=self.admission,
                backend=backend(first),directory=directory/'session'),)
        elif self.mode=='replay':
            handoffs=(await run_replay(first,self.frozen,self.driver,admission=self.admission,
                backend=backend(first),directory=directory/'session'),)
        else:
            handoffs=await run_policy_cases(self.requests,self.frozen,self.driver,admission=self.admission,
                backend_factory=backend,directory=directory/'sessions')
        # An already-started activity may finish after the launch window. Recheck
        # bytes/cleanup here; do not invent a renewed allocation or activity clock.
        if self.identity()!=identity: raise ContractError('C3 job changed before report publication')
        records=[]
        for request,handoff in zip(self.requests,handoffs):
            row=handoff.verify()
            expected=dict(binding_sha256=request.binding.sha256,profile_sha256=request.profile.sha256,
                context_sha256=request.context.sha256,case_id=request.case_id,mode=request.mode,
                accepted_receipt_sha256=request.accepted.receipt_sha256 if request.accepted else None)
            if native:expected.update(scope=self.scope,production_transport=True)
            if any(row.get(k)!=v for k,v in expected.items()): raise ContractError('C3 mode handoff differs from job')
            records.append(dict(request_sha256=request.sha256,directory=str(handoff.directory),
                receipt_sha256=handoff.receipt_sha256,receipt=row,reports=read_native_reports(handoff)))
        if len(records)!=len(self.requests): raise ContractError('C3 job did not complete its original case set')
        projection=None
        if self.decoder is not None:
            # The task owner receives authenticated typed handoffs after every
            # case and cleanup check, never unauthenticated raw report paths.
            projection=self.decoder(self.requests,self.frozen,tuple(handoffs))
            if inspect.isawaitable(projection):
                if inspect.iscoroutine(projection):projection.close()
                raise ContractError('C3 task decoder must be synchronous')
            if not isinstance(projection,dict):raise ContractError('C3 task decoder must return a JSON object')
            canonical_bytes(projection)
            if self.identity()!=identity:raise ContractError('C3 decoder changed job identity')
            # Trusted decoders may read reports but cannot silently rewrite the
            # evidence subsequently published by this entry.
            for handoff,record in zip(handoffs,records):
                if handoff.verify()!=record['receipt'] or read_native_reports(handoff)!=record['reports']:
                    raise ContractError('C3 decoder changed authenticated evidence')
        report=dict(schema='harbor-c3-job-result-v1',job_sha256=digest(identity),mode=self.mode,
            scope=self.scope,production_transport=native,primary_score=None,qualification_passed=False,
            cleanup_confirmed=True,actual_model_calls=0,case_ids=[r.case_id for r in self.requests],
            handoffs=records,scientific_decoder=identity['decoder'] or 'not_inferred; native reports preserved for task-owned consumer',
            task_projection=None if projection is None else dict(scope=self.scope,scientific_result=False,
                primary_score=None,result=projection))
        _write(directory/'report.json',report)
        return report


class _GuardedRecordingBackend:
    """Existing mode protocol with allocation/activation checks, no new transport."""
    def __init__(self,backend,check):self.backend,self.check=backend,check
    def __getattr__(self,name):return getattr(self.backend,name)
    async def allocate(self,*args,**kwargs):
        self.check()
        return await self.backend.allocate(*args,**kwargs)
    async def activate(self,*args,**kwargs):
        self.check()
        return await self.backend.activate(*args,**kwargs)
