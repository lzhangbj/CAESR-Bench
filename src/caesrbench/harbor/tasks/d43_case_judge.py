"""Versioned single-case entry over the bound original cloth scorer.

The full corpus and group inventory remain mandatory. The original scorer
validates the selected reference before considering a candidate failure. Its
subset coverage is retained; only the controller's full twelve-case aggregation
may produce a task score. No lifecycle or cleanup facts originate here.
"""
from pathlib import Path
import json

SCHEMA = 'd43-per-case-v1'


def evaluate_case(root, job):
    from score_worker import evaluate

    expected = job['expected_cases']
    groups = job['case_groups']
    names = job['names']
    if (not isinstance(expected, list) or len(expected) != 12 or
            len(set(expected)) != 12 or not isinstance(names, list) or
            len(names) != 1 or names[0] not in expected):
        raise ValueError('Single-case cloth judge requires one case from the full twelve-case inventory')
    if (not isinstance(groups, dict) or set(groups) != {'ordinary', 'challenge'} or
            any(not isinstance(v, list) or len(v) != 6 for v in groups.values())):
        raise ValueError('Cloth judge requires the original two six-case groups')
    members = [n for values in groups.values() for n in values]
    if len(set(members)) != 12 or set(members) != set(expected):
        raise ValueError('Cloth group inventory must partition the full corpus')
    failures = job['failures']
    if (not isinstance(failures, dict) or not set(failures) <= set(names) or
            any(not isinstance(v, str) or not v for v in failures.values())):
        raise ValueError('Failure evidence must belong to the selected case')
    report = evaluate(Path(root), job)
    report['dispatch_schema'] = SCHEMA
    return report


def main(root=Path('/stage/score_inputs'), out=Path('/work/results')):
    report = evaluate_case(root, json.loads((root / 'job.json').read_text()))
    out.mkdir()
    (out / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
