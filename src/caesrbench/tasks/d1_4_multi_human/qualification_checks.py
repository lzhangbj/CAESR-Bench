"""Private measured controls for D1.4, executed in Blender without agent code."""
import argparse
import copy
import json
import math
import resource
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from .qualification import save_json, sha256
from .scoring import visual_components
from caesrbench.tasks.d1_common.evaluation import evaluate


def geometry_controls(case, capture, model_dir, output):
    """Run actual pair controls; never infer correctness from task status flags."""
    out = Path(output); out.mkdir(parents=True, exist_ok=True)
    base = json.loads(Path(capture).read_text())
    records = {}
    def measure(name, scene, count=2000):
        started = time.monotonic()
        r = evaluate(scene, case, sample_count=count, model_dir=model_dir)
        row = dict(geometry=r['geometry_diagnostic'], seconds=time.monotonic()-started,
                   alignment=r['alignment'], bands=r['bands'], body_status=r['body']['status'])
        records[name] = row
        save_json(out/(name+'.json'), r)
        print(name, row['geometry'], flush=True)
        return row['geometry']
    original = measure('reference', base)
    changed = copy.deepcopy(base)
    rotation = Rotation.from_rotvec([.19, -.24, .31]).as_matrix()
    for mesh in changed['meshes']:
        mesh['vertices'] = (2.7*(np.asarray(mesh['vertices'])@rotation.T)+[4,-3,2]).tolist()
        mesh['normals'] = (np.asarray(mesh['normals'])@rotation.T).tolist()
    transformed = measure('global_similarity', changed)
    changed = copy.deepcopy(base)
    rotation = Rotation.from_rotvec([0., np.pi-.001, 0.]).as_matrix()
    for mesh in changed['meshes']:
        mesh['vertices']=(np.asarray(mesh['vertices'])@rotation.T).tolist()
        mesh['normals']=(np.asarray(mesh['normals'])@rotation.T).tolist()
    halfturn=measure('near_halfturn',changed)
    changed = copy.deepcopy(base)
    for c in changed['cameras']: c['world_from_camera'][0][3] += 100
    wrong_camera = measure('wrong_cameras', changed)
    changed = copy.deepcopy(base); changed['meshes'].pop()
    missing = measure('missing_person', changed)
    changed = copy.deepcopy(base)
    changed['meshes'][1]['vertices'] = (np.asarray(changed['meshes'][1]['vertices'])+[.25,0,0]).tolist()
    moved = measure('moved_person', changed)
    changed = copy.deepcopy(base)
    extra = copy.deepcopy(changed['meshes'][0])
    extra['vertices'] = (np.asarray(extra['vertices'])+[1.5,0,0]).tolist()
    changed['meshes'].append(extra)
    extra_score = measure('extra_person', changed)
    changed = copy.deepcopy(base)
    changed['meshes'].reverse(); changed['human']['mesh_person_ids'].reverse()
    permuted = measure('mesh_order', changed)
    dense = measure('sampling_8000', base, 8000)
    checks = dict(reference_above_099=original>.99, similarity_delta_below_001=abs(original-transformed)<.01,
                  near_halfturn_delta_below_001=abs(original-halfturn)<.01,
                  cameras_do_not_choose_alignment=original==wrong_camera,
                  missing_person_loses_credit=missing<original-.1,
                  moved_person_loses_credit=moved<original-.1,
                  extra_person_loses_credit=extra_score<original-.05,
                  mesh_order_delta_below_002=abs(original-permuted)<.02,
                  sample_count_delta_below_001=abs(original-dense)<.01)
    result = dict(task_id='D1.4', status='passed' if all(checks.values()) else 'failed',
                  checks=checks, records=records, capture_sha256=sha256(capture),
                  reference_sha256=sha256(Path(case)/'private/reference.npz'),
                  peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                  scope='Actual pair controls; no global-optimum or arbitrary-input runtime claim')
    save_json(out/'geometry_controls.json', result)
    return result


