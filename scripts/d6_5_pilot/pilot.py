"""Opt-in single development pilot. Without --allow-live no provider is constructed."""
import argparse,asyncio,hashlib,json,shutil,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from sandbox import run
from caesrbench.tasks.d6_common.admission import require_launch
from caesrbench.tasks.d6_common.budget import DEVELOPMENT_SECONDS, TOOL_SECONDS, EVALUATION_SECONDS, PACKAGING_SECONDS, DevelopmentDeadline
from caesrbench.tasks.d6_common.evaluation import snapshot_submission
from caesrbench.tasks.d6_common.lifecycle import terminal_fields, run_tracked
from caesrbench.tasks.c2_common.provider import create_model, resolve_launch_settings
from caesrbench.tasks.c2_common.agent_tools import TOOLS, compile_action

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def verify(base, *, require_ready=True):
 base=Path(base);release=base/'release-r2';manifest=json.loads((release/'manifest.json').read_text());public=release/'public'
 from caesrbench.tasks.d6_common.corpus import validate_native_corpus
 validate_native_corpus(base,cases=[r['id'] for r in manifest['cases'] if r['role'] in ('ordinary','challenge')])
 actual={str(p.relative_to(public)):sha(p) for p in public.rglob('*') if p.is_file()}
 if actual!=manifest['public_files']:raise ValueError('Frozen public bundle changed')
 for name,digest in manifest['private_files'].items():
  if sha(release/'private'/name)!=digest:raise ValueError('Scoring truth changed')
 if (base/'MAINTENANCE_READY.json').exists():
  from caesrbench.tasks.d6_common.admission import verify as admitted
  admitted(base,ROOT)
  return manifest
 if require_ready and not json.loads((base/'PILOT_READY.json').read_text())['pilot_ready']:raise ValueError('Preflight incomplete')
 if require_ready:
  from caesrbench.tasks.d6_common.budget import validate_public_budget
  validate_public_budget(public)
  ready=json.loads((base/'PILOT_READY.json').read_text())
  if sha(release/'manifest.json')!=ready['manifest_sha256']:raise ValueError('Release manifest changed')
  if sha(base/'runtime/runtime.json')!=ready['runtime_manifest_sha256']:raise ValueError('Runtime manifest changed')
  for name,digest in ready['source_sha256'].items():
   if sha(ROOT/name)!=digest:raise ValueError('Frozen controller/source changed: '+name)
  runtime=json.loads((base/'runtime/runtime.json').read_text())
  for name,digest in runtime['files'].items():
   if sha(base/'runtime'/name)!=digest:raise ValueError('Runtime file changed: '+name)
  for name,digest in manifest['private_files'].items():
   if sha(release/'private'/name)!=digest:raise ValueError('Scoring truth changed')
 return manifest

def structural(work,public,runtime,seconds=DEVELOPMENT_SECONDS):
 return run(work,public,runtime,['python','/public/self_check.py','--task','D6.5'],seconds)

