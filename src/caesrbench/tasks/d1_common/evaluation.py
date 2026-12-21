"""Private engineering scorer. Never staged in agent-facing interfaces.

Real-source admission and score calibration are distinct from working software.
The D1.2 and D1.4 full judges add primary scores independently of admission;
other static tasks retain diagnostics pending task-specific score policies.
"""
import json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from caesrbench.domains.mesh_scene import parse_capture, validate_capture
from caesrbench.runtime.d1_profiles import profile_id
from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import fit_geometry, apply
from .geometry import arrays, sample, Surface


def safe_path(root,name):
    root=Path(root);relative=Path(name)
    if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] not in ('public','private'):
        raise ValueError('Unsafe case path')
    # Stage roots may be trusted aliases; descendants cannot escape that root.
    boundary=(root/relative.parts[0]).resolve();path=root/relative
    if not path.resolve().is_relative_to(boundary) or path.is_symlink():raise ValueError('Unsafe case path')
    return path


def load_reference(root):
    root=Path(root);meta=json.loads((root/'private/reference.json').read_text())
    profile_id(meta['task_id'])
    if meta['task_id']=='D1.5':
        from caesrbench.tasks.d1_5_street.contract import validate_snapshot
        validate_snapshot(meta)
    bands=np.asarray(meta['distance_bands'],float)
    if bands.ndim!=1 or not len(bands) or not np.isfinite(bands).all() or (bands<=0).any():raise ValueError('Invalid distance bands')
    with np.load(root/'private/reference.npz',allow_pickle=False) as archive:
        data={key:archive[key] for key in archive.files}
    points=np.asarray(data['points'],float)
    if points.ndim!=2 or points.shape[1]!=3 or len(points)<3 or not np.isfinite(points).all():raise ValueError('Invalid reference points')
    if 'labels' in data and data['labels'].shape!=(len(points),):raise ValueError('Invalid reference labels')
    return meta,data


def camera_diagnostics(capture,meta,alignment):
    from .camera_metrics import measure_cameras
    return measure_cameras(capture['cameras'], meta.get('cameras', {}).get('inputs', []),
                           alignment, meta['normalization_scale'])


