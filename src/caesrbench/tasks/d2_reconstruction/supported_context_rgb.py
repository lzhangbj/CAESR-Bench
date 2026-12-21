"""Fixed-cell, point-anchored reviewed static RGB; pending support is unavailable.

The reviewed polygon selects among pixels anchored to retained in-bounds static
returns. It never fills unmeasured polygon interiors or claims complete scenery.
"""
from __future__ import annotations
import copy
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import distance_transform_edt
from caesrbench.domains.animation_capture import canonical_bytes
from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.domains.reconstruction_render import render_states
from caesrbench.tasks.d2_common.evaluation import instance_masks, project
from .evaluation import unavailable, rendering_policy
from .supported_motion_diagnostics import _file, _digest

VERSION='d2-reviewed-context-rgb-v1'
FIVE_VERSION='d2-reviewed-context-rgb-v2'
FIVE_INVENTORY=('1507658567795291:18','1507658567795291:19','1507658567795291:20','1507658570795270:18','1507658570795270:20')
FIVE_WEIGHTS={key:(1/3 if key=='1507658567795291:19' else 1/6) for key in FIVE_INVENTORY}
CLASSES=(18,19,20)
BOUNDS=[[-5.,40.],[-12.,12.],[-3.,6.]]
INTERNAL_CONTEXT='__reviewed_static_context__'


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def packet_digest(reference):
    payload={k:v for k,v in reference.items() if k!='packet_sha256'}
    payload['cells']=[{k:v for k,v in cell.items() if k not in ('review','support')} for cell in reference['cells']]
    return digest(payload)


def polygon_mask(polygon,width,height,uncertainty_px):
    points=np.asarray(polygon,dtype=float)
    if (points.ndim!=2 or points.shape[1]!=2 or not 3<=len(points)<=500 or not np.isfinite(points).all()
            or (points<0).any() or (points[:,0]>=width).any() or (points[:,1]>=height).any()):
        raise ValueError('Bounded finite image polygon required')
    if type(uncertainty_px) is not int or not 0<=uncertainty_px<=50:
        raise ValueError('Integer boundary uncertainty from 0 to 50 px required')
    # Reject proper non-neighbor crossings rather than applying ambiguous fill rules.
    if abs(np.sum(points[:,0]*np.roll(points[:,1],-1)-points[:,1]*np.roll(points[:,0],-1)))<1:
        raise ValueError('Polygon must enclose positive area')
    def orient(a,b,c):
        u,v=b-a,c-a
        return float(u[0]*v[1]-u[1]*v[0])
    for i in range(len(points)):
        a,b=points[i],points[(i+1)%len(points)]
        for j in range(i+2,len(points)):
            if i==0 and j==len(points)-1:continue
            c,d=points[j],points[(j+1)%len(points)]
            if orient(a,b,c)*orient(a,b,d)<0 and orient(c,d,a)*orient(c,d,b)<0:
                raise ValueError('Polygon boundary crosses itself')
    canvas=Image.new('L',(width,height),0)
    ImageDraw.Draw(canvas).polygon([tuple(map(int,p)) for p in np.rint(points)],fill=1)
    mask=np.asarray(canvas,dtype=np.uint8)
    if not mask.any():raise ValueError('Empty polygon')
    # Padding excludes image-edge uncertainty too; never erode sparse point pixels.
    padded=np.pad(mask,1)
    distance=distance_transform_edt(padded)[1:-1,1:-1]
    return (mask>0)&(distance>uncertainty_px)


