"""Independent D5.2 development release, then authenticated batch owner handoff."""
import asyncio
from dataclasses import asdict
import math
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from .artifact_admission import ArtifactAdmission
from .artifact_groups import _trusted
from .owner_messages import write as _write
from .d52_native_owner import OwnerService,SCHEMA as BATCH_SCHEMA,process_start,read,units
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-d52-development-owner-v1'
SCOPE='d52-development-owner-scope.json'


def validate_development_release(value,scope_sha256,accepted_sha,pod_uid):
    if (type(value) is not dict or value.get('schema')!='harbor-d52-development-release-v1'
            or value.get('scope_sha256')!=scope_sha256 or value.get('accepted_receipt_sha256')!=accepted_sha
            or value.get('pod_uid')!=pod_uid or not pod_uid or value.get('cleanup_confirmed') is not True
            or value.get('owner_pid')==value.get('worker_pid')
            or any(type(value.get(k)) is not int or value[k]<=0 for k in ('owner_pid','worker_pid'))):
        raise ContractError('D5.2 independent development release identity differs')
    c=value.get('cleanup',{})
    if c.get('cleanup_confirmed') is not True or len(c.get('pods',[]))!=1 or len(c.get('workloads',[]))!=1:
        raise ContractError('D5.2 development Pod/Workload release is incomplete')
    p,w=c['pods'][0],c['workloads'][0]
    if (p.get('cleanup_confirmed') is not True or w.get('cleanup_confirmed') is not True
            or p.get('uid',pod_uid)!=pod_uid or w.get('pod_uid')!=pod_uid
            or not p.get('receipt') or str(Path(p['receipt']).parent)!=w.get('audit_directory')):
        raise ContractError('D5.2 development cleanup belongs to another resource')
    return value


class DevelopmentOwnerClient:
    def __init__(self,root):
        self.root=_trusted(root);self.scope=read(self.root/SCOPE);self.scope_sha256=digest(self.scope)
        if self.scope.get('schema')!=SCHEMA:raise ContractError('Exact D5.2 development owner required')
    def check(self,*,allocation=True):
        s=read(self.root/SCOPE);ready=read(self.root/'controller_monitor_ready.json')
        if (digest(s)!=self.scope_sha256 or s['owner_pid']!=os.getppid()
                or process_start(os.getppid())!=s['owner_start'] or ready['pid']!=os.getppid()
                or ready['worker_pid']!=os.getpid() or ready['worker_start']!=process_start(os.getpid())):
            raise ContractError('D5.2 independent development owner is not live for this worker')
        if allocation and ((self.root/'d52-owner-stop.json').exists() or not s['not_before']<=time.time()<s['expires_at']):
            raise ContractError('D5.2 development allocation window closed')
        return True
    def budget(self,started,deadline):
        self.check()
        if deadline!=started+3600:raise ContractError('D5.2 original development clock changed')
        _write(self.root/'d52-development-clock.json',dict(scope_sha256=self.scope_sha256,
            started_monotonic=started,deadline_monotonic=deadline,worker_pid=os.getpid(),worker_start=process_start(os.getpid())))
    async def wait(self,path,seconds):
        end=time.monotonic()+seconds
        while not path.exists():
            self.check(allocation=False)
            if (self.root/'d52-owner-stop.json').exists():raise ContractError('Independent D5.2 owner stopped')
            if time.monotonic()>=end:raise TimeoutError('D5.2 independent owner acknowledgement expired')
            await asyncio.sleep(.025)
        return read(path)
    async def release(self,pod_uid,*,accepted_sha,backend_closed):
        self.check(allocation=False)
        request=dict(schema='harbor-d52-development-release-request-v1',scope_sha256=self.scope_sha256,
            pod_uid=pod_uid,accepted_receipt_sha256=accepted_sha,backend_closed=backend_closed,
            worker_pid=os.getpid(),worker_start=process_start(os.getpid()))
        _write(self.root/'d52-development-release-request.json',request)
        proof=await self.wait(self.root/'d52-development-release.json',self.scope['cleanup_seconds'])
        if proof.get('request_sha256')!=digest(request):raise ContractError('D5.2 owner answered another development release')
        return validate_development_release(proof,self.scope_sha256,accepted_sha,pod_uid)
    async def open_global(self,job):
        self.check()
        request=dict(schema='harbor-d52-post-owner-request-v1',scope_sha256=self.scope_sha256,
            accepted=dict(path=str(job.accepted.directory),sha256=job.accepted.receipt_sha256),
            development=asdict(job.development),admission=job.admission.data,identity=job.identity(),
            worker_pid=os.getpid(),worker_start=process_start(os.getpid()))
        _write(self.root/'d52-post-owner-request.json',request)
        scope=await self.wait(self.root/'d52-owner-scope.json',self.scope['cleanup_seconds'])
        if scope.get('development_request_sha256')!=digest(request) or scope.get('job_sha256')!=digest(request['identity']):
            raise ContractError('D5.2 parent opened another batch continuation')


