"""Explicit candidate composite; qualification is separate from arithmetic.

No parameter is fitted to the images-only agent's output. Raw measurements and
regional diagnostics remain authoritative; this index is not a probability of
physical fidelity.
"""
import math

from ..d1_common.metrics import appearance_score, ERROR_BAND

PROFILE = 'd1.3-geometry-appearance-depth-v2-shared'


def components(geometry, ssim, lpips, regional_rgb_mae, depth):
    values = (geometry, ssim, lpips, regional_rgb_mae, depth)
    if any(type(x) not in (float, int) or not math.isfinite(x) for x in values):
        raise ValueError('Nonfinite score component')
    if not 0 <= depth <= 1 or not 0 <= geometry <= 1 or not -1 <= ssim <= 1 or lpips < 0 or not 0 <= regional_rgb_mae <= 1:
        raise ValueError('Out-of-range score component')
    structural = max(0., ssim)
    perceptual = math.exp(-lpips / ERROR_BAND)
    color = math.exp(-regional_rgb_mae / ERROR_BAND)
    appearance = appearance_score(ssim,lpips,regional_rgb_mae)
    return dict(geometry=geometry, appearance=appearance, ssim_quality=structural,
                lpips_quality=perceptual, regional_color_quality=color,
                depth=depth, score=100 * (.5*geometry + .25*appearance + .25*depth))


def summarize(report, metadata):
    result = dict(profile=PROFILE, status='unavailable', score=None,
                  weights=dict(geometry=.5,appearance=.25,depth=.25), aggregation='arithmetic mean',
                  appearance_factors=['full_view_ssim', 'equal_full_view_and_regional_lpips', 'region_balanced_rgb'],
                  error_band=ERROR_BAND, scientific_admission=False)
    appearance = report.get('appearance', {})
    views, regions = appearance.get('views', []), appearance.get('regions', [])
    expected_views = {v['id'] for v in metadata['cameras']['hidden']}
    from .full_scene import appearance_inventory
    expected_regions, weights = appearance_inventory(metadata)
    all_regions = {o['object_id'] for o in metadata['objects']}
    if (len(views) != len(expected_views) or {v['id'] for v in views} != expected_views
            or len(regions) != len(all_regions) or {r['object_id'] for r in regions} != all_regions
            or any(r.get('status') != 'available' for r in regions if r['object_id'] in expected_regions)):
        result['reason'] = 'Every fixed held-out view and reference region is required'
        return result
    regions = [r for r in regions if r['object_id'] in expected_regions]
    result['fixed_appearance_region_ids'] = sorted(expected_regions)
    result['reference_excluded_region_ids'] = sorted(all_regions-expected_regions)
    if any(v.get('metrics', {}).get('ssim') is None or 'lpips' not in v for v in views) or any('lpips' not in r for r in regions):
        result['reason'] = 'SSIM and pinned LPIPS measurements are required'
        return result
    if not math.isclose(sum(weights[str(r)] for r in expected_regions), 1., abs_tol=1e-8):
        raise ValueError('Reference weights do not sum to one')
    full_lpips = math.fsum(v['lpips']['value'] for v in views) / len(views)
    regional_lpips = math.fsum(weights[str(r['object_id'])] * r['lpips']['value'] for r in regions)
    regional_rgb = math.fsum(weights[str(r['object_id'])] * r['all_view_rgb_mae'] for r in regions)
    ssim = math.fsum(v['metrics']['ssim'] for v in views) / len(views)
    if any(v.get('depth', {}).get('score') is None for v in views):
        result['reason'] = 'Every fixed hidden view requires scan-derived depth comparison'
        return result
    depths=[v['depth']['score'] for v in views]
    if any(type(d) not in (float,int) or not math.isfinite(d) or not 0<=d<=1 for d in depths):
        raise ValueError('Invalid depth score')
    result.update(components(report['geometry']['mean_fscore'], ssim, (full_lpips + regional_lpips) / 2, regional_rgb, math.fsum(depths)/len(depths)))
    result.update(status='engineering_candidate', full_view_lpips=full_lpips,
                  regional_lpips=regional_lpips, regional_rgb_mae=regional_rgb, full_view_ssim=ssim)
    return result