def _source_data(reference,root):
    root=Path(root).resolve()
    source={name:json.loads(_file(root,reference[name]).read_text()) for name in
            ('source_nominal','source_cameras','source_observations','public_observations')}
    from .supported_nominal_lidar import _pool
    nominal=source['source_nominal'];frames={str(f['timestamp_micros']):f for f in nominal['frames']}
    groups=sorted({str(r['timestamp_micros']) for r in nominal['records'] if r['target_id']=='__context__'})
    if sorted(reference['source_pools'])!=groups:raise ValueError('Fixed context source pools missing or expanded')
    rows=[]
    for timestamp,record in reference['source_pools'].items():
        if record['sha256']!=frames[timestamp]['pool']['sha256']:raise ValueError('Static source pool hash differs from nominal source')
        pool=_pool(_file(root,record))
        selected=(pool['target_index']==len(nominal['target_ids']))&np.isin(pool['semantic_class'],CLASSES)
        for i in np.flatnonzero(selected):
            rows.append(dict(id=f'{timestamp}:{int(pool["source_pixel_index"][i])}',timestamp_micros=int(timestamp),
                             semantic_class=int(pool['semantic_class'][i]),point_world_m=pool['points_world_m'][i].tolist(),target_id='__context__'))
    source['_context_rows']=rows
    return source


def point_candidates(cell,source):
    camera=source['source_cameras'][cell['camera_id']]
    records={r['id']:r for r in source['_context_rows']}
    rows=[records[key] for key in cell['source_record_ids']]
    points=np.asarray([r['point_world_m'] for r in rows],float)
    xy,depth=project(points,camera)
    inbounds=((points>=np.asarray(BOUNDS)[:,0])&(points<=np.asarray(BOUNDS)[:,1])).all(axis=1)
    visible=inbounds&(depth>0)&(xy[:,0]>=0)&(xy[:,0]<camera['width'])&(xy[:,1]>=0)&(xy[:,1]<camera['height'])
    pixel=np.rint(xy).astype(int)
    visible&=(pixel[:,0]>=0)&(pixel[:,0]<camera['width'])&(pixel[:,1]>=0)&(pixel[:,1]<camera['height'])
    mask=np.zeros((camera['height'],camera['width']),bool)
    mask[pixel[visible,1],pixel[visible,0]]=True
    return mask,xy,depth,visible,rows,camera


def reviewed_support(cell,source):
    candidates,*_,camera=point_candidates(cell,source)
    review=cell['review']
    return candidates&polygon_mask(review['polygon'],camera['width'],camera['height'],review['uncertainty_px'])


