"""Task-scoped pneumatic observation/readiness policy; no visual-only relaxation."""
from pathlib import Path
import numpy as np
from .contract import read_json

POLICY='d42-pneumatic-technical-v1'
GATES=('input_consistency','reference_admission','public_boundary','scorer_regression','cluster_lifecycle','resource_allocation')

def audit_public(public):
    from caesrbench.tasks.d4_1_rigid_collision.package import inventory
    from .package import public_names
    p=Path(public);files=inventory(p)
    demos=[f'demo_{i:02d}' for i in range(1,5)]
    if (p/'corpus.json').exists():
        corpus=read_json(p/'corpus.json')
        from caesrbench.tasks.d4_common.c2_policy import corpus_policy
        policy=corpus_policy(corpus.get('task_id'),corpus.get('corpus_version'))
        demos=corpus.get('demo_cases')
        if corpus.get('task_id')!='D4.2' or demos!=[f'demo_{i:02d}' for i in range(1,policy.demo_count+1)]:
            raise ValueError('Invalid core12 pneumatic demo inventory')
    expected=public_names(demos)|{'task.json','budget.json','starter/submission.json','starter/predict.py','starter/summary.md','DEVELOPMENT.md','scene.json'}
    if (p/'corpus.json').exists():expected.add('corpus.json')
    if (p/'contract.json').exists():
        if read_json(p/'contract.json').get('schema') not in ('c2-public-contract-1','c2-public-contract-2'):raise ValueError('Unknown public contract')
        expected |= {'contract.json','observations.json','TASK_DETAILS.md','c2_tools.py','c2_submission.py',
                     'evaluation_support.py','pneumatic_contract.py','pneumatic_output.py'}
    if (p/'contract.json').exists() and read_json(p/'contract.json').get('schema')=='c2-public-contract-2':expected.add('inputs.json')
    if (p/'tail_metric.json').exists():expected |= {'tail_metric.json','TAIL_METRIC.md','tail_metrics.py'}
    if (p/'tail_metric.json').exists() and read_json(p/'tail_metric.json').get('metric_version')=='c2-observable-v1':
        expected |= {'c2_metric.py','observable_metric.py'}
    if set(files)!=expected:raise ValueError('D4.2 public whitelist mismatch')
    if read_json(p/'task.json')['task_id']!='D4.2':raise ValueError('Wrong pressure-observation task')
    c=read_json(p/'structure.json')
    if set(c)&{'source_area','line_area','heat','damping','regularization_Pa'}:raise ValueError('Hidden coefficients')
    for name in demos:
        with np.load(p/f'demos/{name}/pressure.npz',allow_pickle=False) as z:
            if set(z.files)!={'times','reservoir_pressure_Pa'}:raise ValueError('Unexpected public state field')
            t=z['times'];v=z['reservoir_pressure_Pa']
            if t.shape!=(601,) or v.shape!=(601,3) or not np.isfinite(v).all() or (v<=0).any() or not np.allclose(t,np.arange(601)/100):raise ValueError('Invalid reservoir observation')
    return dict(passed=True,demos=len(demos),numeric_response_public='three reservoir pressures only',numeric_pose_public=False)

def validate_readiness(config,candidate,receipt):
    if config.get('task_id')!='D4.2' or config.get('pilot_policy')!=POLICY:raise ValueError('Invalid pneumatic policy')
    if receipt.get('schema')!=POLICY or receipt.get('correct_solution_required') is not False or receipt.get('model_calls')!=0:raise ValueError('Invalid readiness scope')
    if any(receipt.get(k) is not True for k in ('passed','cleanup_confirmed','complete_corpus','all_stages_cluster')):raise ValueError('Incomplete cluster readiness')
    if set(receipt.get('technical_checks',{}))!=set(GATES) or not all(receipt['technical_checks'].values()):raise ValueError('Missing technical checks')
    from caesrbench.tasks.d4_1_rigid_collision.package import digest
    for rel,sha in receipt.get('evidence_sha256',{}).items():
        path=Path(candidate)/rel
        if not path.resolve().is_relative_to(Path(candidate).resolve()) or digest(path)!=sha:raise ValueError('Readiness evidence changed')
    if not receipt.get('evidence_sha256'):raise ValueError('Missing readiness evidence')
