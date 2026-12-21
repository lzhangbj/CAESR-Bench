"""Trusted scoring; candidate errors are distinct from broken benchmark assets."""
import numpy as np
from scipy.spatial.transform import Rotation
from .contract import SPEC, FIELDS, controls, load_prediction, validate_query


from .output_contract import validate_arrays

try:
    from observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction, pneumatic_invalid, PNEUMATIC_WEIGHTS
except ModuleNotFoundError:
    from caesrbench.tasks.d4_common.observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction, pneumatic_invalid, PNEUMATIC_WEIGHTS



def score_arrays(pred, truth, top, query, *, tail_fraction=.25):
    times = validate_query(query)
    validate_arrays(truth, times)  # Broken truth is an infrastructure error.
    try:
        validate_arrays(pred, times)
    except (ValueError, KeyError, TypeError):
        return dict(status='invalid', passed=False, **pneumatic_invalid(tail_fraction))
    def points(d):
        return np.einsum('nij,kj->nki', Rotation.from_quat(d['quaternion_xyzw']).as_matrix(), top)+d['position_m'][:, None, :]
    with np.errstate(over='ignore', invalid='ignore'):
        error = np.linalg.norm(points(pred)-points(truth), axis=2)*1000
        pressure = (pred['reservoir_pressure_Pa']-truth['reservoir_pressure_Pa'])/1000
        if not np.isfinite(error).all() or not np.isfinite(pressure).all():
            return dict(status='invalid', passed=False, **pneumatic_invalid(tail_fraction))
        active = np.max(abs(controls(query['pulses'], times)), axis=1) > 1e-9
        ratios, groups = [], {}
        phase_ids = active[1:].astype(int)
        for name, mask in [('active', active), ('sealed', ~active)]:
            mask = mask.copy(); mask[0] = False
            if not mask.any():
                raise ValueError('Benchmark case lacks a scoring phase')
            metrics = dict(mount_rms_mm=float(np.sqrt(np.mean(error[mask]**2))),
                           mount_p95_mm=float(np.percentile(error[mask], 95)),
                           pressure_rms_kPa=float(np.sqrt(np.mean(pressure[mask]**2))),
                           pressure_p95_kPa=float(np.percentile(abs(pressure[mask]), 95)))
            if not all(np.isfinite(v) for v in metrics.values()):
                return dict(status='invalid', passed=False, **pneumatic_invalid(tail_fraction))
            groups[name] = metrics
            ratios.extend(metrics[k]/SPEC[k] for k in metrics)
        legacy_scores=100*np.exp(-.5*np.array(ratios)**2)
        if error.shape[1] != 6 or pressure.shape[1] != 3:
            raise ValueError('Expected six fixed mount points and three pressure channels')
        raw, phases = phase_mean(np.concatenate([error[1:], abs(pressure[1:])], axis=1), phase_ids)
        result = observable_summary(raw, [5.]*9, tail_fraction, weights=PNEUMATIC_WEIGHTS)
        return dict(status='valid', passed=bool(max(ratios) <= 1), **result,
                    legacy_diagnostic_score=float(legacy_scores.mean()),
                    legacy_tail_25=float(np.sort(legacy_scores)[:2].mean()),
                    unit_scores=(100/(1+raw/5)).tolist(),
                    unit_names=[f'mount_{i}_mm' for i in range(6)]+[f'pressure_{i}_kPa' for i in range(3)],
                    phase_unit_errors=phases.tolist(), phase_order=['sealed','active'], groups=groups)


def evaluate_file(prediction, truth_file, top, query, *, tail_fraction=.25):
    truth = load_prediction(truth_file)
    validate_arrays(truth, validate_query(query))
    try:
        pred = load_prediction(prediction)
    except (OSError, ValueError, KeyError, EOFError, __import__('zipfile').BadZipFile):
        return dict(status='invalid', passed=False, **pneumatic_invalid(tail_fraction))
    return score_arrays(pred, truth, top, query, tail_fraction=tail_fraction)


def aggregate(rows, expected_cases=None):
    if not rows or len({r['case'] for r in rows}) != len(rows):
        raise ValueError('Empty or duplicate case results')
    if expected_cases is not None and {r['case'] for r in rows} != set(expected_cases):
        raise ValueError('Task verdict requires the complete declared corpus')
    if any(type(r.get('passed')) is not bool for r in rows):
        raise ValueError('Each case must declare a boolean passed result')
    families = {f:float(np.mean([r['passed'] for r in rows if r['family'] == f])) for f in sorted({r['family'] for r in rows})}
    fraction = float(np.mean([r['passed'] for r in rows]))
    return dict(status='completed', passed=fraction >= SPEC['corpus_success_fraction'] and min(families.values()) >= SPEC['minimum_per_family_fraction'],
                success_fraction=fraction, families=families, score=float(np.mean([r['score'] for r in rows])), rows=rows,
                benchmark_eligible=False)


def finalize_result(result, candidate, output):
    """One verdict path for CLI, registry and pilot reporting; score units explicit."""
    from pathlib import Path
    from .contract import read_json, write_json
    if result.get('status') != 'evaluated':
        return result
    evaluation = result.get('evaluation', result)
    expected = read_json(Path(candidate) / 'task_config.json')['cases']
    rows = [dict(case=r['case'], family=r['case'].rsplit('_', 1)[0],
                 passed=r['passed'], score=r['score'] * 100) for r in evaluation['cases']]
    value = aggregate(rows, expected)
    verdict = {k:value[k] for k in ('passed', 'success_fraction', 'families')}
    evaluation['task_verdict'] = verdict
    write_json(Path(output) / 'task_verdict.json', verdict)
    return result
