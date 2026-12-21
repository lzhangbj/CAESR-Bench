"""C3 reference step counts in the harness.

The C3 score (D7, D8, D9; 15 tasks) is completion (0..60) plus efficiency; the efficiency part,
given only when the run fully succeeds (``success``), is ``40 x min(1, R / N)`` with ``N`` the
episode's control steps (``control_ticks``) and ``R`` the reference step count. The frozen
simulators keep their own ``R`` (``tasks/c3_common/current_scoring.py`` ``SCALES``, mirrored here as
:data:`SIMULATOR_REFERENCE`) and write a score computed with it. The frozen images, the public
directories and the task texts are not changed (the agent never sees ``R``); the harness re-scores
from the stored results with a tracked table: by default ``c3_reference_steps_v2.json``
(``c3-reference-steps-v2``, :data:`TABLE_FILE`); ``c3_reference_steps.json`` (``c3-reference-steps-v1``,
:data:`TABLE_FILE_V1`) is kept byte for byte so that records scored with it can be reproduced. A
table is selected by path or by version name (:data:`TABLE_VERSIONS`, :func:`resolve_table`):

    case score = completion_score + (40 x min(1, R / max(N, 1)) if success else 0)
    task score = mean of the case scores (D7, D8: one case; D9: the three hidden cases, summed in
                 ``scored_cases`` order and divided by their count, exactly as
                 ``c3_policy_eval.aggregate_cases`` -> ``policy_runner.aggregate`` ->
                 ``subgoal_scoring.mean_case_score``)

Where the three quantities come from (read only; ``eval_dir`` is the evaluation directory that
holds ``evaluation.json``, ``eval/`` or ``eval-<n>/`` of an attempt):

* **D7** (online episode): ``eval_dir/evaluation.json`` (``c3_online.OnlineC3Evaluation.evaluate``:
  ``ok``, ``score``, ``success``, ``control_ticks``, ``source.world_result_sha256``) and the
  simulator's ``<attempt>/dev/simulator/world-result.json`` (the file the evaluation re-checked;
  its sha256 must equal ``source.world_result_sha256``): ``completion_score``, ``efficiency_score``,
  ``score``, ``success``, ``control_ticks``; ``score``, ``success`` and ``control_ticks`` must equal
  those of ``evaluation.json``. Case id ``episode``.
* **D8** (offline replay): ``eval_dir/replay.json`` ``result`` (the trusted replay report, whose
  ``score`` ``evaluate_c3_replay`` puts into ``evaluation.json``): ``completion_score``,
  ``efficiency_score``, ``score``, ``success``, ``control_ticks``; ``evaluation.json`` ``score`` and
  its ``result`` copy must equal them. Case id ``replay``.
* **D9** (policy on three hidden cases): ``eval_dir/aggregate.json`` ``cases`` rows of the hidden
  cases (``scored_cases``), which are ``case_result`` of the **host re-checked** terminal
  (``c3_policy_eval.check_case``: a policy fault that disqualifies success sets ``success`` false,
  ``efficiency_score`` 0 and ``score`` = ``completion_score``), so the re-scoring starts from the row
  after the host re-check, not from the raw ``cases/<case>/world-result.json``. The row must agree
  with ``evaluation.json`` ``cases.<case>.check`` (``scored``, ``score``, ``success``);
  ``aggregate.json`` ``score`` must equal ``evaluation.json`` ``score`` and the mean of the rows.
  Only the case id, ``completion_score``, ``success``, ``control_ticks`` and the scores are read
  into the result; nothing else of a hidden case is copied.

Reconciliation with the simulator (every case; a mismatch raises :class:`ReferenceStepsError`, the
cell gets no score, no default): ``score == completion_score + efficiency_score`` (1e-6); not
``success`` -> ``efficiency_score == 0``; ``success`` -> ``efficiency_score == 40 x min(1, R_sim /
max(N, 1))`` (1e-6) with ``R_sim`` from :data:`SIMULATOR_REFERENCE`. A D9 case the host re-check
changed (``fault_disqualified``) only has to be self-consistent (the first two rules). This shows
that the completion score, success flag and step count read are the ones the simulator scored.

Evidence: ``c3_scoring.json`` (:func:`scoring_document`) next to ``evaluation.json``; the record
note gains ``reference steps: <version> sha256:<12 hex>; simulator score <x.xxxx>``.

Selection (as D12): ``reference-table`` (default) or ``simulator`` (today's score bit for bit: the
table is not read, no ``c3_scoring.json``, the note unchanged), from the argument, else
``$CAESRBENCH_C3_SCORING``, else ``reference-table``; anything else is refused.

Offline (reads evidence only; writes only the ``--json`` file):

    PYTHONPATH=src python3 -B -m caesrbench.agentpod.tasks.c3_reference_steps \\
        --rescore <attempt dir> [<attempt dir> ...] [--table T.json|VERSION] [--json OUT.json]

``--table`` takes a path or a version name (``c3-reference-steps-v1`` reproduces the records scored
with v1; default: :data:`TABLE_FILE`, v2).

An attempt directory is resolved to its latest evaluation directory (the highest ``eval-<n>``,
else ``eval``); an evaluation directory may be given directly. The task comes from the attempt's
``official.json`` ``task`` (else ``evaluation.json`` ``task``). A cell that fails reconciliation is
reported and the command exits 1 after computing the others.

The table and this module are harness-side only: never delivered to an agent, simulator or
evaluation Pod.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

SCORING_ENV = 'CAESRBENCH_C3_SCORING'
MODES = ('reference-table', 'simulator')
DEFAULT_MODE = 'reference-table'
# The default table (v2: D9.3 150, D8.3 800) and v1, kept
# unchanged (file name and bytes) to reproduce the records scored with it.
TABLE_FILE_V1 = Path(__file__).resolve().with_name('c3_reference_steps.json')
TABLE_FILE_V2 = Path(__file__).resolve().with_name('c3_reference_steps_v2.json')
TABLE_FILE = TABLE_FILE_V2
TABLE_VERSIONS = {'c3-reference-steps-v1': TABLE_FILE_V1, 'c3-reference-steps-v2': TABLE_FILE_V2}
SCHEMA = 'caesrbench-agentpod/c3-reference-steps/1'
EVIDENCE_NAME = 'c3_scoring.json'
EVIDENCE_SCHEMA = 'caesrbench-agentpod/c3-scoring/1'
TASKS = tuple([f'D7.{i}' for i in range(1, 6)] + [f'D8.{i}' for i in range(1, 6)]
              + [f'D9.{i}' for i in range(1, 6)])
COMPLETION_MAX = 60
EFFICIENCY_MAX = 40
TABLE_MAX_BYTES = 1 << 16
REPORT_MAX_BYTES = 64 << 20
_TABLE_KEYS = {'schema', 'version', 'note', 'completion_max', 'efficiency_max', 'tasks'}
TOL_RECONCILE = 1e-6
TOL_SUCCESS = 1e-9

# R of the frozen simulators (tasks/c3_common/current_scoring.py SCALES; a unit test compares them).
# Used only to reconcile the simulator's own efficiency score; never a score of ours.
SIMULATOR_REFERENCE = {
    'D7.1': 5000, 'D7.2': 500, 'D7.3': 800, 'D7.4': 1000, 'D7.5': 600,
    'D8.1': 1000, 'D8.2': 300, 'D8.3': 1000, 'D8.4': 1000, 'D8.5': 800,
    'D9.1': 400, 'D9.2': 500, 'D9.3': 300, 'D9.4': 1000, 'D9.5': 500,
}


class ReferenceStepsError(ValueError):
    """A table or evidence the reference-step score cannot be computed from."""


def scoring_setting(mode: str | None = None) -> str:
    value = mode if mode is not None else (os.environ.get(SCORING_ENV) or DEFAULT_MODE)
    if value not in MODES:
        raise ValueError(f'C3 scoring {value!r}: must be one of {MODES}')
    return value


def family(task: str) -> str:
    return str(task).split('.')[0]


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _read_bounded(path: Path, limit: int) -> bytes:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ReferenceStepsError(f'{path}: not a regular file')
    with path.open('rb') as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ReferenceStepsError(f'{path}: larger than {limit} bytes')
    return data


def _read_json(path: Path, limit: int = REPORT_MAX_BYTES):
    raw = _read_bounded(path, limit)
    try:
        return json.loads(raw), raw
    except ValueError as exc:
        raise ReferenceStepsError(f'{path}: not JSON: {exc}') from None


# --------------------------------------------------------------------------- table
def validate_table(data) -> dict:
    """The table as a dict, or :class:`ReferenceStepsError` naming what is wrong."""
    if not isinstance(data, dict):
        raise ReferenceStepsError('table: not a JSON object')
    if set(data) != _TABLE_KEYS:
        raise ReferenceStepsError(f'table: keys must be exactly {sorted(_TABLE_KEYS)}, got {sorted(data)}')
    if data['schema'] != SCHEMA:
        raise ReferenceStepsError(f'table: unknown schema {data["schema"]!r}')
    for key in ('version', 'note'):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ReferenceStepsError(f'table: {key} must be a non-empty string')
    if not (_int(data['completion_max']) and data['completion_max'] == COMPLETION_MAX
            and _int(data['efficiency_max']) and data['efficiency_max'] == EFFICIENCY_MAX):
        raise ReferenceStepsError(f'table: completion_max must be {COMPLETION_MAX} and efficiency_max '
                                  f'{EFFICIENCY_MAX}')
    tasks = data['tasks']
    if not isinstance(tasks, dict) or set(tasks) != set(TASKS):
        raise ReferenceStepsError(f'table: tasks must be exactly {list(TASKS)}')
    for t in TASKS:
        row = tasks[t]
        if not isinstance(row, dict) or set(row) != {'reference'}:
            raise ReferenceStepsError(f'table: {t} must have exactly reference')
        if not (_int(row['reference']) and row['reference'] > 0):
            raise ReferenceStepsError(f'table: {t} needs a positive integer reference')
    return data


def resolve_table(spec=None) -> Path:
    """The table file of ``spec``: ``None`` -> :data:`TABLE_FILE` (v2); a version name of
    :data:`TABLE_VERSIONS` -> that tracked file; anything else -> a path."""
    if spec is None:
        return TABLE_FILE
    if str(spec) in TABLE_VERSIONS:
        return TABLE_VERSIONS[str(spec)]
    return Path(spec)


def load_table(path=None) -> dict:
    """The validated table plus ``sha256`` (of the file bytes) and ``path``. ``path``: a file, a
    version name of :data:`TABLE_VERSIONS`, or ``None`` (the default, :data:`TABLE_FILE`). A tracked
    file loaded by version name must carry that version."""
    path = resolve_table(path)
    raw = _read_bounded(path, TABLE_MAX_BYTES)
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ReferenceStepsError(f'table {path}: not JSON: {exc}') from None
    table = dict(validate_table(data))
    want = next((v for v, f in TABLE_VERSIONS.items() if f == path), None)
    if want is not None and table['version'] != want:
        raise ReferenceStepsError(f'table {path}: version {table["version"]!r}, expected {want!r}')
    table['sha256'] = hashlib.sha256(raw).hexdigest()
    table['path'] = str(path)
    return table


def table_sha256(path=None) -> str:
    return load_table(path)['sha256']


# --------------------------------------------------------------------------- formula
def efficiency_score(reference, control_ticks) -> float:
    return EFFICIENCY_MAX * min(1, reference / max(control_ticks, 1))


def case_score(reference, completion_score, success, control_ticks) -> float:
    """``completion_score + (40 x min(1, R / max(N, 1)) if success else 0)``; strict inputs."""
    if not (_int(reference) and reference > 0):
        raise ReferenceStepsError(f'reference {reference!r} must be a positive integer')
    if not _num(completion_score) or not 0 <= completion_score <= COMPLETION_MAX:
        raise ReferenceStepsError(f'completion_score {completion_score!r} must be a finite number in [0, 60]')
    if type(success) is not bool:
        raise ReferenceStepsError(f'success {success!r} must be a bool')
    if not _int(control_ticks) or control_ticks < 0:
        raise ReferenceStepsError(f'control_ticks {control_ticks!r} must be a non-negative integer')
    if success and abs(completion_score - COMPLETION_MAX) > TOL_SUCCESS:
        raise ReferenceStepsError(f'success with completion_score {completion_score!r} (must be 60)')
    return completion_score + (efficiency_score(reference, control_ticks) if success else 0)


def reconcile(task: str, case: dict) -> None:
    """The simulator's own numbers of one case must agree with its formula (module docstring)."""
    cid = case.get('case')
    comp, succ, ticks = case.get('completion_score'), case.get('success'), case.get('control_ticks')
    old, old_eff = case.get('simulator_score'), case.get('simulator_efficiency_score')
    for name, v in (('completion_score', comp), ('score', old), ('efficiency_score', old_eff)):
        if not _num(v):
            raise ReferenceStepsError(f'{task} {cid}: simulator {name} {v!r} is not a finite number')
    if type(succ) is not bool:
        raise ReferenceStepsError(f'{task} {cid}: success {succ!r} is not a bool')
    if not _int(ticks) or ticks < 0:
        raise ReferenceStepsError(f'{task} {cid}: control_ticks {ticks!r} is not a non-negative integer')
    if abs(old - (comp + old_eff)) > TOL_RECONCILE:
        raise ReferenceStepsError(f'{task} {cid}: simulator score {old!r} is not completion_score + '
                                  f'efficiency_score ({comp!r} + {old_eff!r})')
    if not succ:
        if old_eff != 0:
            raise ReferenceStepsError(f'{task} {cid}: efficiency_score {old_eff!r} without success')
        return
    if case.get('host_rechecked'):
        return
    want = efficiency_score(SIMULATOR_REFERENCE[task], ticks)
    if abs(old_eff - want) > TOL_RECONCILE:
        raise ReferenceStepsError(f'{task} {cid}: simulator efficiency_score {old_eff!r} is not '
                                  f'40 x min(1, {SIMULATOR_REFERENCE[task]} / {ticks}) = {want!r}')


