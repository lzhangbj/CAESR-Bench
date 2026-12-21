"""Additive operator result schema and measured lifecycle spans for C3."""
import math
import time


async def measured(report, phase, operation, *args, **kwargs):
    started = time.monotonic()
    try:
        return await operation(*args, **kwargs)
    finally:
        spans = report.setdefault('phase_wall_s', {})
        spans[phase] = spans.get(phase, 0.) + time.monotonic() - started


def result_summary(report, task_id):
    result = report.get('result') or {}
    evaluation = report.get('evaluation') or {}
    if task_id == 'D8.0':
        result = (evaluation.get('replay') or {}).get('result') or result
    elif task_id == 'D9.0':
        result = evaluation.get('result') or result
    declared_cases = evaluation.get('cases', [])
    wave1_cases = bool(declared_cases) and all(isinstance(row, str) for row in declared_cases)
    case_rows = declared_cases
    if wave1_cases:
        # Wave-1 stores names in evaluation.cases, and scored rows in result.cases.
        scored = (evaluation.get('result') or result).get('cases', [])
        if {row.get('case') for row in scored} != set(declared_cases):
            raise ValueError('Evaluation case results do not match declared names')
        case_rows = [dict(id=row['case'], status=row.get('policy_status'), result=row,
                          cleanup_confirmed=evaluation.get('cleanup_confirmed')) for row in scored]
        result = dict(result)
        for key in ('reference_ticks', 'scoring_id', 'exponent_k'):
            values = {row.get(key) for row in scored}
            if len(values) == 1:
                result[key] = values.pop()
    invalid = report.get('status') in ('infrastructure_failed', 'infrastructure_error') or result.get('valid') is False
    score = report.get('score', result.get('score'))
    valid = not invalid and isinstance(score, (int, float)) and math.isfinite(score)
    cleanup = [report.get('cleanup_confirmed', report.get('development_cleanup_confirmed'))]
    if evaluation:cleanup.append(evaluation.get('cleanup_confirmed'))
    cleanup += [row.get('cleanup_confirmed') for row in case_rows]
    cleaned = False if False in cleanup else (True if all(v is True for v in cleanup) else None)
    return dict(schema_version='c3-result-summary-v1', task_id=task_id,
        status='scored' if valid else ('infrastructure_failed' if invalid else 'pending'),
        execution_status=report.get('status'), valid_score=valid, score=score if valid else None,
        success=result.get('success') if valid else None,
        failure_stage=report.get('failure_stage'),
        termination_reason=result.get('termination_reason'),
        control_ticks=result.get('control_ticks', result.get('tick')),
        reference_ticks=result.get('reference_ticks', 500 if valid and not result.get('scoring_id') else None),
        scoring_id=result.get('scoring_id'), exponent_k=result.get('exponent_k'), tau=result.get('tau'),
        completion_score=result.get('completion_score'), efficiency_score=result.get('efficiency_score'),
        cleanup_confirmed=cleaned,
        cases=[dict(case_id=row.get('id'), status=row.get('status'),
                    score=(row.get('result') or {}).get('score'),
                    control_ticks=(row.get('result') or {}).get('control_ticks'),
                    termination_reason=(row.get('result') or {}).get('termination_reason'),
                    cleanup_confirmed=row.get('cleanup_confirmed')) for row in case_rows])
