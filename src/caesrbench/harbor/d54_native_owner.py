"""Independent D5.4 owner: one case chain, original clocks and exact UID cleanup."""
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

SCHEMA='harbor-d54-owner-v2'




def units(case_ids):
    if len(case_ids)!=12 or len(set(case_ids))!=12:raise ContractError('Original D5.4 twelve-case owner scope required')
    result=[]
    for index,case in enumerate(case_ids):
        result.append(dict(unit_id=f'case_{index:02d}_execution',case_id=case,seconds=EXECUTION_SECONDS,
            members=['execution'],limits=[EXECUTION_SECONDS]))
        result.append(dict(unit_id=f'case_{index:02d}_judge',case_id=case,seconds=600,
            members=['judge'],limits=[600]))
    return result



def first_case_stop(scope):
    """Immutable additional restriction; original twelve-case plan stays intact."""
    if 'stop_after_first_case' not in scope and 'diagnostic_allowed_units' not in scope:
        return False
    if (scope.get('stop_after_first_case') is not True
            or scope.get('diagnostic_allowed_units')!=['case_00_execution','case_00_judge']
            or len(scope.get('case_ids',[]))!=12 or len(set(scope['case_ids']))!=12):
        raise ContractError('D54 first-case diagnostic restriction changed')
    return True


def check_topology(scope,root,released):
    """Exactly one original case-chain slot, group release before judge."""
    limited=first_case_stop(scope)
    active=[]
    for index,case in enumerate(scope['case_ids']):
        group=f'case_{index:02d}_execution';judge=f'case_{index:02d}_judge'
        group_started=(root/'d54-owner'/group/'allocation.json').exists()
        judge_started=(root/'d54-owner'/judge/'allocation.json').exists()
        if limited and index and (group_started or judge_started):
            raise ContractError('D54 first-case diagnostic forbids later allocation')
        if judge_started and (not group_started or group not in released):
            raise ContractError('D5.4 judge started before independent group release')
        if group_started and judge not in released:active.append(case)
    if len(active)>1:raise ContractError('D5.4 original one case-chain slot exceeded')
    return active


def validate_release(proof,*,unit_id,lease_id,scope_sha256,admission_sha256,require_success=False):
    for key,value in [('unit_id',unit_id),('lease_id',lease_id),('scope_sha256',scope_sha256),('admission_sha256',admission_sha256)]:
        if not isinstance(proof,dict) or proof.get(key)!=value:raise ContractError('D5.4 owner release identity changed')
    FileIdentity('scope',scope_sha256);FileIdentity('admission',admission_sha256)
    if (proof.get('schema')!='harbor-d54-owner-release-v1' or proof.get('cleanup_confirmed') is not True
            or any(type(proof.get(k)) is not int or proof[k]<=0 for k in ('owner_pid','worker_pid'))
            or proof['owner_pid']==proof['worker_pid']
            or any(not isinstance(proof.get('pod_identity',{}).get(k),str) or not proof['pod_identity'][k]
                   for k in ('uid','name','namespace'))
            or proof.get('pod_identity',{}).get('uid')!=lease_id
            or require_success and proof.get('activity_completed') is not True):
        raise ContractError('D5.4 independent release unconfirmed')
    cleanup=proof.get('cleanup',{});pods=cleanup.get('pods',[]);workloads=cleanup.get('workloads',[])
    if (cleanup.get('cleanup_confirmed') is not True or len(pods)!=1 or len(workloads)!=1
            or pods[0].get('cleanup_confirmed') is not True or workloads[0].get('cleanup_confirmed') is not True
            or workloads[0].get('pod_uid')!=lease_id or pods[0].get('uid',lease_id)!=lease_id
            or pods[0].get('name',proof['pod_identity']['name'])!=proof['pod_identity']['name']
            or not pods[0].get('receipt') or not workloads[0].get('audit_directory')
            or str(Path(pods[0]['receipt']).parent)!=workloads[0]['audit_directory']):
        raise ContractError('D5.4 owner lacks exact single-attempt Pod/Workload absence')
    return proof


