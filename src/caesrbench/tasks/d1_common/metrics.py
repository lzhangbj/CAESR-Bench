"""Shared, versioned D1 engineering metrics. Reference support never follows predictions."""
import math
import numpy as np

VERSION = 'd1-shared-metrics-v1'
GEOMETRY_FRACTIONS = (.0025, .005, .01)
ERROR_BAND = .25


def geometry_bands(scale):
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('Invalid frozen reference normalization scale')
    return np.asarray(GEOMETRY_FRACTIONS) * scale


def appearance_score(ssim, lpips, rgb_mae):
    if any(type(v) not in (float, int) or not math.isfinite(v) for v in (ssim, lpips, rgb_mae)):
        raise ValueError('Nonfinite appearance measurement')
    if not -1 <= ssim <= 1 or lpips < 0 or not 0 <= rgb_mae <= 1:
        raise ValueError('Out-of-range appearance measurement')
    return float((max(ssim, 0.) * math.exp(-lpips/ERROR_BAND) * math.exp(-rgb_mae/ERROR_BAND)) ** (1/3))


def measure_appearance(reference, prediction, mask=None, *, weights_path=None):
    from .image_metrics import compare
    from .perceptual import compare as perceptual, DEFAULT_WEIGHTS
    shape = np.asarray(reference).shape[:2]
    support = np.ones(shape, bool) if mask is None else np.asarray(mask, bool)
    metrics = compare(reference, prediction, support, masked_windows=True)
    lpips = perceptual(reference, prediction, support, weights_path or DEFAULT_WEIGHTS)
    return dict(profile=VERSION, **metrics, lpips=lpips,
                score=appearance_score(metrics['ssim'], lpips['value'], metrics['rgb_mae']))


def aggregate_appearance(rows, weights=None):
    """Average raw metrics with fixed reference weights, then apply the shared formula."""
    if not rows:
        raise ValueError('No appearance measurements')
    if any(row.get('profile') != VERSION for row in rows):
        raise ValueError('Missing current appearance measurements')
    mass = np.ones(len(rows)) if weights is None else np.asarray(weights, float)
    if mass.shape != (len(rows),) or not np.isfinite(mass).all() or (mass <= 0).any():
        raise ValueError('Invalid reference appearance weights')
    mass = mass/mass.sum()
    # Validate each measurement before averaging, including LPIPS/SSIM bounds.
    for row in rows:
        appearance_score(row['ssim'], row['lpips']['value'], row['rgb_mae'])
    s = math.fsum(float(w)*r['ssim'] for w,r in zip(mass,rows))
    l = math.fsum(float(w)*r['lpips']['value'] for w,r in zip(mass,rows))
    c = math.fsum(float(w)*r['rgb_mae'] for w,r in zip(mass,rows))
    return dict(profile=VERSION, ssim=s, lpips=dict(value=l), rgb_mae=c,
                score=appearance_score(s,l,c))


def relative_depth(reference, prediction, valid, *, scale=1., tolerance=.05):
    """Axial depth, fixed reference mask; missing predicted hits receive zero credit."""
    ref, pred, valid = np.asarray(reference), np.asarray(prediction), np.asarray(valid)
    if ref.shape != pred.shape or valid.shape != ref.shape or valid.dtype != np.bool_:
        raise ValueError('Invalid depth arrays')
    if not valid.any() or not np.isfinite(ref[valid]).all() or np.any(ref[valid] <= 0):
        raise ValueError('No reliable positive reference depth')
    if not math.isfinite(scale) or scale <= 0 or not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('Invalid depth normalization')
    if not np.isfinite(pred).all() or np.any(pred < 0):
        raise ValueError('Invalid predicted depth')
    r, p = ref[valid], pred[valid]*scale
    present = p > 0
    error = np.abs(p-r)/r
    return dict(score=float(np.where(present,np.exp(-error/tolerance),0).mean()),
                relative_mae=float(error.mean()), coverage=float(present.mean()),
                valid_fraction=float(valid.mean()), pixels=int(valid.sum()),
                relative_tolerance=tolerance)
