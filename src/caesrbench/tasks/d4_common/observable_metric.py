"""D4 adapters for the shared C2 observable metric; usable in isolated stages.

All time grids are fixed by the task validator. Mean samples within each declared
phase, then apply fixed phase weights, before mapping errors to scores. Different
phase boundaries and reset policies are explicit task choices, not new feedback.
"""
import numpy as np
try:
    from c2_metric import summarize as _summarize, VERSION
    from tail_metrics import aggregate as _aggregate, read_fraction, liquid_region_errors
except ModuleNotFoundError:
    from caesrbench.tasks.c2_common.metric import summarize as _summarize, VERSION
    from caesrbench.tasks.d4_common.tail_metrics import aggregate as _aggregate, read_fraction, liquid_region_errors


def phase_mean(errors, phase_ids, *, phase_weights=None):
    values = np.asarray(errors, dtype=float)
    phases = np.asarray(phase_ids)
    if (values.ndim != 2 or not values.size or phases.shape != (len(values),)
            or not np.isfinite(values).all() or np.any(values < 0)
            or phases.dtype.kind not in 'iu' or np.any(phases < 0)):
        raise ValueError('Invalid fixed temporal observations')
    labels = np.unique(phases)
    if not np.array_equal(labels, np.arange(len(labels))):
        raise ValueError('Missing or noncontiguous scoring phase')
    weights = np.full(len(labels), 1/len(labels)) if phase_weights is None else np.asarray(phase_weights, dtype=float)
    if (weights.shape != labels.shape or not np.isfinite(weights).all()
            or np.any(weights <= 0) or not np.isclose(weights.sum(), 1)):
        raise ValueError('Invalid phase weights')
    rows = np.stack([values[phases == p].mean(axis=0) for p in labels])
    return np.sum(rows * weights[:, None], axis=0), rows


def summarize(errors, scales, tail_fraction=.25, *, weights=None):
    result = _summarize(errors, scales, weights=weights, tail_fraction=tail_fraction)
    # Validity remains owned by each task validator, separate from the metric.
    result.pop('valid')
    return result


def invalid(count, tail_fraction=.25, *, weights=None):
    result = _summarize(np.zeros(count), 1., weights=weights, valid=False, tail_fraction=tail_fraction)
    result.pop('valid')
    # Invalid outputs have no measured error; do not report a fictitious zero error.
    result['raw_unit_errors'] = None
    result['unit_scales'] = None
    return result


def aggregate(rows, weights=None):
    versions = {r.get('metric_version', r.get('details', {}).get('metric_version')) for r in rows}
    if versions - {None, VERSION}:
        raise ValueError('Cannot aggregate different metric versions')
    result = _aggregate(rows, weights)
    result.update(metric_version=VERSION, whole_mean=result['score_tail_100'])
    return result


PNEUMATIC_WEIGHTS = [1/12]*6 + [1/6]*3


def pneumatic_invalid(tail_fraction=.25):
    return invalid(9, tail_fraction, weights=PNEUMATIC_WEIGHTS)
