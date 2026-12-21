"""Versioned three-category C1 scoring; legacy cases opt out by omission.

Weights are fractions of the TOTAL, not within-category percentages. This module
contains definitions only, never target data. D1 must stage it only in its judge.
"""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

VERSION = 'c1-three-category-v1'
CATEGORIES = {'D1': {'G': .50, 'A': .30, 'C': .20},
              'D2': {'G': .35, 'A': .30, 'B': .35},
              'D3': {'G': .40, 'A': .30, 'Q': .30}}
CAMERAS = [('camera_position', 'C', 8), ('camera_orientation', 'C', 8), ('camera_intrinsics', 'C', 4)]
LEAVES = {
    'D1.1': [('surface','G',35),('depth','G',15),('object_appearance','A',22.5),('table_appearance','A',7.5)]+CAMERAS,
    'D1.2': [('surface','G',35),('depth','G',15),('appearance','A',30)]+CAMERAS,
    'D1.3': [('surface','G',35),('depth','G',15),('appearance','A',30)]+CAMERAS,
    'D1.4': [('surface','G',25),('body_fit','G',15),('silhouette','G',10),('appearance','A',30)]+CAMERAS,
    'D1.5': [('surface','G',35),('depth','G',15),('appearance','A',30)]+CAMERAS,
    'D2.1': [('surface','G',35),('rgb','A',22.5),('silhouette','A',7.5),('state','B',20),('temporal','B',15)],
    'D2.2': [('surface','G',35),('rgb','A',22.5),('silhouette','A',7.5),('state','B',20),('temporal','B',10),('interaction','B',5)],
    'D2.3': [('projected_shape','G',35),('appearance','A',30),('state','B',20),('temporal','B',10),('interaction','B',5)],
    'D2.4': [('projected_shape','G',35),('appearance','A',30),('state','B',20),('temporal','B',10),('interaction','B',5)],
    'D2.5': [('dynamic_lidar','G',25),('static_lidar','G',10),('dynamic_appearance','A',15),('static_appearance','A',15),('state','B',20),('temporal','B',10),('interaction','B',5)],
    'D3.1': [('layout','G',25),('completeness','G',15),('material','A',15),('visual','A',15),('support','Q',12),('continuity','Q',10),('clearance','Q',8)],
    'D3.2': [('layout','G',25),('completeness','G',15),('material','A',15),('visual','A',15),('support','Q',12),('penetration','Q',10),('clearance','Q',8)],
    'D3.3': [('surface','G',30),('structure','G',10),('appearance','A',30),('centroid_response','Q',15),('covariance_response','Q',15)],
    'D3.4': [('surface','G',40),('appearance','A',30),('deformation','Q',8),('attachment','Q',6),('continuity','Q',8),('settling','Q',4),('scenario_response','Q',4)],
    'D3.5': [('shape','G',40),('appearance','A',30),('keypoints','Q',9),('deformation','Q',9),('temporal','Q',6),('contact','Q',3),('rig','Q',3)],
}


