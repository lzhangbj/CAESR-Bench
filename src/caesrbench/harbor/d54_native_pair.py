"""Controller side of the D54 static-ready/start pair, without resource I/O.

Preparation carries no activity clock. Both original services begin only after
both nonce/PID-bound static-ready receipts, under one nonrenewable <=1200s clock.
This protocol proof never substitutes for an independent Pod UID release.
"""
from .d5_time_policy import EXECUTION_SECONDS
import json
import math
import time
import uuid

from .d54_native_daemon import SCHEMA,VALIDATION_SCHEMA
from .d54_native_lifecycle import D54RolloutScope
from .d54_native_policy import identity as policy_identity
from .d54_native_worker import SCHEMA as LEARNER
from .d54_native_support import SCHEMA as SUPPORT
from .schema import ContractError,canonical_bytes,digest


def _finite(value):return type(value) in (int,float) and math.isfinite(value)


class D54PreparedPair:
    def __init__(self,*,projection,lease_id,setup_seconds,cleanup_seconds,now=None,wall_now=None,validation_code=None):
        from .d54_native_projection import D54Projection
        if type(projection) is not D54Projection:raise ContractError('Exact post-submit D54 projection required')
        self._initialize(projection=projection,lease_id=lease_id,setup_seconds=setup_seconds,cleanup_seconds=cleanup_seconds,
            now=now,wall_now=wall_now,validation_code=validation_code)

    @classmethod
    def for_development(cls,*,projection,request,lease_id,setup_seconds,cleanup_seconds,now=None,wall_now=None):
        from dataclasses import asdict
        from .d54_development_projection import D54DevelopmentProjection
        from .d54_development_facade import FacadeRequest
        now=time.monotonic() if now is None else now
        if (cls is not D54PreparedPair or type(projection) is not D54DevelopmentProjection or type(request) is not FacadeRequest
                or request.kind!='run_development' or request.case_id!=projection.case_id or request.nonce!=projection.request_nonce
                or projection.facade_request_sha256!=digest(asdict(request))
                or request.rollout_limit_seconds!=EXECUTION_SECONDS or not _finite(now) or now>=request.development_deadline
                or not _finite(setup_seconds) or not 0<setup_seconds<=request.development_deadline-now):
            raise ContractError('Exact current D54 development snapshot and remaining original session required')
        result=cls.__new__(cls)
        result._initialize(projection=projection,lease_id=lease_id,setup_seconds=setup_seconds,cleanup_seconds=cleanup_seconds,
            now=now,wall_now=wall_now,validation_code='/runtime/original-validator')
        data=result.data;data.update(schema='harbor-d54-development-prepared-pair-v1',
            development_deadline_monotonic=request.development_deadline,facade_request_nonce=request.nonce)
        result._json=canonical_bytes(data).decode();return result

    @classmethod
    def for_remote_development(cls,*,projection,lease_id,development_deadline,setup_seconds,now=None,wall_now=None):
        from .budgets import Deadline
        from .d54_development_remote_witness import D54RemoteProjectionWitness
        from .d54_development_worker import SCHEMA as REGULAR_LOG
        now=time.monotonic() if now is None else now
        if (cls is not D54PreparedPair or type(projection) is not D54RemoteProjectionWitness
                or type(development_deadline) is not Deadline or not _finite(now)
                or not _finite(setup_seconds) or not 0<setup_seconds<=development_deadline.end-now):
            raise ContractError('Exact D54 remote witness and original controller-local deadline required')
        projection.verify();witness=projection.data
        if lease_id!=witness['lease_id']:raise ContractError('D54 remote projection belongs to another actual lease')
        result=cls.__new__(cls)
        result._initialize(projection=projection,lease_id=lease_id,setup_seconds=setup_seconds,cleanup_seconds=120,
            now=now,wall_now=wall_now,validation_code='/runtime/original-validator')
        data=result.data;data.update(schema='harbor-d54-remote-development-prepared-pair-v2',
            development_deadline_monotonic=development_deadline.end,
            facade_remote_deadline_monotonic=witness['request']['development_deadline'],
            facade_request_nonce=witness['request']['nonce'],facade_claim_sha256=digest(witness['claim']),
            remote_projection_witness_sha256=projection.sha256,
            clock_domains_shared=False,learner_log_mode='owned_regular_file')
        data['prepares']['learner']['request']['schema']=REGULAR_LOG
        result._json=canonical_bytes(data).decode();return result

    def _initialize(self,*,projection,lease_id,setup_seconds,cleanup_seconds,now,wall_now,validation_code):
        now=time.monotonic() if now is None else now;wall_now=time.time() if wall_now is None else wall_now
        if (type(lease_id) is not str or not lease_id
                or any(not _finite(v) for v in (now,wall_now,setup_seconds,cleanup_seconds))
                or not 0<setup_seconds<=3600 or not 0<cleanup_seconds<=120):
            raise ContractError('Exact D54 projection and finite original setup/cleanup protections required')
        projection.verify();nonce=uuid.uuid4().hex
        common=dict(request_id=nonce,lease_id=lease_id,policy_sha256=digest(policy_identity()))
        requests=dict(learner=dict(schema=LEARNER,**common,case_id=projection.case_id,rootfs='/runtime/rootfs',
            public='/inputs/case/public',submission='/inputs/case/submission',scratch='/workspace/session/work',
            rpc_socket='/rpc/support.sock',runsc='/runtime/tools/runsc',control_directory='/control/'+nonce,
            learner_files=[dict(path=f.path,sha256=f.sha256) for f in projection.learner_files]),
            support=dict(schema=SUPPORT,**common,cleanup_seconds=cleanup_seconds,python_root='/runtime/python',
                dependencies='/runtime/dependencies',code='/workspace/case/code',model_root='/workspace/case/private/model',
                model_files=[dict(path=f.path.removeprefix('private/model/'),sha256=f.sha256)
                    for f in projection.support_files if f.path.startswith('private/model/')],
                rpc_socket='/rpc/support.sock',control_directory='/workspace/control/'+nonce))
        if not any(f['path']=='scene.xml' for f in requests['support']['model_files']):
            raise ContractError('Original D54 model inventory missing')
        prepares={role:dict(schema=SCHEMA,role=role,request=request,
            directory=('/control/static-' if role=='learner' else '/workspace/control/static-')+nonce,
            setup_seconds=setup_seconds,setup_expires_at_unix=wall_now+setup_seconds) for role,request in requests.items()}
        if validation_code is not None:
            if validation_code!='/runtime/original-validator':raise ContractError('D54 v2 runtime has one fixed outer validator path')
            prepares['learner'].update(schema=VALIDATION_SCHEMA,validation=dict(code=validation_code,guest_mounted=False))
        self._json=canonical_bytes(dict(schema='harbor-d54-prepared-pair-v3' if validation_code is not None else 'harbor-d54-prepared-pair-v2',projection=projection.identity,
            lease_id=lease_id,setup_started=now,setup_end=now+setup_seconds,prepares=prepares)).decode()
        self._issued=None

    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)

    def start(self,ready,*,seconds,now=None,wall_now=None):
        now=time.monotonic() if now is None else now;wall_now=time.time() if wall_now is None else wall_now
        data=self.data
        if (self._issued is not None or any(not _finite(v) for v in (now,wall_now,seconds))
                or not 0<seconds<=EXECUTION_SECONDS or not data['setup_started']<=now<data['setup_end']):
            raise ContractError('D54 pair activity may start exactly once within original setup protection')
        if 'development_deadline_monotonic' in data and now+seconds>data['development_deadline_monotonic']:
            raise ContractError('D54 rollout cannot extend its original development session')
        if type(ready) is not dict or set(ready)!={'learner','support'}:
            raise ContractError('Both original D54 static workers must be ready before activity')
        requests={};messages={}
        for role,prepare in data['prepares'].items():
            row=ready[role];request=prepare['request'];process=row.get('worker_process') if type(row) is dict else None
            fields=dict(schema=prepare['schema'],role=role,prepare_sha256=digest(prepare),request_id=request['request_id'],
                lease_id=data['lease_id'],policy_sha256=request['policy_sha256'],static_input_sha256=digest(request),
                service_started=False,model_loaded=False,learner_started=False,activity_clock_issued=False)
            if prepare['schema']==VALIDATION_SCHEMA:fields['validation_scope_sha256']=digest(prepare['validation'])
            if (type(row) is not dict or set(row)!=set(fields)|{'worker_process','fresh_byte_hashes'}
                    or any(row[k]!=v or type(row[k]) is not type(v) for k,v in fields.items())
                    or type(row['fresh_byte_hashes']) is not int or row['fresh_byte_hashes']<=0
                    or type(process) is not dict or set(process)!={'pid','start'}
                    or any(type(process[k]) is not int or process[k]<=0 for k in process)
                    or wall_now>=prepare['setup_expires_at_unix']):
                raise ContractError('D54 static-ready identity, initial hash or no-activity proof differs')
            requests[role]=dict(request,seconds=seconds,expires_at_unix=wall_now+seconds)
            messages[role]=dict(schema=prepare['schema'],prepare_sha256=digest(prepare),ready_sha256=digest(row),
                worker_process=process,request=requests[role])
        scope=D54RolloutScope(canonical_bytes(dict(schema='harbor-d54-rollout-scope-v2',projection=data['projection'],
            lease_id=data['lease_id'],started_monotonic=now,deadline_monotonic=now+seconds,**requests)).decode())
        self._issued=canonical_bytes(dict(scope=scope.data,messages=messages,ready=ready)).decode()
        return json.loads(self._issued)['messages']

    @property
    def deadline(self):
        if self._issued is None:raise ContractError('Static preparation has no D54 activity deadline')
        return json.loads(self._issued)['scope']['deadline_monotonic']

    def authenticate(self,role,started,finished):
        if self._issued is None or role not in ('learner','support'):
            raise ContractError('D54 role has no issued original activity')
        issued=json.loads(self._issued);message=issued['messages'][role];original=message['request']
        expected={'schema','prepare_sha256','issued_request_sha256','effective_request','request_sha256',
            'worker_process','initial_byte_hashes','metadata_rechecks','original_activity_seconds','original_expires_at_unix'}
        if type(started) is not dict or set(started)!=expected:
            raise ContractError('Exact D54 static-to-active receipt required')
        effective=started['effective_request']
        if (type(effective) is not dict or set(effective)!=set(original)
                or any(effective[k]!=v for k,v in original.items() if k!='seconds')
                or not _finite(effective['seconds']) or not 0<effective['seconds']<=original['seconds']
                or started['schema']!=message['schema'] or started['prepare_sha256']!=message['prepare_sha256']
                or started['issued_request_sha256']!=digest(original) or started['request_sha256']!=digest(effective)
                or started['worker_process']!=message['worker_process']
                or started['original_activity_seconds']!=effective['seconds']
                or started['original_expires_at_unix']!=effective['expires_at_unix']
                or type(started['initial_byte_hashes']) is not int or started['initial_byte_hashes']<issued['ready'][role]['fresh_byte_hashes']
                or type(started['metadata_rechecks']) is not int or started['metadata_rechecks']<0):
            raise ContractError('D54 worker changed process, immutable input or original activity clock')
        expected_finish=dict(schema=message['schema'],prepare_sha256=message['prepare_sha256'],request_sha256=digest(effective),
            worker_process=message['worker_process'],cleanup_confirmed=True)
        if (type(finished) is not dict or set(finished)!=set(expected_finish)|{'result'}
                or any(finished[k]!=v or type(finished[k]) is not type(v) for k,v in expected_finish.items()) or type(finished['result']) is not dict
                or finished['result'].get('worker_process')!=message['worker_process']):
            raise ContractError('D54 static worker finish or process stop is unconfirmed')
        return effective,finished['result']

    def stopped(self,*,learner_started,learner_finished,support_started,support_finished,validation=None,
                validation_finished=None):
        learner,left=self.authenticate('learner',learner_started,learner_finished)
        support,right=self.authenticate('support',support_started,support_finished)
        if self.data.get('schema')=='harbor-d54-remote-development-prepared-pair-v2':
            from .d54_development_worker import verify_regular_log
            verify_regular_log(learner,left)
        scope=json.loads(self._issued)['scope'];scope.update(learner=learner,support=support)
        if self.data['prepares']['learner']['schema']==VALIDATION_SCHEMA and left.get('status')=='output_pending':
            remote_finish=left.get('validation_finished_monotonic');remote_end=left.get('validation_activity_deadline_monotonic')
            if (validation is None or left.get('original_validation')!=validation
                    or left.get('validator_resource_role')!='learner' or left.get('validation_within_activity') is not True
                    or not _finite(remote_finish) or not _finite(remote_end) or not 0<=remote_finish<remote_end):
                raise ContractError('D54 original validation must come from the same authenticated outer learner worker')
        if validation is None and validation_finished is not None:
            raise ContractError('Absent D54 validation cannot carry a completion stamp')
        if validation is not None and (not _finite(validation_finished)
                or not scope['started_monotonic']<=validation_finished<scope['deadline_monotonic']):
            raise TimeoutError('Original D54 output validation must finish inside the same rollout clock')
        result=D54RolloutScope(canonical_bytes(scope).decode()).stopped(learner_request=learner,
            learner_receipt=left,support_receipt=right,validation=validation)
        return dict(result,schema='harbor-d54-stopped-rollout-v2',prepared_pair_sha256=self.sha256,
            validation_finished_monotonic=validation_finished,
            learner_static_receipt_sha256=digest(learner_finished),support_static_receipt_sha256=digest(support_finished))
