"""Independent original-development release and authenticated 24-stage handoff."""
import asyncio
from dataclasses import asdict
import math
import os
from pathlib import Path
import threading
import time

from .artifact_groups import _trusted
from .d43_case_owner import CaseOwnerClient, CaseOwnerService, read, process_start
from .d43_development_owner import validate_development_release
from .owner_messages import write
from .schema import ContractError, FileIdentity, digest

SCHEMA='harbor-d43-case-development-owner-v1'
SCOPE='case-development-owner-scope.json'


def validate_scope(scope):
    fields={'schema','job_sha256','recipe_sha256','owner_pid','owner_start','case_ids','audit_directories',
            'not_before','expires_at','cleanup_seconds','creation_ledger','scheduling_sha256'}
    if (type(scope) is not dict or set(scope)!=fields or scope['schema']!=SCHEMA
            or any(type(scope[k]) is not int or scope[k]<=0 for k in ('owner_pid','owner_start','cleanup_seconds'))
            or scope['cleanup_seconds']>600
            or any(type(scope[k]) not in (int,float) or not math.isfinite(scope[k]) or scope[k]<0 for k in ('not_before','expires_at'))
            or not scope['not_before']<scope['expires_at']
            or any(type(scope[k]) is not str or len(scope[k])!=64 or any(c not in '0123456789abcdef' for c in scope[k]) for k in ('job_sha256','recipe_sha256','scheduling_sha256'))
            or type(scope['case_ids']) is not list or len(scope['case_ids'])!=12
            or any(type(c) is not str or not c or '/' in c or c in ('.','..') for c in scope['case_ids'])
            or len(set(scope['case_ids']))!=12
            or type(scope['audit_directories']) is not list or len(scope['audit_directories'])!=25
            or len(set(scope['audit_directories']))!=25
            or any(type(p) is not str or not Path(p).is_absolute() for p in [scope['creation_ledger'],*scope['audit_directories']])):
        raise ContractError('Exact new finite D43 development scope required')
    return scope


def validate_release(value, scope, accepted_sha):
    validate_scope(scope)
    if (type(value) is not dict or value.get('case_development_schema')!=SCHEMA
            or value.get('owner_pid')!=scope['owner_pid'] or value.get('owner_start')!=scope['owner_start']):
        raise ContractError('New independent development release required')
    return validate_development_release(value,digest(scope),accepted_sha,value.get('pod_uid'))


class DevelopmentClient:
    def __init__(self,root):
        self.root=_trusted(root);self.scope=validate_scope(read(self.root/SCOPE));self.scope_sha256=digest(self.scope)
    def check(self,*,allocation=True):
        ready=read(self.root/'controller_monitor_ready.json');s=self.scope
        if (read(self.root/SCOPE)!=s or s['owner_pid']!=os.getppid() or process_start(os.getppid())!=s['owner_start']
                or ready['pid']!=os.getppid() or ready['worker_pid']!=os.getpid()
                or ready['worker_start']!=process_start(os.getpid()) or (self.root/'owner-stop.json').exists()
                or (allocation and not s['not_before']<=time.time()<s['expires_at'])):
            raise ContractError('Original independent development parent is unavailable')
        return True
    def request(self,**fields):
        return dict(scope_sha256=self.scope_sha256,worker_pid=os.getpid(),worker_start=process_start(os.getpid()),**fields)
    def budget(self,start,end):
        self.check()
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end)) or end!=start+3600:
            raise ContractError('Original 3600-second clock required')
        write(self.root/'case-development-clock.json',self.request(started_monotonic=start,deadline_monotonic=end))
    async def release(self,pod_uid,*,accepted_sha,backend_closed):
        self.check(allocation=False)
        request=self.request(schema=SCHEMA+'-release-request',pod_uid=pod_uid,
            accepted_receipt_sha256=accepted_sha,backend_closed=backend_closed)
        write(self.root/'case-development-release-request.json',request)
        path=self.root/'case-development-release.json';end=time.monotonic()+self.scope['cleanup_seconds']
        while not path.exists():
            self.check(allocation=False)
            if time.monotonic()>=end:raise TimeoutError('Independent development release timed out')
            await asyncio.sleep(.025)
        proof=validate_release(read(path),self.scope,accepted_sha)
        if proof['request_sha256']!=digest(request):raise ContractError('Parent answered another release request')
        return proof
    def open_post(self,continuation,admission):
        self.check();continuation.verify()
        request=self.request(schema=SCHEMA+'-post-request',accepted=dict(path=str(continuation.accepted.directory),sha256=continuation.accepted_sha),
            development=asdict(continuation.released),expected=continuation.expected_identity(),admission=admission.data)
        write(self.root/'case-development-post-request.json',request)
        path=self.root/'case-development-post-ack.json';end=time.monotonic()+self.scope['cleanup_seconds']
        while not path.exists():
            self.check()
            if time.monotonic()>=end:raise TimeoutError('Independent post handoff timed out')
            time.sleep(.025)
        ack=read(path);scope=read(self.root/'case-owner-scope.json')
        if ack!=dict(request_sha256=digest(request),owner_scope_sha256=digest(scope)):
            raise ContractError('Parent acknowledged another post request')
        client=CaseOwnerClient(self.root,digest(scope));client.check();return client


