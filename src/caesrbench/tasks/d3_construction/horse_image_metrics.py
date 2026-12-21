"""Image-input reconstruction plus v3 gallop evaluation; topology may differ."""
from pathlib import Path
import numpy as np
from .horse_images import policy,motion_spec,surface_bindings
from .horse_contract import queries
from .horse_metrics import measure,_combined
from .evaluation import load_capture,appearance_metrics
from .contract import read_json
from .scoring import credit


def validate_capture(record,states,spec):
    from .evaluation_schedule import digest
    if record['contract_sha256']!=digest(spec) or [r['query'] for r in record['queries']]!=queries(spec):
        raise ValueError('Image horse contract/query mismatch')
    for row in record['queries']:
        expected=[c['id'] for c in spec['cameras']] if row['query']['id']=='rest' else []
        if [r['camera'] for r in row['renders']]!=expected:raise ValueError('Image horse view inventory')
    if any(set(s)!=set(spec['components']) for s in states.values()):raise ValueError('Image horse components')


def validate_reference(folder,spec):
    record,states=load_capture(folder);validate_capture(record,states,spec)
    return record,states


def reconstruction(actual,reference,spec):
    from PIL import Image
    p=policy();rows=[]
    foreground=dict(version='d3-fixed-background-reference-mask-v1',background_rgb8=p['background_rgb8'],
                    channel_difference_threshold8=p['background_threshold8'])
    for camera in spec['image_horse']['views']:
        a=Path(actual)/'rest'/(camera+'.png');b=Path(reference)/'rest'/(camera+'.png')
        with Image.open(a) as im: av=np.array(im.convert('RGB'),dtype=float)
        with Image.open(b) as im: bv=np.array(im.convert('RGB'),dtype=float)
        if av.shape!=bv.shape:raise ValueError('Reconstruction resolution mismatch')
        am=np.max(np.abs(av-p['background_rgb8']),axis=2)>p['background_threshold8']
        bm=np.max(np.abs(bv-p['background_rgb8']),axis=2)>p['background_threshold8']
        if not bm.any():raise ValueError('Empty reference silhouette')
        iou=float((am&bm).sum()/(am|bm).sum())
        app=appearance_metrics(a,b,foreground_policy=foreground)
        quality=.5*credit(app['rgb_rmse'],.03,.15)+.5*credit(1-app['ssim'],.05,.30)
        from scipy.ndimage import binary_dilation
        with Image.open(Path(actual)/'rest'/(camera+'_parts.png')) as im: ap=np.array(im.convert('RGB'),dtype=float)
        with Image.open(Path(reference)/'rest'/(camera+'_parts.png')) as im: bp=np.array(im.convert('RGB'),dtype=float)
        if ap.shape!=av.shape or bp.shape!=bv.shape:raise ValueError('Semantic image resolution mismatch')
        def parts(x):
            visible=(x.max(2)>128)&((x.max(2)-x.min(2))>32)
            return [(x.argmax(2)==i)&visible for i in range(3)]
        regions={}
        for name,amask,bmask in zip(('body','hair','eyes'),parts(ap),parts(bp)):
            if not bmask.any():
                regions[name]=1. if not amask.any() else 0.
                continue
            if not amask.any():regions[name]=0.;continue
            # Soft boundary tolerance, symmetric support; added regions remain errors.
            precision=float((amask&binary_dilation(bmask,iterations=p['mask_tolerance_pixels'])).sum()/amask.sum())
            recall=float((bmask&binary_dilation(amask,iterations=p['mask_tolerance_pixels'])).sum()/bmask.sum())
            f1=2*precision*recall/(precision+recall) if precision+recall else 0.
            regions[name]=f1/(2-f1) if f1 else 0.
        shape=.7*regions['body']+.2*regions['hair']+.1*regions['eyes']
        rows.append(dict(camera=camera,iou=shape,rgb_silhouette_iou=iou,region_iou=regions,appearance_quality=quality,rgb_rmse=app['rgb_rmse'],ssim=app['ssim']))
    return dict(shape=float(np.mean([r['iou'] for r in rows])),appearance=float(np.mean([r['appearance_quality'] for r in rows])),rows=rows)


def deformation_states(states):
    """Hold neutral triangulation fixed for a native-audited Armature-only mesh.

    Blender may flip a quad's diagonal after deformation. The native audit
    guarantees fixed mesh data and vertex correspondence; a changed tessellation
    alone must not be mistaken for changed topology. Collision checks retain
    the actual posed triangles. No captured arrays are modified.
    """
    rest=states['rest'];result={}
    for query,regions in states.items():
        result[query]={}
        for name,mesh in regions.items():
            neutral=rest[name]
            if (mesh['vertices'].shape!=neutral['vertices'].shape
                or mesh['triangles'].shape!=neutral['triangles'].shape):
                raise ValueError('Image horse geometry inventory changed during deformation')
            result[query][name]={**mesh,'triangles':neutral['triangles']}
    return result


