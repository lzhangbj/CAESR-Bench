"""Independent fixed-25-unit D5.2 owner: original clocks and exact UID cleanup."""
from .d5_time_policy import EXECUTION_SECONDS
import asyncio
import math
import os
from pathlib import Path
import threading
import time

from .artifact_groups import _trusted
from .owner_messages import write as _write
from .d43_native_owner import read,process_start
from .schema import ContractError,FileIdentity,digest

SCHEMA='harbor-d52-owner-v1'


def units(case_ids):
    if len(case_ids)!=12 or len(set(case_ids))!=12:raise ContractError('Original D5.2 twelve-case owner scope required')
    result=[dict(unit_id='gate',case_id='D2_box_diagonal',seconds=EXECUTION_SECONDS,members=['gate_compile','gate_rollout'],limits=[EXECUTION_SECONDS,EXECUTION_SECONDS])]
    for index,case in enumerate(case_ids):
        for stage,seconds in [('execution',EXECUTION_SECONDS),('judge',600)]:
            result.append(dict(unit_id=f'case_{index:02d}_{stage}',case_id=case,seconds=seconds,members=[stage],limits=[seconds]))
    return result


def validate_release(proof,*,unit_id,lease_id,scope_sha256,admission_sha256,require_success=False):
    for key,value in [('unit_id',unit_id),('lease_id',lease_id),('scope_sha256',scope_sha256),('admission_sha256',admission_sha256)]:
        if not isinstance(proof,dict) or proof.get(key)!=value:raise ContractError('D5.2 owner release identity changed')
    FileIdentity('scope',scope_sha256);FileIdentity('admission',admission_sha256)
    if (proof.get('schema')!='harbor-d52-owner-release-v1' or proof.get('cleanup_confirmed') is not True
            or any(type(proof.get(k)) is not int or proof[k]<=0 for k in ('owner_pid','worker_pid'))
            or proof['owner_pid']==proof['worker_pid']
            or any(not isinstance(proof.get('pod_identity',{}).get(k),str) or not proof['pod_identity'][k]
                   for k in ('uid','name','namespace'))
            or proof.get('pod_identity',{}).get('uid')!=lease_id
            or require_success and proof.get('activity_completed') is not True):
        raise ContractError('D5.2 independent release unconfirmed')
    cleanup=proof.get('cleanup',{});pods=cleanup.get('pods',[]);workloads=cleanup.get('workloads',[])
    if (cleanup.get('cleanup_confirmed') is not True or len(pods)!=1 or len(workloads)!=1
            or pods[0].get('cleanup_confirmed') is not True or workloads[0].get('cleanup_confirmed') is not True
            or workloads[0].get('pod_uid')!=lease_id or pods[0].get('uid',lease_id)!=lease_id
            or pods[0].get('name',proof['pod_identity']['name'])!=proof['pod_identity']['name']
            or not pods[0].get('receipt') or not workloads[0].get('audit_directory')
            or str(Path(pods[0]['receipt']).parent)!=workloads[0]['audit_directory']):
        raise ContractError('D5.2 owner lacks exact single-attempt Pod/Workload absence')
    return proof


