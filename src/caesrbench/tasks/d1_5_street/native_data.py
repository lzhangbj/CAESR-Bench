"""Prepare RGB evidence directly from the intact, frozen Poly Haven forest."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import numpy as np
from PIL import Image
from .data import write_json,sha256,hidden_support
from .contract import VERSION, INPUT_COUNT, HIDDEN_COUNT
from .scoring import VERSION as SCORE_VERSION
from ..d1_common.metrics import VERSION as METRIC_VERSION




def cameras(width,height):
    """The adopted sixteen inputs and four held-outs, scaled to output size."""
    from copy import deepcopy
    from .camera_inventory import CAMERAS
    rows=deepcopy(CAMERAS)
    for c in rows:
        c.update(fx=width*25/36,fy=width*25/36,cx=width/2,cy=height/2)
    return rows[:INPUT_COUNT],rows[INPUT_COUNT:]


def support_points(inputs,passes,width,height):
    """Input-only renderer surface samples corroborated by separate input views."""
    points=[];normals=[];labels=[];counts=[]
    rng=np.random.default_rng(5317)
    for c,p in zip(inputs,passes):
        valid_depth=np.where(p['surface_valid'],p['depth'],0)
        supported=hidden_support(valid_depth,c,inputs,[np.where(v['surface_valid'],v['depth'],0) for v in passes])
        mask=supported&p['surface_valid']
        # Reject depth discontinuities and raster silhouettes conservatively.
        from scipy.ndimage import minimum_filter,maximum_filter
        d=p['depth'];mask&=(maximum_filter(d,3)-minimum_filter(d,3))<(.04+.002*d)
        ids=np.flatnonzero(mask)
        if len(ids)>18000:ids=rng.choice(ids,18000,replace=False)
        pts=p['position'].reshape(-1,3)[ids];ns=p['normal'].reshape(-1,3)[ids]
        length=np.linalg.norm(ns,axis=1);ns=ns/np.maximum(length[:,None],1e-12)
        points.append(pts);normals.append(ns);labels.append(p['labels'].ravel()[ids]);counts.append(np.full(len(ids),2,dtype=np.int16))
    result=dict(points=np.concatenate(points),normals=np.concatenate(normals),labels=np.concatenate(labels),visibility_count=np.concatenate(counts))
    if len(result['points'])<96:raise ValueError('Insufficient corroborated native surface samples')
    return result


def finalize(job):
    root=Path(job['output']);private=root/'private';public=root/'public'
    rendered_cameras=[c for path in sorted(private.glob('worker_*.json')) if '_receipt' not in path.name for c in json.loads(path.read_text())['cameras']]
    inputs=sorted([c for c in rendered_cameras if c['id'].startswith('i')],key=lambda c:c['id'])
    hidden=sorted([c for c in rendered_cameras if c['id'].startswith('h')],key=lambda c:c['id'])
    if len(inputs)!=INPUT_COUNT or len(hidden)!=HIDDEN_COUNT:raise ValueError('Invalid pinned native camera inventory')
    snapshot=dict(frame=1,simulation_time=0,scene_sha256=sha256(private/'snapshot_manifest.json'))
    receipts=[r for path in sorted(private.glob('worker_*_receipt.json')) for r in json.loads(path.read_text())]
    if len(receipts)!=INPUT_COUNT+HIDDEN_COUNT or {r['id'] for r in receipts}!={c['id'] for c in inputs+hidden} or any(any(r[k]!=v for k,v in snapshot.items()) for r in receipts):raise ValueError('Mixed native snapshot')
    write_json(private/'render_receipt.json',dict(views=receipts,**snapshot,width=job['width'],height=job['height'],samples=job['samples'],workers=job['workers'],native_scene=True))
    passes=[]
    for c in inputs:
        with np.load(private/'auxiliary'/(c['id']+'.npz'),allow_pickle=False) as z:passes.append({k:z[k] for k in z.files})
    arrays=support_points(inputs,passes,job['width'],job['height']);np.savez_compressed(private/'reference.npz',**arrays)
    refs=dict(inputs=[],hidden=[])
    for group,cams in [('inputs',inputs),('hidden',hidden)]:
        for c in cams:
            image=f'public/observations/{c["id"]}.png' if group=='inputs' else f'private/hidden/{c["id"]}.png'
            aux=f'private/auxiliary/{c["id"]}.npz'
            record=dict(**c,**snapshot,width=job['width'],height=job['height'],image=image,image_sha256=sha256(root/image),auxiliary=aux,
                depth_kind='synthetic_native_zbuffer',auxiliary_qualification='synthetic_native_surface',depth_units='meters')
            if group=='hidden':
                with np.load(root/aux,allow_pickle=False) as z:p={k:z[k] for k in z.files}
                mask=hidden_support(np.where(p['surface_valid'],p['depth'],0),c,inputs,[np.where(v['surface_valid'],v['depth'],0) for v in passes])&p['surface_valid']
                if mask.mean()<.1:raise ValueError('Insufficient supported native hidden view '+c['id'])
                p['depth_valid']=mask;np.savez_compressed(root/aux,**p)
                record.update(mask=f'private/masks/{c["id"]}.png',supported_fraction=float(mask.mean()))
                record['silhouette_valid']=record['mask'];Image.fromarray(mask.astype(np.uint8)*255).save(root/record['mask'])
            record['auxiliary_sha256']=sha256(root/aux);refs[group].append(record)
    diagonal=float(np.linalg.norm(np.ptp(arrays['points'],axis=0)))
    write_json(private/'reference.json',dict(task_id='D1.5',version=VERSION,reference_kind='points',qualification='engineering_only',snapshot=snapshot,
        score_version=SCORE_VERSION,scoring_version=SCORE_VERSION,scoring_profile=METRIC_VERSION,
        reference_pipeline='native-blender-forest-v1',cameras=refs,normalization_scale=diagonal,distance_bands=[diagonal*f for f in (.0025,.005,.01)],
        precision_support_radius=diagonal*.01,appearance_qualified=False,
        support=dict(source='input native Position/Z/Normal/material passes only',min_views=2,min_parallax_degrees=10,
            min_views_is_lower_bound=True,groups={'0':'terrain','1':'trees and woody vegetation','2':'rocks and understory'},
            excluded='sky, water, fog-only pixels, mixed/invalid pass samples and unsupported disocclusions'),
        qualification_blockers=['native material/lighting/compositor capture parity for submitted scenes',
            'depth-pass support and semantic audit, including transparency and depth of field',
            'registration, primary score calibration and images-only feasibility']))
    write_json(public/'observations.json',[dict(id=c['id'],file=f'observations/{c["id"]}.png',width=job['width'],height=job['height'],sha256=sha256(public/'observations'/(c['id']+'.png'))) for c in inputs])
    write_json(public/'task_profile.json',dict(task_id='D1.5',version=VERSION,image_sizes={c['id']:[job['width'],job['height']] for c in inputs},shared_intrinsics=True))
    (public/'TASK.md').write_text('''# D1.5: complex static outdoor reconstruction

Reconstruct the scene from sixteen RGB images. All input and hidden views depict
one identical frozen state; camera positions differ spatially. Estimate one
camera per input ID and shared intrinsics. Use any overall scale and frame.
Submit scene.blend, scene.json, self-contained assets, summary.md and the SDK manifest.

Save a completed native scene during development and submit its .blend package.
No submitted reconstruction program runs after acceptance. The native renderer preserves
complex materials, lighting, vegetation and fog under fixed benchmark settings.
Read interface/STATIC_TASK.md and interface/SCORING.md. The score is
100 * (0.50*G + 0.25*A + 0.25*D): supported geometry, full-image SSIM/LPIPS/RGB appearance,
and reliable hidden-view depth. Input-camera poses establish global alignment.
Candidate scores and qualification status are reported separately; only qualified
engineering scores populate the primary score. No scientific admission is implied.
Target source retrieval, mirrors and private reference access are prohibited.
''')
    write_json(private/'provenance.json',dict(source='Poly Haven Pine Forest',source_url='https://polyhaven.com/collections/pine_forest',license='CC0',
        source_sha256=sha256(job['source']),source_path=job['source'],variant='original main_scene, original vegetation density, terrain, stream, native materials, lighting, fog and compositor; spatial camera changes only',
        snapshot=snapshot,synthetic=True,archive_sha256='9d08c4883a0b0eac2bd001ef874795d5120889b59e97c52f482cf1da77e42c33'))
    from caesrbench.runtime.d1_stages import install_interface
    install_interface(public,'D1.5')
    from .check_case import check_case
    write_json(private/'validation.json',check_case(root))


def prepare_case(source_path,output_dir,*,blender,packages,width=1280,height=720,render_samples=128,render_workers=12,threads=12,**kwargs):
    if kwargs:raise ValueError('Unsupported native preparation options: '+', '.join(kwargs))
    from caesrbench.tasks.d1_common.oracle_scene import blender_executable
    blender = blender_executable(blender)
    source=Path(source_path).resolve();root=Path(output_dir).resolve()
    if not source.is_file() or source.suffix!='.blend':raise ValueError('Expected authorized original forest blend')
    if root.exists() and any(root.iterdir()):raise ValueError('Output must be empty')
    if not (64<=width<=3840 and 64<=height<=2160 and 1<=render_workers<=12 and 1<=threads<=64 and 1<=render_samples<=4096):raise ValueError('Invalid native preparation dimensions or resources')
    for name in ['public/observations','private/hidden','private/auxiliary','private/masks']:(root/name).mkdir(parents=True,exist_ok=True)
    assets=[source]+sorted((source.parent/'textures').glob('*'))
    write_json(root/'private/snapshot_manifest.json',dict(version='native-forest-snapshot-v1',frame=1,simulation_time=0,
        assets=[dict(file=p.relative_to(source.parent).as_posix(),sha256=sha256(p)) for p in assets if p.is_file()],
        scene='main_scene',dicing_camera='Camera1',camera_culling=False,motion_blur=False,
        original_geometry=True,original_materials=True,original_lighting=True,original_compositor=True))
    job=dict(source=str(source),output=str(root),packages=str(Path(packages).resolve()),width=width,height=height,samples=render_samples,workers=render_workers,threads=threads)
    write_json(root/'private/preparation.json',job);inputs,hidden=cameras(width,height)
    batches=[(inputs+hidden)[i::render_workers] for i in range(render_workers)]
    def render(index):
        config=root/'private'/f'worker_{index:02d}.json'
        write_json(config,dict(**job,cameras=batches[index],receipt=str(root/'private'/f'worker_{index:02d}_receipt.json')))
        with (root/'private'/f'worker_{index:02d}.log').open('w') as log:
            subprocess.run([str(blender),'--background','--factory-startup','--disable-autoexec','-t',str(threads),'--python-exit-code','1','--python',str(Path(__file__).with_name('native_render.py').resolve()),'--',str(config)],stdout=log,stderr=subprocess.STDOUT,check=True,timeout=14400)
    with ThreadPoolExecutor(max_workers=render_workers) as pool:list(pool.map(render,range(render_workers)))
    finalize(job)
    from .geometry_reference import prepare as prepare_geometry
    prepare_geometry(root,source,root/'private/single_sample_preparation',blender=blender,packages=packages,
                     workers=min(render_workers,4),threads=threads)
    from .check_case import check_case
    write_json(root/'private/validation.json',check_case(root))
    return root


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('output');p.add_argument('--blender',required=True);p.add_argument('--packages',required=True)
    p.add_argument('--width',type=int,default=1280);p.add_argument('--height',type=int,default=720);p.add_argument('--render-samples',type=int,default=128);p.add_argument('--render-workers',type=int,default=12);p.add_argument('--threads',type=int,default=12)
    args=vars(p.parse_args());source=args.pop('source');output=args.pop('output');print(prepare_case(source,output,**args))


if __name__=='__main__':main()