async def execute(base,out,model_factory=None,*,provider_settings=None,development_seconds=None):
 budget=DEVELOPMENT_SECONDS if development_seconds is None else development_seconds
 if development_seconds is not None and not 1<=development_seconds<=900:raise ValueError('Diagnostic duration must be 1..900 seconds')
 from caesrbench.tasks.c2_common.agent import C2ControlledAgent as ControlledAgent
 base=Path(base);verify(base,require_ready=model_factory is None)
 require_launch(base,ROOT,diagnostic_seconds=development_seconds)
 if model_factory is None:provider_settings=resolve_launch_settings(development_seconds,**(provider_settings or {}))
 out=Path(out);out.mkdir(parents=True,exist_ok=False)
 public=base/'release-r2/public';runtime=base/'runtime';work=out/'work';(work/'submission').mkdir(parents=True);(work/'tool_logs').mkdir()
 if model_factory is None:model,route=create_model(out/'provider',allow_live=True,**(provider_settings or {}))
 else:model=model_factory(out/'provider',out/'account_ledger.json',allow_live=True);route=dict(provider='scripted-fixture',model=None)
 (out/'route.json').write_text(json.dumps(route))
 if model_factory is not None and getattr(model,'is_live',False):raise ValueError('Injected test factory cannot invoke a live provider')
 agent=ControlledAgent(model,settings=dict(getattr(model,'default_settings',{})),max_requests=None,max_context_bytes=None,max_retries=None,explicit_submission=True,tools=TOOLS,action_compiler=compile_action)
 deadline=DevelopmentDeadline() if development_seconds is None else DevelopmentDeadline(seconds=budget);start=time.monotonic();feedback=None;status='running';actions=[];cleanup_confirmed=None;cleanup_records=[]
 try:
  while time.monotonic()-start<budget:
   remaining=deadline.remaining()
   action=await asyncio.wait_for(agent.next_action(dict(task='D6.5 persistent material response inference. Read /public/TASK.md and /public/SDK.md. Submit material.py and summary.md under /work/submission.',remaining_seconds=remaining,periodic_time_only=True,development_seconds=budget,feedback_policy='Only public RGB, controls and your own outputs. No oracle feedback.'),feedback),timeout=remaining)
   actions.append(action)
   if action['type']=='exec':
    feedback=await asyncio.to_thread(run_tracked,cleanup_records,run,work,public,runtime,action['argv'],deadline.remaining(action.get('timeout_seconds')))
    cleanup_confirmed=feedback.get('cleanup_confirmed',cleanup_confirmed)
    log=work/'tool_logs'/f'{len(actions):04d}.json';log.write_text(json.dumps(feedback));feedback['output_logs']={'full':'/work/tool_logs/'+log.name}
   elif action['type'] in ('checkpoint','finish'):
    if action.get('check_level')=='package':feedback=await asyncio.to_thread(run_tracked,cleanup_records,run,work,public,runtime,['python3','/public/c2_tools.py','package-check'],deadline.remaining())
    else:feedback=await asyncio.to_thread(run_tracked,cleanup_records,structural,work,public,runtime,deadline.remaining())
    cleanup_confirmed=feedback.get('cleanup_confirmed',cleanup_confirmed)
    if action['type']=='finish' and action.get('explicit') and feedback['exit_code']==0:
     deadline.check()
     try:manifest=snapshot_submission(work/'submission',out/'submission',deadline=deadline)
     except ValueError as exc:feedback=dict(exit_code=1,stdout='',stderr=str(exc),submission_accepted=False);continue
     (out/'submission_manifest.json').write_text(json.dumps(manifest));deadline.check();agent.submission_accepted(dict(accepted=True,structural_only=False,public_interface_only=True));status='submitted';break
   elif action['type']=='stop':status='no_submission';break
   else:raise ValueError('Unsupported action '+str(action))
   (out/'agent.json').write_text(json.dumps(agent.audit_record()));(out/'actions.json').write_text(json.dumps(actions))
  else:status='deadline_no_submission'
 except (asyncio.TimeoutError, TimeoutError):status='deadline_no_submission'
 except Exception as exc:status='error';(out/'error.json').write_text(json.dumps(dict(type=type(exc).__name__,message=str(exc))))
 finally:
  agent.freeze();(out/'agent.json').write_text(json.dumps(agent.audit_record()));(out/'actions.json').write_text(json.dumps(actions))
  (out/'provider_records.json').write_text(json.dumps(model.records))
  result=dict(status=status,backend=route.get('provider',route.get('backend')),requested_model=route.get('model'),provider_route=route,model_calls=agent.requests if getattr(model,'is_live',False) else 0,scripted_requests=0 if getattr(model,'is_live',False) else agent.requests,seconds=time.monotonic()-start,official_qualification=False)
  result.update(terminal_fields(status,out,cleanup_confirmed=cleanup_confirmed,cleanup_records=cleanup_records))
  (out/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
 return result

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--base',default='artifacts/d6_5_pilot_v1');p.add_argument('--allow-live',action='store_true');p.add_argument('--out');p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort');p.add_argument('--diagnostic-seconds',type=int);a=p.parse_args()
 if not a.allow_live:
  print(json.dumps(dict(model_calls=0,backend='claude-local',model='claude-opus-5-5',live=False,route_available=bool(shutil.which('claude-local')),message='No model invoked. Explicit --allow-live and a new --out are required.')))
 else:
  if not a.out:p.error('--out required with --allow-live')
  asyncio.run(execute(a.base,a.out,provider_settings=dict(provider=a.provider,model=a.model,effort=a.effort),development_seconds=a.diagnostic_seconds))
