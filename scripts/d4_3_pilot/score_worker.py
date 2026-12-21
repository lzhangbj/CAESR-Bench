"""Private cloth judging: validate all trusted inputs before candidate failures."""
from pathlib import Path
import json
import numpy as np
from protocol import load_prediction, metrics

try:
    from observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction
except ModuleNotFoundError:
    from caesrbench.tasks.d4_common.observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction

try:
    from evaluation_support import reference_checked, case_coverage
except ModuleNotFoundError:
    from caesrbench.tasks.c2_common.evaluation_support import reference_checked, case_coverage


def evaluate(root, job):
    expected = job['expected_cases']
    declared=job.get('case_groups')
    groups_by_case=({n:g for g,members in declared.items() for n in members} if declared else {n:n.split('_')[0] for n in expected})
    if set(groups_by_case)!=set(expected):raise ValueError('Group inventory differs from expected cases')
    coverage = case_coverage(expected, job['names'], groups_by_case)
    fraction = job.get('tail_fraction', .25)
    references = {n:reference_checked('D4.3', n, root/n/'truth.npz', load_prediction)
                  for n in job['names']}
    rows = []
    for name in job['names']:
        row = dict(case=name, group=groups_by_case[name], valid=False, **invalid_tail(289, fraction))
        try:
            if name in job['failures']:
                raise ValueError(job['failures'][name])
            pred = load_prediction(root/name/'prediction.npz')
        except (ValueError, OSError, KeyError, EOFError, __import__('zipfile').BadZipFile) as exc:
            row.update(error=f'{type(exc).__name__}: {exc}', failure_kind='submission_invalid')
        else:
            # Programming, arithmetic and scoring failures are never candidate errors.
            row.update(metrics(pred, references[name], tail_fraction=fraction), valid=True)
        rows.append(row)
    groups = {g:float(np.mean([r['score'] for r in rows if r['group']==g]))
              for g in sorted({r['group'] for r in rows})}
    score = float(np.mean(list(groups.values())))
    weights=[1/len(groups)/sum(r['group']==row['group'] for r in rows) for row in rows]
    return dict(**job.get('corpus_metadata',{}), **aggregate_tails(rows,weights), tail_fraction=fraction, cases=rows, group_scores=groups, score=score,
                overall_score=score if coverage['complete_corpus'] else None,
                **coverage, metric='phase-balanced material-point tails 10/25/50/100; c2-observable-v1; tau=20 mm k=1', model_calls=0)


def main(root=Path('/stage/score_inputs'), out=Path('/work/results')):
    report = evaluate(root, json.loads((root/'job.json').read_text()))
    out.mkdir()
    (out/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
