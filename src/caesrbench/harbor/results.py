"""Task-level result gates; no scoring algorithm or benchmark-wide mean.

Callers supply trusted reports and the complete expected case set from their
TaskBinding. This module validates those reports; it does not authenticate their
origin, grant scientific qualification, or turn incomplete trials into zeroes.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
import math
from typing import Iterable, Mapping

from .schema import ContractError, canonical_bytes

CASE_STATUSES = frozenset({'evaluated', 'task_failed', 'invalid_submission',
                          'no_submission', 'agent_error', 'infrastructure_error',
                          'cancelled', 'incomplete'})
SCORABLE_STATUSES = frozenset({'evaluated', 'task_failed'})
PUBLIC_FIELDS = frozenset({'task_id', 'status', 'coverage', 'cleanup_confirmed', 'scores'})


def _name(value, field):
    if not isinstance(value, str) or not value:
        raise ContractError(f'{field} must be a nonempty string')
    return value


def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f'{field} must be a finite number')
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ContractError(f'{field} must be a finite number')
    return value


def _freeze(value):
    try:
        return canonical_bytes(value).decode()
    except (ValueError, TypeError, OverflowError) as exc:
        raise ContractError('Result evidence must be finite JSON data') from exc


@dataclass(frozen=True)
class CaseReport:
    """Immutable trusted report snapshot. `task_failed` means a scored task outcome.

    Infrastructure errors must never be labeled task_failed. A task contract can
    express valid task failure as a zero or partial score, retaining its native
    status in raw_report. Missing metrics use null, never a fabricated zero.
    """
    _json: str

    @classmethod
    def from_dict(cls, value: dict) -> CaseReport:
        if not isinstance(value, dict):
            raise ContractError('Case report must be an object')
        for field in ('task_id', 'case_id'):
            _name(value.get(field), field)
        if value.get('status') not in CASE_STATUSES:
            raise ContractError('Unknown case status')
        if 'cleanup_confirmed' not in value or value['cleanup_confirmed'] not in (True, False, None):
            raise ContractError('Explicit cleanup_confirmed bool or null required')
        if value['cleanup_confirmed'] is not None and type(value['cleanup_confirmed']) is not bool:
            raise ContractError('cleanup_confirmed must be bool or null')
        if not isinstance(value.get('scores'), dict):
            raise ContractError('Explicit scores mapping required')
        for metric, score in value['scores'].items():
            _name(metric, 'metric')
            if not isinstance(score, dict) or 'value' not in score:
                raise ContractError('Each score requires value and unit')
            _name(score.get('unit'), 'score unit')
            if score['value'] is not None:
                _number(score['value'], metric)
        if not isinstance(value.get('raw_report'), dict) or not isinstance(value.get('evidence'), list):
            raise ContractError('Explicit raw_report object and evidence list required')
        return cls(_freeze(value))

    @property
    def data(self) -> dict:
        return json.loads(self._json)


@dataclass(frozen=True)
class EvaluationResult:
    """Authoritative evidence is private by default; public output is opt-in."""
    _json: str

    @property
    def data(self) -> dict:
        return json.loads(self._json)

    @property
    def score_eligible(self) -> bool:
        return self.data['score_eligible']

    def reward(self, *, allowed_metrics: Iterable[str]) -> dict[str, float]:
        """Only explicitly permitted aggregated metrics become Harbor rewards."""
        data = self.data
        permitted = set(allowed_metrics)
        if not data['score_eligible']:
            return {}
        return {name: score['value'] for name, score in data['scores'].items() if name in permitted}

    def public_report(self, *, allowed_fields: Iterable[str] = (),
                      allowed_metrics: Iterable[str] = ()) -> dict:
        """Safe field-level projection; raw/evidence/case identities cannot leak.

        Scores need both the 'scores' field and an explicit metric whitelist.
        Full case identifiers and failure details remain in the trusted report.
        """
        fields = set(allowed_fields)
        if not fields <= PUBLIC_FIELDS:
            raise ContractError('Unsupported public field; raw reports and evidence are private')
        data = self.data
        safe = {key: data[key] for key in ('task_id', 'status', 'cleanup_confirmed')}
        safe['coverage'] = {key: data['coverage'][key] for key in
                            ('expected_count', 'received_count', 'completed_count', 'complete')}
        permitted = set(allowed_metrics)
        safe['scores'] = {name: value for name, value in data['scores'].items()
                          if name in permitted and data['score_eligible']}
        return {key: safe[key] for key in sorted(fields)}


def gate_cases(*, task_id: str, expected_case_ids: Iterable[str],
               reports: Iterable[CaseReport]) -> EvaluationResult:
    """Require exact case coverage, scorable outcomes and confirmed cleanup.

    No scores are computed here. Missing/extra/duplicate reports remain visible
    in the authoritative result and make it ineligible for primary rewards.
    """
    _name(task_id, 'task_id')
    if isinstance(expected_case_ids, (str, bytes)):
        raise ContractError('expected_case_ids must be a case collection')
    expected = list(expected_case_ids)
    for case in expected:
        _name(case, 'expected case ID')
    if not expected or len(expected) != len(set(expected)):
        raise ContractError('Expected case set must be nonempty and unique')
    rows = []
    for report in reports:
        if not isinstance(report, CaseReport):
            raise ContractError('Reports must be validated CaseReport instances')
        # Revalidate even if callers bypassed the factory constructor.
        rows.append(CaseReport.from_dict(report.data).data)
    counts = Counter(row['case_id'] for row in rows)
    missing = sorted(set(expected) - counts.keys())
    extra = sorted(counts.keys() - set(expected))
    duplicates = sorted(case for case, count in counts.items() if count != 1)
    issues = []
    for code, cases in [('missing_cases', missing), ('extra_cases', extra), ('duplicate_cases', duplicates)]:
        if cases:
            issues.append({'code': code, 'case_ids': cases})
    for row in rows:
        if row['task_id'] != task_id:
            issues.append({'code': 'task_identity_mismatch', 'case_id': row['case_id']})
        if row['status'] not in SCORABLE_STATUSES:
            issues.append({'code': 'unscorable_case_status', 'case_id': row['case_id'], 'status': row['status']})
        if row['cleanup_confirmed'] is not True:
            issues.append({'code': 'cleanup_unconfirmed', 'case_id': row['case_id']})
    complete = not (missing or extra or duplicates)
    completed = sum(counts[case] == 1 and any(row['case_id'] == case and row['task_id'] == task_id
                    and row['status'] in SCORABLE_STATUSES for row in rows) for case in expected)
    data = {'schema_version': 'harbor-evaluation-result-v1', 'task_id': task_id,
            'status': 'evaluated' if not issues else 'incomplete', 'score_eligible': not issues,
            'cleanup_confirmed': bool(rows) and all(row['cleanup_confirmed'] is True for row in rows),
            'coverage': {'expected_case_ids': expected, 'expected_count': len(expected),
                         'received_count': len(rows), 'completed_count': completed,
                         'missing': missing, 'extra': extra, 'duplicates': duplicates, 'complete': complete},
            'cases': rows, 'issues': issues, 'scores': {}, 'aggregation': None,
            'qualification': 'not_assessed_by_result_gate'}
    return EvaluationResult(_freeze(data))


def single_case_result(*, task_id: str, case_id: str, reports: Iterable[CaseReport],
                       metric: str) -> EvaluationResult:
    """Expose a task's original single-case score without inventing an average."""
    _name(metric, 'metric')
    data = gate_cases(task_id=task_id, expected_case_ids=[case_id], reports=reports).data
    if data['score_eligible']:
        score = data['cases'][0]['scores'].get(metric)
        if score is None or score['value'] is None:
            data['issues'].append({'code': 'missing_metric', 'case_id': case_id, 'metric': metric})
        else:
            data['scores'][metric] = score
    data['score_eligible'] = not data['issues']
    data['status'] = 'evaluated' if data['score_eligible'] else 'incomplete'
    data['aggregation'] = {'operation': 'single_case_passthrough', 'metric': metric}
    return EvaluationResult(_freeze(data))


