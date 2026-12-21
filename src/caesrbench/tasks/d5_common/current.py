"""Model-free D5 inspection, integrity, scoring and task-native execution."""
import argparse,ast,asyncio,json,os,shutil,subprocess,sys
from pathlib import Path
from .contracts import PROFILES,VERSION
from .delivery import digest,inventory,write_json
ROOT=Path(__file__).resolve().parents[4]
DEFAULT=ROOT/'artifacts/d5_unified_v1_20261031_r12'
PROFILE=VERSION

def read(p):return json.loads(Path(p).read_text())
def write(p,v):Path(p).parent.mkdir(parents=True,exist_ok=True);write_json(p,v)
def reject_standalone_c1_dependency(paths):
    """Do not silently exclude the C1 CLI if a D5 dependency starts importing it."""
    module='caesrbench.runtime.c1_agent'
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(),filename=str(path))):
            direct=isinstance(node,ast.Import) and any(a.name==module for a in node.names)
            relative=isinstance(node,ast.ImportFrom) and (node.module==module or
                node.module in ('caesrbench.runtime',None) and any(a.name=='c1_agent' for a in node.names))
            dynamic=isinstance(node,ast.Call) and any(isinstance(a,ast.Constant) and a.value==module for a in node.args)
            if direct or relative or dynamic:raise ValueError('C1 launcher became an execution dependency: '+str(path))

def execution_sources():
    folders=['src/caesrbench/runtime','src/caesrbench/agents','src/caesrbench/perception',
             'src/caesrbench/tasks/c2_common','src/caesrbench/tasks/c2_visual','src/caesrbench/tasks/d4_common',
             'src/caesrbench/tasks/d4_1_rigid_collision','src/caesrbench/tasks/d4_2','src/caesrbench/tasks/d4_3_cloth']
    folders += [str(p.relative_to(ROOT)) for p in (ROOT/'src/caesrbench/tasks').glob('d5*') if p.is_dir()]
    folders += [str(p.relative_to(ROOT)) for p in (ROOT/'scripts').glob('d5*') if p.is_dir()]
    files={p for f in folders for p in (ROOT/f).rglob('*.py')};files.add(ROOT/'src/caesrbench/tasks/registry.py')
    # Standalone C1 CLI is not imported by any bound dependency and is not in
    # Kubernetes supervisor/stage transfer lists. Keep all actual shared runtime
    # modules (including D1/D2/D3 validator sources used by the supervisor).
    files.discard(ROOT/'src/caesrbench/runtime/c1_agent.py')
    reject_standalone_c1_dependency(files)
    from caesrbench.tasks.c2_registry import policy_sources
    files = set(files) | set(policy_sources(ROOT))
    return {str(p.relative_to(ROOT)):digest(p) for p in sorted(files)}

def public_path(candidate):return candidate/('package/public' if (candidate/'package').is_dir() else 'public')
def selected(task):
    from caesrbench.tasks.c2_common.release import selected as select_release
    return Path(select_release(task, ROOT/'doc/implementation/tasks/C2_CURRENT.json')['package'])

def reference_files(candidate,task=None):
    task=task or candidate.name
    result={}
    references=read(candidate/'references.json')
    if (candidate/'development_references.json').exists():references.update(read(candidate/'development_references.json'))
    if (candidate/'demo_references.json').exists():references.update(read(candidate/'demo_references.json'))
    core=(candidate/'corpus.json').exists() and read(candidate/'corpus.json').get('corpus_version')=='c2-core12-v1'
    for row in references.values():
        p=ROOT/row.get('trajectory',row.get('directory'))
        paths=[p] if p.is_file() else [f for f in p.rglob('*') if f.is_file() and f.suffix in ('.npz','.json')]
        if not p.exists() or not paths:raise FileNotFoundError(p)
        for f in paths:result[str(f.relative_to(ROOT))]=digest(f)
        if row.get('control'):
            control=ROOT/row['control'];result[str(control.relative_to(ROOT))]=digest(control)
    # These native adapters also read inputs outside references.json. Bind the
    # exact files they consume, including lookup indices and scoring geometry.
    extra=[]
    if task=='D5.2' and not core:
        index=ROOT/'doc/release/task_spec/D5.2/FIXED_CANDIDATE_CURRENT.json'
        extra=[ROOT/'artifacts/d5_2/challenge_20261023/probe_controls.json',index,
               ROOT/read(index)['reference']['D2_box_diagonal']['path']/'trajectory.npz']
    elif task=='D5.5':
        base=ROOT/'artifacts/d5_5/gpu_plugin_20261023'
        geometry=ROOT/'artifacts/d5_5/gpu_20261023/serial_surge'
        extra=[] if core else [base/'private_witness'/(case+'.json') for case in ('test_phase','test_reverse')]
        extra.append(geometry/'geometry.json')
        extra.extend(geometry/(part['name']+'.obj') for part in read(geometry/'geometry.json')['components'][7:])
    for p in extra:result[str(p.relative_to(ROOT))]=digest(p)
    if task=='D5.4':
        for folder in ['private_data/d5_4/qualification_20261022_r3','artifacts/d5_4/scoring_20261022_r1']:
            for p in (ROOT/folder).rglob('*'):
                if p.is_file() and p.suffix in ('.xml','.obj','.stl','.npz','.json'):result[str(p.relative_to(ROOT))]=digest(p)
    return result

