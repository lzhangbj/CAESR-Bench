"""Task-owned D54 split lifecycle; original activity never starts during setup.

Only the later exact factory may admit this driver. This module does not open
artifact execution_support, allocate independently, or authorize a judge.
"""
from .d5_time_policy import EXECUTION_SECONDS
import asyncio
import json
import math
from pathlib import Path
import time

from . import d54_native_control as control,d54_native_install as installer
from .artifact_stream import transfer_tree
from .budgets import Deadline
from .d54_native_completion import timeout_proof,seal_original_validation,validated_completion_proof,verify_sealed_capture
from .d54_native_pair import D54PreparedPair
from .d54_native_projection import D54Projection
from .d54_native_runtime import D54RoleRuntime,VALIDATION_SCHEMA
from .d54_split_pod import D54SplitSandbox
from .schema import ContractError,canonical_bytes,digest


class D54SplitDriver:
    def __init__(self,*,sandbox,runtime,projection,transfer,setup_seconds,transfer_seconds,cleanup_seconds):
        if (not isinstance(sandbox,D54SplitSandbox) or type(runtime) is not D54RoleRuntime
                or type(projection) is not D54Projection):
            raise ContractError('Exact D54 split sandbox, role runtime and current-case projection required')
        receipt=runtime.verify();projection.verify()
        if receipt['schema']!=VALIDATION_SCHEMA or receipt['partition']!=sandbox.partition.identity:
            raise ContractError('D54 complete outer validation runtime and matching split partition required')
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (setup_seconds,transfer_seconds,cleanup_seconds))
                or not 0<setup_seconds<=3600 or not 0<transfer_seconds<=3600 or not 0<cleanup_seconds<=120
                or sandbox._cleanup_seconds!=cleanup_seconds or sandbox._transfer_seconds!=transfer_seconds):
            raise ContractError('D54 driver protections differ from fixed split allocation')
        self.sandbox=sandbox;self.runtime=runtime;self.projection=projection;self.transfer=transfer
        self.setup_seconds=setup_seconds;self.transfer_seconds=transfer_seconds;self.cleanup_seconds=cleanup_seconds
        self.pair=None;self.ready=None;self.launches={};self.deadline=None;self.closed_activity=None
        self._runtime_sha=runtime.receipt_sha256;self._projection_sha=projection.sha256;self._used=False

    def remaining(self,end):
        seconds=end-time.monotonic()
        if seconds<=0:raise TimeoutError('Original D54 phase deadline exhausted')
        return seconds

    async def rpc(self,role,action,payload,*,end,post=False):
        view=self.sandbox.control_role(role) if post else self.sandbox.role(role)
        nonce=self.pair.data['prepares'][role]['request']['request_id']
        raw=await view._exec(['/usr/bin/python3','-c',control.program(),action,role,nonce],
            data=canonical_bytes(payload),timeout=self.remaining(end),output_limit=control.LIMIT)
        return json.loads(raw)

    async def _containers_ready(self,end):
        while True:
            self.remaining(end)
            async with asyncio.timeout(self.remaining(end)):
                pod=await self.sandbox._api(self.sandbox.api.pods+'/'+self.sandbox.name)
            self.sandbox._verify_requested_spec(pod,self.sandbox._allocation_spec);self.sandbox._capture_ownership(pod)
            statuses=pod.get('status',{}).get('containerStatuses',[])
            if any('terminated' in row.get('state',{}) for row in statuses):
                raise ContractError('D54 role terminated before static setup')
            if len(statuses)==2 and {r.get('name') for r in statuses}=={'learner','support'} and all(r.get('ready') is True and 'running' in r.get('state',{}) for r in statuses):return
            await asyncio.sleep(min(.2,self.remaining(end)))

    async def prepare(self):
        if self.pair is not None or self.sandbox.uid is None:raise ContractError('D54 driver setup requires one fresh owned allocation')
        end=self.sandbox.setup_deadline;await self._containers_ready(end)
        audit=await self.sandbox.audit_partitions()
        if self.runtime.receipt_sha256!=self._runtime_sha or self.projection.sha256!=self._projection_sha:
            raise ContractError('D54 role inputs changed before setup')
        support=self.sandbox.role('support');stage='/workspace/session/work/d54-runtime-stage'
        await transfer_tree(support,self.runtime.directory,stage,upload=True,max_bytes=self.transfer.max_bytes,
            protection=self.transfer,seconds=self.remaining(end))
        installed=json.loads(await support._exec(['/usr/bin/python3','-c',installer.program(),stage,self._runtime_sha,str(self.remaining(end))],
            timeout=self.remaining(end)))
        case='/workspace/session/work/d54-case-stage'
        await transfer_tree(support,self.projection.directory,case,upload=True,max_bytes=self.transfer.max_bytes,
            protection=self.transfer,seconds=self.remaining(end))
        partition=self.sandbox.partition
        relocated=json.loads(await support._exec(['/usr/bin/python3','-c',installer.projection_program(),case,self._projection_sha,
            str(self.remaining(end)),str(partition.input_storage_mib*1024**2),str(partition.support_work_mib*1024**2)],
            data=canonical_bytes(self.projection.identity),timeout=self.remaining(end)))
        if installed.get('staging_alias_removed') is not True or relocated.get('staging_alias_removed') is not True:
            raise ContractError('D54 setup staging aliases remain')
        self.pair=D54PreparedPair(projection=self.projection,lease_id=self.sandbox.uid,setup_seconds=self.remaining(end),
            cleanup_seconds=self.cleanup_seconds,validation_code='/runtime/original-validator')
        for role,prepare in self.pair.data['prepares'].items():
            self.launches[role]=await self.rpc(role,'prepare',prepare,end=end)
        ready={}
        while len(ready)<2:
            for role in ('learner','support'):
                state=await self.rpc(role,'observe',None,end=end)
                if 'failed' in state:raise ContractError('D54 static worker failed; independent cleanup required')
                if 'static-ready' in state:
                    row=state['static-ready']
                    if (self.launches[role].get('worker_process')!=row.get('worker_process')
                            or self.launches[role].get('prepare_sha256')!=row.get('prepare_sha256')):
                        raise ContractError('D54 static-ready PID differs from actual launched worker')
                    ready[role]=row
            if len(ready)<2:await asyncio.sleep(min(.05,self.remaining(end)))
        self.ready=ready
        return dict(schema='harbor-d54-split-static-setup-v1',pair_sha256=self.pair.sha256,
            role_audit=audit,runtime_install=installed,case_install=relocated,ready=ready,
            activity_started=False,model_loaded=False)

    def bind_activity_deadline(self,deadline):
        if type(deadline) is not Deadline or self.deadline is not None or self.ready is None:
            raise ContractError('D54 activity requires both prepared workers and one exact deadline')
        remaining=deadline.remaining(now=time.monotonic())
        if not 0<remaining<=EXECUTION_SECONDS:raise ContractError('Original D54 activity limit differs')
        self.sandbox.bind_activity(deadline);self.deadline=deadline

    def close_activity(self):
        if self.closed_activity is None:
            now=time.monotonic();self.closed_activity=now
            # This control clock never extends activity. Cleanup has its own
            # original120s bound; capture receives only the admitted transfer.
            self.sandbox.bind_control(Deadline.start(self.cleanup_seconds+self.transfer_seconds,now=now))
        return min(self.closed_activity+self.cleanup_seconds,self.deadline.end+self.cleanup_seconds)

    async def execute(self):
        if self._used or self.deadline is None or self.pair is None:raise ContractError('D54 prepared activity may execute exactly once')
        self._used=True;end=self.deadline.end;states={};validation_observed=None;seal=None
        now=time.monotonic();messages=self._start_messages(now,end)
        # The pair ends no later than the already issued pipeline clock.
        if self.pair.deadline!=end:raise ContractError('D54 pair cannot renew pipeline activity')
        try:
            await self.rpc('support','start',messages['support'],end=end)
            while True:
                row=await self.rpc('support','observe',None,end=end);states['support']=row
                if 'failed' in row or 'finished' in row:raise ContractError('D54 support ended before learner start')
                if 'activity-ready' in row:break
                await asyncio.sleep(min(.05,self.remaining(end)))
            await self.rpc('learner','start',messages['learner'],end=end)
            while True:
                row=await self.rpc('learner','observe',None,end=end);states['learner']=row
                if 'failed' in row:raise ContractError('D54 learner/validator worker failed')
                if 'finished' in row:
                    validation_observed=time.monotonic()
                    if validation_observed>=end:raise TimeoutError('D54 normal output was not observed within activity')
                    if row['finished']['result'].get('status')=='output_pending':
                        seal=seal_original_validation(self.pair,activity_deadline=end,observed=validation_observed,
                            learner_started=row['activity-started'],learner_finished=row['finished'])
                    break
                await asyncio.sleep(min(.05,self.remaining(end)))
            cleanup_end=self.close_activity()
            await self.rpc('support','stop',dict(reason='learner_finished'),end=cleanup_end,post=True)
            await self._finish(states,cleanup_end)
            if seal is not None:
                return validated_completion_proof(self.pair,seal,activity_closed=self.closed_activity,
                    observed=time.monotonic(),cleanup_seconds=self.cleanup_seconds,
                    support_started=states['support']['activity-started'],support_finished=states['support']['finished'])
            left=states['learner']['finished']['result'];validation=left.get('original_validation')
            proof=self.pair.stopped(learner_started=states['learner']['activity-started'],learner_finished=states['learner']['finished'],
                support_started=states['support']['activity-started'],support_finished=states['support']['finished'],
                validation=validation,validation_finished=validation_observed if validation is not None else None)
            return dict(proof,activity_closed_monotonic=self.closed_activity,stop_observed_monotonic=time.monotonic())
        except BaseException as exc:
            # Driver failure never becomes candidate failure merely because a
            # clock elapsed. Exact timeout classification needs both receipts.
            cleanup_end=self.close_activity()
            for role in ('learner','support'):
                try:await self.rpc(role,'stop',dict(reason='activity_deadline' if time.monotonic()>=end else 'controller_cancel'),end=cleanup_end,post=True)
                except (Exception,asyncio.CancelledError):pass
            if isinstance(exc,(TimeoutError,asyncio.CancelledError)) and time.monotonic()>=end:
                await self._finish(states,cleanup_end)
                if seal is not None:
                    return validated_completion_proof(self.pair,seal,activity_closed=self.closed_activity,
                        observed=time.monotonic(),cleanup_seconds=self.cleanup_seconds,
                        support_started=states['support']['activity-started'],support_finished=states['support']['finished'])
                proof=self._timeout_completion(self.pair,activity_deadline=end,activity_closed=self.closed_activity,
                    observed=time.monotonic(),cleanup_seconds=self.cleanup_seconds,
                    learner_started=states['learner']['activity-started'],learner_finished=states['learner']['finished'],
                    support_started=states['support']['activity-started'],support_finished=states['support']['finished'])
                # No shared pipeline gate consumes this result yet. A future
                # exact native backend must bind this driver and its deadline.
                return dict(proof,driver_original_timeout=True)
            raise

    def _start_messages(self,now,end):
        return self.pair.start(self.ready,seconds=end-now,now=now)

    _timeout_completion=staticmethod(timeout_proof)

    async def _finish(self,states,end):
        while True:
            for role in ('learner','support'):
                row=await self.rpc(role,'observe',None,end=end,post=True);states[role]=row
                if 'failed' in row:raise ContractError('D54 original worker failed during bounded stop')
            if all('finished' in states[r] for r in ('learner','support')):return
            await asyncio.sleep(min(.05,self.remaining(end)))


    async def capture(self,proof,destination):
        if (self.closed_activity is None or type(proof) is not dict or proof.get('prepared_pair_sha256')!=self.pair.sha256
                or proof.get('process_writers_stopped') is not True):
            raise ContractError('D54 capture requires this exact stopped pair')
        destination=Path(destination)
        if destination.exists():raise ContractError('Fresh D54 capture destination required')
        if proof.get('normal_output_accepted') is not True:
            destination.mkdir(parents=True);return dict(captured=False,candidate_terminal_status=proof.get('status'))
        end=min(self.sandbox._control_deadline.end,time.monotonic()+self.transfer_seconds)
        ready=await self.rpc('learner','capture',dict(prediction_sha256=proof['prediction_sha256']),end=end,post=True)
        if ready.get('root')!='/workspace/session/work/harbor-d54-capture' or ready.get('prediction_sha256')!=proof['prediction_sha256']:
            raise ContractError('D54 trusted stopped capture differs from its sealed output')
        await transfer_tree(self.sandbox.control_role('learner'),ready['root'],destination,upload=False,
            max_bytes=min(self.transfer.max_bytes,1024**2),protection=self.transfer,seconds=self.remaining(end))
        verify_sealed_capture(proof,destination)
        return dict(captured=True,prediction_sha256=proof['prediction_sha256'],sealed_before_activity_end=True)
