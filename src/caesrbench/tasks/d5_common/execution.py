"""D5 adapters retain native isolation/ABI; share freeze, identity and result rules."""
import asyncio,json,os,shutil,subprocess,sys
from pathlib import Path
from .current import ROOT,check,read,write,public_path,score_one,zero
from caesrbench.tasks.c2_common.submission import freeze,inventory,describe
from caesrbench.tasks.c2_common.metric import aggregate

def corpus_binding(candidate,task):
    """Validate the actual native selection before any sandbox or submission work."""
    candidate=Path(candidate);path=candidate/'corpus.json'
    if not path.exists():return {}
    from caesrbench.tasks.c2_common.corpus import validate_config,report_metadata,canonical_groups
    corpus=read(path)
    if not validate_config(corpus) or corpus['task_id']!=task:raise ValueError('Invalid native corpus task/version')
    declared=read(candidate/'cases.json');contract=read(public_path(candidate)/'contract.json')
    if declared['cases']!=corpus['cases'] or declared.get('corpus_version')!=corpus['corpus_version']:raise ValueError('Native cases differ from corpus')
    if declared['weights']!=[corpus['case_weights'][c] for c in corpus['cases']]:raise ValueError('Native weights differ from corpus')
    if canonical_groups(declared.get('case_groups'))!=canonical_groups(corpus['case_groups']):raise ValueError('Native groups differ from corpus')
    for key in ('corpus_version','demo_cases','case_groups','case_weights'):
        if contract.get(key)!=corpus[key]:raise ValueError('Native public contract differs from corpus: '+key)
    return report_metadata(corpus)


