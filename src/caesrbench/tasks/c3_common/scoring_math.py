"""Pure C3 arithmetic. Task adapters own credit, success and action accounting.

No simulator imports; C=60 never implies G. Invalid infrastructure results must
be excluded by the caller, rather than represented as a valid failed task.
"""
import math


def efficiency_fraction(success, ticks, reference):
    if type(ticks) is not int or ticks < 0:
        raise ValueError('executed actions must be a non-negative integer')
    if type(reference) is not int or reference <= 0:
        raise ValueError('reference actions must be a positive integer')
    return min(1.0, reference / max(ticks, 1)) if success else 0.0


def components(completion, success, ticks, reference):
    if type(success) is not bool:
        raise ValueError('success must be a boolean supplied by the task judge')
    if type(completion) not in (int, float) or not math.isfinite(completion) or not 0 <= completion <= 60:
        raise ValueError('completion points must be finite and in [0, 60]')
    efficiency = 40.0 * efficiency_fraction(success, ticks, reference)
    return dict(score=completion + efficiency, completion_score=completion,
                success_score=0.0, efficiency_score=efficiency)

def checkpoint_score(credits,weights,ticks,reference,success,scoring_id):
    completion=sum(weights[k]*float(v) for k,v in credits.items())
    efficiency=40*efficiency_fraction(success,ticks,reference)
    return dict(score=completion+efficiency,completion_score=completion,progress=completion/60,
        success=bool(success),success_score=0.,efficiency_score=efficiency,reference_ticks=reference,
        exponent_k=1.,control_ticks=ticks,scoring_id=scoring_id,
        subgoals={k:dict(weight=weights[k]/60,credit=float(v),points=weights[k]*float(v)) for k,v in credits.items()})
