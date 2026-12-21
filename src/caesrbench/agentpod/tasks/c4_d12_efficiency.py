"""D12 efficiency score, computed in the harness.

Form (the same efficiency form as category C3; it replaced the
earlier fast/slow endpoints): a reference action count R per task.

The frozen releases are not patched: their judge still writes, per hidden case, ``accuracy`` (0..1),
``score`` (= 100 x accuracy), ``actions``, ``resets`` and ``cost`` into ``eval/judge/report.json``
(``evaluation.judgment``), and the mean of the five case scores as the task score. The harness turns
that judgment into the official D12 score:

    case score = 100 x accuracy x (accuracy_weight + efficiency_weight x efficiency)
    efficiency = min(1, R / n), and 1 when n = 0
    task score = mean of the five case scores (``math.fsum`` / 5, as the release aggregates)

``n`` is the frozen judge's ``cost`` = ``actions + resets`` (release
``tasks/c4_common/field_evaluation/__init__.py`` ``score_case``: ``cost=actions+resets``); the targets
refuse resets today, so ``n`` equals ``actions``. Both counts are taken on the trusted target side.

Defined edge cases: ``n = 0`` -> efficiency 1 (the case score is then 100 x accuracy; such a case
has no observation, so its accuracy is about 0 anyway); ``n <= R`` -> 1; ``accuracy = 0``
(also every failed case: timeout, program error, invalid result, which the release already scores 0)
-> case score 0 whatever ``n``; ``actions``/``resets`` missing, not an int or negative, a ``cost``
that is not ``actions + resets``, a case ``score`` that is not ``100 x accuracy`` or a task score
that is not the release's mean -> :class:`EfficiencyError` (no silent default; the evaluation then
has no score). A judgment that is not ``completed`` or has no score passes through: no score.

The references live in the tracked table ``c4_d12_efficiency.json`` (``version``, weights, per task
``reference``), validated strictly by :func:`load_table`; ``table_sha256`` is the sha256 of the
table file's bytes and goes into the evidence (``eval/d12_scoring.json``) and the record note.
Re-tuning is offline: change the table (or pass another one with ``--table``) and recompute from the
stored judge reports, nothing is rerun:

    PYTHONPATH=src python3 -B -m caesrbench.agentpod.tasks.c4_d12_efficiency \\
        --rescore <attempt dir> [<attempt dir> ...] [--table T.json] [--json OUT.json]

prints per task the per-case accuracy, actions, efficiency, old and new case scores and the task
scores (never estimates or hidden values).

Selection (as ``c4_d12_cases``): ``efficiency`` (default) or ``accuracy`` (today's score, bit for bit),
from the argument, else ``$CAESRBENCH_C4_D12_SCORING``, else ``efficiency``; anything else is refused.
The reference numbers are harness-side only: never written into anything delivered to a Pod.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path

SCORING_ENV = 'CAESRBENCH_C4_D12_SCORING'
MODES = ('efficiency', 'accuracy')
DEFAULT_MODE = 'efficiency'
TABLE_FILE = Path(__file__).resolve().with_name('c4_d12_efficiency.json')
SCHEMA = 'caesrbench-agentpod/c4-d12-efficiency/2'
TASKS = tuple(f'D12.{i}' for i in range(1, 6))
CASES = 5
EVIDENCE_NAME = 'd12_scoring.json'
EVIDENCE_SCHEMA = 'caesrbench-agentpod/c4-d12-scoring/1'
REPORT_MAX_BYTES = 64 << 20
TABLE_MAX_BYTES = 1 << 16
_TABLE_KEYS = {'schema', 'version', 'accuracy_weight', 'efficiency_weight', 'measure', 'tasks'}


class EfficiencyError(ValueError):
    """A table or judgment the efficiency score cannot be computed from."""


def scoring_setting(mode: str | None = None) -> str:
    value = mode if mode is not None else (os.environ.get(SCORING_ENV) or DEFAULT_MODE)
    if value not in MODES:
        raise ValueError(f'D12 scoring {value!r}: must be one of {MODES}')
    return value


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _read_bounded(path: Path, limit: int) -> bytes:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise EfficiencyError(f'{path}: not a regular file')
    with path.open('rb') as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise EfficiencyError(f'{path}: larger than {limit} bytes')
    return data


def validate_table(data) -> dict:
    """The table as a dict, or :class:`EfficiencyError` naming what is wrong."""
    if not isinstance(data, dict):
        raise EfficiencyError('table: not a JSON object')
    if set(data) != _TABLE_KEYS:
        raise EfficiencyError(f'table: keys must be exactly {sorted(_TABLE_KEYS)}, got {sorted(data)}')
    if data['schema'] != SCHEMA:
        raise EfficiencyError(f'table: unknown schema {data["schema"]!r}')
    if not isinstance(data['version'], str) or not data['version'].strip():
        raise EfficiencyError('table: version must be a non-empty string')
    if data['measure'] != 'cost':
        raise EfficiencyError("table: measure must be 'cost' (actions + resets, the frozen judge's cost)")
    wa, we = data['accuracy_weight'], data['efficiency_weight']
    if not (_num(wa) and _num(we) and 0 <= wa <= 1 and 0 <= we <= 1):
        raise EfficiencyError('table: weights must be finite numbers in [0, 1]')
    if abs(math.fsum((wa, we)) - 1.0) > 1e-12:
        raise EfficiencyError('table: accuracy_weight + efficiency_weight must be 1')
    tasks = data['tasks']
    if not isinstance(tasks, dict) or set(tasks) != set(TASKS):
        raise EfficiencyError(f'table: tasks must be exactly {list(TASKS)}')
    for t in TASKS:
        row = tasks[t]
        if not isinstance(row, dict) or set(row) != {'reference'}:
            raise EfficiencyError(f'table: {t} must have exactly reference')
        if not (_int(row['reference']) and row['reference'] > 0):
            raise EfficiencyError(f'table: {t} needs a positive integer reference')
    return data


def load_table(path=None) -> dict:
    """The validated table plus ``sha256`` (of the file bytes) and ``path``."""
    path = Path(path) if path is not None else TABLE_FILE
    raw = _read_bounded(path, TABLE_MAX_BYTES)
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise EfficiencyError(f'table {path}: not JSON: {exc}') from None
    table = dict(validate_table(data))
    table['sha256'] = hashlib.sha256(raw).hexdigest()
    table['path'] = str(path)
    return table


def table_sha256(path=None) -> str:
    return load_table(path)['sha256']


def _table(table) -> dict:
    return load_table() if table is None else table


def efficiency(task: str, actions, table=None) -> float:
    """``min(1, R / actions)``, 1 for 0 actions; ``actions`` (the cost) must be a non-negative int."""
    table = _table(table)
    if task not in table['tasks']:
        raise EfficiencyError(f'{task}: not a D12 task')
    if not _int(actions) or actions < 0:
        raise EfficiencyError(f'{task}: actions {actions!r} must be a non-negative integer')
    ref = table['tasks'][task]['reference']
    if actions <= ref:                  # includes actions == 0
        return 1.0
    return ref / actions


def case_score(task: str, accuracy, actions, table=None, *, resets: int = 0) -> float:
    """100 x accuracy x (wa + we x efficiency(actions + resets))."""
    table = _table(table)
    if not _num(accuracy) or not 0 <= accuracy <= 1:
        raise EfficiencyError(f'{task}: accuracy {accuracy!r} must be a finite number in [0, 1]')
    if not _int(resets) or resets < 0:
        raise EfficiencyError(f'{task}: resets {resets!r} must be a non-negative integer')
    if not _int(actions) or actions < 0:
        raise EfficiencyError(f'{task}: actions {actions!r} must be a non-negative integer')
    eff = efficiency(task, actions + resets, table)
    return 100 * accuracy * (table['accuracy_weight'] + table['efficiency_weight'] * eff)


def apply(task: str, judgment, table=None) -> dict:
    """The release's judgment (``report.json`` ``evaluation.judgment``) -> the harness score.

    Returns ``{task_id, formula, table_sha256, weights, status, accuracy_only_score, score, cases}``;
    each case row has ``case_id``, ``status``, ``accuracy``, ``accuracy_score`` (the release's case
    score), ``actions``, ``resets``, ``cost``, ``efficiency`` and ``score``. Nothing else of the
    judgment (no estimates, no truth) is copied."""
    table = _table(table)
    if task not in TASKS:
        raise EfficiencyError(f'{task}: not a D12 task')
    if not isinstance(judgment, dict):
        raise EfficiencyError(f'{task}: judgment is not an object')
    out = {'schema': EVIDENCE_SCHEMA, 'task_id': task, 'formula': table['version'],
           'table_sha256': table['sha256'], 'measure': table['measure'],
           'weights': {'accuracy': table['accuracy_weight'], 'efficiency': table['efficiency_weight']},
           'status': judgment.get('status'), 'accuracy_only_score': judgment.get('score'),
           'score': None, 'cases': []}
    if judgment.get('status') != 'completed' or judgment.get('score') is None:
        return out                                     # pass through: no score, as the release
    base = judgment['score']
    if not _num(base) or not 0 <= base <= 100:
        raise EfficiencyError(f'{task}: judgment score {base!r} is not a number in [0, 100]')
    cases = judgment.get('cases')
    if not isinstance(cases, list) or len(cases) != CASES:
        raise EfficiencyError(f'{task}: judgment must have exactly {CASES} cases')
    ids = [c.get('case_id') if isinstance(c, dict) else None for c in cases]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != CASES:
        raise EfficiencyError(f'{task}: judgment cases need distinct case ids')
    rows = []
    for c in cases:
        cid = c['case_id']
        acc, old = c.get('accuracy'), c.get('score')
        actions, resets = c.get('actions'), c.get('resets')
        for name, v in (('actions', actions), ('resets', resets)):
            if not _int(v) or v < 0:
                raise EfficiencyError(f'{task} {cid}: {name} {v!r} must be a non-negative integer')
        if 'cost' in c and c['cost'] != actions + resets:
            raise EfficiencyError(f'{task} {cid}: cost {c["cost"]!r} is not actions + resets')
        if not _num(acc) or not 0 <= acc <= 1:
            raise EfficiencyError(f'{task} {cid}: accuracy {acc!r} must be a finite number in [0, 1]')
        if not _num(old) or old != 100 * acc:
            raise EfficiencyError(f'{task} {cid}: case score {old!r} is not 100 x accuracy')
        eff = efficiency(task, actions + resets, table)
        rows.append({'case_id': cid, 'status': c.get('status'), 'accuracy': acc, 'accuracy_score': old,
                     'actions': actions, 'resets': resets, 'cost': actions + resets, 'efficiency': eff,
                     'score': case_score(task, acc, actions, table, resets=resets)})
    if math.fsum(r['accuracy_score'] for r in rows) / CASES != base:
        raise EfficiencyError(f'{task}: judgment score is not the mean of its case scores')
    out.update(cases=rows, score=math.fsum(r['score'] for r in rows) / CASES)
    return out


def judgment_of_report(report_path) -> tuple[str, dict]:
    """(task id, ``evaluation.judgment``) of a judge ``report.json`` (bounded read, no links)."""
    raw = _read_bounded(Path(report_path), REPORT_MAX_BYTES)
    try:
        rep = json.loads(raw)
    except ValueError as exc:
        raise EfficiencyError(f'{report_path}: not JSON: {exc}') from None
    if not isinstance(rep, dict):
        raise EfficiencyError(f'{report_path}: not an object')
    judgment = (rep.get('evaluation') or {}).get('judgment')
    if not isinstance(judgment, dict):
        raise EfficiencyError(f'{report_path}: no evaluation.judgment')
    return rep.get('task_id'), judgment


def apply_report(task: str, report_path, table=None, *, expect_score=None) -> dict:
    """:func:`apply` to a judge report; ``expect_score`` (the score the judge call returned) must be
    the report's judgment score."""
    rtask, judgment = judgment_of_report(report_path)
    if rtask != task:
        raise EfficiencyError(f'{report_path}: task {rtask!r}, expected {task!r}')
    if expect_score is not None and judgment.get('score') != expect_score:
        raise EfficiencyError(f'{report_path}: judgment score differs from the judge call\'s')
    return apply(task, judgment, table)