def collision_measurements(states,spec):
    from .structural_metrics import self_crossings
    p=policy(spec);c=spec['image_horse']['motion']['collision'];rows=[];checks=[]
    revised=p.get('collision');threshold=revised['maximum_length_fraction'] if revised else c['max_crossed_area_fraction']
    components=revised['components'] if revised else c['components']
    for q in queries(spec)[1:]:
        mesh=_combined({k:states[q['id']][k] for k in components})
        if revised:
            from .horse_crossings import measure as crossing_curves
            row=crossing_curves(mesh,spec['image_horse']['motion']['character_length_m'],
                max_faces=revised['max_faces'],max_pairs=revised['max_pairs'])
            value=row['length_fraction']
        else:
            row=self_crossings(mesh);value=row.get('crossed_surface_area_fraction')
        rows.append(dict(query=q['id'],**row))
        checks.append(None if not row['status'].startswith('measured') or value is None else value<=threshold)
    diagnostic=dict(components=components,threshold=threshold,rows=rows)
    if revised:diagnostic['metric']=revised['version']
    return (None if any(x is None for x in checks) else all(checks)),diagnostic


from caesrbench.tasks.c1_scoring_adapters import category_d3


@category_d3
def evaluate(actual_dir,reference_dir,spec):
    validate_reference(reference_dir,spec)
    record,states=load_capture(actual_dir);validate_capture(record,states,spec)
    audit=read_json(Path(actual_dir)/'rig.json').get('horse',{})
    if audit.get('version')!='d3-image-horse-rig-audit-v1' or audit.get('passed') is not True:
        raise ValueError('Missing trusted image horse skeletal audit')
    from .horse_images import AREA_POLICY
    if policy(spec)['version']==AREA_POLICY and audit.get('ablation_measurement')!='d3-rest-area-measurement-v1':
        raise ValueError('New area policy requires a fresh area-weighted ablation capture')
    bindings,binding_checks=surface_bindings(states['rest'],spec)
    motion=motion_spec(spec,bindings,states['rest']);schedule=queries(spec)
    ablations={q['id']:read_json(Path(actual_dir)/q['id']/'skinning.json') for q in schedule[1:]}
    crossing,crossing_diagnostics=collision_measurements(states,spec)
    details={};quality,gates=measure(deformation_states(states),motion,ablation=ablations,crossing_gate=crossing,diagnostics=details)
    del gates['asset_integrity'];gates['surface_landmarks']=binding_checks['passed']
    recon=reconstruction(actual_dir,reference_dir,spec);p=policy(spec)
    gates['reconstruction']=(recon['shape']>=p['minimum_shape_iou'] and min(r['iou'] for r in recon['rows'])>=p['minimum_view_iou'] and recon['appearance']>=p['minimum_component_quality'])
    complete=all(v is not None for v in quality.values()) and all(v is not None for v in gates.values())
    from .horse_contract import policy as old_policy
    motion_score=100*sum(old_policy(motion)['weights'][k]*v for k,v in quality.items()) if complete else None
    quality.update(shape=recon['shape'],appearance=recon['appearance'])
    score=100*sum(p['weights'][k]*v for k,v in quality.items()) if complete else None
    result=dict(version=p['version'],status='complete_candidate_measurement' if complete else 'incomplete',
        candidate_score=score,candidate_success=bool(complete and all(gates.values()) and score>=p['minimum_total_score'] and min(quality.values())>=p['minimum_component_quality']),
        components={k:dict(weight=p['weights'][k],quality=v) for k,v in quality.items()},gates=gates,
        motion_score=motion_score,official_score=None,benchmark_eligible=False)
    return dict(task_id='D3.5',candidate_scoring=result,reconstruction=recon,surface_landmarks=binding_checks,
        landmark_bindings=bindings,metric_diagnostics=details,crossing_diagnostics=crossing_diagnostics,
        official_score=None,benchmark_eligible=False,limitations=['Eight supplied views constrain visible appearance; no hidden surface matching.',
        'Surface anchors are derived from each submission, so the motion score is formula-compatible but not an identical landmark-binding experiment.',
        'Finite sampling; collision and anatomical validity remain bounded engineering checks.'])