# --------------------------------------------------------------------------- evidence
def _case(cid, src: dict, **extra) -> dict:
    return {'case': cid, 'completion_score': src.get('completion_score'), 'success': src.get('success'),
            'control_ticks': src.get('control_ticks'), 'simulator_score': src.get('score'),
            'simulator_efficiency_score': src.get('efficiency_score'), **extra}


def _same(a, b) -> bool:
    return type(a) is type(b) and a == b or (_num(a) and _num(b) and a == b)


def _evaluation(eval_dir: Path) -> dict:
    ev, _ = _read_json(Path(eval_dir) / 'evaluation.json')
    if not isinstance(ev, dict):
        raise ReferenceStepsError(f'{eval_dir}/evaluation.json: not an object')
    if ev.get('ok') is not True or not _num(ev.get('score')):
        raise ReferenceStepsError(f'{eval_dir}/evaluation.json: not ok with a score')
    return ev


def _d7_cases(task, eval_dir: Path, dev_dir: Path | None):
    ev = _evaluation(eval_dir)
    dev = Path(dev_dir) if dev_dir is not None else Path(eval_dir).parent / 'dev'
    path = dev / 'simulator' / 'world-result.json'
    world, raw = _read_json(path)
    if not isinstance(world, dict):
        raise ReferenceStepsError(f'{path}: not an object')
    if hashlib.sha256(raw).hexdigest() != (ev.get('source') or {}).get('world_result_sha256'):
        raise ReferenceStepsError(f'{path}: sha256 differs from evaluation.json source.world_result_sha256')
    if world.get('task_id') != task:
        raise ReferenceStepsError(f'{path}: task_id {world.get("task_id")!r}, expected {task!r}')
    for k in ('score', 'success', 'control_ticks'):
        if not _same(world.get(k), ev.get(k)):
            raise ReferenceStepsError(f'{task}: world-result {k} {world.get(k)!r} != evaluation.json {ev.get(k)!r}')
    return [_case('episode', world)], ev['score']


