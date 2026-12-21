"""Versioned C2 observable-error scoring; no reference dynamics or hidden state.

Temporal reduction belongs to the declared task adapter and precedes this core.
Equal discrete units use ceil(N*f), preserving D5.1. Explicit mass weights use
exact lower-tail mass with a fractional boundary unit; splitting an observation
into identical pieces cannot change its contribution. Ties use stable order.
"""
import math
import numpy as np
try:
    from caesrbench.tasks.d4_common.tail_metrics import summarize as discrete_tail
except ImportError:
    from tail_metrics import summarize as discrete_tail

VERSION = 'c2-observable-v1'
FRACTIONS = (.1, .25, .5, 1.)


def summarize(errors, scales, *, weights=None, valid=True, tail_fraction=.25, unit_valid=None):
    if isinstance(tail_fraction, bool) or tail_fraction not in FRACTIONS:
        raise ValueError('Unsupported tail fraction')
    errors = np.asarray(errors, dtype=float)
    scales = np.broadcast_to(np.asarray(scales, dtype=float), errors.shape)
    if (errors.ndim != 1 or not errors.size or not np.isfinite(errors).all()
            or np.any(errors < 0) or not np.isfinite(scales).all() or np.any(scales <= 0)):
        raise ValueError('Expected finite nonnegative observable errors and positive scales')
    with np.errstate(over='raise', invalid='raise', divide='raise'):
        # Stable even for large finite errors; scores are in [0,100].
        scores = 100 * (scales / np.maximum(scales, errors)) / (
            scales / np.maximum(scales, errors) + errors / np.maximum(scales, errors))
    if unit_valid is not None:
        unit_valid = np.asarray(unit_valid)
        if unit_valid.dtype.kind != 'b' or unit_valid.shape != errors.shape:
            raise ValueError('Unit validity must be a fixed boolean mask')
        scores = np.where(unit_valid, scores, 0.)
    if not valid: scores = np.zeros_like(scores)
    if weights is None:
        result = discrete_tail(scores, tail_fraction)
        mass = np.full(len(errors), 1/len(errors))
        rule = 'ceil_N_fraction_stable_ties'
    else:
        mass = np.asarray(weights, dtype=float)
        if (mass.shape != errors.shape or not np.isfinite(mass).all() or np.any(mass <= 0)
                or not math.isclose(float(mass.sum()), 1., rel_tol=1e-10, abs_tol=1e-12)):
            raise ValueError('Fixed unit weights must be positive and sum to one')
        mass = mass / mass.sum()
        order = np.argsort(scores, kind='stable'); ordered = scores[order]; w = mass[order]
        before = np.r_[0., np.cumsum(w)[:-1]]
        result = {f'score_tail_{round(100*f)}':float(np.dot(ordered,np.minimum(w,np.maximum(0.,f-before)))/f)
                  for f in FRACTIONS}
        result['score'] = result[f'score_tail_{round(100*tail_fraction)}']
        rule = 'exact_weight_mass_fractional_boundary_stable_ties'
    for key in ['score']+[f'score_tail_{round(100*f)}' for f in FRACTIONS]:
        result[key]=float(np.clip(result[key],0.,100.))
    result.update(metric_version=VERSION, valid=bool(valid), score_percent=result['score'],
                  score_units='percent', tail_fraction=tail_fraction, tail_rule=rule, unit_count=len(errors),
                  whole_mean=float(np.clip(np.dot(scores,mass),0.,100.)), raw_unit_errors=errors.tolist(),
                  unit_scales=scales.tolist(), unit_weights=mass.tolist())
    # Constant fields must be preserved exactly, including self-comparison=100.
    # Repeated fractional masses otherwise introduce a tiny downward roundoff.
    if np.all(scores == scores[0]):
        for key in ['score','score_percent','whole_mean']+[f'score_tail_{round(100*f)}' for f in FRACTIONS]:
            result[key]=float(scores[0])
    if unit_valid is not None:
        result.update(unit_valid=unit_valid.tolist(), invalid_units=int((~unit_valid).sum()),
                      raw_unit_errors=[float(e) if ok else None for e,ok in zip(errors,unit_valid)])
    return result


def aggregate(rows, expected_cases, weights=None):
    """Fixed corpus denominator; incomplete/infrastructure results have no overall."""
    expected = list(expected_cases)
    if not expected or len(set(expected)) != len(expected): raise ValueError('Invalid case inventory')
    by_id = {r['case']:r for r in rows}
    if len(by_id) != len(rows) or set(by_id)-set(expected): raise ValueError('Duplicate/unknown cases')
    missing = [c for c in expected if c not in by_id]
    result = dict(metric_version=VERSION,expected_cases=expected,missing_cases=missing,
                  evaluated_cases=len(rows),complete_corpus=not missing,cases=rows)
    if any(r.get('failure_category')=='infrastructure' for r in rows):
        result.update(complete_corpus=False,status='infrastructure_failure');return result
    if missing: result['status']='incomplete';return result
    w = np.full(len(expected),1/len(expected)) if weights is None else np.asarray(weights,dtype=float)
    if w.shape!=(len(expected),) or not np.isfinite(w).all() or np.any(w<0) or not np.isclose(w.sum(),1):
        raise ValueError('Invalid fixed case weights')
    for field in ['score', 'whole_mean']+[f'score_tail_{round(100*f)}' for f in FRACTIONS]:
        values=np.array([by_id[c][field] for c in expected],dtype=float)
        if not np.isfinite(values).all() or np.any((values<0)|(values>100)):raise ValueError('Invalid case score')
        result[field]=float(np.clip(np.dot(w,values),0.,100.))
    result.update(status='evaluated',score_percent=result['score'],score_units='percent')
    return result
