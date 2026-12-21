"""Independent parent-owned D4.3 activity and Pod/Workload release supervision.

Worker messages cannot authorize the next lease. Only the live parent writes
release proofs after the shared exact-owner/UID recovery has confirmed absence.
"""
import asyncio
import json
import math
import os
from pathlib import Path
import threading
import time

from .artifact_groups import _trusted
from .owner_messages import write as _write
from .schema import ContractError, FileIdentity, digest

SCHEMA='harbor-d43-owner-v1'
STAGES=('execution','judge')


def read(path):
    path=_trusted(path)
    if path.stat().st_size>16*1024**2:raise ContractError('Oversized D4.3 owner message')
    return json.loads(path.read_bytes())


def process_start(pid):
    return int(Path('/proc',str(pid),'stat').read_text().rpartition(')')[2].split()[19])


def validate_release(proof, *, stage=None, lease_id=None, scope_sha256=None, admission_sha256=None, require_success=False):
    if (not isinstance(proof,dict) or proof.get('schema')!='harbor-d43-owner-release-v1'
            or proof.get('stage_id') not in STAGES or proof.get('cleanup_confirmed') is not True
            or proof.get('owner_pid')==proof.get('worker_pid')
            or any(type(proof.get(k)) is not int or proof[k]<=0 for k in ('owner_pid','worker_pid'))
            or any(not isinstance(proof.get('pod_identity',{}).get(k),str) or not proof['pod_identity'][k]
                   for k in ('uid','name','namespace'))
            or proof['pod_identity']['uid']!=proof.get('lease_id')
            or proof.get('cleanup',{}).get('cleanup_confirmed') is not True
            or len(proof['cleanup'].get('pods',[]))!=1 or len(proof['cleanup'].get('workloads',[]))!=1
            or any(row.get('cleanup_confirmed') is not True
                   for row in (*proof['cleanup']['pods'],*proof['cleanup']['workloads']))
            or require_success and proof.get('activity_completed') is not True):
        raise ContractError('Independent D4.3 release is unconfirmed')
    pod=proof['cleanup']['pods'][0];workload=proof['cleanup']['workloads'][0]
    if (workload.get('pod_uid')!=proof['lease_id']
            or pod.get('uid',proof['lease_id'])!=proof['lease_id']
            or pod.get('name',proof['pod_identity']['name'])!=proof['pod_identity']['name']
            or not pod.get('receipt') or not workload.get('audit_directory')
            or str(Path(pod['receipt']).parent)!=workload['audit_directory']):
        raise ContractError('D4.3 cleanup proof belongs to another resource')
    for key,value in (('stage_id',stage),('lease_id',lease_id),('scope_sha256',scope_sha256),('admission_sha256',admission_sha256)):
        if value is not None and proof.get(key)!=value:raise ContractError('D4.3 owner release identity changed')
    return proof


