from common import *
from sandbox import run
import numpy as np,sys,shutil,time,zipfile
sys.dont_write_bytecode=True
sys.path.insert(0,str(PUBLIC));from sdk import validate, safe_frame, validate_manifest, InvalidOutput
from metrics import deposit,Grid
try:
 from observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction, liquid_region_errors
except ModuleNotFoundError:
 from caesrbench.tasks.d4_common.observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction, liquid_region_errors

try:
 from evaluation_support import numeric_npz, reference_checked, case_coverage
except ModuleNotFoundError:
 from caesrbench.tasks.c2_common.evaluation_support import numeric_npz, reference_checked, case_coverage


def reference_frame(path,index):
 # Original references contain positions/time; synthetic witnesses may also store volumes.
 with zipfile.ZipFile(path) as archive:has_volumes='volumes.npy' in archive.namelist()
 shapes={'positions':lambda s:len(s)==2 and s[1]==3 and 1<=s[0]<=500000,'time':lambda s:s in [(),(1,)]}
 if has_volumes:shapes['volumes']=lambda s:len(s)==1 and 1<=s[0]<=500000
 data=numeric_npz(path,shapes)
 if abs(float(data['time'].item())-index/24)>=1e-8:raise ValueError('Reference time mismatch')
 return data['positions']


def validate_reference(reference):
 for i in range(193):
  path=Path(reference)/'states'/f'{i:04d}.npz'
  reference_checked('D4.4',Path(reference).name,path,lambda p:reference_frame(p,i))


def score(output,reference,*,tail_fraction=None):
 fraction=read_fraction(PUBLIC) if tail_fraction is None else tail_fraction
 out=Path(output);start=time.monotonic()
 validate_reference(reference)
 validate_manifest(out)
 rows=[]
 for i in range(193):
  path=Path(reference)/'states'/f'{i:04d}.npz'
  def field(p):
   r=reference_frame(p,i);return deposit(r,np.full(len(r),VOLUME/len(r)))
  a=reference_checked('D4.4',Path(reference).name,path,field)
  p,w,t=safe_frame(out/f'{i:04d}.npz')
  if abs(t-i/24)>=1e-8:raise InvalidOutput('Invalid frame time')
  try:
   b=deposit(p,w)
   if not np.isfinite(b).all():raise ValueError('Nonfinite deposited volume')
  except (ValueError,FloatingPointError,OverflowError) as exc:raise InvalidOutput(str(exc)) from exc
  try:
   with np.errstate(over='raise',invalid='raise',divide='raise'):
    regional=liquid_region_errors(a,b,VOLUME,origin_x=Grid().origin[0],spacing=Grid().spacing)
    error=float(regional.mean());amount=float(abs(w.sum()-VOLUME)/VOLUME)
    if not np.isfinite([error,amount]).all():raise ValueError('Nonfinite derived liquid error')
  except (ValueError,FloatingPointError,OverflowError) as exc:raise InvalidOutput(str(exc)) from exc
  rows.append(dict(frame=i,time=t,l1=error,relative_amount_error=amount,region_l1=regional.tolist()))
  if time.monotonic()-start>300:raise TimeoutError('scoring deadline')
 try:
  with np.errstate(over='raise',invalid='raise',divide='raise'):
   error=float(np.mean([r['l1'] for r in rows]))
   region_errors,_=phase_mean([r['region_l1'] for r in rows],np.zeros(len(rows),dtype=int))
   tails=observable_summary(region_errors,.10,fraction)
 except (FloatingPointError,OverflowError) as exc:raise InvalidOutput('Nonfinite derived liquid aggregate') from exc
 return dict(valid=True,**tails,legacy_global_score=100/(1+error/.10),region_mean_l1=region_errors.tolist(),mean_l1=error,initial_l1=rows[0]['l1'],active_l1=float(np.mean([r['l1'] for r in rows if .5<=r['time']<=6.8])),settling_l1=float(np.mean([r['l1'] for r in rows if r['time']>6.8])),sensitivity={str(tau):100/(1+error/tau) for tau in [.05,.2]},rows=rows,scoring_seconds=time.monotonic()-start)

