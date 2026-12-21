"""Frozen-submission, serial evaluation; trusted-input faults stop publication."""
import argparse,json,shutil,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from sandbox import run
from pilot import verify
from caesrbench.tasks.d6_common.budget import EVALUATION_SECONDS
from caesrbench.tasks.d6_common.judge import run_judge
from caesrbench.tasks.d6_common.errors import InfrastructureError,InvalidPrediction
from caesrbench.tasks.d6_common.evaluation import snapshot_submission,check_snapshot,resource_profile,write
from caesrbench.tasks.d6_5_permanent.score import aggregate
from caesrbench.tasks.d6_common.metrics import load_version,invalid


def evaluate(base,submission,out,*,preflight=False,cases=None):
    base=Path(base);verify(base,require_ready=not preflight)
    metric_version=load_version(base/'release-r2/public','D6.5')
    submission=Path(submission);out=Path(out);out.mkdir(parents=True,exist_ok=False)
    frozen=out/'submission'
    manifest=snapshot_submission(submission,frozen)
    write(out/'submission_manifest.json',manifest)
    from caesrbench.tasks.d6_common.independent import choose
    corpus=json.loads((base/'corpus.json').read_text())
    ids=choose(corpus['cases'],cases)
    write(out/'evaluation_plan.json',dict(cases=ids,resources=resource_profile(),
        submission_manifest=manifest,submission_origin='explicit independent evaluation input',
        execution_seconds_per_case=EVALUATION_SECONDS))
    rows=[]
    try:
        for case_id in ids:
            work=out/case_id;work.mkdir();shutil.copytree(frozen,work/'submission')
            result=run(work,base/'release-r2/public',base/'runtime',['python','-m','caesrbench.tasks.d6_5_permanent.runner','--inputs',f'/public/cases/{case_id}/inputs.json','--material','/work/submission/material.py','--out','/work/result'],EVALUATION_SECONDS,readonly_submission=True)
            write(work/'execution.json',result)
            if result['exit_code']!=0 or any(p.is_symlink() for p in work.rglob('*')):
                row=dict(case_id=case_id,valid=False,score=0.,failure='execution failure or unsafe output')
            else:
                try:row=run_judge(ROOT/'src/caesrbench/tasks/d6_5_permanent/score.py','score',[base/'release-r2/public/cases'/case_id/'inputs.json',work/'result/trajectory.npz',base/'release-r2/private'/(case_id+'.npz')],keyword_arguments={'metric_version':metric_version})
                except InvalidPrediction as exc:row=dict(case_id=case_id,valid=False,score=0.,failure=str(exc))
            if metric_version and 'metric_version' not in row:
                from caesrbench.tasks.d6_5_permanent.score import weights
                from caesrbench.tasks.d6_common.errors import reference_json
                d=reference_json(base/'release-r2/public/cases'/case_id/'inputs.json');w=weights(d['mesh']['rest'],d['mesh']['triangles'])
                row.update(invalid('D6.5',len(w),weights=w),legacy_score=0.)
            write(work/'score.json',row);rows.append(row)
        check_snapshot(frozen,manifest)
        result=aggregate(rows) if set(ids)==set(corpus['cases']) else dict(status='subset_diagnostic',cases=rows,valid_cases=sum(r['valid'] for r in rows),score=None,primary_score=None)
        if len(ids)!=len(corpus['cases']):
            from caesrbench.tasks.d6_common.metrics import aggregate_cases
            result['continuous_metric']=aggregate_cases('D6.5',[dict(r,case=r['case_id']) for r in rows],corpus['cases'])
        from caesrbench.tasks.d6_common.corpus import native_metadata
        result.update(native_metadata(base,corpus['cases']));result.update(expected_cases=corpus['cases'],evaluated_cases=ids,complete_corpus=set(ids)==set(corpus['cases']));write(out/'scores.json',result)
        write(out/'status.json',dict(status='complete',cases=len(rows)))
        return result
    except Exception as exc:
        write(out/'status.json',dict(status='incomplete',error_type=type(exc).__name__,error=str(exc),completed_cases=len(rows)))
        raise


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',default='artifacts/d6_5_pilot_v1');p.add_argument('--submission',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();print(json.dumps(evaluate(a.base,a.submission,a.out)))
