"""Frozen-submission evaluation. No truth feedback to development processes."""
import argparse, shutil, sys
from pathlib import Path
from common import DEFAULT, read, write, sha, files, verify
import sys
from common import ROOT
sys.path.insert(0,str(ROOT/"src"))
from caesrbench.tasks.d6_common.budget import EVALUATION_SECONDS
from caesrbench.tasks.d6_common.judge import run_judge
from caesrbench.tasks.d6_common.errors import InfrastructureError, InvalidPrediction
from caesrbench.tasks.d6_common.evaluation import resource_profile, snapshot_submission, check_snapshot
from caesrbench.tasks.d6_common.metrics import load_version,invalid,aggregate_cases
from sandbox import run
from score import score_prediction

def evaluate(base, submission, out, split='hidden', workers=1, require_ready=True, cases=None):
    base, submission, out = map(Path, (base, submission, out))
    profile=resource_profile(workers)
    verify(base, require_ready)
    metric_version=load_version(base/'public','D6.2')
    assert not any((p.is_symlink() for p in submission.rglob('*'))), 'Symlink submission'
    frozen = files(submission)
    out.mkdir(parents=True, exist_ok=False)
    source = out / 'submission'
    frozen=snapshot_submission(submission,source)
    private = base / 'private'
    allcases = read(private / 'evaluation_cases.json')
    selected = {c: r for c, r in allcases.items() if split == 'all' or r['split'] == split}
    if cases is not None:
        from caesrbench.tasks.d6_common.independent import choose
        selected = {c: selected[c] for c in choose(list(selected),cases)}
    assert selected, 'Empty evaluation'
    write(out / 'evaluation_plan.json', dict(split=split, cases=list(selected), submission_manifest=frozen, timeout_s=EVALUATION_SECONDS, workers=workers, resources=profile))
    scores = {}

    def one(c, row):
        work = out / 'cases' / c
        work.mkdir(parents=True)
        shutil.copytree(source, work / 'submission')
        shutil.copy2(private / row['controls'], work / 'controls.json')
        result = run(work, base / 'public', ['python', '/public/run_material.py', '--material', '/work/submission/material.py', '--controls', '/work/controls.json', '--protocol', '/public/protocol.json', '--output', '/work/prediction'], EVALUATION_SECONDS,readonly_submission=True)
        write(work / 'execution.json', result)
        score = dict(status='failed', valid=False, usable=False)
        try:
            if result['exit_code'] != 0:
                raise InvalidPrediction('Execution failed: ' + str(result.get('resource_limit')) + ' ' + result['stderr'][-500:])
            score = run_judge(Path(__file__).with_name('score.py'), 'score_prediction', [work / 'prediction', private / row['truth']],keyword_arguments={'metric_version':metric_version})
        except InvalidPrediction as e:
            score['error'] = str(e)
            if metric_version:
                from caesrbench.tasks.d6_common.errors import reference_npz
                from caesrbench.tasks.d6_common.metrics import region_weights
                weights,_=region_weights(reference_npz(private/row['truth'])['xy'])
                score.update(invalid('D6.2',len(weights),weights=weights))
        score.update(case=c, split=row['split'])
        write(work / 'score.json', score)
        return (c, score)
    try:
        for c, specification in selected.items():
            c, row = one(c, specification)
            scores[c] = row
            print(c, row['valid'], row['usable'], flush=True)
        check_snapshot(source,frozen)
    except Exception as exc:
        write(out/'status.json',dict(status='incomplete',error_type=type(exc).__name__,error=str(exc),completed_cases=len(scores)))
        raise
    write(out / 'scores.json', scores)
    write(out/'status.json',dict(status='complete',cases=len(scores)))
    result=dict(completed=len(scores), valid=sum((r['valid'] for r in scores.values())), usable=sum((r['usable'] for r in scores.values())), all_usable=all((r['usable'] for r in scores.values())), submission_manifest_verified=True)
    if metric_version:
        result['continuous_metric']=aggregate_cases('D6.2',list(scores.values()),[n for n,r in allcases.items() if r['split']=='hidden'])
        result['continuous_metric']['scope']='selected case inventory; a subset is not the full hidden corpus'
    from caesrbench.tasks.d6_common.corpus import native_metadata
    result.update(native_metadata(base,[n for n,r in allcases.items() if r['split']=='hidden']))
    expected=[n for n,r in allcases.items() if r['split']=='hidden']
    result.update(task_id='D6.2',cases=list(scores.values()),expected_cases=expected,evaluated_cases=list(selected),complete_corpus=set(selected)==set(expected))
    if not result['complete_corpus']:result.update(score=None,primary_score=None)
    write(out / 'result.json', result)
    return scores
if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--base', default=str(DEFAULT))
    p.add_argument('--submission', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--split', choices=['demo', 'development', 'hidden', 'all'], default='hidden')
    p.add_argument('--workers', type=int, default=1)
    a = p.parse_args()
    evaluate(a.base, a.submission, a.out, a.split, a.workers)
