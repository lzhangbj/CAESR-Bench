"""Evidence-bound technical migration admission, separate from model evaluation."""
import hashlib
import json
from pathlib import Path

SCHEMA = 'c2-technical-admission-2'
REQUIRED = ('boundary', 'execution', 'numerical_equivalence', 'contract')


def identity(path):
    p=Path(path)
    return dict(path=str(p.resolve()),sha256=hashlib.sha256(p.read_bytes()).hexdigest())


def verify_evidence(record):
    p=Path(record['path'])
    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=record['sha256']:
        raise ValueError('Technical evidence changed or missing')
    value=json.loads(p.read_text())
    if value.get('passed') is not True:
        raise ValueError('Technical evidence has not passed')
    return value


def validate(receipt, expected_identity, *, diagnostic=False):
    if receipt.get('schema')!=SCHEMA or receipt.get('passed') is not True:
        raise ValueError('Passing C2 technical admission required')
    if receipt.get('identity')!=expected_identity:
        raise ValueError('Technical admission does not bind current package/runtime/source')
    for category in REQUIRED:
        evidence=receipt.get('evidence',{}).get(category)
        if not evidence:raise ValueError('Missing technical evidence: '+category)
        verify_evidence(evidence)
    stages=receipt.get('qualification',{})
    if stages.get('technical_admission',{}).get('status')!='passed':
        raise ValueError('Technical admission not granted')
    if not diagnostic:
        _validate_formal(receipt, expected_identity)
    return receipt


def issue(expected_identity, evidence):
    if set(evidence)!=set(REQUIRED):raise ValueError('Four explicit technical evidence categories required')
    records={key:identity(value) for key,value in evidence.items()}
    for record in records.values():verify_evidence(record)
    return dict(schema=SCHEMA,passed=True,identity=expected_identity,evidence=records,
        qualification=dict(technical_admission=dict(status='passed'),
            agent_smoke=dict(status='pending'),
            formal_launch_admission=dict(status='pending'),
            formal_eval=dict(status='deferred_by_user')))


FORMAL_REQUIRED = ('release_contract', 'launch_checks', 'coverage_review')


def identity_digest(expected_identity):
    return hashlib.sha256(json.dumps(expected_identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _validate_formal(receipt, expected_identity):
    stage=receipt.get('qualification',{}).get('formal_launch_admission',{})
    if stage.get('status')!='passed':
        raise ValueError('Formal launch admission not granted; diagnostic is separate')
    if stage.get('schema')!='c2-formal-launch-admission-1':
        raise ValueError('Evidence-bound formal launch admission required')
    records=stage.get('evidence',{})
    if set(records)!=set(FORMAL_REQUIRED):raise ValueError('Three formal evidence categories required')
    task=expected_identity.get('task_id',expected_identity.get('task'))
    for category in FORMAL_REQUIRED:
        value=verify_evidence(records[category])
        if value.get('identity_sha256')!=identity_digest(expected_identity) or value.get('task_id')!=task:
            raise ValueError('Formal evidence does not bind current task identity')
        if category=='release_contract':
            if value.get('formal_seconds')!=6000 or value.get('private_case_count')!=12 or value.get('primary_metric')!='scores.tail_25.avg':
                raise ValueError('Formal budget/corpus/metric contract mismatch')
        elif category=='launch_checks':
            if value.get('model_calls')!=0 or any(value.get(k) is not True for k in ('explicit_provider_required','negative_gate_verified','dispatch_verified')):
                raise ValueError('Model-free formal dispatch and negative-gate checks required')
        elif not isinstance(value.get('coverage_scope'),str) or not value['coverage_scope'].strip():
            raise ValueError('Explicit representative diagnostic coverage scope required')
    if stage.get('model_selection')!='explicit_at_launch' or stage.get('development_seconds')!=6000:
        raise ValueError('Explicit formal configuration required')


def issue_formal(technical_receipt, expected_identity, evidence):
    """Grant launch readiness from bound evidence; never claim a formal model run."""
    import copy
    validate(technical_receipt,expected_identity,diagnostic=True)
    if set(evidence)!=set(FORMAL_REQUIRED):raise ValueError('Three formal evidence categories required')
    result=copy.deepcopy(technical_receipt)
    result['qualification']['formal_launch_admission']=dict(
        schema='c2-formal-launch-admission-1',status='passed',
        evidence={k:identity(v) for k,v in evidence.items()},
        model_selection='explicit_at_launch',development_seconds=6000,
        scope='Engineering launch readiness; representative diagnostic coverage is separately stated. No formal model evaluation has been run.')
    result['qualification']['formal_eval']=dict(status='deferred_by_user')
    validate(result,expected_identity,diagnostic=False)
    return result
