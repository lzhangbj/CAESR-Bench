"""One authenticated support-local development snapshot through original roles.

No Pod allocation or new clock: the exact facade client already owns its fixed
projection and current original suspension. Science resumes only after this
driver's dual stop, original validation and the separately owned scorer exit.
"""
from .d5_time_policy import EXECUTION_SECONDS
import asyncio
import json
import time

from . import d54_development_worker as learner_control,d54_native_control as control,d54_development_retire as retire
from .budgets import Deadline
from .d54_development_completion import remote_timeout_proof
from .d54_development_driver import D54DevelopmentDriver,D54DevelopmentLease
from .d54_development_remote_client import D54RemoteFacadeClient
from .d54_development_remote_witness import D54RemoteProjectionWitness
from .d54_native_driver import D54SplitDriver
from .d54_native_pair import D54PreparedPair
from .schema import ContractError,canonical_bytes,digest


class D54RemoteDevelopmentDriver(D54DevelopmentDriver):
    def __init__(self,*,client):
        if type(client) is not D54RemoteFacadeClient:raise ContractError('Exact owned D54 remote facade required')
        client.verify(active=True);lease=client.lease;projection=client.current_witness
        if (type(lease) is not D54DevelopmentLease or lease.current is not None
                or type(projection) is not D54RemoteProjectionWitness or client.relocation is None or client.pending is None):
            raise ContractError('D54 current remote projection was not independently authenticated')
        projection.verify();self.client=client;self.lease=lease;self.sandbox=lease.sandbox;self.runtime=lease.runtime
        self.transfer=lease.transfer;self.projection=projection;self.request=projection.request
        self.pair=None;self.ready=None;self.launches={};self.deadline=None;self.closed_activity=None;self._used=False
        self.cleanup_seconds=120;self.transfer_seconds=self.sandbox._transfer_seconds
        self.states={};self.proof=None;self.accounting=None;self._pair_sha=None;self._issued=None
        self._source=learner_control.control_program();self._source_sha=digest(self._source)
        from . import d54_development_archive as archive
        self._archive_source=archive.program();self._archive_sha=digest(self._archive_source)
        self._archive_scope=None;self._archive=None;self._log=None;self._relay=None
        lease.current=self

    def verify(self):
        self.client.verify(active=True)
        if (type(self) is not D54RemoteDevelopmentDriver or self.lease.current is not self
                or self.client.current_witness is not self.projection or self.projection.request!=self.request
                or self.projection.data['claim']!=json.loads(self.client.claim)
                or self.projection.data['lease_id']!=self.lease._uid or digest(self._source)!=self._source_sha
                or digest(self._archive_source)!=self._archive_sha):
            raise ContractError('D54 remote current driver/process/projection changed')
        self.projection.verify()
        if self.pair is not None and (self.pair.sha256!=self._pair_sha or self.pair._issued!=self._issued):
            raise ContractError('D54 current prepared pair or original issued clock changed')

    async def rpc(self,role,action,payload,*,end,post=False):
        self.verify();end=min(end,self.lease.session.deadline.end)
        nonce=self.pair.data['prepares'][role]['request']['request_id']
        raw=await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',self._source,action,role,nonce],
            data=canonical_bytes(payload),timeout=self.remaining(end),output_limit=control.LIMIT)
        self.verify();row=json.loads(raw)
        if action=='observe':self.states[role]=row
        return row

    async def prepare(self):
        self.verify()
        if self.pair is not None:raise ContractError('D54 current remote pair prepares once')
        end=self.lease.session.deadline.end
        self.pair=D54PreparedPair.for_remote_development(projection=self.projection,lease_id=self.lease._uid,
            development_deadline=self.lease.session.deadline,setup_seconds=self.remaining(end))
        self._pair_sha=self.pair.sha256
        for role in ('learner','support'):
            value=self.retirement_scope(role)
            bound=json.loads(await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',retire.program(),'bind',role],
                data=canonical_bytes(value),timeout=self.remaining(end),output_limit=control.LIMIT))
            if bound!=dict(bound=True,scope_sha256=digest(value),activity_started=False):
                raise ContractError('D54 remote current role ownership differs')
        for role,prepare in self.pair.data['prepares'].items():self.launches[role]=await self.rpc(role,'prepare',prepare,end=end)
        ready={}
        while len(ready)<2:
            for role in ('learner','support'):
                state=await self.rpc(role,'observe',None,end=end)
                if 'failed' in state:raise ContractError('D54 remote static role failed')
                if 'static-ready' in state:
                    row=state['static-ready']
                    if (row.get('worker_process')!=self.launches[role].get('worker_process')
                            or row.get('prepare_sha256')!=self.launches[role].get('prepare_sha256')):
                        raise ContractError('D54 remote static worker changed after launch')
                    ready[role]=row
            if len(ready)<2:await asyncio.sleep(min(.05,self.remaining(end)))
        self.ready=ready;self.verify()
        return dict(schema='harbor-d54-remote-development-static-ready-v1',pair_sha256=self.pair.sha256,
            relocation=json.loads(self.client.relocation),ready=ready,activity_started=False,model_loaded=False)

    def _start_messages(self,now,end):
        self.verify()
        if self._issued is not None or self.ready is None or end!=min(end,self.lease.session.deadline.end):
            raise ContractError('D54 remote pair cannot renew its original session')
        value=self.pair.start(self.ready,seconds=end-now,now=now,wall_now=time.time())
        self._issued=self.pair._issued;return value

    def close_activity(self):
        self.verify()
        if self.closed_activity is None:self.closed_activity=time.monotonic()
        return min(self.closed_activity+120,self.pair.deadline+120,self.lease.session.deadline.end)

    _timeout_completion=staticmethod(remote_timeout_proof)

    async def execute(self):
        self.verify()
        if self.deadline is None:self.bind_activity_deadline(Deadline(min(time.monotonic()+EXECUTION_SECONDS,self.lease.session.deadline.end)))
        proof=await D54SplitDriver.execute(self);self.verify()
        if proof.get('prepared_pair_sha256')!=self.pair.sha256 or proof.get('process_writers_stopped') is not True:
            raise ContractError('D54 remote case lacks authenticated dual stop')
        now=time.monotonic()
        if now>=min(self.closed_activity+120,self.pair.deadline+120,self.lease.session.deadline.end):
            raise TimeoutError('D54 remote intermediate cleanup exceeded original session/control deadline')
        self.proof=canonical_bytes(proof).decode()
        self.accounting=dict(pair_sha256=self.pair.sha256,process_writers_stopped=True,stop_observed_monotonic=now,
            development_deadline_monotonic=self.lease.session.deadline.end,resource_release_confirmed=False)
        return proof

    async def capture(self,*args,**kwargs):
        # Post capture intentionally filters scratch to prediction.npz. Genuine
        # development must retain all original own-run files for check_output.
        raise ContractError('D54 remote development requires its full work/history relay, never post capture')

    def stopped_receipts(self):
        self.verify()
        if self.proof is None or self.accounting is None or self.accounting.get('process_writers_stopped') is not True:
            raise ContractError('D54 whole-history transfer requires the current authenticated dual stop')
        proof=json.loads(self.proof)
        receipts={role+'_'+kind:self.states[role]['activity-started' if kind=='started' else 'finished']
            for role in ('learner','support') for kind in ('started','finished')}
        validation=receipts['learner_finished']['result'].get('original_validation')
        if validation is not None:receipts.update(validation=validation,validation_finished=proof.get(
            'validation_parent_observed_monotonic',proof.get('validation_finished_monotonic')))
        self.pair.stopped(**receipts)
        return receipts

    @staticmethod
    def _archive_root(value):
        prefix='/workspace/session/work/harbor-d54-history-'
        return (type(value) is str and value.startswith(prefix) and len(value)==len(prefix)+32
            and all(c in '0123456789abcdef' for c in value[len(prefix):]))

    async def archive_current(self):
        from . import d54_development_archive as archive
        from .d54_development_remote_control import bound_command
        receipts=self.stopped_receipts()
        if self._archive_scope is not None:raise ContractError('D54 stopped whole-work capture is one-use')
        scope=dict(schema=archive.SCHEMA,worker_nonce=self.pair.data['prepares']['learner']['request']['request_id'],
            started_sha256=digest(receipts['learner_started']),finished_sha256=digest(receipts['learner_finished']),pair_sha256=self.pair.sha256)
        self._archive_scope=canonical_bytes(scope).decode()
        async def rpc(action):
            self.stopped_receipts();seconds=self.remaining(self.lease.session.deadline.end)
            value=dict(scope,seconds=seconds,expires_at_unix=time.time()+seconds)
            argv,raw=bound_command(self._archive_source,[action],value)
            result=await self.sandbox.role('learner')._exec(argv,data=raw,timeout=seconds,output_limit=24*1024**2)
            self.stopped_receipts();return json.loads(result)
        while True:
            result=await rpc('archive')
            if result.get('ready') is not False:break
            if result!={'ready':False,'process_stop_confirmed':False}:raise ContractError('D54 archive process observation differs')
            await asyncio.sleep(min(.05,self.remaining(self.lease.session.deadline.end)))
        if (result.get('schema')!=archive.SCHEMA or result.get('scope_sha256')!=digest(scope)
                or not self._archive_root(result.get('root'))
                or result.get('learner_process_stopped') is not True or result.get('original_work_filtered') is not False
                or result.get('resource_release_confirmed') is not False):
            raise ContractError('D54 original stopped archive identity differs')
        log=await rpc('log')
        if (log.get('schema')!=archive.SCHEMA or log.get('scope_sha256')!=digest(scope)
                or log.get('capture')!=result.get('regular_log') or log.get('learner_process_stopped') is not True
                or log.get('resource_release_confirmed') is not False):
            raise ContractError('D54 original stopped regular log identity differs')
        self._archive=canonical_bytes(result).decode();self._log=canonical_bytes(log).decode()
        return dict(scope=scope,archive=result,log=log)

    async def relay_current(self,reservation):
        from . import artifact_stream as stream,d54_development_archive as archive
        self.stopped_receipts()
        if (self._archive is None or self._log is None or self._relay is not None
                or self.client._history_reservation is None
                or canonical_bytes(reservation).decode()!=self.client._history_reservation):
            raise ContractError('D54 relay needs one authenticated current support capacity reservation')
        captured=json.loads(self._archive)
        destination='/workspace/session/work/d54-history-'+self.request.nonce
        if (reservation.get('incoming')!=destination or reservation.get('archive_sha256')!=digest(captured)
                or reservation.get('facade_request_sha256')!=self.projection.facade_request_sha256
                or reservation.get('pair_sha256')!=self.pair.sha256):
            raise ContractError('D54 relay reservation names another history or execution pair')
        # Claim before the subprocesses: a failed or cancelled stream cannot
        # silently restart into a partly materialized original run.
        self._relay='pending';seconds=self.remaining(self.lease.session.deadline.end)
        encoded=json.dumps(archive._limits(seconds));source=stream.program()
        sender=self.sandbox.role('learner')._transfer_command(
            ['/usr/bin/python3','-c',source,'send',captured['root'],encoded],seconds)
        receiver=self.sandbox.role('support')._transfer_command(
            ['/usr/bin/python3','-c',source,'receive',destination,encoded],seconds)
        result=await stream._pipe(sender,receiver,seconds)
        self.stopped_receipts()
        expected=dict(schema='harbor-file-stream-receipt-v1',bytes=captured['bytes'],files=captured['files'],
            entries=captured['entries'],inventory_sha256=captured['inventory_sha256'],remote_archive_bytes=0,chunk_bytes=stream.CHUNK)
        if result!=expected:raise ContractError('D54 direct role stream differs from stopped original whole work')
        self._relay=canonical_bytes(result).decode();return result

    async def retire_current(self,scorer):
        from .d54_development_remote_scoring import D54RemoteScoringClient
        if (type(scorer) is not D54RemoteScoringClient or scorer.driver is not self or scorer.finished is None
                or self._relay in (None,'pending') or self.client._history_published is None
                or getattr(self,'_retired',None) is not None):
            raise ContractError('D54 retirement requires original history, completed current science and dual stop')
        self.stopped_receipts();scorer.verify();self._retired='pending'
        end=min(time.monotonic()+120,self.lease.session.deadline.end);finished=json.loads(scorer.finished)
        payloads={role:dict(scope=self.retirement_scope(role),started_sha256=digest(self.states[role]['activity-started']),
            finished_sha256=digest(self.states[role]['finished']),scorer_owner_sha256=digest(finished['owner']),
            seconds=self.remaining(end),expires_at_unix=scorer.request['expires_at_unix']) for role in ('learner','support')}
        async def call(action,role):
            self.verify();payloads[role]['seconds']=self.remaining(end)
            raw=await self.sandbox.role(role)._exec(['/usr/bin/python3','-c',retire.program(),action,role],
                data=canonical_bytes(payloads[role]),timeout=self.remaining(end),output_limit=control.LIMIT)
            self.verify();return json.loads(raw)
        try:
            while True:
                checked=[await call('check',role) for role in ('learner','support')]
                if all(row==dict(ready=True,worker_process_stopped=True,resource_release_confirmed=False) for row in checked):break
                if any(row.get('ready') is not False for row in checked if row.get('ready') is not True):
                    raise ContractError('D54 stopped-case retirement observation differs')
                await asyncio.sleep(min(.05,self.remaining(end)))
            rows={role:await call('retire',role) for role in ('learner','support')}
            for role,row in rows.items():
                if (row.get('schema')!='harbor-d54-retired-case-v1' or row.get('role')!=role
                        or row.get('scope_sha256')!=digest(self.retirement_scope(role))
                        or row.get('worker_process_stopped') is not True or row.get('control_evidence_retained') is not True
                        or row.get('case_inputs_removed') is not (role=='support') or row.get('scratch_removed') is not (role=='learner')
                        or row.get('resource_release_confirmed') is not False):
                    raise ContractError('D54 stopped current-case retirement is unconfirmed')
            self.remaining(end);self._retired=canonical_bytes(rows).decode();return rows
        except BaseException:
            self.client.failure='case_retirement_failed'
            raise
