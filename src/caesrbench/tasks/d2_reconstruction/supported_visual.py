"""Reviewed-region appearance and ordinal occlusion; no hidden-surface claims."""
from collections import defaultdict
from pathlib import Path
import numpy as np
from PIL import Image
from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.domains.reconstruction_render import render_states
from caesrbench.tasks.d2_common.evaluation import instance_masks
from .evaluation import credit, unavailable, rendering_policy
from .supported_policy import rgb_aggregation, IMAGE_VERSION, HYBRID_VERSION


def image_path(root, record):
    return Path(root)/(record['path'] if isinstance(record, dict) else record)


def supported_pixel_score(truth, rgb, foreground, support, prediction, *, rgb_scale=.1, rgb_aggregation='credit-of-mean-error', appearance_mode='rgb-and-silhouette'):
    if appearance_mode not in ('rgb-and-silhouette', 'rgb-only'):
        raise ValueError('Unsupported appearance component mode')
    if rgb_aggregation not in ('credit-of-mean-error', 'mean-pixel-credit'):
        raise ValueError('Unsupported RGB aggregation')
    if appearance_mode == 'rgb-only' and rgb_aggregation != 'mean-pixel-credit':
        raise ValueError('RGB-only mode requires mean-pixel-credit aggregation')
    if not np.isfinite(rgb_scale) or rgb_scale <= 0:
        raise ValueError('RGB scale must be positive and finite')
    truth, rgb = np.asarray(truth), np.asarray(rgb)
    foreground, support, prediction = (np.asarray(x) for x in (foreground,support,prediction))
    if truth.dtype != np.uint8 or rgb.dtype != np.uint8 or truth.shape != rgb.shape or truth.ndim != 3 or truth.shape[2] != 3:
        raise ValueError('Expected equally sized uint8 RGB images')
    if any(x.dtype != bool or x.shape != truth.shape[:2] for x in (foreground,support,prediction)):
        raise ValueError('Expected native-resolution boolean masks')
    if not (foreground & support).any():
        raise ValueError('Reviewed target has no supported foreground')
    union = (foreground | prediction) & support
    iou = float((foreground & prediction & support).sum()/union.sum())
    difference = np.abs(truth.astype(float)-rgb.astype(float)).mean(axis=2)/255
    # A photographed target pixel rendered as background/another target is not
    # correct appearance, even when its color happens to match. Likewise, extra
    # target ownership on reviewed background receives the maximum pixel error.
    difference[(foreground ^ prediction) & support] = 1.
    mae = float(difference[union].mean())
    # Missing target geometry cannot earn RGB credit merely from a matching background.
    rgb_credit = (float(np.exp2(-(difference[union]/rgb_scale)**2).mean())
                  if rgb_aggregation == 'mean-pixel-credit' else credit(mae,rgb_scale))
    score = .75*rgb_credit+.25*iou if (prediction & support).any() else 0.
    result = dict(score=score,rgb_mae=mae,rgb_credit=rgb_credit,rgb_aggregation=rgb_aggregation,silhouette_iou=iou,
                  reviewed_foreground_pixels=int((foreground & support).sum()),
                  evaluated_union_pixels=int(union.sum()),supported_pixels=int(support.sum()))
    if appearance_mode == 'rgb-only':
        # The same mesh ownership drives both observables; the explicit IoU
        # mixture appears only in projected shape for this new metric version.
        result.update(score=rgb_credit if (prediction & support).any() else 0.,
                      projected_shape_score=iou, appearance_mode='rgb-only')
    return result


