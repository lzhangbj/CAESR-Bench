"""Independent D54 current development release and original24-lease handoff.

The parent rederives accepted bytes, continuation, complete invocation plan and
admission. Worker cleanup assertions alone never open a post allocation. The
single development clock and each original post queue/setup window are distinct.
"""
import asyncio
from dataclasses import asdict,replace
import json
import math
import os
from pathlib import Path
import threading
import time

from .artifact_groups import _trusted
from .artifact_admission import ArtifactAdmission
from .d43_native_owner import read,process_start
from .d54_native_owner import OwnerService,SCHEMA as POST_SCHEMA,units,first_case_stop
from .owner_messages import write
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-d54-development-owner-v1'
SCOPE='d54-development-owner-scope.json'
PREFIX='d54-development-'

# Only fixed trusted messages may accompany frame identifiers. Arbitrary
# exception payloads can contain credentials, paths or candidate/private data.
_SAFE_OWNER_MESSAGES=frozenset({
    'D54 published consumer inherited a directory descriptor',
    'D54 publication has an inherited writable file alias',
    'D54 immutable parent scope changed',
    'D54 owner request came from another or dead worker',
    'D54 post cannot follow development without explicit acceptance',
    'D54 post request changed its actual independent development release',
    'D54 public shell cleanup diagnostics changed shape',
    'D54 parent derived a different complete original post plan/admission',
    'D5.4 fixed independent parent scope required',
    'D5.4 exact unique owner audit paths required',
})


def _safe_owner_error(error):
    from .harbor_supervisor import safe_worker_error
    result=safe_worker_error(error)
    if (type(error) is ContractError and len(error.args)==1
            and type(error.args[0]) is str and error.args[0] in _SAFE_OWNER_MESSAGES):
        result['message']=error.args[0]
    return result


def audits_for(factory):
    return [str(factory.directory/'backend'),*(str(factory.artifact_root/u['case_id']/(u['members'][0]+'_backend')/'backend')
        for u in units(factory.case_ids))]


def validate_development_release(value,scope_sha256,accepted_sha,pod_uid):
    if (type(value) is not dict or value.get('schema')!='harbor-d54-development-release-v1'
            or value.get('scope_sha256')!=scope_sha256 or value.get('accepted_receipt_sha256')!=accepted_sha
            or value.get('pod_uid')!=pod_uid or type(pod_uid) is not str or not pod_uid
            or value.get('cleanup_confirmed') is not True or value.get('owner_pid')==value.get('worker_pid')
            or any(type(value.get(k)) is not int or value[k]<=0 for k in ('owner_pid','worker_pid'))):
        raise ContractError('D54 independent development release identity differs')
    FileIdentity('scope',scope_sha256)
    if accepted_sha is not None:FileIdentity('acceptance.json',accepted_sha)
    c=value.get('cleanup',{})
    if c.get('cleanup_confirmed') is not True or len(c.get('pods',[]))!=1 or len(c.get('workloads',[]))!=1:
        raise ContractError('D54 development Pod/Workload release is incomplete')
    p,w=c['pods'][0],c['workloads'][0]
    if (p.get('cleanup_confirmed') is not True or w.get('cleanup_confirmed') is not True
            or p.get('uid',pod_uid)!=pod_uid or w.get('pod_uid')!=pod_uid
            or not p.get('receipt') or str(Path(p['receipt']).parent)!=w.get('audit_directory')):
        raise ContractError('D54 development cleanup belongs to another resource')
    return value


