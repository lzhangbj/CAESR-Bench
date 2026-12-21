"""Current-rollout scorer client on the exact trusted D54 support transport.

No local science, allocation, acceptance, or implicit case retirement. A caller
must stop all current role writers on any exception and independently release
its lease if those proofs remain unknown.
"""
import base64
import hashlib
import json
import math
from pathlib import Path
import time
from . import d54_development_scoring_control as control,d54_development_scoring_worker as worker
from .d54_development_driver import D54DevelopmentDriver
from .schema import ContractError,canonical_bytes,digest


class D54ScoringClient:
    def __init__(self,driver):
        if (type(driver) is not D54DevelopmentDriver or driver.pair is None or driver.ready is None
                or driver.deadline is not None or driver.lease.current is not driver):
            raise ContractError('D54 scorer requires the exact static-ready current public driver before activity')
        self.driver=driver;self.pair=driver.pair;self.pair_sha=driver.pair.sha256
        self.end=driver.lease.session.deadline.end;self.session_deadline=driver.lease.session.deadline
        self.launched=None;self.ready=None;self.resumed=None;self.finished=None;self.closed=False
        seconds=self.remaining();projection=driver.projection.identity
        request=dict(schema=worker.SCHEMA,lease_id=driver.lease._uid,request_nonce=driver.request.nonce,
            facade_request_sha256=driver.projection.facade_request_sha256,projection=projection,
            projection_sha256=digest(projection),remaining_seconds=seconds,expires_at_unix=time.time()+seconds,
            payload_sources_sha256=worker.payload_identity())
        worker.validate_request(request);self._request=canonical_bytes(request).decode();self._request_sha=digest(request)
        self._source=control.owner.program();self._source_sha=hashlib.sha256(self._source.encode()).hexdigest()
        self._control=control.program();self._control_sha=hashlib.sha256(self._control.encode()).hexdigest()

    @property
    def request(self):return json.loads(self._request)

    def remaining(self):
        seconds=self.end-time.monotonic()
        if seconds<=0:raise TimeoutError('Original D54 session expired; scorer cannot authorize feedback')
        return seconds

    def verify(self):
        d=self.driver
        if (digest(self.request)!=self._request_sha or self.closed or d.lease.closed or d.lease.current is not d or d.pair is not self.pair
                or d.pair.sha256!=self.pair_sha or d.lease.session.deadline is not self.session_deadline
                or d.lease.session.deadline.end!=self.end or d.lease.session.closed or d.lease.session.accepted is not None
                or d.request.nonce!=self.request['request_nonce'] or d.projection.identity!=self.request['projection']
                or hashlib.sha256(self._source.encode()).hexdigest()!=self._source_sha
                or hashlib.sha256(self._control.encode()).hexdigest()!=self._control_sha):
            raise ContractError('D54 scorer client escaped its fixed current session/pair/source')
        self.remaining()

    async def rpc(self,action,payload):
        self.verify();raw=canonical_bytes(payload)
        if len(raw)>control.LIMIT:raise ContractError('D54 scorer operational transport envelope exceeded')
        result=await self.driver.sandbox.role('support')._exec(['/usr/bin/python3','-c',self._control,action,
            self.request['request_nonce']],data=raw,timeout=self.remaining(),output_limit=control.LIMIT)
        self.verify();return json.loads(result)

    async def start(self):
        if self.launched is not None:raise ContractError('D54 scorer launch is one-use')
        result=await self.rpc('launch',dict(request=self.request,owner_source=self._source))
        if (result.get('schema')!='harbor-d54-scoring-owner-launch-v1'
                or result.get('request_sha256')!=digest(self.request)
                or result.get('owner_source_sha256')!=self._source_sha
                or result.get('payload_sources_sha256')!=self.request['payload_sources_sha256']):
            raise ContractError('D54 scorer owner launch differs from fixed source/request')
        self.launched=canonical_bytes(result).decode();return result

    async def observe_ready(self):
        if self.launched is None or self.ready is not None or self.driver.deadline is not None:
            raise ContractError('D54 scorer readiness precedes the one original child clock')
        state=await self.rpc('observe',None);launch=json.loads(self.launched)
        if state.get('launch')!=launch or state.get('owner_running') is not True:
            raise ContractError('D54 scorer owner exited or changed before readiness')
        if 'scorer_failed' in state or 'owner_finished' in state:raise ContractError('Original D54 scorer setup failed')
        ready=state.get('scorer_ready')
        if ready is None:return None
        child=state.get('owner_child',{})
        if (ready.get('request_sha256')!=digest(self.request) or ready.get('worker_process')!={'pid':child.get('pid'),'start':child.get('start')}
                or state.get('scorer_running') is not True or ready.get('lease_id')!=self.request['lease_id']
                or ready.get('projection_sha256')!=self.request['projection_sha256']
                or ready.get('original_scorer_constructed') is not True or ready.get('original_reference_validated') is not True
                or any(ready.get(k) is not False for k in ('service_started','learner_started','activity_clock_issued'))):
            raise ContractError('D54 original scorer readiness/process/scope differs')
        self.ready=canonical_bytes(ready).decode();return ready

    async def resume(self,prediction=None):
        d=self.driver
        if self.ready is None or self.resumed is not None or d.proof is None or d.accounting is None:
            raise ContractError('D54 scorer resumes only after the authenticated current dual stop')
        self.verify();proof=json.loads(d.proof)
        if d.accounting.get('process_writers_stopped') is not True or d.accounting.get('pair_sha256')!=self.pair_sha:
            raise ContractError('D54 current role-writer stop is unknown')
        receipts={role+'_'+kind:d.states[role]['activity-started' if kind=='started' else 'finished']
            for role in ('learner','support') for kind in ('started','finished')}
        validation=receipts['learner_finished']['result'].get('original_validation')
        if validation is not None:receipts.update(validation=validation,validation_finished=proof.get(
            'validation_parent_observed_monotonic',proof.get('validation_finished_monotonic')))
        stopped=d.pair.stopped(**receipts)
        execution=dict(status=stopped['status'],case=self.request['projection']['case_id'],cleanup=True,model_calls=0,
            wall_s=time.monotonic()-json.loads(d.pair._issued)['scope']['started_monotonic'],
            original_pair_sha256=self.pair_sha,process_stop_observed_monotonic=d.accounting['stop_observed_monotonic'])
        message=dict(schema='harbor-d54-development-scoring-resume-v1',request_sha256=digest(self.request),
            pair=d.pair.data,issued=json.loads(d.pair._issued),receipts=receipts,execution=execution)
        raw=None
        if stopped['status']=='valid':
            from .d54_native_completion import verify_sealed_capture
            if prediction is None:raise ContractError('D54 normal feedback requires the sealed original prediction')
            path=Path(prediction);verify_sealed_capture(proof,path.parent);raw=path.read_bytes()
            if path.name!='prediction.npz' or len(raw)>1024**2 or hashlib.sha256(raw).hexdigest()!=validation['prediction_sha256']:
                raise ContractError('D54 captured prediction changed before scorer continuation')
        elif prediction is not None:raise ContractError('Failed D54 rollout must not inject a prediction')
        result=await self.rpc('resume',dict(resume=message,prediction_base64=None if raw is None else base64.b64encode(raw).decode()))
        if result!={'published':True,'feedback_authorized':False}:raise ContractError('D54 scorer resume acknowledgement differs')
        self.resumed=canonical_bytes(message).decode();return result

    async def observe_result(self):
        if self.resumed is None or self.finished is not None:raise ContractError('D54 scorer result needs exactly one current continuation')
        state=await self.rpc('observe',None);ready=json.loads(self.ready);launch=json.loads(self.launched)
        if state.get('launch')!=launch or 'scorer_failed' in state:raise ContractError('D54 scorer failed or owner changed')
        result=state.get('scorer_finished');owned=state.get('owner_finished')
        if result is None or owned is None:
            if state.get('owner_running') is not True:raise ContractError('D54 scorer owner exited without complete proof')
            return None
        if (owned.get('request_sha256')!=digest(self.request) or owned.get('owner_process')!=launch['owner_process']
                or owned.get('cleanup_confirmed') is not True or owned.get('reason')!='completed' or owned.get('returncode')!=0
                or owned.get('surviving_processes')!={} or owned.get('errors')!=[]
                or type(state.get('owner_running')) is not bool or state.get('scorer_running') is not False
                or owned.get('child_processes',{}).get(str(ready['worker_process']['pid']))!=ready['worker_process']['start']
                or any(type(owned.get(k)) not in (int,float) or not math.isfinite(owned[k]) for k in
                    ('cleanup_started_monotonic','process_stop_observed_monotonic','cleanup_deadline_monotonic'))
                or not owned['cleanup_started_monotonic']<=owned['process_stop_observed_monotonic']<owned['cleanup_deadline_monotonic']
                or result.get('request_sha256')!=digest(self.request) or result.get('worker_process')!=ready['worker_process']
                or result.get('lease_id')!=self.request['lease_id'] or result.get('projection_sha256')!=self.request['projection_sha256']
                or result.get('result',{}).get('execution')!=json.loads(self.resumed)['execution']):
            raise ContractError('D54 feedback lacks the same completed scorer and independently observed process stops')
        if state['owner_running']:return None  # Atomic final receipt can precede actual owner exit.
        self.verify();self.finished=canonical_bytes(dict(result=result,owner=owned,parent_observed_monotonic=time.monotonic())).decode()
        return json.loads(self.finished)