class OwnerClient:
    """Worker-side client of one already-running independent parent."""
    recording_only=False

    def __init__(self,root,scope_sha256):
        self.root=_trusted(root);self.scope_sha256=scope_sha256
        self.scope=read(self.root/'owner-scope.json')
        if digest(self.scope)!=scope_sha256 or self.scope.get('schema')!=SCHEMA:
            raise ContractError('D4.3 parent scope identity changed')

    def check(self, *, allocation=True):
        scope=read(self.root/'owner-scope.json')
        if digest(scope)!=self.scope_sha256:raise ContractError('D4.3 owner scope changed')
        ready=read(self.root/'controller_monitor_ready.json')
        if (scope['owner_pid']!=os.getppid() or process_start(os.getppid())!=scope['owner_start']
                or ready['pid']!=os.getppid() or ready['worker_pid']!=os.getpid()
                or ready['worker_start']!=process_start(os.getpid())):
            raise ContractError('Independent D4.3 parent is not monitoring this worker')
        if allocation and ((self.root/'owner-stop.json').exists()
                or not scope['not_before']<=time.time()<scope['expires_at']):
            raise ContractError('D4.3 owner allocation window closed')
        return True

    def folder(self,stage):
        if stage not in STAGES:raise ContractError('Unknown D4.3 owner stage')
        folder=self.root/'owner'/stage;folder.mkdir(parents=True,exist_ok=True)
        return folder

    def budget(self,stage,started,deadline):
        self.check()
        if deadline!=started+(2280 if stage=='execution' else 300):
            raise ContractError('D4.3 original stage deadline changed')
        _write(self.folder(stage)/'budget.json',dict(scope_sha256=self.scope_sha256,stage_id=stage,
            started_monotonic=started,deadline_monotonic=deadline))

    def begin(self,stage,index,case,started,deadline):
        self.check()
        _write(self.folder(stage)/(f'{index:02d}-start.json'),dict(scope_sha256=self.scope_sha256,
            stage_id=stage,index=index,case_id=case,started_monotonic=started,effective_deadline_monotonic=deadline))

    def end(self,stage,index,*,clean):
        self.check(allocation=False)
        _write(self.folder(stage)/(f'{index:02d}-end.json'),dict(scope_sha256=self.scope_sha256,
            index=index,finished_monotonic=time.monotonic(),process_cleanup_confirmed=clean))

    def finish(self,stage,finished):
        self.check(allocation=False)
        _write(self.folder(stage)/'finished.json',dict(scope_sha256=self.scope_sha256,
            finished_monotonic=finished))

    async def release(self,stage,lease_id,*,backend_closed,activity_completed):
        self.check(allocation=False)
        folder=self.folder(stage)
        request=dict(schema='harbor-d43-owner-release-request-v1',scope_sha256=self.scope_sha256,
            stage_id=stage,lease_id=lease_id,worker_pid=os.getpid(),worker_start=process_start(os.getpid()),
            backend_closed=backend_closed,activity_completed=activity_completed)
        _write(folder/'release-request.json',request)
        end=time.monotonic()+self.scope['cleanup_seconds']
        while not (folder/'release.json').exists():
            self.check(allocation=False)
            if time.monotonic()>=end:raise TimeoutError('D4.3 independent owner release timed out')
            await asyncio.sleep(.025)
        proof=read(folder/'release.json')
        if proof.get('request_sha256')!=digest(request):raise ContractError('D4.3 owner answered another request')
        return validate_release(proof,stage=stage,lease_id=lease_id,scope_sha256=self.scope_sha256,
            admission_sha256=self.scope['admission_sha256'])


