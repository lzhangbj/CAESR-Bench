"""Agent-facing scoring rules, separate from trusted numerical evaluation."""
from functools import wraps
import json
import re

OBJECTIVE = (
    'Completing checkpoints earns partial credit. Aim to complete the entire task '
    'within the available time using as few control actions as possible. '
    'Additional efficiency reward requires full success. Waiting, recovery and '
    'holding actions count; batching does not reduce the action count.'
)

PRIVATE_FIELDS = frozenset((
    'formula', 'reference_ticks', 'reference_ticks_candidate', 'reference_status',
    'reference_basis', 'exponent_k', 'completion_max', 'efficiency_max',
    'success_bonus', 'partial_max', 'full_success_min', 'checkpoint_points',
    'weights', 'points', 'weight', 'scoring_id', 'completion_score',
    'completion_delta', 'score', 'score_delta', 'efficiency_score',
    'success_score', 'progress',
))


def checkpoint_states(value):
    """Expose predicate credit only, never its weight or weighted progress."""
    return {name: {'credit': goal['credit']}
            for name, goal in value.items()
            if isinstance(goal, dict) and type(goal.get('credit')) in (bool, int, float)}


def specification(value):
    """Project task-owned rule metadata without changing the internal scorer.

    Called only on public rule specifications, never on physical robot exports:
    a robot's weight is public mechanics, a checkpoint's weight is private.
    """
    if isinstance(value, list):
        return [specification(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        if key in PRIVATE_FIELDS:
            continue
        if key == 'scoring' and isinstance(item, dict):
            # Keep physical predicates/windows; omit IDs whose names encode R.
            rules = {k: v for k, v in item.items() if k not in PRIVATE_FIELDS
                     and k not in ('id', 'status', 'disclosure')}
            out[key] = specification(rules)
            out[key].update(objective=OBJECTIVE,
                disclosure='Numerical scoring formulas, weights, reference scales and scores are not disclosed.')
        else:
            out[key] = specification(item)
    return out


def public_specification(function):
    @wraps(function)
    def projected(*args, **kwargs):
        return specification(function(*args, **kwargs))
    return projected


def audit_public_file(path):
    """Reject numeric scoring disclosures in any generated public text asset."""
    text = path.read_text(errors='replace')
    patterns = (
        r'\bR\s*=\s*\d', r'\br\d{3,}\b', r'-r\d{3,}',
        r'\b(?:Score|S)\s*=\s*(?:\d|C\s*\+)',
        r'\b\d+(?:\.\d+)?\s+(?:completion |efficiency )?points\b',
        r'(?<![\d.])[1-9]\d*\s*分(?!钟|支|别)', r'\b(?:reference_ticks|exponent_k)\b',
        r'\b20\s*\*\s*R\b',
    )
    for pattern in patterns:
        if re.search(pattern, text, re.I):
            raise ValueError(f'Numerical scoring disclosure in {path}: {pattern}')
    if path.name in ('scene.json', 'task.json', 'goal.json', 'contract.json', 'interface.json'):
        def check(value):
            if isinstance(value, dict):
                found = set(value) & PRIVATE_FIELDS
                if found:raise ValueError(f'Private scoring fields in {path}: {sorted(found)}')
                for item in value.values():check(item)
            elif isinstance(value, list):
                for item in value:check(item)
        check(json.loads(text))
