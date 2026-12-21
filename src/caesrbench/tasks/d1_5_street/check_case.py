"""Validate frozen synthetic references and the RGB-only public boundary."""
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .contract import VERSION, INPUT_COUNT, HIDDEN_COUNT, validate_snapshot
from .data import sha256


def check_case(case_root):
    from caesrbench.tasks.d1_common.evaluation import safe_path
    from caesrbench.runtime.d1_stages import validate_installed_interface
    from caesrbench.domains.mesh_scene import validate_camera
    root=Path(case_root); public=root/'public'
    reference=json.loads((root/'private/reference.json').read_text())
    snapshot=validate_snapshot(reference)
    profile=json.loads((public/'task_profile.json').read_text())
    obs=json.loads((public/'observations.json').read_text())
    if profile.get('task_id')!='D1.5' or profile.get('version')!=VERSION: raise ValueError('Wrong task profile')
    if reference.get('qualification')!='engineering_only': raise ValueError('Preparation cannot grant scientific qualification')
    if set(profile)!={'task_id','version','image_sizes','shared_intrinsics'} or profile['shared_intrinsics'] is not True:
        raise ValueError('Unexpected public profile fields')
    ids=[o['id'] for o in obs]
    if ids!=[c['id'] for c in reference['cameras']['inputs']] or set(profile['image_sizes'])!=set(ids):
        raise ValueError('Observation/reference IDs mismatch')
    allowed={'observations.json','task_profile.json','TASK.md'}|validate_installed_interface(public,'D1.5')
    if any(p.is_symlink() for p in public.rglob('*')): raise ValueError('Public symlink')
    for o in obs:
        if set(o)!={'id','file','width','height','sha256'}: raise ValueError('Leaked observation fields')
        path=Path(o['file'])
        if path.as_posix()!=f'observations/{o["id"]}.png' or '..' in path.parts: raise ValueError('Unsafe public image path')
        allowed.add(path.as_posix())
        if sha256(public/path)!=o['sha256']: raise ValueError('Public image hash mismatch')
        with Image.open(public/path) as image:
            if image.format!='PNG' or image.mode!='RGB' or image.info or image.size!=(o['width'],o['height']):
                raise ValueError('Invalid public pixels or metadata')
        if profile['image_sizes'][o['id']]!=[o['width'],o['height']]: raise ValueError('Image profile mismatch')
    if {p.relative_to(public).as_posix() for p in public.rglob('*') if p.is_file()}!=allowed:
        raise ValueError('Public package contains undeclared files')
    for c in reference['cameras']['inputs']+reference['cameras']['hidden']:
        validate_camera({key:c[key] for key in ('id','fx','fy','cx','cy','skew','distortion','world_from_camera')},
                        width=c['width'],height=c['height'])
        pose=np.asarray(c['world_from_camera'])
        if (pose.shape!=(4,4) or not np.isfinite(pose).all() or not np.allclose(pose[3],[0,0,0,1])
            or not np.allclose(pose[:3,:3].T@pose[:3,:3],np.eye(3),atol=1e-6)
            or not np.isclose(np.linalg.det(pose[:3,:3]),1) or min(c['fx'],c['fy'])<=0):
            raise ValueError('Invalid reference camera')
        image_path=safe_path(root,c['image']); aux_path=safe_path(root,c['auxiliary'])
        if sha256(image_path)!=c['image_sha256'] or sha256(aux_path)!=c['auxiliary_sha256']:
            raise ValueError('Reference pass hash mismatch')
        with Image.open(image_path) as image:
            if image.size!=(c['width'],c['height']): raise ValueError('Reference dimensions mismatch')
        with np.load(aux_path,allow_pickle=False) as z:
            depth=z['depth']; silhouette=z['silhouette']
            if (depth.shape!=(c['height'],c['width']) or not np.isfinite(depth).all() or np.any(depth<0)
                or silhouette.dtype!=np.bool_ or silhouette.shape!=depth.shape or not np.array_equal(silhouette,depth>0)):
                raise ValueError('Invalid exact reference passes')
            position=z['position'];normal=z['normal'];surface=z['surface_valid'];material=z['labels']
            if (position.shape!=(*depth.shape,3) or normal.shape!=position.shape or surface.shape!=depth.shape
                or surface.dtype!=np.bool_ or material.shape!=depth.shape
                or not np.isfinite(position[surface]).all() or not np.isfinite(normal[surface]).all()
                or np.any(surface&~silhouette) or not np.isin(material[surface],[0,1,2]).all()):
                raise ValueError('Invalid native surface passes')
            if surface.any():
                yy,xx=np.nonzero(surface);local=(position[surface]-pose[:3,3])@pose[:3,:3]
                px=c['fx']*local[:,0]/np.maximum(local[:,2],1e-8)+c['cx']
                py=c['fy']*local[:,1]/np.maximum(local[:,2],1e-8)+c['cy']
                if (np.any(np.abs(px-(xx+.5))>=1.001) or np.any(np.abs(py-(yy+.5))>=1.001)
                    or np.any(np.abs(local[:,2]-depth[surface])>.01001+.001*depth[surface])):
                    raise ValueError('Native camera/surface pass mismatch')
            if c in reference['cameras']['hidden']:
                with Image.open(safe_path(root,c['mask'])) as image: mask=np.asarray(image)>0
                if mask.shape!=depth.shape or mask.mean()<.1 or not np.array_equal(z['depth_valid'],mask) or np.any(mask&~surface):
                    raise ValueError('Invalid input-supported hidden mask')
    manifest=root/'private/snapshot_manifest.json'
    native_coverage=[]
    native_depth_coverage=[]
    if reference.get('geometry_pipeline')=='native-single-sample-v1':
        from .geometry_reference import surface_pass
        for c in reference['cameras']['inputs']+reference['cameras']['hidden']:
            path=safe_path(root,c['geometry_auxiliary'])
            if sha256(path)!=c['geometry_auxiliary_sha256']:
                raise ValueError('Native scoring geometry hash mismatch')
            with np.load(path,allow_pickle=False) as archive:
                data={key:archive[key] for key in archive.files}
            if (data['depth'].shape!=(c['height'],c['width']) or data['surface_valid'].dtype!=np.bool_
                    or not np.isfinite(data['depth']).all() or np.any(data['depth']<0)):
                raise ValueError('Invalid native scoring geometry')
            recalculated=surface_pass(data,c)
            if not np.array_equal(data['surface_valid'],recalculated['surface_valid']):
                raise ValueError('Native single-sample validity mismatch')
            native_coverage.append(float(data['surface_valid'].mean()))
            if c in reference['cameras']['hidden']:
                with np.load(root/'private/scoring_masks'/(c['id']+'.npz'),allow_pickle=False) as masks:
                    observed=masks['appearance_observed'];valid=masks['depth_valid'];counts=masks['input_visibility_count']
                    if (observed.dtype!=np.bool_ or valid.dtype!=np.bool_ or observed.shape!=data['depth'].shape
                            or valid.shape!=observed.shape or counts.shape!=observed.shape
                            or not np.array_equal(observed,data['surface_valid']&(counts>=1))
                            or not np.array_equal(valid,data['surface_valid']&(counts>=2))):
                        raise ValueError('Invalid native scoring observability masks')
                    native_depth_coverage.append(float(valid.mean()))
    if not manifest.is_file() or sha256(manifest)!=snapshot['scene_sha256']: raise ValueError('Frozen scene hash mismatch')
    receipt=root/'private/render_receipt.json'
    if receipt.exists():
        rendered=json.loads(receipt.read_text());rows=rendered.get('views',[])
        if (len(rows)!=INPUT_COUNT+HIDDEN_COUNT or {r.get('id') for r in rows}!={c['id'] for c in reference['cameras']['inputs']+reference['cameras']['hidden']}
            or any(any(r.get(k)!=v for k,v in snapshot.items()) for r in rows)
            or not rendered.get('native_scene')):
            raise ValueError('Invalid native render receipts')

    with np.load(root/'private/reference.npz',allow_pickle=False) as z:
        points=z['points']; normals=z['normals']; labels=z['labels']; counts=z['visibility_count']
        if (points.ndim!=2 or points.shape[1]!=3 or len(points)<96 or not np.isfinite(points).all()
            or normals.shape!=points.shape or not np.isfinite(normals).all()
            or labels.shape!=(len(points),) or counts.shape!=labels.shape or np.any(counts<2)):
            raise ValueError('Invalid supported reference samples')
        groups={str(int(g)):int(np.sum(labels==g)) for g in np.unique(labels)}
        if set(groups)!={'0','1','2'} or min(groups.values())<32: raise ValueError('Missing semantic group support')
    from .qualification import readiness
    current_readiness=readiness(root)
    return dict(task_id='D1.5',version=VERSION,qualification='engineering_only',input_count=INPUT_COUNT,hidden_count=HIDDEN_COUNT,
                point_count=len(points),reference_kind='points',group_counts=groups,snapshot=snapshot,
                hidden_supported_fractions=[c['supported_fraction'] for c in reference['cameras']['hidden']],
                native_surface_fractions=native_coverage,
                native_hidden_depth_fractions=native_depth_coverage,
                native_readiness=current_readiness,
                historical_qualification_blockers=reference['qualification_blockers'],
                blockers=current_readiness['blockers'] if native_coverage else reference['qualification_blockers'])