class DevelopmentOwnerClient:
    def __init__(self,root,factory):
        from .d54_development_backend import D54DevelopmentFactory
        self.root=_trusted(root);self.scope=read(self.root/SCOPE);self.scope_sha256=digest(self.scope)
        if (type(factory) is not D54DevelopmentFactory or factory.supervision_root!=self.root
                or self.scope.get('schema')!=SCHEMA or self.scope.get('factory_sha256')!=digest(factory.identity())
                or self.scope.get('audit_directories')!=audits_for(factory)
                or self.scope.get('scheduling')!=factory.scheduling.data
                or self.scope.get('creation_ledger')!=str(factory.creation_ledger)
                or self.scope.get('diagnostic_development_seconds',3600)!=factory.development_seconds):
            raise ContractError('Exact current D54 development parent scope required')
        self.factory=factory
    def check(self,*,allocation=True):
        s=read(self.root/SCOPE);ready=read(self.root/'controller_monitor_ready.json')
        if (digest(s)!=self.scope_sha256 or s['owner_pid']!=os.getppid()
                or process_start(os.getppid())!=s['owner_start'] or ready['pid']!=os.getppid()
                or ready['worker_pid']!=os.getpid() or ready['worker_start']!=process_start(os.getpid())):
            raise ContractError('D54 independent development owner is not live for this worker')
        if allocation and ((self.root/'owner-stop.json').exists() or not s['not_before']<=time.time()<s['expires_at']):
            raise ContractError('D54 development allocation window closed')
        return True
    def message(self,**value):
        return dict(scope_sha256=self.scope_sha256,worker_pid=os.getpid(),worker_start=process_start(os.getpid()),**value)
    def claim_allocation(self):
        self.check();write(self.root/(PREFIX+'allocation.json'),self.message(started_monotonic=time.monotonic()))
    def budget(self,started,deadline):
        self.check()
        if type(started) not in (int,float) or not math.isfinite(started) or deadline!=started+self.factory.development_seconds:
            raise ContractError('D54 identity-bound development clock changed')
        write(self.root/(PREFIX+'clock.json'),self.message(started_monotonic=started,deadline_monotonic=deadline))
    async def wait(self,path,seconds):
        end=time.monotonic()+seconds
        while not path.exists():
            self.check(allocation=False)
            if (self.root/'owner-stop.json').exists():raise ContractError('Independent D54 owner stopped')
            if time.monotonic()>=end:raise TimeoutError('D54 independent owner acknowledgement expired')
            await asyncio.sleep(.025)
        if time.monotonic()>=end:raise TimeoutError('D54 independent owner acknowledgement arrived late')
        self.check(allocation=False);return read(path)
    async def release(self,pod_uid,*,accepted_sha):
        self.check(allocation=False)
        request=self.message(schema='harbor-d54-development-release-request-v1',pod_uid=pod_uid,accepted_receipt_sha256=accepted_sha)
        write(self.root/(PREFIX+'release-request.json'),request)
        proof=await self.wait(self.root/(PREFIX+'release.json'),self.scope['cleanup_seconds'])
        if proof.get('request_sha256')!=digest(request):raise ContractError('D54 parent answered another development release')
        return validate_development_release(proof,self.scope_sha256,accepted_sha,pod_uid)
    async def prepare_post(self,job):
        self.check()
        request=self.message(schema='harbor-d54-post-owner-request-v1',
            accepted=dict(path=str(job.accepted.directory),sha256=job.accepted.receipt_sha256),
            development=asdict(job.development),admission=job.admission.data,identity=job.identity())
        write(self.root/'d54-post-owner-request.json',request)
        scope=await self.wait(self.root/'d54-owner-scope.json',120)
        if (scope.get('development_request_sha256')!=digest(request) or scope.get('job_sha256')!=digest(request['identity'])
                or scope.get('development_owner_sha256')!=self.scope_sha256):
            raise ContractError('D54 parent opened another original post continuation')
        return scope


