"""Independent D6 evaluation: admitted release + package + fresh output, no pilot state."""
import asyncio,importlib.util,json,os,sys,shutil
from pathlib import Path
from .evaluation import snapshot_submission,check_snapshot,write,resource_profile
from .corpus import native_metadata
from .metrics import load_version,invalid,aggregate_cases
from .errors import InvalidPrediction
from .judge import run_judge
ROOT=Path(__file__).resolve().parents[4]

def native_module(relative,name):
    path=ROOT/relative;sys.path.insert(0,str(path.parent))
    # Native scripts retain simple same-directory imports. A process owns one task.
    for key in ('common','sandbox','paths','pilot','verify','score'):sys.modules.pop(key,None)
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def choose(expected,cases):
    selected=list(expected) if cases is None else list(cases)
    if not selected or len(selected)!=len(set(selected)) or not set(selected)<=set(expected):raise ValueError('Unknown/duplicate evaluation cases')
    return selected

def evaluate(task,base,submission,output,*,runtime=None,cases=None,require_ready=True):
    base,submission,output=map(lambda p:Path(p).resolve(),(base,submission,output))
    if output.exists() or output.is_relative_to(base) or output.is_relative_to(submission):raise ValueError('Fresh output outside release and submission required')
    if require_ready:
        from .admission import verify
        verify(base,ROOT)
    corpus=json.loads((base/'corpus.json').read_text())
    if corpus['task_id']!=task:raise ValueError('Release task differs from requested task')
    selected=choose(corpus['cases'],cases)
    metadata=native_metadata(base,corpus['cases'])
    if task=='D6.1':
        from caesrbench.tasks.c2_common.session import evaluate as native
        if runtime is None:raise ValueError('D6.1 runtime required')
        return asyncio.run(native(base,runtime,submission,output,cases=selected))
    if task=='D6.2':
        module=native_module('scripts/d6_2/evaluate.py','d62_independent')
        return module.evaluate(base,submission,output,cases=selected,require_ready=require_ready)
    if task=='D6.5':
        module=native_module('scripts/d6_5_pilot/evaluate.py','d65_independent')
        return module.evaluate(base,submission,output,preflight=not require_ready,cases=selected)
    output.mkdir(parents=True);frozen=output/'submission';manifest=snapshot_submission(submission,frozen)
    write(output/'submission_manifest.json',manifest)
    write(output/'evaluation_plan.json',dict(task=task,release=str(base),cases=selected,expected_cases=corpus['cases'],submission_manifest=manifest,resources=resource_profile(),model_calls=0,session_required=False))
    rows=[]
    try:
        if task=='D6.3':
            os.environ['D63_RUN_DIR']=str(base);sandbox=native_module('scripts/d6_3_pilot/sandbox.py','d63_independent_sandbox');metric=load_version(base/'public',task)
            for case in selected:
                work=output/case;work.mkdir()
                argv=['python3','/public/predict.py','--process','/tmp/submission/process.py','--case','/tmp/case.json','--output','/work/prediction.json']
                result=sandbox.run(work,base/'public',argv,seconds=2400,extra_mounts=[(frozen,'/tmp/submission'),(base/'private_final'/(case+'.json'),'/tmp/case.json')]);write(work/'execution.json',result)
                if result['exit_code']!=0:score=dict(invalid(task,2,weights=[.5,.5]),valid=False,passed=False,reason='execution_failed',exit_code=result['exit_code'])
                else:
                    try:score=run_judge(ROOT/'scripts/d6_3/scoring.py','score',[base/'private_results'/case/'reference.json',work/'prediction.json'],read_json=True,keyword_arguments={'metric_version':metric})
                    except InvalidPrediction as exc:score=dict(invalid(task,2,weights=[.5,.5]),valid=False,passed=False,reason=str(exc))
                rows.append(dict(score,case=case));write(work/'score.json',rows[-1]);check_snapshot(frozen,manifest)
        elif task=='D6.4':
            os.environ.update(D64_PACKAGE_ROOT=str(base),D64_RUN_ROOT=str(output))
            for name in ('mechanics.npz','plan.json','public_manifest.json'):shutil.copy2(base/name,output/name)
            (output/'extra').symlink_to(base/'extra',target_is_directory=True)
            module=native_module('scripts/d6_4_task/evaluate_pilot.py','d64_independent')
            plans={r[0]:r for r in json.loads((base/'plan.json').read_text())['cases']}
            from .errors import reference_npz
            from .metrics import structure_weights
            weights=structure_weights(reference_npz(base/'mechanics.npz'))
            for case in selected:
                row=module.one(plans[case],frozen)
                score=row['evaluation']['full'] if row['valid'] else invalid(task,len(weights),weights=weights)
                rows.append(dict(score,case=case,valid=bool(row['valid']),native_execution=row));check_snapshot(frozen,manifest)
        else:raise ValueError('Unsupported D6 task')
        report=dict(task_id=task,status='complete' if len(selected)==len(corpus['cases']) else 'subset_diagnostic',cases=rows,**metadata,continuous_metric=aggregate_cases(task,rows,corpus['cases']),expected_cases=corpus['cases'],evaluated_cases=selected,complete_corpus=set(selected)==set(corpus['cases']),pass_count=sum(r.get('passed',False) for r in rows),model_calls=0,submission_manifest=manifest,cleanup_confirmed=True)
        if not report['complete_corpus']:report.update(score=None,primary_score=None)
        write(output/'result.json',report);return report
    except Exception as exc:
        write(output/'status.json',dict(status='incomplete',error_type=type(exc).__name__,error=str(exc),completed_cases=len(rows),model_calls=0));raise