def authenticate_post_request(factory,root,scope,request,release):
    from .d43_case_development import verify_factory,D43CaseContinuation
    from .lifecycle import AcceptedArtifact
    from .pipeline import ReleasedDevelopment
    from .d43_case_native import owner_scope
    f=verify_factory(factory);validate_scope(scope);root=_trusted(root)
    if (type(request) is not dict or set(request)!={'schema','scope_sha256','worker_pid','worker_start','accepted','development','expected','admission'}
            or request['schema']!=SCHEMA+'-post-request' or request['scope_sha256']!=digest(scope)):
        raise ContractError('Post request escaped original new development scope')
    a=request['accepted']
    if type(a) is not dict or set(a)!={'path','sha256'} or _trusted(a['path'])!=root/'accepted':
        raise ContractError('Post request accepted directory changed')
    accepted=AcceptedArtifact(root/'accepted',a['sha256']);accepted.verify()
    validate_release(release,scope,accepted.receipt_sha256)
    released=ReleasedDevelopment(**request['development']);released.verify(f.binding,accepted)
    if (released.cleanup.get('independent_case_development')!=release or released.cleanup.get('backend')!=f.backend_id
            or released.cleanup.get('recipe_sha256')!=f.recipe.sha256):
        raise ContractError('Post request has no original independently released lease')
    continuation=D43CaseContinuation(f,accepted,released,parent=True)
    admission=continuation.admission()
    if request['expected']!=continuation.expected_identity() or request['admission']!=admission.data:
        raise ContractError('Parent derived another post invocation or original grant')
    return owner_scope(continuation.registration,accepted,admission,root=root,
        evaluation_destination=root/'trials/development/verifier/artifact')


