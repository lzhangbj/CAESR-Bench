"""Current D1.4 reconstruction score, independent of scientific admission."""
import math

import numpy as np

from caesrbench.tasks.d1_common.render_metrics import _mask


from ..d1_common.metrics import measure_appearance, aggregate_appearance

VERSION = 'd1.4-reconstruction-v2-shared-body'
WEIGHTS = dict(geometry=.35, body_fit=.35, silhouette=.15, appearance=.15)
RENDER_SAMPLES = 128
REFERENCE_PEOPLE = {'0', '1'}


def visual_components(reference_rgb, prediction_rgb, person_masks, *, valid=None, lpips_weights=None):
    """Average RGB error equally across reference people, never predicted people."""
    if set(person_masks) != REFERENCE_PEOPLE:
        return dict(status='unavailable', reason='Both reference person masks are required')
    ref = np.asarray(reference_rgb, dtype=float)
    pred = np.asarray(prediction_rgb, dtype=float)
    if ref.ndim != 3 or ref.shape[2] != 3 or pred.shape != ref.shape:
        raise ValueError('D1.4 RGB dimensions differ')
    if any(not np.isfinite(a).all() or np.any((a < 0) | (a > 1)) for a in (ref, pred)):
        raise ValueError('D1.4 RGB must be finite in [0,1]')
    support = np.ones(ref.shape[:2], bool) if valid is None else _mask(valid, ref.shape[:2])
    people = []
    for person in sorted(REFERENCE_PEOPLE):
        mask = _mask(person_masks[person], ref.shape[:2]) & support
        if not mask.any():
            return dict(status='unavailable', reason='A reference person has no supported color pixels')
        people.append(dict(reference_person_id=person, foreground_pixels=int(mask.sum()),
                           foreground_rgb_mae=float(np.abs(ref[mask] - pred[mask]).mean()),
                           appearance=measure_appearance(ref,pred,mask,weights_path=lpips_weights)))
    return dict(status='available', people=people,
                balanced_foreground_rgb_mae=sum(p['foreground_rgb_mae'] for p in people) / 2)


def summarize(report, hidden_ids):
    """Require the full fixed evaluation; retain diagnostics for incomplete bodies."""
    if report.get('task_id') != 'D1.4':
        raise ValueError('D1.4 summary requires a D1.4 report')
    report.update(primary_score=None, primary_score_version=VERSION, primary_score_weights=dict(WEIGHTS),
                  primary_score_components=None, primary_score_status='unavailable')
    report.pop('primary_score_reason', None)

    def unavailable(reason):
        report['primary_score_reason'] = reason
        return report

    if report.get('status') == 'invalid_submission':
        report.update(primary_score=0., primary_score_status='invalid_submission',
                      primary_score_reason='Invalid submission')
        return report
    if report.get('status') != 'evaluated_engineering':
        return unavailable('Evaluation did not complete')
    if len(hidden_ids) != 2 or len(set(hidden_ids)) != 2:
        return unavailable('The scoring rule requires two distinct hidden views')
    views = report.get('appearance', {}).get('views', [])
    if len(views) != 2 or {v['id'] for v in views} != set(hidden_ids):
        return unavailable('Both hidden-view comparisons are required')
    if any(v.get('samples') != RENDER_SAMPLES for v in views):
        return unavailable('The scoring rule requires 128-sample hidden renders')
    if report.get('body', {}).get('artifact_success') not in (0, 1):
        return unavailable('Body-artifact validation is unavailable')

    def bounded(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('D1.4 score component must be finite in [0,1]')
        return value

    geometry = bounded(report['geometry_diagnostic'])
    silhouettes, errors, appearance_rows = [], [], []
    for view in views:
        silhouette = view.get('silhouette', {})
        color = view.get('reconstruction', {})
        if silhouette.get('status') == 'unavailable' or 'silhouette_iou' not in silhouette:
            return unavailable('Reference union silhouette comparison is unavailable')
        if silhouette.get('prediction_policy') != 'all_submitted_geometry_including_context':
            return unavailable('Union silhouette must include all submitted geometry')
        if color.get('status') != 'available':
            return unavailable('Balanced reference-person color comparison is unavailable')
        people = color.get('people', [])
        if len(people) != 2 or {p['reference_person_id'] for p in people} != REFERENCE_PEOPLE:
            return unavailable('Both reference people must enter every color comparison')
        for person in people:
            if type(person.get('foreground_pixels')) is not int or person['foreground_pixels'] <= 0:
                raise ValueError('Invalid D1.4 reference foreground count')
            errors.append(bounded(person['foreground_rgb_mae']))
            if 'appearance' not in person:
                return unavailable('Shared reference-person appearance measurements are required')
            appearance_rows.append(person['appearance'])
        silhouettes.append(bounded(silhouette['silhouette_iou']))

    error = math.fsum(errors) / 4
    if report['body']['artifact_success'] == 1 and report['body'].get('aggregate_body_score') is None:
        return unavailable('Common-joint body fit score is unavailable')
    body = bounded(report['body']['aggregate_body_score']) if report['body']['artifact_success'] else 0.
    values = dict(geometry=geometry, body_fit=body, silhouette=math.fsum(silhouettes) / 2,
                  appearance=aggregate_appearance(appearance_rows)['score'])
    report['primary_score_components'] = dict(**values, balanced_foreground_rgb_mae=error)
    if report['body']['artifact_success'] == 0:
        report.update(primary_score=0., primary_score_status='incomplete_submission',
                      primary_score_reason='Required SMPL-X body artifact is missing or invalid')
    else:
        report.update(primary_score=100 * sum(WEIGHTS[k] * v for k, v in values.items()),
                      primary_score_status='available')
    return report