def authenticate_post_request(factory,root,scope,request,release):
    """Pure plan derivation after fresh current accepted/released verification."""
    from .d54_development_backend import D54DevelopmentFactory
    from .d54_native_backend import backend_identity
    from .d54_native_plan import factor
    from .lifecycle import AcceptedArtifact
    from .pipeline import ReleasedDevelopment
    if type(factory) is not D54DevelopmentFactory:raise ContractError('Exact D54 genuine parent factory required')
    factory.verify();root=_trusted(root)
    if (root!=factory.supervision_root or scope.get('factory_sha256')!=digest(factory.identity())
            or request.get('schema')!='harbor-d54-post-owner-request-v1' or request.get('scope_sha256')!=digest(scope)):
        raise ContractError('D54 post request escaped its original parent scope')
    a=request['accepted']
    if set(a)!={'path','sha256'} or _trusted(a['path'])!=root/'accepted':raise ContractError('D54 accepted directory changed')
    accepted=AcceptedArtifact(root/'accepted',a['sha256']);receipt=accepted.verify()
    owned=read(factory.directory/'accepted-development.json')
    if (owned.get('accepted_receipt_sha256')!=accepted.receipt_sha256 or owned.get('snapshot_files_sha256')!=digest(receipt['files'])
            or owned.get('recipe_sha256')!=factory.recipe.sha256 or owned.get('pod_uid')!=release['pod_uid']):
        raise ContractError('D54 acceptance differs from the current stopped support submission')
    validate_development_release(release,digest(scope),accepted.receipt_sha256,release['pod_uid'])
    development=ReleasedDevelopment(**request['development']);development.verify(factory.binding,accepted)
    c=development.cleanup
    cleanup_keys={'cleanup_confirmed','backend','task_id','recipe_sha256','independent_owner','process_stop',
                  'process_stop_request_error','final_process_release_basis'}
    if factory.interface is not None:cleanup_keys.add('public_shell')
    if (set(c)!=cleanup_keys
            or c['cleanup_confirmed'] is not True or c['backend']!=factory.backend_id or c['task_id']!='D5.4'
            or c['recipe_sha256']!=factory.recipe.sha256 or canonical_bytes(c['independent_owner'])!=canonical_bytes(release)
            or c['final_process_release_basis']!='independent_exact_pod_and_workload_absence'):
        raise ContractError('D54 post request changed its actual independent development release')
    if factory.interface is not None:
        shell=c['public_shell']
        if (type(shell) is not dict or set(shell)!={'commands','process_stop_confirmed','transport_failure','final_release_basis'}
                or type(shell['commands']) is not int or shell['commands']<0
                or type(shell['process_stop_confirmed']) is not bool or type(shell['transport_failure']) is not bool
                or shell['final_release_basis']!=c['final_process_release_basis']):
            raise ContractError('D54 public shell cleanup diagnostics changed shape')
    # Process-stop diagnostics are preserved, but resource absence is the sole
    # release authority. They cannot turn unknown Pod/Workload cleanup into True.
    provenance=dict(schema='harbor-d54-genuine-continuation-v1',recipe_sha256=factory.recipe.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,released_development_sha256=digest(asdict(development)),
        authorization=factory.authorization,scheduling=factory.scheduling.data,creation_ledger=str(factory.creation_ledger),
        artifact_root=str(factory.artifact_root),original_post_units=24,total_units=25)
    invocations=factory.adapter.post_submit_stages(factory.binding,receipt)
    rows={(i.case_key,i.stage_id):i for i in invocations}
    if len(rows)!=len(invocations):raise ContractError('D54 parent found duplicate original invocations')
    branches={key:replace(i,argv=i.argv+('--candidate-failed',)) for key,i in rows.items() if key[1]=='judge'}
    compact=factor(factory.binding,rows,branches)
    backend=backend_identity(binding=factory.binding,profile=factory.profile,accepted=accepted,development=development,
        runtime=factory.runtime,controller_sha=factory.code_sha,partition=factory.partition,controls=factory.controls,
        scheduling=factory.scheduling,supervision_root=root,report_bytes=factory.report_bytes,process_stop_seconds=120,
        invocations_sha=digest(compact),capacity=factory.post_capacity,continuation=provenance,artifact_root=factory.artifact_root)
    plan=dict(**compact,binding_sha256=factory.binding.sha256,profile_sha256=factory.profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,backend_id=backend)
    a=factory.authorization
    admission=ArtifactAdmission.create(binding=factory.binding,profile=factory.profile,controls=factory.controls,backend_id=backend,
        scope='cluster_diagnostic',authorization_ref=a['authorization_ref'],not_before=a['not_before'],expires_at=a['expires_at'],
        case_ids=factory.case_ids,case_chain_slots=1,acknowledged_blockers=factory.profile.blockers(),
        invocation_sha256=digest(plan),retained_output_bytes=factory.report_bytes)
    expected=dict(binding_sha256=factory.binding.sha256,profile_sha256=factory.profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,development_sha256=digest(development.cleanup),
        admission_sha256=admission.sha256,invocation_sha256=digest(plan),selected_case_ids=list(factory.case_ids),
        scope='cluster_diagnostic',backend_id=backend,case_chain_slots=1)
    if canonical_bytes(request['admission'])!=canonical_bytes(admission.data) or canonical_bytes(request['identity'])!=canonical_bytes(expected):
        raise ContractError('D54 parent derived a different complete original post plan/admission')
    return expected,admission


