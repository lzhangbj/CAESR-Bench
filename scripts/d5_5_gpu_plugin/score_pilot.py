"""Evaluate immutable pilot submission on the two full private test controls."""
import argparse,asyncio,hashlib,json,sys,tempfile,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
from caesrbench.tasks.d5_5_coupling.protocol import Clock
from caesrbench.tasks.d5_5_coupling.scoring import score_case, METRIC_VERSION, LEGACY_METRIC_VERSION
from caesrbench.tasks.c2_common.evaluation_support import reference_checked
from scripts.d5_5_gpu_plugin.geometry import inertia,mesh,samples
PILOT=ROOT/'artifacts/d5_5/pilot_20min_20261024'
BASE=ROOT/'artifacts/d5_5/gpu_plugin_20261023'
class CandidateCompileFailure(Exception):pass
def write(p,v):p.write_text(json.dumps(v,indent=2)+'\n')
def scoring_context(reference):
 geometry=ROOT/'artifacts/d5_5/gpu_20261023/serial_surge'
 centers=[];surfaces=[]
 for part in json.loads((geometry/'geometry.json').read_text())['components'][7:]:
  lines=(geometry/(part['name']+'.obj')).read_text().splitlines()
  v=np.array([[float(x) for x in l.split()[1:]] for l in lines if l.startswith('v ')],dtype='float32').astype('float64')
  f=np.array([[int(x)-1 for x in l.split()[1:]] for l in lines if l.startswith('f ')])
  _,center,_=inertia(v,f,part['density']);centers.append(center)
  coarse,faces,_=mesh(part['shape'],part['size']);surfaces.append(samples(coarse,faces,.03)-center)
 clock=object.__new__(Clock);clock.volume=46786*.8*.03**3;clock.body_centers=np.array(centers)
 expected=[f'{i:04d}.npz' for i in range(201)]
 # Missing/corrupt truth is infrastructure failure, even for a bad submission.
 for i,name in enumerate(expected):
  reference_checked('D5.5',name,reference/'states'/name,lambda path:clock.public_state(path,i/20))
 return clock,surfaces

def score(candidate,reference,metric_version=METRIC_VERSION):
 if metric_version not in (METRIC_VERSION,LEGACY_METRIC_VERSION,'c2-observable-v1:D5.5'):raise ValueError('unknown metric version')
 clock,surfaces=scoring_context(reference)
 expected=[f'{i:04d}.npz' for i in range(201)]
 if sorted(p.name for p in (candidate/'states').glob('*.npz'))!=expected:return dict(valid=False,score=0.,reason='missing or extra frames',metric_version=metric_version)
 try:clock.public_state(candidate/'states'/'0000.npz',0.)
 except (ValueError,KeyError,OSError) as error:return dict(valid=False,score=0.,reason=str(error),failed_frame='0000.npz',metric_version=metric_version)
 if metric_version=='c2-observable-v1:D5.5':
  from caesrbench.tasks.d5_5_coupling.unified_metric import score_stream
  def pairs():
   for i,name in enumerate(expected[1:],1):
    ref=reference_checked('D5.5',name,reference/'states'/name,lambda path:clock.public_state(path,i/20))
    yield clock.public_state(candidate/'states'/name,i/20),ref
  try:return score_stream(pairs(),surfaces)
  except (ValueError,KeyError,OSError,FloatingPointError) as error:
   return dict(valid=False,score=0.,reason=str(error),metric_version=metric_version,
               whole_mean=0.,**{f'score_tail_{f}':0. for f in (10,25,50,100)})
 rows=[]
 with tempfile.TemporaryDirectory(prefix='d55-pilot-score-') as tmp:
  pred=Path(tmp)/'pred.npz';truth=Path(tmp)/'truth.npz'
  for i,name in enumerate(expected[1:],1):
   t=i/20
   try: np.savez(pred,**clock.public_state(candidate/'states'/name,t))
   except (ValueError,KeyError,OSError) as error: return dict(valid=False,score=0.,reason=str(error),failed_frame=name,metric_version=metric_version)
   np.savez(truth,**reference_checked('D5.5',name,reference/'states'/name,lambda path:clock.public_state(path,t)))
   r=score_case([pred],[truth],[t],clock.volume,surfaces,metric_version)
   rows.append(dict(frame=name,time_s=t,**r))
 valid=all(r['valid'] for r in rows)
 return dict(valid=valid,score=float(np.mean([r['score'] for r in rows])) if valid else 0.,scored_frames=len(rows),frames=rows,metric_version=metric_version)
