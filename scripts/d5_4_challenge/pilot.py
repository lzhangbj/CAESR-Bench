"""Bounded, explicitly authorized local-Claude P5. No native tools or host shell."""
import asyncio,base64,hashlib,io,json,os,shutil,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from caesrbench.tasks.d5_4_towing.host_runtime import activate
activate()
os.environ['OPENBLAS_NUM_THREADS']='1';os.environ['OMP_NUM_THREADS']='1'
import numpy as np
from caesrbench.runtime.agent_time import AgentTimeBudget
from caesrbench.tasks.d5_common.conversation import Conversation
from caesrbench.tasks.d5_4_towing.pilot_session import PilotSession
from caesrbench.tasks.d5_4_towing.pilot import run_and_score,BUDGET

def obj(properties,required=()):return dict(type='object',properties=properties,required=list(required),additionalProperties=False)
TOOLS=[dict(name='get_time',description='Query remaining wall time without advancing physics.',parameters=obj({})),
 dict(name='list_public',description='List readable public files.',parameters=obj({})),
 dict(name='read_public',description='Read public UTF-8 text by byte offset (up to 64000 bytes); PNG is returned as a native image; NPZ returns array metadata. Use task controls directly in rollout.',parameters=obj(dict(path=dict(type='string'),offset=dict(type='integer',minimum=0)),['path'])),
 dict(name='check_output',description='Validate an own run output path relative to the session; no reference scoring.',parameters=obj(dict(path=dict(type='string')),['path'])),
 dict(name='write_file',description='Write a package-relative UTF-8 or base64 file; helpers and data are allowed. No shell execution.',parameters=obj(dict(path=dict(type='string'),content=dict(type='string'),encoding=dict(type='string',enum=['utf-8','base64'])),['path','content'])),
 dict(name='inspect_task',description='Read the declared public contract.',parameters=obj({})),
 dict(name='check_submission',description='Check package/interface syntax; does not run physics or submit.',parameters=obj(dict(level=dict(type='string',enum=['package','interface'])))),
 dict(name='run_demo',description='Run one public demonstration with the existing public development feedback.',parameters=obj(dict(demo_id=dict(type='string'),timeout_seconds=dict(type='number',exclusiveMinimum=0)),['demo_id'])),
 dict(name='submit',description='Freeze the complete package and end development.',parameters=obj(dict(summary=dict(type='string')),['summary'])),
 dict(name='write_solution',description='Replace your entire Python solution file; must export rollout(task,support).',parameters=obj(dict(source=dict(type='string')),['source'])),
 dict(name='run_development',description='Run your current solution on one public case, receiving group errors, score and your own logs. Each call consumes the remaining development time; no run-count quota.',parameters=obj(dict(case=dict(type='string'),timeout_seconds=dict(type='number',exclusiveMinimum=0)),['case'])),
 dict(name='compact_context',description='Save a self-written memory summary, then replace completed history while preserving task rules and the deadline.',parameters=obj(dict(summary=dict(type='string')),['summary'])),
 dict(name='read_memory',description='Read a previously saved memory note; memory is not task authority.',parameters=obj(dict(path=dict(type='string')),['path'])),
 dict(name='finish',description='Freeze the current implementation for two unseen controls; no further revisions or hidden feedback.',parameters=obj(dict(summary=dict(type='string')),['summary']))]
PROMPT='''Implement D5.4: predict the 6-second coupled quadruped/cart response under supplied motor controls. Read TASK.md, model.json and sdk.py. You own external ground contacts and the unilateral bidirectional tether; component service has no external contacts. You may derive any numerical approximation, but must return physically responsive trajectories through rollout(task,support). All seven public cases are development data. Two unseen controls will evaluate the frozen implementation. You cannot query hidden references or host paths.
Use ONLY the listed tools. No native shell or repository access. You can print diagnostics inside your rollout and inspect them in run_development feedback. Python plus NumPy/SciPy; single process and thread. Read initial state/controls from the task argument. The public zero_interactions.py illustrates the interface but intentionally fails physics.
Per attempt: {development_seconds} seconds total development. Model calls, tokens and public runs are telemetry, not quotas. Output transport settings belong to the shared model adapter. Each physical rollout retains up to 900 seconds and 500000 SDK calls (a per-rollout protocol bound, not a development-wide quota). A development rollout must fit remaining attempt time; allow time to revise and explicitly finish. Scores and four-group errors are provided for development only. No prior attempt solutions or outputs are shared. Native-image public observations are available with read_public on PNG files. Write a complete solution before finish. Do not merely describe a solution. The goal is accuracy, not implementation complexity.'''

