"""Versioned metadata around the original, task-specific numerical report."""
import json
from pathlib import Path
from caesrbench.tasks.c2_common.evaluation_support import case_coverage


def attach(report, contract, corpus=None):
    rows = report.get('cases')
    if not isinstance(rows, list):
        rows = report.get('results', [])
    expected = report['expected_cases']
    coverage = case_coverage(expected, [r['case'] for r in rows])
    # c2_visual reports fractions; cloth/water native reports use percent.
    percent = report.get('score_percent', report.get('mean_score', report.get('score')))
    verdict = report.get('task_verdict')
    report['report_contract'] = dict(
        schema='c2-result-1', task_id=contract['task_id'],
        task_version=contract['task_version'], execution_status='judging_completed',
        coverage=coverage, output_validity=dict(valid_cases=sum(bool(r['valid']) for r in rows),
                                               evaluated_cases=len(rows)),
        metric=dict(version=contract.get('tail_metric',{}).get('metric_version'), description=contract['metric'], range=[0, 100], higher_is_better=True,
                    diagnostic_percent=percent,
                    overall_percent=percent if coverage['complete_corpus'] else None),
        success=verdict['passed'] if verdict else report.get('successful'),
        resources=contract['stages'],
        diagnostics='Original task-specific fields retain their units and aggregation; private maintainer report.',
    )
    if 'score_tail_25' in report:
        from .tail_metrics import FIELDS
        report['report_contract']['metric'].update(tail_fraction=report['tail_fraction'],
            whole_mean=report['score_tail_100'],tail_score_units='percent',tail_scores={k:report[k] for k in FIELDS},
            overall_tail_scores={k:report[k] for k in FIELDS} if coverage['complete_corpus'] else None)
    # Trusted full-corpus groups come from the release or its bound report
    # metadata, never from guessing case IDs or the subset actually evaluated.
    corpus = corpus if corpus is not None else report.get('corpus_contract')
    if corpus is not None:
        from caesrbench.tasks.c2_common.reporting import attach_scores
        report = attach_scores(report, corpus, task_id=contract['task_id'])
    # Validate every diagnostic too, not just the common score.
    json.dumps(report, allow_nan=False)
    return report


def write(report, contract, output, corpus=None):
    result = attach(report, contract, corpus)
    (Path(output) / 'report.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    return result
