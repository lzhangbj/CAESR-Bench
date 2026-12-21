"""One model-free maintainer entry for D4 inspection, validation and evaluation."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from .contracts import PROFILES
from caesrbench.tasks.c2_visual.contract import digest, inventory
ROOT=Path(__file__).resolve().parents[4]
PROFILE='d4-maintenance-r1'


def selected(task):
    if task not in PROFILES:raise ValueError('Unknown D4 task')
    from caesrbench.tasks.c2_common.release import selected as select_release
    row=select_release(task, ROOT/'doc/implementation/tasks/C2_CURRENT.json')
    explicit=row.get('package') or row.get('candidate')
    if explicit:return ROOT/explicit
    path=ROOT/row['root']
    return path/'candidate' if task=='D4.5' else path


def execution_sources():
    """Conservative binding: retain dynamic provider/backend dependency coverage."""
    directories=['src/caesrbench/tasks/c2_common','src/caesrbench/tasks/c2_visual','src/caesrbench/tasks/d4_common',
        'src/caesrbench/tasks/d4_1_plant','src/caesrbench/tasks/d4_2_pneumatic','src/caesrbench/tasks/d4_3_cloth',
        'src/caesrbench/tasks/d4_1_rigid_collision','src/caesrbench/tasks/d4_2',
        'src/caesrbench/runtime','src/caesrbench/agents','src/caesrbench/perception',
        'scripts/d4_1_plant','scripts/d4_2_pneumatic/cluster','scripts/d4_3_pilot','scripts/d4_4_pilot_v1','scripts/d4_5_gyro_task/stage','scripts/d4_maintenance']
    files=[p for d in directories for p in sorted((ROOT/d).rglob('*.py'))]
    files += [ROOT/p for p in ['src/caesrbench/tasks/registry.py','scripts/d4_4/current.py','scripts/d4_5_gyro_task/release_cli.py','scripts/d4_5_gyro_task/verify_current.py','scripts/d4_5_gyro_task/pilot.py']]
    from caesrbench.tasks.c2_registry import policy_sources
    files = set(files) | set(policy_sources(ROOT))
    return {str(p.relative_to(ROOT)):digest(p) for p in sorted(files)}


def check_core_inputs(task,candidate,public,corpus,root):
    """Compare frozen authored controls to the bytes actually consumed by native stages."""
    design=json.loads((root/corpus['design']['path']).read_text());bound=[]
    liquid={r['id']:r for r in json.loads((candidate/'private/cases.json').read_text())} if task=='D4.4' else {}
    for row in design['samples']:
        if row['role']=='extended_test':continue
        name=row['native_case_id'];source=root/row['control_identity']['path'];demo=row['role']=='demo'
        if task=='D4.4':
            authored=json.loads(source.read_text());actual=json.loads((public/'controls'/(name+'.json')).read_text()) if demo else liquid[name]
            if any(actual.get(k)!=authored.get(k) for k in ('left','right')):raise ValueError('Liquid controls differ from design: '+name)
            if not demo and actual.get('group')!=row['group']:raise ValueError('Liquid native group differs')
            target=public/'controls'/(name+'.json') if demo else candidate/'private/cases.json'
        else:
            filename={'D4.1':'control.json','D4.2':'control.json' if demo else 'query.json','D4.3':'controls.npz','D4.5':'input.json'}[task]
            target=public/'demos'/name/filename if demo else candidate/('cases' if task=='D4.3' else 'package/private/cases')/name/filename
            if digest(target)!=row['control_identity']['sha256']:raise ValueError('Native control differs from design: '+name)
        if task=='D4.3':
            import numpy as np
            controls=np.load(target);derived=np.load(public/'demos'/name/'input.npz' if demo else candidate/'inputs'/name/'input.npz')
            if any(not np.array_equal(controls[k],derived[k]) for k in controls.files):raise ValueError('Derived cloth input differs from control: '+name)
            if not np.array_equal(derived['output_times_s'],np.arange(201)*.04):raise ValueError('Derived cloth clock differs')
            from caesrbench.tasks.d4_3_cloth.config import material_points
            if set(derived.files)!=set(controls.files)|{'output_times_s','material_points_m'} or not np.array_equal(derived['material_points_m'],material_points()):raise ValueError('Derived cloth sites/fields differ')
        reference=root/row['reference_identity']['path']
        if not demo:
            if task=='D4.4':
                receipt=json.loads(reference.read_text())
                actual_reference=candidate/'private/reference'/name
                if not receipt.get('passed') or len(receipt.get('frames',[]))!=193:raise ValueError('Incomplete authored liquid reference')
                if any(digest(actual_reference/'states'/f"{r['frame']:04d}.npz")!=r['sha256'] for r in receipt['frames']):raise ValueError('Liquid reference differs from design')
            else:
                import numpy as np
                source_values=np.load(reference)
                if task=='D4.1':
                    actual_reference=candidate/'package/private/cases'/name/'reference.npz'
                    if digest(actual_reference)!=row['reference_identity']['sha256']:raise ValueError('Plant reference differs from design')
                else:
                    actual_reference=candidate/('truth' if task=='D4.3' else 'package/private/cases')/name/('truth.npz' if task in ('D4.2','D4.3') else 'reference.npz')
                    actual_values=np.load(actual_reference)
                    if task=='D4.2':
                        y=source_values['full_state'];expected=dict(times=source_values['times'][::4],position_m=y[::4,:3],quaternion_xyzw=y[::4,3:7],reservoir_pressure_Pa=y[::4,25:28]*1e5)
                    elif task=='D4.3':
                        ids=json.loads((candidate/'private_material_mapping.json').read_text())['ids'];expected=dict(times_s=source_values['times_s'],positions=source_values['positions'][:,ids])
                    else:expected={k:source_values[k] for k in ('time','xpos','xquat')}
                    if set(actual_values.files)!=set(expected) or any(not np.array_equal(actual_values[k],v) for k,v in expected.items()):raise ValueError('Native scored reference differs from design: '+name)
        bound.append(dict(case=name,role=row['role'],actual_control_sha256=digest(target),reference_bound=True))
    return dict(passed=True,cases=bound,scope='Exact native control binding; full references/stage outputs remain bound by admission')

def inspect(task,candidate=None):
    candidate=Path(candidate) if candidate else selected(task)
    public=candidate/('package/public' if (candidate/'package').exists() else 'public')
    contract=json.loads((public/'contract.json').read_text())
    return dict(task_id=task,candidate=str(candidate),public=str(public),contract=contract,
        controller={'D4.1':'c2_visual.session','D4.2':'d4_2_pneumatic.task','D4.3':'scripts/d4_3_pilot/pipeline.py',
                    'D4.4':'scripts/d4_4_pilot_v1/evaluate.py','D4.5':'c2_visual.session'}[task],
        runtime='artifacts/d4_4/runtimes/gpu/rootfs' if task=='D4.4' else 'artifacts/d4_3/current/runtime',
        check_command=f'PYTHONPATH=src python -m caesrbench.tasks.d4_common.current check {task}',
        evaluation_command=f'PYTHONPATH=src python -m caesrbench.tasks.d4_common.current evaluate {task} --submission PATH --output NEW_PATH',
        model_calls=0,agent_run='task launcher owns model runs; this integrity CLI performs no provider/authentication action')


def check(task,candidate=None):
    result=inspect(task,candidate);candidate=Path(result['candidate']);public=Path(result['public'])
    record=json.loads((candidate/'maintenance_manifest.json').read_text())
    if record['task_id']!=task:raise ValueError('Wrong task manifest')
    if inventory(public)!=record['public_sha256']:raise ValueError('Public files changed')
    private=candidate/('package/private' if (candidate/'package').exists() else 'private' if task=='D4.4' else 'truth')
    if inventory(private)!=record['private_sha256']:raise ValueError('Private data changed')
    cfg=candidate/('task_config.json' if (candidate/'task_config.json').exists() else 'plan.json')
    if digest(cfg)!=record['config_sha256']:raise ValueError('Task configuration changed')
    config=json.loads(cfg.read_text())
    if config.get('corpus_version') is not None:
        from caesrbench.tasks.c2_common.corpus import validate_candidate_manifest
        if record.get('corpus_sha256')!=digest(candidate/'corpus.json'):raise ValueError('Corpus manifest changed')
        corpus=json.loads((candidate/'corpus.json').read_text())
        native=dict(config)
        if task=='D4.3':native.update(task_id=task,cases=[r['id'] for r in config['cases']])
        if task=='D4.4':native.update(task_id=task,cases=[r['id'] for r in json.loads((candidate/'private/cases.json').read_text())])
        design_relative=Path(corpus['design']['path'])
        from caesrbench.tasks.c2_common.release import corpus_root
        design_root=corpus_root(candidate,design_relative)
        validate_candidate_manifest(corpus,root=design_root,config=native,public_manifest=json.loads((public/'corpus.json').read_text()),require_references=True)
        result['core_input_binding']=check_core_inputs(task,candidate,public,corpus,design_root)
        if set(p.name for p in (public/'demos').iterdir())!=set(corpus['demo_cases']):raise ValueError('Demo inventory changed')
        actual_cases=private/'cases' if task in ('D4.1','D4.2','D4.5') else private
        if task!='D4.4' and set(p.name for p in actual_cases.iterdir())!=set(corpus['cases']):raise ValueError('Native private corpus differs')
    if record.get('native_inputs_sha256') is not None and inventory(candidate/'inputs')!=record['native_inputs_sha256']:raise ValueError('Native batch inputs changed')
    if record['stage_sha256'] and inventory(candidate/'stage_code')!=record['stage_sha256']:raise ValueError('Stage files changed')
    if record.get('maintenance_sources',record.get('execution_sources'))!=execution_sources():raise ValueError('Maintained execution source changed; refresh/validate a new candidate')
    if result['contract'].get('tail_metric'):
        from .tail_metrics import validate_fraction
        declared=json.loads(cfg.read_text())['tail_metric']
        public_metric=json.loads((public/'tail_metric.json').read_text())
        if declared!=public_metric or declared!=result['contract']['tail_metric']:raise ValueError('Tail metric configuration mismatch')
        validate_fraction(declared['tail_fraction'])
        from .contracts import tail_contract
        expected=tail_contract(task, declared['tail_fraction'])
        if config.get('corpus_version')=='c2-core12-v1':
            expected['case_aggregation']='Equal mean of 12 cases; do not select worst cases again'
            expected['units']=expected['units'].replace('all 24 cases','all 12 cases').replace('7/8 cases','10/12 cases')
        if declared != expected:
            raise ValueError('Metric policy differs from the maintained scorer')
    if result['contract']['stages']['development']['seconds']!=6000:raise ValueError('Development budget must be 100 minutes')
    if record.get('execution_binding'):
        from .execution_binding import verify
        result['execution_binding']=verify(candidate,task,record['execution_binding'])
    result.update(integrity_passed=True,qualification='local candidate integrity only',launch_ready=False,
                  metric_unchanged=not bool(result['contract'].get('tail_metric')),metric_version=result['contract'].get('tail_metric',{}).get('metric_version'),source_identity_scope='conservative dynamic-dependency closure')
    return result


class D4Task:
    profile=PROFILE
    benchmark_eligible=False
    def __init__(self,task_id,case_dir=None):
        if task_id not in PROFILES:raise ValueError('Unknown task')
        self.task_id=task_id;self.case_dir=Path(case_dir) if case_dir else selected(task_id)
    def inspect(self):return inspect(self.task_id,self.case_dir)
    def check(self):return check(self.task_id,self.case_dir)
    def evaluate(self,submission,*,output,runtime=ROOT/'artifacts/d4_3/current/runtime'):
        checked=self.check();contract=checked['contract']
        from .reports import write as write_report
        output=Path(output).resolve();submission=Path(submission).resolve()
        if output.exists() or output.is_relative_to(self.case_dir.resolve()):raise ValueError('Use a fresh evaluation directory outside the candidate')
        binding=checked.get('execution_binding')
        if binding:
            controller=Path(binding['controller']);env=dict(os.environ,PYTHONPATH=str(controller/'src'),PYTHONDONTWRITEBYTECODE='1')
            if self.task_id in ('D4.1','D4.2','D4.5'):
                code='import asyncio,json,sys;from pathlib import Path;from caesrbench.tasks.c2_visual.session import evaluate;c,r,s,o=map(Path,sys.argv[1:]);result=asyncio.run(evaluate(c,r,s,o))'
                if self.task_id=='D4.2':code+=';from caesrbench.tasks.d4_2_pneumatic.evaluate import finalize_result;finalize_result(result,c,o)'
                if self.task_id=='D4.5':code+=';count=sum(bool(r["details"].get("successful")) for r in result["cases"]);result.update(successful_cases=count,successful=result["complete_corpus"] and all(r["valid"] for r in result["cases"]) and count>=10);(o/"report.json").write_text(json.dumps(result,indent=2)+"\\n")'
                command=[sys.executable,'-c',code,str(self.case_dir.resolve()),binding['runtime'],str(submission),str(output)]
            else:
                name='d4_3_pilot' if self.task_id=='D4.3' else 'd4_4_pilot_v1';env['D43_RUN_DIR' if self.task_id=='D4.3' else 'D44_RUN_DIR']=str(self.case_dir.resolve());command=[sys.executable,str(controller/'scripts'/name/'evaluate_current.py'),'--submission',str(submission),'--output',str(output)]
            subprocess.run(command,check=True,env=env,cwd=controller)
            return write_report(json.loads((output/'report.json').read_text()),contract,output)
        if self.task_id in ('D4.1','D4.2','D4.5'):
            from caesrbench.tasks.c2_visual.session import evaluate
            result=asyncio.run(evaluate(self.case_dir,Path(runtime).resolve(),submission,output))
            if self.task_id=='D4.2':
                from caesrbench.tasks.d4_2_pneumatic.evaluate import finalize_result
                result=finalize_result(result,self.case_dir,output)
            if self.task_id=='D4.5':
                count=sum(bool(r['details'].get('successful')) for r in result['cases'])
                result.update(successful_cases=count,successful=result['complete_corpus'] and all(r['valid'] for r in result['cases']) and count>=10)
                (output/'report.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
            return write_report(result,contract,output)
        controller='d4_3_pilot' if self.task_id=='D4.3' else 'd4_4_pilot_v1'
        env=dict(os.environ,PYTHONPATH=str(ROOT/'src'),PYTHONDONTWRITEBYTECODE='1')
        if self.task_id=='D4.3':env['D43_RUN_DIR']=str(self.case_dir)
        else:env['D44_RUN_DIR']=str(self.case_dir.resolve())
        subprocess.run([sys.executable,str(ROOT/'scripts'/controller/'evaluate_current.py'),
                        '--submission',str(submission),'--output',str(output)],check=True,env=env,cwd=ROOT)
        return write_report(json.loads((output/'report.json').read_text()),contract,output)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['list','inspect','check','evaluate'])
    parser.add_argument('task',nargs='?',choices=list(PROFILES));parser.add_argument('--submission',type=Path);parser.add_argument('--output',type=Path)
    args=parser.parse_args(argv)
    if args.action=='list':result=[inspect(task) for task in PROFILES]
    else:
        if not args.task:parser.error('task is required')
        task=D4Task(args.task)
        if args.action=='evaluate':
            if not args.submission or not args.output:parser.error('evaluate requires --submission and --output')
            result=task.evaluate(args.submission,output=args.output)
        else:result=getattr(task,args.action)()
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':main()