def validate_context_rgb_reference(reference,evidence_root,*,case_sha256):
    fields={'version','task_id','case_sha256','context_bounds','inventory_ids','source_nominal','source_cameras',
            'source_observations','public_observations','source_pools','photo_provenance','source_preprocessing','source_selection','support_semantics','cells','packet_sha256'}
    if type(reference) is not dict:raise ValueError('Unexpected context RGB reference schema')
    five=reference.get('version')==FIVE_VERSION
    if five:fields|={'cell_weights','parent_v1'}
    if set(reference)!=fields or reference['version'] not in (VERSION,FIVE_VERSION) or reference['task_id']!='D2.5':
        raise ValueError('Unexpected context RGB reference schema')
    if _digest(reference['case_sha256'])!=_digest(case_sha256):raise ValueError('Context reference belongs to different case')
    if reference['context_bounds']!=BOUNDS or reference['support_semantics']!='reviewed-polygon-intersect-rounded-retained-static-point-pixels':
        raise ValueError('Unsupported context bounds or pixel support semantics')
    if packet_digest(reference)!=_digest(reference['packet_sha256']):raise ValueError('Context review packet binding changed')
    root=Path(evidence_root).resolve();source=_source_data(reference,root)
    nominal=source['source_nominal']
    if nominal['case_sha256']!=case_sha256 or nominal['task_id']!='D2.5':raise ValueError('Nominal context source case mismatch')
    photo_audit=validate_photo_provenance(reference,root,source)
    retained=source['_context_rows']
    groups=sorted({r['timestamp_micros'] for r in retained})
    if len(groups)!=2:raise ValueError('Exactly two frozen context scan groups required')
    expected=[f'{t}:{c}' for t in groups for c in CLASSES]
    if five:
        validate_five_parent(reference,root,case_sha256=case_sha256)
        expected=list(FIVE_INVENTORY)
        if reference['cell_weights']!=FIVE_WEIGHTS:raise ValueError('Five-cell class weights must remain frozen')
    if reference['inventory_ids']!=expected or [c['id'] for c in reference['cells']]!=expected:
        raise ValueError('All fixed class/scan cells required without expansion or renormalization')
    observations={r['camera_id']:r for r in source['source_observations']}
    public_hashes={r['sha256'] for r in source['public_observations']}
    pending=[];rejected=[];blocked=[];counts={};views={}
    for cell in reference['cells']:
        keys={'id','scan_timestamp_micros','native_class','camera_id','image','source_record_ids',
              'proposal_polygon','proposal_status','proposal_note','review','support'}
        if type(cell) is not dict or set(cell)!=keys:raise ValueError('Unexpected context cell schema')
        t=cell['scan_timestamp_micros'];cls=cell['native_class']
        if cell['id']!=f'{t}:{cls}' or cls not in CLASSES:raise ValueError('Context cell identity mismatch')
        ids=[r['id'] for r in retained if r['timestamp_micros']==t and r['semantic_class']==cls]
        if cell['source_record_ids']!=ids or not ids:raise ValueError('Changed retained static source inventory')
        observation=observations.get(cell['camera_id']);camera=source['source_cameras'].get(cell['camera_id'])
        if (observation is None or camera is None or cell['camera_id'].split('_')[-1]!=str(t)
                or observation['time']!=camera['time'] or cell['image']['sha256']!=observation['sha256']
                or observation['sha256'] in public_hashes):
            raise ValueError('Context photo/camera/time/split binding mismatch')
        audit=photo_audit.get(cell['camera_id'])
        if audit is None or audit['photo_sha256']!=cell['image']['sha256'] or audit['camera_sha256']!=digest(camera):
            raise ValueError('Context photograph lacks native replay provenance')
        with Image.open(_file(root,cell['image'])) as image:
            if image.size!=(camera['width'],camera['height']):raise ValueError('Context photograph dimensions changed')
        candidate,*_=point_candidates(cell,source)
        if cell['proposal_status'] not in ('proposed','no-visible-source-support'):raise ValueError('Unknown context proposal state')
        if cell['proposal_status']=='no-visible-source-support':
            # A blocked cell is not made reviewable by changing its status field.
            if candidate.any():raise ValueError('Blocked cell unexpectedly has candidate image support')
            blocked.append(cell['id'])
        review=cell['review']
        if (type(review) is not dict or set(review)!={'status','polygon','uncertainty_px','reviewer','reviewed_at','note','visible_static_confirmed'}
                or review['status'] not in ('pending','accepted','rejected')):
            raise ValueError('Explicit per-cell review state required')
        if review['status']=='pending':pending.append(cell['id'])
        elif review['status']=='rejected':rejected.append(cell['id'])
        else:
            if (not isinstance(review['reviewer'],str) or not review['reviewer'].strip()
                    or not isinstance(review['reviewed_at'],str) or not review['reviewed_at']
                    or review['visible_static_confirmed'] is not True or cell['proposal_status']!='proposed'):
                raise ValueError('Accepted context requires explicit visible-static review')
            mask=reviewed_support(cell,source)
            if not mask.any():raise ValueError('Accepted context has no supported reviewed pixels')
            with Image.open(_file(root,cell['support'])) as image:stored=np.asarray(image.convert('L'))>0
            if not np.array_equal(mask,stored):raise ValueError('Context support differs from reviewed polygon and frozen points')
            counts[cell['id']]=int(mask.sum())
            views[cell['camera_id']]=dict(camera_id=cell['camera_id'],camera={**camera,'id':cell['camera_id']},time=camera['time'],image=cell['image'])
        if review['status']!='accepted' and cell['support'] is not None:raise ValueError('Unreviewed/rejected context cannot carry scoring support')
    complete=not pending and not rejected and not blocked and len(counts)==len(expected)
    return dict(complete=complete,available=complete,pending_cells=pending,rejected_cells=rejected,blocked_cells=blocked,
                required_cells=expected,cell_weights=FIVE_WEIGHTS.copy() if five else {key:1/6 for key in expected},accepted_cells=sorted(counts),supported_pixels=counts,views=list(views.values()))


