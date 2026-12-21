"""Public candidate scoring design. Proposed bands, not a qualified release.

Changing these constants versions scoring and invalidates new acceptance bindings.
Private schedules/answers are deliberately absent from this module.
"""
from copy import deepcopy
import hashlib
import json

VERSION = 'd3-candidate-scoring-v2'
WEIGHTS = {'D3.3': {'geometry':.40,'control_response':.25,'structural_quality':.10,'appearance':.25}}
# Each band is [zero-penalty tolerance, exponential decay scale], in named units.
BANDS = {
 'rgb_rmse': [.03,.15], 'one_minus_ssim': [.05,.30],
 'robot_response_m': [.002,.01], 'robot_response_m2': [.0001,.0005],
 'profile_area_l1_fraction': [.005,.05], 'profile_normal_tensor_l1': [.005,.05],
}
GEOMETRY = {
 'D3.3': {'default':[.002,.01], 'regions':{}, 'excluded':[]},
}


def candidate_policy(task_id):
    if task_id not in WEIGHTS:raise ValueError('Unknown D3 task')
    result=deepcopy(dict(version=VERSION,task_id=task_id,status='proposed_fixture_validated_not_release_calibrated',
        weights=WEIGHTS[task_id],bands=BANDS,geometry=GEOMETRY[task_id],
        minimum_component_quality=.5,minimum_total_score=70.,geometry_samples_per_direction=1024,
        minimum_required_region_geometry_quality=.5,
        appearance='equal view mean of 0.5*credit(rgb_rmse)+0.5*credit(1-ssim); no LPIPS weight',
        geometry_aggregation='equal regions within query, equal queries within strata, equal strata',
        query_requirements=dict(static_views=3,robot_views=3,temporal_views=3,
            require_interval_endpoints=True,require_subframe=True,
            direct_controls='both published endpoints for every control in isolated pairs',
            robot_combined_poses=8),
        missing='required missing/unresolved component or coverage => incomplete, null candidate_score; never renormalize',
        official_score=None,benchmark_eligible=False))
    from .structural_metrics import DEFAULT_POLICY
    result['local_structure']={**deepcopy(DEFAULT_POLICY),'self_crossings':False}
    result['maximum_added_self_crossed_area_fraction']=.001
    result['minimum_functional_response_fraction']=.1
    if task_id in ('D3.3','D3.4'):
        result['appearance_foreground']=dict(version='d3-fixed-background-reference-mask-v1',
            background_rgb8=[97,97,97],channel_difference_threshold8=2,
            support='reference pixels with any channel differing from fixed background by more than threshold; never prediction-selected',
            ssim='reference-center windows, excluded context fixed to neutral 0.5 for both images',
            empty='reference error; never a perfect image score')
        result['appearance']='equal view mean of 0.5*credit(foreground rgb_rmse)+0.5*credit(1-foreground ssim); full-frame diagnostics retained; no LPIPS weight'
    result['metric_definitions']={
        'required_region_geometry_gate':'Every required non-excluded region at every sampled query must have soft surface F-score >=0.5; missing or duplicate regional measurements leave the gate unresolved. Regional failure cannot be averaged away.',
        'control_response':'Mean equally over controls, endpoint probes, then reference-responsive regions; each response quality is 0.5 C(norm(delta_centroid_A-delta_centroid_R)) + 0.5 C(Frobenius(delta_cov_A-delta_cov_R)). ',
        'response_gate':'Most responsive reference region maximizes max(norm(delta_centroid),sqrt(Frobenius(delta_cov))); require actual >=0.1*reference in that region.',
        'local_structure':'Equal mean of C(profile area L1) and C(profile normal-tensor L1), balanced over regions/queries/strata. Profile errors=max over directions of sum over bins of absolute area difference or Frobenius tensor difference, divided by reference area.',
        'authored_motion_gate':'Reference region with greatest centroid path length must retain at least10% of that path length in actual playback.',
        'temporal_differences':'velocity_i=(c[i+1]-c[i])/dt[i]; acceleration_i=2*(v[i+1]-v[i])/(dt[i+1]+dt[i]); compare actual-reference before norms/RMS.',
    }
    return result


def policy_digest(task_id):
    return hashlib.sha256(json.dumps(candidate_policy(task_id),sort_keys=True,allow_nan=False).encode()).hexdigest()


def geometry_band(task_id,region):
    p=GEOMETRY[task_id]
    return tuple(p['regions'].get(region,p['default']))


def control_endpoints(task_id,name,spec):
    return (spec['min'],spec['max'])


def contract_policy_digest(spec):
    if spec.get('category_scoring') is not None:
        from caesrbench.tasks.c1_scoring import from_contract, digest
        return digest(dict(category_scoring=from_contract(spec),
            measurement_policy_sha256=contract_policy_digest({k:v for k,v in spec.items() if k!='category_scoring'})))
    if spec.get('profile')=='d3.3-observable-exterior-v1-candidate':
        from .robot_exterior import policy
        return hashlib.sha256(json.dumps(policy(),sort_keys=True,allow_nan=False).encode()).hexdigest()
    from .dress import is_dress,policy_digest as dress_digest
    if is_dress(spec):return dress_digest(spec)
    from .workshop_interior import is_interior, policy as interior_policy
    if is_interior(spec):
        return hashlib.sha256(json.dumps(interior_policy(spec),sort_keys=True,allow_nan=False).encode()).hexdigest()
    from .landscape_policy import is_landscape, policy_digest as landscape_digest
    if is_landscape(spec):
        return landscape_digest(spec)
    from .horse_contract import is_horse, policy_digest as horse_digest
    if is_horse(spec):return horse_digest(spec)
    task = spec['task_id']
    if task == 'D3.1':return landscape_digest()
    if task == 'D3.2':return hashlib.sha256(json.dumps(interior_policy(),sort_keys=True,allow_nan=False).encode()).hexdigest()
    if task == 'D3.4':return dress_digest()
    if task == 'D3.5':
        from .horse_images import policy as image_policy
        return hashlib.sha256(json.dumps(image_policy(),sort_keys=True,allow_nan=False).encode()).hexdigest()
    return policy_digest(task)