def evaluate(task,candidate,submission,output,cases=None):
    candidate,submission,output=map(lambda p:Path(p).resolve(),(candidate,submission,output))
    corpus_metadata=corpus_binding(candidate,task)
    checked=check(task,candidate);public=public_path(candidate);contract=checked['contract']
    if output.exists() or output.is_relative_to(candidate):raise ValueError('Fresh output outside candidate required')
    declared=read(candidate/'cases.json');expected=declared['cases'];chosen=expected if cases is None else list(cases)
    if not chosen or len(set(chosen))!=len(chosen) or set(chosen)-set(expected):raise ValueError('Unknown/duplicate cases')
    output.mkdir(parents=True);frozen=output/'submission'
    receipt=freeze(submission,frozen,**contract['submission']['check_policy']);write(output/'submission_receipt.json',receipt)
    write(output/'submission_description.json',describe(contract,receipt))
    from .delivery import digest
    write(output/'candidate_binding.json',dict(candidate=str(candidate),manifest_sha256=digest(candidate/'maintenance_manifest.json')))
    write(output/'plan.json',dict(task_id=task,candidate=str(candidate),cases=chosen,metric_version=contract['metric']['metric_version'],model_calls=0))
    rows=[]
    try:
        if task=='D5.1':
            from caesrbench.tasks.c2_visual.session import evaluate as run
            if (candidate/'execution_binding.json').exists():
                from .native_controller import evaluate as delegated
                native=delegated(candidate,frozen,output/'native',chosen,(ROOT/'artifacts').resolve().parent)
            else:
                native=asyncio.run(run(candidate,(ROOT/'artifacts/d4_3/current/runtime').resolve(),frozen,output/'native',cases=chosen))
            write(output/'native_report.json',native)
            for row in native['cases']:
                details=row.get('details',row);r=dict(details);r['score']=r.get('score_percent',100*row['score']);r['case']=row['case'];r['score_units']='percent'
                rows.append(r)
        elif task=='D5.2':
            from scripts.d5_2.evaluate import rollout,HIST
            from scripts.d5_2.tools import validate
            params=validate(frozen)['params'];bundle=output/'scoring_bundle';shutil.copytree(frozen,bundle)
            core=contract.get('corpus_version')=='c2-core12-v1'
            controls=read(candidate/'probe_controls.json') if core else read(HIST/'probe_controls.json')
            refs=read(candidate/'references.json')
            demo_refs=read(candidate/'demo_references.json') if core else {}
            for c,control in controls.items():write(bundle/(c+'.json'),control)
            gate=asyncio.run(rollout(0,'D2_box_diagonal',False,bundle,params,output,public,**({'reference_path':ROOT/demo_refs['D2_box_diagonal']['trajectory']} if core else {})))
            write(output/'gate.json',gate)
            if not gate.get('cleanup_confirmed') or gate.get('failure')=='infrastructure_failure':raise RuntimeError('Demo gate infrastructure failure')
            if not gate['valid']:
                rows=[dict(case=c,**zero(task,'Public demo validity gate failed; probe not executed'),probe_status='not_executed') for c in chosen]
            else:
                shutil.copy2(output/'evaluation/0/demo_D2_box_diagonal/build/candidate.so',bundle/'candidate.so')
                for c in chosen:
                    native=asyncio.run(rollout(0,c,True,bundle,params,output,public,**({'shape_case':refs[c]['shape_id'],'reference_path':ROOT/refs[c]['trajectory']} if core else {})))
                    if not native.get('cleanup_confirmed') or native.get('failure')=='infrastructure_failure':raise RuntimeError('Probe infrastructure failure')
                    r=native['metric'] if native['valid'] else zero(task,native.get('failure','solver invalid'))
                    rows.append(dict(r,case=c,passed=native['success']))
        elif task=='D5.3':
            from scripts.d5_3_release.runtime import run
            bundle=ROOT/'artifacts/d5_3/delivery_20261023_v2/bundle';refs=read(candidate/'references.json')
            from .delivery import digest
            actual_runtime={str(p.relative_to(bundle/'runtime')):({'symlink':str(p.readlink())} if p.is_symlink() else digest(p))
                            for p in sorted((bundle/'runtime').rglob('*')) if p.is_symlink() or p.is_file()}
            expected_runtime={n.removeprefix('runtime/'):v for n,v in read(bundle.parent/'bundle_manifest.json').items() if n.startswith('runtime/')}
            if actual_runtime!=expected_runtime:raise RuntimeError('D5.3 runtime byte inventory mismatch')
            for c in chosen:
                work=output/'runs'/c;work.mkdir(parents=True);inputs=work/'case';inputs.mkdir();(work/'submission').mkdir()
                ref=ROOT/refs[c]['directory']
                for name in ('initial_state.npz','controls.json'):shutil.copy2(ref/name,inputs/name)
                argv=receipt['command']+['--initial','/work/case/initial_state.npz','--controls','/work/case/controls.json','--output','/work/prediction.npz']
                native=run(bundle,work,public,argv,mounts=[(frozen,'/work/submission'),(inputs,'/work/case')],seconds=1800)
                write(work/'execution.json',native)
                if native['stderr'].lstrip().startswith(('bwrap:','taskset:')):raise RuntimeError('Sandbox startup failed: '+native['stderr'][:500])
                r=score_one(task,candidate,c,work/'prediction.npz') if native['exit_code']==0 else zero(task,'timeout' if native['timeout'] else 'execution_failure')
                rows.append(dict(case=c,**r))
        elif task=='D5.4':
            import numpy as np
            from caesrbench.tasks.d5_4_towing.pilot import run_and_score,load_prediction
            atlas=dict(np.load(ROOT/'artifacts/d5_4/scoring_20261022_r1/atlas.npz'));config=read(candidate/'scoring_config.json');refs=read(candidate/'references.json')
            for c in chosen:
                r=run_and_score(candidate/'private/evaluation_bundle',ROOT/'private_data/d5_4/qualification_20261022_r3/scene.xml',frozen,c,output/'runs'/c,
                                {k:v for k,v in dict(np.load(ROOT/refs[c]['trajectory'],allow_pickle=False)).items() if k in ('time_s','qpos','qvel')},atlas,config)
                if not r['execution'].get('cleanup'):raise RuntimeError('Component service cleanup failure')
                value=r['score'] if r['score']['valid'] else zero(task,r['score'].get('status'))
                rows.append(dict(case=c,**value))
        elif task=='D5.5' and contract.get('corpus_version')=='c2-core12-v1':
            from scripts.d5_core12.d55_evaluate import evaluate as run
            native=asyncio.run(run(candidate,frozen,output/'native',chosen))
            for item in native:
                if not item.get('completed') or not item.get('cleanup_confirmed'):raise RuntimeError('Incomplete native GPU case')
                rows.append(dict(item) if item['valid'] else dict(case=item['case'],**zero(task,item.get('reason'))))
        else:
            if chosen!=expected:raise ValueError('D5.5 legacy native runner requires both cases')
            command=[sys.executable,str(ROOT/'scripts/d5_5_gpu_plugin/score_pilot.py'),'--pilot',str(output),'--out',str(output/'native'),'--public',str(public),'--metric-version','c2-observable-v1:D5.5']
            with (output/'native.log').open('w') as log:
                proc=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
            native=read(output/'native/summary.json')
            if proc.returncode or not native.get('completed') or not native.get('cleanup_confirmed'):raise RuntimeError('Native GPU evaluation failed: '+str(native.get('error')))
            for c in chosen:
                value=native['cases'][c];rows.append(dict(case=c,**(value if value['valid'] else zero(task,value.get('reason')))))
        if inventory(frozen)!=receipt['files']:raise RuntimeError('Frozen submission changed')
        report=aggregate(rows,expected,declared['weights'])
        report.update(task_id=task,corpus_version=contract.get('corpus_version'),metric_version=contract['metric']['metric_version'],model_calls=0,submission_unchanged=True)
        report.update(corpus_metadata)
        if (candidate/'corpus.json').exists():
            from caesrbench.tasks.c2_common.reporting import attach_scores
            attach_scores(report,read(candidate/'corpus.json'),task_id=task)
        if task=='D5.2':
            report.update(public_demo_gate=gate,executed_probes=sum(r.get('probe_status')!='not_executed' for r in rows),
                          probe_cases_not_executed=[r['case'] for r in rows if r.get('probe_status')=='not_executed'])
        write(output/'report.json',report);return report
    except BaseException as exc:
        failed=dict(task_id=task,status='infrastructure_failure',complete_corpus=False,error=type(exc).__name__+': '+str(exc),cases=rows,model_calls=0,**corpus_metadata)
        if (candidate/'corpus.json').exists():
            from caesrbench.tasks.c2_common.reporting import attach_scores
            attach_scores(failed,read(candidate/'corpus.json'),task_id=task)
        write(output/'report.json',failed)
        raise