def runtime_binding(task):
    if task=='D5.3':
        root=ROOT/'artifacts/d5_3/delivery_20261023_v2/bundle/runtime'
        manifest=root.parent.parent/'bundle_manifest.json'
    elif task=='D5.4':
        root=ROOT/'artifacts/d5_4/pilot_20261022_r1/runtime'
        manifest=root/'runtime_manifest.json'
    else:
        root=ROOT/'artifacts/d4_3/current/runtime'
        manifest=root/'runtime_manifest.json'
    result=dict(path=str(root.resolve()),manifest=str(manifest.resolve()),sha256=digest(manifest),
                verification='Native execution verifies runtime bytes before entering the sandbox')
    if task=='D5.4':
        from caesrbench.tasks.d5_4_towing.host_runtime import activate
        result['trusted_host_service']=activate()
    return result


def private_files(candidate):
    return {str(p.relative_to(candidate)):digest(p) for p in (candidate/'private').rglob('*') if p.is_file()}

def seal(task,candidate):
    if (candidate/'status.json').exists() and read(candidate/'status.json').get('pilot_ready'):
        raise ValueError('Never reseal an admitted candidate')
    public=public_path(candidate)
    record=dict(task_id=task,version=VERSION,public=inventory(public),references=reference_files(candidate,task),
                source=execution_sources(),config={name:digest(candidate/name) for name in ('references.json','cases.json','task_config.json','scoring_config.json','development_plan.json','development_references.json','demo_references.json','probe_controls.json','demo_controls.json','corpus.json','execution_binding.json') if (candidate/name).exists()},
                stage=inventory(candidate/'stage_code') if (candidate/'stage_code').exists() else {},
                private_code=private_files(candidate),runtime=runtime_binding(task),
                qualification_inherited=False)
    write(candidate/'maintenance_manifest.json',record)
    return record

def inspect(task,candidate=None):
    candidate=Path(candidate) if candidate else selected(task);public=public_path(candidate)
    return dict(task_id=task,candidate=str(candidate),public=str(public),contract=read(public/'contract.json'),
                cases=read(candidate/'cases.json'),status=read(candidate/'status.json'),
                controller={'D5.1':'c2_visual.session','D5.2':'scripts.d5_2.evaluate','D5.3':'scripts.d5_3_release.runtime',
                            'D5.4':'d5_4_towing.pilot','D5.5':'scripts.d5_5_gpu_plugin.score_pilot'}[task])

def check(task,candidate=None):
    result=inspect(task,candidate);root=Path(result['candidate']);record=read(root/'maintenance_manifest.json')
    if record['task_id']!=task or record['version']!=VERSION:raise ValueError('Wrong candidate identity')
    if inventory(Path(result['public']))!=record['public']:raise ValueError('Public hash mismatch')
    if record['source']!=execution_sources():raise ValueError('Execution source drift; build and verify a new candidate')
    if reference_files(root,task)!=record['references']:raise ValueError('Reference hash mismatch')
    for name,h in record['config'].items():
        if digest(root/name)!=h:raise ValueError('Configuration changed: '+name)
    if record['stage'] and inventory(root/'stage_code')!=record['stage']:raise ValueError('Stage code changed')
    if private_files(root)!=record['private_code']:raise ValueError('Private evaluation bundle changed')
    if runtime_binding(task)!=record['runtime']:raise ValueError('Runtime binding changed')
    if read(Path(result['public'])/'metric.json')!=result['contract']['metric']:raise ValueError('Metric contract mismatch')
    if (root/'corpus.json').exists():
        from caesrbench.tasks.c2_common.corpus import validate_candidate_manifest
        design_root=(ROOT/'artifacts').resolve().parent
        validate_candidate_manifest(read(root/'corpus.json'),root=design_root,config=read(root/'task_config.json') if (root/'task_config.json').exists() else None,public_manifest=read(Path(result['public'])/'corpus.json'),require_references=True)
        from .corpus_binding import verify_native_bindings
        result['native_corpus_binding']=verify_native_bindings(root,task,design_root)
    from .native_controller import verify as verify_native_controller
    result['native_execution_controller']=verify_native_controller(root,(ROOT/'artifacts').resolve().parent)
    launch_ready=False
    if result['status'].get('formal_launch_ready'):
        from caesrbench.tasks.c2_common.admission import validate
        validate(read(root/'admission.json'),admission_identity(task,root),diagnostic=False)
        launch_ready=True
    result.update(integrity_passed=True,launch_ready=launch_ready,scope='source/data/package integrity; formal launch readiness requires separately verified evidence-bound admission')
    return result