class DevelopmentOwnerService:
    def __init__(self,root,scope,job,*,api_factory=None,clock=time.monotonic):
        from .d54_development_backend import D54DevelopmentFactory
        self.root=_trusted(root);self.scope=scope;self.job=job;self.clock=clock;self.api_factory=api_factory
        self.scope_sha256=digest(scope);self.stop=threading.Event();self.thread=None;self.post=None;self.release=None;self.error=None
        self.clock_identity=None;self.allocation_identity=None;self.accepted_identity=None;self.accepted_sha=None
        self.cleanup_end=None;self.deadline_cleanup=None;self.phase="development";self.post_request_sha256=None
        first_case_stop(scope)
        f=job.backend_factory
        if (type(f) is not D54DevelopmentFactory or scope.get('schema')!=SCHEMA or scope.get('owner_pid')!=os.getpid()
                or scope.get('factory_sha256')!=digest(f.identity()) or scope.get('audit_directories')!=audits_for(f)
                or scope.get('scheduling')!=f.scheduling.data or scope.get('creation_ledger')!=str(f.creation_ledger)
                or scope.get('diagnostic_development_seconds',3600)!=f.development_seconds
                or scope.get('pod_create_seconds')!=job.controls.pod_create_seconds
                or ('pod_create_seconds' in scope and type(scope['pod_create_seconds']) is not int)
                or scope.get('cleanup_seconds')!=120 or scope.get('process_stop_seconds')!=120):
            raise ContractError('Exact D54 development parent with25 fixed audit paths required')
    def recover(self,directories=None):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(directories if directories is not None else self.scope['audit_directories']))
    def _worker(self,request):
        ready=read(self.root/'controller_monitor_ready.json')
        if (request.get('worker_pid')!=ready['worker_pid'] or request.get('worker_start')!=ready['worker_start']
                or request.get('worker_pid')==os.getpid() or ready.get('pid')!=os.getpid()
                or process_start(ready['worker_pid'])!=ready['worker_start']):
            raise ContractError('D54 owner request came from another or dead worker')
        return ready
    def _accepted_clock(self,clock):
        path=self.job.backend_factory.directory/'accepted-development.json'
        if not path.exists():return False
        proof=read(path);self._worker(proof);f=self.job.backend_factory
        receipt_path=_trusted(self.root/'accepted/acceptance.json')
        if receipt_path.stat().st_size>f.controls.transfer.max_metadata_bytes:
            raise ContractError('D54 accepted receipt exceeded its original transfer metadata protection')
        FileIdentity('acceptance.json',proof.get('accepted_receipt_sha256')).verify(receipt_path.parent)
        receipt=json.loads(receipt_path.read_bytes());accepted_at=receipt.get('accepted_monotonic')
        owned=read(Path(self.scope['audit_directories'][0])/'ownership.json')
        if (proof.get('schema')!='harbor-d54-current-development-acceptance-v1'
                or receipt.get('schema_version')!='harbor-artifact-acceptance-v0.1' or receipt.get('task_id')!='D5.4'
                or receipt.get('binding_sha256')!=f.binding.sha256 or receipt.get('profile_sha256')!=f.profile.sha256
                or receipt.get('writer_cleanup_confirmed') is not True or receipt.get('deadline_monotonic')!=clock['deadline_monotonic']
                or type(accepted_at) not in (int,float) or not math.isfinite(accepted_at)
                or not clock['started_monotonic']<=accepted_at<clock['deadline_monotonic']
                or proof.get('recipe_sha256')!=f.recipe.sha256 or proof.get('pod_uid')!=owned.get('uid') or not owned.get('uid')
                or proof.get('snapshot_files_sha256')!=digest(receipt.get('files'))):
            raise ContractError('D54 current snapshot was not accepted within its original fixed clock')
        FileIdentity('paused',proof.get('paused_snapshot_sha256'));FileIdentity('facade',proof.get('facade_claim_sha256'))
        identity=digest(proof)
        if self.accepted_identity is not None and self.accepted_identity!=identity:raise ContractError('D54 accepted cleanup clock changed')
        self.accepted_identity=identity;self.accepted_sha=proof['accepted_receipt_sha256']
        if self.cleanup_end is None:self.cleanup_end=min(self.clock(),clock['deadline_monotonic'])+120
        return True
    def tick(self):
        if digest(read(self.root/SCOPE))!=self.scope_sha256:raise ContractError('D54 immutable parent scope changed')
        if self.release is None:
            allocation_path=self.root/(PREFIX+'allocation.json');clock_path=self.root/(PREFIX+'clock.json')
            if allocation_path.exists():
                allocation=read(allocation_path);self._worker(allocation);start=allocation.get('started_monotonic')
                if (allocation.get('scope_sha256')!=self.scope_sha256 or type(start) not in (int,float)
                        or not math.isfinite(start) or start>self.clock()+.1):raise ContractError('D54 development allocation claim changed')
                identity=digest(allocation)
                if self.allocation_identity is not None and self.allocation_identity!=identity:raise ContractError('D54 development allocation was renewed')
                self.allocation_identity=identity
                if not clock_path.exists() and self.clock()>=start+self.scope.get('pod_create_seconds',0)+self.scope['queue_seconds']+self.scope['setup_seconds']:
                    raise TimeoutError('D54 original development queue/setup window expired')
            if clock_path.exists():
                if self.allocation_identity is None:raise ContractError('D54 activity started without its original allocation claim')
                c=read(clock_path);self._worker(c);start,end=c.get('started_monotonic'),c.get('deadline_monotonic')
                if (c.get('scope_sha256')!=self.scope_sha256 or type(start) not in (int,float) or not math.isfinite(start)
                        or type(end) not in (int,float) or end!=start+self.scope.get('diagnostic_development_seconds',3600) or start>self.clock()+.1):
                    raise ContractError('D54 original development activity clock changed')
                identity=digest(c)
                if self.clock_identity is not None and self.clock_identity!=identity:raise ContractError('D54 development deadline was renewed')
                self.clock_identity=identity;self._accepted_clock(c)
                if self.clock()>=end and self.deadline_cleanup is None:
                    if self.cleanup_end is None:self.cleanup_end=end+120
                    self.deadline_cleanup=self.recover((self.scope['audit_directories'][0],))
                if self.cleanup_end is not None and self.clock()>=self.cleanup_end:
                    raise TimeoutError('D54 original development release allowance expired')
            path=self.root/(PREFIX+'release-request.json')
            if not path.exists():return
            request=read(path);ready=self._worker(request)
            if (request.get('scope_sha256')!=self.scope_sha256 or request.get('schema')!='harbor-d54-development-release-request-v1'
                    or request.get('accepted_receipt_sha256')!=self.accepted_sha):
                raise ContractError('D54 development release changed the current timely acceptance')
            audit=Path(self.scope['audit_directories'][0]);owned=read(audit/'ownership.json')
            if not owned.get('uid') or owned['uid']!=request.get('pod_uid'):raise ContractError('D54 development release UID differs')
            if self.cleanup_end is None:self.cleanup_end=self.clock()+120
            cleanup=self.deadline_cleanup if self.deadline_cleanup is not None else self.recover((audit,))
            if self.clock()>=self.cleanup_end:raise TimeoutError('D54 independent release arrived after its original cleanup allowance')
            value=dict(schema='harbor-d54-development-release-v1',scope_sha256=self.scope_sha256,request_sha256=digest(request),
                pod_uid=owned['uid'],accepted_receipt_sha256=self.accepted_sha,owner_pid=os.getpid(),owner_start=self.scope['owner_start'],
                worker_pid=ready['worker_pid'],cleanup=cleanup,cleanup_confirmed=cleanup.get('cleanup_confirmed') is True)
            validate_development_release(value,self.scope_sha256,self.accepted_sha,owned['uid'])
            write(self.root/(PREFIX+'release.json'),value);self.release=value
        path=self.root/'d54-post-owner-request.json'
        if self.post is not None or not path.exists():return
        if self.accepted_sha is None:raise ContractError('D54 post cannot follow development without explicit acceptance')
        self.phase='post_request'
        request=read(path);self.post_request_sha256=digest(request);self._worker(request)
        self.phase='post_authenticate'
        identity,admission=authenticate_post_request(self.job.backend_factory,self.root,self.scope,request,self.release)
        s=self.scope
        scope=dict(schema=POST_SCHEMA,job_sha256=digest(identity),backend_id=identity['backend_id'],admission_sha256=admission.sha256,
            owner_pid=os.getpid(),owner_start=s['owner_start'],case_ids=list(self.job.case_ids),units=units(self.job.case_ids),
            audit_directories=s['audit_directories'][1:],queue_seconds=s['queue_seconds'],setup_seconds=s['setup_seconds'],
            cleanup_seconds=s['cleanup_seconds'],process_stop_seconds=120,not_before=s['not_before'],expires_at=s['expires_at'],
            development_request_sha256=digest(request),development_owner_sha256=self.scope_sha256)
        if first_case_stop(s):
            scope.update(stop_after_first_case=True,diagnostic_allowed_units=list(s['diagnostic_allowed_units']))
        if 'pod_create_seconds' in s:
            scope['pod_create_seconds']=s['pod_create_seconds']
        self.phase='post_construct'
        self.post=OwnerService(self.root,scope,api_factory=self.api_factory,clock=self.clock)
        self.phase='post_publish'
        write(self.root/'d54-owner-scope.json',scope)
        self.phase='post_start';self.post.start();self.phase='post_running'
    def start(self):
        if self.thread is not None:raise ContractError('D54 development owner cannot restart')
        def serve():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                self.error=type(exc).__name__
                if not (self.root/'owner-stop.json').exists():
                    write(self.root/'owner-stop.json',dict(reason='d54_development_owner_error',
                        error_type=self.error,error=_safe_owner_error(exc),phase=self.phase,
                        request_sha256=self.post_request_sha256,thread_name=threading.current_thread().name))
                try:self.recover()
                finally:self.stop.set()
        self.thread=threading.Thread(target=serve,name='d54-development-owner',daemon=True);self.thread.start()
    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=120)
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False,reason='d54_development_owner_still_running')
        if self.post is not None:
            result=self.post.cleanup()
            if result.get('cleanup_confirmed') is not True:return result
        return self.recover()