class DevelopmentService:
    def __init__(self,root,scope,job,*,api_factory=None,clock=time.monotonic):
        self.root=_trusted(root);self.scope=validate_scope(scope);self.job=job;self.api_factory=api_factory;self.clock=clock
        if scope['owner_pid']!=os.getpid() or scope['owner_start']!=process_start(os.getpid()):raise ContractError('Independent parent required')
        self.scope_sha256=digest(scope);self.stop=threading.Event();self.thread=None;self.post=None;self.release=None;self.error=None
        self.clock_sha=None;self.accepted_sha=None;self.cleanup_end=None;self.deadline_cleanup=None
    def recover(self,directories=None):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(directories or self.scope['audit_directories']))
    def worker(self,request):
        ready=read(self.root/'controller_monitor_ready.json')
        if (request.get('worker_pid')!=ready['worker_pid'] or request.get('worker_start')!=ready['worker_start']
                or ready['pid']!=os.getpid() or request.get('scope_sha256')!=self.scope_sha256):
            raise ContractError('Development request belongs to another worker')
        return ready
    def accepted_clock(self,clock):
        f=self.job.backend_factory;path=f.directory/'accepted-development.json'
        if not path.exists():return
        proof=read(path);root=self.root/'accepted';receipt_path=root/'acceptance.json'
        cap=f.controls.transfer.max_metadata_bytes
        if cap is not None and receipt_path.stat().st_size>cap:raise ContractError('Accepted metadata protection exceeded')
        FileIdentity('acceptance.json',proof.get('accepted_receipt_sha256')).verify(root);receipt=read(receipt_path)
        accepted_at=receipt.get('accepted_monotonic')
        if (receipt.get('task_id')!='D4.3' or receipt.get('binding_sha256')!=f.binding.sha256
                or receipt.get('profile_sha256')!=f.profile.sha256 or receipt.get('writer_cleanup_confirmed') is not True
                or receipt.get('deadline_monotonic')!=clock['deadline_monotonic']
                or type(accepted_at) not in (int,float) or not math.isfinite(accepted_at)
                or not clock['started_monotonic']<=accepted_at<clock['deadline_monotonic']
                or proof.get('recipe_sha256')!=f.recipe.sha256 or proof.get('snapshot_inventory_sha256')!=digest(receipt.get('files'))):
            raise ContractError('Acceptance escaped original development clock or snapshot')
        sha=proof['accepted_receipt_sha256']
        if self.accepted_sha is not None and self.accepted_sha!=sha:raise ContractError('Accepted snapshot changed')
        self.accepted_sha=sha
        if self.cleanup_end is None:self.cleanup_end=min(self.clock(),clock['deadline_monotonic'])+self.scope['cleanup_seconds']
    def tick(self):
        if not self.scope['not_before']<=time.time()<self.scope['expires_at']:raise TimeoutError('Original grant expired')
        clock_path=self.root/'case-development-clock.json'
        if self.release is None:
            if clock_path.exists():
                c=read(clock_path);self.worker(c);start,end=c.get('started_monotonic'),c.get('deadline_monotonic')
                if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end))
                        or end!=start+3600 or start>self.clock()+.1):raise ContractError('Original development clock changed')
                if self.clock_sha is not None and digest(c)!=self.clock_sha:raise ContractError('Development clock reset')
                self.clock_sha=digest(c);self.accepted_clock(c)
                if self.clock()>=end and self.deadline_cleanup is None:
                    if self.cleanup_end is None:self.cleanup_end=end+self.scope['cleanup_seconds']
                    self.deadline_cleanup=self.recover(self.scope['audit_directories'][:1])
                if self.cleanup_end is not None and self.clock()>=self.cleanup_end:raise TimeoutError('Development cleanup deadline expired')
            path=self.root/'case-development-release-request.json'
            if not path.exists():return
            r=read(path);ready=self.worker(r)
            if r.get('schema')!=SCHEMA+'-release-request' or type(r.get('backend_closed')) is not bool:
                raise ContractError('Exact release request required')
            uid=read(Path(self.scope['audit_directories'][0])/'ownership.json').get('uid')
            if not uid or uid!=r.get('pod_uid') or r.get('accepted_receipt_sha256')!=self.accepted_sha:
                raise ContractError('Original owned development UID/accepted receipt changed')
            cleanup=self.deadline_cleanup or self.recover(self.scope['audit_directories'][:1])
            value=dict(schema='harbor-d43-development-release-v1',case_development_schema=SCHEMA,
                scope_sha256=self.scope_sha256,request_sha256=digest(r),pod_uid=uid,accepted_receipt_sha256=self.accepted_sha,
                owner_pid=os.getpid(),owner_start=self.scope['owner_start'],worker_pid=ready['worker_pid'],
                cleanup=cleanup,cleanup_confirmed=cleanup.get('cleanup_confirmed') is True)
            validate_release(value,self.scope,self.accepted_sha);write(self.root/'case-development-release.json',value);self.release=value
        path=self.root/'case-development-post-request.json'
        if self.post is not None or not path.exists():return
        request=read(path);self.worker(request)
        scope=authenticate_post_request(self.job.backend_factory,self.root,self.scope,request,self.release)
        write(self.root/'case-owner-scope.json',scope)
        self.post=CaseOwnerService(self.root,scope,api_factory=self.api_factory,clock=self.clock);self.post.start()
        write(self.root/'case-development-post-ack.json',dict(request_sha256=digest(request),owner_scope_sha256=digest(scope)))
    def start(self):
        if self.thread is not None:raise ContractError('Development owner cannot restart')
        def serve():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                self.error=type(exc).__name__
                if not (self.root/'owner-stop.json').exists():write(self.root/'owner-stop.json',dict(reason='case_development_owner_error',error_type=self.error))
                try:self.recover()
                finally:self.stop.set()
        self.thread=threading.Thread(target=serve,name='d43-case-development-owner',daemon=True);self.thread.start()
    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False,reason='development_owner_still_running')
        if self.post is not None:
            result=self.post.cleanup()
            if result.get('cleanup_confirmed') is not True:return result
        return self.recover()