def _d8_cases(task, eval_dir: Path, dev_dir=None):
    ev = _evaluation(eval_dir)
    rep, _ = _read_json(Path(eval_dir) / 'replay.json')
    rr = rep.get('result') if isinstance(rep, dict) else None
    if not isinstance(rr, dict):
        raise ReferenceStepsError(f'{eval_dir}/replay.json: no result')
    if rep.get('task_id') != task:
        raise ReferenceStepsError(f'{eval_dir}/replay.json: task_id {rep.get("task_id")!r}, expected {task!r}')
    if not _same(rr.get('score'), ev.get('score')):
        raise ReferenceStepsError(f'{task}: replay score {rr.get("score")!r} != evaluation.json {ev.get("score")!r}')
    copy = ev.get('result')
    if not isinstance(copy, dict):
        raise ReferenceStepsError(f'{task}: evaluation.json has no result')
    for k in ('score', 'success', 'completion_score', 'efficiency_score', 'control_ticks'):
        if not _same(copy.get(k), rr.get(k)):
            raise ReferenceStepsError(f'{task}: evaluation.json result {k} {copy.get(k)!r} != replay.json '
                                      f'{rr.get(k)!r}')
    return [_case('replay', rr)], ev['score']


def _d9_cases(task, eval_dir: Path, dev_dir=None):
    from caesrbench.agentpod.tasks.c3_policy_eval import scored_cases
    ev = _evaluation(eval_dir)
    agg, _ = _read_json(Path(eval_dir) / 'aggregate.json')
    if not isinstance(agg, dict) or not isinstance(agg.get('cases'), list):
        raise ReferenceStepsError(f'{eval_dir}/aggregate.json: no cases')
    names = list(scored_cases(task))
    rows = {}
    for r in agg['cases']:
        if isinstance(r, dict) and r.get('case') in names:
            if r['case'] in rows:
                raise ReferenceStepsError(f'{task}: aggregate.json repeats case {r["case"]}')
            rows[r['case']] = r
    if list(agg.get('scored_cases') or []) != names or set(rows) != set(names):
        raise ReferenceStepsError(f'{task}: aggregate.json does not hold exactly the hidden cases')
    cases = []
    for c in names:
        row = rows[c]
        check = ((ev.get('cases') or {}).get(c) or {}).get('check') or {}
        if check.get('scored') is not True:
            raise ReferenceStepsError(f'{task} {c}: evaluation.json check is not scored')
        for k in ('score', 'success'):
            if not _same(check.get(k), row.get(k)):
                raise ReferenceStepsError(f'{task} {c}: evaluation.json check {k} {check.get(k)!r} != '
                                          f'aggregate.json row {row.get(k)!r}')
        fd = check.get('fault_disqualified')
        if type(fd) is not bool:
            raise ReferenceStepsError(f'{task} {c}: check fault_disqualified {fd!r} is not a bool')
        cases.append(_case(c, row, host_rechecked=fd))
    old = agg.get('score')
    if not _num(old) or not _same(old, ev.get('score')):
        raise ReferenceStepsError(f'{task}: aggregate.json score {old!r} != evaluation.json {ev.get("score")!r}')
    if abs(sum(float(r['score']) for r in (rows[c] for c in names)) / len(names) - old) > TOL_SUCCESS:
        raise ReferenceStepsError(f'{task}: aggregate.json score is not the mean of its hidden rows')
    return cases, old


