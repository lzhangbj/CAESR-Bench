"""Manifest-driven fresh per-case native D5.5 execution; unchanged 600s solver cap."""
import asyncio,json,shutil,tempfile
from pathlib import Path
from scripts.d5_5_gpu_plugin.score_pilot import score,scoring_context
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
ROOT=Path(__file__).resolve().parents[2]

def write(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,indent=2)+'\n')

async def evaluate_case(public,submission,case,record,out):
 out=Path(out);out.mkdir(parents=True,exist_ok=False)
 reference=ROOT/record['directory'];controls=ROOT/record['control']
 await asyncio.to_thread(scoring_context,reference)
 b=C2ClusterSandbox(out/'sandbox',role='scoring',resources=dict(cpu=4,ram_gib=16,gpu=1,storage_gib=12,seconds=1800),queue_seconds=180)
 result=dict(case=case,completed=False,valid=False,model_calls=0)
 try:
  write(out/'prepare.json',await b.prepare_cluster(ROOT/'artifacts/d4_3/current/runtime',public))
  await b.put_directory(submission,'/runtime/stage/submission',max_bytes=5*1024**3,submission=True)
  with tempfile.TemporaryDirectory(prefix='d55-core12-controls-') as tmp:
   shutil.copy2(controls,Path(tmp)/'controls.json');await b.put_directory(Path(tmp),'/runtime/stage/controls',max_bytes=1024**2)
  command='(mkdir -p /work/build && cp -R /public/sdk /work/build/sdk && if [ -d /stage/submission/sdk ]; then cp -R /stage/submission/sdk/. /work/build/sdk/; fi) || exit 125; command -v g++ >/dev/null || exit 127; g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk -I/public/include /stage/submission/contact.cpp -o /work/build/contact.so'
  compiled=await b.execute(['bash','-lc',command],120);write(out/'compile.json',compiled)
  if compiled.get('status') not in ('finished','exited','completed','timeout','resource_limit','output_limit') or compiled.get('cleanup_confirmed') is False or compiled['exit_code'] in (125,126,127):raise RuntimeError('Trusted compiler staging failed')
  if compiled['exit_code']!=0:
   result.update(completed=True,score=0.,reason='candidate compilation failed',failure_category='candidate');return result
  command='PYTHONHOME=/opt/python PYTHONPATH=/public/deps:/public/sdk:/stage/submission LD_LIBRARY_PATH=/opt/lib OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/python/bin/python /work/build/sdk/component_run.py --inputs /public/inputs --library /public/sdk/d55_pbd.so --fluid-plugin /stage/submission/fluid.py --contact-plugin /work/build/contact.so --out /work/result --case '+case+' --duration 10 --controls /stage/controls/controls.json'
  run=await b.execute(['bash','-lc',command],600);write(out/'execution.json',run)
  if run.get('status') not in ('finished','exited','completed','timeout','resource_limit','output_limit') or run.get('cleanup_confirmed') is False:raise RuntimeError('Native execution infrastructure failed')
  if run['exit_code']!=0:
   result.update(completed=True,score=0.,reason='candidate execution failed',failure_category='candidate');return result
  await b.get_directory('/workspace/session/work/result',out/'result',max_bytes=1024**3)
  result.update(await asyncio.to_thread(score,out/'result',reference,'c2-observable-v1:D5.5'),completed=True)
  return result
 finally:
  result['cleanup_confirmed']=await b.close();write(out/'status.json',result)
  if not result['cleanup_confirmed']:raise RuntimeError('Unconfirmed native cleanup')

async def evaluate(candidate,submission,output,cases):
 from caesrbench.tasks.d5_common.execution import corpus_binding
 metadata=corpus_binding(candidate,'D5.5')
 if not metadata or not cases or len(set(cases))!=len(cases) or set(cases)-set(metadata['corpus_contract']['cases']):raise ValueError('Unknown/duplicate native corpus selection')
 refs=json.loads((candidate/'references.json').read_text());semaphore=asyncio.Semaphore(3)
 async def one(case):
  async with semaphore:return await evaluate_case(candidate/'public',submission,case,refs[case],output/case)
 results=await asyncio.gather(*(one(c) for c in cases),return_exceptions=True)
 errors=[repr(r) for r in results if isinstance(r,BaseException)]
 if errors:raise RuntimeError('Native case failures (all owned tasks awaited): '+repr(errors))
 return results