async def main():
 global PILOT
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--pilot',type=Path,default=PILOT);parser.add_argument('--out',type=Path);parser.add_argument('--public',type=Path,default=ROOT/'artifacts/d5_5/gpu_release_20261023/public');parser.add_argument('--metric-version',choices=[METRIC_VERSION,LEGACY_METRIC_VERSION,'c2-observable-v1:D5.5'],default=METRIC_VERSION);args=parser.parse_args()
 PILOT=args.pilot.resolve();out=(args.out or PILOT/'test_evaluation').resolve();out.mkdir(exist_ok=False)
 submission=PILOT/('accepted_submission' if (PILOT/'accepted_submission').exists() else 'submission')
 hashes={str(p.relative_to(submission)):hashlib.sha256(p.read_bytes()).hexdigest() for p in submission.rglob('*') if p.is_file()}
 write(out/'plan.json',dict(submission_sha256=hashes,model_calls=0,cases=['test_phase','test_reverse'],duration_s=10,frames_per_case=200,reference='fixed GPU correct witness',aggregation='equal mean of the two existing case scores',scorer_sha256=hashlib.sha256((ROOT/'src/caesrbench/tasks/d5_5_coupling/scoring.py').read_bytes()).hexdigest()))
 b=C2ClusterSandbox(out/'sandbox',role='scoring',resources=dict(cpu=4,ram_gib=16,gpu=1,storage_gib=12,seconds=1800),queue_seconds=180)
 result=dict(completed=False,model_calls=0,cases={},metric_version=args.metric_version)
 try:
  from caesrbench.tasks.d5_common.delivery import inventory
  public=args.public.resolve();parent=public.parent
  if (parent/'public_manifest.json').is_file():expected_public=json.loads((parent/'public_manifest.json').read_text())
  else:expected_public={name:entry['sha256'] for name,entry in json.loads((parent/'manifest.json').read_text())['public_files'].items()}
  if inventory(public)!=expected_public:raise ValueError('public inventory/hash mismatch')
  write(out/'public_binding.json',dict(public=str(public),sha256=expected_public))
  for case in ('test_phase','test_reverse'):
   await asyncio.to_thread(scoring_context,BASE/'cluster_witness_v2'/case)
  await b.prepare_cluster(ROOT/'artifacts/d4_3/current/runtime',public)
  await b.put_directory(submission,'/runtime/stage/submission',max_bytes=5*1024**3,submission=True)
  with tempfile.TemporaryDirectory(prefix='d55-controls-') as tmp:
   import shutil
   for case in ['test_phase','test_reverse']:shutil.copy2(BASE/'private_witness'/(case+'.json'),Path(tmp)/(case+'.json'))
   await b.put_directory(Path(tmp),'/runtime/stage/controls',max_bytes=1024**2)
  # Reserve a distinct exit for trusted staging; only the compiler's result is
  # candidate-owned. Missing/non-executable compiler tools remain host failures.
  compile=await b.execute(['bash','-lc','(mkdir -p /work/build && cp -R /public/sdk /work/build/sdk && if [ -d /stage/submission/sdk ]; then cp -R /stage/submission/sdk/. /work/build/sdk/; fi) || exit 125; command -v g++ >/dev/null || exit 127; g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk -I/public/include /stage/submission/contact.cpp -o /work/build/contact.so'],120)
  write(out/'compile.json',compile)
  if (compile.get('status') not in ('finished','exited','completed','timeout','resource_limit','output_limit')
      or compile.get('cleanup_confirmed') is False):
   raise RuntimeError('compiler execution infrastructure failed: '+str(compile.get('status')))
  if compile['exit_code'] in (125,126,127):raise RuntimeError('compiler staging/tool unavailable')
  if compile['exit_code']!=0 or compile['status'] in ('timeout','resource_limit','output_limit'):
   raise CandidateCompileFailure('candidate contact.cpp compilation failed')
  prefix='PYTHONHOME=/opt/python PYTHONPATH=/public/deps:/public/sdk:/stage/submission LD_LIBRARY_PATH=/opt/lib OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/python/bin/python /work/build/sdk/component_run.py --inputs /public/inputs --library /public/sdk/d55_pbd.so --fluid-plugin /stage/submission/fluid.py --contact-plugin /work/build/contact.so '
  for case in ['test_phase','test_reverse']:
   print('Running '+case,flush=True)
   r=await b.execute(['bash','-lc',prefix+f'--out /work/{case} --case {case} --duration 10 --controls /stage/controls/{case}.json'],600)
   write(out/(case+'_execution.json'),r)
   if r['exit_code']!=0:
    failure=dict(valid=False,score=0.,reason='execution failed',status=r['status'])
    try:
     await b.get_directory('/workspace/session/work/'+case,out/case,max_bytes=1024**3)
     if (out/case/'failure.json').is_file():failure['diagnostics']=json.loads((out/case/'failure.json').read_text())
    except Exception as exc:failure['diagnostic_collection_error']=type(exc).__name__+': '+str(exc)
    result['cases'][case]=failure
   else:
    await b.get_directory('/workspace/session/work/'+case,out/case,max_bytes=1024**3)
    print('Scoring '+case,flush=True)
    scored=await asyncio.to_thread(score,out/case,BASE/'cluster_witness_v2'/case,args.metric_version)
    write(out/(case+'_score.json'),scored)
    result['cases'][case]={k:v for k,v in scored.items() if k!='frames'}
   write(out/'progress.json',result);print(json.dumps(result['cases'][case]),flush=True)
  result['completed']=True;result['score']=float(np.mean([r['score'] for r in result['cases'].values()]))
 except CandidateCompileFailure as e:
  result['cases']={case:dict(valid=False,score=0.,whole_mean=0.,reason=str(e),
      metric_version=args.metric_version,failure_category='candidate',failure='compilation_failed',
      **{f'score_tail_{f}':0. for f in (10,25,50,100)}) for case in ('test_phase','test_reverse')}
  result.update(completed=True,score=0.)
 except Exception as e:result['error']=repr(e)
 finally:
  try:result['cleanup_confirmed']=await b.close()
  except Exception as exc:
   result['cleanup_confirmed']=False;result['cleanup_error']=repr(exc)
  result['submission_unchanged']=hashes=={str(p.relative_to(submission)):hashlib.sha256(p.read_bytes()).hexdigest() for p in submission.rglob('*') if p.is_file()}
  if not result['cleanup_confirmed'] or not result['submission_unchanged']:
   result['completed']=False;result.pop('score',None)
   result['infrastructure_failure']='cleanup or submission integrity failed'
  write(out/'summary.json',result)
 print(json.dumps(result),flush=True)
if __name__=='__main__':asyncio.run(main())