def textured_reference(case, capture, output):
    """Use numeric OBJ/UV data and its PNG atlas; never execute source materials."""
    root, out = Path(case), Path(output)
    out.mkdir(parents=True, exist_ok=True)
    scene = json.loads(Path(capture).read_text())
    meta = json.loads((root/'private/reference.json').read_text())
    frame = meta['cameras']['hidden'][0]['source_frame']
    folder = root/'private/source/frames'
    vertices, uvs, faces, face_uvs = [], [], [], []
    for line in (folder/f'mesh-f{frame:05d}.obj').read_text().splitlines():
        fields = line.split()
        if not fields: continue
        if fields[0] == 'v': vertices.append([float(x) for x in fields[1:4]])
        elif fields[0] == 'vt': uvs.append([float(x) for x in fields[1:3]])
        elif fields[0] == 'f':
            if len(fields) != 4: raise ValueError('Only triangular source faces are supported')
            records = [x.split('/') for x in fields[1:]]
            faces.append([int(x[0])-1 for x in records]); face_uvs.append([int(x[1])-1 for x in records])
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    from .data import numeric_npz
    reference = numeric_npz(root/'private/reference.npz')
    if not np.array_equal(faces, reference['triangles']) or not np.allclose(vertices, reference['vertices'], atol=1e-7):
        raise ValueError('Texture source geometry differs from active reference')
    corners = vertices[faces]
    fn = np.cross(corners[:,1]-corners[:,0], corners[:,2]-corners[:,0])
    normals = np.zeros_like(vertices)
    for k in range(3): np.add.at(normals, faces[:,k], fn)
    normals /= np.maximum(np.linalg.norm(normals,axis=1,keepdims=True), 1e-30)
    image = Image.open(folder/f'Atlas-F{frame:05d}.png').convert('RGB')
    from caesrbench.domains.texture_assets import TextureImage
    import hashlib
    payload = TextureImage(image.width,image.height,image.tobytes()).png()
    digest = hashlib.sha256(payload).hexdigest(); name = 'texture_'+digest+'.png'
    (out/name).write_bytes(payload)
    scene['textures'] = [dict(file=name, sha256=digest, width=image.width,height=image.height,bytes=len(payload))]
    scene['materials'] = [dict(color=[1.,1.,1.],roughness=1.,metallic=0.,texture=0)]
    scene['environment'] = dict(color=[1.,1.,1.],strength=1.)
    scene['lights'] = []
    scene['meshes'] = []
    for person in (0,1):
        own = reference['face_person_ids']==person
        scene['meshes'].append(dict(vertices=vertices.tolist(),triangles=faces[own].tolist(),
            normals=normals[faces[own]].tolist(),materials=[0]*int(own.sum()),
            uvs=np.asarray(uvs)[np.asarray(face_uvs)[own]].tolist()))
    save_json(out/'capture.json', scene)
    return scene


