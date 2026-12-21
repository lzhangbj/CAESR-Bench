"""Absolute full-trajectory point scoring, global lower tail across target bodies."""
import copy
import hashlib
import json
import math
from pathlib import Path
import numpy as np
try:
    from .pose_score import PoseScorer as LegacyScorer
    from .pose_config import (METRIC_VERSION, POINT_METRIC_VERSION, POINTS_PER_BODY,
        POINT_TAU_MM, POINT_EXPONENT, POINT_TAIL_FRACTION, POINT_SAMPLE_SEED, point_metric_id)
    from .surface_geometry import mesh_triangles, uniform_surface_samples, rms_errors
    from .state import validate_state, validate_times, rotation
except ImportError:
    from pose_score import PoseScorer as LegacyScorer
    from pose_config import (METRIC_VERSION, POINT_METRIC_VERSION, POINTS_PER_BODY,
        POINT_TAU_MM, POINT_EXPONENT, POINT_TAIL_FRACTION, POINT_SAMPLE_SEED, point_metric_id)
    from surface_geometry import mesh_triangles, uniform_surface_samples, rms_errors
    from state import validate_state, validate_times, rotation


def upgrade_evaluation(configuration, scene, public):
    """Generate a new contract in a NEW package, preserving original geometry/symmetries."""
    try:
        from .surface_geometry import write_point_samples
    except ImportError:
        from surface_geometry import write_point_samples
    c = copy.deepcopy(configuration)
    for body in scene['bodies']:
        rel='evaluation_geometry/'+body['object_id']+'_points.json'
        values=write_point_samples(Path(public)/body['visual_mesh'],body['scale'],
            Path(public)/rel,POINTS_PER_BODY,POINT_SAMPLE_SEED)
        values['point_samples']=rel
        c['objects'][body['object_id']].update(values)
    c.pop('surface_half_credit_fraction',None)
    c.update(metric_version=POINT_METRIC_VERSION,points_per_body=POINTS_PER_BODY,
        tau_mm=POINT_TAU_MM,exponent=POINT_EXPONENT,tail_fraction=POINT_TAIL_FRACTION,
        invalid_state='zero_entire_case',
        aggregation='phase_mean_point_distance_then_curve_then_global_lower_tail_equal_cases',
        point_sampling='fixed_seed_area_uniform_equal_count_per_body',
        tail_order='ascending_object_id_then_stored_point_index_stable_ties',
        status='absolute point metric; readiness tracked separately')
    if 'phase_policy' in c:
        c['phase_policy']['bodies']='equal point counts; global tail, no subsequent per-body average'
    return c


def temporal_weights(times, control):
    times=np.asarray(times,dtype=float); bounds=np.asarray(control['times_s'],dtype=float)
    if (bounds.ndim!=1 or len(bounds)<3 or not np.isfinite(bounds).all() or bounds[0]!=0 or
        np.any(np.diff(bounds)<=0) or not np.isclose(bounds[1],control['conditioning_prefix_s'],atol=1e-9,rtol=0)):
        raise ValueError('Invalid control phase boundaries')
    weights=np.zeros(len(times)); phases=[]
    masses=[.05]+[.95/(len(bounds)-2)]*(len(bounds)-2)
    for i,(lo,hi,mass) in enumerate(zip(bounds[:-1],bounds[1:],masses)):
        mask=(times>lo+1e-9)&(times<=hi+1e-9)
        if not mask.any():raise ValueError('Empty control phase')
        weights[mask]=mass/mask.sum()
        phases.append(dict(index=i,start_s=float(lo),end_s=float(hi),weight=mass,
                           scheduled_frames=int(mask.sum()),mask=mask))
    if not np.isclose(weights.sum(),1,atol=1e-12,rtol=0):raise ValueError('Incomplete phase coverage')
    return weights, phases