def admission_identity(task,candidate):
    """Bind the new technical receipt to its actual execution family."""
    candidate=Path(candidate)
    if task=='D5.1':
        from caesrbench.tasks.c2_visual.contract import source_identity
        return source_identity(candidate,(ROOT/'artifacts/d4_3/current/runtime').resolve())
    return dict(task_id=task,maintenance_manifest_sha256=digest(candidate/'maintenance_manifest.json'),
                corpus_sha256=digest(candidate/'corpus.json'),runtime=runtime_binding(task))


def require_pilot(task,candidate):
    """Integrity and model-pilot admission are independent, explicit gates."""
    candidate=Path(candidate);result=check(task,candidate)
    admission=candidate/'admission.json'
    if result.get('contract',{}).get('schema')=='c2-public-contract-2':
        from caesrbench.tasks.c2_common.admission import validate
        validate(read(admission),admission_identity(task,candidate),diagnostic=False)
        result.update(launch_ready=True,formal_launch_ready=True)
        return result
    if not result['status'].get('pilot_ready') or not admission.is_file():
        raise ValueError('New candidate requires its own model-pilot admission; historical qualification is not inherited')
    receipt=read(admission)
    if (receipt.get('passed') is not True or receipt.get('scope')!='model_pilot' or
        receipt.get('manifest_sha256')!=digest(candidate/'maintenance_manifest.json')):
        raise ValueError('Pilot admission does not bind this candidate/source/runtime')
    return result


def require_session(task,candidate,diagnostic_seconds=None):
    """A bounded authorized diagnostic is not a formal model-pilot admission."""
    if diagnostic_seconds is None:return require_pilot(task,candidate)
    if type(diagnostic_seconds) is not int or not 1<=diagnostic_seconds<=900:
        raise ValueError('Diagnostic development budget must be 1..900 seconds')
    result=check(task,candidate)
    if result.get('contract',{}).get('schema')=='c2-public-contract-2':
        from caesrbench.tasks.c2_common.admission import validate
        validate(read(Path(candidate)/'admission.json'),admission_identity(task,candidate),diagnostic=True)
    result.update(diagnostic_only=True,diagnostic_seconds=diagnostic_seconds,
                  pilot_qualification=False)
    return result


def zero(task,reason):return dict(valid=False,score=0.,whole_mean=0.,metric_version='c2-observable-v1:'+task,reason=str(reason),
                                  **{f'score_tail_{f}':0. for f in (10,25,50,100)})

def score_one(task,candidate,case,prediction):
    import numpy as np
    row=read(candidate/'references.json')[case];version='c2-observable-v1:'+task
    if task=='D5.1':
        from caesrbench.tasks.d5_0_v3.point_score import PointScorer
        pub=public_path(candidate);c=read(pub/'evaluation.json');ref=ROOT/row['directory']
        scorer=PointScorer(read(pub/'scene.json'),pub,c)
        try:pred=read(prediction)
        except (ValueError,OSError):pred=[]
        result=scorer.score_case(read(ref/'reference_states.json'),pred,read(ref/'output_times_s.json'),read(ref/'control.json'),c['scored_body_ids_by_test'][case])
        result['score']=result['score_percent'];result['score_units']='percent';return result
    if task=='D5.2':
        from scripts.d5_2.metric import load_trajectory,validate_reference,score
        ref=validate_reference(load_trajectory(ROOT/row['trajectory']))
        try:return score(load_trajectory(prediction,ref),ref,version)
        except (ValueError,OSError) as exc:return zero(task,exc)
    if task=='D5.3':
        from caesrbench.tasks.d5_3_chain.output_io import load_observables
        from caesrbench.tasks.d5_3_chain.scoring import score_trajectory,MetricConfig
        ref=ROOT/row['directory'];truth=load_observables(ref/'reference.npz')
        try:pred=load_observables(prediction)
        except (ValueError,OSError):pred={}
        return score_trajectory(pred,truth,read(ref/'controls.json')['knots'],metric=MetricConfig(version=version))
    if task=='D5.4':
        from caesrbench.tasks.d5_4_towing.scoring import SurfaceScorer
        from caesrbench.tasks.d5_4_towing.pilot import load_prediction
        model=ROOT/'private_data/d5_4/qualification_20261022_r3/scene.xml'
        scorer=SurfaceScorer(model,dict(np.load(ROOT/'artifacts/d5_4/scoring_20261022_r1/atlas.npz')),read(candidate/'scoring_config.json'))
        with np.load(ROOT/row['trajectory'],allow_pickle=False) as z:truth={k:z[k] for k in ('time_s','qpos','qvel')}
        scorer.points(truth) # Trusted schema/numerics checked before candidate handling.
        try:pred=truth if Path(prediction).resolve()==(ROOT/row['trajectory']).resolve() else load_prediction(prediction)
        except (ValueError,OSError):return zero(task,'invalid prediction')
        result=scorer.score(pred,truth)
        return result if result['valid'] else zero(task,result.get('reason'))
    from scripts.d5_5_gpu_plugin.score_pilot import score
    result=score(Path(prediction),ROOT/row['directory'],version)
    return result if result['valid'] else zero(task,result.get('reason'))