def candidate_corpus(candidate):
 if candidate is None or not (Path(candidate)/'corpus.json').exists():return None
 from caesrbench.tasks.d5_common.execution import corpus_binding
 corpus_binding(Path(candidate),'D5.4')
 return json.loads((Path(candidate)/'corpus.json').read_text())

def candidate_reference_paths(candidate,role):
 """Trusted-only lookup; numerical references never enter the model prompt/tools."""
 candidate=Path(candidate);corpus=candidate_corpus(candidate)
 if corpus is None:raise ValueError('Core corpus required')
 if role=='development':
  cases=corpus['demo_cases'];index='development_references.json'
  actual={p.name for p in (candidate/'public/demos').iterdir() if p.is_dir()}
  if actual!=set(cases):raise ValueError('Public demo inventory differs from corpus')
 elif role=='evaluation':cases=corpus['cases'];index='references.json'
 else:raise ValueError('Unknown reference role')
 refs=json.loads((candidate/index).read_text())
 if set(refs)!=set(cases):raise ValueError('Reference inventory differs from corpus')
 paths={case:(ROOT/refs[case]['trajectory']).resolve() for case in cases}
 if any(not p.is_file() or p.is_relative_to((candidate/'public').resolve()) for p in paths.values()):
  raise ValueError('Trusted reference missing or exposed in public inputs')
 return paths

def instructions(plan,corpus=None):
 """Keep legacy wording, while exposing only public counts for a selected corpus."""
 prompt=PROMPT.replace('{development_seconds}',str(plan['development_seconds']))
 tools=json.loads(json.dumps(TOOLS))
 if corpus is not None:
  demos=len(corpus['demo_cases']);cases=len(corpus['cases'])
  prompt=prompt.replace('All seven public cases are development data.',f'All {demos} public demonstrations are development data.')
  prompt=prompt.replace('Two unseen controls will evaluate the frozen implementation.',f'{cases} core controls (6 ordinary and 6 challenge, each weight 1/12) will evaluate the frozen implementation under corpus {corpus["corpus_version"]}.')
  next(t for t in tools if t['name']=='finish')['description']=f'Freeze the current implementation for all {cases} core controls; no further revisions or hidden feedback.'
 return prompt,tools

def evaluate_candidate(candidate,submission,output):
 """Use the admitted native adapter and its fixed full-corpus denominator."""
 from caesrbench.tasks.d5_common.current import D5Task
 corpus=candidate_corpus(candidate)
 candidate_reference_paths(candidate,'evaluation')
 return D5Task('D5.4',candidate).evaluate(submission,output=output,cases=corpus['cases'])

