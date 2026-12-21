"""Adapters from measured task reports to the versioned C1 category contract."""
from copy import deepcopy
from functools import wraps
import inspect
import math
from .c1_scoring import VERSION, aggregate, camera_quality, from_case, from_contract


def mean(values):
    values=list(values)
    return math.fsum(values)/len(values) if values and all(v is not None for v in values) else None


def apply_d1(report, case, task_id, *, packed_reference=None):
    enabled=from_case(case,task_id)
    if enabled is None and packed_reference is not None:
        import json
        from pathlib import Path
        from .c1_scoring import validate
        path=Path(packed_reference)/'category_scoring.json'
        if path.exists(): enabled=validate(json.loads(path.read_text()),task_id)
    if enabled is None: return report
    old=deepcopy({k:report[k] for k in ('summary','components','engineering_composite','primary_score',
        'candidate_primary_score','primary_score_components','primary_score_weights','primary_score_version','score_version','metric_parameters') if k in report})
    values={}
    if task_id=='D1.1':
        c=report.get('components',{})
        values=dict(surface=c.get('geometry'),depth=c.get('depth_consistency'))
        for name in ('object','table'):
            values[name+'_appearance']=c.get('appearance_regions',{}).get('objects' if name=='object' else name,{}).get('score')
    elif task_id=='D1.3':
        c=report.get('engineering_composite',{})
        values=dict(surface=c.get('geometry'),depth=c.get('depth'),appearance=c.get('appearance'))
    elif task_id=='D1.5':
        c=report.get('primary_score_components') or {}
        values=dict(surface=c.get('G'),depth=c.get('D'),appearance=c.get('A'))
    else:
        c=report.get('primary_score_components') or {}
        values=dict(surface=c.get('geometry'),appearance=c.get('appearance'))
        if task_id=='D1.4': values.update(body_fit=c.get('body_fit'),silhouette=c.get('silhouette'))
        else: values['depth']=c.get('depth_consistency')
    if report.get('camera_diagnostics'):
        values.update(camera_quality(report['camera_diagnostics'],task_id))
    invalid=report.get('status')=='invalid_submission' or report.get('primary_score_status') in ('invalid_submission','incomplete_submission')
    result=aggregate(task_id,values,artifact_valid=not invalid)
    report['legacy_scoring']=old
    report['category_scoring']=result
    report['measurement_metric_version']=report.get('metric_version',report.get('score_version',report.get('evaluator_version')))
    report['metric_version']=VERSION
    if 'score_version' in report: report['score_version']=VERSION
    if 'metric_parameters' in report:
        report['metric_parameters']={'version':VERSION,'policy_sha256':result['policy_sha256'],
            'measurement_parameters':'legacy_scoring.metric_parameters; old summary weights are diagnostic only'}
    report['primary_score_version']=VERSION
    report['primary_score_weights']={k:v['weight'] for k,v in result['leaves'].items()}
    score=0. if invalid else result['score']
    report['candidate_primary_score']=score
    withheld=old.get('primary_score') is None and 'primary_score' in old and not invalid
    report['primary_score']=None if withheld else score
    report['primary_score_status']='invalid_submission' if invalid else ('unavailable' if not result['complete'] else ('withheld_pending_qualification' if withheld else 'available'))
    report['primary_score_components']={k:v['quality'] for k,v in result['leaves'].items()}
    if task_id=='D1.1': report['summary']=score
    if task_id=='D1.3': report['engineering_composite']=dict(version=VERSION,score=score,**{'categories':result['categories']})
    report.update(official_run=False,benchmark_eligible=False,scientific_admission=False)
    return report


def apply_d2(report, case):
    task=report['task_id']
    if from_case(case,task) is None: return report
    if report.get('metric_version')==VERSION: return report
    c=report['components']
    get=lambda key: c.get(key,{}).get('score') if c.get(key,{}).get('available') else None
    values=dict(state=get('motion'),temporal=get('temporal'))
    if task in ('D2.1','D2.2'):
        a=c['appearance']
        values.update(surface=get('geometry'),rgb=a.get('rgb_quality'),silhouette=a.get('silhouette_quality'))
    elif task in ('D2.3','D2.4'):
        values.update(projected_shape=get('projected_shape'),appearance=get('appearance'))
    else:
        a=c['appearance']
        values.update(dynamic_lidar=get('geometry'),static_lidar=get('context'),
                      dynamic_appearance=a.get('dynamic_score') if a.get('available') else None,
                      static_appearance=a.get('static_score') if a.get('available') else None)
    if task!='D2.1': values['interaction']=get('interaction')
    result=aggregate(task,values)
    report['legacy_scoring']=dict(metric_version=report.get('metric_version'),score=report['overall_score'],weights=report['weights'])
    report['measurement_metric_version']=report.get('metric_version')
    report.update(category_scoring=result,metric_version=VERSION,overall_score=result['score'],
                  weights={k:v['weight'] for k,v in result['leaves'].items()},
                  missing_components=result['missing_leaves'],qualified=False,qualification='unqualified',
                  score_status='engineering' if result['complete'] else 'unavailable',official_run_qualified=False)
    return report