def authenticate_post_request(factory,root,scope,request,release):
    from .verification import installation_verification
    with installation_verification(factory.binding,factory.package_root):
        return _authenticate_post_request(factory,root,scope,request,release)


def _authenticate_post_request(factory,root,scope,request,release):
    """Parent derives the actual plan only after current accepted bytes and release."""
    from .lifecycle import AcceptedArtifact
    from .pipeline import ReleasedDevelopment
    from .d52_native import backend_identity
    from .d52_native_job import identity_document
    from .diagnostics import DiagnosticLimits
    factory.verify();root=_trusted(root)
    if request.get('scope_sha256')!=digest(scope) or request.get('schema')!='harbor-d52-post-owner-request-v1':
        raise ContractError('D5.2 post request escaped original parent scope')
    a=request['accepted']
    if set(a)!={'path','sha256'} or _trusted(a['path'])!=root/'accepted':raise ContractError('D5.2 accepted directory changed')
    accepted=AcceptedArtifact(root/'accepted',a['sha256']);receipt=accepted.verify()
    owned=read(factory.directory/'accepted-development.json')
    if (owned.get('accepted_receipt_sha256')!=accepted.receipt_sha256
            or owned.get('snapshot_inventory_sha256')!=digest(receipt['files'])
            or owned.get('recipe_sha256')!=factory.recipe.sha256 or owned.get('pod_uid')!=release['pod_uid']):
        raise ContractError('D5.2 acceptance does not match this stopped development snapshot')
    validate_development_release(release,digest(scope),accepted.receipt_sha256,release['pod_uid'])
    development=ReleasedDevelopment(**request['development']);development.verify(factory.binding,accepted)
    expected_cleanup=dict(cleanup_confirmed=True,backend=factory.backend_id,task_id='D5.2',
        recipe_sha256=factory.recipe.sha256,independent_owner=release)
    if development.cleanup!=expected_cleanup:raise ContractError('D5.2 post request changed independent development release')
    provenance=dict(schema='harbor-d52-development-continuation-v1',recipe_sha256=factory.recipe.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,released_development_sha256=digest(asdict(development)),
        authorization=factory.authorization,scheduling=factory.scheduling.data,creation_ledger=str(factory.creation_ledger),
        maximal_case_stages=factory.layout,
        development_seconds=3600,development_deadline_reset=False)
    backend=backend_identity(factory.binding,factory.runtime,factory.scheduling,
        creation_ledger=factory.creation_ledger,continuation=provenance,scoring_dependencies=factory.scoring_dependencies)
    from .tasks.d5_global import D52GlobalConsumer
    consumer=D52GlobalConsumer.create(factory.adapter,factory.binding,accepted,development,backend_id=backend)
    admission=ArtifactAdmission.create(binding=factory.binding,profile=factory.profile,controls=factory.controls,
        backend_id=backend,scope='cluster_diagnostic',authorization_ref=factory.authorization['authorization_ref'],
        not_before=factory.authorization['not_before'],expires_at=factory.authorization['expires_at'],
        case_ids=factory.case_ids,case_chain_slots=1,acknowledged_blockers=factory.profile.blockers(),
        invocation_sha256=consumer.plan.sha256,retained_output_bytes=16*1024**2)
    if request['admission']!=admission.data:raise ContractError('D5.2 post admission changed the original window or batch')
    c=factory.controls
    limits=DiagnosticLimits(pod_create_seconds=c.pod_create_seconds,queue_seconds=c.queue_seconds,setup_seconds=c.setup_seconds,transfer_seconds=c.transfer_seconds,
        cleanup_seconds=c.cleanup_seconds,summary_seconds=factory.summary_seconds,controller_cpu=c.controller_cpu,
        controller_memory_mib=c.controller_memory_mib,controller_storage_bytes=c.controller_storage_bytes,
        transfer_max_bytes=c.transfer.max_bytes,transfer_max_entries=c.transfer.max_entries,transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)
    expected=identity_document(SimpleNamespace(scope='cluster_diagnostic',binding=factory.binding,profile=factory.profile,
        accepted=accepted,development=development,runtime=factory.runtime,admission=admission,scheduling=factory.scheduling,
        limits=limits,controls=factory.controls,package_root=factory.package_root,consumer=consumer,
        scoring_dependencies=factory.scoring_dependencies,input_identity=factory.post_input_identity()),provenance)
    if request['identity']!=expected:raise ContractError('D5.2 parent derived a different native continuation identity')
    return expected,admission


