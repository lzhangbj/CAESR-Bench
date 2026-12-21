"""Independent scoring of numeric native-worker outputs; never opens submissions.

Engineering component diagnostics only. Release weights/tolerances and appearance,
contact and functional-control qualification remain case gates.
"""
import hashlib
import json
import struct
from pathlib import Path
import zipfile
import numpy as np
from caesrbench.tasks.d3_construction.contract import read_json, identifier, TASKS
from caesrbench.domains.construction_artifact import digest


def _inspect_numeric_archive(path, *, max_vertices, max_triangles, remaining_bytes):
    """Validate NPY headers before NumPy allocates arrays or inflates payloads."""
    expected={'vertices.npy':('fi',max_vertices),'triangles.npy':('iu',max_triangles)}
    with zipfile.ZipFile(path) as archive:
        infos=archive.infolist()
        if len(infos)!=2 or {i.filename for i in infos}!=set(expected):
            raise ValueError('Invalid numeric archive members')
        inflated=sum(i.file_size for i in infos)
        if inflated>remaining_bytes:
            raise ValueError('Aggregate inflated numeric byte limit')
        for info in infos:
            if info.flag_bits & 1 or info.file_size<10:
                raise ValueError('Invalid numeric archive member')
            with archive.open(info) as stream:
                version=np.lib.format.read_magic(stream)
                length_bytes=2 if version==(1,0) else 4 if version==(2,0) else 0
                if not length_bytes: raise ValueError('Unsupported numeric header version')
                raw=stream.read(length_bytes)
                if len(raw)!=length_bytes: raise ValueError('Truncated numeric header')
                header_size=struct.unpack('<H' if length_bytes==2 else '<I',raw)[0]
                if header_size>4096 or 8+length_bytes+header_size>info.file_size:
                    raise ValueError('Numeric header byte limit')
                stream.seek(8)
                if version==(1,0):
                    shape,fortran,dtype=np.lib.format.read_array_header_1_0(stream,max_header_size=4096)
                elif version==(2,0):
                    shape,fortran,dtype=np.lib.format.read_array_header_2_0(stream,max_header_size=4096)
                else:
                    raise ValueError('Unsupported numeric header version')
                kinds,maximum=expected[info.filename]
                if (len(shape)!=2 or shape[1]!=3 or not 0<shape[0]<=maximum
                    or dtype.kind not in kinds or dtype.hasobject or dtype.itemsize not in (1,2,4,8)):
                    raise ValueError('Invalid numeric header shape/dtype')
                payload=shape[0]*shape[1]*dtype.itemsize
                if stream.tell()+payload!=info.file_size:
                    raise ValueError('Numeric header/payload size mismatch')
    return inflated


