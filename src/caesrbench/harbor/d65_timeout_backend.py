"""Exact D65 timeout-only completion; all other CPU routes keep their default."""
import asyncio
import math
import time

from .c2_cpu_backend import CPUArtifactBackend
from .d65_native_command import D65CommandOwner
from .d65_timeout_worker import STOP_SECONDS,canonical,digest
from .pipeline import StageExecution
from .schema import ContractError


class D65CompletionBackend(CPUArtifactBackend):
    def __init__(self,request,factory):
        super().__init__(request,factory)
        self.owner=None;self.activity=None;self._outcome_bytes=None

    async def setup(self):
        result=await super().setup()
        self.owner=D65CommandOwner(self);await self.owner.prepare()
        return result

    def bind_activity_deadline(self,started,deadline):
        if self.owner is None or self.activity is not None:raise ContractError('D65 activity cannot be renewed')
        self.owner.bind(started,deadline);self.activity=(started,deadline)

    async def execute(self,seconds):
        if self.outcome is not None or self.owner is None or self.activity is None:
            raise ContractError('D65 requires one prepared execution')
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=1200:
            raise ContractError('D65 original activity changed')
        self._verify();result=await self.owner.execute()
        clean=result.get('cleanup_confirmed') is True
        evidence=dict(native=result,capture_failures={},data_sha256=self.request.data.sha256,
            runtime_manifest_sha256=self.runtime.manifest.sha256,capacity_preflight=self.capacity,
            scientific_capture_bytes=None,operational_transfer_bytes=self.transfer_bytes,qualification_passed=False)
        if self.owner.proof is not None:
            status='candidate_failed';evidence['d65_timeout']=self.owner.proof
        elif not clean or type(result.get('exit_code')) is not int:status='unknown'
        elif result.get('error'):status='infrastructure_error'
        elif result['exit_code']!=0:status='candidate_failed'
        else:
            left=self.activity[1]-time.monotonic()
            if left<=0:raise TimeoutError('D65 normal validation did not finish in activity')
            checked=await self.transport.validate_capture(self.request.invocation.expected_outputs,None,left)
            evidence['capture_validation']=checked
            if checked.get('valid') is True:status='completed'
            elif checked.get('valid') is False and checked.get('error'):
                status='candidate_failed';evidence['capture_failures'][self.request.case_id]=checked['error']
            else:raise ContractError('D65 original capture validation is uncertain')
        if status=='candidate_failed':evidence['capture_failures'].setdefault(self.request.case_id,'Submission execution failed')
        self.outcome=StageExecution(status,clean,evidence)
        self._outcome_bytes=canonical(dict(status=status,clean=clean,evidence=evidence))
        return self.outcome


def pipeline_timeout(backend, remaining, deadline):
    from .artifact import _AuthorizedBackend
    if type(backend) is _AuthorizedBackend and type(backend.backend) is D65CompletionBackend:
        return asyncio.timeout_at(deadline)
    return asyncio.timeout(remaining)


def bind_pipeline_timeout(backend,timeout,*,binding,profile,accepted,stage_id,case_id,started,deadline):
    """Called immediately inside the pipeline-created Timeout, before execute."""
    exact=_exact(backend,binding,profile,accepted,stage_id,case_id,started,deadline)
    if exact is None:return False
    exact.owner.bind_timeout(timeout,asyncio.current_task())
    return True


def _exact(backend,binding,profile,accepted,stage_id,case_id,started,deadline):
    from .artifact import _AuthorizedBackend
    from .c2_cpu_transport import CPUTransport
    from .d65_artifact_backend import D65ArtifactFactory
    from .d65_native_runtime import D65ArtifactRuntime
    if type(backend) is not _AuthorizedBackend or type(backend.backend) is not D65CompletionBackend:return None
    b=backend.backend;f=b.factory;r=b.request;o=b.owner
    if (type(f) is not D65ArtifactFactory or f.transport_factory is not None or type(o) is not D65CommandOwner
            or type(b.transport) is not CPUTransport or o.backend is not b or o.transport is not b.transport
            or o.factory is not f or o.request is not r or o.sandbox is not b.transport.sandbox
            or r.binding is not binding or f.binding is not binding or r.accepted is not accepted
            or r.profile.sha256!=profile.sha256 or f.profile.sha256!=profile.sha256 or binding.task_id!='D6.5'
            or stage_id!='execution' or r.invocation.stage_id!=stage_id or r.case_id!=case_id
            or b.activity!=(started,deadline) or o.clock!=(started,deadline) or deadline!=started+1200
            or type(f.runtime) is not D65ArtifactRuntime or o.runtime is not f.runtime
            or f.process_stop_seconds!=STOP_SECONDS or b.runtime is not f.runtime
            or f.invocations.get((case_id,stage_id))!=r.invocation):
        raise ContractError('D65 issued completion context changed')
    return b


def completion_after_deadline(backend,*,binding,profile,accepted,stage_id,case_id,started,deadline,observed,outcome):
    b=_exact(backend,binding,profile,accepted,stage_id,case_id,started,deadline)
    if b is None:return False
    o=b.owner;task=asyncio.current_task()
    if (task is not o.task or task.cancelling() or o.timeout is None or not o.timeout.expired()
            or o.timeout.when()!=deadline or not deadline<=observed<deadline+STOP_SECONDS
            or outcome is not b.outcome or type(outcome) is not StageExecution or outcome.status!='candidate_failed'
            or outcome.process_cleanup_confirmed is not True or o.proof is None
            or canonical(o.proof)!=o._proof_bytes or outcome.evidence.get('d65_timeout') is not o.proof
            or canonical(dict(status=outcome.status,clean=outcome.process_cleanup_confirmed,evidence=outcome.evidence))!=b._outcome_bytes
            or o.issued['binding_sha256']!=binding.sha256 or o.issued['accepted_receipt_sha256']!=accepted.receipt_sha256
            or o.issued['runtime_manifest_sha256']!=f_manifest(b) or o.issued['pod_uid']!=b.transport.sandbox.uid
            or o.proof.get('scope_sha256')!=digest(o.issued) or o.proof.get('started_sha256')!=digest(o.started)
            or o.command.get('d65_scope') is not o.issued
            or o.proof.get('result_sha256')!=digest(dict(id=o.issued['command_id'],status='finished',result=outcome.evidence['native']))
            or o.proof.get('normal_output_accepted') is not False):
        raise ContractError('D65 late result lacks its exact authenticated timeout proof')
    return True


def f_manifest(backend):return backend.factory.runtime.manifest.sha256
