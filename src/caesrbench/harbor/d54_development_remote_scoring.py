"""Original scorer client for the exact authenticated persistent D54 facade.

Uses the same original scorer owner/control and byte-pinned scientific worker;
the only new fields bind the support facade process and its own clock domain.
No model/science is executed by this controller-side module.
"""
import hashlib
import json
import time
from . import d54_development_scoring_control as control,d54_development_scoring_worker as worker
from .d54_development_scoring_client import D54ScoringClient
from .d54_development_remote_driver import D54RemoteDevelopmentDriver
from .schema import ContractError,canonical_bytes,digest


def source_identity():
    return dict(schema='harbor-d54-bound-remote-scorer-sources-v1',
        owner_source_sha256=hashlib.sha256(control.owner.program().encode()).hexdigest(),payload_sources_sha256=worker.payload_identity())


class D54RemoteScoringClient(D54ScoringClient):
    def __init__(self,driver):
        if type(self) is not D54RemoteScoringClient or type(driver) is not D54RemoteDevelopmentDriver:
            raise ContractError('Exact remote D54 current driver required for original scoring')
        driver.verify()
        if json.loads(driver.client._scorer_sources)!=source_identity():raise ContractError('D54 original scorer differs from fixed support launch sources')
        if driver.pair is None or driver.ready is None or driver.deadline is not None:
            raise ContractError('D54 scorer preparation precedes the fixed1200s activity clock')
        self.driver=driver;self.pair=driver.pair;self.pair_sha=driver.pair.sha256
        self.end=driver.lease.session.deadline.end;self.session_deadline=driver.lease.session.deadline
        self.launched=None;self.ready=None;self.resumed=None;self.finished=None;self.closed=False
        witness=driver.projection;claim=json.loads(driver.client.claim);seconds=self.remaining();projection=witness.identity
        request=dict(schema=worker.REMOTE_SCHEMA,lease_id=driver.lease._uid,request_nonce=driver.request.nonce,
            facade_request_sha256=witness.facade_request_sha256,projection=projection,projection_sha256=digest(projection),
            remaining_seconds=seconds,expires_at_unix=time.time()+seconds,payload_sources_sha256=worker.payload_identity(),
            facade_nonce=claim['nonce'],facade_claim_sha256=digest(claim),facade_worker_process=claim['worker_process'],
            session_deadline_monotonic=witness.request.development_deadline,remote_projection_witness_sha256=witness.sha256)
        worker.validate_request(request);self._request=canonical_bytes(request).decode();self._request_sha=digest(request)
        self._source=control.owner.program();self._source_sha=hashlib.sha256(self._source.encode()).hexdigest()
        self._control=control.program();self._control_sha=hashlib.sha256(self._control.encode()).hexdigest()

    def verify(self):
        d=self.driver
        if type(self) is not D54RemoteScoringClient or type(d) is not D54RemoteDevelopmentDriver:
            raise ContractError('D54 remote scorer type changed')
        d.verify()
        if (digest(self.request)!=self._request_sha or self.closed or d.pair is not self.pair
                or d.pair.sha256!=self.pair_sha or d.lease.session.deadline is not self.session_deadline
                or d.lease.session.deadline.end!=self.end or d.request.nonce!=self.request['request_nonce']
                or json.loads(d.client._scorer_sources)!=dict(schema='harbor-d54-bound-remote-scorer-sources-v1',
                    owner_source_sha256=self._source_sha,payload_sources_sha256=self.request['payload_sources_sha256'])
                or d.projection.identity!=self.request['projection'] or d.projection.sha256!=self.request['remote_projection_witness_sha256']
                or digest(json.loads(d.client.claim))!=self.request['facade_claim_sha256']
                or hashlib.sha256(self._source.encode()).hexdigest()!=self._source_sha
                or hashlib.sha256(self._control.encode()).hexdigest()!=self._control_sha):
            raise ContractError('D54 remote original scorer changed its current facade/pair/source')
        self.remaining()

    async def resume(self,prediction=None):
        # The original whole work tree lives on support. Never materialize a
        # controller-side candidate workspace or accept a caller-selected path.
        if prediction is not None:raise ContractError('Remote D54 scoring accepts only its authenticated original history')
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
            wall_s=d.accounting['stop_observed_monotonic']-json.loads(d.pair._issued)['scope']['started_monotonic'],
            original_pair_sha256=self.pair_sha,process_stop_observed_monotonic=d.accounting['stop_observed_monotonic'])
        message=dict(schema='harbor-d54-development-scoring-resume-v1',request_sha256=digest(self.request),
            pair=d.pair.data,issued=json.loads(d.pair._issued),receipts=receipts,execution=execution)
        result=await self.rpc('resume_local',dict(resume=message,facade_request=d.projection.data['request']))
        if result!={'published':True,'feedback_authorized':False}:raise ContractError('D54 scorer resume acknowledgement differs')
        self.resumed=canonical_bytes(message).decode();return result
