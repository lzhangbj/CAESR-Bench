"""Deadline-only pilot variant (original frozen facade preserved). Only public files and own run outputs.

Each execution uses a fresh outer sandbox; submissions are staged before its
first command. No model client, private reference, or scoring callback is used.
"""
import base64,json,time
from pathlib import Path
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox

def public_demo_cases(public):
 public=Path(public)
 manifest=public/'corpus.json'
 if not manifest.exists():return ('demo_surge','demo_cross')
 value=json.loads(manifest.read_text())
 if value.get('corpus_version')!='c2-core12-v1' or value.get('task_id')!='D5.5':raise ValueError('Unknown public corpus')
 cases=value.get('demo_cases')
 if (not isinstance(cases,list) or len(cases)!=6 or len(set(cases))!=6 or
     any(not isinstance(c,str) or not c.startswith('demo_') or not c.replace('_','').isalnum() for c in cases)):
  raise ValueError('Six declared public demo IDs required')
 controls=json.loads((public/'inputs/controls.json').read_text())
 if set(controls)!=set(cases) or {p.name for p in (public/'demos').iterdir() if p.is_dir()}!=set(cases):
  raise ValueError('Public demo manifest/controls/directory mismatch')
 return tuple(cases)

class Development:
 def __init__(self,public,runtime,out,max_runs=4,max_total_s=6000,preflight=None):
  self.public=Path(public).resolve();self.runtime=Path(runtime).resolve();self.out=Path(out).resolve()
  self.out.mkdir(parents=True,exist_ok=False);self.submission=self.out/'submission';self.submission.mkdir()
  self.demo_cases=public_demo_cases(self.public)
  self.total_seconds=max_total_s;self.preflight=preflight;self.max_runs=max_runs;self.runs=0;self.deadline=time.monotonic()+max_total_s
 def path(self,root,name):
  p=(root/name).resolve()
  if not p.is_relative_to(root):raise ValueError('path outside permitted directory')
  return p
 def read(self,root,name,image=False):
  p=self.path(root,name)
  if not p.is_file() or p.stat().st_size>8*1024**2:raise ValueError('file unavailable or too large')
  if image and p.suffix!='.png':raise ValueError('PNG required')
  return dict(encoding='base64',data=base64.b64encode(p.read_bytes()).decode(),mime_type='image/png' if image else 'application/octet-stream')
 async def dispatch(self,op,**args):
  if getattr(self,"frozen",False) and op in {"write_source","run_demo"}:raise ValueError("Submission is frozen")
  with (self.out/'tools.jsonl').open('a') as log:log.write(json.dumps(dict(operation=op,time=time.time()))+'\n')
  if op=='list_public':return sorted(str(p.relative_to(self.public)) for p in self.public.rglob('*') if p.is_file())
  if op in {'read_public','read_public_image'}:return self.read(self.public,args['path'],op.endswith('_image'))
  if op in {'read_output','read_output_image'}:return self.read(self.out/'outputs',args['path'],op.endswith('_image'))
  if op=='write_source':
   p=self.path(self.submission,args['path']);source=args['source']
   if not isinstance(source,str):raise ValueError('text source required')
   from caesrbench.tasks.d5_common.package_io import write_file
   write_file(self.submission,args['path'],source.encode())
   return {'saved':args['path']}
  if op!='run_demo':raise ValueError('unsupported operation')
  import math
  requested=args.get('timeout_seconds')
  if requested is not None and (type(requested) not in (int,float) or not math.isfinite(requested) or requested<=0):raise ValueError('timeout_seconds must be finite and positive')
  operation_deadline=self.deadline if requested is None else min(self.deadline,time.monotonic()+requested)
  case=args['case'];duration=float(args.get('duration',10))
  if case not in self.demo_cases or not 0<duration<=10 or abs(duration*20-round(duration*20))>1e-9:raise ValueError('public demo/duration required')
  if time.monotonic()>=operation_deadline:raise ValueError('development deadline reached')
  for name in ['fluid.py','contact.cpp']:
   if not (self.submission/name).is_file():raise ValueError('missing '+name)
  self.runs+=1;run=self.out/f'run_{self.runs:03d}'
  b=C2ClusterSandbox(run,role='development',resources=dict(cpu=4,ram_gib=16,gpu=1,storage_gib=12,seconds=max(1,int(operation_deadline-time.monotonic()))),queue_seconds=max(1,int(operation_deadline-time.monotonic())))
  result={'status':'failed'}
  try:
   await b.prepare_cluster(self.runtime,self.public)
   await b.put_directory(self.submission,'/runtime/stage/submission',max_bytes=5*1024**3,submission=True)
   import tempfile,shutil
   with tempfile.TemporaryDirectory(prefix='d55-public-preview-') as tmp:
    shutil.copy2(Path(__file__).with_name('preview_state.py'),Path(tmp)/'preview_state.py')
    await b.put_directory(Path(tmp),'/runtime/stage/d55_preview',max_bytes=1024**2)
   if self.preflight is not None:await self.preflight(b,run)
   compile=await b.execute(['bash','-lc','mkdir -p /work/build && cp -R /public/sdk /work/build/sdk && if [ -d /stage/submission/sdk ]; then cp -R /stage/submission/sdk/. /work/build/sdk/; fi && g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk -I/public/include /stage/submission/contact.cpp -o /work/build/contact.so'],max(0.001,operation_deadline-time.monotonic()))
   (run/'compile.json').write_text(json.dumps(compile,indent=2))
   if compile['exit_code']!=0:return dict(status='compile_failed',log=compile.get('stderr',''))
   cmd='PYTHONHOME=/opt/python PYTHONPATH=/public/deps:/public/sdk:/stage/submission LD_LIBRARY_PATH=/opt/lib OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/python/bin/python /work/build/sdk/component_run.py --inputs /public/inputs --library /public/sdk/d55_pbd.so --fluid-plugin /stage/submission/fluid.py --contact-plugin /work/build/contact.so --out /work/result --case '+case+' --duration '+str(duration)
   execution=await b.execute(['bash','-lc',cmd],max(0.001,operation_deadline-time.monotonic()))
   (run/'execution.json').write_text(json.dumps(execution,indent=2))
   if execution['exit_code']==0:
    preview=await b.execute(['bash','-lc','PYTHONHOME=/opt/python PYTHONPATH=/public/deps LD_LIBRARY_PATH=/opt/lib /opt/python/bin/python /stage/d55_preview/preview_state.py /work/result'],max(0.001,operation_deadline-time.monotonic()))
    (run/'preview.json').write_text(json.dumps(preview,indent=2))
    if preview['exit_code']!=0:raise RuntimeError('own-output preview failed')
   own=self.out/'outputs'/f'run_{self.runs:03d}';own.parent.mkdir(exist_ok=True)
   await b.get_directory('/workspace/session/work/result',own,max_bytes=1024**3)
   result=dict(status='ok' if execution['exit_code']==0 else 'execution_failed',wall_s=execution.get('elapsed_seconds'),log=execution.get('stdout','')+execution.get('stderr',''),output_files=[str(p.relative_to(self.out/'outputs')) for p in own.rglob('*') if p.is_file()])
   return result
  finally:
   cleanup=await b.close();(run/'cleanup.json').write_text(json.dumps(dict(cleanup_confirmed=cleanup)))
   if not cleanup:raise RuntimeError('sandbox cleanup not confirmed')