def load_capture(root, *, max_bytes=4*1024**3, max_vertices=10000000, max_triangles=20000000,
                 max_queries=512, max_regions=1024, max_numeric_bytes=None,
                 max_coordinate=1e6, max_image_pixels=4096**2):
    root=Path(root)
    if root.is_symlink(): raise ValueError('Symlink capture root')
    meta=root/'capture.json'
    if meta.is_symlink() or not meta.is_file() or meta.stat().st_size>16*1024**2: raise ValueError('Capture metadata bound')
    record=read_json(meta)
    if record.get('version')!='d3-native-samples-v2': raise ValueError('Capture version')
    if record.get('task_id') not in TASKS: raise ValueError('Capture task identity')
    package=record.get('package')
    if (not isinstance(package,dict) or package.get('version')!='d3-native-artifact-v2'
        or package.get('task_id')!=record['task_id']): raise ValueError('Capture package/task mismatch')
    if record.get('benchmark_eligible') is not False: raise ValueError('Capture cannot declare admission')
    if not isinstance(record.get('queries'),list) or not 1<=len(record['queries'])<=max_queries:
        raise ValueError('Capture query limit')
    if not isinstance(record.get('files'),dict) or len(record['files'])>max_queries*(max_regions+64)+1:
        raise ValueError('Capture file inventory limit')
    actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p!=meta}
    if actual!=set(record['files']): raise ValueError('Capture file inventory mismatch')
    total=meta.stat().st_size
    for name,sha in record['files'].items():
        p=Path(name)
        if p.is_absolute() or '..' in p.parts or not name or any((root.joinpath(*p.parts[:i+1])).is_symlink() for i in range(len(p.parts))):
            raise ValueError('Unsafe capture path')
        path=root/p
        if path.stat().st_nlink!=1: raise ValueError('Hardlinked capture')
        total+=path.stat().st_size
        if total>max_bytes or digest(path)!=sha: raise ValueError('Capture bytes/hash mismatch')
    queries={}; data={};inflated_total=0
    numeric_limit=max_bytes if max_numeric_bytes is None else min(max_bytes,max_numeric_bytes)
    for q in record['queries']:
        name=identifier(q['query']['id'])
        if name in queries: raise ValueError('Duplicate capture query')
        if not isinstance(q.get('regions'),dict) or not 1<=len(q['regions'])<=max_regions:
            raise ValueError('Capture region limit')
        queries[name]=q;data[name]={};nv=nt=0
        renders=q.get('renders')
        if not isinstance(renders,list) or len(renders)>64: raise ValueError('Capture render limit')
        cameras=set()
        for render in renders:
            camera=identifier(render['camera'])
            if camera in cameras: raise ValueError('Duplicate rendered camera')
            cameras.add(camera)
            filename=name+'/'+camera+'.png'
            if (render.get('file')!=camera+'.png' or filename not in record['files']
                or render.get('sha256')!=record['files'][filename]): raise ValueError('Render receipt mismatch')
            from PIL import Image
            with Image.open(root/filename) as im:
                if im.format!='PNG' or im.width*im.height>max_image_pixels:
                    raise ValueError('Capture image pixel limit/format')
                if list(im.size)!=record.get('render_policy',{}).get('resolution'):
                    raise ValueError('Capture image resolution mismatch')
        for region,part in q['regions'].items():
            identifier(region)
            if part['file']!=region+'.npz': raise ValueError('Region file mismatch')
            path=root/name/part['file']
            if path.relative_to(root).as_posix() not in record['files']: raise ValueError('Unlisted region file')
            inflated_total+=_inspect_numeric_archive(path,max_vertices=max_vertices,max_triangles=max_triangles,
                remaining_bytes=numeric_limit-inflated_total)
            with np.load(path,allow_pickle=False) as arrays:
                vertices=arrays['vertices'];faces=arrays['triangles']
            if vertices.ndim!=2 or vertices.shape[1]!=3 or not 0<len(vertices)<=max_vertices or vertices.dtype.kind not in 'fi' or not np.isfinite(vertices).all():
                raise ValueError('Invalid vertices')
            if np.any(vertices < -max_coordinate) or np.any(vertices > max_coordinate):
                raise ValueError('Coordinate magnitude limit')
            if faces.ndim!=2 or faces.shape[1]!=3 or not 0<len(faces)<=max_triangles or faces.dtype.kind not in 'iu' or faces.min()<0 or faces.max()>=len(vertices):
                raise ValueError('Invalid triangles')
            nv+=len(vertices);nt+=len(faces)
            if nv>max_vertices or nt>max_triangles: raise ValueError('Aggregate geometry limit')
            if part['vertices']!=len(vertices) or part['triangles']!=len(faces): raise ValueError('Geometry receipt counts')
            data[name][region]=dict(vertices=vertices,triangles=faces)
    return record,data


def sample_surface(mesh, count, seed):
    tri=mesh['vertices'][mesh['triangles']]
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    total=area.sum()
    if not np.isfinite(total) or total<=0: raise ValueError('Degenerate surface')
    rng=np.random.default_rng(seed)
    ids=rng.choice(len(tri),count,p=area/total)
    u=np.sqrt(rng.random(count));v=rng.random(count)
    return (1-u[:,None])*tri[ids,0]+(u*(1-v))[:,None]*tri[ids,1]+(u*v)[:,None]*tri[ids,2]


def geometry_metrics(actual,reference,*,tolerance,scale,samples=1024):
    from caesrbench.tasks.d3_common.bvh import Surface
    if tolerance<0 or scale<=0 or samples<32: raise ValueError('Invalid metric policy')
    # Exact identical surfaces have zero distance without constructing million-
    # triangle BVHs. Still validate sampleable area, including degenerate input.
    if np.array_equal(actual['vertices'],reference['vertices']) and np.array_equal(actual['triangles'],reference['triangles']):
        sample_surface(actual,samples,3105)
        return dict(soft_fscore=1.,precision=1.,recall=1.,mean_m=0.,p95_m=0.,max_sampled_m=0.,
                    samples=2*samples,tolerance_m=tolerance,scale_m=scale)
    # Nearest-surface distance does not depend on watertightness/inside tests.
    a=Surface(actual,check_solid=False);b=Surface(reference,check_solid=False)
    forward=b.distances(sample_surface(actual,samples,3105))
    reverse=a.distances(sample_surface(reference,samples,3106))
    precision=np.mean(np.exp(-np.maximum(0,forward-tolerance)/scale))
    recall=np.mean(np.exp(-np.maximum(0,reverse-tolerance)/scale))
    distances=np.r_[forward,reverse]
    return dict(soft_fscore=float(2*precision*recall/(precision+recall)) if precision+recall else 0.,
        precision=float(precision),recall=float(recall),mean_m=float(distances.mean()),
        p95_m=float(np.quantile(distances,.95)),max_sampled_m=float(distances.max()),
        samples=2*samples,tolerance_m=tolerance,scale_m=scale)