_EXTRACT = {'D7': _d7_cases, 'D8': _d8_cases, 'D9': _d9_cases}


def evidence_cases(task: str, eval_dir, *, dev_dir=None) -> tuple[list, float]:
    """``(cases, simulator task score)`` read from one evaluation directory (module docstring)."""
    if task not in TASKS:
        raise ReferenceStepsError(f'{task}: not a C3 task')
    return _EXTRACT[family(task)](task, Path(eval_dir), dev_dir)


def rescore(task: str, source, table=None, *, dev_dir=None) -> dict:
    """Re-score one cell from its evaluation directory ``source``. Returns
    ``{task, reference, simulator_reference, simulator_score, score, cases}``; each case row has
    ``case``, ``completion_score``, ``success``, ``control_ticks``, ``simulator_score`` and ``score``.
    Raises :class:`ReferenceStepsError` on any reconciliation failure (no score, no default)."""
    table = load_table() if table is None else table
    cases, old = evidence_cases(task, source, dev_dir=dev_dir)
    ref = table['tasks'][task]['reference']
    rows = []
    for c in cases:
        reconcile(task, c)
        new = case_score(ref, c['completion_score'], c['success'], c['control_ticks'])
        rows.append({'case': c['case'], 'completion_score': c['completion_score'], 'success': c['success'],
                     'control_ticks': c['control_ticks'], 'simulator_score': c['simulator_score'],
                     'score': new})
    if family(task) == 'D9':
        score = sum(float(r['score']) for r in rows) / len(rows)       # as subgoal_scoring.mean_case_score
    else:
        if len(rows) != 1:
            raise ReferenceStepsError(f'{task}: expected one case')
        if abs(rows[0]['simulator_score'] - old) > TOL_SUCCESS:
            raise ReferenceStepsError(f'{task}: case score differs from the task score')
        score = float(rows[0]['score'])
    return {'task': task, 'reference': ref, 'simulator_reference': SIMULATOR_REFERENCE[task],
            'simulator_score': float(old), 'score': score, 'cases': rows}


