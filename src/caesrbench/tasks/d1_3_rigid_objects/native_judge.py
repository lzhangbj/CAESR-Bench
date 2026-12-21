"""Trusted numeric D1.3 phases; never load executable submissions or native scenes."""
import argparse
import json
from pathlib import Path
import numpy as np
from PIL import Image
from ..d1_common.evaluation import load_reference, safe_path, camera_diagnostics
from ..d1_common.image_metrics import compare
from .numeric_geometry import read_geometry, EVALUATOR_VERSION
from .full_geometry import register, score as geometry_score
from caesrbench.domains.d13_native_scene import digest


class InvalidSubmission(ValueError):
    pass


def metadata(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError('Native metadata bounds')
    from caesrbench.domains.mesh_scene import parse_json
    return parse_json(path.read_bytes())


def align(case, inspection, output):
    meta, reference = load_reference(case)
    inspection, output = Path(inspection), Path(output)
    try:
        receipt = metadata(inspection/'receipt.json')
        from caesrbench.domains.mesh_scene import validate_camera
        sizes = {c['id']: (c['width'], c['height']) for c in meta['cameras']['inputs']}
        cameras = receipt.get('cameras')
        if (type(cameras) is not list or len(cameras) != len(sizes)
                or {c['id'] for c in cameras} != set(sizes)):
            raise ValueError('Invalid inspection camera inventory')
        for camera in cameras:
            validate_camera(camera, width=sizes[camera['id']][0], height=sizes[camera['id']][1])
        if digest(inspection/'geometry.npz') != receipt['geometry_sha256']:
            raise ValueError('Numeric inspection hash mismatch')
        geometry_cleanup = {}
        vertices, triangles = read_geometry(inspection/'geometry.npz', diagnostics=geometry_cleanup)
    except (ValueError,TypeError,KeyError,OSError) as error:
        raise InvalidSubmission('Invalid numeric inspection: '+str(error)) from error
    try:
        alignment = register(vertices, triangles, case, meta)
    except (ValueError,np.linalg.LinAlgError) as error:
        raise InvalidSubmission('Unregistrable submitted surface: '+str(error)) from error
    geometry = geometry_score(vertices, triangles, reference, meta, case, alignment)
    rotation = np.asarray(alignment['rotation'])
    queries = []
    for reference in meta['cameras']['hidden']:
        camera = {k: reference[k] for k in ('id','fx','fy','cx','cy','skew','distortion','width','height')}
        pose = np.array(reference['world_from_camera'])
        pose[:3,:3] = rotation.T @ pose[:3,:3]
        pose[:3,3] = rotation.T @ (pose[:3,3]-alignment['translation'])/alignment['scale']
        camera['world_from_camera'] = pose.tolist()
        camera['clip_start']=.001/alignment['scale']
        camera['clip_end']=100000/alignment['scale']
        from .observability import scaled_camera
        camera['depth_camera'] = scaled_camera(dict(camera), meta['support_profile']['map_max_edge'])
        queries.append(camera)
    output.mkdir(parents=True, exist_ok=True); (output/'query').mkdir(exist_ok=True)
    job = dict(mode='render', gpu_count=2, cpu_threads=16, image_sizes=sizes, cameras=queries, samples=512,
               device='CUDA', scene_sha256=receipt['scene_sha256'])
    (output/'query/job.json').write_text(json.dumps(job, allow_nan=False)+'\n')
    record = dict(evaluator_version=EVALUATOR_VERSION, alignment=alignment, geometry=geometry, scene_sha256=receipt['scene_sha256'],
                  geometry_cleanup=geometry_cleanup,
                  camera_diagnostics=camera_diagnostics(dict(cameras=cameras),meta,alignment))
    (output/'alignment.json').write_text(json.dumps(record, allow_nan=False)+'\n')


def score(case, renders, plan, output, *, lpips_weights=None):
    from ..d1_common.perceptual import compare as perceptual, DEFAULT_WEIGHTS
    from ..d1_common.metrics import measure_appearance
    from .depth import read_depth, score_depth
    lpips_weights = lpips_weights or DEFAULT_WEIGHTS
    from .readiness import status
    meta = json.loads((Path(case)/'private/reference.json').read_text())
    case, renders, plan, output = map(Path, (case, renders, plan, output))
    record = metadata(plan/'alignment.json'); receipt = metadata(renders/'receipt.json')
    if receipt.get('scene_sha256') != record['scene_sha256']:
        raise ValueError('Different scenes used for geometry and appearance')
    cameras = meta['cameras']['hidden']; rows = receipt.get('views', [])
    if len(rows) != len(cameras) or {r['id'] for r in rows} != {c['id'] for c in cameras}:
        raise ValueError('Missing/duplicate rendered views')
    rows = {r['id']:r for r in rows}; views=[]; best={}
    region_error={o['object_id']:0. for o in meta['objects']}
    region_pixels={o['object_id']:0 for o in meta['objects']}
    for camera in cameras:
        name=camera['id']; path=renders/(name+'.png')
        if path.is_symlink() or path.stat().st_size>camera['width']*camera['height']*4+65536 or digest(path)!=rows[name]['rgb_sha256']:
            raise ValueError('Render changed or exceeds bounds')
        with Image.open(path) as im:
            if im.format!='PNG' or im.mode!='RGB' or im.size!=(camera['width'],camera['height']):
                raise ValueError('Invalid rendered image dimensions/format')
            prediction=np.asarray(im,dtype=float)/255
        with Image.open(safe_path(case,camera['image'])) as im: reference=np.asarray(im.convert('RGB'),dtype=float)/255
        with Image.open(safe_path(case,camera.get('source_mask',camera['mask']))) as im: valid=np.asarray(im)==255
        with Image.open(safe_path(case,camera['mask'])) as im: supported=np.asarray(im)==255
        measured=measure_appearance(reference,prediction,valid,weights_path=lpips_weights)
        view=dict(id=name,metrics=measured,lpips=measured['lpips'],
                  supported_surface_diagnostic=compare(reference,prediction,supported))
        views.append(view)
        with np.load(safe_path(case,camera['geometry_auxiliary']),allow_pickle=False) as a:
            rh,rw=a['depth'].shape
            depth_path=renders/(name+'.depth.npz')
            if digest(depth_path)!=rows[name].get('depth_sha256') or (rows[name].get('depth_width'),rows[name].get('depth_height'))!=(rw,rh):
                raise ValueError('Depth receipt mismatch')
            view['depth']=score_depth(a['depth'],a['valid'],supported,read_depth(depth_path,rw,rh),scale=record['alignment']['scale'])
            labels=np.asarray(Image.fromarray(a['labels']).resize((camera['width'],camera['height']),Image.Resampling.NEAREST))
        error=np.abs(reference-prediction).mean(2)
        known=valid&(labels>=0)
        pixel_count=np.bincount(labels[known])
        error_sum=np.bincount(labels[known],weights=error[known])
        for oid in region_error:
            if oid<len(pixel_count):
                region_pixels[oid]+=int(pixel_count[oid]);region_error[oid]+=float(error_sum[oid])
        # Predetermined best visible view per region. Selection depends on the
        # reference only; submitted colors or silhouettes cannot alter support.
        for obj in meta['objects']:
            oid=obj['object_id']; mask=valid&(labels==oid); count=int(mask.sum())
            if count<64 or count<=best.get(oid,{}).get('pixels',0):continue
            y,x=np.where(mask); middle=int(np.argmin((y-np.median(y))**2+(x-np.median(x))**2));cy,cx=int(y[middle]),int(x[middle])
            x0=max(0,min(cx-256,camera['width']-512));y0=max(0,min(cy-256,camera['height']-512))
            crop=(slice(y0,y0+512),slice(x0,x0+512)); cropmask=mask[crop]
            best[oid]=dict(pixels=count,id=name,mask_pixels=int(cropmask.sum()),
                reference=reference[crop].copy(),prediction=prediction[crop].copy(),mask=cropmask.copy(),box=[x0,y0,512,512])
    from .full_scene import appearance_inventory
    appearance_ids, appearance_weights = appearance_inventory(meta)
    regions=[]
    for obj in meta['objects']:
        oid=obj['object_id']; region=dict(object_id=oid,label=obj['label'],stratum=obj['stratum'],weight=appearance_weights.get(str(oid),0.),
            all_view_reference_pixels=region_pixels[oid],all_view_rgb_mae=region_error[oid]/region_pixels[oid] if region_pixels[oid] else None)
        if oid not in appearance_ids:
            region.update(status='excluded_by_fixed_reference_scope');regions.append(region);continue
        if oid not in best:
            region.update(status='insufficient_reference_pixels');regions.append(region);continue
        crop=best[oid]; region.update(status='available',view=crop['id'],crop=crop['box'],pixels=crop['mask_pixels'],
            metrics=compare(crop['reference'],crop['prediction'],crop['mask']))
        if lpips_weights:region['lpips']=perceptual(crop['reference'],crop['prediction'],crop['mask'],lpips_weights)
        regions.append(region)
    available=[r for r in regions if r['status']=='available']
    mass=sum(r['weight'] for r in available)
    region_summary=dict(available_reference_mass=mass,available_regions=len(available),total_regions=len(regions),
        balanced_rgb_mae=sum(r['weight']*r['all_view_rgb_mae'] for r in available)/mass if mass else None,
        balanced_lpips=sum(r['weight']*r['lpips']['value'] for r in available)/mass if mass and lpips_weights else None,
        interpretation='conditional on explicitly available reference regions; missing regions do not receive perfect scores')
    qualification=status(case)
    appearance=dict(views=views,regions=regions,region_summary=region_summary,
        missing_regions=[r['object_id'] for r in regions if r['object_id'] in appearance_ids and r['status']!='available'],
        reference_excluded_regions=[r['object_id'] for r in regions if r['object_id'] not in appearance_ids],
        policy='fixed exposure/color pipeline; full source-valid photos, separate input-supported diagnostic, and reference-selected 512px region crops; no prediction-dependent masks',
        rgb_mae=float(np.mean([v['metrics']['rgb_mae'] for v in views])),
        ssim=float(np.mean([v['metrics']['ssim'] for v in views if v['metrics']['ssim'] is not None])))
    report=dict(task_id='D1.3',evaluator_version=EVALUATOR_VERSION,status='evaluated_engineering',official_run=False,scientific_admission=False,
        primary_score=None,primary_score_status='withheld_pending_qualification',geometry=record['geometry'],
        appearance=appearance,alignment=record['alignment'],camera_diagnostics=record['camera_diagnostics'],qualification=qualification)
    if 'geometry_cleanup' in record:
        report['geometry_cleanup'] = record['geometry_cleanup']
    from .scoring import summarize
    report['engineering_composite']=summarize(report,meta)
    report['reference_interpretation']=dict(mode=meta.get('admission_mode','released_reference_agreement'),
        geometry='distance to the released measured mesh',appearance='agreement with held-out source-valid photographs',
        uniform_physical_accuracy_qualified=meta.get('uniform_physical_accuracy_qualified',False))
    output.mkdir(parents=True,exist_ok=True)
    from caesrbench.tasks.c1_scoring_adapters import apply_d1
    apply_d1(report, case, 'D1.3')
    (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=('align','score'))
    for arg in ('case','input','output'):p.add_argument('--'+arg,required=True)
    p.add_argument('--plan');p.add_argument('--lpips-weights');a=p.parse_args()
    try:
        if a.mode=='align':align(a.case,a.input,a.output)
        else:score(a.case,a.input,a.plan,a.output,lpips_weights=a.lpips_weights)
    except InvalidSubmission as error:
        output=Path(a.output);output.mkdir(parents=True,exist_ok=True)
        (output/'report.json').write_text(json.dumps(dict(task_id='D1.3',status='invalid_submission',
            primary_score=0.,error=str(error),official_run=False))+'\n')
        raise SystemExit(3)


if __name__=='__main__':main()