# Paths address retained measurement reports, never quantities inferred by undoing
# an old weighted score. Exact units/bands/support remain in version-bound task
# measurement policies; the candidate manifest pins those files and references.
SOURCES = {
 'D1.1': dict(surface='components.geometry',depth='components.depth_consistency',object_appearance='components.appearance_regions.objects.score',table_appearance='components.appearance_regions.table.score'),
 'D1.2': dict(surface='primary_score_components.geometry',depth='primary_score_components.depth_consistency',appearance='primary_score_components.appearance'),
 'D1.3': dict(surface='engineering_composite.geometry',depth='engineering_composite.depth',appearance='engineering_composite.appearance'),
 'D1.4': dict(surface='primary_score_components.geometry',body_fit='primary_score_components.body_fit',silhouette='primary_score_components.silhouette',appearance='primary_score_components.appearance'),
 'D1.5': dict(surface='primary_score_components.G',depth='primary_score_components.D',appearance='primary_score_components.A'),
 'D2.1': dict(surface='components.geometry.score',rgb='components.appearance.rgb_quality',silhouette='components.appearance.silhouette_quality',state='components.motion.score',temporal='components.temporal.score'),
 'D2.2': dict(surface='components.geometry.score',rgb='components.appearance.rgb_quality',silhouette='components.appearance.silhouette_quality',state='components.motion.score',temporal='components.temporal.score',interaction='components.interaction.score'),
 'D2.3': dict(projected_shape='components.projected_shape.score',appearance='components.appearance.score',state='components.motion.score',temporal='components.temporal.score',interaction='components.interaction.score'),
 'D2.4': dict(projected_shape='components.projected_shape.score',appearance='components.appearance.score',state='components.motion.score',temporal='components.temporal.score',interaction='components.interaction.score'),
 'D2.5': dict(dynamic_lidar='components.geometry.score',static_lidar='components.context.score',dynamic_appearance='components.appearance.dynamic_score',static_appearance='components.appearance.static_score',state='components.motion.score',temporal='components.temporal.score',interaction='components.interaction.score'),
 'D3.1': dict(layout='task_diagnostics.components.geometry_layout',completeness='task_diagnostics.components.required_content',material='visual_assessment.components.material_fidelity',visual='visual_assessment.components.visual_quality',support='task_diagnostics.rows[support_embedment].quality mean',continuity='task_diagnostics.rows[skirt_continuity].quality mean',clearance='task_diagnostics.rows[corridor_clearance].quality mean'),
 'D3.2': dict(layout='numerical.qualities.geometry_layout',completeness='numerical.qualities.completeness',material='visual.qualities.material_fidelity',visual='visual.qualities.visual_quality',support='numerical.support.quality equal object mean',penetration='numerical.penetrations empty',clearance='numerical.clearance_obstructions empty'),
 'D3.3': dict(surface='candidate_scoring.components.geometry.quality',structure='candidate_scoring.components.structural_quality.quality',appearance='candidate_scoring.components.appearance.quality',centroid_response='candidate_scoring.response_components.centroid',covariance_response='candidate_scoring.response_components.covariance'),
 'D3.4': dict(surface='candidate_scoring.components.geometry.quality',appearance='candidate_scoring.components.appearance.quality',**{k:'behavior_quality.qualities.'+k for k in ('deformation','attachment','continuity','settling','scenario_response')}),
 'D3.5': {k:'candidate_scoring.components.'+k+'.quality' for k in ('shape','appearance','keypoints','deformation','temporal','contact','rig')},
}
EVIDENCE = {
 'D1':'Private geometry/depth/images plus input cameras, one task-defined proper Sim(3); retain fixed task support and joint SSIM/LPIPS/RGB function.',
 'D2':'Fixed metric world; original public cameras, target/view/time support and frozen uncertainty/scales. D2.3/4 partial reviewed image support; D2.5 nominal one-sided LiDAR, boxes and photographs, no free-space claim.',
 'D3':'Fixed disclosed cameras. D3.1/2 public construction requirements plus two trusted visual passes; D3.3 exterior reference and controls; D3.4 sparse reference reconstruction plus public behavior; D3.5 supplied images and motion/rig checks.'}


