"""Transparent candidate score aggregation; does not admit or qualify a case."""
import math
from .scoring_policy import candidate_policy


def credit(error, tolerance, scale):
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in (error,tolerance,scale)) or error<0 or tolerance<0 or scale<=0:
        raise ValueError('Invalid scoring measurement/band')
    return math.exp(-max(0.,error-tolerance)/scale)


def mean(values):
    values=list(values)
    return sum(values)/len(values) if values else None


def aggregate(task_id,components,*,gates,coverage_complete):
    p=candidate_policy(task_id);weights=p['weights']
    if set(components)-set(weights):raise ValueError('Unknown score component')
    if type(coverage_complete) is not bool:raise ValueError('Coverage must be explicit')
    if not isinstance(gates,dict) or any(v is not None and type(v) is not bool for v in gates.values()):raise ValueError('Gate status must be true/false/unresolved')
    missing=[k for k in weights if components.get(k) is None]
    for k,v in components.items():
        if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1):raise ValueError('Invalid normalized score')
    failed=[k for k,v in gates.items() if v is False]
    unresolved=[k for k,v in gates.items() if v is None]
    complete=not missing and coverage_complete and not unresolved
    score=100*sum(weights[k]*components[k] for k in weights) if complete else None
    return dict(version=p['version'],status='complete_candidate_measurement' if complete else 'incomplete',
        candidate_score=score,components={k:dict(weight=weights[k],quality=components.get(k)) for k in weights},
        gates=gates,failed_gates=failed,unresolved_gates=unresolved,missing_components=missing,
        coverage_complete=coverage_complete,
        candidate_success=bool(complete and not failed and score>=p['minimum_total_score'] and all(components[k]>=p['minimum_component_quality'] for k in weights)),
        official_score=None,benchmark_eligible=False,
        policy_status=p['status'])


def _balanced(rows,field,queries):
    """Regions balanced per query; query strata balanced independently of counts."""
    byid={q['id']:q for q in queries};groups={}
    for row in rows:
        q=byid[row['query']]
        stratum='configuration' if q.get('controls') else 'playback_or_static'
        groups.setdefault(stratum,{}).setdefault(row['query'],[]).append(row[field])
    return mean(mean(mean(regions) for regions in group.values()) for group in groups.values())


def score_diagnostics(result,queries,contract,*,coverage_complete,task_policy=None):
    """Consume measured outputs only. Missing measurements remain missing."""
    task=contract['task_id'];p=candidate_policy(task);bands=p['bands'];extra=result['task_diagnostics']
    c=lambda e,k:credit(float(e),*bands[k])
    schedule=(task_policy or {}).get('evaluation_schedule')
    if schedule is not None:
        from .evaluation_schedule import validate_schedule, metric_coverage, grouped_quality, digest
        validate_schedule(schedule,contract)
        if (len(queries)!=len(schedule['queries']) or
            {q['id']:q for q in queries}!={q['id']:q for q in schedule['queries']}):raise ValueError('Scoring queries differ from schedule')
        result['measurement_coverage']=metric_coverage(result,schedule,contract,p['geometry']['excluded'])
        coverage_complete=coverage_complete and result['measurement_coverage']['complete']
    balance=lambda rows,field,metric: grouped_quality(rows,field,schedule['metric_groups'][metric]) if schedule is not None else _balanced(rows,field,queries)
    quality={}
    rows=[r for r in result.get('geometry',[]) if r['region'] not in p['geometry']['excluded']]
    quality['geometry']=balance(rows,'soft_fscore','geometry')
    appearance=[{**r,'quality':.5*c(r['rgb_rmse'],'rgb_rmse')+.5*c(max(0,1-r['ssim']),'one_minus_ssim')} for r in result.get('appearance',[])]
    quality['appearance']=balance(appearance,'quality','appearance')
    gates={'artifact_integrity':True,
           'required_region_geometry':_required_region_geometry(rows,queries,contract,p)}
    if task != 'D3.3':
        raise ValueError('Shared diagnostic aggregation is only for the current robot')
    if task=='D3.3':
        defaults={k:v['default'] for k,v in contract['controls'].items()};qmap={q['id']:q for q in queries};bycontrol={};responses=[];response_leaves={'centroid':{},'covariance':{}}
        for row in extra.get('rows',[]):
            q=qmap[row['query']];changed=[k for k in defaults if q['controls'].get(k,defaults[k])!=defaults[k]]
            if len(changed)!=1:continue
            active=[r for r in row['regions'].values() if r['reference_centroid_response_m']>1e-8 or r.get('reference_covariance_response_m2',0)>1e-12]
            bycontrol.setdefault(changed[0],[]).append(mean(.5*c(r['control_response_centroid_error_m'],'robot_response_m')+.5*c(r['control_response_covariance_error_m2'],'robot_response_m2') for r in active))
            for leaf,field,band in (('centroid','control_response_centroid_error_m','robot_response_m'),('covariance','control_response_covariance_error_m2','robot_response_m2')):
                response_leaves[leaf].setdefault(changed[0],[]).append(mean(c(r[field],band) for r in active))
            responses.append(_responsive(active))
        response_rows=extra.get('rows',[])
        response_ids=[row['query'] for row in response_rows]
        response_complete=(len(response_ids)==len(set(response_ids)) and set(response_ids)==set(qmap)
                           and all(set(row['regions'])==set(contract.get('components',[])) for row in response_rows)
                           and set(bycontrol)==set(defaults))
        quality['control_response']=mean(mean(v for v in values if v is not None) for values in bycontrol.values()) if response_complete and bycontrol and all(any(v is not None for v in values) for values in bycontrol.values()) else None
        gates['control_dependencies']=all(responses) if responses else None
        quality['structural_quality']=result.get('local_structure',{}).get('quality')
    outcome=aggregate(task,quality,gates=gates,coverage_complete=coverage_complete)
    outcome['response_components']={leaf:mean(mean(v for v in rows if v is not None) for rows in controls.values())
        if quality.get('control_response') is not None else None for leaf,controls in response_leaves.items()}
    if schedule is not None:
        outcome['evaluation_schedule_sha256']=digest(schedule)
        outcome['evaluation_schedule_revision']=schedule['revision']
    return outcome


def _required_region_geometry(rows,queries,contract,policy):
    regions=set(contract.get('components',[]))-set(policy['geometry']['excluded'])
    expected={(q['id'],region) for q in queries for region in regions}
    measured={(r['query'],r['region']) for r in rows}
    if not expected or measured!=expected or len(rows)!=len(expected):return None
    return all(r['soft_fscore']>=policy['minimum_required_region_geometry_quality'] for r in rows)


def _responsive(regions):
    """Require at least 10% response of the most responsive reference region.

    Witness magnitude max(centroid displacement,sqrt(covariance-change norm))
    has metre units and uses no cross-submission vertex correspondence.
    """
    magnitude=lambda r,p:max(r.get(p+'centroid_response_m',0),math.sqrt(r.get(p+'covariance_response_m2',0)))
    if not regions:return False
    witness=max(regions,key=lambda r:magnitude(r,'reference_'))
    reference=magnitude(witness,'reference_')
    return reference>1e-8 and magnitude(witness,'actual_')>=.1*reference


def _motion_present(regions):
    moving=[r for r in regions if r.get('reference_centroid_travel_m',0)>1e-8]
    if not moving:return None
    witness=max(moving,key=lambda r:r['reference_centroid_travel_m'])
    actual=witness.get('actual_centroid_travel_m')
    return None if actual is None else actual>=.1*witness['reference_centroid_travel_m']
