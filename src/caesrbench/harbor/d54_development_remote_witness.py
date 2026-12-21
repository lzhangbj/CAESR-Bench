"""Immutable complete-row witness for one authenticated support-local case.

This verifies correspondence, not transport provenance or allocation authority.
Only the exact owned D54 facade client may use it after checking the remote
launch/PID/nonce and its currently pending request. It never hashes a pretend
controller-side candidate copy and cannot authorize a legacy post invocation.
"""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import asdict,dataclass
import json
import math

from .d54_development_facade import FacadeRequest
from .d54_development_remote_inputs import D54FacadeStaticInputs,validate,PUBLIC
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .schema import ContractError,FileIdentity,canonical_bytes,digest


@dataclass(frozen=True)
class D54RemoteProjectionWitness:
    _json: str

    @classmethod
    def create(cls,*,inputs,claim,request,snapshot,record,lease_id,launch_sha256,payload_sha256):
        if cls is not D54RemoteProjectionWitness or type(inputs) is not D54FacadeStaticInputs or type(request) is not FacadeRequest:
            raise ContractError('Exact D54 original inputs and current remote facade request required')
        value=dict(schema='harbor-d54-remote-projection-witness-v1',inputs=inputs.verify(),
            claim=claim,request=asdict(request),snapshot=snapshot,record=record,
            lease_id=lease_id,launch_sha256=launch_sha256,payload_sha256=payload_sha256)
        result=cls(canonical_bytes(value).decode());result.verify();return result

    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    @property
    def identity(self):return self.data['record']['projection']
    @property
    def case_id(self):return self.identity['case_id']
    @property
    def facade_request_sha256(self):return self.identity['facade_request_sha256']
    @property
    def learner_files(self):return tuple(FileIdentity(**row) for row in self.identity['learner_files'])
    @property
    def support_files(self):return tuple(FileIdentity(**row) for row in self.identity['support_files'])
    @property
    def request(self):return FacadeRequest(**self.data['request'])

    def verify(self):
        if type(self) is not D54RemoteProjectionWitness:raise ContractError('Exact D54 remote witness required')
        row=self.data
        if set(row)!={'schema','inputs','claim','request','snapshot','record','lease_id','launch_sha256','payload_sha256'} or row['schema']!='harbor-d54-remote-projection-witness-v1':
            raise ContractError('D54 remote witness shape changed')
        inputs=validate(row['inputs']);context=inputs['context'];claim=row['claim'];record=row['record'];snapshot=row['snapshot']
        if type(row['request']) is not dict or type(snapshot) is not dict:raise ContractError('D54 remote request/snapshot shape changed')
        try:request=FacadeRequest(**row['request'])
        except TypeError as exc:raise ContractError('D54 remote request fields changed') from exc
        if (type(claim) is not dict or claim.get('schema')!='harbor-d54-support-facade-mailbox-v2'
                or claim.get('owner_scope')!={'lease_id':row['lease_id'],'launch_sha256':row['launch_sha256']}
                or claim.get('context_sha256')!=inputs['context_sha256'] or claim.get('payload_sha256')!=row['payload_sha256']
                or claim.get('storage_owner')!='support-work' or claim.get('resource_release_confirmed') is not False
                or type(record) is not dict or record.get('schema')!='harbor-d54-support-local-case-projection-v1'
                or record.get('inputs_sha256')!=digest(inputs) or record.get('facade_claim_sha256')!=digest(claim)
                or record.get('worker_process')!=claim.get('worker_process')
                or record.get('request_sha256')!=digest(row['request']) or record.get('activity_started') is not False
                or record.get('original_run_history_retained') is not True):
            raise ContractError('D54 witness belongs to another support launch/process/context')
        process=claim.get('worker_process')
        if type(process) is not dict or set(process)!={'pid','start'} or any(type(v) is not int or v<=0 for v in process.values()):
            raise ContractError('D54 support process identity missing')
        for value,length in ((claim.get('nonce'),32),(row['launch_sha256'],64),(row['payload_sha256'],64),(request.nonce,32)):
            if type(value) is not str or len(value)!=length or any(c not in '0123456789abcdef' for c in value):
                raise ContractError('D54 witness nonce/source identity malformed')
        if (request.kind!='run_development' or request.case_id not in context['public_cases'] or request.rollout_limit_seconds!=EXECUTION_SECONDS
                or type(request.development_deadline) not in (int,float) or not math.isfinite(request.development_deadline)
                or request.development_deadline<=0 or type(request.tool_sequence) is not int
                or type(request.run_sequence) is not int or request.run_sequence<=0
                or request.tool_sequence<request.run_sequence
                or request.path!='/workspace/development/work/run_'+format(request.run_sequence,'03d')
                or snapshot.get('schema')!='harbor-d54-development-snapshot-v1'
                or snapshot.get('request_nonce')!=request.nonce or snapshot.get('request_sha256')!=digest(row['request'])
                or snapshot.get('context_sha256')!=request.context_sha256 or snapshot.get('run_sequence')!=request.run_sequence
                or snapshot.get('directory')!=request.path+'/submission'
                or snapshot.get('is_accepted_artifact') is not False or snapshot.get('resource_release_confirmed') is not False):
            raise ContractError('D54 original remote run/snapshot differs')
        files=snapshot.get('files');modes=snapshot.get('modes')
        if (type(files) is not dict or 'solution.py' not in files or type(modes) is not dict or set(modes)!=set(files)
                or type(snapshot.get('bytes')) is not int or not 0<=snapshot['bytes']<=5*1024**3
                or any(type(mode) is not int or mode not in (0o444,0o445,0o454,0o455,0o544,0o545,0o554,0o555) for mode in modes.values())):
            raise ContractError('D54 original frozen candidate inventory differs')
        expected={'learner':{},'support':{}};bound={r['path']:r['sha256'] for r in (*context['public_files'],*context['private_files'])}
        for name in context['case_learner_paths'][request.case_id]:expected['learner']['public/'+name.removeprefix(PUBLIC)]=bound[name]
        for name,sha in files.items():FileIdentity(name,sha);expected['learner']['submission/'+name]=sha
        for name in (*[SOURCE_ROOT+n for n,_ in SOURCE_PINS],
                     'src/caesrbench/tasks/c2_common/metric.py','src/caesrbench/tasks/d4_common/tail_metrics.py'):
            expected['support']['code/'+name.removeprefix('src/')]=bound[name]
        model='assets/scoring/D5.4-model/'
        for name,sha in bound.items():
            if name.startswith(model):expected['support']['private/model/'+name.removeprefix(model)]=sha
        for name,target in ((context['atlas'],'private/scoring/atlas.npz'),(context['config'],'private/scoring/config.json'),
                            (context['references'][request.case_id]['trajectory'],'private/scoring/reference.npz')):
            expected['support'][target]=bound[name]
        identity=dict(schema='harbor-d54-development-case-projection-v1',binding_sha256=inputs['binding_sha256'],
            snapshot_sha256=digest(snapshot),context_sha256=inputs['context_sha256'],request_nonce=request.nonce,
            facade_request_sha256=digest(row['request']),case_id=request.case_id,
            learner_files=[dict(path=n,sha256=sha) for n,sha in sorted(expected['learner'].items())],
            support_files=[dict(path=n,sha256=sha) for n,sha in sorted(expected['support'].items())],
            is_accepted_artifact=False,learner_has_private_physics=False,learner_has_future_cases=False,scientific_sources_modified=False)
        if record.get('projection')!=identity or record.get('projection_sha256')!=digest(identity):
            raise ContractError('D54 remote projection omitted, added or changed an original current-case input')
        return identity
