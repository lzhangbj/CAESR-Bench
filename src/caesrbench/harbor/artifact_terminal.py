"""Explicit authenticated D1 terminal branches, never synthetic stage handoffs."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .pipeline import StageHandoff
from .schema import ContractError, canonical_bytes, digest

STAGES=('build','judge_inspect','judge_align','judge_render','judge_score')


def _read(handoff,receipt,name,limit):
    if name not in receipt['outputs']:
        raise ContractError('Terminal proof missing from authenticated outputs')
    with (handoff.directory/'outputs'/name).open('rb') as stream:raw=stream.read(limit+1)
    if len(raw)>limit or hashlib.sha256(raw).hexdigest()!=receipt['outputs'][name]:
        raise ContractError('Terminal proof bytes changed or exceeded protection')
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result:raise ContractError('Duplicate terminal proof key')
            result[key]=value
        return result
    try:
        value=json.loads(raw,object_pairs_hook=pairs);canonical_bytes(value)
    except (ValueError,TypeError) as exc:raise ContractError('Invalid terminal proof JSON') from exc
    if not isinstance(value,dict):raise ContractError('Terminal proof must be an object')
    return value


@dataclass(frozen=True)
class D1TerminalPolicy:
    binding_sha256: str
    task_id: str
    worker_sha256: tuple[tuple[str,str],...]

    @classmethod
    def for_binding(cls,binding):
        if binding.task_id not in ('D1.3','D1.5'):
            raise ContractError('Only original D1.3/.5 terminal branches are implemented')
        files={f.path:f.sha256 for f in binding.runtime_files}
        expected=[]
        for name in ('d1_entry.py','d1_stage.py'):
            path='artifact/'+name
            sha=hashlib.sha256((Path(__file__).parent/'tasks'/name).read_bytes()).hexdigest()
            if files.get(path)!=sha:raise ContractError('Terminal policy requires the reviewed bound D1 workers')
            expected.append((path,sha))
        if any(binding.entrypoints.get(stage)!='artifact/d1_stage.py'
               or not set(dict(expected))<=set(binding.stage_inputs.get(stage,())) for stage in STAGES):
            raise ContractError('Terminal policy workers must be selected by every actual stage')
        return cls(binding.sha256,binding.task_id,tuple(expected))

    @property
    def identity(self):
        return dict(schema='harbor-d1-terminal-policy-v1',binding_sha256=self.binding_sha256,
            task_id=self.task_id,workers=dict(self.worker_sha256),
            implementation_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            stages=list(STAGES),build_failure='authenticated_candidate_failed',
            native_failure={'stages':['judge_align','judge_score'],'exit_code':3,
                            'status':'invalid_submission','proof':'d1-outcome.json','report':'report.json'})

    @property
    def sha256(self):return digest(self.identity)

    def verify(self,binding,profile):
        binding.validate_identity(profile)
        if self!=self.for_binding(binding):raise ContractError('Terminal policy binding or worker identity changed')
        rows=[s for s in profile.stages if s.data['kind'] in ('build','capture','judge','execution','compile')]
        if tuple(s.stage_id for s in rows)!=STAGES:
            raise ContractError('Terminal policy requires the exact original D1 chain')

    def decide(self,handoff,*,binding,profile,accepted,case_id):
        self.verify(binding,profile)
        if not isinstance(handoff,StageHandoff):raise ContractError('Terminal requires a trusted stage handoff')
        receipt=handoff.verify()
        expected=dict(binding_sha256=binding.sha256,profile_sha256=profile.sha256,task_id=binding.task_id,
            accepted_receipt_sha256=accepted.receipt_sha256,case_id=case_id)
        if case_id not in binding.case_ids or any(receipt.get(k)!=v for k,v in expected.items()):
            raise ContractError('Terminal stage identity mismatch')
        stage=receipt['stage_id'];reason=None;outputs=()
        if stage=='build' and receipt['status']=='candidate_failed':
            reason='build_candidate_failed'
        elif stage in ('judge_align','judge_score'):
            if receipt['status']!='completed':raise ContractError('Scorer failure is not a candidate terminal')
            report=_read(handoff,receipt,'report.json',1024**2) if 'report.json' in receipt['outputs'] else None
            marker='d1-outcome.json' in receipt['outputs']
            if marker or report is not None and report.get('status')=='invalid_submission':
                proof=_read(handoff,receipt,'d1-outcome.json',4096)
                if (proof!=dict(task_id=binding.task_id,stage_id=stage,original_exit_code=3,status='invalid_submission')
                        or type(proof.get('original_exit_code')) is not int
                        or report is None or report.get('task_id')!=binding.task_id
                        or report.get('status')!='invalid_submission' or not isinstance(report.get('error'),str)):
                    raise ContractError('Original numeric candidate terminal proof does not match')
                reason='native_numeric_exit_3';outputs=('report.json','d1-outcome.json')
        if reason is None:return None
        index=STAGES.index(stage)
        return ArtifactTerminalDecision(canonical_bytes(dict(schema='harbor-artifact-terminal-v1',
            **expected,policy_sha256=self.sha256,stage_id=stage,trigger_receipt_sha256=handoff.receipt_sha256,
            status='invalid_submission',reason=reason,executed_stages=list(STAGES[:index+1]),
            skipped_stages=list(STAGES[index+1:]),report_outputs=list(outputs),cleanup_confirmed=True)).decode())


@dataclass(frozen=True)
class ArtifactTerminalDecision:
    _json: str

    @property
    def data(self):return json.loads(self._json)

    def verify(self,*,policy,binding,profile,accepted,case_id,handoffs):
        if not isinstance(policy,D1TerminalPolicy):raise ContractError('Explicit terminal policy required')
        value=self.data
        prefix=value.get('executed_stages')
        if not isinstance(prefix,list) or not prefix or set(handoffs)!={(case_id,s) for s in prefix}:
            raise ContractError('Terminal reader requires exactly the executed stage prefix')
        stage=value.get('stage_id')
        if stage!=prefix[-1]:raise ContractError('Terminal stage differs from its prefix')
        trigger=handoffs[case_id,stage]
        actual=policy.decide(trigger,binding=binding,profile=profile,accepted=accepted,case_id=case_id)
        if actual is None or actual.data!=value:
            raise ContractError('Terminal decision does not match authenticated original outcome')
        return value
