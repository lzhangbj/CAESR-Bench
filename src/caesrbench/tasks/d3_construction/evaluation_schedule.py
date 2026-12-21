"""Opt-in public numerical/render schedules; no task selects a new schedule here.

Every query exports geometry. Explicit per-query camera lists select renders.
The full schedule is bound into each capture, including partial trusted shards.
Metric groups govern aggregation only; they cannot waive native validity gates.
"""
import hashlib
import json
import math
from pathlib import Path

from .contract import identifier, read_json, validate_queries

VERSION = 'd3-evaluation-schedule-v1'
METRICS = ('geometry', 'appearance', 'local_structure')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def validate_schedule(schedule, contract):
    fields = {'version', 'revision', 'task_id', 'contract_sha256', 'queries', 'render_views', 'metric_groups'}
    if not isinstance(schedule, dict) or set(schedule) != fields:
        raise ValueError('Evaluation schedule fields')
    if schedule['version'] != VERSION or schedule['task_id'] != contract['task_id']:
        raise ValueError('Evaluation schedule identity')
    if contract['task_id'] not in ('D3.1', 'D3.2', 'D3.3', 'D3.4'):
        raise ValueError('Schedule v1 does not replace the horse-specific evaluator')
    identifier(schedule['revision'])
    if schedule['contract_sha256'] != digest(contract):
        raise ValueError('Evaluation schedule contract binding')
    validate_queries(schedule['queries'], contract)
    ids = {q['id'] for q in schedule['queries']}
    from caesrbench.domains.construction_camera import validate_camera
    cameras = set()
    for camera in contract['cameras']:
        validate_camera(camera, contract['render']['resolution'])
        if camera['id'] in cameras:
            raise ValueError('Duplicate contract camera')
        cameras.add(camera['id'])
    views = schedule['render_views']
    if not isinstance(views, dict) or set(views) != ids:
        raise ValueError('Schedule must explicitly declare views for every query')
    for values in views.values():
        if (not isinstance(values, list) or any(not isinstance(v, str) for v in values)
                or len(values) != len(set(values)) or not set(values) <= cameras):
            raise ValueError('Unknown or duplicate scheduled camera')
    rendered = {name for name, values in views.items() if values}
    if not rendered:
        raise ValueError('Evaluation schedule requires appearance evidence')
    groups = schedule['metric_groups']
    if not isinstance(groups, dict) or set(groups) != set(METRICS):
        raise ValueError('Schedule metric groups')
    for metric, entries in groups.items():
        if not isinstance(entries, list) or not entries:
            raise ValueError('Empty metric groups')
        seen = set(); names = set(); total = 0.
        for group in entries:
            if not isinstance(group, dict) or set(group) != {'id', 'weight', 'queries'}:
                raise ValueError('Metric group fields')
            name = identifier(group['id'])
            if name in names:
                raise ValueError('Duplicate metric group')
            names.add(name)
            weight = group['weight']
            if type(weight) not in (int, float) or not math.isfinite(weight) or not 0 < weight <= 1:
                raise ValueError('Metric group weight')
            total += weight
            members = group['queries']
            if (not isinstance(members, list) or not members
                    or any(not isinstance(v, str) for v in members)
                    or len(members) != len(set(members)) or not set(members) <= ids
                    or seen.intersection(members)):
                raise ValueError('Unknown, repeated or overlapping metric query')
            seen.update(members)
        if not math.isclose(total, 1., rel_tol=0, abs_tol=1e-12):
            raise ValueError('Metric group weights must sum to one')
        if metric == 'appearance' and seen != rendered:
            raise ValueError('Appearance groups must cover exactly rendered queries')
    return schedule