def context_pixel_credit(truth,predicted,support,static_ownership,*,scale=.1):
    truth,predicted,support,static_ownership=map(np.asarray,(truth,predicted,support,static_ownership))
    if (scale!=.1 or truth.dtype!=np.uint8 or predicted.dtype!=np.uint8 or truth.shape!=predicted.shape
            or truth.ndim!=3 or truth.shape[2]!=3 or support.dtype!=bool or static_ownership.dtype!=bool
            or support.shape!=truth.shape[:2] or static_ownership.shape!=support.shape or not support.any()):
        raise ValueError('Fixed-scale native RGB and nonempty boolean static support required')
    error=np.abs(truth.astype(float)-predicted.astype(float)).mean(axis=2)/255
    credit=np.exp2(-(error/scale)**2)
    # Zero ownership is exactly zero, not merely the tiny kernel at max error.
    credit[~static_ownership]=0.
    return dict(score=float(credit[support].mean()),required_pixels=int(support.sum()),
                context_owned_pixels=int((support&static_ownership).sum()),
                pixel_rgb_mae=float(error[support].mean()),rgb_scale=.1)


def static_context_ownership(state,assets,contract,camera):
    shape=(camera['height'],camera['width'])
    if not contract.get('context'):return np.zeros(shape,bool)
    if INTERNAL_CONTEXT in assets or INTERNAL_CONTEXT in state['targets']:raise ValueError('Reserved context ownership identity')
    context=contract['context'];a=dict(assets);a[INTERNAL_CONTEXT]={'scene':context}
    s={'targets':dict(state['targets'])};s['targets'][INTERNAL_CONTEXT]={'vertices':[v for mesh in context['meshes'] for v in mesh['vertices']]}
    c={**contract,'context':None,'targets':[*contract['targets'],{'target_id':INTERNAL_CONTEXT,'asset_id':INTERNAL_CONTEXT}]}
    return instance_masks(s,a,c,camera).get(INTERNAL_CONTEXT,np.zeros(shape,bool))


def evaluate_context_rgb(capture,assets,contract,reference,*,evidence_root,case_sha256,scoring,renderer=render_states):
    coverage=validate_context_rgb_reference(reference,evidence_root,case_sha256=case_sha256)
    if not coverage['complete']:
        return dict(unavailable('Fixed context RGB reference inventory is incomplete; no weight renormalization'),coverage=coverage,
                    method='reviewed-static-point-anchored-pixel-RGB',rendered_views=0)
    settings=rendering_policy(scoring,contract)
    if settings is None:raise ValueError('Context RGB requires CUDA rendering policy')
    root=Path(evidence_root).resolve();views=coverage['views'];rendered={};owned={}
    for start in range(0,len(views),4):
        batch=views[start:start+4];jobs=[];states=[]
        for view in batch:
            state=evaluate_animation(capture,assets,view['time']);states.append(state)
            jobs.append(dict(state=state,context=contract.get('context'),camera=view['camera'],
                             width=view['camera']['width'],height=view['camera']['height']))
        images=renderer(jobs,settings=settings,blender=scoring.get('blender'),timeout=scoring.get('render_timeout_s',1200))
        if len(images)!=len(batch):raise RuntimeError('Incomplete context RGB render batch')
        for view,state,image in zip(batch,states,images):
            rendered[view['camera_id']]=image
            owned[view['camera_id']]=static_context_ownership(state,assets,contract,view['camera'])
    rows=[]
    for cell in reference['cells']:
        truth=np.asarray(Image.open(_file(root,cell['image'])).convert('RGB'))
        support=np.asarray(Image.open(_file(root,cell['support'])).convert('L'))>0
        result=context_pixel_credit(truth,rendered[cell['camera_id']],support,owned[cell['camera_id']])
        rows.append(dict(cell_id=cell['id'],native_class=cell['native_class'],scan_timestamp_micros=cell['scan_timestamp_micros'],
                         camera_id=cell['camera_id'],**result))
    five=reference.get('version')==FIVE_VERSION
    score=math.fsum(FIVE_WEIGHTS[r['cell_id']]*r['score'] for r in rows) if five else float(np.mean([r['score'] for r in rows]))
    return dict(available=True,score=score,records=rows,coverage=coverage,
                method=('equal-three-native-classes; equal-selected-groups-within-class; fixed-five-cells' if five else
                        'equal-regions-per-class-group; equal-three-classes-per-group; equal-two-groups'),
                rendered_views=len(views),rgb_scale=.1,renderer='blender-cycles-v1',render_settings=settings,
                claim='Reviewed photographed static point-anchored pixels only; not complete scene appearance')


