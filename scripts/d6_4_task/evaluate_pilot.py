"""Fresh attempts for every evaluation; immutable submissions and typed failures."""
from sandbox import *
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from caesrbench.tasks.d6_common.budget import EVALUATION_SECONDS
from caesrbench.tasks.d6_common.judge import run_judge
from caesrbench.tasks.d6_common.errors import InvalidPrediction
from caesrbench.tasks.d6_common.evaluation import attempt_directory,snapshot_submission,check_snapshot
from caesrbench.tasks.d6_common.metrics import load_version,invalid,aggregate_cases
import shutil,time


def one(row,source=None):
    metric_version=load_version(PUBLIC,'D6.4')
    name=row[0];dest=attempt_directory(OUT/'pilot_evaluation',name)
    work=dest/'work';work.mkdir()
    source=source or OUT/'pilot/submission'
    manifest=snapshot_submission(source,work/'submission')
    write(dest/'submission_manifest.json',manifest)
    controls=PRIVATE/'controls'/f'{name}.json';truth=PRIVATE/'results'/f'{name}.npz'
    if name.startswith('D'):
        controls=PUBLIC/'demos'/name/'controls.json';truth=ROOT/'artifacts/d6_4_preview_v2/results'/f'{name}.npz'
    spec=json.loads((work/'submission/submission.json').read_text());start=time.monotonic()
    r=run(work,PUBLIC,spec['command']+['--controls','/tmp/control.json','--output','/work/prediction.npz'],EVALUATION_SECONDS,extra_mounts=[(controls,'/tmp/control.json'),(work/'submission','/work/submission')])
    write(dest/'process.json',r)
    result=dict(case=name,group=row[4],attempt=str(dest),seconds=time.monotonic()-start,exit_code=r['exit_code'],valid=False)
    if r['exit_code']==0:
        try:
            result['evaluation']=run_judge(Path(__file__).with_name('score.py'),'evaluate',[work/'prediction.npz',truth],keyword_arguments={'metric_version':metric_version});result['valid']=True
        except InvalidPrediction as exc:result['error']=str(exc)
        except Exception as exc:
            write(dest/'status.json',dict(status='infrastructure_error',error=str(exc)));raise
    write(dest/'result.json',result)
    return result


def main():
    from caesrbench.tasks.d6_common.corpus import native_metadata
    corpus_metadata=native_metadata(ROOT,[r[0] for r in json.loads((OUT/'plan.json').read_text())['cases']])
    metric_version=load_version(PUBLIC,'D6.4')
    if (OUT/'pilot_evaluation.json').exists():raise FileExistsError('Complete evaluation already exists')
    pilot=json.loads((OUT/'pilot/result.json').read_text())
    if pilot['status']!='submitted':
        write(OUT/'pilot_evaluation.json',dict(status='no_frozen_submission',pilot=pilot,**corpus_metadata));return
    attempt=attempt_directory(OUT/'evaluation_snapshots','submission')
    source=attempt/'files'
    expected=json.loads((OUT/'pilot/submission_manifest.json').read_text())
    manifest=snapshot_submission(OUT/'pilot/submission',source,expected=expected)
    write(attempt/'manifest.json',manifest)
    cases=json.loads((OUT/'plan.json').read_text())['cases']
    try:
        results=[one(row,source) for row in cases]
        demo=[(name,0,0,0,'demo_replay') for name in json.loads((OUT/'plan.json').read_text()).get('demo_cases',['D01_pulses_x','D03_cross_xy','D05_orbit_ccw','D08_diagonal'])]
        diagnostics=[one(row,source) for row in demo]
        check_snapshot(source,manifest)
        report=dict(status='complete',cases=results,demo_replays=diagnostics,submission_manifest=manifest,invalid_cases_scored_zero=True)
        if metric_version:
            from caesrbench.tasks.d6_common.errors import reference_npz
            from caesrbench.tasks.d6_common.metrics import structure_weights
            weights=structure_weights(reference_npz(OUT/'mechanics.npz'))
            rows=[dict(r['evaluation']['full'] if r['valid'] else invalid('D6.4',len(weights),weights=weights),case=r['case']) for r in results]
            report['continuous_metric']=aggregate_cases('D6.4',rows,[r[0] for r in cases])
        report.update(corpus_metadata)
        write(OUT/'pilot_evaluation.json',report)
    except Exception as exc:
        write(attempt/'status.json',dict(status='incomplete',error=str(exc)));raise


if __name__=='__main__':main()