def capture_views(job):
    """Return camera IDs per query; shards may contain a subset of the full plan."""
    from .horse_images import is_image_horse
    if is_image_horse(job['contract']):
        if job.get('evaluation_schedule') is not None:raise ValueError('Image horse uses its own public schedule')
        if job.get('render') is True and job.get('cameras')!=job['contract']['cameras']:
            raise ValueError('Image horse requires calibrated public cameras')
        return {q['id']:[c['id'] for c in job.get('cameras',[])]
                if job.get('render') and (q['id']=='rest' or q['id'].startswith('preview'))
                else [] for q in job['queries']}
    schedule = job.get('evaluation_schedule')
    if schedule is None:
        from .horse_contract import is_horse
        return {q['id']: [c['id'] for c in job.get('cameras', [])]
                if job.get('render', False) and not (is_horse(job['contract']) and q['id'] == 'rest')
                else [] for q in job['queries']}
    validate_schedule(schedule, job['contract'])
    validate_queries(job['queries'], job['contract'])
    expected = {q['id']: q for q in schedule['queries']}
    if any(expected.get(q['id']) != q for q in job['queries']):
        raise ValueError('Capture queries differ from published schedule')
    if job.get('render') is not True or job.get('cameras') != job['contract']['cameras']:
        raise ValueError('Scheduled capture requires render=true and published cameras')
    return {q['id']: schedule['render_views'][q['id']] for q in job['queries']}


def schedule_coverage(record, schedule, contract):
    """Exact full-plan coverage, not just a count or agreement of two captures."""
    validate_schedule(schedule, contract)
    reasons = []
    if record.get('contract_sha256') != digest(contract):
        reasons.append('schedule_contract_mismatch')
    if record.get('evaluation_schedule_sha256') != digest(schedule):
        reasons.append('schedule_binding_mismatch')
    expected = {q['id']: q for q in schedule['queries']}
    rows = record['queries']
    actual = {r['query']['id']: r for r in rows}
    if len(rows) != len(actual) or set(actual) != set(expected):
        reasons.append('scheduled_query_inventory_mismatch')
    for name, row in actual.items():
        if expected.get(name) != row['query']:
            reasons.append('scheduled_query_state_mismatch')
        cameras = [r.get('camera') for r in row.get('renders', [])]
        if cameras != schedule['render_views'].get(name):
            reasons.append('scheduled_render_inventory_mismatch')
    return dict(complete=not reasons, reasons=sorted(set(reasons)),
                schedule_sha256=digest(schedule), numerical_queries=len(expected),
                rendered_images=sum(map(len, schedule['render_views'].values())))


def grouped_quality(rows, field, groups):
    """Equal measurements within query, equal queries within explicitly weighted groups.

    Missing planned queries return None, never a renormalized partial score.
    Raw measurement cardinality (regions/views) must be checked by the caller.
    """
    by_query = {}
    for row in rows:
        value = row[field]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('Invalid grouped quality')
        by_query.setdefault(row['query'], []).append(value)
    result = 0.
    for group in groups:
        if any(name not in by_query for name in group['queries']):
            return None
        result += group['weight'] * sum(sum(by_query[name]) / len(by_query[name])
                                       for name in group['queries']) / len(group['queries'])
    return min(1., max(0., result))


def metric_coverage(result, schedule, contract, excluded=()):
    """Require each scored region/view exactly once, including numeric-only states."""
    ids = {q['id'] for q in schedule['queries']}
    regions = set(contract['components'])
    expected = {
        'geometry': {(q, r) for q in ids for r in regions - set(excluded)},
        'appearance': {(q, c) for q, views in schedule['render_views'].items() for c in views},
        'local_structure': {(q, r) for q in ids for r in regions},
    }
    reasons = []
    metrics = ['geometry', 'appearance'] + (['local_structure'] if contract['task_id'] in ('D3.3', 'D3.4') else [])
    for metric in metrics:
        rows = result.get('local_structure', {}).get('rows', []) if metric == 'local_structure' else result.get(metric, [])
        values = [(r['query'], r['camera' if metric == 'appearance' else 'region']) for r in rows]
        if len(values) != len(set(values)) or set(values) != expected[metric]:
            reasons.append('scheduled_' + metric + '_measurements_mismatch')
    return dict(complete=not reasons, reasons=reasons)


def bind_public_schedule(public, contract, supplied):
    """A hosted stage may use only the schedule disclosed in its public bundle."""
    path = Path(public) / 'evaluation_schedule.json'
    published = read_json(path) if path.exists() else None
    if published != supplied:
        raise ValueError('Stage schedule differs from public evaluation_schedule.json')
    if published is not None:
        validate_schedule(published, contract)
    return published
