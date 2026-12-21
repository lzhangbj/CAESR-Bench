"""Standalone D4 tail aggregation, copied into trusted isolated scoring stages.

Scores and score_tail_* fields are percentages, including in fraction-based reports.
Selection happens once per full trajectory, then cases retain their existing weights.
"""
import json
import math
from pathlib import Path
import numpy as np

FRACTIONS = (0.10, 0.25, 0.50, 1.0)
FIELDS = tuple(f'score_tail_{round(f*100)}' for f in FRACTIONS)
VERSION = 'd4-tail-v1'


def validate_fraction(value):
    if isinstance(value, bool) or value not in FRACTIONS:
        raise ValueError('tail_fraction must be one of 0.10, 0.25, 0.50, 1.0')
    return float(value)


def read_fraction(public):
    path = Path(public)/'tail_metric.json'
    return validate_fraction(json.loads(path.read_text())['tail_fraction']) if path.exists() else .25


def summarize(scores, tail_fraction=.25):
    fraction = validate_fraction(tail_fraction)
    values = np.asarray(scores, dtype=np.float64)
    if values.ndim != 1 or not values.size or not np.isfinite(values).all() or np.any((values < 0) | (values > 100)):
        raise ValueError('Expected nonempty, finite unit scores in [0,100]')
    ordered = np.sort(values, kind='stable')
    counts = {field: math.ceil(len(values)*f) for field, f in zip(FIELDS, FRACTIONS)}
    tails = {field: float(ordered[:counts[field]].mean()) for field in FIELDS}
    return dict(**tails, score=tails[f'score_tail_{round(fraction*100)}'],
                metric_version=VERSION, tail_fraction=fraction,
                unit_count=len(values), tail_counts=counts)


def invalid(count, tail_fraction=.25):
    return summarize(np.zeros(count), tail_fraction)


def aggregate(rows, weights=None):
    """Average each case's already-computed tails; never select worst cases again."""
    if not rows:
        raise ValueError('No case scores')
    weights = [1/len(rows)]*len(rows) if weights is None else list(weights)
    if len(weights) != len(rows) or any(not math.isfinite(w) or w < 0 for w in weights) or not math.isclose(sum(weights), 1):
        raise ValueError('Case weights must be finite, nonnegative and sum to one')
    result = {}
    for field in FIELDS:
        values = []
        for row in rows:
            data = row if field in row else row.get('details', {})
            value = data.get(field)
            if value is None and row.get('valid') is False:
                value = 0.
            if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 100:
                raise ValueError('Missing or invalid tail score: '+field)
            values.append(value)
        result[field] = math.fsum(w*v for w,v in zip(weights,values))
    return dict(**result, metric_version=VERSION, tail_score_units='percent')


def liquid_region_errors(reference, prediction, volume, *, origin_x=-2., spacing=.025):
    """20 fixed x bands: 125 mm each inside the initial [-1.25,1.25] m tank.

    The first/last band also own the exterior cells, so extra/misplaced liquid
    remains penalized. Normalize each band by the fixed nominal V0/20, never by
    predicted amount or instantaneous reference occupancy. Their mean equals
    the original global volume L1, independent of empty padding of the grid.
    """
    a,b = np.asarray(reference),np.asarray(prediction)
    if a.shape != b.shape or a.ndim != 3 or not math.isfinite(volume) or volume <= 0:
        raise ValueError('Invalid volume fields')
    if not np.isfinite(a).all() or not np.isfinite(b).all() or np.any(a < 0) or np.any(b < 0):
        raise ValueError('Invalid deposited volumes')
    centers = origin_x+(np.arange(a.shape[0])+.5)*spacing
    bands = np.searchsorted(np.linspace(-1.25,1.25,21)[1:-1],centers,side='right')
    with np.errstate(over='raise',invalid='raise',divide='raise'):
        errors = np.bincount(bands,weights=np.abs(a-b).sum(axis=(1,2)),minlength=20)/(volume/20)
    return errors