def scoring_document(result: dict, table: dict) -> dict:
    """The content of ``c3_scoring.json`` (nothing else of a case)."""
    return {'schema': EVIDENCE_SCHEMA, 'task': result['task'], 'table_version': table['version'],
            'table_sha256': table['sha256'], 'reference': result['reference'],
            'simulator_reference': result['simulator_reference'], 'simulator_score': result['simulator_score'],
            'score': result['score'],
            'cases': [{k: c[k] for k in ('case', 'completion_score', 'success', 'control_ticks',
                                         'simulator_score', 'score')} for c in result['cases']]}


def note_clause(table: dict, simulator_score) -> str:
    """The record note's clause (no reference numbers)."""
    return (f'reference steps: {table["version"]} sha256:{table["sha256"][:12]}; '
            f'simulator score {float(simulator_score):.4f}')


# --------------------------------------------------------------------------- offline recompute
_EVAL_N = re.compile(r'^eval-(\d+)$')


def resolve_cell(path) -> tuple[str, Path, Path]:
    """``(task, evaluation dir, dev dir)`` of an attempt directory or an evaluation directory."""
    path = Path(path)
    if (path / 'evaluation.json').is_file():
        eval_dir, adir = path, path.parent
    else:
        adir = path
        numbered = sorted((int(m.group(1)), p) for p in path.iterdir() if p.is_dir()
                          for m in [_EVAL_N.match(p.name)] if m) if path.is_dir() else []
        eval_dir = numbered[-1][1] if numbered else path / 'eval'
    task = None
    off = adir / 'official.json'
    if off.is_file() and not off.is_symlink():
        task = (_read_json(off)[0] or {}).get('task')
    if not task:
        task = (_read_json(eval_dir / 'evaluation.json')[0] or {}).get('task')
    if task not in TASKS:
        raise ReferenceStepsError(f'{path}: no C3 task found ({task!r})')
    return task, eval_dir, adir / 'dev'