class OwnerClient:
    recording_only=False
    def __init__(self,root,scope_sha256):
        self.root=_trusted(root);self.scope=read(self.root/'d54-owner-scope.json');self.scope_sha256=scope_sha256
        if self.scope.get('schema')!=SCHEMA or digest(self.scope)!=scope_sha256:
            raise ContractError('D5.4 parent scope changed')
        if self.scope.get('units')!=units(self.scope['case_ids']):raise ContractError('D5.4 parent topology changed')
    def check(self,*,allocation=True):
        if digest(read(self.root/'d54-owner-scope.json'))!=self.scope_sha256:
            raise ContractError('D5.4 immutable owner scope changed')
        ready=read(self.root/'controller_monitor_ready.json')
        if (self.scope['owner_pid']!=os.getppid() or process_start(os.getppid())!=self.scope['owner_start']
                or ready['pid']!=os.getppid() or ready['worker_pid']!=os.getpid()
                or ready['worker_start']!=process_start(os.getpid())):
            raise ContractError('D5.4 independent parent is not monitoring this worker')
        if allocation and ((self.root/'d54-owner-stop.json').exists()
                or not self.scope['not_before']<=time.time()<self.scope['expires_at']):
            raise ContractError('D5.4 owner finite allocation window closed')
        return True
    def folder(self,unit):
        if unit not in {r['unit_id'] for r in self.scope['units']}:raise ContractError('Unknown D5.4 owner unit')
        p=self.root/'d54-owner'/unit;p.mkdir(parents=True,exist_ok=True);return p
    def claim_allocation(self,unit):
        self.check()
        if first_case_stop(self.scope) and unit not in self.scope['diagnostic_allowed_units']:
            _write(self.root/'d54-first-case-stop.json',dict(scope_sha256=self.scope_sha256,
                rejected_unit=unit,reason='explicit_first_case_boundary',before_transport=True))
            raise ContractError('D54 diagnostic stopped before a later case allocation')
        released={spec['unit_id'] for spec in self.scope['units']
            if (self.root/'d54-owner'/spec['unit_id']/'release.json').exists()}
        # Validate any predecessor release; mere file existence is insufficient.
        for done in released:
            proof=read(self.root/'d54-owner'/done/'release.json')
            validate_release(proof,unit_id=done,lease_id=proof.get('lease_id'),scope_sha256=self.scope_sha256,
                admission_sha256=self.scope['admission_sha256'],require_success=True)
        spec=next((r for r in self.scope['units'] if r['unit_id']==unit),None)
        if spec is None:raise ContractError('Unknown D5.4 allocation unit')
        active=check_topology(self.scope,self.root,released)
        if spec['members']==['judge']:
            group=unit.removesuffix('_judge')+'_execution'
            if group not in released:raise ContractError('D5.4 judge requires independent group release')
        elif spec['case_id'] not in active and len(active)>=1:
            raise ContractError('D5.4 original one case-chain slot exceeded')
        _write(self.folder(unit)/'allocation.json',dict(scope_sha256=self.scope_sha256,
            unit_id=unit,started_monotonic=time.monotonic()))

    def budget(self,unit,started,deadline,*,pair_sha256=None):
        if unit.endswith('_execution'):FileIdentity('pair',pair_sha256)
        elif pair_sha256 is not None:raise ContractError('D54 judge has no split pair authority')
        self.check();_write(self.folder(unit)/'budget.json',dict(scope_sha256=self.scope_sha256,
            unit_id=unit,started_monotonic=started,deadline_monotonic=deadline,pair_sha256=pair_sha256))
    def completion(self,unit,proof):
        if not unit.endswith('_execution'):raise ContractError('D54 completion proof is execution-only')
        self.check(allocation=False);_write(self.folder(unit)/'completion-proof.json',dict(
            scope_sha256=self.scope_sha256,unit_id=unit,proof=proof))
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
        request=dict(schema='harbor-d54-owner-release-request-v1',scope_sha256=self.scope_sha256,
            unit_id=unit,lease_id=lease_id,worker_pid=os.getpid(),worker_start=process_start(os.getpid()),activity_completed=activity_completed)
        _write(folder/'release-request.json',request);end=time.monotonic()+self.scope['cleanup_seconds']
        while not (folder/'release.json').exists():
            self.check(allocation=False)
            if time.monotonic()>=end:raise TimeoutError('D5.4 independent owner release timeout')
            await asyncio.sleep(.025)
        proof=read(folder/'release.json')
        if proof.get('request_sha256')!=digest(request):raise ContractError('D5.4 owner answered another release')
        return validate_release(proof,unit_id=unit,lease_id=lease_id,scope_sha256=self.scope_sha256,
            admission_sha256=self.scope['admission_sha256'],require_success=activity_completed)