def weighted_aggregate(*, task_id: str, expected_case_ids: Iterable[str],
                       reports: Iterable[CaseReport], metric: str,
                       weights: Mapping[str, float]) -> EvaluationResult:
    """Explicit task-level weighted mean; original unit and native reports retained.

    Positive finite weights must cover every expected case exactly. The caller
    must choose this operation from the task contract; no default aggregation or
    global cross-task score exists. Bad reports suppress scores rather than being
    omitted from the denominator. Bad aggregation configuration raises an error.
    """
    _name(metric, 'metric')
    result = gate_cases(task_id=task_id, expected_case_ids=expected_case_ids, reports=reports)
    data = result.data
    expected = data['coverage']['expected_case_ids']
    if not isinstance(weights, Mapping) or set(weights) != set(expected):
        raise ContractError('Weights must match the complete expected case set')
    for case, weight in weights.items():
        if _number(weight, f'weight {case}') <= 0:
            raise ContractError('Every case weight must be positive; zero cannot hide missing cases')
    # Scale before summing to avoid overflow for valid, very large weights.
    scale = max(weights.values())
    scaled = {case: float(weights[case] / scale) for case in expected}
    if any(weight == 0 for weight in scaled.values()):
        raise ContractError('Weights have an unrepresentable dynamic range')
    total = math.fsum(scaled.values())
    data['aggregation'] = {'operation': 'task_weighted_mean', 'metric': metric, 'weights': dict(weights)}
    if data['score_eligible']:
        values, units = {}, set()
        for row in data['cases']:
            score = row['scores'].get(metric)
            if score is None or score['value'] is None:
                data['issues'].append({'code': 'missing_metric', 'case_id': row['case_id'], 'metric': metric})
            else:
                values[row['case_id']] = score['value']
                units.add(score['unit'])
        if len(units) > 1:
            data['issues'].append({'code': 'metric_unit_mismatch', 'metric': metric})
        if not data['issues']:
            # Normalize scores too: a weighted average of finite values should
            # remain finite, even if summing the raw values would overflow.
            magnitude = max(abs(v) for v in values.values()) or 1
            value = math.fsum((values[case] / magnitude) * (scaled[case] / total) for case in expected) * magnitude
            _number(value, 'aggregated score')
            data['scores'][metric] = {'value': value, 'unit': next(iter(units))}
    data['score_eligible'] = not data['issues']
    data['status'] = 'evaluated' if data['score_eligible'] else 'incomplete'
    return EvaluationResult(_freeze(data))
