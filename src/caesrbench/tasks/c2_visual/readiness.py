"""Task-scoped technical readiness; historical tasks keep correct-solution gates."""
import json
from pathlib import Path

D50_POLICY = 'd50-technical-surface-v1'
D50_METRIC = 'temporal_surface_rms_v1'  # historical receipts remain valid as recorded
D50_METRICS = {'c2-observable-v1:D5.1', D50_METRIC, 'd5.0-absolute-point-tail25-1', 'd5.0-absolute-point-tail25-tau5mm-k1-1'}
D50_GATES = ('input_consistency', 'demo_test_coverage', 'observation_review',
             'reference_refinement', 'public_boundary', 'scorer_regression')

def technical_policy(config, candidate):
    policy=config.get('readiness_policy')
    if policy is None:
        return False
    if config.get('task_id') not in ('D5.0', 'D5.1') or policy!=D50_POLICY:
        raise ValueError('Unsupported task readiness policy')
    evaluation=json.loads((Path(candidate)/'package/public/evaluation.json').read_text())
    if evaluation.get('metric_version') not in D50_METRICS:
        raise ValueError('D5 technical policy requires a supported geometric metric')
    return True

def validate_technical_evidence(numerical, config=None):
    from caesrbench.tasks.c2_common.corpus import validate_config, canonical_groups
    core_corpus = config is not None and validate_config(config)
    demo_count = len(config['demo_cases']) if core_corpus else 8
    expected_cases = demo_count + len(config["cases"]) if config is not None else 20
    if (numerical.get('readiness_policy')!=D50_POLICY or numerical.get('metric_version') not in D50_METRICS
        or numerical.get('cases')!=expected_cases or numerical.get('model_calls')!=0):
        raise ValueError('Missing D5 technical evidence identity')
    if core_corpus:
        if (numerical.get('corpus_version') != config['corpus_version'] or
                numerical.get('demo_cases') != demo_count or
                numerical.get('evaluation_cases') != len(config['cases']) or
                numerical.get('demo_case_ids') != config['demo_cases'] or
                numerical.get('evaluation_case_ids') != config['cases'] or
                canonical_groups(numerical.get('case_groups')) !=
                canonical_groups(config.get('case_groups', config.get('case_splits')))):
            raise ValueError('Missing source-bound core corpus technical evidence')
    elif expected_cases == 32 and (numerical.get('demo_cases') != 8 or numerical.get('evaluation_cases') != 24
                                or numerical.get('case_groups') != config.get('case_groups')):
        raise ValueError('Missing combined corpus technical evidence')
    gates=numerical.get('technical_checks',{})
    if set(gates)!=set(D50_GATES) or any(gates[k] is not True for k in D50_GATES):
        raise ValueError('Incomplete D5 technical checks')
    if not numerical.get('evidence_sha256'):
        raise ValueError('Missing D5 technical evidence hashes')

def validate_pilot_receipt(config,candidate,receipt):
    if config.get("task_id") == "D4.2":
        from caesrbench.tasks.d4_2_pneumatic.cluster_policy import validate_readiness
        return validate_readiness(config,candidate,receipt)
    if technical_policy(config,candidate):
        if (receipt.get('readiness_policy')!=D50_POLICY or
            receipt.get('schema')!='c2-technical-readiness-v1' or
            receipt.get('correct_solution_required') is not False or
            receipt.get('agent_difficulty_measured') is not False or
            any(receipt.get('technical_checks',{}).get(k) is not True for k in D50_GATES) or
            any(receipt.get(k) is not True for k in ('cleanup_confirmed','complete_corpus','all_stages_cluster'))):
            raise ValueError('Incomplete D5 technical readiness receipt')
    elif receipt.get('readiness_policy')==D50_POLICY:
        raise ValueError('D5 policy cannot authorize another task/candidate')