class OwnerService:
    def __init__(self,root,scope,*,api_factory=None,clock=time.monotonic):
        self.root=_trusted(root);self.scope=scope;self.scope_sha256=digest(scope)
        self.api_factory=api_factory;self.clock=clock;self.stop=threading.Event();self.thread=None;self.released=[]
        if (scope.get('schema')!=SCHEMA or scope.get('owner_pid')!=os.getpid()
                or scope.get('units')!=units(scope['case_ids']) or len(scope.get('audit_directories',[]))!=24
                or type(scope.get('process_stop_seconds')) is not int or scope['process_stop_seconds']!=120
                or any(type(scope.get(k)) not in (int,float) or not math.isfinite(scope[k]) or scope[k]<=0
                       for k in ('queue_seconds','setup_seconds','cleanup_seconds'))):
            raise ContractError('D5.4 fixed independent parent scope required')
        if ('pod_create_seconds' in scope and (type(scope['pod_create_seconds']) is not int
                or not 1<=scope['pod_create_seconds']<=900)):
            raise ContractError('Explicit finite Pod creation allowance required')
        first_case_stop(scope)
        self.audits={unit['unit_id']:_trusted(path) for unit,path in zip(scope['units'],scope['audit_directories'])}
        if len(set(self.audits.values()))!=24 or any(not p.is_relative_to(self.root) or p==self.root for p in self.audits.values()):
            raise ContractError('D5.4 exact unique owner audit paths required')
    def recover(self,unit=None):
        from .harbor_supervisor import cleanup_resources
        return cleanup_resources(self.root,(),seconds=self.scope['cleanup_seconds'],api_factory=self.api_factory,
            _audit_directories=tuple(self.audits.values()) if unit is None else (self.audits[unit],))
    def halt(self,reason,unit,*,error=None):
        if not (self.root/'d54-owner-stop.json').exists():
            value=dict(reason=reason,unit_id=unit,observed_monotonic=self.clock())
            if error is not None:value['error']=error
            _write(self.root/'d54-owner-stop.json',value)
        self.stop.set();self.recover()
    def activity(self,spec,folder):
        if not (folder/'budget.json').exists():return False
        budget=read(folder/'budget.json');start=budget.get('started_monotonic');end=budget.get('deadline_monotonic')
        if (budget.get('scope_sha256')!=self.scope_sha256 or budget.get('unit_id')!=spec['unit_id']
                or type(start) not in (int,float) or not math.isfinite(start) or start>self.clock()+.1
                or end!=start+spec['seconds']):raise ContractError('D54 original unit clock changed')
        stage=spec['members'][0];execution=stage=='execution'
        if execution:FileIdentity('pair',budget.get('pair_sha256'))
        elif budget.get('pair_sha256') is not None:raise ContractError('D54 judge cannot claim split completion')
        ceiling=end+(self.scope['process_stop_seconds'] if execution else 0)
        started=folder/'00-start.json';done=folder/'00-end.json';finished=folder/'finished.json'
        if not started.exists():
            if self.clock()>=end:self.halt('unit_deadline',spec['unit_id'])
            return False
        row=read(started);a=row.get('started_monotonic');b=row.get('effective_deadline_monotonic')
        if (row.get('scope_sha256')!=self.scope_sha256 or row.get('index')!=0 or row.get('stage_id')!=stage
                or a!=start or b!=end):raise ContractError('D54 original single-stage authority changed')
        if not done.exists():
            if self.clock()>=ceiling:self.halt('original_cleanup_deadline' if execution else 'member_deadline',spec['unit_id'])
            return False
        row=read(done);stop=row.get('finished_monotonic');status=row.get('status')
        if (row.get('scope_sha256')!=self.scope_sha256 or row.get('index')!=0 or row.get('process_cleanup_confirmed') is not True
                or type(stop) not in (int,float) or not math.isfinite(stop) or not start<=stop<ceiling
                or status not in (('completed','candidate_failed') if execution else ('completed',))):
            raise ContractError('D54 terminal process outcome/clock is unconfirmed')
        if execution and stop>=end:
            wrapped=read(folder/'completion-proof.json');proof=wrapped.get('proof',{})
            schema=proof.get('schema')
            if (wrapped.get('scope_sha256')!=self.scope_sha256 or wrapped.get('unit_id')!=spec['unit_id']
                    or schema not in ('harbor-d54-bounded-timeout-proof-v1','harbor-d54-bounded-validated-completion-v1')
                    or proof.get('prepared_pair_sha256')!=budget['pair_sha256'] or proof.get('case_id')!=spec['case_id']
                    or proof.get('activity_deadline_monotonic')!=end or proof.get('process_writers_stopped') is not True
                    or proof.get('resource_lease_released') is not False or proof.get('judge_authorized') is not False
                    or type(proof.get('parent_observed_monotonic')) not in (int,float)
                    or not start<=proof['parent_observed_monotonic']<=stop
                    or type(proof.get('cleanup_deadline_monotonic')) not in (int,float)
                    or not stop<proof['cleanup_deadline_monotonic']<=ceiling):
                raise ContractError('D54 late completion lacks its exact bounded original proof')
            identity=read(self.audits[spec['unit_id']]/'ownership.json')
            if proof.get('lease_id')!=identity.get('uid'):raise ContractError('D54 completion belongs to another Pod UID')
            if schema=='harbor-d54-bounded-validated-completion-v1':
                if (type(proof.get('validation_parent_observed_monotonic')) not in (int,float)
                        or not start<=proof['validation_parent_observed_monotonic']<end
                        or (proof.get('status')=='valid')!=(status=='completed')):
                    raise ContractError('D54 normal validation was not observed before the original deadline')
                if status=='completed':FileIdentity('prediction.npz',proof.get('prediction_sha256'))
            elif status!='candidate_failed' or proof.get('status')!='timeout' or proof.get('normal_output_accepted') is not False:
                raise ContractError('D54 original timeout cannot publish normal output')
        if finished.exists():
            row=read(finished)
            if (row.get('scope_sha256')!=self.scope_sha256 or type(row.get('finished_monotonic')) not in (int,float)
                    or not stop<=row['finished_monotonic']<ceiling):raise ContractError('D54 unit finish exceeded original protection')
            return True
        if self.clock()>=ceiling:self.halt('original_cleanup_deadline' if execution else 'unit_deadline',spec['unit_id'])
        return False
    def tick(self):
        check_topology(self.scope,self.root,self.released)
        for spec in self.scope['units']:
            unit=spec['unit_id']
            if unit in self.released:continue
            folder=self.root/'d54-owner'/unit
            if not folder.exists():continue
            if not (folder/'allocation.json').exists():
                published=any(not p.name.startswith('.publish-') for p in folder.iterdir())
                # The exclusive complete claim can appear during directory
                # enumeration. Validate it below rather than using stale absence.
                if not (folder/'allocation.json').exists():
                    if not published:continue
                    raise ContractError('D5.4 activity lacks allocation claim')
            allocation=read(folder/'allocation.json')
            began=allocation.get('started_monotonic')
            if (allocation.get('scope_sha256')!=self.scope_sha256 or allocation.get('unit_id')!=unit
                    or type(began) not in (int,float) or not math.isfinite(began) or began>self.clock()+.1):
                raise ContractError('D5.4 allocation claim changed')
            if not (folder/'budget.json').exists() and self.clock()>=began+self.scope.get('pod_create_seconds',0)+self.scope['queue_seconds']+self.scope['setup_seconds']:
                self.halt('queue_setup_deadline',unit);return
            request_path=folder/'release-request.json'
            request=read(request_path) if request_path.exists() else None
            # Read terminal state after an observed immutable release request.
            # A request published later is handled on the next bounded tick.
            completed=self.activity(spec,folder)
            if request is None:continue
            ready=read(self.root/'controller_monitor_ready.json')
            if (request.get('schema')!='harbor-d54-owner-release-request-v1'
                    or request.get('scope_sha256')!=self.scope_sha256 or request.get('unit_id')!=unit
                    or request.get('worker_pid')!=ready['worker_pid'] or request.get('worker_start')!=ready['worker_start']
                    or request.get('worker_pid')==os.getpid() or request.get('activity_completed')!=completed):
                raise ContractError('D5.4 release request identity changed')
            identity=read(self.audits[unit]/'ownership.json')
            if not identity.get('uid') or identity['uid']!=request.get('lease_id'):
                raise ContractError('D5.4 exact allocated Pod UID required')
            cleanup=self.recover(unit)
            proof=dict(schema='harbor-d54-owner-release-v1',unit_id=unit,scope_sha256=self.scope_sha256,
                admission_sha256=self.scope['admission_sha256'],request_sha256=digest(request),lease_id=identity['uid'],
                pod_identity=identity,owner_pid=os.getpid(),worker_pid=ready['worker_pid'],cleanup=cleanup,
                cleanup_confirmed=cleanup.get('cleanup_confirmed') is True,activity_completed=completed)
            validate_release(proof,unit_id=unit,lease_id=identity['uid'],scope_sha256=self.scope_sha256,
                admission_sha256=self.scope['admission_sha256'])
            _write(folder/'release.json',proof);self.released.append(unit)
    def start(self):
        if self.thread is not None:raise ContractError('D5.4 owner cannot restart')
        def run():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                from .harbor_supervisor import safe_worker_error
                try:self.halt(type(exc).__name__,None,error=safe_worker_error(exc))
                finally:self.stop.set()
        self.thread=threading.Thread(target=run,daemon=True,name='d54-independent-owner');self.thread.start()
    def cleanup(self,_root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False,reason='owner_thread_still_running')
        return self.recover()
