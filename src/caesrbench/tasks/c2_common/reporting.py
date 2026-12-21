"""Trusted core12 aggregation of native per-case percentage tails.

No spatial/temporal metric is recomputed here. Group membership comes only from
the frozen corpus, never from case naming or the candidate's output.
"""
import math

SCHEMA = 'c2-result-2'
TAILS = (10, 25, 50, 100)
INFRA = {'infrastructure', 'reference', 'infrastructure_error',
         'infrastructure_failure', 'infrastructure_failed', 'reference_error'}


def aggregate(rows, corpus, *, infrastructure_failed=False):
    expected = list(corpus['cases'])
    groups = corpus.get('case_groups', corpus.get('case_splits', corpus.get('groups')))
    if not isinstance(groups, dict):
        raise ValueError('Authoritative corpus groups required')
    ordinary = groups.get('ordinary', groups.get('regular'))
    challenge = groups.get('challenge', groups.get('challenging'))
    if (len(expected) != 12 or len(set(expected)) != 12 or
        not isinstance(ordinary, list) or not isinstance(challenge, list) or
        len(ordinary) != 6 or len(challenge) != 6 or
        len(set(ordinary + challenge)) != 12 or set(ordinary + challenge) != set(expected)):
        raise ValueError('Expected a distinct six ordinary / six challenging partition')
    if isinstance(rows, dict):
        rows = [dict(row, case=key) for key, row in rows.items()]
    records = {}
    infra_cases = []
    invalid = []
    for row in rows:
        case = row.get('case', row.get('case_id'))
        if case not in expected or case in records:
            raise ValueError('Duplicate or undeclared case')
        category = row.get('failure_category', row.get('error_category'))
        if category in INFRA or row.get('status') in INFRA:
            infra_cases.append(case)
            records[case] = None
            continue
        candidate_invalid = row.get('valid') is False or category in ('candidate', 'candidate_error', 'invalid_output')
        if candidate_invalid:
            invalid.append(case)
        values = {}
        for tail in TAILS:
            value = 0.0 if candidate_invalid else row.get(f'score_tail_{tail}')
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
                raise ValueError(f'Missing or invalid percentage tail {tail}: {case}')
            values[tail] = float(value)
        records[case] = values
    missing = [case for case in expected if case not in records]
    complete = not missing and not infra_cases and not infrastructure_failed
    scores = {}
    for tail in TAILS:
        columns = {}
        for name, members in [('ordinary', ordinary), ('challenging', challenge)]:
            available = not infrastructure_failed and all(records.get(case) is not None for case in members)
            columns[name] = math.fsum(records[case][tail] for case in members)/6 if available else None
        columns['avg'] = math.fsum(records[case][tail] for case in expected)/12 if complete else None
        scores[f'tail_{tail}'] = columns
    return dict(schema=SCHEMA, scores=scores, primary_metric='scores.tail_25.avg',
        primary_score=scores['tail_25']['avg'], score_units='percent',
        coverage=dict(expected_cases=expected, evaluated_cases=[c for c in expected if c in records],
            missing_cases=missing, invalid_cases=invalid, infrastructure_cases=infra_cases,
            complete_corpus=complete, expected_count=12, evaluated_count=len(records)),
        aggregation='Native case tails, fixed six-case group means and twelve-case Avg; invalid candidate cases are zero')


def attach_scores(report, corpus, *, task_id=None):
    payload = report.get('evaluation', report)
    metric = payload.get('continuous_metric', payload)
    rows = metric.get('cases', payload.get('cases'))
    if not isinstance(rows, (list, dict)):
        rows = metric.get('results', payload.get('results', []))
    failed = any(container.get('status') in INFRA for container in (report,payload,metric))
    value = aggregate(rows, corpus, infrastructure_failed=failed)
    report.update({k:v for k,v in value.items() if k != 'schema'})
    report['report_schema'] = SCHEMA
    report['task_id'] = task_id or corpus.get('task_id', report.get('task'))
    report['corpus_version'] = corpus.get('corpus_version', report.get('corpus_version'))
    if isinstance(report.get('report_contract'), dict):
        envelope = report['report_contract']
        envelope.update(value)
        envelope.setdefault('metric', {})['overall_percent'] = value['primary_score']
    return report