def appearance_metrics(actual,reference,*,weights_path=None,foreground_policy=None):
    from PIL import Image
    def pixels(path):
        with Image.open(path) as im:
            if im.width*im.height>4096**2: raise ValueError('Appearance image pixel limit')
            return np.asarray(im.convert('RGB'),dtype=float)/255
    a=pixels(actual);b=pixels(reference)
    if a.shape!=b.shape: raise ValueError('Image resolution mismatch')
    # Diagnostic only: source views and lighting must match. No image alignment.
    from caesrbench.tasks.d1_common.image_metrics import compare
    shared=compare(b,a)
    rmse=float(np.sqrt(np.mean((a-b)**2)))
    result=dict(rgb_rmse=rmse,credit=max(0.,1-rmse),pixels=int(a.shape[0]*a.shape[1]),**shared)
    if foreground_policy is not None:
        if foreground_policy.get('version')!='d3-fixed-background-reference-mask-v1':raise ValueError('Appearance foreground policy')
        background=np.asarray(foreground_policy['background_rgb8'],float)/255
        threshold=foreground_policy['channel_difference_threshold8']/255
        mask=np.max(np.abs(b-background),axis=2)>threshold+1e-12
        # Only the fixed reference defines support. A prediction cannot exclude
        # its own errors or use a large matching background to dilute them.
        focused=compare(b,a,mask,masked_windows=True)
        focused_rmse=float(np.sqrt(np.mean((a[mask]-b[mask])**2)))
        result=dict(result,full_frame=dict(result),**focused)
        result.update(rgb_rmse=focused_rmse,credit=max(0.,1-focused_rmse),
                      foreground_policy=foreground_policy,foreground_pixels=int(mask.sum()))
    if weights_path is not None:
        from caesrbench.tasks.d1_common.perceptual import compare as perceptual
        result['lpips']=perceptual(b,a,np.ones(b.shape[:2],bool),weights_path)
    else:result['lpips_status']='not_requested; not an official appearance score'
    return result


def evaluate(actual_dir,reference_dir,*,tolerance=.001,scale=.01,samples=1024,weights_path=None,geometry_policy=None,geometry_excluded=(),appearance_policy=None):
    actual,aa=load_capture(actual_dir);reference,rr=load_capture(reference_dir)
    for key in ('task_id','contract_sha256','blender','render_policy'):
        if actual[key]!=reference[key]: raise ValueError('Capture/reference policy mismatch: '+key)
    if actual.get('evaluation_schedule_sha256')!=reference.get('evaluation_schedule_sha256'):
        raise ValueError('Capture/reference evaluation schedule mismatch')
    aq={q['query']['id']:q for q in actual['queries']};rq={q['query']['id']:q for q in reference['queries']}
    if set(aq)!=set(rq): raise ValueError('Query inventory mismatch')
    rows=[];appearance=[];geometry_cache={}
    def mesh_key(mesh):
        digest=hashlib.sha256()
        for field in ('vertices','triangles'):
            array=np.ascontiguousarray(mesh[field]);digest.update(array.dtype.str.encode());digest.update(str(array.shape).encode());digest.update(array.tobytes())
        return digest.digest()
    for name in rq:
        if aq[name]['query']!=rq[name]['query']: raise ValueError('Query state mismatch')
        if set(aa[name])!=set(rr[name]): raise ValueError('Region inventory mismatch')
        for region in rr[name]:
            if region in geometry_excluded:continue
            band=(geometry_policy or {}).get(region,(tolerance,scale))
            key=(mesh_key(aa[name][region]),mesh_key(rr[name][region]),band[0],band[1],samples)
            if key not in geometry_cache:
                geometry_cache[key]=geometry_metrics(aa[name][region],rr[name][region],
                    tolerance=band[0],scale=band[1],samples=samples)
            rows.append(dict(query=name,region=region,**geometry_cache[key]))
        ar={r['camera']:r for r in aq[name]['renders']};br={r['camera']:r for r in rq[name]['renders']}
        if set(ar)!=set(br): raise ValueError('Rendered camera inventory mismatch')
        for camera in br:
            identifier(camera)
            if ar[camera]['file']!=camera+'.png' or br[camera]['file']!=camera+'.png': raise ValueError('Render filename')
            appearance.append(dict(query=name,camera=camera,**appearance_metrics(
                Path(actual_dir)/name/ar[camera]['file'],Path(reference_dir)/name/br[camera]['file'],weights_path=weights_path,foreground_policy=appearance_policy)))
    return dict(version='d3-construction-diagnostics-v2',task_id=actual['task_id'],
        status='engineering_diagnostics',benchmark_eligible=False,
        geometry_credit=float(np.mean([r['soft_fscore'] for r in rows])) if rows else None,
        geometry_excluded=list(geometry_excluded),
        geometry=rows,appearance=appearance,
        limitations=['No calibrated official aggregate', 'Contact and deformation validity require task-specific checks',
                      'Functional controls are separate gates', 'Sampling is not an all-time guarantee'])