class OwnerClient:
    recording_only=False
    def __init__(self,root,scope_sha256):
        self.root=_trusted(root);self.scope=read(self.root/'d52-owner-scope.json');self.scope_sha256=scope_sha256
        if self.scope.get('schema')!=SCHEMA or digest(self.scope)!=scope_sha256:
            raise ContractError('D5.2 parent scope changed')
        if self.scope.get('units')!=units(self.scope['case_ids']):raise ContractError('D5.2 parent topology changed')
    def check(self,*,allocation=True):
        if digest(read(self.root/'d52-owner-scope.json'))!=self.scope_sha256:
            raise ContractError('D5.2 immutable owner scope changed')
        ready=read(self.root/'controller_monitor_ready.json')
        if (self.scope['owner_pid']!=os.getppid() or process_start(os.getppid())!=self.scope['owner_start']
                or ready['pid']!=os.getppid() or ready['worker_pid']!=os.getpid()
                or ready['worker_start']!=process_start(os.getpid())):
            raise ContractError('D5.2 independent parent is not monitoring this worker')
        if allocation and ((self.root/'d52-owner-stop.json').exists()
                or not self.scope['not_before']<=time.time()<self.scope['expires_at']):
            raise ContractError('D5.2 owner finite allocation window closed')
        return True
    def folder(self,unit):
        if unit not in {r['unit_id'] for r in self.scope['units']}:raise ContractError('Unknown D5.2 owner unit')
        p=self.root/'d52-owner'/unit;p.mkdir(parents=True,exist_ok=True);return p
    def budget(self,unit,started,deadline):
        self.check();_write(self.folder(unit)/'budget.json',dict(scope_sha256=self.scope_sha256,
            unit_id=unit,started_monotonic=started,deadline_monotonic=deadline))
    def begin(self,unit,index,stage,started,deadline):
        self.check();_write(self.folder(unit)/f'{index:02d}-start.json',dict(scope_sha256=self.scope_sha256,
            index=index,stage_id=stage,started_monotonic=started,effective_deadline_monotonic=deadline))
    def end(self,unit,index,status,clean):
        self.check(allocation=False);_write(self.folder(unit)/f'{index:02d}-end.json',dict(scope_sha256=self.scope_sha256,
            index=index,status=status,process_cleanup_confirmed=clean,finished_monotonic=time.monotonic()))
    def finish(self,unit,finished):
        self.check(allocation=False);_write(self.folder(unit)/'finished.json',dict(scope_sha256=self.scope_sha256,finished_monotonic=finished))
    async def release(self,unit,lease_id,*,activity_completed):
        self.check(allocation=False);folder=self.folder(unit)
        request=dict(schema='harbor-d52-owner-release-request-v1',scope_sha256=self.scope_sha256,
            unit_id=unit,lease_id=lease_id,worker_pid=os.getpid(),worker_start=process_start(os.getpid()),activity_completed=activity_completed)
        _write(folder/'release-request.json',request);end=time.monotonic()+self.scope['cleanup_seconds']
        while not (folder/'release.json').exists():
            self.check(allocation=False)
            if time.monotonic()>=end:raise TimeoutError('D5.2 independent owner release timeout')
            await asyncio.sleep(.025)
        proof=read(folder/'release.json')
        if proof.get('request_sha256')!=digest(request):raise ContractError('D5.2 owner answered another release')
        return validate_release(proof,unit_id=unit,lease_id=lease_id,scope_sha256=self.scope_sha256,
            admission_sha256=self.scope['admission_sha256'],require_success=activity_completed)


