"""One synchronous D54 Job verification, never a runtime or process cache.

Only trusted controller code uses this witness. The first check hashes the full
original installation. It may then feed the same call's scope/import verifiers;
there is no await, filesystem-output reuse, or persisted verification result.
An event-loop turn, exit, reentry, changed object or changed nested identity
invalidates the witness. Every new call performs the full verification again.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import fields
import json
import threading
from .schema import ContractError,canonical_bytes,FileIdentity,TaskBinding,digest

_SEAL=object()
_factory_call=ContextVar('d54_synchronous_factory_call',default=None)


def _task():
    try:return asyncio.current_task()
    except RuntimeError:return None


def _references(job):
    f=job.backend_factory
    # Include lifecycle/accepted/current-owner references too: none may be
    # replaced while a verification result is being reused synchronously.
    return (tuple((name,value) for name,value in sorted(vars(f).items())),
        tuple((field.name,getattr(job,field.name)) for field in fields(job)),
        tuple((name,getattr(f,name)) for name in ('verify','verify_job','_verify_job_structure','identity')))


def _same_references(before,after):
    for old,new in zip(before,after):
        if len(old)!=len(new):return False
        for (name,value),(other,current) in zip(old,new):
            if name!=other:return False
            if value is not current:
                # Freshly retrieved bound methods preserve exact receiver and
                # function, without permitting an equivalent foreign callable.
                from types import MethodType
                if not (type(value) is MethodType and type(current) is MethodType
                        and value.__self__ is current.__self__ and value.__func__ is current.__func__):return False
    return True


def _binding_state(binding):
    # Audit actual nested types/values instead of inferring deep immutability
    # from frozen=True or trusting TaskBinding's cached digest alone. These
    # tuples retain strings, not a reference to any mutable inventory member.
    from types import MappingProxyType
    if type(binding) is not TaskBinding:raise ContractError('Exact D54 task binding required')
    def identity(value):
        if type(value) is not FileIdentity or type(value.path) is not str or type(value.sha256) is not str:
            raise ContractError('D54 binding contains a mutable/foreign file identity')
        return (value.path,value.sha256)
    inventories=[]
    for name in ('public_files','private_files','runtime_files'):
        values=getattr(binding,name)
        if type(values) is not tuple:raise ContractError('D54 requires complete immutable file inventories')
        inventories.append(tuple(identity(value) for value in values))
    if (type(binding.entrypoints) is not MappingProxyType or type(binding.stage_inputs) is not MappingProxyType
            or type(binding.case_ids) is not tuple):raise ContractError('D54 binding mappings changed type')
    entrypoints=tuple(binding.entrypoints.items());stages=tuple(binding.stage_inputs.items())
    if (any(type(k) is not str or type(v) is not str for k,v in entrypoints)
            or any(type(k) is not str or type(v) is not tuple or any(type(p) is not str for p in v) for k,v in stages)
            or any(type(c) is not str for c in binding.case_ids)):
        raise ContractError('D54 binding nested state is mutable or substituted')
    scalars=tuple(getattr(binding,n) for n in ('task_id','profile_sha256','source_commit','schema_version','runtime_contract_version'))
    if any(type(value) is not str for value in scalars):raise ContractError('D54 binding scalar changed type')
    return (scalars,identity(binding.selector),identity(binding.release_manifest),tuple(inventories),
        entrypoints,stages,binding.case_ids)


def _structure(job):
    """Fresh canonical nested state; deliberately never calls Job.identity()."""
    f=job.backend_factory
    f._verify_job_structure(job)
    data=canonical_bytes(dict(factory=f.identity(),binding=f.binding.sha256,profile=f.profile.sha256,
        job_binding=job.binding.sha256,job_profile=job.profile.sha256,authorization=job.authorization,
        harness=job.harness.identity(),scope=job.scope,context=f.context.sha256,
        runtime=dict(directory=str(f.runtime.directory),receipt_sha256=f.runtime.receipt_sha256),
        inputs=dict(directory=str(f.inputs.directory),receipt_sha256=f.inputs.receipt_sha256),
        public=dict(directory=str(f.public.directory),receipt_sha256=f.public.receipt_sha256),
        instruction=dict(text=f.instruction.text,identity=f.instruction.identity),partition=f.partition.identity,
        scheduling=f.scheduling.data,stage=f.stage.data,case_ids=list(f.case_ids),
        creation_ledger=str(f.creation_ledger),supervision_root=str(f.supervision_root),
        factory_authorization=f.authorization,process_stop_seconds=f.process_stop_seconds,
        registered=[b.sha256 for b in f.registered.bindings()],
        accepted_receipt_sha=f._accepted_receipt_sha,release=f._release.decode() if f._release is not None else None))
    return data,_binding_state(f.binding)


class VerifiedJob:
    __slots__=('job','factory','_active','_thread','_task','_refs','_structure','_identity','_handle')
    def __init__(self,job,seal):
        from .development_run import DevelopmentJob
        from .d54_development_backend import D54DevelopmentFactory
        if seal is not _SEAL or type(job) is not DevelopmentJob or type(job.backend_factory) is not D54DevelopmentFactory:
            raise ContractError('Exact synchronous D54 Job verification required')
        self.job=job;self.factory=job.backend_factory;self._active=True
        self._thread=threading.get_ident();self._task=_task();self._handle=None
        if digest(job.binding.to_dict())!=job.binding.sha256:
            raise ContractError('D54 binding differs from its immutable digest')
        self._refs=_references(job);self._structure=_structure(job)
        if self._task is not None:
            self._handle=asyncio.get_running_loop().call_soon(self.close)
        try:
            # No caller-supplied prior identity or merely matching stat may
            # establish the witness. This is the complete original byte check.
            self._identity=canonical_bytes(job.check())
            self.check()
        except BaseException:
            self.close();raise

    @property
    def identity(self):
        self.check()
        return json.loads(self._identity)

    def check(self,*,job=None,factory=None):
        try:
            valid=(type(self) is VerifiedJob and self._active and threading.get_ident()==self._thread
                and _task() is self._task and (job is None or job is self.job)
                and (factory is None or factory is self.factory)
                and self.job.backend_factory is self.factory
                and _same_references(self._refs,_references(self.job))
                and _structure(self.job)==self._structure)
        except BaseException:
            self.close();raise
        if not valid:
            self.close()
            raise ContractError('D54 synchronous Job verification changed or expired')

    def close(self):
        self._active=False
        if self._handle is not None:self._handle.cancel();self._handle=None


@contextmanager
def verified_job(job):
    witness=VerifiedJob(job,_SEAL)
    try:
        yield witness
        witness.check()
    finally:witness.close()


def _reuse_factory_check(factory):
    """Only the already verified, unchanged prefix of this task's call."""
    witness=_factory_call.get()
    if (witness is None or not witness._active or witness.factory is not factory
            or witness._thread!=threading.get_ident() or witness._task is not _task()):
        return False
    witness.check(factory=factory)
    return True


@contextmanager
def synchronous_factory_calls(job):
    """Deduplicate nested factory guards until the first event-loop turn.

    This scope may enclose an async tool call, but its witness cannot survive
    the first suspension: VerifiedJob schedules close with call_soon. Later
    guards therefore perform their original complete verification. Neither
    tool results nor live clocks/claims/acceptance are cached here.
    """
    witness=VerifiedJob(job,_SEAL)
    token=_factory_call.set(witness)
    try:yield
    finally:
        _factory_call.reset(token)
        witness.close()
