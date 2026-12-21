"""Maintainer-only c2-result-1 envelopes around unchanged native D6 reports."""
import hashlib
import json
import math
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text())


def expected_cases(task, package):
    package = Path(package)
    if task == 'D6.1':
        return read(package/'task_config.json')['cases']
    if task == 'D6.2':
        return [key for key, row in read(package/'private/evaluation_cases.json').items() if row['split'] == 'hidden']
    if task == 'D6.3':
        return sorted(p.stem for p in (package/'private_final').glob('*.json'))
    if task == 'D6.4':
        return [row[0] for row in read(package/'plan.json')['cases']]
    if task == 'D6.5':
        return [row['id'] for row in read(package/'release-r2/manifest.json')['cases']
                if row['role'] in ('ordinary','challenge')]
    raise ValueError('Unknown D6 task')


def envelope(task, native, expected, *, task_version, metric_version, declared_resources=None,
             source=None, execution_status=None):
    """Never turn subset scores, provider errors or missing records into a full score."""
    expected = list(expected)
    if not expected or len(set(expected)) != len(expected):
        raise ValueError('Nonempty distinct authoritative case inventory required')
    payload = native.get('evaluation', native)
    metric = payload.get('continuous_metric', payload)
    rows = metric.get('cases', payload.get('cases', []))
    if isinstance(rows, dict):
        rows = [dict(row, case=key) for key, row in rows.items()]
    if not isinstance(rows, list):
        raise ValueError('Invalid native case collection')
    ids = [row.get('case', row.get('case_id')) for row in rows]
    if len(ids) != len(set(ids)) or any(case not in expected for case in ids):
        raise ValueError('Duplicate or undeclared cases')
    missing = [case for case in expected if case not in ids]
    state = execution_status or native.get('status') or payload.get('status')
    failed = (state in ('infrastructure_error', 'infrastructure_failed', 'infrastructure_failure', 'error')
              or (state == 'incomplete' and any(k in native for k in ('error', 'error_type')))
              or metric.get('status') == 'infrastructure_failure'
              or any(row.get('failure_category') == 'infrastructure' for row in rows))
    complete = not missing and not failed and metric.get('complete_corpus', True) is not False
    score = metric.get('score_percent', metric.get('score'))
    if task == 'D6.1' and 'score_percent' not in metric and score is not None:
        score *= 100
    if score is not None and (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100):
        raise ValueError('Invalid continuous percentage')
    validity = [row.get('valid') for row in rows]
    valid = sum(value is True for value in validity)
    invalid = sum(value is False for value in validity)
    fields=['score_tail_10','score_tail_25','score_tail_50','score_tail_100']
    tails = {key: metric[key] for key in fields if key in metric}
    recorded_version=metric.get('metric_version','not_recorded')
    whole_mean=metric.get('whole_mean',metric.get('score_tail_100'))
    tail_provenance='native aggregate'
    # The frozen D6.1 session keeps only its historical scalar aggregate. Its
    # declared 12 ordinary + 12 challenge cases have equal weights; retain the
    # new scorer's case-level percentage diagnostics without changing that score.
    if task=='D6.1' and rows and all('metric_version' in row for row in rows):
        versions={row['metric_version'] for row in rows}
        if len(versions)!=1 or (recorded_version!='not_recorded' and recorded_version not in versions):
            raise ValueError('Mixed native metric versions')
        recorded_version=next(iter(versions))
        for key in fields:
            if key not in tails and all(key in row for row in rows):
                tails[key]=sum(row[key] for row in rows)/len(rows)
                tail_provenance='equal-case mean of recorded native D6.1 percentage diagnostics'
        if whole_mean is None and all('whole_mean' in row for row in rows):
            whole_mean=sum(row['whole_mean'] for row in rows)/len(rows)

    success = {key: payload[key] for key in ['passed','successful','all_usable','full_pass','pass_count','usable'] if key in payload}
    errors = {key: payload[key] for key in ['error','error_type','reason','failure'] if key in payload}
    status = ('infrastructure_failed' if failed else 'judging_completed' if complete
              else 'partial_evaluation' if rows else state or 'not_recorded')
    contract = dict(schema='c2-result-1',task_id=task,task_version=task_version,
        execution_status=status,
        coverage=dict(expected_cases=expected,evaluated_cases=ids,missing_cases=missing,
                      expected_count=len(expected),evaluated_count=len(ids),complete_corpus=complete),
        output_validity=dict(valid_cases=valid,invalid_cases=invalid,not_recorded=len(rows)-valid-invalid),
        metric=dict(version=recorded_version,selected_metric_version=metric_version,range=[0,100],higher_is_better=True,
                    diagnostic_percent=score,overall_percent=score if complete else None,
                    tail_fraction=.25,tail_score_units='percent',tail_scores=tails,
                    overall_tail_scores=tails if complete else None,
                    whole_mean=whole_mean,tail_aggregation_provenance=tail_provenance),
        success=success or 'not_recorded',errors=errors,
        groups={key:payload[key] for key in ['splits','groups','challenge_pairs','ordinary','challenge','ordinary_score','challenge_score'] if key in payload},
        resources=dict(declared=declared_resources or 'not_recorded',
                       measured=payload.get('resources','not_recorded')),
        diagnostics='Native errors, physical units, phase/group details and execution receipts remain in native_report; maintainer-only, never agent feedback.',
        native_source=source or 'not_recorded')
    result=dict(report_contract=contract,native_report=native)
    json.dumps(result,allow_nan=False)
    return result


def write_report(task, path, row, release, output):
    path, output = Path(path), Path(output)
    native=read(path)
    status_path=path.parent/'status.json'
    status_record=read(status_path) if status_path.exists() else {}
    status=('infrastructure_error' if status_record.get('status')=='incomplete' and any(k in status_record for k in ('error','error_type')) else status_record.get('status'))
    budget=Path(row['public'])/'budget.json'
    result=envelope(task,native,expected_cases(task,row['package']),task_version=release,
        metric_version=row.get('metric_version'),declared_resources=read(budget) if budget.exists() else None,
        source=dict(path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
        execution_status=status)
    from .corpus import native_metadata
    corpus=native_metadata(row['package'],expected_cases(task,row['package']))
    result.update(corpus)
    result['report_contract'].update(corpus)
    if corpus.get('corpus_contract'):
        from caesrbench.tasks.c2_common.reporting import attach_scores
        aggregation_input = dict(native)
        if status in ('infrastructure_error','infrastructure_failed','infrastructure_failure'):
            aggregation_input['status'] = 'infrastructure_error'
        grouped = attach_scores(aggregation_input, dict(corpus['corpus_contract'], corpus_version=corpus['corpus_version']), task_id=task)
        for key in ('scores','primary_metric','primary_score','score_units','report_schema'):
            result[key] = grouped[key]
            result['report_contract'][key] = grouped[key]
        result['report_contract']['schema'] = grouped['report_schema']
        result['report_contract']['metric']['overall_percent'] = grouped['primary_score']
    result['report_contract']['adapter_source']=dict(path=str(Path(__file__).resolve()),sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    if status_record:
        result['execution_status_record']=status_record
        if 'error' in status_record or 'error_type' in status_record:
            result['report_contract']['errors']=status_record
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x') as stream:
        stream.write(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result