def evaluate(submission,directory,cases=None,case_definitions=None,reference_root=None):
 from caesrbench.tasks.c2_common.submission import check, MAX_SUBMISSION_BYTES
 check(submission,max_bytes=MAX_SUBMISSION_BYTES,schema_version=None)
 directory=Path(directory);directory.mkdir(parents=True,exist_ok=False);rows=[]
 allcases=json.loads((OUT/'private/cases.json').read_text()) if case_definitions is None else case_definitions
 coverage=case_coverage([c['id'] for c in allcases],cases,{c['id']:c['group'] for c in allcases})
 by_id={c['id']:c for c in allcases};cases=[by_id[n] for n in coverage['requested_cases']]
 references=OUT/'private/reference' if reference_root is None else Path(reference_root)
 for case in cases:validate_reference(references/case['id'])
 for case in cases:
  dest=directory/case['id'];work=dest/'work';work.mkdir(parents=True);(work/'submission').mkdir();write(dest/'input/request.json',dict(control={k:v for k,v in case.items() if k in ['left','right']},duration_s=8,dt_s=1/1200,output_hz=24))
  cmd=json.loads((Path(submission)/'submission.json').read_text())['command'];assert isinstance(cmd,list) and cmd and all(isinstance(s,str) for s in cmd)
  runner=['python3','-c',"import os,sys;os.chdir('/work/submission');os.execvp(sys.argv[1],sys.argv[1:])",*cmd,'--input','/input/request.json','--output','/work/output']
  r=run(work,PUBLIC,runner,180,extra_mounts=[(dest/'input','/input')],submission=submission);write(dest/'execution.json',r)
  try:
   if r['exit_code']:raise InvalidOutput('Simulation failure: '+str(r['exit_code'])+' '+r['stderr'][-500:])
   result=score(work/'output',(OUT/'private/reference' if reference_root is None else Path(reference_root))/case['id'])
  except InvalidOutput as e:result=dict(valid=False,**invalid_tail(20,read_fraction(PUBLIC)),failure_kind='submission_invalid',error=str(e))
  result.update(case=case['id'],group=case['group'],simulation_seconds=r['seconds']);write(dest/'score.json',result);rows.append(result);print('EVALUATED',Path(submission).name,case['id'],result['valid'],result['score'],flush=True)
  # All scores/errors and manifest retained. Validated outputs retained until operator cleanup.
 group={g:float(np.mean([r['score'] for r in rows if r['group']==g])) for g in sorted({r['group'] for r in rows})}
 weights=[1/len(group)/sum(r['group']==row['group'] for r in rows) for row in rows]
 corpus_metadata={}
 if (OUT/'corpus.json').exists():
  from caesrbench.tasks.c2_common.corpus import report_metadata
  corpus_metadata=report_metadata(json.loads((OUT/'corpus.json').read_text()))
 report=dict(**corpus_metadata,**aggregate_tails(rows,weights),tail_fraction=read_fraction(PUBLIC),**coverage,overall_score=float(np.mean(list(group.values()))) if coverage['complete_corpus'] else None,valid_count=sum(r['valid'] for r in rows),cases=len(rows),mean_score=float(np.mean(list(group.values()))),groups=group,results=[{k:v for k,v in r.items() if k!='rows'} for r in rows],submission_manifest=manifest(submission))
 if (OUT/'corpus.json').exists():
  from caesrbench.tasks.c2_common.reporting import attach_scores
  report=attach_scores(report,json.loads((OUT/'corpus.json').read_text()),task_id='D4.4')
 write(directory/'report.json',report);return report
if __name__=='__main__':evaluate(Path(sys.argv[1]),Path(sys.argv[2]))
