"""Public scoring coverage prerequisites, distinct from metric quality."""
import math
from .scoring_policy import candidate_policy,control_endpoints


def coverage(record,contract,task_policy=None,*,samples=1024):
    policy=task_policy or {};p=candidate_policy(contract['task_id']);task=contract['task_id'];req=p['query_requirements']
    queries=[row['query'] for row in record['queries']];byid={q['id']:q for q in queries};defaults={k:v['default'] for k,v in contract['controls'].items()}
    reasons=[]
    if samples<p['geometry_samples_per_direction']:reasons.append('insufficient_surface_samples')
    minviews=req['static_views'] if task in ('D3.1','D3.2') else req['robot_views'] if task=='D3.3' else req['temporal_views']
    schedule=policy.get('evaluation_schedule')
    if schedule is not None:
        from .evaluation_schedule import schedule_coverage
        reasons.extend(schedule_coverage(record,schedule,contract)['reasons'])
    else:
        if record.get('evaluation_schedule_sha256') is not None:reasons.append('missing_evaluation_schedule')
        if any(len(row.get('renders',[]))<minviews for row in record['queries']):reasons.append('insufficient_matched_views')
    from .robot_schedule import reduced_schedule
    reduced=task=='D3.3' and reduced_schedule(schedule,contract)
    endpoints={k:set() for k in defaults};isolated={k:[] for k in defaults};combined=set()
    if task=='D3.3':
        baseline=byid.get(policy.get('baseline','baseline'))
        if baseline is None or baseline['controls']!=defaults:reasons.append('missing_default_robot_baseline')
        else:
            for name,value in defaults.items():endpoints[name].add(float(value))
        for q in queries:
            changed=[k for k in defaults if q['controls'].get(k,defaults[k])!=defaults[k]]
            if len(changed)>=2:combined.add(tuple(sorted(q['controls'].items())))
            if len(changed)==1:
                key=changed[0];isolated[key].append(q['id']);endpoints[key].add(float(q['controls'][key]))
        if not reduced and len(combined)<req['robot_combined_poses']:reasons.append('insufficient_combined_robot_poses')
    missing=[]
    for name,spec in contract['controls'].items():
        if reduced:
            if isolated[name]!=['probe_'+name]:missing.append(name)
            continue
        if not all(any(math.isclose(v,float(value),rel_tol=0,abs_tol=1e-9) for v in endpoints[name]) for value in control_endpoints(task,name,spec)):missing.append(name)
    if missing:reasons.append('missing_isolated_control_probes' if reduced else 'missing_isolated_control_endpoints')
    return dict(complete=not reasons,reasons=reasons,missing_control_endpoints=missing,
                isolated_queries=isolated,combined_robot_queries=len(combined),policy_version=p['version'],
                control_coverage_mode='one_isolated_probe_per_control' if reduced else 'legacy_endpoints')
