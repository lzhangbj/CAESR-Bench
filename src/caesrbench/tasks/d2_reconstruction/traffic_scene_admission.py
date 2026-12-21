"""Reference admission gates for the expanded observable traffic scene."""
import json
from pathlib import Path

from .supported_evaluation import checked_file
from .traffic_scene_appearance import MIN_STATIC_PIXELS_FOR_ADMISSION, validate_reference


def reference_admission(case, contract, scoring):
    case = Path(case)
    path = checked_file(case/'private', scoring['scene_appearance'])
    reference = json.loads(path.read_text())
    coverage = validate_reference(reference, path.parent, contract=contract,
        observations=json.loads((case/'public/observations.json').read_text()))
    if not coverage['complete']:
        raise ValueError('Expanded scene appearance review is incomplete: '
                         f"{len(coverage['pending_cells'])} pending/rejected cells, {len(coverage['missing_groups'])} missing groups")
    sparse = {cell: count for cell, count in coverage['static_foreground_pixels'].items()
              if count < MIN_STATIC_PIXELS_FOR_ADMISSION}
    if sparse:
        raise ValueError('Reviewed static support falls below the admission floor of '
                         f'{MIN_STATIC_PIXELS_FOR_ADMISSION} foreground pixels per observation: {sparse}')
    if not scoring.get('scene_scope_audit'):
        raise ValueError('Expanded scene requires a verified photographic census and scope audit')
    audit = json.loads(checked_file(case/'private', scoring['scene_scope_audit']).read_text())
    review = audit.get('scope_review', {})
    if (audit.get('version') != 'd2.5-observable-scene-audit-v1'
            or audit.get('region_bounds') != contract['reconstruction']['context_bounds']
            or review.get('status') != 'accepted' or not review.get('reviewer') or not review.get('reviewed_at')
            or review.get('photographic_census_complete') is not True
            or review.get('reference_coverage_complete') is not True):
        raise ValueError('Photographic census and supported scope require traceable verification')
    if set(review.get('required_actor_ids', [])) != set(reference['actors']):
        raise ValueError('Reviewed actor census differs from scored inventory')
    if set(review.get('required_static_categories', [])) != set(reference['static_regions']):
        raise ValueError('Reviewed infrastructure scope differs from scored categories')
    return {k: v for k, v in coverage.items() if k != 'views'}
