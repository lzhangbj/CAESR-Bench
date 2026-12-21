"""Two authorized, bounded, score-blind claude-local / Opus 5.5 trials."""
from sandbox import *
import sys,asyncio,time,hashlib,traceback,shutil,ast
sys.path.insert(0,str(ROOT/'src'))
from caesrbench.tasks.d6_common.evaluation import snapshot_submission
from caesrbench.tasks.d6_common.lifecycle import terminal_fields, run_tracked
from caesrbench.tasks.d6_common.admission import require_launch
from caesrbench.tasks.d6_common.budget import DEVELOPMENT_SECONDS, TOOL_SECONDS, EVALUATION_SECONDS, PACKAGING_SECONDS, DevelopmentDeadline
from caesrbench.tasks.c2_common.agent import C2ControlledAgent as ControlledAgent
from caesrbench.tasks.c2_common.provider import create_model, resolve_launch_settings
from caesrbench.tasks.c2_common.agent_tools import TOOLS, compile_action

def write(p,d):p.write_text(json.dumps(d,indent=2,ensure_ascii=False)+'\n')
def check(work, seconds=DEVELOPMENT_SECONDS):
 return run(work,OUT/'public',['python3','/public/self_check.py','--task','D6.3'],seconds=seconds)

async def pilot(index, *, provider_settings=None, development_seconds=None):
 budget=DEVELOPMENT_SECONDS if development_seconds is None else development_seconds
 if development_seconds is not None and not 1<=development_seconds<=900:raise ValueError('Diagnostic duration must be 1..900 seconds')
 require_launch((OUT/'public').resolve().parent,ROOT,diagnostic_seconds=development_seconds)
 provider_settings=resolve_launch_settings(development_seconds,**(provider_settings or {}))
 directory=OUT/'runs'/f'trial_{index}';directory.mkdir(parents=True,exist_ok=False);work=directory/'work';work.mkdir();(work/'submission').mkdir();(work/'tool_logs').mkdir()
 model,route=create_model(directory/'provider',allow_live=True,**(provider_settings or {}));write(directory/'route.json',route)
 agent=ControlledAgent(model,settings=dict(getattr(model,'default_settings',{})),max_requests=None,max_context_bytes=None,max_retries=None,explicit_submission=True,tools=TOOLS,action_compiler=compile_action)
 deadline=DevelopmentDeadline() if development_seconds is None else DevelopmentDeadline(seconds=budget);started=time.monotonic();feedback=None;actions=[];status='running';cleanup_confirmed=None;cleanup_records=[]
 try:
  while time.monotonic()-started<budget:
   remaining=deadline.remaining()
   action=await asyncio.wait_for(agent.next_action(dict(remaining_seconds=remaining,periodic_time_only=True,development_seconds=budget,task='D6.3 history-dependent tire response inference. Read /public/TASK.md including time mapping, tool lifecycle and public contract checks.',public_task='/public/TASK.md',budget=f'{budget} seconds CPU-only exploratory development; public observations only; no correctness feedback'),feedback),timeout=remaining)
   write(directory/'agent.json',agent.audit_record());write(directory/'provider_records.json',model.records)
   actions.append(dict(elapsed=time.monotonic()-started,action=action));write(directory/'actions.json',actions);print('trial',index,'action',len(actions),action['type'],flush=True)
   if action['type']=='exec':
    feedback=await asyncio.to_thread(run_tracked,cleanup_records,run,work,OUT/'public',action['argv'],deadline.remaining(action.get('timeout_seconds')))
    cleanup_confirmed=feedback.get('cleanup_confirmed',cleanup_confirmed)
    log=work/'tool_logs'/f'{len(actions):04d}.json';write(log,feedback);feedback['output_logs']={'full':'/work/tool_logs/'+log.name}
   elif action['type'] in ('checkpoint','finish'):
    if action.get('check_level')=='package':feedback=await asyncio.to_thread(run_tracked,cleanup_records,run,work,OUT/'public',['python3','/public/c2_tools.py','package-check'],deadline.remaining())
    else:feedback=await asyncio.to_thread(run_tracked,cleanup_records,check,work,deadline.remaining())
    cleanup_confirmed=feedback.get('cleanup_confirmed',cleanup_confirmed)
    if action['type']=='finish' and action.get('explicit') and feedback['exit_code']==0:
     deadline.check()
     try:manifest=snapshot_submission(work/'submission',directory/'submission',deadline=deadline)
     except ValueError as exc:feedback=dict(exit_code=1,stdout='',stderr=str(exc),submission_accepted=False);continue
     write(directory/'submission_manifest.json',manifest);deadline.check();agent.submission_accepted(dict(accepted=True,structural_only=False,public_interface_only=True));status='submitted';break
    if action['type']=='finish' and not action.get('explicit'):status='no_submission';break
   elif action['type']=='stop':status='no_submission';break
   else:raise ValueError('Unsupported controller action '+str(action))
  else:status='deadline_no_submission'
 except BaseException as exc:
  status='deadline_no_submission' if isinstance(exc,TimeoutError) or 'development_deadline' in str(exc) else 'infrastructure_error';write(directory/'error.json',dict(type=type(exc).__name__,message=str(exc),traceback=traceback.format_exc()))
 finally:
  agent.freeze();write(directory/'agent.json',agent.audit_record());write(directory/'provider_records.json',model.records)
  result=dict(run=index,status=status,seconds=time.monotonic()-started,backend=route.get('provider',route.get('backend')),model=route.get('model'),provider_route=route,requests=agent.requests,input_tokens=agent.input_tokens,output_tokens=agent.output_tokens,native_image_deliveries=sum(e.get('kind')=='image_delivered' for e in agent.events))
  result.update(terminal_fields(status,directory,cleanup_confirmed=cleanup_confirmed,cleanup_records=cleanup_records))
  write(directory/'result.json',result);print(json.dumps(result),flush=True)
 return result
async def main(*,provider_settings=None,development_seconds=None):
 from verify import verify
 protocol=verify()
 assert not (OUT/'runs').exists(), 'Do not overwrite or silently restart a campaign'
 public=OUT/'public'
 files={str(p.relative_to(public)):hashlib.sha256(p.read_bytes()).hexdigest() for p in public.rglob('*') if p.is_file()}
 forbidden=['_private.json','baseline_fits','reference_checks','private_final','thermal_vehicle','repair_probe']
 assert not any(any(x in p for x in forbidden) for p in files)
 assert files==protocol['public_sha256'], 'Frozen public inputs changed'
 write(OUT/'trial_public_manifest.json',files)
 write(OUT/'trial_runner_manifest.json',{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__),Path(__file__).with_name('sandbox.py')]})
 results=await asyncio.gather(pilot(1,provider_settings=provider_settings,development_seconds=development_seconds),pilot(2,provider_settings=provider_settings,development_seconds=development_seconds));write(OUT/'campaign_result.json',{'runs':results,'public_inputs_unchanged':all(hashlib.sha256((public/p).read_bytes()).hexdigest()==h for p,h in files.items())})
if __name__=='__main__':
 import argparse
 parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True);group.add_argument('--verify-only',action='store_true');group.add_argument('--run-model-pilots',action='store_true');parser.add_argument('--provider');parser.add_argument('--model');parser.add_argument('--effort');parser.add_argument('--diagnostic-seconds',type=int);args=parser.parse_args()
 if args.verify_only:
  from verify import verify
  verify();print('Ready; no model calls launched.')
 else:asyncio.run(main(provider_settings=dict(provider=args.provider,model=args.model,effort=args.effort),development_seconds=args.diagnostic_seconds))