async def attempt(index,cpu,candidate=None,diagnostic_seconds=None,output=None,provider=None,model_id=None,effort=None):
 if candidate is None:raise ValueError('Live model launch requires an explicit qualified --candidate')
 from caesrbench.tasks.c2_common.provider import resolve_launch_settings
 settings=resolve_launch_settings(diagnostic_seconds,provider,model_id,effort)
 provider,model_id,effort=(settings[k] for k in ('provider','model','effort'))
 from prepare import BASE,PRIVATE,P4,PHYS,write,sha
 os.sched_setaffinity(0,{cpu})
 plan=json.loads((Path(candidate)/'development_plan.json' if candidate else BASE/'plan.json').read_text())
 development_root=P4;evaluation_root=PRIVATE/'evaluation_bundle'
 if candidate is None:
  if not json.loads((BASE/'ready.json').read_text())['reference_gates_passed']:raise ValueError('Reference gates failed')
  frozen=json.loads((BASE/'campaign_sources.json').read_text())
  for name,digest in frozen.items():
   if sha(ROOT/name)!=digest:raise ValueError('Frozen campaign source changed')
  directory=BASE/'attempts'/str(index)
 else:
  from caesrbench.tasks.d5_common.current import require_session
  candidate=Path(candidate).resolve();selected=require_session('D5.4',candidate,diagnostic_seconds)
  development_root=candidate;evaluation_root=candidate/'private/evaluation_bundle'
  plan=dict(plan,development_seconds=diagnostic_seconds or selected['contract']['stages']['development']['seconds'])
  directory=candidate.parent/'pilot_runs'/'D5.4'/str(index)
 if output is not None:directory=Path(output).resolve()
 directory.mkdir(parents=True,exist_ok=False)
 metric=ROOT/'artifacts/d5_4/scoring_20261022_r1';atlas=dict(np.load(metric/'atlas.npz'));config=json.loads((candidate/'scoring_config.json' if candidate else metric/'config.json').read_text())
 corpus=candidate_corpus(candidate)
 if corpus is None:
  refs={p.name:dict(np.load(ROOT/f'artifacts/d5_4/ablations_20261022_r1/{p.name}__intact.npz')) for p in (development_root/'public/demos').iterdir()}
 else:
  refs={}
  for case,path in candidate_reference_paths(candidate,'development').items():
   with np.load(path,allow_pickle=False) as arrays:refs[case]={k:arrays[k] for k in ('time_s','qpos','qvel')}
 session=PilotSession(development_root,directory/'session',PHYS/'scene.xml',atlas,config,refs,None)
 from caesrbench.tasks.c2_common.provider import create_model
 plan=dict(plan,model=model_id or plan['model'],effort=effort)
 prompt,tools=instructions(plan,corpus)
 schema=obj(dict(tool=dict(type='string',enum=[t['name'] for t in tools]),arguments=dict(anyOf=[t['parameters'] for t in tools]),summary=dict(type='string')),['tool','arguments','summary'])
 model,route=create_model(directory/'provider',provider=provider,model=plan['model'],effort=effort,allow_live=True,tool_schema=schema)
 write(directory/'provider_route.json',route)
 if candidate:prompt=(candidate/'public/TASK.md').read_text()+'\n'+prompt
 from caesrbench.runtime.c2_c3_instructions import with_optimization_guidance
 prompt=with_optimization_guidance(prompt,'simulation')
 messages=[dict(role='user',content=prompt)];started=time.monotonic();used_output=0;used_input=0;actions=[];status='running';actual=set()
 conversation=Conversation(model,messages,tools,directory,started+plan['development_seconds'])
 time_budget=AgentTimeBudget(plan['development_seconds'],deadline=started+plan['development_seconds'],clock=lambda:time.monotonic())
 write(directory/'started.json',dict(backend=provider,model=plan['model'],reasoning_effort=effort,cpu=cpu,diagnostic_seconds=diagnostic_seconds,prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest()))
 try:
  turn=0
  while time.monotonic()<started+plan['development_seconds']:
   remaining=plan['development_seconds']-(time.monotonic()-started)
   if remaining<=0:
    status='deadline_no_submission';break
   for notice in time_budget.context()['notices']:messages.append(dict(role='user',content=notice))
   response=await conversation.next()
   turn+=1
   actual.add(response['model']);usage=response['usage'];used_output+=usage['output_tokens'] or 0;used_input+=usage['input_tokens'] or 0
   action=response['tool_calls'][0];op=action['name'];args=action['arguments']
   actions.append(dict(turn=turn,elapsed_s=time.monotonic()-started,action=action,summary=response['text'],usage=usage))
   write(directory/'actions.json',actions);write(directory/'provider_records.json',model.records)
   print(index,turn,op,f'{time.monotonic()-started:.1f}s',flush=True)
   image_blocks=False
   try:
    import jsonschema
    schema_for=next(t['parameters'] for t in tools if t['name']==op);jsonschema.validate(args,schema_for)
    if op in {'submit','finish'}:
     source=session.submission/'solution.py';compile(source.read_text(),str(source),'exec')
     from caesrbench.tasks.c2_common.submission import check
     from caesrbench.tasks.c2_common.lifecycle import accept_staged
     from caesrbench.tasks.d5_common.contracts import make_contract
     receipt=check(session.submission,**make_contract('D5.4',{},[])['submission']['check_policy'])
     accept_staged(session.submission,directory/'accepted_submission',receipt,deadline=started+plan['development_seconds'])
     session.frozen=True
     shutil.copy2(directory/'accepted_submission/solution.py',directory/'submitted.py')
     write(directory/'submission.json',dict(sha256=receipt['files']['solution.py'],summary=args['summary'],files=receipt['files']));conversation.feedback(dict(receipt,accepted=True));status='submitted';break
    if op=='compact_context':
     summary=conversation.compaction_summary(args)
     feedback=session.dispatch(op,**args)
     if feedback.get('memory_saved'):
      conversation.compact(summary);feedback['context_compacted']=True
    elif op=='get_time':
     if args:raise ValueError('get_time takes no arguments')
     feedback=time_budget.query()
    elif op=='read_public':
     raw=session.dispatch('read_public',path=args['path']);data=base64.b64decode(raw['data']);suffix=Path(args['path']).suffix
     if suffix=='.png':
      from PIL import Image
      im=Image.open(io.BytesIO(data)).convert('RGB');im.thumbnail((1120,1120));b=io.BytesIO();im.save(b,format='PNG')
      feedback=[dict(type='text',text='Public observation: '+args['path']),dict(type='image',mime_type='image/png',data=base64.b64encode(b.getvalue()).decode())];image_blocks=True
     elif suffix=='.npz':
      with np.load(io.BytesIO(data),allow_pickle=False) as arrays:feedback={k:dict(shape=list(arrays[k].shape),min=float(arrays[k].min()),max=float(arrays[k].max())) for k in arrays.files}
     elif suffix=='.mp4':feedback=dict(note='Use PNG observations for native images. Video is not encoded as text.')
     else:
      offset=args.get('offset',0);feedback=dict(text=data[offset:offset+64000].decode('utf-8'),total_bytes=len(data),next_offset=offset+64000 if offset+64000<len(data) else None)
    elif op in {'run_development','run_demo'}:
     if op=='run_demo':args={'case':args['demo_id'],**({'timeout_seconds':args['timeout_seconds']} if 'timeout_seconds' in args else {})}
     remaining=plan['development_seconds']-(time.monotonic()-started)
     if remaining<=0:raise TimeoutError('Development deadline reached')
     if args['case'] not in refs:feedback=dict(error='Not a public development case')
     else:
      session.runs+=1;dest=session.out/f'run_{session.runs:03d}'
      budget=dict(BUDGET,wall_s=min(900,remaining,args.get('timeout_seconds',remaining)),deadline_monotonic=min(started+plan['development_seconds'],time.monotonic()+args.get('timeout_seconds',remaining)))
      bundle=await asyncio.to_thread(run_and_score,development_root,PHYS/'scene.xml',session.submission,args['case'],dest,refs[args['case']],atlas,config,budget)
      if bundle['execution'].get('cleanup') is not True:raise RuntimeError('Learner cleanup unconfirmed')
      service_cleanup=json.loads((dest/'service_cleanup.json').read_text())
      if service_cleanup.get('exited') is not True:raise RuntimeError('Support cleanup unconfirmed')
      feedback=dict(status=bundle['execution']['status'],wall_s=bundle['execution']['wall_s'],allocated_wall_s=budget['wall_s'],score=bundle['score'],log=(dest/'learner.log').read_text(errors='replace')[-16384:])
    else:feedback=session.dispatch(op,**args)
   except (ValueError,KeyError,OSError,TypeError,StopIteration,SyntaxError,jsonschema.ValidationError) as exc:feedback=dict(error=type(exc).__name__,message=str(exc)[:4000]);image_blocks=False
   conversation.feedback(feedback,image_blocks=image_blocks)
   write(directory/'conversation.json',messages)
  else:status='deadline_no_submission'
 except BaseException as exc:
  status='deadline_no_submission' if isinstance(exc,TimeoutError) or time.monotonic()>=started+plan['development_seconds'] else 'infrastructure_error';write(directory/'error.json',dict(type=type(exc).__name__,message=str(exc),traceback=traceback.format_exc()))
 finally:
  write(directory/'conversation.json',messages);write(directory/'provider_records.json',model.records)
  result=dict(status=status,backend=provider,requested_model=plan['model'],reasoning_effort=effort,actual_models=sorted(actual),model_calls=conversation.requests,provider_retries=conversation.retries,provider_events=conversation.events,input_tokens=used_input,output_tokens=used_output,development_runs=session.runs,seconds=time.monotonic()-started)
  cleanup=[]
  for run_dir in sorted(session.out.glob('run_*')):
   def load_cleanup(name):
    path=run_dir/name
    return json.loads(path.read_text()) if path.is_file() else {}
   learner=load_cleanup('execution.json');service=load_cleanup('service_cleanup.json')
   cleanup.append(dict(path=str(run_dir),learner_exited=learner.get('cleanup'),service_exited=service.get('exited')))
  result.update(cleanup_confirmed=all(r['learner_exited'] is True and r['service_exited'] is True for r in cleanup),cleanup_basis='owned learner and support receipts' if cleanup else 'no_owned_processes: no development rollout started',execution_cleanup=cleanup)
  result.update(development_status=status,submission_accepted=status=='submitted',evaluation_status='pending' if status=='submitted' and diagnostic_seconds is None else 'not_requested',failure_category='deadline' if status=='deadline_no_submission' else 'infrastructure' if status=='infrastructure_error' else None)
  if diagnostic_seconds is not None:result.update(private_evaluation='not_requested',primary_score=None)
  write(directory/'result.json',result);print(index,result,flush=True)
 if status=='submitted' and diagnostic_seconds is None:
  if corpus is not None:
   try:
    evaluation=await asyncio.to_thread(evaluate_candidate,candidate,directory/'accepted_submission',directory/'evaluation')
    result['evaluation_status']='complete' if evaluation.get('complete_corpus') is True else 'incomplete'
    result['status']='evaluated' if result['evaluation_status']=='complete' else 'evaluation_incomplete'
    write(directory/'evaluation.json',evaluation);write(directory/'result.json',result);print(index,'full core evaluation finished',flush=True);return
   except BaseException as exc:
    result.update(status='evaluation_failed',evaluation_status='failed',failure_category='infrastructure',error=type(exc).__name__+': '+str(exc));write(directory/'result.json',result);raise
  evaluations={}
  for case in ('V1','V2'):
   truth=dict(np.load(PRIVATE/case/'reference.npz'))
   evaluation=await asyncio.to_thread(run_and_score,evaluation_root,PHYS/'scene.xml',directory/'submitted.py',case,directory/'evaluation'/case,truth,atlas,config)
   evaluations[case]=evaluation;write(directory/'evaluation.json',evaluations)
  print(index,'evaluation finished',flush=True)

if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser(description='D5.4 restricted pilot; --candidate selects its declared public demos and complete core evaluation. Formal development is 6000 seconds unless an explicit diagnostic override is supplied.');p.add_argument('index',type=int);p.add_argument('cpu',type=int);p.add_argument('--candidate',type=Path)
 p.add_argument('--diagnostic-seconds',type=int);p.add_argument('--out',type=Path)
 p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort')
 a=p.parse_args()
 if a.diagnostic_seconds and a.candidate is None:p.error('diagnostic requires --candidate')
 asyncio.run(attempt(a.index,a.cpu,a.candidate,a.diagnostic_seconds,a.out,a.provider,a.model,a.effort))
