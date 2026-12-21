"""One public rollout on a D54 development lease with one outer session clock.

This task-owned mechanism does not allocate a Pod or open a development factory
gate. All candidate interactions remain the original restricted facade. Static
runtime setup precedes task visibility; per-case setup consumes the session and
precedes the original <=1200s service/learner activity.
"""
from .d5_time_policy import EXECUTION_SECONDS
import asyncio
import json
from pathlib import Path
import time
from . import d54_native_control as control,d54_native_install as installer,d54_development_install as case_installer
from . import d54_development_retire as retirement
from .artifact_stream import transfer_tree
from .budgets import Deadline
from .development import DevelopmentSession
from .d54_development_clock import D54DevelopmentRollouts
from .d54_development_context import D54DevelopmentContext
from .d54_development_facade import FacadeRequest
from .d54_development_projection import D54DevelopmentProjection
from .d54_native_completion import verify_sealed_capture
from .d54_native_driver import D54SplitDriver
from .d54_native_pair import D54PreparedPair
from .d54_native_runtime import D54RoleRuntime,VALIDATION_SCHEMA
from .d54_split_pod import D54SplitSandbox
from .schema import ContractError,canonical_bytes,digest


class D54DevelopmentLease:
    def __init__(self,*,sandbox,runtime,transfer,package_root,context,development_seconds=3600):
        from .d54_development_budget import development_seconds as validate_seconds
        validate_seconds(None if development_seconds==3600 else development_seconds)
        if (not isinstance(sandbox,D54SplitSandbox) or sandbox.phase_seconds!=development_seconds
                or type(runtime) is not D54RoleRuntime or type(context) is not D54DevelopmentContext
                or sandbox._cleanup_seconds!=120):
            raise ContractError('Exact D54 identity-bound split development lease required')
        value=runtime.verify()
        if value['schema']!=VALIDATION_SCHEMA or value['partition']!=sandbox.partition.identity:
            raise ContractError('D54 original validator/runtime partition mismatch')
        self.sandbox=sandbox;self.runtime=runtime;self.transfer=transfer;self.context=context;self.package_root=package_root
        self.runtime_sha=runtime.receipt_sha256;self.installed=None;self.session=None;self.rollouts=None;self.current=None
        self.closed=False;self._uid=None;self.retired=[]

    @staticmethod
    def remaining(end):
        seconds=end-time.monotonic()
        if seconds<=0:raise TimeoutError('Original D54 development phase exhausted')
        return seconds

    async def prepare(self):
        if self.installed is not None or self.sandbox.uid is None or self.closed:
            raise ContractError('Fresh owned D54 development runtime setup required')
        end=self.sandbox.setup_deadline;await D54SplitDriver._containers_ready(self,end)
        audit=await self.sandbox.audit_partitions();self.runtime.verify()
        if self.runtime.receipt_sha256!=self.runtime_sha:raise ContractError('D54 role runtime changed')
        support=self.sandbox.role('support');stage='/workspace/session/work/d54-runtime-stage'
        await transfer_tree(support,self.runtime.directory,stage,upload=True,max_bytes=self.transfer.max_bytes,
            protection=self.transfer,seconds=self.remaining(end))
        installed=json.loads(await support._exec(['/usr/bin/python3','-c',installer.program(),stage,self.runtime_sha,
            str(self.remaining(end))],timeout=self.remaining(end)))
        if installed.get('staging_alias_removed') is not True or installed.get('activity_started') is not False:
            raise ContractError('D54 development runtime remains aliased or started activity')
        self._uid=self.sandbox.uid;self.installed=canonical_bytes(dict(audit=audit,installation=installed)).decode()
        return json.loads(self.installed)

    def bind_session(self,session):
        if (type(session) is not DevelopmentSession or self.session is not None or self.installed is None
                or self.closed or self.sandbox.uid!=self._uid):
            raise ContractError('One original D54 session follows completed owned static setup')
        self.context.verify(session.binding,self.package_root)
        self.rollouts=D54DevelopmentRollouts(session=session,context=self.context,package_root=self.package_root,lease_id=self._uid)
        self.sandbox.bind_activity(session.deadline);self.session=session

    def driver(self,projection,request):
        if (self.closed or self.session is None or self.current is not None or self.sandbox.uid!=self._uid
                or self.session.closed or self.session.accepted is not None):
            raise ContractError('D54 previous rollout must stop and retire before another case')
        self.rollouts.verify();self.remaining(self.session.deadline.end)
        value=D54DevelopmentDriver(lease=self,projection=projection,request=request)
        self.current=value;return value

    async def retire(self,scorer):
        from .d54_development_scoring_client import D54ScoringClient
        if (type(scorer) is not D54ScoringClient or scorer.driver is not self.current or scorer.finished is None
                or self.current.proof is None or self.closed):
            raise ContractError('D54 case retirement requires current authenticated science and dual stop')
        scorer.verify();driver=self.current;end=min(time.monotonic()+120,self.session.deadline.end)
        finished=json.loads(scorer.finished);payloads={}
        for role in ('learner','support'):
            payloads[role]=dict(scope=driver.retirement_scope(role),
                started_sha256=digest(driver.states[role]['activity-started']),finished_sha256=digest(driver.states[role]['finished']),
                scorer_owner_sha256=digest(finished['owner']),seconds=self.remaining(end),
                expires_at_unix=scorer.request['expires_at_unix'])
        async def call(action,role):
            payloads[role]['seconds']=self.remaining(end)
            raw=await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',retirement.program(),action,role],
                data=canonical_bytes(payloads[role]),timeout=self.remaining(end),output_limit=control.LIMIT)
            return json.loads(raw)
        try:
            while True:
                checked=[await call('check',role) for role in ('learner','support')]
                if all(row.get('ready') is True for row in checked):break
                await asyncio.sleep(min(.05,self.remaining(end)))
            rows={role:await call('retire',role) for role in ('learner','support')}
            for role,row in rows.items():
                if (row.get('schema')!='harbor-d54-retired-case-v1' or row.get('role')!=role
                        or row.get('scope_sha256')!=digest(driver.retirement_scope(role))
                        or row.get('worker_process_stopped') is not True or row.get('control_evidence_retained') is not True
                        or row.get('resource_release_confirmed') is not False):
                    raise ContractError('D54 retired case receipt differs from current stopped roles')
            self.remaining(end);self.retired.append(canonical_bytes(rows).decode());scorer.closed=True;self.current=None
            return rows
        except BaseException:
            self.close_tools()  # Partial/unknown pruning must never admit another case.
            raise

    def close_tools(self):
        self.closed=True
        if self.rollouts is not None:self.rollouts.cancel()


