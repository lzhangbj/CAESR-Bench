"""Terminal predicates with explicit task weights and legacy-compatible defaults.

Current C3 adapters explicitly set success_bonus=0 and efficiency_max=40.
The 20+20 defaults below belong to supported historical profiles only.

score = 60*P + 20*G + 20*G*E
P = sum(w_j * p_j) / sum(w_j)      p_j: sub-goal j holds over the terminal window
G = 1 if every sub-goal holds      (fraction sub-goals must reach 1.0)
E = min(1, (R / max(N, 1))**k)     N: physically executed control ticks

A sub-goal is a predicate on the world state at termination, evaluated on every
control-boundary sample of the terminal window; it is never a historical event.
Boolean sub-goals must hold on every sample; fraction sub-goals take the minimum
over the window. A window with fewer samples than declared cannot award credit.

The .0 drawer tasks keep their own scorers (d7_scoring, d8_scoring, d9_scoring);
this module is for the .1-.5 proposals and does not alter frozen releases.
"""
from .scoring_math import efficiency_fraction
import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SubGoal:
    name: str
    weight: float
    fraction: bool = False
    description: str = ''

    def __post_init__(self):
        if not self.name or not isinstance(self.name, str):
            raise ValueError('sub-goal name required')
        if type(self.weight) not in (int, float) or not math.isfinite(self.weight) or self.weight <= 0:
            raise ValueError('sub-goal weight must be finite and positive: ' + self.name)


@dataclass(frozen=True)
class ScoringContract:
    scoring_id: str
    subgoals: tuple
    reference_ticks: int
    exponent_k: float
    control_dt_s: float
    window_samples: int
    completion_max: float = 60.0
    success_bonus: float = 20.0
    efficiency_max: float = 20.0
    reference_status: str = 'Set from the maintainer witness; not a proven physical lower bound'

    def __post_init__(self):
        if not self.scoring_id:
            raise ValueError('scoring_id required')
        names = [s.name for s in self.subgoals]
        if not 1 <= len(names) <= 8 or len(set(names)) != len(names):
            raise ValueError('between one and eight uniquely named sub-goals are required')
        if type(self.reference_ticks) is not int or self.reference_ticks <= 0:
            raise ValueError('reference_ticks must be a positive integer')
        if type(self.exponent_k) not in (int, float) or not math.isfinite(self.exponent_k) or self.exponent_k <= 0:
            raise ValueError('exponent_k must be finite and positive')
        if type(self.control_dt_s) not in (int, float) or not self.control_dt_s > 0:
            raise ValueError('control_dt_s must be positive')
        if type(self.window_samples) is not int or self.window_samples < 2:
            raise ValueError('window_samples must be an integer >= 2')
        for value in (self.completion_max, self.success_bonus, self.efficiency_max):
            if type(value) not in (int, float) or value < 0:
                raise ValueError('score component maxima must be non-negative')

    @property
    def total_weight(self):
        return float(sum(s.weight for s in self.subgoals))

    @property
    def window_seconds(self):
        return (self.window_samples - 1) * self.control_dt_s

    def subgoal(self, name):
        for s in self.subgoals:
            if s.name == name:
                return s
        raise KeyError(name)

    def metadata(self):
        return {
            'id': self.scoring_id,
            'formula': f'{self.completion_max:g}*P + {self.success_bonus:g}*G + {self.efficiency_max:g}*G*min(1,(R/max(N,1))**k); P = sum(w_j p_j)/sum(w_j); G = all sub-goals hold',
            'subgoals': [{'name': s.name, 'weight': s.weight, 'fraction': s.fraction, 'description': s.description}
                         for s in self.subgoals],
            'reference_ticks': self.reference_ticks, 'exponent_k': float(self.exponent_k),
            'control_dt_s': float(self.control_dt_s), 'window_samples': self.window_samples,
            'window_seconds': self.window_seconds,
            'completion_max': self.completion_max, 'success_bonus': self.success_bonus, 'efficiency_max': self.efficiency_max,
            'partial_max': self.completion_max, 'full_success_min': self.completion_max + self.success_bonus,
            'subgoal_role': 'Persistent terminal predicates evaluated over the terminal window; no historical credit',
            'collision_penalty_max': 0, 'collision_terminates_execution': False,
            'reference_status': self.reference_status,
        }