def aggregate_visual_records(records, target_weights, *, image_supported=False, view_count=None):
    """Aggregate the fixed reviewed-region rows without dropping failed predictions.

    New image-supported rows must be computed with appearance_mode='rgb-only'.
    Callers supply one row for every declared mask, even when geometry is absent.
    This helper does not establish reference approval or permit inventory selection.
    """
    expected = set(target_weights)
    if (not expected or any(not np.isfinite(w) or w <= 0 for w in target_weights.values())
            or not np.isclose(sum(target_weights.values()), 1., rtol=0., atol=1e-12)):
        raise ValueError('Positive normalized fixed target weights required')
    values = defaultdict(list)
    shape_values = defaultdict(list)
    identities = set()
    for row in records:
        tid = row['target_id']
        if tid not in expected:
            raise ValueError('Unknown reviewed target')
        if image_supported:
            if row.get('appearance_mode') != 'rgb-only':
                raise ValueError('Image-supported aggregation requires RGB-only region scores')
            identity = tid, row['camera_id'], row['time']
            if identity in identities:
                raise ValueError('Duplicate reviewed target/camera/time region')
            identities.add(identity)
            for key in ('score', 'projected_shape_score'):
                if not np.isfinite(row[key]) or not 0 <= row[key] <= 1:
                    raise ValueError('Finite component credit in [0,1] required')
            shape_values[tid].append(row['projected_shape_score'])
        values[tid].append(row['score'])
    missing = sorted(expected-set(values))
    if view_count is None:
        view_count = len({(r['camera_id'], r['time']) for r in records})
    coverage = dict(required_targets=sorted(expected), supported_targets=sorted(values),
                    missing_targets=missing, views=view_count)
    visual = (unavailable('No reviewed region for targets: '+', '.join(missing)) if missing else
              dict(available=True, score=sum(target_weights[tid]*float(np.mean(values[tid])) for tid in expected)))
    visual.update(targets={tid:float(np.mean(rows)) for tid,rows in values.items()},
                  records=records, coverage=coverage)
    if image_supported:
        shape = (unavailable('No reviewed projected-shape region for targets: '+', '.join(missing)) if missing else
                 dict(available=True, score=sum(target_weights[tid]*float(np.mean(shape_values[tid])) for tid in expected)))
        shape.update(targets={tid:float(np.mean(rows)) for tid,rows in shape_values.items()},
                     records=[dict(target_id=r['target_id'], camera_id=r['camera_id'], time=r['time'],
                                   split=r['split'], score=r['projected_shape_score'],
                                   reviewed_foreground_pixels=r['reviewed_foreground_pixels'],
                                   evaluated_union_pixels=r['evaluated_union_pixels'], supported_pixels=r['supported_pixels'])
                              for r in records], coverage=coverage.copy(),
                     method='target-balanced-reviewed-supported-silhouette-IoU',
                     claim='Visible projected actor shape only; no metric depth or hidden-surface accuracy',
                     depth_scored=False, hidden_surface_accuracy_scored=False)
        visual.update(projected_shape_component=shape, method='target-balanced-reviewed-region-rgb-only',
                      silhouette_mixture_weight=0.)
    return visual


def ordinal_occlusion_score(front_depth, back_depth, support, visible_front):
    front_depth,back_depth=np.asarray(front_depth),np.asarray(back_depth)
    support,visible_front=np.asarray(support),np.asarray(visible_front)
    if (support.dtype != bool or visible_front.dtype != bool or not support.any() or
            any(x.shape != support.shape for x in (front_depth,back_depth,visible_front))):
        raise ValueError('Invalid reviewed occlusion support')
    correct = np.isfinite(front_depth)&np.isfinite(back_depth)&(front_depth>0)&(front_depth<back_depth)&visible_front
    return dict(score=float(correct[support].mean()),supported_pixels=int(support.sum()),
                correct_order_pixels=int((correct&support).sum()),
                method='visible reviewed front actor precedes back actor on supported image rays',
                depth_margin_m=None,claim='ordinal image occlusion, not metric contact/separation')


def _occlusion_events(view, state, assets, contract, camera, root, predictions):
    events=[]
    for record in view.get('occlusions',[]):
        first=record['front_actor'];second=next(t for t in record['actors'] if t!=first)
        support=np.array(Image.open(image_path(root,record['support'])).convert('L'))>0
        depths={}
        for tid in (first,second):
            if tid not in state['targets']:
                depths[tid]=np.full(support.shape,np.inf);continue
            isolated={'targets':{tid:state['targets'][tid]}}
            _,depth=instance_masks(isolated,assets,{**contract,'context':None},camera,return_depth=True)
            depths[tid]=depth
        result=ordinal_occlusion_score(depths[first],depths[second],support,predictions.get(first,np.zeros_like(support)))
        events.append(dict(id=record['review_record_id'],camera_id=view['camera_id'],time=view['time'],actors=record['actors'],front_actor=first,**result))
    return events


