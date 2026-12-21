"""D5.5 authorized 20-minute pilot; frozen task and original runner preserved."""
import argparse,asyncio,hashlib,json,sys,time,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from development_time_only import Development
from pilot_model import PilotModel
from pilot_tools import PilotTools
from caesrbench.tasks.c2_common.agent_tools import TOOLS
from caesrbench.tasks.d5_common.conversation import Conversation
from caesrbench.runtime.agent_time import AgentTimeBudget
from caesrbench.tasks.d5_5_coupling.__main__ import verify
from caesrbench.agents.transport import ProviderError

async def main():
 p=argparse.ArgumentParser();p.add_argument('--candidate',type=Path);p.add_argument('--allow-live',action='store_true');p.add_argument('--out',type=Path,required=True);p.add_argument('--diagnostic-seconds',type=int);p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort');a=p.parse_args()
 if a.diagnostic_seconds and a.candidate is None:p.error('diagnostic requires --candidate')
 if a.allow_live and a.candidate is None:p.error('Live model launch requires an explicit qualified --candidate')
 if a.allow_live:
  from caesrbench.tasks.c2_common.provider import resolve_launch_settings
  settings=resolve_launch_settings(a.diagnostic_seconds,a.provider,a.model,a.effort)
  a.provider,a.model,a.effort=(settings[k] for k in ('provider','model','effort'))
 seconds=a.diagnostic_seconds or 6000
 release=a.candidate or ROOT/'artifacts/d5_5/gpu_release_20261023'
 if a.candidate:
  from caesrbench.tasks.d5_common.current import check,require_session
  manifest=require_session('D5.5',release,a.diagnostic_seconds) if a.allow_live else check('D5.5',release)
  manifest_path=release/'maintenance_manifest.json'
 else:manifest=verify(release);manifest_path=release/'manifest.json'
 if a.candidate and not a.allow_live:
  print(json.dumps(dict(integrity_passed=True,pilot_ready=False,model_calls=0)));return
 from caesrbench.tasks.c2_common.provider import create_model
 model,route=create_model(a.out/'provider',provider=a.provider,model=a.model,effort=a.effort,allow_live=a.allow_live)
 if not a.allow_live:
  try:await model.generate(dict(messages=[],remaining_seconds=1200))
  except ProviderError as e:assert str(e)=='live_calls_disabled'
  print('Frozen inventory verified; deadline-only configuration verified; no model calls.');return
 d=Development(release/'public',ROOT/'artifacts/d4_3/current/runtime',a.out,max_runs=None,max_total_s=seconds);t=PilotTools(d)
 start=time.monotonic()
 config=dict(backend=a.provider,requested_model=a.model,reasoning_effort=a.effort,provider_route=route,wall_limit_s=seconds,diagnostic_only=a.diagnostic_seconds is not None,max_requests=None,max_tokens=None,max_demo_runs=None,per_request_limit_s=None,cumulative_model_limit_s=None,task_manifest_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),started_unix=time.time(),controller_overrides={str(f.relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in [Path(__file__),Path(__file__).with_name('development_time_only.py')]})
 (a.out/'configuration.json').write_text(json.dumps(config,indent=2))
 messages=[dict(role='user',content='Read /public/TASK.md and /public/SDK.md. Implement fluid.py and contact.cpp in /work/submission/. You may override provided source under /work/submission/sdk/. Only public files and your own outputs are accessible. terminal accepts only ["run_demo", a demo ID listed in /public/corpus.json (legacy: demo_surge or demo_cross), optional duration string]; 0.05 to 10 seconds, default 10. inspect_image accepts whole PNG files. Use submit when ready. You have 6000 seconds total wall time including model calls and development tools. No request-count, token, cumulative inference-time or demo-count budget is imposed. Each operation is bounded by remaining overall time. Ignore any older 40-request/four-run/per-call limits in historical material. No reference scores.')]
 if a.candidate:messages[0]['content']=(release/'public/TASK.md').read_text()+'\n'+messages[0]['content']
 if a.diagnostic_seconds:messages[0]['content']+='\nAuthorized diagnostic override: '+str(seconds)+' seconds total, overriding the normal 6000-second task budget. Exercise public tools and explicitly submit before this diagnostic deadline.'
 time_budget=AgentTimeBudget(seconds,deadline=d.deadline,clock=lambda:time.monotonic())
 from caesrbench.runtime.c2_c3_instructions import with_optimization_guidance
 messages[0]['content']=with_optimization_guidance(messages[0]['content'],'simulation')
 conversation=Conversation(model,messages,TOOLS,a.out,d.deadline)
 result=dict(status='running',submitted=False,backend=a.provider,requested_model=a.model,reasoning_effort=a.effort,provider_route=route)
 try:
  while time.monotonic()<d.deadline:
   remaining=d.deadline-time.monotonic()
   for notice in time_budget.context()['notices']:messages.append(dict(role='user',content=notice))
   response=await conversation.next()
   result['actual_model']=response['model']
   call=response['tool_calls'][0]
   try:
    if not isinstance(call['arguments'],dict):raise ValueError('arguments must be an object')
    compact=conversation.compaction_summary(call['arguments']) if call['name']=='compact_context' else None
    remaining=d.deadline-time.monotonic()
    if remaining<=0:break
    feedback=await asyncio.wait_for(t.call(call['name'],call['arguments']),remaining)
    if compact is not None and feedback.get('memory_saved'):
     conversation.compact(compact);feedback['context_compacted']=True
   except (ValueError,KeyError,OSError,TypeError) as e:feedback=dict(error=str(e))
   content=[dict(type='image',mime_type='image/png',data=feedback['data'])] if feedback.get('mime_type')=='image/png' else json.dumps(feedback)
   conversation.feedback(content,image_blocks=isinstance(content,list))
   (a.out/'transcript.json').write_text(json.dumps(messages))
   (a.out/'status.json').write_text(json.dumps(dict(model_calls=conversation.requests,elapsed_s=time.monotonic()-start,last_tool=call['name'],development_runs=d.runs)))
   print(json.dumps(dict(model_calls=conversation.requests,elapsed_s=round(time.monotonic()-start,1),tool=call['name'])),flush=True)
   if call['name'] in {'submit','finish'} and feedback.get('accepted'):result.update(submitted=True,status='submitted');break
 except Exception as e:result.update(status='deadline_no_submission' if isinstance(e,TimeoutError) or time.monotonic()>=d.deadline else 'infrastructure_error',error=type(e).__name__+': '+str(e))
 finally:
  if result['status']=='running':result['status']='deadline_no_submission' if time.monotonic()>=d.deadline else 'no_submission'
  cleanup=[]
  for run_dir in sorted(a.out.glob('run_*')):
   path=run_dir/'cleanup.json';receipt=json.loads(path.read_text()) if path.is_file() else {}
   cleanup.append(dict(path=str(path),cleanup_confirmed=receipt.get('cleanup_confirmed')))
  result.update(cleanup_confirmed=all(r['cleanup_confirmed'] is True for r in cleanup),cleanup_basis='owned Pod cleanup receipts' if cleanup else 'no_owned_processes: no development demo started',execution_cleanup=cleanup)
  result.update(development_status=result['status'],submission_accepted=result['submitted'],evaluation_status='pending' if result['submitted'] and a.diagnostic_seconds is None else 'not_requested',failure_category='deadline' if result['status']=='deadline_no_submission' else 'infrastructure' if result['status']=='infrastructure_error' else None)
  result.update(model_calls=conversation.requests,provider_retries=conversation.retries,provider_events=conversation.events,model_records=model.records,development_runs=d.runs,elapsed_s=time.monotonic()-start,deadline_reached=time.monotonic()>=d.deadline)
  (a.out/'transcript.json').write_text(json.dumps(messages))
  if a.diagnostic_seconds is not None:result.update(private_evaluation='not_requested',primary_score=None)
  (a.out/'pilot_receipt.json').write_text(json.dumps(result,indent=2))
 if a.candidate and result['submitted'] and a.diagnostic_seconds is None:
  from caesrbench.tasks.d5_common.execution import evaluate
  try:
   result['evaluation']=await asyncio.to_thread(evaluate,'D5.5',release,a.out/'accepted_submission',a.out/'evaluation')
   result['evaluation_status']='complete' if result['evaluation'].get('complete_corpus') is True else 'incomplete'
   result['status']='evaluated' if result['evaluation_status']=='complete' else 'evaluation_incomplete'
  except BaseException as exc:
   result.update(status='evaluation_failed',evaluation_status='failed',failure_category='infrastructure',error=type(exc).__name__+': '+str(exc))
   (a.out/'pilot_receipt.json').write_text(json.dumps(result,indent=2));raise
  (a.out/'pilot_receipt.json').write_text(json.dumps(result,indent=2))
 print(json.dumps({k:v for k,v in result.items() if k!='model_records'}),flush=True)
if __name__=='__main__':asyncio.run(main())