def format_cell(r: dict, table: dict) -> str:
    out = [f'{r["task"]}  {r["eval_dir"]}',
           f'  {"case":<10} {"completion":>10} {"success":>7} {"ticks":>7} {"old":>9} {"new":>9}']
    for c in r['cases']:
        out.append(f'  {c["case"]:<10} {c["completion_score"]:>10.4f} {str(c["success"]):>7} '
                   f'{c["control_ticks"]:>7d} {c["simulator_score"]:>9.4f} {c["score"]:>9.4f}')
    out.append(f'  task score: simulator {r["simulator_score"]:.4f}  ->  reference-table {r["score"]:.4f}  '
               f'(table {table["version"]} sha256:{table["sha256"][:12]})')
    return '\n'.join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Recompute C3 scores with the reference step table from '
                                             'stored evidence (read only).')
    ap.add_argument('--rescore', nargs='+', required=True, metavar='DIR',
                    help='attempt directories (or evaluation directories with evaluation.json)')
    ap.add_argument('--table', metavar='PATH|VERSION',
                    help=f'a table file or a version name ({", ".join(TABLE_VERSIONS)}); default: '
                         f'{TABLE_FILE.name} ({next(v for v, f in TABLE_VERSIONS.items() if f == TABLE_FILE)})')
    ap.add_argument('--json', type=Path, help='also write the summary to this file')
    args = ap.parse_args(argv)
    try:
        table = load_table(args.table)
    except (ReferenceStepsError, OSError) as exc:
        print(f'ERROR: table: {exc}', file=sys.stderr)
        return 2
    print(f'table {table["version"]} sha256:{table["sha256"]} ({table["path"]})')
    results, failed = [], 0
    for p in args.rescore:
        try:
            task, eval_dir, dev = resolve_cell(p)
            r = dict(rescore(task, eval_dir, table, dev_dir=dev), eval_dir=str(eval_dir))
        except (ReferenceStepsError, OSError, ValueError) as exc:
            failed += 1
            print(f'\nERROR {p}: {exc}', file=sys.stderr)
            results.append({'path': str(p), 'error': str(exc)[:1000]})
            continue
        print('\n' + format_cell(r, table))
        results.append(r)
    if args.json:
        args.json.write_text(json.dumps({'table_version': table['version'], 'table_sha256': table['sha256'],
                                         'table_path': table['path'], 'results': results},
                                        indent=2, sort_keys=True) + '\n')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