def _aggregate_interactions(events):
    return (dict(available=True,score=float(np.mean([r['score'] for r in events])),records=events,
                      coverage=dict(reviewed_records=len(events),pairs=sorted({tuple(sorted(r['actors'])) for r in events})),
                      claim='Only reviewed ordinal occlusion; no contact forces or metric gap claim')
                 if events else unavailable('No independently reviewed interaction observations'))


def evaluate_interactions(capture, assets, contract, manifest, root):
    """Measure ordinal occlusion without rendering discarded legacy RGB.

    All submitted actors and context remain in the visibility mask, including
    unreviewed actors that may occlude the reviewed pair.
    """
    events=[]
    for view in manifest['views']:
        if not view.get('occlusions'):
            continue
        with Image.open(image_path(root,view['image'])) as image:
            width,height=image.size
        camera={**view['camera'],'width':width,'height':height}
        state=evaluate_animation(capture,assets,view['time'])
        predictions=instance_masks(state,assets,contract,camera)
        events.extend(_occlusion_events(view,state,assets,contract,camera,root,predictions))
    return _aggregate_interactions(events)


def evaluate_visual(capture, assets, contract, manifest, root, scoring, *, renderer=render_states):
    """Render actual camera/time samples on CUDA; retain per-target support masks."""
    settings=rendering_policy(scoring,contract)
    if settings is None:
        raise ValueError('Supported real observations require CUDA RGB rendering')
    aggregation = rgb_aggregation(scoring)
    image_supported = scoring.get('version') in (IMAGE_VERSION, HYBRID_VERSION)
    expected=set(scoring['target_weights']);records=[];events=[]
    views=[v for v in manifest['views'] if v.get('masks') or v.get('occlusions')]
    # CPU depth masks are geometric measurements, not an RGB fallback.
    for start in range(0,len(views),4):
        batch=views[start:start+4];jobs=[];states=[];truths=[]
        for view in batch:
            truth=np.array(Image.open(image_path(root,view['image'])).convert('RGB'))
            state=evaluate_animation(capture,assets,view['time']);states.append(state);truths.append(truth)
            jobs.append(dict(state=state,context=contract.get('context'),camera=view['camera'],
                             width=truth.shape[1],height=truth.shape[0]))
        images=renderer(jobs,settings=settings,blender=scoring.get('blender'),timeout=scoring.get('render_timeout_s',1200))
        if len(images)!=len(batch):raise RuntimeError('Incomplete supported CUDA render batch')
        for view,state,truth,rgb in zip(batch,states,truths,images):
            camera={**view['camera'],'width':truth.shape[1],'height':truth.shape[0]}
            predictions=instance_masks(state,assets,contract,camera)
            for record in view.get('masks',[]):
                tid=record['target_id']
                if tid not in expected:raise ValueError('Unknown reviewed target')
                fg=np.array(Image.open(image_path(root,record['foreground'])).convert('L'))>0
                support=np.array(Image.open(image_path(root,record['support'])).convert('L'))>0
                result=supported_pixel_score(truth,rgb,fg,support,predictions.get(tid,np.zeros_like(fg)),rgb_scale=scoring['scales']['rgb'],
                    rgb_aggregation=aggregation,
                    appearance_mode='rgb-only' if image_supported else 'rgb-and-silhouette')
                row=dict(target_id=tid,camera_id=view['camera_id'],time=view['time'],split=view['split'],**result)
                records.append(row)
            events.extend(_occlusion_events(view,state,assets,contract,camera,root,predictions))
    visual=aggregate_visual_records(records, scoring['target_weights'], image_supported=image_supported, view_count=len(views))
    visual.update(renderer='blender-cycles-v1',render_settings=settings,mask_measurement='perspective-correct geometric z-buffer',
                  calibration_status=scoring['calibration_status'])
    interaction=_aggregate_interactions(events)
    context=unavailable('No independently reviewed static surface and context-image support')
    return visual,interaction,context
