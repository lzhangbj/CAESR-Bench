"""D54's one rollout clock and authenticated process-to-capture boundary.

This is not a Pod allocation gate. The native owner still must release the exact
Pod UID before any trusted judge, independently of these process receipts.
"""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import dataclass
import json
import math
import time
import uuid

from .d54_native_policy import identity as policy_identity,SOURCE_PINS
from .d54_native_worker import SCHEMA as LEARNER_SCHEMA
from .d54_native_support import SCHEMA as SUPPORT_SCHEMA,validate_audit
from .schema import ContractError,canonical_bytes,digest


@dataclass(frozen=True)
class D54RolloutScope:
    _json: str

    @classmethod
    def create(cls,*,projection,lease_id,started,deadline,cleanup_seconds,now=None,wall_now=None):
        from .d54_native_projection import D54Projection
        now=time.monotonic() if now is None else now;wall_now=time.time() if wall_now is None else wall_now
        if (type(projection) is not D54Projection or type(lease_id) is not str or not lease_id
                or any(type(n) not in (int,float) or not math.isfinite(n) for n in (started,deadline,now,wall_now,cleanup_seconds))
                or not started<=now<deadline or not 0<deadline-started<=EXECUTION_SECONDS or not 0<cleanup_seconds<=120):
            raise ContractError('D5.4 requires one original unexpired rollout clock and exact projection')
        projection.verify();request_id=uuid.uuid4().hex;policy=digest(policy_identity())
        common=dict(request_id=request_id,lease_id=lease_id,policy_sha256=policy,
            seconds=deadline-now,expires_at_unix=wall_now+deadline-now)
        learner=dict(schema=LEARNER_SCHEMA,**common,case_id=projection.case_id,
            rootfs='/runtime/rootfs',public='/inputs/case/public',submission='/inputs/case/submission',
            scratch='/workspace/session/work',rpc_socket='/rpc/support.sock',runsc='/runtime/tools/runsc',
            control_directory='/control/'+request_id,learner_files=[dict(path=f.path,sha256=f.sha256) for f in projection.learner_files])
        model=[dict(path=f.path.removeprefix('private/model/'),sha256=f.sha256) for f in projection.support_files
            if f.path.startswith('private/model/')]
        if not any(f['path']=='scene.xml' for f in model):raise ContractError('D5.4 original model is missing')
        support=dict(schema=SUPPORT_SCHEMA,**common,cleanup_seconds=cleanup_seconds,python_root='/runtime/python',
            dependencies='/runtime/dependencies',code='/workspace/case/code',model_root='/workspace/case/private/model',
            model_files=model,rpc_socket='/rpc/support.sock',control_directory='/workspace/control/'+request_id)
        return cls(canonical_bytes(dict(schema='harbor-d54-rollout-scope-v1',projection=projection.identity,
            lease_id=lease_id,started_monotonic=started,deadline_monotonic=deadline,
            learner=learner,support=support)).decode())

    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)

    def learner_request(self,*,now=None,wall_now=None):
        now=time.monotonic() if now is None else now;wall_now=time.time() if wall_now is None else wall_now
        if any(type(n) not in (int,float) or not math.isfinite(n) for n in (now,wall_now)):
            raise ContractError('D5.4 clock is not finite')
        data=self.data;remaining=data['deadline_monotonic']-now
        if now<data['started_monotonic'] or remaining<=0:raise TimeoutError('Original D5.4 rollout expired before learner start')
        request=data['learner'];request['seconds']=min(request['seconds'],remaining)
        request['expires_at_unix']=min(request['expires_at_unix'],wall_now+remaining)
        return request

    def stop_message(self,role,request,*,cancel=False):
        if role not in ('learner','support') or type(cancel) is not bool:raise ContractError('Exact D5.4 process stop required')
        self._request(role,request)
        value=dict(schema=request['schema'],request_id=request['request_id'],request_sha256=digest(request))
        if role=='learner':return dict(**value,cancel=True)
        return dict(**value,reason='controller_cancel' if cancel else 'learner_finished')

    def _request(self,role,request):
        expected=self.data[role]
        if type(request) is not dict or set(request)!=set(expected):raise ContractError('D5.4 request fields changed')
        if role=='learner':
            for field in ('seconds','expires_at_unix'):
                if type(request[field]) not in (int,float) or not math.isfinite(request[field]) or not 0<request[field]<=expected[field]:
                    raise ContractError('D5.4 learner request extends original shared clock')
                expected[field]=request[field]
        if request!=expected:raise ContractError('D5.4 process request belongs to another immutable rollout')

    def _receipt(self,role,request,receipt):
        self._request(role,request)
        if (type(receipt) is not dict or any(receipt.get(k)!=request[k] for k in ('schema','request_id','lease_id','policy_sha256'))
                or receipt.get('request_sha256')!=digest(request) or receipt.get('cleanup_confirmed') is not True):
            raise ContractError('D5.4 process identity or stopped-writer proof is unconfirmed')
        process=receipt.get('worker_process')
        if (type(process) is not dict or set(process)!={'pid','start'}
                or any(type(process[k]) is not int or process[k]<=0 for k in process)):
            raise ContractError('D5.4 durable worker process identity is missing')

    def stopped(self,*,learner_request,learner_receipt,support_receipt,validation=None):
        """Refuse capture unless both original writers have authenticated stops."""
        support=self.data['support'];self._receipt('learner',learner_request,learner_receipt)
        self._receipt('support',support,support_receipt)
        if (support_receipt.get('ready_observed') is not True or support_receipt.get('service_healthy_until_stop') is not True
                or support_receipt.get('surviving_processes')!={} or support_receipt.get('errors')!=[]
                or support_receipt.get('reason') not in ('learner_finished','activity_deadline')
                or support_receipt.get('returncode')!=0 or type(support_receipt.get('audit')) is not dict):
            raise ContractError('D5.4 trusted service did not remain healthy through its authenticated stop')
        validate_audit(support_receipt['audit'])
        status=learner_receipt.get('status')
        if status not in ('output_pending','timeout','workspace_budget','submission_error'):
            raise ContractError('D5.4 infrastructure failure cannot become a candidate zero')
        prediction=None
        if status=='output_pending':
            if (type(validation) is not dict or validation.get('schema')!='harbor-d54-original-prediction-validation-v1'
                    or validation.get('original_sources')!=dict(SOURCE_PINS)
                    or validation.get('status') not in ('valid','invalid_submission')):
                raise ContractError('D5.4 zero exit still requires exact original prediction validation')
            status=validation['status']
            if status=='valid':
                prediction=validation.get('prediction_sha256')
                if (validation.get('original_prediction_validated') is not True or type(prediction) is not str
                        or len(prediction)!=64 or any(c not in '0123456789abcdef' for c in prediction)
                        or validation.get('shapes')!={'time_s':[121],'qpos':[121,32],'qvel':[121,30]}):
                    raise ContractError('D5.4 original prediction identity is incomplete')
        elif validation is not None:raise ContractError('D5.4 failed learner cannot promote an unrelated valid prediction')
        return dict(schema='harbor-d54-stopped-rollout-v1',scope_sha256=self.sha256,lease_id=self.data['lease_id'],
            case_id=self.data['projection']['case_id'],status=status,prediction_sha256=prediction,
            learner_receipt_sha256=digest(learner_receipt),support_receipt_sha256=digest(support_receipt),
            validation_sha256=digest(validation) if validation is not None else None,
            process_writers_stopped=True,resource_lease_released=False,judge_authorized=False)
