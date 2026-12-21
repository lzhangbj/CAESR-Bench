"""Reference-supported geometry render metrics, independent of RGB appearance.

Masks and depth support are private reference inputs. Missing predicted geometry
never changes the set of scored reference pixels. Depth is camera axial Z in
reference units after the one global scene alignment; no per-view scale fitting.
"""
import numpy as np


def _mask(value, shape=None):
    value=np.asarray(value)
    if value.ndim!=2 or (shape is not None and value.shape!=shape):
        raise ValueError('Expected same-sized two-dimensional masks')
    if not np.isfinite(value).all() or not np.isin(value,[0,1]).all():
        raise ValueError('Masks must be binary')
    return value.astype(bool)


def compare_silhouette(reference_mask,prediction_mask,valid_mask=None):
    reference=_mask(reference_mask)
    prediction=_mask(prediction_mask,reference.shape)
    valid=np.ones(reference.shape,bool) if valid_mask is None else _mask(valid_mask,reference.shape)
    if not valid.any():
        raise ValueError('Empty reference validity mask')
    intersection=int((reference&prediction&valid).sum())
    union=int(((reference|prediction)&valid).sum())
    return dict(silhouette_iou=intersection/union if union else 1.,
                silhouette_intersection_pixels=intersection,silhouette_union_pixels=union,
                silhouette_reference_pixels=int((reference&valid).sum()),
                silhouette_prediction_pixels=int((prediction&valid).sum()),
                silhouette_valid_pixels=int(valid.sum()))


def compare_depth(reference_depth,prediction_depth,valid_mask=None,*,scale=1.0):
    reference=np.asarray(reference_depth,dtype=float)
    prediction=np.asarray(prediction_depth,dtype=float)
    if reference.ndim!=2 or reference.shape!=prediction.shape:
        raise ValueError('Expected same-sized two-dimensional depths')
    if not np.isfinite(scale) or scale<=0:
        raise ValueError('Depth scale must be finite and positive')
    valid=np.ones(reference.shape,bool) if valid_mask is None else _mask(valid_mask,reference.shape)
    valid &= np.isfinite(reference)&(reference>0)
    if not valid.any():
        raise ValueError('No trustworthy reference depth support')
    # Renderer encodes background as zero. Invalid predictions are missing too,
    # and receive full capped-relative error rather than disappearing from loss.
    observed=np.isfinite(prediction)&(prediction>0)
    a=reference[valid]
    b=np.where(observed,prediction*scale,0)[valid]
    relative=np.abs(a-b)/a
    return dict(depth_reference_pixels=int(valid.sum()),
                depth_prediction_coverage=float(observed[valid].mean()),
                depth_mae=float(np.abs(a-b).mean()),
                depth_rmse=float(np.sqrt(np.square(a-b).mean())),
                depth_abs_rel=float(relative.mean()),
                depth_capped_abs_rel=float(np.minimum(relative,1).mean()),
                depth_delta_1_25=float((observed[valid] & (np.maximum(a/np.maximum(b,1e-30),b/a)<1.25)).mean()),
                depth_convention='camera_axial_z',depth_scale=float(scale))
