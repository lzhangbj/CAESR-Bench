"""D1.2 reconstruction summary; independent of scientific case admission."""
import math

import numpy as np

from ..d1_common.metrics import measure_appearance, aggregate_appearance

VERSION = 'd1.2-reconstruction-v3-shared'
WEIGHTS = dict(geometry=.5, depth_consistency=.25, appearance=.25)
DEPTH_BAND = .05
RENDER_SAMPLES = 128


def visual_components(reference_rgb, prediction_rgb, reference_depth,
                      prediction_depth, foreground, *, scale, diagonal,
                      valid=None, depth_valid=None, lpips_weights=None):
    """Score fixed reference foreground, including missing predicted surfaces.

    Depth is axial Z. Convert predicted depth by the geometry alignment scale;
    normalize errors by the private reference object's bounding-box diagonal.
    """
    from caesrbench.tasks.d1_common.render_metrics import _mask

    if not math.isfinite(scale) or scale <= 0 or not math.isfinite(diagonal) or diagonal <= 0:
        raise ValueError('Invalid D1.2 depth scale or reference diagonal')
    mask = _mask(foreground).copy()
    if valid is not None:
        mask &= _mask(valid, mask.shape)
    if not mask.any():
        raise ValueError('No D1.2 reference foreground')
    ref = np.asarray(reference_rgb, dtype=float)
    pred = np.asarray(prediction_rgb, dtype=float)
    if ref.shape != (*mask.shape, 3) or pred.shape != ref.shape:
        raise ValueError('D1.2 RGB dimensions differ')
    if any(not np.isfinite(a).all() or np.any((a < 0) | (a > 1)) for a in (ref, pred)):
        raise ValueError('D1.2 RGB must be finite in [0,1]')
    rd = np.asarray(reference_depth, dtype=float)
    sd = np.asarray(prediction_depth, dtype=float)
    if rd.shape != mask.shape or sd.shape != mask.shape:
        raise ValueError('D1.2 depth dimensions differ')
    reliable = np.isfinite(rd) & (rd > 0)
    if depth_valid is not None:
        reliable &= _mask(depth_valid, mask.shape)
    if not reliable[mask].all():
        raise ValueError('D1.2 foreground lacks reliable reference depth')
    observed = np.isfinite(sd[mask]) & (sd[mask] > 0)
    credit = np.zeros(int(mask.sum()))
    credit[observed] = np.exp(-np.abs(rd[mask][observed] - sd[mask][observed] * scale)
                              / (DEPTH_BAND * diagonal))
    return dict(status='available', version=VERSION,
                appearance=measure_appearance(ref,pred,mask,weights_path=lpips_weights),
                foreground_pixels=int(mask.sum()),
                foreground_rgb_mae=float(np.abs(ref[mask] - pred[mask]).mean()),
                depth_consistency=float(credit.mean()))


def summarize(report, hidden_ids):
    """Attach a score only with all six hidden views and complete components.

    Geometry-only and legacy references remain usable diagnostics. Missing
    components never become zero errors or trigger weight renormalization.
    """
    if report.get('task_id') != 'D1.2':
        raise ValueError('D1.2 summary requires a D1.2 report')
    report.update(primary_score=None, primary_score_version=VERSION,
                  primary_score_weights=dict(WEIGHTS), primary_score_components=None,
                  primary_score_status='unavailable')

    def unavailable(reason):
        report['primary_score_reason'] = reason
        return report

    if report.get('status') != 'evaluated_engineering':
        return unavailable('Evaluation did not complete')
    views = report.get('appearance', {}).get('views', [])
    ids = [v['id'] for v in views]
    if len(hidden_ids) != 6 or len(set(hidden_ids)) != 6:
        return unavailable('The scoring profile requires six distinct hidden views')
    if len(ids) != 6 or set(ids) != set(hidden_ids):
        return unavailable('All six hidden-view comparisons are required')
    if any(v.get('samples') != RENDER_SAMPLES for v in views):
        return unavailable('The scoring profile requires 128-sample hidden renders')
    components = [v.get('reconstruction', {}) for v in views]
    if any(c.get('status') != 'available' or c.get('version') != VERSION for c in components):
        return unavailable('Exact reference foreground/depth components are unavailable')

    def bounded(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('D1.2 score component must be finite in [0,1]')
        return value

    geometry = bounded(report['geometry_diagnostic'])
    pixels = [c['foreground_pixels'] for c in components]
    if any(type(n) is not int or n <= 0 for n in pixels):
        raise ValueError('Invalid D1.2 reference foreground count')
    depth = sum(bounded(c['depth_consistency']) for c in components) / len(components)
    error = sum(bounded(c['foreground_rgb_mae']) * n for c, n in zip(components, pixels)) / sum(pixels)
    if any('appearance' not in c for c in components):
        return unavailable('Shared SSIM/LPIPS/RGB measurements are required')
    appearance = aggregate_appearance([c['appearance'] for c in components], pixels)
    values = dict(geometry=geometry, depth_consistency=depth, appearance=appearance['score'])
    report.update(primary_score=100 * sum(WEIGHTS[k] * v for k, v in values.items()),
                  primary_score_components=dict(**values, foreground_rgb_mae=error),
                  primary_score_status='available')
    report.pop('primary_score_reason', None)
    return report
