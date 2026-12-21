"""Current native dress-v2 geometry/RGB scoring and public validity vetoes."""
import math
from pathlib import Path
import numpy as np
from PIL import Image
from caesrbench.tasks.d1_common.metrics import geometry_bands, measure_appearance, aggregate_appearance
from caesrbench.tasks.d1_common.perceptual import load_weights, WEIGHTS_SHA256
from caesrbench.tasks.d3_common.bvh import Surface
from .evaluation import load_capture, sample_surface
from .evaluation_schedule import digest, schedule_coverage
from .sketch_geometry import mesh_mask
from .dress_reconstruction_policy import policy, VERSION


def soft_surface(actual, reference, *, samples=2048, scale_m=1.2):
    bands=geometry_bands(scale_m)
    if samples<32: raise ValueError('Insufficient surface samples')
    a=Surface(actual,check_solid=False);b=Surface(reference,check_solid=False)
    forward=b.distances(sample_surface(actual,samples,4811))
    reverse=a.distances(sample_surface(reference,samples,4812))
    if not np.isfinite(np.r_[forward,reverse]).all(): raise ValueError('Nonfinite surface distances')
    precision=np.exp(-forward[:,None]/bands).mean(0)
    recall=np.exp(-reverse[:,None]/bands).mean(0)
    f=np.divide(2*precision*recall,precision+recall,out=np.zeros_like(precision),where=(precision+recall)>0)
    return dict(quality=float(f.mean()), bands_m=bands.tolist(), soft_precision=precision.tolist(),
        soft_recall=recall.tolist(), soft_f=f.tolist(), symmetric_mean_distance_m=float(np.r_[forward,reverse].mean()),
        p95_distance_m=float(np.quantile(np.r_[forward,reverse],.95)), samples_per_direction=samples)


def temporal_quality(values):
    a=np.asarray(values,dtype=float)
    if a.ndim!=1 or not len(a) or not np.isfinite(a).all() or np.any((a<0)|(a>1+1e-12)):
        raise ValueError('Invalid complete temporal qualities')
    k=max(1,math.ceil(.2*len(a)));tail=float(np.sort(a)[:k].mean())
    return dict(quality=.5*float(a.mean())+.5*tail,mean=float(a.mean()),worst_20_percent_mean=tail,
                minimum=float(a.min()),frames=len(a),tail_frames=k)


def summarize(geometry, appearance, validity_report, p):
    if p!=policy(): raise ValueError('Frozen reconstruction policy required')
    expected_g={(s,t) for s in range(3) for t in p['geometry_times']}
    expected_a={(s,t,c) for s in range(3) for t in p['appearance']['times'] for c in p['appearance']['cameras']}
    if len(geometry)!=len(expected_g) or {(r['scenario'],r['time']) for r in geometry}!=expected_g:
        raise ValueError('Incomplete or duplicate geometry measurements')
    if len(appearance)!=len(expected_a) or {(r['scenario'],r['time'],r['camera']) for r in appearance}!=expected_a:
        raise ValueError('Incomplete or duplicate appearance measurements')
    validity=validity_report['candidate_scoring']
    if validity.get('coverage_complete') is not True or validity.get('version')!='d3-dress-scenarios-v1':
        raise ValueError('Complete dress validity report required')
    if set(validity['gates'])!=set(p['required_legacy_gates']): raise ValueError('Validity gate inventory')
    if any(type(value) is not bool for value in validity['gates'].values()): raise ValueError('Unresolved validity gate')
    rows=[]
    for s in range(3):
        g=temporal_quality([r['quality'] for r in geometry if r['scenario']==s])
        af=[]
        for t in p['appearance']['times']:
            views=[r for r in appearance if r['scenario']==s and r['time']==t]
            af.append(aggregate_appearance([r['measurement'] for r in views])['score'])
        a=temporal_quality(af);rows.append(dict(scenario=s,geometry=g,appearance=a))
    qualities={k:float(np.mean([r[k]['quality'] for r in rows])) for k in p['weights']}
    score=100*sum(p['weights'][k]*v for k,v in qualities.items())
    gates={**validity['gates'],
        'reference_geometry':all(r['geometry']['quality']>=p['minimum_scenario_component'] and r['geometry']['minimum']>=p['minimum_frame_quality'] for r in rows),
        'reference_appearance':all(r['appearance']['quality']>=p['minimum_scenario_component'] and r['appearance']['minimum']>=p['minimum_frame_quality'] for r in rows)
            and all(r['quality']>=p['minimum_frame_quality'] for r in appearance)}
    version=VERSION
    return dict(version=version, scenarios=rows, candidate_scoring=dict(version=version,
        candidate_score=score,candidate_success=bool(score>=p['minimum_total_score'] and all(gates.values())),
        components={k:dict(weight=p['weights'][k],quality=v) for k,v in qualities.items()},
        gates=gates,failed_gates=[k for k,v in gates.items() if not v],coverage_complete=True,
        official_score=None,benchmark_eligible=False))