def evaluate(capture,case_root,*,sample_count=2000,model_dir=None,accepted_body_sha256=None,require_body_binding=False):
    """Evaluate a independently validated data-only capture, not executable files."""
    if type(sample_count) is not int or not 32<=sample_count<=200000:raise ValueError('Invalid sample count')
    root=Path(case_root);meta,ref=load_reference(root)
    if meta['task_id']=='D1.3':
        raise ValueError('Full-scene D1.3 requires the isolated native judge; legacy JSON scoring is not this protocol')
    if meta['task_id']=='D1.2' and meta.get('precision_policy')=='input-ray-region-v1':
        from caesrbench.tasks.d1_2_complex_object.geometry_evaluation import evaluate_geometry
        return evaluate_geometry(capture, case_root, sample_count=sample_count)
    observations=json.loads((root/'public/observations.json').read_text())
    profile=json.loads((root/'public/task_profile.json').read_text())
    if profile['task_id']!=meta['task_id']:raise ValueError('Task/reference mismatch')
    ids=[r['id'] for r in observations]
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate observation IDs')
    validate_capture(capture,ids,shared_intrinsics=profile['shared_intrinsics'],image_sizes=profile['image_sizes'])
    vertices,faces=arrays(capture);surface=Surface(vertices,faces)
    fit_source=sample(vertices,faces,min(sample_count,2048),seed=1701)
    points=ref['points'];labels=ref.get('labels',np.zeros(len(points),int));unique=np.unique(labels)
    chosen=[];weights=[]
    for label in unique:
        indices=np.flatnonzero(labels==label);indices=indices[np.linspace(0,len(indices)-1,min(len(indices),max(3,1024//len(unique))),dtype=int)]
        chosen.extend(indices);weights.extend([1/len(unique)/len(indices)]*len(indices))
    scale=float(meta.get('normalization_scale',np.linalg.norm(np.ptp(points,axis=0))))
    alignment=fit_geometry(fit_source,points[chosen],np.array(weights),scale,project_source=surface.query)
    # Bounded exact-surface least squares removes finite-sample ICP bias.
    # All residuals still use only the independent input-supported fit set.
    from scipy.optimize import least_squares
    from scipy.spatial.transform import Rotation
    fit_target=points[chosen];fit_weights=np.sqrt(np.asarray(weights))[:,None]
    initial=np.r_[Rotation.from_matrix(alignment['rotation']).as_rotvec(),alignment['translation'],np.log(alignment['scale'])]
    query_calls=0
    def residual(parameters):
        nonlocal query_calls
        query_calls+=1
        rotation=Rotation.from_rotvec(parameters[:3]).as_matrix();size=np.exp(parameters[6]);translation=parameters[3:6]
        local=(fit_target-translation)@rotation/size
        closest=surface.query(local)
        delta=size*(closest@rotation.T)+translation-fit_target
        return (delta*fit_weights/scale).ravel()
    lower=np.full(7,-np.inf);upper=np.full(7,np.inf)
    lower[6]=initial[6]-np.log(4);upper[6]=initial[6]+np.log(4)
    # Blender BVH uses float32 coordinates. SciPy's default ~1e-8 relative
    # difference can fall below its resolution, yielding a noisy/zero Jacobian.
    # Fixed absolute central steps remain meaningful even at zero parameters;
    # translation steps use reference scene units, not camera information.
    steps=np.asarray([1e-4]*3+[1e-4*scale]*3+[1e-4])
    def jacobian(parameters):
        columns=[]
        for i,step in enumerate(steps):
            delta=np.zeros(7);delta[i]=step
            columns.append((residual(parameters+delta)-residual(parameters-delta))/(2*step))
        return np.asarray(columns).T
    initial_residual=residual(initial);initial_cost=float(initial_residual@initial_residual/2)
    refined=least_squares(residual,initial,jac=jacobian,bounds=(lower,upper),max_nfev=32,ftol=1e-10,xtol=1e-10,gtol=1e-10)
    final_residual=residual(refined.x);final_cost=float(final_residual@final_residual/2)
    accepted=final_cost<=initial_cost
    if accepted:
        alignment.update(rotation=Rotation.from_rotvec(refined.x[:3]).as_matrix().tolist(),translation=refined.x[3:6].tolist(),scale=float(np.exp(refined.x[6])))
    alignment['exact_refinement_evaluations']=refined.nfev
    alignment['exact_refinement']=dict(method='absolute-central-jacobian-v1',max_nfev=32,
        nfev=refined.nfev,njev=refined.njev,query_calls=query_calls,status=int(refined.status),
        message=str(refined.message),converged=bool(refined.success),accepted=accepted,
        initial_cost=initial_cost,final_cost=final_cost,step_sizes=steps.tolist(),
        objective='one-half squared norm of equal-group weighted input-reference closest-surface residuals divided by normalization scale')
    # No table/object classification or hidden imagery enters this task weighting.
    alignment.pop('support_weight',None);alignment.pop('object_weight',None)
    alignment['reference_weighting']='equal_reference_groups';alignment['qualification']='engineering_candidate'
    transformed=apply(sample(vertices,faces,sample_count,seed=1702),alignment)
    rng=np.random.default_rng(1703)
    ids_ref=rng.choice(len(points),min(sample_count,len(points)),replace=False)
    target=points[ids_ref];target_labels=labels[ids_ref]
    local=((target-alignment['translation'])@np.asarray(alignment['rotation']))/alignment['scale']
    recall_distance=surface.distance(local)*alignment['scale']
    supported=np.ones(len(transformed),dtype=bool)
    if meta['reference_kind']=='mesh' and 'vertices' in ref and 'triangles' in ref:
        precision_distance=Surface(ref['vertices'],ref['triangles']).distance(transformed)
    else:
        precision_distance=cKDTree(points).query(transformed,workers=1)[0]
        # Absence of sparse scan points is unknown, never negative geometry truth.
        radius=float(meta.get('precision_support_radius',max(meta['distance_bands'])*2))
        supported=precision_distance<=radius
    rows=[]
    from .metrics import geometry_bands
    for band in geometry_bands(scale):
        ps=np.exp(-precision_distance[supported]/band)
        per_group={str(int(label)):float(np.mean(np.exp(-recall_distance[target_labels==label]/band))) for label in np.unique(target_labels)}
        sr=float(np.mean(list(per_group.values())));sp=float(ps.mean()) if len(ps) else 0.
        hr=float(np.mean([np.mean(recall_distance[target_labels==label]<=band) for label in np.unique(target_labels)]));hp=float(np.mean(precision_distance[supported]<=band)) if supported.any() else 0.
        rows.append(dict(band=float(band),soft_precision=sp,soft_recall=sr,soft_f=2*sp*sr/(sp+sr) if sp+sr else 0.,hard_precision=hp,hard_recall=hr,hard_f=2*hp*hr/(hp+hr) if hp+hr else 0.,group_soft_recall=per_group))
    geometry=float(np.mean([x['soft_f'] for x in rows]))
    report=dict(task_id=meta['task_id'],profile=profile_id(meta['task_id']),status='evaluated_engineering',official_run=False,scientific_admission=False,primary_score=None,geometry_diagnostic=geometry,bands=rows,alignment=alignment,camera_diagnostics=camera_diagnostics(capture,meta,alignment),precision_coverage=float(supported.mean()),recall_distance_mean=float(recall_distance.mean()),reference_kind=meta['reference_kind'],sample_count=sample_count,limitations=['Source support/uncertainty and registration calibration require task qualification.','Sparse-reference precision outside local scan support is unknown.','This engineering report is not an official benchmark result.'])

    if meta['task_id']=='D1.4':
        from caesrbench.tasks.d1_4_multi_human.evaluation import body_diagnostics
        report['body']=body_diagnostics(capture,ref,meta,alignment,model_dir,
            accepted_body_sha256=accepted_body_sha256,require_binding=require_body_binding)
        report['submission_complete']=bool(report['body']['artifact_success'])
        from caesrbench.tasks.d1_4_multi_human.scoring import summarize
        summarize(report, [c['id'] for c in meta.get('cameras',{}).get('hidden',[])])
    if meta['task_id']=='D1.2':
        from caesrbench.tasks.d1_2_complex_object.scoring import summarize
        report['geometry_score_version']='d1.2-reconstruction-v1'
        summarize(report, [c['id'] for c in meta.get('cameras',{}).get('hidden',[])])
    return report


def appearance(capture,case_root,alignment,output_dir,*,device='CPU',samples=128,texture_root=None,lpips_weights=None,person_matches=None):
    """Blender-only real hidden-image comparisons; no render replaces real truth."""
    import bpy
    from PIL import Image
    from caesrbench.domains.mesh_renderer import load_scene,render_camera
    root=Path(case_root);meta,_=load_reference(root);out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    # Body-envelope errors are a separate dimension; never discard valid union
    # geometry or let malformed optional metadata crash the appearance renderer.
    render_capture=capture
    if type(capture.get('human',{})) is not dict:
        render_capture=dict(capture,human={})
    if meta.get('reference_pipeline')=='native-blender-forest-v1':
        return dict(status='unqualified_renderer',views=[],rgb_mae=None,qualification='unqualified',unavailable_metrics=['rgb','ssim','lpips','depth','silhouette'],reason='Native reference retains materials, lighting, volumes and compositing beyond the current submission capture; appearance scores are withheld until parity is qualified.')
    from .perceptual import DEFAULT_WEIGHTS
    lpips_weights=lpips_weights or DEFAULT_WEIGHTS
    scene=load_scene(render_capture,texture_root)
    scene.cycles.samples=samples;scene.cycles.use_adaptive_sampling=False;scene.cycles.use_denoising=False;scene.cycles.seed=0
    rotation=np.asarray(alignment['rotation']);translation=np.asarray(alignment['translation']);scale=alignment['scale'];rows=[]
    for c in meta.get('cameras',{}).get('hidden',[]):
        record={k:c[k] for k in ('id','fx','fy','cx','cy','skew','distortion','world_from_camera')}
        pose=np.array(c['world_from_camera'],float);pose[:3,:3]=rotation.T@pose[:3,:3];pose[:3,3]=rotation.T@(pose[:3,3]-translation)/scale;record['world_from_camera']=pose.tolist()
        target=out/(c['id']+'.png');passes=out/(c['id']+'.npz')
        render_camera(scene,record,target,device=device,width=c['width'],height=c['height'],samples=samples,auxiliary_output=passes)
        ref=np.asarray(Image.open(safe_path(root,c['image'])).convert('RGB'),float)/255
        pred=np.asarray(Image.open(target).convert('RGB'),float)/255
        if ref.shape!=pred.shape:raise ValueError('Hidden render dimensions differ')
        mask=np.ones(ref.shape[:2],bool)
        if c.get('mask'):mask=np.asarray(Image.open(safe_path(root,c['mask'])))>0
        if mask.shape!=ref.shape[:2] or not mask.any():raise ValueError('Invalid hidden support mask')
        from .image_metrics import compare
        row=dict(id=c['id'],**compare(ref,pred,mask),supported_mask=bool(c.get('mask')),samples=samples,width=c['width'],height=c['height'])
        from .render_metrics import compare_silhouette,compare_depth
        with np.load(passes,allow_pickle=False) as z:
            predicted_mask=z['silhouette'];predicted_depth=z['depth'];instance_index=z['instance_index'] if 'instance_index' in z else None
        reference_mask=None;reference_depth=None;depth_valid=None
        qualification=c.get('auxiliary_qualification','unqualified')
        if c.get('auxiliary'):
            with np.load(safe_path(root,c['auxiliary']),allow_pickle=False) as z:
                if 'silhouette' in z:reference_mask=z['silhouette']
                if 'depth' in z:reference_depth=z['depth']
                if 'depth_valid' in z:depth_valid=z['depth_valid']
        if c.get('silhouette_mask'):
            reference_mask=np.asarray(Image.open(safe_path(root,c['silhouette_mask'])))>0
            qualification=c.get('silhouette_qualification','unqualified')
        valid=None
        if c.get('silhouette_valid'):
            valid=np.asarray(Image.open(safe_path(root,c['silhouette_valid'])))>0
        row['silhouette']=(dict(**compare_silhouette(reference_mask,predicted_mask,valid),reference_qualification=qualification,
                               prediction_policy='all_submitted_geometry_including_context')
                           if reference_mask is not None else dict(status='unavailable',reason='No independent foreground reference'))
        if meta['task_id']=='D1.4':
            masks={str(k):np.asarray(Image.open(safe_path(root,v)))>0 for k,v in c.get('person_silhouette_masks',{}).items()}
            from caesrbench.tasks.d1_4_multi_human.scoring import visual_components
            row['reconstruction']=visual_components(ref,pred,masks,valid=mask,lpips_weights=lpips_weights)
            if masks and instance_index is not None:
                from caesrbench.tasks.d1_4_multi_human.silhouette import compare_people
                row['person_silhouette']=compare_people(capture,instance_index,masks,person_matches or [],valid)
            else:row['person_silhouette']=dict(status='unavailable',reason='No source person masks or trusted instance pass')
        if reference_depth is not None and c.get('depth_kind') in ('synthetic_exact','sensor_measured'):
            row['depth']=dict(**compare_depth(reference_depth,predicted_depth,depth_valid,scale=scale),reference_kind=c['depth_kind'])
        else:row['depth']=dict(status='unavailable',reason='No trustworthy independent axial-depth reference')
        if meta['task_id']=='D1.2':
            from caesrbench.tasks.d1_2_complex_object.scoring import visual_components
            if reference_mask is not None and reference_depth is not None and qualification=='synthetic_exact' and c.get('depth_kind')=='synthetic_exact':
                scoring_valid=mask if valid is None else mask&valid
                row['reconstruction']=visual_components(ref,pred,reference_depth,predicted_depth,
                    reference_mask,scale=scale,diagonal=float(meta['normalization_scale']),lpips_weights=lpips_weights,
                    valid=scoring_valid,depth_valid=depth_valid)
            else:
                row['reconstruction']=dict(status='unavailable',reason='Exact synthetic foreground/depth references are required')
        if lpips_weights is not None:
            from .perceptual import compare as perceptual_compare
            row['lpips']=perceptual_compare(ref,pred,mask,lpips_weights)
        else:row['lpips']=dict(status='unavailable',reason='Pinned offline weights not provisioned')
        rows.append(row)
    return {'views':rows,'rgb_mae':float(np.mean([x['rgb_mae'] for x in rows])) if rows else None,
            'qualification':'engineering_diagnostic','metric_profile':'d1-static-metrics-v2',
            'unavailable_metrics':sorted({key for row in rows for key in ('silhouette','depth','lpips') if row[key].get('status')=='unavailable'})}