class D54DevelopmentDriver(D54SplitDriver):
    def __init__(self,*,lease,projection,request):
        if (type(lease) is not D54DevelopmentLease or type(projection) is not D54DevelopmentProjection
                or type(request) is not FacadeRequest or lease.session is None
                or projection.context_sha256!=lease.context.sha256
                or projection.binding_sha256!=lease.session.binding.sha256
                or request.development_deadline!=lease.session.deadline.end):
            raise ContractError('Exact current original D54 public rollout required')
        projection.verify()
        self.lease=lease;self.sandbox=lease.sandbox;self.runtime=lease.runtime;self.transfer=lease.transfer
        self.projection=projection;self.request=request;self.pair=None;self.ready=None;self.launches={};self.deadline=None
        self.closed_activity=None;self._used=False;self.cleanup_seconds=120;self.transfer_seconds=self.sandbox._transfer_seconds
        self.states={};self.proof=None;self.accounting=None

    async def rpc(self,role,action,payload,*,end,post=False):
        if self.lease.closed or self.lease.current is not self:raise ContractError('D54 development activity transport closed')
        end=min(end,self.lease.session.deadline.end)
        nonce=self.pair.data['prepares'][role]['request']['request_id']
        raw=await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',control.program(),action,role,nonce],
            data=canonical_bytes(payload),timeout=self.remaining(end),output_limit=control.LIMIT)
        row=json.loads(raw)
        if action=='observe':self.states[role]=row
        return row

    async def prepare(self):
        if self.pair is not None or self.lease.current is not self or self.lease.closed:
            raise ContractError('D54 public rollout setup is one-use')
        end=self.lease.session.deadline.end;self.lease.rollouts.verify();self.projection.verify()
        support=self.sandbox.role('support');stage='/workspace/session/work/d54-case-stage'
        await transfer_tree(support,self.projection.directory,stage,upload=True,max_bytes=self.transfer.max_bytes,
            protection=self.transfer,seconds=self.remaining(end))
        partition=self.sandbox.partition
        relocated=json.loads(await support._exec(['/usr/bin/python3','-c',case_installer.program(),stage,self.projection.sha256,
            str(self.remaining(end)),str(partition.input_storage_mib*1024**2),str(partition.support_work_mib*1024**2)],
            data=canonical_bytes(self.projection.identity),timeout=self.remaining(end)))
        if (relocated.get('schema')!='harbor-d54-development-case-relocation-v1'
                or relocated.get('staging_alias_removed') is not True or relocated.get('is_accepted_artifact') is not False
                or relocated.get('facade_request_sha256')!=self.projection.facade_request_sha256):
            raise ContractError('D54 development case relocation identity differs')
        self.pair=D54PreparedPair.for_development(projection=self.projection,request=self.request,lease_id=self.lease._uid,
            setup_seconds=self.remaining(end),cleanup_seconds=120)
        for role in ('learner','support'):
            value=self.retirement_scope(role)
            bound=json.loads(await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',retirement.program(),'bind',role],
                data=canonical_bytes(value),timeout=self.remaining(end),output_limit=control.LIMIT))
            if bound!=dict(bound=True,scope_sha256=digest(value),activity_started=False):
                raise ContractError('D54 current role case ownership differs')
        for role,prepare in self.pair.data['prepares'].items():self.launches[role]=await self.rpc(role,'prepare',prepare,end=end)
        ready={}
        while len(ready)<2:
            for role in ('learner','support'):
                state=await self.rpc(role,'observe',None,end=end)
                if 'failed' in state:raise ContractError('D54 development static worker failed')
                if 'static-ready' in state:
                    row=state['static-ready']
                    if (row.get('worker_process')!=self.launches[role].get('worker_process')
                            or row.get('prepare_sha256')!=self.launches[role].get('prepare_sha256')):
                        raise ContractError('D54 development worker changed after launch')
                    ready[role]=row
            if len(ready)<2:await asyncio.sleep(min(.05,self.remaining(end)))
        self.ready=ready
        return dict(schema='harbor-d54-development-static-ready-v1',pair_sha256=self.pair.sha256,
            relocation=relocated,ready=ready,activity_started=False,model_loaded=False)

    def retirement_scope(self,role):
        return dict(schema='harbor-d54-development-current-case-v1',request_nonce=self.request.nonce,
            projection_sha256=self.projection.sha256,pair_sha256=self.pair.sha256,
            worker_nonce=self.pair.data['prepares'][role]['request']['request_id'])

    def bind_activity_deadline(self,deadline):
        if (type(deadline) is not Deadline or self.deadline is not None or self.ready is None
                or not 0<deadline.remaining(now=time.monotonic())<=EXECUTION_SECONDS or deadline.end>self.lease.session.deadline.end):
            raise ContractError('D54 public activity must use the original remaining session')
        # The outer role clock is already3600 and cannot be reset per rollout.
        self.deadline=deadline

    def _start_messages(self,now,end):
        return self.lease.rollouts.start(self.pair,self.ready,wall_now=time.time(),activity_deadline=self.deadline)

    def close_activity(self):
        end=self.lease.rollouts.close_activity(self.pair)
        self.closed_activity=self.lease.rollouts.closed_activity
        return end

    async def execute(self):
        if self.deadline is None:
            self.bind_activity_deadline(Deadline(min(time.monotonic()+EXECUTION_SECONDS,self.lease.session.deadline.end)))
        proof=await super().execute()
        values={role+'_'+kind:self.states[role]['activity-started' if kind=='started' else 'finished']
            for role in ('learner','support') for kind in ('started','finished')}
        validation=values['learner_finished']['result'].get('original_validation')
        if validation is not None:
            values.update(validation=validation,validation_finished=proof.get('validation_parent_observed_monotonic',
                proof.get('validation_finished_monotonic')))
        self.accounting=self.lease.rollouts.stopped(self.pair,**values)
        self.proof=canonical_bytes(proof).decode()
        return json.loads(self.proof)

    async def capture(self,proof,destination):
        if self.proof is None or canonical_bytes(proof).decode()!=self.proof or self.lease.current is not self:
            raise ContractError('D54 development capture needs the exact authenticated result')
        destination=Path(destination)
        if destination.exists():raise ContractError('Fresh D54 development capture destination required')
        if proof.get('normal_output_accepted') is not True:
            destination.mkdir(parents=True);return dict(captured=False,candidate_terminal_status=proof.get('status'))
        end=min(self.lease.session.deadline.end,time.monotonic()+self.transfer_seconds)
        ready=await self.rpc('learner','capture',dict(prediction_sha256=proof['prediction_sha256']),end=end,post=True)
        if ready.get('root')!='/workspace/session/work/harbor-d54-capture' or ready.get('prediction_sha256')!=proof['prediction_sha256']:
            raise ContractError('D54 development sealed capture identity differs')
        await transfer_tree(self.sandbox.role('learner'),ready['root'],destination,upload=False,
            max_bytes=min(self.transfer.max_bytes,1024**2),protection=self.transfer,seconds=self.remaining(end))
        verify_sealed_capture(proof,destination)
        return dict(captured=True,prediction_sha256=proof['prediction_sha256'],sealed_before_activity_end=True)
