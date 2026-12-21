"""Official task score of a finished ``evaluate`` run (public evaluate entry).

The evaluation of a C2 or C3 task returns its own score, which is not the task's official score:

* **C2** (D4.x, D5.x, D6.x): the judges write reports at the frozen metric scales; the official score is
  recomputed from the stored judge reports at the per-group metric scales of
  :data:`tasks.c2_scales.TABLE` (:func:`tasks.c2_scales.rescale_evaluation`, as ``c2_official.rescaled_outcome``).
  Only a full-corpus evaluation has an official total; a partial one (``--first``/``--cases``) has none.
* **C3** (D7.x, D8.x, D9.x): the simulator scores with its own reference step counts; the official score uses
  the reference-step table (:func:`tasks.c3_reference_steps.rescore`, default table, as ``c3_official``).
* **C1** (D1.x, D2.x, D3.x): the evaluation's score is the official score, except for the tasks with an active
  entry in the C1 scale table (``tasks/c1_scales.json``: D1.2, D1.4, D2.5), whose official score is recomputed
  from the stored judge report (``<run_dir>/report.json``) at the re-set leaf scales
  (:func:`tasks.c1_scales.rescale_report`, as ``c1_official`` through ``c1_scales.scored_fields``); evidence
  ``c1_rescale.json``. Only an ``evaluated`` result is rescored (an invalid submission keeps its result).
* **C4**: the evaluation's score is the official score; nothing is changed or added.

:func:`official` returns ``{'score': <official or None>, 'evaluation_score': <the evaluation's own score>,
'official_scoring': {...}}`` for C2/C3 and the rescored C1 tasks (reads only), else None. :func:`apply` merges it
into the result dict and writes the evidence file (``rescale.json`` for C2, ``c3_scoring.json`` for C3,
``c1_rescale.json`` for C1) into the run directory. A task without a table entry, or a recomputation that fails
its own checks, raises :class:`OfficialScoreError`; the evaluation's own score is never reported as the official
one. :func:`finish` is the step the ``evaluate`` command and the agent run (``run.py``) share.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

C1_FAMILIES = ('D1', 'D2', 'D3')
C2_FAMILIES = ('D4', 'D5', 'D6')
C3_FAMILIES = ('D7', 'D8', 'D9')
RAW_KEY = 'evaluation_score'          # the evaluation's own score, kept next to the official 'score'
INFO_KEY = 'official_scoring'
ERROR_KEY = 'official_score_error'


class OfficialScoreError(RuntimeError):
    """The official score of an evaluation cannot be computed (no table entry, or a failed check)."""


def category(task: str) -> str | None:
    fam = str(task).split('.')[0]
    return ('C1' if fam in C1_FAMILIES else 'C2' if fam in C2_FAMILIES else 'C3' if fam in C3_FAMILIES
            else None)


def _c1(task: str, run_dir: Path, raw, result: dict) -> tuple[dict, tuple | None] | None:
    """A C1 task with an active entry in the C1 scale table: the official score from the stored judge report at
    the re-set leaf scales. None for every other C1 task and for a result that is not ``evaluated``."""
    from caesrbench.agentpod.tasks import c1_scales
    try:
        table = c1_scales.load_table()
    except (c1_scales.RescaleError, OSError, ValueError) as exc:
        raise OfficialScoreError(f'{task}: C1 scale table: {exc}') from None
    if not c1_scales.active_entries(task, table) or result.get('status') not in (None, 'evaluated'):
        return None
    info = {'category': 'C1', 'method': 'c1_scales.rescale_report', 'table_version': table['table_version']}
    if raw is None:
        return {'score': None, INFO_KEY: {**info, 'note': 'the evaluation has no score'}}, None
    try:
        out = c1_scales.rescale_report(task, c1_scales._load_report(run_dir / c1_scales.REPORT_NAME), table)
        if abs(out['total_old'] - float(raw)) > c1_scales.TOLERANCE:
            raise c1_scales.RescaleError(f'evaluation score {raw!r} != report score {out["total_old"]!r}')
    except (c1_scales.RescaleError, OSError, KeyError, TypeError, ValueError) as exc:
        raise OfficialScoreError(f'{task}: C1 rescale failed: {type(exc).__name__}: {exc}') from None
    info.update(evidence=c1_scales.RESULT_FILE, max_abs_diff=out['max_abs_diff'])
    return {'score': out['total_new'], INFO_KEY: info}, (c1_scales.RESULT_FILE, out)


def _write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + '\n')
    os.replace(tmp, path)


def _c2(task: str, run_dir: Path, raw) -> tuple[dict, tuple | None]:
    from caesrbench.agentpod.tasks import c2_scales as cs
    if task not in cs.TABLE:
        raise OfficialScoreError(f'{task}: no metric-scale entry in c2_scales ({cs.TABLE_VERSION}); '
                                 f'no official score')
    info = {'category': 'C2', 'method': 'c2_scales.rescale_evaluation', 'table_version': cs.TABLE_VERSION}
    if raw is None:
        return {'score': None, INFO_KEY: {**info, 'note': 'the evaluation has no score'}}, None
    why = cs.pending(task)
    if why is not None:     # c2_official.rescaled_outcome: the score stays at the frozen metric scales
        return {'score': raw, INFO_KEY: {**info, 'note': f'new per-group scale of {task} pending ({why["reason"]}): '
                                                          f'official score at the frozen metric scales'}}, None
    run_json = run_dir / 'run.json'
    try:
        ov = json.loads(run_json.read_bytes())
    except (OSError, ValueError) as exc:
        raise OfficialScoreError(f'{task}: {run_json} unreadable: {exc}') from None
    cases = list(ov.get('cases') or sorted(ov.get('results') or {}))
    try:
        out = cs.rescale_evaluation(task, run_dir, cases, stored_total=raw)
    except (ValueError, OSError, KeyError, TypeError) as exc:      # RescaleError is a ValueError
        raise OfficialScoreError(f'{task}: rescale failed: {type(exc).__name__}: {exc}') from None
    new = out['total']['new']
    info.update(evidence=cs.RESULT_FILE, max_abs_diff=out['max_abs_diff'], cases=len(cases))
    if new is None:
        info['note'] = (f'partial evaluation ({len(cases)} cases): no official total; per-case official scores '
                        f'in {cs.RESULT_FILE}')
    return {'score': new, INFO_KEY: info}, (cs.RESULT_FILE, out)


def _c3(task: str, run_dir: Path, raw, result: dict, submission) -> tuple[dict, tuple | None]:
    from caesrbench.agentpod.tasks import c3_reference_steps as rs
    if task not in rs.TASKS:
        raise OfficialScoreError(f'{task}: no reference-step entry in c3_reference_steps; no official score')
    try:
        table = rs.load_table()
    except (rs.ReferenceStepsError, OSError) as exc:
        raise OfficialScoreError(f'{task}: reference-step table: {exc}') from None
    if task not in table['tasks']:
        raise OfficialScoreError(f'{task}: not in reference-step table {table["version"]}; no official score')
    info = {'category': 'C3', 'method': 'c3_reference_steps.rescore', 'table_version': table['version'],
            'table_sha256': table['sha256']}
    if raw is None or result.get('ok') is not True:
        return {'score': None, INFO_KEY: {**info, 'note': 'the evaluation is not ok with a score'}}, None
    dev = Path(submission) if rs.family(task) == 'D7' and submission is not None else None
    try:
        res = rs.rescore(task, run_dir, table, dev_dir=dev)
        if abs(res['simulator_score'] - float(raw)) > 1e-9:
            raise rs.ReferenceStepsError(f'evidence task score {res["simulator_score"]!r} is not the evaluation '
                                         f'score {raw!r}')
    except (rs.ReferenceStepsError, OSError, ValueError, KeyError, TypeError) as exc:
        raise OfficialScoreError(f'{task}: reference-step rescoring failed: {exc}') from None
    info['evidence'] = rs.EVIDENCE_NAME
    return {'score': res['score'], INFO_KEY: info}, (rs.EVIDENCE_NAME, rs.scoring_document(res, table))


def official(task: str, run_dir, result: dict, *, submission=None) -> dict | None:
    """``{'score', 'evaluation_score', 'official_scoring'}`` of a C2/C3 evaluation (reads only); None for C1/C4.
    Raises :class:`OfficialScoreError`."""
    out, _ = _compute(task, Path(run_dir), result, submission)
    return out


def _compute(task, run_dir: Path, result: dict, submission):
    cat = category(task)
    if cat is None:
        return None, None
    raw = result.get('score')

    def number():
        if raw is not None and (isinstance(raw, bool) or not isinstance(raw, (int, float))):
            raise OfficialScoreError(f'{task}: evaluation score {raw!r} is not a number')
    if cat == 'C1':
        from caesrbench.agentpod.tasks import c1_scales
        try:
            active = bool(c1_scales.active_entries(task))
        except (c1_scales.RescaleError, OSError, ValueError) as exc:
            raise OfficialScoreError(f'{task}: C1 scale table: {exc}') from None
        if not active:
            return None, None
        number()
        got = _c1(task, run_dir, raw, result)
        if got is None:
            return None, None
        out, evidence = got
    else:
        number()
        out, evidence = _c2(task, run_dir, raw) if cat == 'C2' else _c3(task, run_dir, raw, result, submission)
    return {'score': out['score'], RAW_KEY: raw, INFO_KEY: out[INFO_KEY]}, evidence


def apply(task: str, run_dir, result: dict, *, submission=None) -> dict:
    """``result`` with the official score (C2/C3 and the rescored C1 tasks; otherwise ``result`` unchanged) and the
    evidence file written into ``run_dir``. On :class:`OfficialScoreError` the returned dict has ``score`` None,
    the evaluation's own score under ``evaluation_score`` and the reason under ``official_score_error``."""
    try:
        out, evidence = _compute(task, Path(run_dir), result, submission)
    except OfficialScoreError as exc:
        return {**result, 'score': None, RAW_KEY: result.get('score'), ERROR_KEY: str(exc)[:2000]}
    if out is None:
        return result
    if evidence is not None:
        _write_json(Path(run_dir) / evidence[0], evidence[1])
    return {**result, **out}


def finish(task: str, run_dir, result: dict, *, submission=None, save=None) -> dict:
    """The official-score step shared by the ``evaluate`` command and the agent run: :func:`apply`; when the result
    changed, ``save(run_dir, result)`` (``evaluate._save_result``: ``evaluation_result.json``). Without an official
    score (``official_score_error``) the result is not ok (``ok`` False, ``error`` names the reason), so neither
    caller ever reports the evaluation's own score as the official one. Returns the (possibly new) result."""
    out = apply(task, run_dir, result, submission=submission)
    if out is result:
        return result
    if ERROR_KEY in out:
        out = {**out, 'ok': False, 'error': out.get('error') or f'official score: {out[ERROR_KEY]}'[:1000]}
    if save is not None:
        save(Path(run_dir), out)
    return out
