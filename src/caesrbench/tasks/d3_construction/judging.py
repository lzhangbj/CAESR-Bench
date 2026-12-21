"""Numeric judging for the five current native construction tasks."""
from .evaluation import load_capture


def evaluate_diagnostics(actual_dir, reference_dir, *, samples=1024, task_policy=None,
                         contract=None, visual_review=None):
    from .contract import validate_contract
    validate_contract(contract)
    task = contract['task_id']
    if task == 'D3.1':
        from .landscape_metrics import evaluate_landscape
        if visual_review is not None:
            if (task_policy or {}).get('visual_review') is not None:
                raise ValueError('Duplicate visual review sources')
            task_policy = {**(task_policy or {}), 'visual_review': visual_review}
        return evaluate_landscape(actual_dir, contract=contract, task_policy=task_policy)
    if task == 'D3.2':
        from .interior_metrics import evaluate_interior
        return evaluate_interior(actual_dir, contract, task_policy, visual_review=visual_review)
    if visual_review is not None:
        raise ValueError('Visual rubric receipts require a static requirement task')
    if task == 'D3.3':
        from .robot_exterior import evaluate
        return evaluate(actual_dir, reference_dir, contract, task_policy)
    if task == 'D3.4':
        from .dress_reconstruction_metrics import evaluate_native
        return evaluate_native(actual_dir, reference_dir, contract, task_policy, samples=samples)
    from .horse_image_metrics import evaluate
    return evaluate(actual_dir, reference_dir, contract)


def validate_reference(reference_dir, contract, task_policy, samples):
    """Check trusted prerequisites before handling submitted-artifact errors."""
    from .contract import validate_contract, validate_queries
    validate_contract(contract)
    task = contract['task_id']
    if task == 'D3.1':
        from .landscape_metrics import validate_policy, validate_capture
        validate_policy(contract, task_policy)
        record, states = load_capture(reference_dir)
        validate_capture(record, states, contract)
        return {'status': 'landscape_example_validated_no_reference_scoring', 'benchmark_eligible': False}
    if task == 'D3.2':
        from .interior_metrics import validate_reference
        return validate_reference(reference_dir, contract, task_policy)
    if task == 'D3.4':
        from .dress_reconstruction_metrics import validate_native_reference
        validate_native_reference(reference_dir, contract, task_policy, samples)
        return {'status': 'dress_v2_reference_and_policy_validated', 'benchmark_eligible': False}
    if task == 'D3.5':
        from .horse_image_metrics import validate_reference
        if task_policy:
            raise ValueError('Horse scoring uses its published profile without private overrides')
        validate_reference(reference_dir, contract)
        return {'status': 'horse_reference_validated', 'benchmark_eligible': False}
    from .robot_exterior import validate_reference_geometry
    from .robot_metrics import surface_moments
    from .evaluation_schedule import schedule_coverage
    from .query_domain import validate_scoring_queries
    from PIL import Image
    from pathlib import Path
    if type(samples) is not int or not 32 <= samples <= 8192:
        raise ValueError('Invalid metric sampling policy')
    policy = task_policy or {}
    if set(policy) - {'baseline', 'evaluation_schedule'} or policy.get('baseline', 'baseline') != 'baseline':
        raise ValueError('Robot scoring requires its public schedule and fixed baseline')
    record, states = load_capture(reference_dir)
    validate_reference_geometry(record, states, contract)
    queries = [row['query'] for row in record['queries']]
    validate_queries(queries, contract)
    validate_scoring_queries(queries, contract)
    measured = schedule_coverage(record, policy['evaluation_schedule'], contract)
    if not measured['complete']:
        raise ValueError('Reference schedule coverage: ' + str(measured['reasons']))
    for state in states.values():
        if set(state) != set(contract['components']):
            raise ValueError('Reference components differ from contract')
        for mesh in state.values():
            surface_moments(mesh)
    for row in record['queries']:
        for render in row['renders']:
            with Image.open(Path(reference_dir) / row['query']['id'] / render['file']) as image:
                image.verify()
    return {'status': 'reference_and_policy_validated', 'benchmark_eligible': False}