def note_clause(formula: str, sha: str, accuracy_only_score) -> str:
    """The record note's clause (no reference numbers)."""
    return f'scoring: {formula} (table {sha[:12]}); accuracy-only score {float(accuracy_only_score):.2f}'


# --------------------------------------------------------------------------- offline recompute
def _report_of(path: Path) -> Path:
    """An attempt directory (its ``attempt.json`` ``eval_dir``, else ``eval``) or an evaluation directory."""
    path = Path(path)
    if (path / 'judge' / 'report.json').is_file():
        return path / 'judge' / 'report.json'
    name = 'eval'
    a = path / 'attempt.json'
    if a.is_file() and not a.is_symlink():
        ev = (json.loads(_read_bounded(a, REPORT_MAX_BYTES)) or {}).get('eval_dir')
        if isinstance(ev, str) and ev:
            name = Path(ev).name
    return path / name / 'judge' / 'report.json'


def rescore(paths, table=None) -> dict:
    """Recompute from stored judge reports; nothing is run. Returns a summary without estimates."""
    table = _table(table)
    rows = []
    for p in paths:
        report = _report_of(Path(p))
        task, judgment = judgment_of_report(report)
        if task not in TASKS:
            raise EfficiencyError(f'{report}: not a D12 report ({task!r})')
        res = apply(task, judgment, table)
        rows.append({'path': str(report), **res})
    return {'formula': table['version'], 'table_sha256': table['sha256'], 'table_path': table['path'],
            'results': rows}