def validate_photo_provenance(reference,root,source):
    audit=json.loads(_file(root,reference['photo_provenance']).read_text())
    preprocessing=json.loads(_file(root,reference['source_preprocessing']).read_text())
    selection=json.loads(_file(root,reference['source_selection']).read_text())
    for key,field in [('preprocessing','source_preprocessing'),('source_selection','source_selection')]:
        if reference[field]['sha256']!=source['source_nominal']['provenance'][key]['sha256']:
            raise ValueError('Native photo provenance differs from nominal source')
    if audit['version']!='native-photo-calibration-replay-v1' or audit['source_components']!={k:selection['all_source_components'][k]['sha256'] for k in ('camera_image','camera_calibration')}:
        raise ValueError('Native photo archive provenance changed')
    receipts={r['file']:r for r in preprocessing['receipts']}
    observations={o['camera_id']:o for o in source['source_observations']}
    verified={}
    for row in audit['photos']:
        cid=row['camera_id'];observation=observations.get(cid)
        if cid in verified or observation is None:raise ValueError('Unexpected native photo replay inventory')
        native=receipts.get('private/'+observation['path'])
        if (native is None or row['source_jpeg_sha256']!=native['source_jpeg_sha256']
            or row['source_frame_timestamp_micros']!=native['source_frame_timestamp_micros']
            or row['source_camera']!=native['source_camera'] or row['exact_rgb_pixels'] is not True
            or row['photo_sha256']!=observation['sha256']
            or row['camera_sha256']!=digest(source['source_cameras'][cid])
            or row['exposure_time']!=native['mid_exposure_seconds']-preprocessing['time_origin_epoch_seconds']):
            raise ValueError('Native photograph/calibration replay receipt mismatch')
        verified[cid]=row
    return verified


def validate_five_parent(reference,root,*,case_sha256):
    """Bind the approved inventory change to an intact, independently valid v1 packet."""
    parent=json.loads(_file(root,reference['parent_v1']).read_text())
    if parent.get('version')!=VERSION:raise ValueError('Five-cell reference requires its original six-cell v1 parent')
    validate_context_rgb_reference(parent,root,case_sha256=case_sha256)
    for key in ('task_id','case_sha256','context_bounds','source_nominal','source_cameras','source_observations',
                'public_observations','source_pools','photo_provenance','source_preprocessing','source_selection','support_semantics'):
        if reference[key]!=parent[key]:raise ValueError('Five-cell source provenance differs from original parent')
    parent_cells={c['id']:c for c in parent['cells']}
    if set(parent_cells)!=set(FIVE_INVENTORY)|{'1507658570795270:19'}:
        raise ValueError('Unexpected original six-cell inventory')
    excluded=parent_cells['1507658570795270:19']
    if excluded['proposal_status']!='no-visible-source-support':raise ValueError('Excluded cell must retain its blocked source evidence')
    for cell in reference['cells']:
        old=parent_cells.get(cell['id'])
        proposal=lambda c:{k:v for k,v in c.items() if k not in ('review','support')}
        if old is None or proposal(cell)!=proposal(old):raise ValueError('Migrated context cell changed its original source/proposal')
    return parent