def render_controls(case, capture, output, *, device="CPU", gpu_count=0, cpu_threads=4):
    """Fixed lighting, actual photographs; no exposure or hidden-image fitting."""
    from caesrbench.domains.mesh_renderer import load_scene, render_camera
    from caesrbench.tasks.d1_common.render_metrics import compare_silhouette
    from caesrbench.tasks.d1_common.metrics import aggregate_appearance
    root, out = Path(case), Path(output); out.mkdir(parents=True, exist_ok=True)
    scene_data = textured_reference(root, capture, out/'textured_reference')
    scene = load_scene(scene_data, out/'textured_reference')
    meta = json.loads((root/'private/reference.json').read_text())
    records = []; began = time.monotonic()
    input_hashes = {}; pixel_hashes = {}
    render_options = dict(device=device, gpu_count=gpu_count, cpu_threads=cpu_threads)
    for camera in meta['cameras']['inputs'] + meta['cameras']['hidden']:
        cid = camera['id']; target = out/(cid+'.png'); passes = out/(cid+'.npz')
        render_camera(scene,camera,target,**render_options,width=camera['width'],height=camera['height'],samples=128,auxiliary_output=passes)
        ref = np.asarray(Image.open(root/camera['image']).convert('RGB'), float)/255
        pred = np.asarray(Image.open(target), float)/255
        masks = {p:np.asarray(Image.open(root/f'private/masks/{cid}_{p}.png'))>0 for p in ('0','1')}
        union = np.asarray(Image.open(root/f'private/masks/{cid}_all.png'))>0
        support = np.asarray(Image.open(root/camera['mask']))>0 if camera.get('mask') else union
        valid = np.asarray(Image.open(root/camera['silhouette_valid']))>0 if camera.get('silhouette_valid') else None
        with np.load(passes) as p: silhouette = compare_silhouette(union,p['silhouette'],valid)
        color = visual_components(ref,pred,masks,valid=support)
        appearance = aggregate_appearance([p['appearance'] for p in color['people']])
        row = dict(id=cid,**silhouette,color=color,appearance=appearance,render_sha256=sha256(target))
        if camera in meta['cameras']['hidden']:
            repeat, high = out/(cid+'_repeat.png'), out/(cid+'_512.png')
            render_camera(scene,camera,repeat,**render_options,width=camera['width'],height=camera['height'],samples=128)
            render_camera(scene,camera,high,**render_options,width=camera['width'],height=camera['height'],samples=512)
            again = np.asarray(Image.open(repeat),float)/255; high_rgb = np.asarray(Image.open(high),float)/255
            row.update(repeat_rgb_mae=float(np.abs(again[support]-pred[support]).mean()),
                       sampling_128_vs_512_rgb_mae=float(np.abs(high_rgb[support]-pred[support]).mean()),
                       sampling_128_vs_512_color_delta=abs(math.exp(-visual_components(ref,high_rgb,masks,valid=support)['balanced_foreground_rgb_mae']/.25)
                           -math.exp(-color['balanced_foreground_rgb_mae']/.25)))
            high_components=visual_components(ref,high_rgb,masks,valid=support)
            high_appearance=aggregate_appearance([p['appearance'] for p in high_components['people']])
            row['sampling_128_vs_512_appearance_delta']=abs(high_appearance['score']-appearance['score'])
        names = [camera['image'], *(f'private/masks/{cid}_{p}.png' for p in ('0','1','all'))]
        names += [camera[k] for k in ('mask','silhouette_valid') if camera.get(k)]
        for name in names: input_hashes[name] = sha256(root/name)
        for path in (target, passes, *([repeat, high] if camera in meta['cameras']['hidden'] else [])):
            pixel_hashes[path.name] = sha256(path)
        records.append(row); save_json(out/'render_progress.json',records)
    hidden = [r for r in records if 'repeat_rgb_mae' in r]
    checks = dict(eight_views=len(records)==8, repeat_mae_below_one_byte=all(r['repeat_rgb_mae']<=1/255 for r in hidden),
                  sampling_color_delta_below_001=all(r['sampling_128_vs_512_color_delta']<.01 for r in hidden),
                  sampling_shared_appearance_delta_below_001=all(r['sampling_128_vs_512_appearance_delta']<.01 for r in hidden))
    result = dict(task_id='D1.4',status='passed' if all(checks.values()) else 'failed',checks=checks,
                  views=records,seconds=time.monotonic()-began,
                  current_reference_sha256=sha256(root/'private/reference.npz'),
                  reference_metadata_sha256=sha256(root/'private/reference.json'),
                  input_sha256=input_hashes,render_sha256=pixel_hashes,
                  render_device=device,gpu_count=gpu_count,cpu_threads=cpu_threads,
                  render_provenance='Fresh renders measured directly with current reference support and silhouette-valid masks',
                  peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                  lighting='fixed white world strength 1, source atlas, diffuse material; no fitting',
                  limitations=['Source atlas is derived from captured images; it is a reference diagnostic, not an images-only baseline.',
                    'Fixed-seed repetition measures reproducibility; 128/512 convergence measures sampling sensitivity.',
                    'Photograph mismatch remains a measured bias, never subtracted from agent errors.'])
    save_json(out/'render_controls.json', result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['geometry','renders'])
    parser.add_argument('--case',type=Path,required=True)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--model-dir',type=Path)
    parser.add_argument('--device',choices=['CPU','CUDA'],default='CPU')
    parser.add_argument('--gpu-count',type=int,default=0)
    parser.add_argument('--cpu-threads',type=int,default=4)
    args=parser.parse_args()
    if args.mode=='geometry': result=geometry_controls(args.case,args.capture,args.model_dir,args.output)
    else: result=render_controls(args.case,args.capture,args.output,device=args.device,
        gpu_count=args.gpu_count,cpu_threads=args.cpu_threads)
    print(json.dumps(dict(status=result['status'],checks=result['checks'])),flush=True)


if __name__=='__main__': main()