def format_summary(summary: dict) -> str:
    out = [f'formula {summary["formula"]}  table {summary["table_sha256"][:12]}  ({summary["table_path"]})']
    for r in summary['results']:
        out.append(f'\n{r["task_id"]}  {r["path"]}')
        if r['score'] is None:
            out.append(f'  judgment status {r["status"]}: no score')
            continue
        out.append(f'  {"case":<16} {"status":<12} {"accuracy":>9} {"actions":>7} {"resets":>6} '
                   f'{"eff":>6} {"old":>8} {"new":>8}')
        for c in r['cases']:
            out.append(f'  {c["case_id"]:<16} {str(c["status"]):<12} {c["accuracy"]:>9.4f} {c["actions"]:>7d} '
                       f'{c["resets"]:>6d} {c["efficiency"]:>6.3f} {c["accuracy_score"]:>8.2f} {c["score"]:>8.2f}')
        out.append(f'  task score: accuracy-only {r["accuracy_only_score"]:.4f}  ->  efficiency {r["score"]:.4f}')
    return '\n'.join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Recompute D12 efficiency scores from stored judge reports.')
    ap.add_argument('--rescore', nargs='+', required=True, metavar='DIR',
                    help='attempt directories (or evaluation directories with judge/report.json)')
    ap.add_argument('--table', type=Path, help='another efficiency table (default: the tracked one)')
    ap.add_argument('--json', type=Path, help='also write the summary (no estimates) to this file')
    args = ap.parse_args(argv)
    try:
        summary = rescore(args.rescore, load_table(args.table))
    except (EfficiencyError, OSError, ValueError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 2
    print(format_summary(summary))
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