class DevelopmentOwnerService:
    def __init__(self,root,scope,job,*,api_factory=None,clock=time.monotonic):
        self.root=_trusted(root);self.scope=scope;self.job=job;self.clock=clock;self.api_factory=api_factory
        self.scope_sha256=digest(scope);self.stop=threading.Event();self.thread=None;self.batch=None;self.release=None;self.error=None;self.clock_identity=None
        self.accepted_clock_identity=None;self.accepted_sha=None;self.cleanup_end=None;self.deadline_cleanup=None
        if scope.get('schema')!=SCHEMA or scope.get('owner_pid')!=os.getpid():raise ContractError('D5.2 parent owner required')
    def recover(self,directories=None):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(directories or self.scope['audit_directories']))
    def _worker(self,request):
        ready=read(self.root/'controller_monitor_ready.json')
        if (request.get('worker_pid')!=ready['worker_pid'] or request.get('worker_start')!=ready['worker_start']
                or request.get('worker_pid')==os.getpid()):raise ContractError('D5.2 owner request came from another worker')
        return ready
    def _accepted_clock(self,clock):
        path=self.root/'development-backend/accepted-development.json'
        if not path.exists():return False
        proof=read(path);self._worker(proof)
        f=self.job.backend_factory
        accepted_root=self.root/'accepted'
        import json
        receipt_path=_trusted(accepted_root/'acceptance.json')
        cap=f.controls.transfer.max_metadata_bytes
        if cap is not None and receipt_path.stat().st_size>cap:
            raise ContractError('D5.2 accepted receipt exceeds its existing transfer metadata protection')
        FileIdentity('acceptance.json',proof.get('accepted_receipt_sha256')).verify(accepted_root)
        receipt=json.loads(receipt_path.read_bytes())
        accepted_at=receipt.get('accepted_monotonic')
        owned=read(Path(self.scope['audit_directories'][0])/'ownership.json')
        if (receipt.get('schema_version')!='harbor-artifact-acceptance-v0.1'
                or receipt.get('task_id')!='D5.2' or receipt.get('binding_sha256')!=f.binding.sha256
                or receipt.get('profile_sha256')!=f.profile.sha256 or receipt.get('writer_cleanup_confirmed') is not True
                or receipt.get('deadline_monotonic')!=clock['deadline_monotonic']
                or type(accepted_at) not in (int,float) or not math.isfinite(accepted_at)
                or not clock['started_monotonic']<=accepted_at<clock['deadline_monotonic']
                or proof.get('recipe_sha256')!=f.recipe.sha256 or proof.get('pod_uid')!=owned.get('uid')
                or not owned.get('uid') or proof.get('snapshot_inventory_sha256')!=digest(receipt.get('files'))):
            raise ContractError('D5.2 accepted snapshot did not finish within its original active clock')
        identity=digest(proof)
        if self.accepted_clock_identity is not None and identity!=self.accepted_clock_identity:
            raise ContractError('D5.2 accepted cleanup clock identity changed')
        self.accepted_clock_identity=identity;self.accepted_sha=proof['accepted_receipt_sha256']
        if self.cleanup_end is None:
            self.cleanup_end=min(self.clock(),clock['deadline_monotonic'])+self.scope['cleanup_seconds']
        return True

    def tick(self):
        if self.release is None:
            clock_path=self.root/'d52-development-clock.json'
            if clock_path.exists():
                c=read(clock_path);self._worker(c);start,end=c.get('started_monotonic'),c.get('deadline_monotonic')
                if (c.get('scope_sha256')!=self.scope_sha256 or type(start) not in (int,float) or not math.isfinite(start)
                        or end!=start+3600 or start>self.clock()+.1):raise ContractError('D5.2 development clock identity changed')
                identity=digest(c)
                if self.clock_identity is not None and identity!=self.clock_identity:
                    raise ContractError('D5.2 original development clock was renewed')
                self.clock_identity=identity
                self._accepted_clock(c)
                if self.clock()>=end and self.deadline_cleanup is None:
                    # Active work stops at the original deadline even when a
                    # timely acceptance/release message is still in flight.
                    if self.cleanup_end is None:self.cleanup_end=end+self.scope['cleanup_seconds']
                    self.deadline_cleanup=self.recover((Path(self.scope['audit_directories'][0]),))
                if self.cleanup_end is not None and self.clock()>=self.cleanup_end:
                    raise TimeoutError('Original D5.2 development cleanup deadline exhausted')
            path=self.root/'d52-development-release-request.json'
            if not path.exists():return
            request=read(path);ready=self._worker(request)
            if (request.get('scope_sha256')!=self.scope_sha256 or request.get('schema')!='harbor-d52-development-release-request-v1'):
                raise ContractError('D5.2 development release/queue identity changed')
            audit=Path(self.scope['audit_directories'][0]);owned=read(audit/'ownership.json')
            if not owned.get('uid') or owned['uid']!=request.get('pod_uid'):raise ContractError('D5.2 development release UID differs')
            if clock_path.exists() and request.get('accepted_receipt_sha256')!=self.accepted_sha:
                raise ContractError('D5.2 release changed the timely accepted snapshot')
            cleanup=self.deadline_cleanup if self.deadline_cleanup is not None else self.recover((audit,))
            if self.cleanup_end is not None and self.clock()>=self.cleanup_end:
                raise TimeoutError('Original D5.2 cleanup release arrived after its allowance')
            value=dict(schema='harbor-d52-development-release-v1',scope_sha256=self.scope_sha256,
                request_sha256=digest(request),pod_uid=owned['uid'],accepted_receipt_sha256=request.get('accepted_receipt_sha256'),
                owner_pid=os.getpid(),owner_start=self.scope['owner_start'],
                worker_pid=ready['worker_pid'],cleanup=cleanup,cleanup_confirmed=cleanup.get('cleanup_confirmed') is True)
            validate_development_release(value,self.scope_sha256,value['accepted_receipt_sha256'],owned['uid'])
            _write(self.root/'d52-development-release.json',value);self.release=value
        path=self.root/'d52-post-owner-request.json'
        if self.batch is not None or not path.exists():return
        request=read(path);self._worker(request)
        identity,admission=authenticate_post_request(self.job.backend_factory,self.root,self.scope,request,self.release)
        scope=dict(schema=BATCH_SCHEMA,job_sha256=digest(identity),admission_sha256=admission.sha256,
            owner_pid=os.getpid(),owner_start=self.scope['owner_start'],case_ids=list(self.job.case_ids),
            units=units(self.job.case_ids),audit_directories=self.scope['audit_directories'][1:],
            not_before=self.scope['not_before'],expires_at=self.scope['expires_at'],cleanup_seconds=self.scope['cleanup_seconds'],
            development_request_sha256=digest(request),development_owner_sha256=self.scope_sha256)
        self.batch=OwnerService(self.root,scope,api_factory=self.api_factory,clock=self.clock);self.batch.start()
        _write(self.root/'d52-owner-scope.json',scope)
    def start(self):
        if self.thread is not None:raise ContractError('D5.2 development owner cannot restart')
        def serve():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                self.error=type(exc).__name__
                if not (self.root/'d52-owner-stop.json').exists():_write(self.root/'d52-owner-stop.json',dict(reason='development_owner_error',error_type=self.error))
                try:self.recover()
                finally:self.stop.set()
        self.thread=threading.Thread(target=serve,name='d52-development-owner',daemon=True);self.thread.start()
    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False,reason='development_owner_still_running')
        if self.batch is not None:
            result=self.batch.cleanup()
            if result.get('cleanup_confirmed') is not True:return result
        return self.recover()