def terminal_window(samples, window_samples):
    """Return the last `window_samples` control-boundary samples (fewer if the log is shorter)."""
    samples = list(samples)
    if window_samples <= 0:
        raise ValueError('window_samples must be positive')
    return samples[-window_samples:]


def window_credit(contract, window):
    """Per-sub-goal credit p_j in [0,1] from a terminal window of per-sample predicate values.

    Each sample is a mapping {subgoal_name: bool} (or float in [0,1] for fraction sub-goals).
    A missing sample value is treated as not holding.
    """
    window = list(window)
    credit = {}
    short = len(window) < contract.window_samples
    for s in contract.subgoals:
        if short or not window:
            credit[s.name] = 0.0
            continue
        values = []
        for sample in window:
            v = sample.get(s.name, False) if hasattr(sample, 'get') else False
            if s.fraction:
                if type(v) is bool:
                    v = 1.0 if v else 0.0
                if type(v) not in (int, float) or not math.isfinite(v) or not 0.0 <= v <= 1.0:
                    raise ValueError('fraction sub-goal %r needs values in [0,1]' % s.name)
                values.append(float(v))
            else:
                if type(v) is not bool:
                    raise ValueError('boolean sub-goal %r needs bool samples' % s.name)
                values.append(1.0 if v else 0.0)
        credit[s.name] = min(values)
    return credit


def efficiency(contract, ticks):
    if type(ticks) is not int or ticks < 0:
        raise ValueError('executed ticks must be a non-negative integer')
    if contract.exponent_k == 1:
        return efficiency_fraction(True, ticks, contract.reference_ticks)
    if ticks <= contract.reference_ticks:
        return 1.0
    return (contract.reference_ticks / ticks) ** contract.exponent_k


def score(contract, credit, ticks):
    """Score one execution from per-sub-goal credit and the executed tick count."""
    for s in contract.subgoals:
        if s.name not in credit:
            raise ValueError('missing credit for sub-goal ' + s.name)
        v = credit[s.name]
        if type(v) not in (int, float) or not math.isfinite(v) or not 0.0 <= v <= 1.0:
            raise ValueError('credit for %r must be in [0,1]' % s.name)
    P = sum(s.weight * float(credit[s.name]) for s in contract.subgoals) / contract.total_weight
    G = all(float(credit[s.name]) >= 1.0 for s in contract.subgoals)
    E = efficiency(contract, ticks) if G else 0.0
    completion = contract.completion_max * P
    success = contract.success_bonus if G else 0.0
    eff = contract.efficiency_max * E
    total = completion + success + eff
    return {
        'score': total, 'completion_score': completion, 'success_score': success, 'efficiency_score': eff,
        'progress': P, 'success': G, 'efficiency': E, 'control_ticks': ticks,
        'subgoals': {s.name: {'weight': s.weight, 'credit': float(credit[s.name])} for s in contract.subgoals},
        'scoring_id': contract.scoring_id, 'reference_ticks': contract.reference_ticks,
        'exponent_k': float(contract.exponent_k),
    }


def score_window(contract, samples, ticks):
    """Convenience: terminal window from a per-sample predicate log, then score."""
    window = terminal_window(samples, contract.window_samples)
    return score(contract, window_credit(contract, window), ticks)


def mean_case_score(case_results):
    """D9 aggregate: arithmetic mean over all declared final cases; no case may be missing."""
    results = list(case_results)
    if not results:
        raise ValueError('no case results')
    for r in results:
        if r is None or 'score' not in r:
            raise ValueError('every declared case needs a valid score; infrastructure faults are not zeros')
    return sum(float(r['score']) for r in results) / len(results)
