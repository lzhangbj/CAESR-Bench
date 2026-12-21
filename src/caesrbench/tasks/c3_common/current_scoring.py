"""Current C3 efficiency references; trusted configuration, never copy to public.

R is an efficiency normalization, not an action cap or a proved shortest solve.
D7.2's value is deliberately absent from its public contract.
"""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class ScoringScale:
    reference_ticks: int
    public_reference: bool = True
    completion_max: float = 60.0
    efficiency_max: float = 40.0


SCALES = MappingProxyType({
    'D7.1': ScoringScale(5000), 'D7.2': ScoringScale(500, False),
    'D7.3': ScoringScale(800), 'D7.4': ScoringScale(1000), 'D7.5': ScoringScale(600),
    'D8.1': ScoringScale(1000), 'D8.2': ScoringScale(300), 'D8.3': ScoringScale(1000),
    'D8.4': ScoringScale(1000), 'D8.5': ScoringScale(800),
    'D9.1': ScoringScale(400), 'D9.2': ScoringScale(500), 'D9.3': ScoringScale(300),
    'D9.4': ScoringScale(1000), 'D9.5': ScoringScale(500),
})


def reference_ticks(task_id):
    return SCALES[task_id].reference_ticks


def public_scoring(task_id, metadata):
    """Project current scale into task-owned predicate/window metadata."""
    result = dict(metadata)
    scale = SCALES[task_id]
    result.update(completion_max=scale.completion_max, success_bonus=0., efficiency_max=scale.efficiency_max)
    if scale.public_reference:
        result['reference_ticks'] = scale.reference_ticks
        result['formula'] = 'C + 40*G*min(1,R/max(N,1)); C is task-defined completion points in [0,60]'
    else:result.pop('reference_ticks', None)
    return result


def final_action_limit(task_id):
    """Maintainer policy: twenty efficiency-reference action counts."""
    if not task_id.startswith(('D8.', 'D9.')):
        raise ValueError('Only D8/D9 have final action caps')
    return 20 * reference_ticks(task_id)
