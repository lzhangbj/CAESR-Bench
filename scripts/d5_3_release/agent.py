"""Public-only isolated D5.3 agent session; diagnostic overrides never grant admission."""
import argparse, asyncio, json, shutil, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
from scripts.d5_3_release.runtime import run
from caesrbench.tasks.c2_common.agent_tools import TOOLS, compile_action
from caesrbench.tasks.c2_common.provider import create_model
from caesrbench.tasks.d5_common.conversation import Conversation
from caesrbench.runtime.agent_time import AgentTimeBudget
from caesrbench.tasks.c2_common.submission import check, freeze, inventory
from caesrbench.tasks.d5_common.current import require_session, public_path, read, write, digest


def verify_runtime(bundle):
    actual={str(p.relative_to(bundle/'runtime')):({'symlink':str(p.readlink())} if p.is_symlink() else digest(p))
            for p in sorted((bundle/'runtime').rglob('*')) if p.is_symlink() or p.is_file()}
    expected={n.removeprefix('runtime/'):v for n,v in read(bundle.parent/'bundle_manifest.json').items() if n.startswith('runtime/')}
    if actual!=expected:raise ValueError('D5.3 runtime byte inventory mismatch')


async def session(candidate,output,diagnostic_seconds=None,provider=None,model_id=None,effort=None):
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings=resolve_launch_settings(diagnostic_seconds,provider,model_id,effort)
    provider,model_id,effort=(settings[k] for k in ('provider','model','effort'))
    candidate,output=Path(candidate).resolve(),Path(output).resolve()
    selected=require_session('D5.3',candidate,diagnostic_seconds)
    bundle=ROOT/'artifacts/d5_3/delivery_20261023_v2/bundle';verify_runtime(bundle)
    output.mkdir(parents=True,exist_ok=False)
    public=public_path(candidate);work=output/'work';work.mkdir();(work/'submission').mkdir()
    seconds=diagnostic_seconds or selected['contract']['stages']['development']['seconds']
    binding=digest(candidate/'maintenance_manifest.json')
    write(output/'configuration.json',dict(task='D5.3',candidate=str(candidate),manifest_sha256=binding,
        backend=provider,requested_model=model_id,reasoning_effort=effort,development_seconds=seconds,
        diagnostic_only=diagnostic_seconds is not None,qualification_inherited=False))
    probe=await asyncio.to_thread(run,bundle,work,public,['python3','-c','import numpy; print("isolated runtime ready")'],seconds=30)
    write(output/'preflight.json',probe)
    if probe['exit_code'] or probe['timeout']:raise RuntimeError('D5.3 isolated runtime preflight failed')
    model,route=create_model(output/'provider',provider=provider,model=model_id,effort=effort,allow_live=True)
    write(output/'provider_route.json',route)
    began=time.monotonic();deadline=began+seconds;budget=AgentTimeBudget(seconds,deadline=deadline,clock=time.monotonic)
    prompt=(public/'TASK.md').read_text()+'\nRead /public/SDK.md. Work in /work/submission. Only the listed tools are available; all terminal/file operations run inside the isolated public-only task runtime. Explicitly submit before the deadline.'
    if diagnostic_seconds:prompt+='\nThis authorized integration diagnostic overrides the normal budget: '+str(seconds)+' seconds. Prioritize an interface-valid implementation, exercise public runtime and submit. This is not an accuracy benchmark.'
    from caesrbench.runtime.c2_c3_instructions import with_optimization_guidance
    prompt=with_optimization_guidance(prompt,'simulation')
    execution_receipts=[dict(kind='preflight',completed=True,process_waited=True)]
    messages=[dict(role='user',content=prompt)];conversation=Conversation(model,messages,TOOLS,output,deadline);result=dict(status='running',submitted=False,model_calls=0);policy=selected['contract']['submission']['check_policy'];actions=[]
    try:
        while time.monotonic()<deadline:
            for notice in budget.context()['notices']:messages.append(dict(role='user',content=notice))
            response=await conversation.next()
            call=response['tool_calls'][0];actions.append(call);result['actual_model']=response['model']
            try:
                compact=conversation.compaction_summary(call['arguments']) if call['name']=='compact_context' else None
                action=compile_action(call['name'],call['arguments'])
                if time.monotonic()>=deadline:raise TimeoutError('Diagnostic deadline reached')
                if action['type']=='get_time':feedback=budget.query()
                elif action['type']=='checkpoint':feedback=dict(check(work/'submission',**policy),valid=True,accepted=False,checked=['package','entrypoint','hashes'],not_checked=['execution','accuracy'])
                elif action['type']=='finish':
                    from caesrbench.tasks.c2_common.lifecycle import accept_staged
                    receipt=check(work/'submission',**policy)
                    accept_staged(work/'submission',output/'accepted_submission',receipt,deadline=deadline)
                    write(output/'submission_receipt.json',receipt);conversation.feedback(dict(receipt,accepted=True));result.update(submitted=True,status='submitted');break
                elif action['type']=='exec':
                    argv=action['argv']
                    if argv[0]=='c2-public-test':
                        demo=argv[1]
                        if demo not in read(public/'corpus.json')['demo_cases']:raise ValueError('Declared public demo required')
                        declared=check(work/'submission',**policy)
                        argv=declared['command']+['--initial','/public/initial_state.npz','--controls','/public/demos/'+demo+'/controls.json','--output','/work/demo-'+str(len(actions))+'.npz']
                    execution_receipts.append(dict(kind='tool',completed=False,process_waited=None))
                    feedback=await asyncio.to_thread(run,bundle,work,public,argv,seconds=max(.001,min(deadline-time.monotonic(),action.get('timeout_seconds',deadline-time.monotonic()))))
                    execution_receipts[-1].update(completed=True,process_waited=True,exit_code=feedback['exit_code'],timeout=feedback['timeout'])
                    if feedback.get('stderr','').lstrip().startswith(('bwrap:','taskset:')):raise RuntimeError('Sandbox startup failed')
                    if compact is not None and feedback.get('exit_code')==0:
                        conversation.compact(compact);feedback['context_compacted']=True
                else:raise ValueError('Unsupported action')
            except (ValueError,OSError,KeyError,TypeError) as exc:feedback=dict(error=type(exc).__name__+': '+str(exc))
            content=json.dumps(feedback)
            if call['name']=='inspect_image' and feedback.get('exit_code')==0:
                picture=json.loads(feedback['stdout'])
                content=[dict(type='image',mime_type=picture['mime_type'],data=picture['data'])]
            conversation.feedback(content,image_blocks=isinstance(content,list))
            write(output/'transcript.json',messages);write(output/'actions.json',actions);write(output/'provider_records.json',model.records)
            print(json.dumps(dict(task='D5.3',tool=call['name'],elapsed_seconds=round(time.monotonic()-began,2))),flush=True)
        else:result['status']='deadline_no_submission'
    except BaseException as exc:result.update(status='deadline_no_submission' if isinstance(exc,TimeoutError) or time.monotonic()>=deadline else 'infrastructure_error',error=type(exc).__name__+': '+str(exc))
    finally:
        result.update(development_status=result['status'],submission_accepted=result['submitted'],evaluation_status='pending' if result['submitted'] and diagnostic_seconds is None else 'not_requested',failure_category='deadline' if result['status']=='deadline_no_submission' else 'infrastructure' if result['status']=='infrastructure_error' else None)
        result.update(model_calls=conversation.requests,provider_retries=conversation.retries,provider_events=conversation.events,elapsed_seconds=time.monotonic()-began,cleanup_confirmed=all(r['process_waited'] is True for r in execution_receipts),cleanup_basis='Synchronous isolated runtime returned after communicate, including kill/wait on timeout',execution_cleanup=execution_receipts)
        write(output/'transcript.json',messages);write(output/'actions.json',actions);write(output/'provider_records.json',model.records);write(output/'report.json',result)
    if diagnostic_seconds is not None:
        result.update(private_evaluation='not_requested',primary_score=None)
    if result['submitted'] and diagnostic_seconds is None:
        from caesrbench.tasks.d5_common.execution import evaluate
        try:
            result['evaluation']=await asyncio.to_thread(evaluate,'D5.3',candidate,output/'accepted_submission',output/'evaluation')
            result['evaluation_status']='complete' if result['evaluation'].get('complete_corpus') is True else 'incomplete'
            result['status']='evaluated' if result['evaluation_status']=='complete' else 'evaluation_incomplete'
        except BaseException as exc:
            result.update(status='evaluation_failed',evaluation_status='failed',failure_category='infrastructure',error=type(exc).__name__+': '+str(exc));write(output/'report.json',result);raise
    if digest(candidate/'maintenance_manifest.json')!=binding:raise RuntimeError('Candidate binding changed')
    require_session('D5.3',candidate,diagnostic_seconds)
    write(output/'report.json',result);return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--candidate',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--diagnostic-seconds',type=int)
    p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort')
    a=p.parse_args();asyncio.run(session(a.candidate,a.out,a.diagnostic_seconds,a.provider,a.model,a.effort))