def policy(task_id):
    if task_id not in LEAVES:
        raise ValueError('Unknown category-scoring task')
    result = dict(version=VERSION, task_id=task_id, categories=CATEGORIES[task_id[:2]],
        leaves={name: dict(category=category, weight=percent/100,quality_unit='dimensionless [0,1]',
                          source_measurement=SOURCES[task_id].get(name,'camera_diagnostics -> camera_quality'),
                          measurement_revision='inherited frozen task measurement unless amended by this policy')
                for name, category, percent in LEAVES[task_id]},
        evidence_scope=EVIDENCE[task_id[:2]],
        report_sources='Paths refer to pre-aggregation measured fields; overwritten aggregates are preserved in legacy_scoring',
        quality_range=[0,1], total_range=[0,100], missing='incomplete; never renormalize',
        measurement_policy='Retain version-bound measurement support and aggregation except explicit amendments below',
        gates='Retain original measurement gates and component floors; replace only the weighted total',
        qualification='engineering candidate; no inherited official admission')
    if task_id.startswith('D1.'):
        result['camera_measurement'] = dict(version='d1-camera-quality-v1',
            credit='2**(-(error/half_credit_scale)**2); equal input-camera mean',
            position_normalized_scale=.02, orientation_degrees_scale=5.,
            focal_relative_scale=.05, principal_image_fraction_scale=.02,
            skew_image_fraction_scale=.01, distortion_ray_displacement_scale=.02,
            intrinsics='equal mean of focal, principal point, skew and distortion ray-displacement credits',
            distortion='RMS normalized-ray displacement on fixed 5x5 grid spanning [-1,1]^2; Brown-Conrady k1,k2,p1,p2,k3',
            interpretation='sensitivity bands, not sensor uncertainty; pose conditional on the task registration')
    if task_id == 'D3.2':
        result['support_measurement'] = dict(version='d32-support-footprint-v2',
            grid=64, depth_m=.003, tolerance_m=.015, minimum_contact_fraction=.5,
            method='fixed 64x64 orthographic ray grid on actual tangential bounds; nearest outward surface hits within 3mm of extreme; equal occupied-ray mass',
            limitation='finite footprint screen; not a proof of mechanical stability')
    if task_id == 'D3.4':
        result['behavior_measurement'] = dict(version='d34-surface-behavior-v1',
            deformation_strain_scale=.30, area_change_scale=.30, collapse_scale=.02,
            attachment_scale_m=.01, acceleration_scale_m_s2=20., settling_scale_m_s=.05,
            quality='2**(-(error/scale)**2); deformation is product of strain, local area-change and collapse credits; equal frame mean',
            scenario_amplitude_cap_m=.15,
            response='Proper area-integrated rigid fit residual; min(1,max nonrigid_RMS/.02m) per scenario multiplies all five Q leaves; factors below 1e-10 are zero',
            scenario='minimum pairwise max-time nonrigid residual difference / .01m clipped at 1; multiply half-credit oversize penalty above .15m and min(continuity,settling); required all response factors reach 1 and amplitude credit >= .5',
            temporal='equal scenarios; area integrals over fixed rest surface; fixed 0.1s samples',
            boundary='256 equal-arclength neutral neck samples carried by fixed boundary-edge bindings')
    return deepcopy(result)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def validate(value, task_id):
    if value != policy(task_id):
        raise ValueError('Category policy differs from frozen '+VERSION+' for '+task_id)
    return value


def from_case(case, task_id):
    path = Path(case)/'private/category_scoring.json'
    public = Path(case)/'public/category_scoring.json'
    if not path.exists():
        if public.exists():
            raise ValueError('Public category policy lacks trusted private binding')
        return None
    value = validate(json.loads(path.read_text()), task_id)
    if task_id.startswith('D1.'):
        if public.exists():
            raise ValueError('D1 category policy must remain private')
    elif not public.is_file() or json.loads(public.read_text()) != value:
        raise ValueError('Public/private category policies differ')
    return value


def from_contract(spec):
    return validate(spec['category_scoring'], spec['task_id']) if 'category_scoring' in spec else None