def lower_tail(errors_mm, fraction=.25):
    errors=np.asarray(errors_mm,dtype=float)
    if (errors.ndim!=1 or not len(errors) or not np.isfinite(errors).all() or np.any(errors<0)
        or not math.isfinite(fraction) or not 0<fraction<=1):
        raise ValueError('Invalid errors/tail fraction')
    scores=100/(1+(errors/POINT_TAU_MM)**POINT_EXPONENT)
    count=math.ceil(len(scores)*fraction)
    chosen=np.argsort(scores,kind='stable')[:count]
    return dict(score_percent=float(scores[chosen].mean()),tail_fraction=fraction,
        selected_point_count=count,selected_point_indices=chosen.tolist(),
        selected_mean_error_mm=float(errors[chosen].mean()),
        mean_point_error_mm=float(errors.mean()),point_errors_mm=errors.tolist(),
        point_scores_percent=scores.tolist())


class PointScorer:
    def __init__(self, scene, public_root, configuration):
        c=configuration
        if (c.get('metric_version') not in (POINT_METRIC_VERSION, 'c2-observable-v1:D5.1') or c.get('points_per_body')!=POINTS_PER_BODY
            or c.get('tau_mm')!=POINT_TAU_MM or c.get('exponent')!=POINT_EXPONENT
            or c.get('tail_fraction')!=POINT_TAIL_FRACTION or c.get('invalid_state')!='zero_entire_case'):
            raise ValueError('Invalid absolute point metric contract')
        # Reuse the independently validated mesh hashes and exact whole-surface
        # moments ONLY for symmetry selection, never for the new point score.
        legacy=copy.deepcopy(c)
        legacy.update(metric_version=METRIC_VERSION,surface_half_credit_fraction=.05,invalid_state='zero_entire_frame')
        geometry=LegacyScorer(scene,public_root,legacy)
        self.ids=geometry.ids; self.frames=geometry.frames; self.configuration=c
        self.points={}; root=Path(public_root).resolve()
        for body in scene['bodies']:
            name=body['object_id']; config=c['objects'][name]
            path=(root/config['point_samples']).resolve()
            if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest()!=config['point_samples_sha256']:
                raise ValueError('Invalid trajectory sample hash/path')
            data=json.loads(path.read_text())
            _,triangles=mesh_triangles(root/body['visual_mesh'],body['scale'])
            expected,ids,bary=uniform_surface_samples(triangles,POINTS_PER_BODY,POINT_SAMPLE_SEED)
            points=np.asarray(data['points_m'],dtype=float)
            if (config['point_sample_count']!=POINTS_PER_BODY or points.shape!=(POINTS_PER_BODY,3)
                or not np.isfinite(points).all() or data['schema']!='d50-uniform-trajectory-points-1'
                or data['method']!='pcg64_area_uniform_barycentric' or data['seed']!=POINT_SAMPLE_SEED
                or data['units']!='m' or data['scale']!=body['scale']
                or data['mesh_sha256']!=config['visual_mesh_sha256']
                or not np.array_equal(data['triangle_ids'],ids)
                or not np.allclose(data['barycentric'],bary,rtol=0,atol=1e-15)
                or not np.allclose(points,expected,rtol=0,atol=1e-14)):
                raise ValueError('Invalid fixed area-uniform trajectory samples')
            self.points[name]=points

    def point_distances(self,name,prediction,reference):
        frame=self.frames[name]; rp=rotation(prediction['quaternion_xyzw']); rg=rotation(reference['quaternion_xyzw'])
        pp=np.asarray(prediction['position_m']); pg=np.asarray(reference['position_m'])
        values=rms_errors(rp,pp,rg,pg,frame['symmetries'],frame['mean'],frame['second'])
        # One allowed symmetry for the WHOLE body at this timestamp, selected by
        # the existing exact surface RMS criterion. Never optimize each point.
        symmetry=frame['symmetries'][int(np.argmin(values))]
        delta=self.points[name]@(rp-rg@symmetry).T+(pp-pg)
        return np.linalg.norm(delta,axis=1)*1000

    def score_case(self,reference,prediction,times,control,scored_body_ids,tail_fraction=None,execution_failure=False):
        validate_times(times,1/960)
        selected=sorted(scored_body_ids)
        if not selected or len(set(selected))!=len(selected) or not set(selected)<=set(self.ids):
            raise ValueError('Invalid target body set')
        if not isinstance(reference,list) or len(reference)!=len(times):raise ValueError('Invalid trusted reference')
        for ref,t in zip(reference,times):validate_state(ref,self.ids,t)
        weights,phases=temporal_weights(times,control)
        invalid=0; reasons=[]
        if not isinstance(prediction,list):prediction=[]
        if len(prediction)!=len(times):reasons.append('frame_count_mismatch')
        invalid=max(0,len(prediction)-len(times))
        for i,t in enumerate(times):
            try:validate_state(prediction[i],self.ids,t)
            except (IndexError,KeyError,ValueError,TypeError,OverflowError):invalid+=1
        if invalid:reasons.append('invalid_state')
        if execution_failure:reasons.append('execution_failure')
        fraction=POINT_TAIL_FRACTION if tail_fraction is None else tail_fraction
        if not math.isfinite(fraction) or not 0<fraction<=1:raise ValueError('Invalid tail fraction')
        result=dict(metric_version=point_metric_id(fraction),score=0.,score_percent=0.,
            tau_mm=POINT_TAU_MM,exponent=POINT_EXPONENT,tail_fraction=fraction,
            points_per_body=POINTS_PER_BODY,scored_body_ids=selected,
            total_point_count=len(selected)*POINTS_PER_BODY,valid=not reasons,
            invalid_reasons=reasons,invalid_frames=invalid,scheduled_frames=len(times),
            complete_prediction=not reasons,per_body={},phases=[],
            point_errors_mm=[],point_scores_percent=[],selected_point_indices=[],selected_point_count=0)
        unified = self.configuration['metric_version'] == 'c2-observable-v1:D5.1'
        if unified and fraction != .25: raise ValueError('Unified primary tail is fixed at 25%')
        if reasons:
            if unified:
                try: from caesrbench.tasks.c2_common.metric import summarize
                except ImportError: from c2_metric import summarize
                result.update(summarize(np.zeros(len(selected)*POINTS_PER_BODY), POINT_TAU_MM, valid=False))
                result.update(metric_version='c2-observable-v1:D5.1',score=0.,score_units='fraction',raw_unit_errors=None)
            return result
        distances=np.empty((len(times),len(selected),POINTS_PER_BODY))
        for i,(ref,pred) in enumerate(zip(reference,prediction)):
            gt={b['object_id']:b for b in ref['bodies']}; pp={b['object_id']:b for b in pred['bodies']}
            for j,name in enumerate(selected):distances[i,j]=self.point_distances(name,pp[name],gt[name])
        errors=np.einsum('t,tbi->bi',weights,distances)
        result.update(lower_tail(errors.ravel(),fraction))
        result['score']=result['score_percent']/100
        result['per_body']={name:dict(mean_error_mm=float(errors[j].mean()),
            mean_point_score_percent=float((100/(1+(errors[j]/POINT_TAU_MM)**POINT_EXPONENT)).mean()),
            selected_point_count=sum(j*POINTS_PER_BODY<=i<(j+1)*POINTS_PER_BODY for i in result['selected_point_indices']))
            for j,name in enumerate(selected)}
        result['phases']=[dict(**{k:v for k,v in phase.items() if k!='mask'},
            point_errors_mm=distances[phase['mask']].mean(axis=0).ravel().tolist()) for phase in phases]
        if unified:
            try: from caesrbench.tasks.c2_common.metric import summarize
            except ImportError: from c2_metric import summarize
            legacy = result['score_percent']
            result.update(summarize(errors.ravel(), POINT_TAU_MM))
            result.update(metric_version='c2-observable-v1:D5.1',legacy_score_percent=legacy,
                          score=result['score_percent']/100,score_units='fraction',
                          temporal_operator='phase_weighted_mean_distance',raw_error_units='mm')
        return result
