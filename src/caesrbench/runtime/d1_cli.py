"""Static maintainer preparation/data-only diagnostics; never calls a coding agent."""
import argparse,json
from pathlib import Path
from caesrbench.runtime.d1_profiles import TASKS
from caesrbench.tasks.d1_static_task import StaticReconstructionTask

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    preflight=sub.add_parser('preflight');preflight.add_argument('--task',choices=('D1.1','D1.2','D1.3','D1.5'),required=True);preflight.add_argument('--case',type=Path,required=True)
    prep=sub.add_parser('prepare');prep.add_argument('--task',choices=TASKS,required=True);prep.add_argument('--source',type=Path,required=True);prep.add_argument('--output',type=Path,required=True);prep.add_argument('--options',type=Path,help='Task-specific maintainer preparation options JSON')
    ev=sub.add_parser('evaluate');ev.add_argument('--task',choices=TASKS,required=True);ev.add_argument('--case',type=Path,required=True);ev.add_argument('--capture',type=Path,required=True);ev.add_argument('--output',type=Path,required=True);ev.add_argument('--samples',type=int,default=2000);ev.add_argument('--model-dir',type=Path);ev.add_argument('--accepted-body-sha256')
    for name in ('prepare-scene','build','judge'):
        stage=sub.add_parser(name);stage.add_argument('--task',choices=TASKS,required=True);stage.add_argument('--case',type=Path,required=True);stage.add_argument('--output',type=Path,required=True);stage.add_argument('--input',type=Path,required=True);stage.add_argument('--model-dir',type=Path);stage.add_argument('--accepted-body-sha256');stage.add_argument('--setup-seconds',type=int,default=2100)
        if name=='judge':
            gate=stage.add_mutually_exclusive_group()
            gate.add_argument('--official',action='store_true',help='D1.3/D1.4/D1.5: require current verified qualification; does not select/publish results')
            gate.add_argument('--qualified',action='store_true',help='D1.2: require verified qualification for a capture-only measurement, not an official agent result')
    a=p.parse_args(argv)
    task=StaticReconstructionTask(a.task,getattr(a,'case',None)) if a.task!='D1.1' else None
    if a.command=='preflight':
        if a.task=='D1.1':
            from caesrbench.tasks.d1_1_primitive_scene.readiness import status
            r=status(a.case)
        elif a.task=='D1.2':
            from caesrbench.tasks.d1_2_complex_object.readiness import status
            r=status(a.case)
        elif a.task=='D1.5':
            from caesrbench.tasks.d1_5_street.readiness import status
            r=status(a.case)
        else:
            from caesrbench.tasks.d1_3_rigid_objects.readiness import status
            r=status(a.case,verify_digest=True)
        print(json.dumps(r,allow_nan=False));return 0 if r['ready'] else 2
    elif a.command=='prepare':
        task.prepare(a.source,a.output,**(json.loads(a.options.read_text()) if a.options else {}));r=dict(status='prepared_engineering',task_id=a.task,case=str(a.output),official_run=False)
    elif a.command in ('prepare-scene','build','judge'):
        qualification=None
        if getattr(a,'qualified',False):
            if a.task!='D1.2':p.error('--qualified is supported here only for D1.2')
            from caesrbench.tasks.d1_2_complex_object.readiness import require_ready
            try:qualification=require_ready(a.case)
            except ValueError as error:p.error(str(error))
        if getattr(a,'official',False):
            if a.task=='D1.2':
                p.error('Official D1.2 agent results require caesrbench.runtime.d1_2_evaluation; use --qualified for a capture-only measurement')
            elif a.task=='D1.3':
                from caesrbench.tasks.d1_3_rigid_objects.readiness import require_ready
                try:qualification=require_ready(a.case)
                except ValueError as error:p.error(str(error))
            elif a.task=='D1.4':
                from caesrbench.tasks.d1_4_multi_human.readiness import status
                qualification=status(a.case)
                if not qualification['ready']:p.error('D1.4 is not qualified: '+', '.join(qualification['blockers']))
                if not a.accepted_body_sha256:p.error('Official D1.4 judging requires the accepted body hash')
            elif a.task=='D1.5':
                from caesrbench.tasks.d1_5_street.readiness import require_ready
                try:qualification=require_ready(a.case)
                except ValueError as error:p.error(str(error))
            else:p.error('--official is supported here only for qualified D1.3/D1.4/D1.5 cases')
        import asyncio
        from caesrbench.runtime.d1_stages import build_submission,judge_capture
        options=dict(setup_seconds=a.setup_seconds,model_dir=a.model_dir)
        if a.command in ('prepare-scene','build'):r=asyncio.run(build_submission(a.output,a.task,a.input,a.case/'public',**options))
        else:
            from caesrbench.runtime.d1_smoke import private_bundle
            private=private_bundle(a.case,a.output.parent/(a.output.name+'-private'))
            r=asyncio.run(judge_capture(a.output,a.task,a.input,private,a.case/'public',accepted_body_sha256=a.accepted_body_sha256,**options))
            if qualification is not None and a.task=='D1.2':
                from caesrbench.tasks.d1_2_complex_object.readiness import require_ready
                current=require_ready(a.case)
                if current['case_digest']!=qualification['case_digest'] or current['receipt_sha256']!=qualification['receipt_sha256']:
                    raise ValueError('Qualification changed during official evaluation')
                r['qualification']=qualification
                scores=r.get('scores',{})
                from caesrbench.runtime.d1_2_evaluation import complete_score
                r.update(official_run=False,benchmark_eligible=False,qualified_scoring=False)
                scores.update(official_run=False,benchmark_eligible=False)
                if (r.get('status')=='evaluated' and r.get('cleanup_confirmed') is True
                        and complete_score(scores)):
                    r.update(qualified_scoring=True)
                    scores.update(scientific_admission=True,qualified_scoring=True,
                                  qualification=qualification)
                    (a.output/'results').mkdir(parents=True,exist_ok=True)
                    (a.output/'results/report.json').write_text(json.dumps(r['scores'],indent=2,allow_nan=False)+'\n')
                (a.output/'report.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
            elif qualification is not None and a.task=='D1.3':
                from caesrbench.tasks.d1_3_rigid_objects.readiness import require_ready
                current=require_ready(a.case)
                if current['case_digest']!=qualification['case_digest']:
                    raise ValueError('Qualification changed during official evaluation')
                r['qualification']=qualification
                scores=r.get('scores',{})
                if r.get('status')=='evaluated' and r.get('cleanup_confirmed') is True and scores.get('engineering_composite',{}).get('status')=='engineering_candidate':
                    scores.update(primary_score=scores['engineering_composite']['score'],primary_score_status='available',
                        official_run=True,scientific_admission=True,benchmark_eligible=True,qualification=qualification)
                    r.update(official_run=True,benchmark_eligible=True)
                    (a.output/'results/report.json').write_text(json.dumps(scores,indent=2,allow_nan=False)+'\n')
                elif r.get('status')=='submission_failed' and r.get('cleanup_confirmed') is True:
                    r.update(official_run=True,benchmark_eligible=True,scores=dict(task_id='D1.3',status='invalid_submission',
                        primary_score=0.,primary_score_status='invalid_submission',official_run=True,benchmark_eligible=True,
                        qualification=qualification,reason=r.get('reason')))
                    (a.output/'results').mkdir(exist_ok=True)
                    (a.output/'results/report.json').write_text(json.dumps(r['scores'],indent=2,allow_nan=False)+'\n')
                (a.output/'report.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
            elif qualification is not None and a.task=='D1.5':
                from caesrbench.tasks.d1_5_street.readiness import require_ready
                from caesrbench.runtime.d1_5_official import official_scores
                require_ready(a.case,qualification)
                scores=official_scores(r,qualification)
                r['qualification']=qualification
                if scores is not None:
                    r.update(official_run=True,benchmark_eligible=True,scores=scores)
                    (a.output/'results').mkdir(exist_ok=True)
                    (a.output/'results/report.json').write_text(json.dumps(scores,indent=2,allow_nan=False)+'\n')
                (a.output/'report.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
            elif qualification is not None:
                from caesrbench.tasks.d1_4_multi_human.readiness import status
                current=status(a.case)
                if not current['ready'] or current['case_digest']!=qualification['case_digest']:
                    raise ValueError('Qualification changed during official evaluation')
                r['qualification']=qualification
                if r.get('status')=='submission_failed' and r.get('reason') in ('active_time_limit','memory_limit','invalid_capture') and not r.get('scores'):
                    from caesrbench.tasks.d1_4_multi_human.scoring import WEIGHTS
                    r['scores']=dict(task_id='D1.4',status='invalid_submission',primary_score=0.,
                        primary_score_status='invalid_submission',primary_score_reason=r['reason'],
                        primary_score_weights=dict(WEIGHTS),primary_score_components=None)
                if (r.get('status') in ('evaluated','submission_failed') and r.get('cleanup_confirmed') is True
                        and r.get('scores',{}).get('primary_score_status') in ('available','incomplete_submission','invalid_submission')):
                    r.update(official_run=True,benchmark_eligible=True)
                    r['scores'].update(official_run=True,scientific_admission=True,benchmark_eligible=True,
                                       qualification=qualification)
                    (a.output/'results').mkdir(parents=True,exist_ok=True)
                    (a.output/'results/report.json').write_text(json.dumps(r['scores'],indent=2,allow_nan=False)+'\n')
                (a.output/'report.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
    else:
        if a.task=='D1.3' and json.loads((a.case/'public/task_profile.json').read_text()).get('capture_format')=='d1.3-frozen-blend-v1':
            p.error('D1.3 full-scene artifacts require the isolated judge command, not legacy data-only evaluate')
        if a.task=='D1.5':
            p.error('D1.5 native artifacts require the isolated judge command: judge --task D1.5 --case CASE --input CAPTURE_DIRECTORY --output RUN_DIRECTORY')
        from caesrbench.domains.mesh_scene import parse_capture,MAX_BYTES
        profile=json.loads((a.case/'public/task_profile.json').read_text());obs=json.loads((a.case/'public/observations.json').read_text())
        with a.capture.open('rb') as f:capture=parse_capture(f.read(MAX_BYTES+1),[x['id'] for x in obs],shared_intrinsics=profile['shared_intrinsics'],image_sizes=profile['image_sizes'])
        from caesrbench.domains.texture_assets import read_texture
        for texture in capture.get('textures',[]):read_texture(a.capture.parent,texture)
        r=task.evaluate(capture,sample_count=a.samples,model_dir=a.model_dir,accepted_body_sha256=a.accepted_body_sha256,require_body_binding=a.task=='D1.4');a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
    print(json.dumps(r,allow_nan=False));return 0 if r.get('status') not in ('submission_failed','infrastructure_failed') else 2
if __name__=='__main__':raise SystemExit(main())