def aggregate(task_id, measurements, *, quality_checks=None, coverage_complete=True, artifact_valid=True):
    p = policy(task_id)
    if set(measurements)-set(p['leaves']):
        raise ValueError('Unknown category leaf')
    if type(coverage_complete) is not bool:
        raise ValueError('Explicit coverage status required')
    if type(artifact_valid) is not bool:
        raise ValueError('Explicit artifact validity required')
    quality_checks = dict(quality_checks or {})
    if any(v is not None and type(v) is not bool for v in quality_checks.values()):
        raise ValueError('Quality check must be true/false/unresolved')
    rows = {}; missing=[]
    for name, leaf in p['leaves'].items():
        item = measurements.get(name)
        item = dict(item) if isinstance(item,dict) else dict(quality=item)
        q = item.get('quality')
        if q is not None and (type(q) not in (int,float) or not math.isfinite(q) or not 0<=q<=1):
            raise ValueError('Invalid leaf quality: '+name)
        if q is None: missing.append(name)
        rows[name] = {**item, **leaf, 'quality':q,
            'within_category_weight':leaf['weight']/p['categories'][leaf['category']],
            'contribution_points':None if q is None else 100*leaf['weight']*q}
    categories={}
    for k,w in p['categories'].items():
        leaves=[v for v in rows.values() if v['category']==k]
        if not math.isclose(sum(v['weight'] for v in leaves),w,abs_tol=1e-12):
            raise ValueError('Category weight mismatch')
        value=None if any(v['quality'] is None for v in leaves) else math.fsum(v['weight']*v['quality'] for v in leaves)/w
        categories[k]=dict(weight=w,quality=value,contribution_points=None if value is None else 100*w*value)
    complete=not missing and coverage_complete and artifact_valid
    total=math.fsum(v['contribution_points'] for v in rows.values()) if complete else None
    return dict(version=VERSION,report_schema='c1-score-only-v1',task_id=task_id,policy_sha256=digest(p),
        leaves=rows,categories=categories,complete=complete,coverage_complete=coverage_complete,
        missing_leaves=missing,artifact_valid=artifact_valid,
        evaluation_status='invalid_submission' if not artifact_valid else ('evaluated' if complete else 'incomplete'),
        diagnostics=dict(quality_checks=quality_checks),score=total)


def camera_quality(rows, task_id):
    import numpy as np
    p=policy(task_id)['camera_measurement']
    if not rows or len({r['id'] for r in rows})!=len(rows):
        raise ValueError('Complete unique camera measurements required')
    def credit(e,s):
        if not math.isfinite(float(e)) or e<0: raise ValueError('Invalid camera error')
        return float(2**(-(float(e)/s)**2))
    values={'camera_position':[],'camera_orientation':[],'camera_intrinsics':[]}; details=[]
    x,y=np.meshgrid(np.linspace(-1,1,5),np.linspace(-1,1,5));r2=x*x+y*y
    for row in rows:
        pos=credit(row['center_error_normalized'],p['position_normalized_scale'])
        rot=credit(row['rotation_degrees'],p['orientation_degrees_scale'])
        n=row['intrinsics_error_normalized'];d=np.asarray(row['distortion_error'],float)
        if d.shape!=(5,) or not np.isfinite(d).all(): raise ValueError('Camera distortion measurement')
        radial=d[0]*r2+d[1]*r2**2+d[4]*r2**3
        dx=x*radial+2*d[2]*x*y+d[3]*(r2+2*x*x)
        dy=y*radial+d[2]*(r2+2*y*y)+2*d[3]*x*y
        raw=dict(focal=row['focal_relative_error'],principal=math.hypot(n['cx'],n['cy']),
                 skew=abs(n['skew']),distortion=float(np.sqrt(np.mean(dx*dx+dy*dy))))
        intr=math.fsum([credit(raw['focal'],p['focal_relative_scale']),credit(raw['principal'],p['principal_image_fraction_scale']),
                       credit(raw['skew'],p['skew_image_fraction_scale']),credit(raw['distortion'],p['distortion_ray_displacement_scale'])])/4
        for key,q in zip(values,(pos,rot,intr)): values[key].append(q)
        details.append(dict(id=row['id'],position=pos,orientation=rot,intrinsics=intr,raw_intrinsics=raw,
                            alignment_basis=row.get('alignment_basis'),independent_of_registration=row.get('independent_of_registration')))
    return {k:dict(quality=math.fsum(v)/len(v),measurement_version=p['version'],cameras=details) for k,v in values.items()}