def score(task,candidate,predictions,output,self_reference=False,cases=None):
    from caesrbench.tasks.c2_common.metric import aggregate
    check(task,candidate);configuration=read(candidate/'cases.json');expected=configuration['cases'];chosen=expected if cases is None else list(cases)
    if len(set(chosen))!=len(chosen) or set(chosen)-set(expected):raise ValueError('Unknown/duplicate requested cases')
    rows=[];refs=read(candidate/'references.json')
    for case in chosen:
        if self_reference:
            ref=refs[case];path=ROOT/ref.get('trajectory',ref.get('directory'))
            if task=='D5.1':path=path/'reference_states.json'
            elif task=='D5.3':path=path/'reference.npz'
        else:path=Path(predictions)/case/('response_states.json' if task=='D5.1' else 'prediction.npz') if task!='D5.5' else Path(predictions)/case
        result=score_one(task,candidate,case,path);rows.append(dict(case=case,**result))
        write(Path(output)/case/'score.json',result)
    report=aggregate(rows,expected,configuration['weights']);report.update(task_id=task,metric_version='c2-observable-v1:'+task,self_reference=self_reference)
    if (Path(candidate)/'corpus.json').exists():
        from caesrbench.tasks.c2_common.corpus import report_metadata
        report.update(report_metadata(read(Path(candidate)/'corpus.json')))
    write(Path(output)/'report.json',report);return report


class D5Task:
    profile=PROFILE;benchmark_eligible=False
    def __init__(self,task_id,case_dir=None):
        if task_id not in PROFILES:raise ValueError('Unknown D5 task')
        self.task_id=task_id;self.case_dir=Path(case_dir) if case_dir else selected(task_id)
    def inspect(self):return inspect(self.task_id,self.case_dir)
    def check(self):return check(self.task_id,self.case_dir)
    def evaluate(self,submission,*,output,cases=None):
        from .execution import evaluate
        return evaluate(self.task_id,self.case_dir,Path(submission),Path(output),cases=cases)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['list','inspect','check','score','evaluate'])
    p.add_argument('task',nargs='?',choices=list(PROFILES));p.add_argument('--candidate',type=Path);p.add_argument('--predictions',type=Path);p.add_argument('--submission',type=Path);p.add_argument('--output',type=Path);p.add_argument('--self-reference',action='store_true');p.add_argument('--cases',nargs='+')
    a=p.parse_args()
    if a.action=='list':result=[dict(task_id=t,profile=VERSION,kind=v['kind']) for t,v in PROFILES.items()]
    else:
        if not a.task:p.error('task required')
        candidate=a.candidate or selected(a.task)
        if a.action in ('score','evaluate'):
            if not a.output or a.output.exists():p.error('fresh --output required')
            if a.action=='score':
                if not a.self_reference and not a.predictions:p.error('--predictions required')
                result=score(a.task,candidate,a.predictions,a.output,a.self_reference,a.cases)
            else:
                if not a.submission:p.error('--submission required')
                result=D5Task(a.task,candidate).evaluate(a.submission,output=a.output,cases=a.cases)
        else:result=globals()[a.action](a.task,candidate)
    print(json.dumps({k:v for k,v in result.items() if k not in ('cases','contract')} if isinstance(result,dict) else result,indent=2,allow_nan=False))

if __name__=='__main__':main()