class OwnerService:
    def __init__(self,root,scope,*,api_factory=None,clock=time.monotonic):
        self.root=_trusted(root);self.scope=scope;self.scope_sha256=digest(scope)
        self.api_factory=api_factory;self.clock=clock;self.stop=threading.Event();self.thread=None;self.released=[]
        if (scope.get('schema')!=SCHEMA or scope.get('owner_pid')!=os.getpid()
                or scope.get('units')!=units(scope['case_ids']) or len(scope.get('audit_directories',[]))!=25):
            raise ContractError('D5.2 fixed independent parent scope required')
        self.audits={unit['unit_id']:_trusted(path) for unit,path in zip(scope['units'],scope['audit_directories'])}
        if len(set(self.audits.values()))!=25 or any(not p.is_relative_to(self.root) or p==self.root for p in self.audits.values()):
            raise ContractError('D5.2 exact unique owner audit paths required')
    def recover(self,unit=None):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(self.audits.values()) if unit is None else (self.audits[unit],))
    def halt(self,reason,unit):
        if not (self.root/'d52-owner-stop.json').exists():
            _write(self.root/'d52-owner-stop.json',dict(reason=reason,unit_id=unit,observed_monotonic=self.clock()))
        self.stop.set();self.recover(unit)
    def activity(self,spec,folder):
        if not (folder/'budget.json').exists():return False
        budget=read(folder/'budget.json');start=budget.get('started_monotonic');end=budget.get('deadline_monotonic')
        if (budget.get('scope_sha256')!=self.scope_sha256 or budget.get('unit_id')!=spec['unit_id']
                or type(start) not in (int,float) or not math.isfinite(start) or start>self.clock()+.1
                or end!=start+spec['seconds']):raise ContractError('D5.2 original unit deadline changed')
        completed=False;previous=start
        for index,(stage,limit) in enumerate(zip(spec['members'],spec['limits'])):
            path=folder/f'{index:02d}-start.json'
            if not path.exists():break
            row=read(path);a=row.get('started_monotonic');b=row.get('effective_deadline_monotonic')
            if (row.get('scope_sha256')!=self.scope_sha256 or row.get('index')!=index or row.get('stage_id')!=stage
                    or type(a) not in (int,float) or not math.isfinite(a) or not previous<=a<b<=min(end,a+limit)):
                raise ContractError('D5.2 original member order/deadline changed')
            done=folder/f'{index:02d}-end.json'
            if not done.exists():
                if self.clock()>=b:self.halt('member_deadline',spec['unit_id'])
                break
            row=read(done);status=row.get('status');finish=row.get('finished_monotonic',-1)
            if (row.get('scope_sha256')!=self.scope_sha256 or row.get('index')!=index
                    or row.get('process_cleanup_confirmed') is not True or not a<=finish<b
                    or status not in (('completed',) if stage=='judge' else ('completed','candidate_failed'))):
                raise ContractError('D5.2 member outcome or termination unconfirmed')
            previous=finish
            if status=='candidate_failed' or index==len(spec['members'])-1:
                completed=True
                if any((folder/f'{n:02d}-start.json').exists() for n in range(index+1,len(spec['members']))):
                    raise ContractError('D5.2 continued a failed gate member')
                break
        if (folder/'finished.json').exists():
            row=read(folder/'finished.json')
            if (not completed or row.get('scope_sha256')!=self.scope_sha256
                    or not previous<=row.get('finished_monotonic',-1)<end):
                raise ContractError('D5.2 activity finish lacks its original complete prefix')
            return True
        if self.clock()>=end:self.halt('unit_deadline',spec['unit_id'])
        return False
    def tick(self):
        for spec in self.scope['units']:
            unit=spec['unit_id']
            if unit in self.released:continue
            folder=self.root/'d52-owner'/unit;completed=self.activity(spec,folder)
            request_path=folder/'release-request.json'
            if not request_path.exists():
                later=self.scope['units'][len(self.released)+1:]
                if any((self.root/'d52-owner'/s['unit_id']).exists() for s in later):
                    raise ContractError('D5.2 next unit started before independent release')
                return
            request=read(request_path);ready=read(self.root/'controller_monitor_ready.json')
            if (request.get('schema')!='harbor-d52-owner-release-request-v1'
                    or request.get('scope_sha256')!=self.scope_sha256 or request.get('unit_id')!=unit
                    or request.get('worker_pid')!=ready['worker_pid'] or request.get('worker_start')!=ready['worker_start']
                    or request.get('worker_pid')==os.getpid() or request.get('activity_completed')!=completed):
                raise ContractError('D5.2 release request identity changed')
            identity=read(self.audits[unit]/'ownership.json')
            if not identity.get('uid') or identity['uid']!=request.get('lease_id'):
                raise ContractError('D5.2 exact allocated Pod UID required')
            cleanup=self.recover(unit)
            proof=dict(schema='harbor-d52-owner-release-v1',unit_id=unit,scope_sha256=self.scope_sha256,
                admission_sha256=self.scope['admission_sha256'],request_sha256=digest(request),lease_id=identity['uid'],
                pod_identity=identity,owner_pid=os.getpid(),worker_pid=ready['worker_pid'],cleanup=cleanup,
                cleanup_confirmed=cleanup.get('cleanup_confirmed') is True,activity_completed=completed)
            validate_release(proof,unit_id=unit,lease_id=identity['uid'],scope_sha256=self.scope_sha256,
                admission_sha256=self.scope['admission_sha256'])
            _write(folder/'release.json',proof);self.released.append(unit)
    def start(self):
        if self.thread is not None:raise ContractError('D5.2 owner cannot restart')
        def run():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                try:self.halt(type(exc).__name__,None)
                finally:self.stop.set()
        self.thread=threading.Thread(target=run,daemon=True,name='d52-independent-owner');self.thread.start()
    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False,reason='owner_thread_still_running')
        return self.recover()