class OwnerService:
    """Parent thread; uses independent exact-UID APIs, never worker cleanup booleans."""
    def __init__(self,root,scope,*,api_factory=None,clock=time.monotonic):
        self.root=_trusted(root);self.scope=scope;self.scope_sha256=digest(scope)
        self.api_factory=api_factory;self.clock=clock;self.stop=threading.Event()
        self.thread=None;self.released=set();self.error=None
        if scope.get('schema')!=SCHEMA or scope.get('owner_pid')!=os.getpid():
            raise ContractError('D4.3 owner service must run in its declared parent')

    def audit(self,stage):
        if 'audit_directories' in self.scope:
            rows=self.scope['audit_directories']
            if not isinstance(rows,dict) or set(rows)!=set(STAGES):raise ContractError('Exact D4.3 audit mapping required')
            path=_trusted(rows[stage])
            if not path.is_relative_to(self.root):raise ContractError('D4.3 audit escaped its owner root')
            return path
        return self.root/'native'/stage/'backend'

    def recover(self,stages=STAGES):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(self.audit(s) for s in stages))

    def _stop(self,reason,stage):
        if not (self.root/'owner-stop.json').exists():
            _write(self.root/'owner-stop.json',dict(reason=reason,stage_id=stage,observed_monotonic=self.clock()))
        self.recover((stage,))
        self.stop.set()

    def _activities(self,stage,folder):
        budget_path=folder/'budget.json'
        if not budget_path.exists():return False
        budget=read(budget_path);limit=2280 if stage=='execution' else 300
        start,end=budget.get('started_monotonic'),budget.get('deadline_monotonic')
        if (budget.get('scope_sha256')!=self.scope_sha256 or budget.get('stage_id')!=stage
                or type(start) not in (int,float) or not math.isfinite(start)
                or end!=start+limit or start>self.clock()+.1):
            raise ContractError('D4.3 owner rejected stage deadline')
        cases=self.scope['case_ids'] if stage=='execution' else [None]
        complete=0;previous_finish=start
        for index,case in enumerate(cases):
            path=folder/(f'{index:02d}-start.json')
            if not path.exists():break
            row=read(path);a,b=row.get('started_monotonic'),row.get('effective_deadline_monotonic')
            if (row.get('scope_sha256')!=self.scope_sha256 or row.get('stage_id')!=stage
                    or row.get('index')!=index or row.get('case_id')!=case
                    or type(a) not in (int,float) or not math.isfinite(a)
                    or not previous_finish<=a<b<=min(a+(180 if stage=='execution' else 300),end)):
                raise ContractError('D4.3 owner rejected case deadline/order')
            done=folder/(f'{index:02d}-end.json')
            if not done.exists():
                if self.clock()>=b:self._stop('member_deadline',stage)
                break
            finished=read(done)
            if (finished.get('scope_sha256')!=self.scope_sha256 or finished.get('index')!=index
                    or finished.get('process_cleanup_confirmed') is not True
                    or not a<=finished.get('finished_monotonic',-1)<b):
                raise ContractError('D4.3 member process termination/deadline unconfirmed')
            complete+=1;previous_finish=finished['finished_monotonic']
        finished_path=folder/'finished.json'
        if finished_path.exists():
            row=read(finished_path)
            if (complete!=len(cases) or row.get('scope_sha256')!=self.scope_sha256
                    or not previous_finish<=row.get('finished_monotonic',-1)<end):
                raise ContractError('D4.3 finished stage lacks complete original activity')
            return True
        if self.clock()>=end:self._stop('batch_deadline',stage)
        return False

    def tick(self):
        for stage in STAGES:
            if stage in self.released:continue
            folder=self.root/'owner'/stage
            if stage=='judge' and 'execution' not in self.released:
                if folder.exists():raise ContractError('Judge requested before independent execution release')
                return
            completed=self._activities(stage,folder)
            request_path=folder/'release-request.json'
            if not request_path.exists():return
            request=read(request_path)
            ready=read(self.root/'controller_monitor_ready.json')
            if (request.get('schema')!='harbor-d43-owner-release-request-v1'
                    or request.get('scope_sha256')!=self.scope_sha256 or request.get('stage_id')!=stage
                    or request.get('worker_pid')!=ready['worker_pid']
                    or request.get('worker_start')!=ready['worker_start']
                    or request.get('worker_pid')==os.getpid()
                    or request.get('activity_completed')!=completed):
                raise ContractError('D4.3 owner release request identity changed')
            identity=read(self.audit(stage)/'ownership.json')
            if not identity.get('uid') or identity['uid']!=request.get('lease_id'):
                raise ContractError('D4.3 release does not match the actual Pod UID')
            cleanup=self.recover((stage,))
            proof=dict(schema='harbor-d43-owner-release-v1',scope_sha256=self.scope_sha256,
                request_sha256=digest(request),stage_id=stage,lease_id=identity['uid'],pod_identity=identity,
                admission_sha256=self.scope['admission_sha256'],
                owner_pid=os.getpid(),owner_start=self.scope['owner_start'],worker_pid=ready['worker_pid'],
                cleanup=cleanup,cleanup_confirmed=cleanup.get('cleanup_confirmed') is True,
                activity_completed=completed,observed_monotonic=self.clock())
            validate_release(proof,stage=stage,lease_id=identity['uid'],scope_sha256=self.scope_sha256)
            _write(folder/'release.json',proof);self.released.add(stage)

    def start(self):
        if self.thread is not None:raise ContractError('D4.3 owner service cannot restart')
        def serve():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                self.error=type(exc).__name__
                if not (self.root/'owner-stop.json').exists():
                    _write(self.root/'owner-stop.json',dict(reason='owner_error',error_type=self.error))
                try:self.recover()
                finally:self.stop.set()
        self.thread=threading.Thread(target=serve,name='d43-independent-owner',daemon=True);self.thread.start()

    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():
            return dict(cleanup_confirmed=False,reason='owner_service_still_running')
        return self.recover()