def category_d3(function):
    """Opt in through a trusted, validated scene contract, never capture fields."""
    signature=inspect.signature(function)
    @wraps(function)
    def wrapped(*args,**kwargs):
        bound=signature.bind(*args,**kwargs)
        spec=bound.arguments.get('spec',bound.arguments.get('contract'))
        enabled=from_contract(spec) is not None
        report=function(*args,**kwargs)
        return apply_d3(report,spec) if enabled else report
    return wrapped


def apply_d3(report,spec):
    from_contract(spec)
    task=spec['task_id'];old=deepcopy(report['candidate_scoring'])
    components=old.get('components',old.get('qualities',{}))
    c={k:(v.get('quality') if isinstance(v,dict) else v) for k,v in components.items()}
    gates=dict(old.get('gates',{}));values={};complete=True
    if task=='D3.1':
        numeric=report['task_diagnostics'];visual=report['visual_assessment'];complete=numeric['complete'] and visual['complete']
        values=dict(layout=c.get('geometry_layout'),completeness=c.get('required_content'),
                    material=c.get('material_fidelity'),visual=c.get('visual_quality'))
        for key,measurement in (('support','support_embedment'),('continuity','skirt_continuity'),('clearance','corridor_clearance')):
            values[key]=mean(r['quality'] for r in numeric['rows'] if r['measurement']==measurement)
            if numeric.get('failure') and numeric['complete']: values[key]=0.
        gates.update(numerical_obligations=numeric['passed'],visual_obligations=visual['passed'])
    elif task=='D3.2':
        n=report['numerical'];complete=report['visual']['complete']
        values=dict(layout=c.get('geometry_layout'),completeness=c.get('completeness'),
            material=c.get('material_fidelity'),visual=c.get('visual_quality'),
            support=mean(r['quality'] for r in n['support']),penetration=float(not n['penetrations']),
            clearance=float(not n['clearance_obstructions']))
    elif task=='D3.3':
        values=dict(surface=c.get('geometry'),structure=c.get('structural_quality'),appearance=c.get('appearance'),
            centroid_response=old.get('response_components',{}).get('centroid'),
            covariance_response=old.get('response_components',{}).get('covariance'))
        complete=old.get('coverage_complete',False)
    elif task=='D3.4':
        values=dict(surface=c.get('geometry'),appearance=c.get('appearance'),**report['behavior_quality']['qualities'])
        complete=old.get('coverage_complete',False)
        gates['behavior_response']=report['behavior_quality']['responsive']
    else:
        values={k:c.get(k) for k in ('shape','appearance','keypoints','deformation','temporal','contact','rig')}
    # Artifact validity is distinct from quality diagnostics. Existing capture,
    # reference and receipt validation remains enforced by the stage controller.
    integrity=[gates.pop(k) for k in ('artifact_integrity','asset_integrity') if k in gates]
    gates.pop('legacy_component_floors',None)
    result=aggregate(task,values,quality_checks=gates,
        coverage_complete=bool(complete) and all(v is not None for v in integrity),
        artifact_valid=not any(v is False for v in integrity))
    report['legacy_scoring']=old
    report['category_scoring']=result
    report['candidate_scoring']={**result,'candidate_score':result['score'],
        'components':result['leaves'],'weights':{k:v['weight'] for k,v in result['leaves'].items()},
        'official_score':None,'benchmark_eligible':False}
    from .d3_construction.scoring_policy import contract_policy_digest
    report['candidate_scoring']['scoring_policy_sha256']=contract_policy_digest(spec)
    for key in ('evaluation_schedule_sha256','evaluation_schedule_revision'):
        if key in old: report['candidate_scoring'][key]=old[key]
    report['metric_version']=VERSION
    return report