def validate_base(record, states, spec):
    expected=[dict(id=f's{s}_t{i:02d}',time=i/10,controls={'scenario':s}) for s in range(3) for i in range(51)]
    if record['contract_sha256']!=digest(spec) or [r['query'] for r in record['queries']]!=expected:
        raise ValueError('Original capture contract/query coverage')
    if record['blender']!='4.5.3 LTS' or record['render_policy']!=spec['render']:
        raise ValueError('Capture runtime/render policy')
    if any(set(v)!={'dress'} for v in states.values()): raise ValueError('Component coverage')


def measure(a,r,actual_render_dir,reference_render_dir,spec,*,weights_path,progress=None,measurement_policy=None):
    """Measure the current geometry and appearance policy."""
    p=policy() if measurement_policy is None else measurement_policy
    geometry=[];appearance=[];cameras={c['id']:c for c in spec['cameras']}
    for s in range(3):
        for t in p['geometry_times']:
            name=f's{s}_t{round(t*10):02d}'
            q=soft_surface(a[name]['dress'],r[name]['dress'],samples=p['geometry']['samples_per_direction'],scale_m=p['geometry']['scale_m'])
            geometry.append(dict(query=name,scenario=s,time=t,**q))
        if progress: progress('geometry_scenario',scenario=s)
        for t in p['appearance']['times']:
            name=f's{s}_t{round(t*10):02d}'
            for camera in p['appearance']['cameras']:
                mask=mesh_mask(r[name]['dress'],cameras[camera])
                with Image.open(Path(actual_render_dir)/name/(camera+'.png')) as im: pred=np.asarray(im.convert('RGB'),dtype=float)/255
                with Image.open(Path(reference_render_dir)/name/(camera+'.png')) as im: ref=np.asarray(im.convert('RGB'),dtype=float)/255
                measured=measure_appearance(ref,pred,mask,weights_path=weights_path)
                appearance.append(dict(query=name,scenario=s,time=t,camera=camera,quality=measured['score'],reference_pixels=int(mask.sum()),measurement=measured))
        if progress: progress('appearance_scenario',scenario=s)
    return geometry,appearance


def validate_native_capture(folder,spec):
    from .dress_reconstruction_policy import evaluation_schedule
    limits=spec['limits']
    record,states=load_capture(folder,max_bytes=limits['package_bytes'],max_vertices=limits['vertices'],
        max_triangles=limits['triangles'],max_queries=limits['samples'],max_regions=1,
        max_coordinate=limits['coordinate'],max_image_pixels=512**2)
    validate_base(record,states,spec)
    coverage=schedule_coverage(record,evaluation_schedule(spec),spec)
    if not coverage['complete']:raise ValueError('Native dress-v2 capture coverage: '+str(coverage['reasons']))
    for row in record['queries']:
        for render in row['renders']:
            with Image.open(Path(folder)/row['query']['id']/render['file']) as im:
                if im.mode not in ('RGB','RGBA') or list(im.size)!=spec['render']['resolution']:
                    raise ValueError('Native dress-v2 render resolution/mode')
                im.verify()
    return record,states


def validate_native_reference(folder,spec,task_policy,samples=1024):
    """Trusted dependencies fail before any submitted-artifact error handling."""
    from .dress import PROFILE
    from .dress_metrics import validate_policy
    if spec.get('profile')!=PROFILE:raise ValueError('Current native dress-v2 contract required')
    validate_policy(spec,task_policy,samples)
    load_weights(str((Path(folder)/'dependencies/alex_v01.npz').resolve()))
    record,states=validate_native_capture(folder,spec)
    cameras={c['id']:c for c in spec['cameras']}
    for name,regions in states.items():
        Surface(regions['dress'],check_solid=False)
    for row in record['queries']:
        for render in row['renders']:
            if not mesh_mask(states[row['query']['id']]['dress'],cameras[render['camera']]).any():
                raise ValueError('Empty dress reference foreground')
    return record,states


from caesrbench.tasks.c1_scoring_adapters import category_d3


@category_d3
def evaluate_native(actual_dir,reference_dir,spec,task_policy,*,samples=1024):
    """Current route: one native capture; private geometry/RGB plus public vetoes."""
    from .dress_reconstruction_policy import policy as native_policy
    from .dress_metrics import evaluate as evaluate_validity
    _,reference=validate_native_reference(reference_dir,spec,task_policy,samples)
    _,actual=validate_native_capture(actual_dir,spec)
    validity=evaluate_validity(actual_dir,None,spec,task_policy,samples=samples)
    # Invalid topology terminates the validity evaluator before other checks.
    # Keep all required vetoes false rather than treating them as waived.
    if validity.get('topology_error'):
        validity['candidate_scoring']['gates']={k:False for k in native_policy()['required_legacy_gates']}
    p=native_policy()
    geometry,appearance=measure(actual,reference,actual_dir,reference_dir,spec,
        weights_path=Path(reference_dir)/'dependencies/alex_v01.npz',measurement_policy=p)
    behavior={}
    if spec.get('category_scoring'):
        from .category_quality import dress_behavior
        behavior['behavior_quality']=dress_behavior(actual,spec,topology_valid=not validity.get('topology_error'))
    return dict(**summarize(geometry,appearance,validity,p),**behavior,task_id='D3.4',
        policy=p,geometry=geometry,appearance=appearance,validity=validity,
        limitations=p['limitations'])
