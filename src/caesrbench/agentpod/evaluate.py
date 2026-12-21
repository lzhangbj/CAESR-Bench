"""Generic post-acceptance evaluation of any task by id.

    PYTHONPATH=src python3 -m caesrbench.agentpod.evaluate --task D2.3 \\
        --submission <accepted submission dir> --run-dir <empty dir> [--cases a,b | --first N] [--order-id X]

Runs ``get_task(task).evaluation.evaluate(submission, run_dir, cases=..., order_id=...)``. Without
``--cases`` every case of the task is evaluated (C2 included); ``--first N`` evaluates the first N cases in
corpus order (C2 evaluations with a case order only), ``--cases`` exactly the named ones.
The returned dictionary is also written to ``<run-dir>/evaluation_result.json``.

Official score (this command and the agent run, :func:`official_score.finish`): for C2 (D4-D6), C3 (D7-D9) and
the C1 tasks with re-set scales (D1.2, D1.4, D2.5) the printed and recorded ``score`` is the official task score
(C2: per-group metric scales, ``rescale.json``; C3: reference-step table, ``c3_scoring.json``; C1:
``c1_rescale.json``) and the evaluation's own score is kept as ``evaluation_score``; a partial C2 evaluation has
no official total (``score`` null). Other C1 and C4 output is unchanged. If the official score cannot be
computed, ``score`` is null, ``ok`` false, ``official_score_error`` says why and the exit status is 1.
:func:`evaluate_task` itself returns the evaluation's own result.
Every evaluation Pod has an empty egress list. Exit 0 iff the evaluation is ``ok`` and every
Pod/PVC was confirmed gone by UID.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import sys
from pathlib import Path

from caesrbench.agentpod import official_score
from caesrbench.agentpod.tasks.registry import get_task


async def evaluate_task(task_id: str, submission: Path, run_dir: Path, *, cases=None, order_id: str = 'agentpod',
                        kube=None, first: int | None = None) -> dict:
    spec = get_task(task_id)
    if spec.evaluation is None:
        raise NotImplementedError(f'{task_id} has no evaluation yet ({spec.notes[:200]})')
    evaluation = spec.evaluation
    if first is not None:
        if cases is not None:
            raise ValueError('--first and --cases exclude each other')
        if first < 1 or not dataclasses.is_dataclass(evaluation) or not hasattr(evaluation, 'default_cases'):
            raise ValueError(f'{task_id}: --first N needs N >= 1 and an evaluation with a case order (C2)')
        evaluation = dataclasses.replace(evaluation, default_cases=first)
    run_dir = Path(run_dir).resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f'{run_dir} is not empty')
    result = await evaluation.evaluate(Path(submission).resolve(), run_dir, cases=cases, order_id=order_id,
                                            kube=kube)
    _save_result(run_dir, result)
    return result


def _save_result(run_dir: Path, result) -> None:
    """Keep what the evaluation returned (it may hold more than its own ``run.json``, e.g. a
    summary added afterwards) as ``<run_dir>/evaluation_result.json``. Never fails the evaluation."""
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        tmp = run_dir / 'evaluation_result.json.tmp'
        tmp.write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + '\n')
        os.replace(tmp, run_dir / 'evaluation_result.json')
    except Exception as exc:  # noqa: BLE001 - a record of the result must not change the result
        print(f'evaluate: could not write evaluation_result.json: {type(exc).__name__}: {exc}', file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', required=True)
    ap.add_argument('--submission', type=Path, required=True)
    ap.add_argument('--run-dir', type=Path, required=True)
    sel = ap.add_mutually_exclusive_group()
    sel.add_argument('--cases', help='comma-separated case ids (default: every case of the task)')
    sel.add_argument('--first', type=int, help='only the first N cases in corpus order (C2 evaluations)')
    ap.add_argument('--order-id', default='agentpod', help='Pod name prefix wb-ap-<order-id>- and label')
    args = ap.parse_args(argv)
    cases = [c for c in args.cases.split(',') if c] if args.cases else None
    result = asyncio.run(evaluate_task(args.task, args.submission, args.run_dir, cases=cases,
                                       order_id=args.order_id, first=args.first))
    # C2/C3 and the rescored C1 tasks: 'score' becomes the official task score, the evaluation's own score is kept
    # as 'evaluation_score' (official_score.finish, the step the agent run shares); other results are unchanged.
    result = official_score.finish(args.task, Path(args.run_dir).resolve(), result,
                                   submission=Path(args.submission).resolve(), save=_save_result)
    print(json.dumps({k: result.get(k) for k in ('ok', 'score', official_score.RAW_KEY, official_score.INFO_KEY,
                                                 official_score.ERROR_KEY, 'cleanup_all_gone', 'error', 'cases_brief')
                      if k in result}, indent=2, sort_keys=True, default=str))
    if official_score.ERROR_KEY in result:
        print(f'evaluate: no official score: {result[official_score.ERROR_KEY]}', file=sys.stderr)
        return 1
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
