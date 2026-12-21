"""Frozen observable geometry metric; no scoring of private state."""
from common import *
import numpy as np
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from caesrbench.tasks.d6_common.errors import InfrastructureError, InvalidPrediction, real_array, reference_npz

def geometry(disp,a):
 coords=a['coords'];members=a['members'];T=len(disp);points=[]
 for i,j in members:
  v=coords[j]-coords[i];L=np.linalg.norm(v);e=v/L;seed=np.array([0,0,1]) if abs(e[2])<.9 else np.array([1,0,0]);u=np.cross(seed,e);u/=np.linalg.norm(u);v=np.cross(e,u)
  for t in np.linspace(.05,.95,9):
   pos=(1-t)*coords[i]+t*coords[j]+(2*t**3-3*t*t+1)*disp[:,i,:3]+(-2*t**3+3*t*t)*disp[:,j,:3]+(t**3-2*t*t+t)*L*np.cross(disp[:,i,3:],e)+(t**3-t*t)*L*np.cross(disp[:,j,3:],e)
   rot=(1-t)*disp[:,i,3:]+t*disp[:,j,3:]
   for offset in [.12*u,-.12*u,.12*v,-.12*v]:points.append(pos+offset+np.cross(rot,offset))
 columns=np.stack(points[:12*9*4],axis=1);beams=np.stack(points[12*9*4:],axis=1);floors=(coords[a['floors']]+disp[:,a['floors'],:3]).reshape(T,-1,3)
 return dict(columns=columns,beams=beams,floors=floors)
def evaluate(pred,truth,metric_version=None):
 from caesrbench.tasks.d6_common.metrics import check_version,structure,load_version
 metric_version=metric_version or load_version(PUBLIC,'D6.4')
 unified=check_version(metric_version,'D6.4')
 a=reference_npz(OUT/'mechanics.npz');gt=reference_npz(truth)
 try:
  real_array(gt['time'],name='reference time');real_array(gt['disp'],name='reference displacement')
  if gt['time'].ndim!=1 or gt['disp'].shape!=(len(gt['time']),40,6) or not np.all(np.diff(gt['time'])>0) or not (gt['time']>=12).any():raise ValueError('reference schema')
  tg=geometry(gt['disp'],a)
 except Exception as exc:raise InfrastructureError('Invalid structural reference/mechanics') from exc
 try:
  with np.load(pred,allow_pickle=False) as z:p={k:z[k].copy() for k in ['time','disp']}
  real_array(p['disp'],shape=gt['disp'].shape,name='displacement')
  real_array(p['time'],shape=gt['time'].shape,name='time')
  if not np.allclose(p['time'],gt['time'],atol=1e-7,rtol=0):raise ValueError('time mismatch')
 except Exception as exc:raise InvalidPrediction('invalid trajectory schema') from exc
 pg=geometry(p['disp'],a);report={}
 for label,mask in [('full',gt['time']>0),('aftershock',gt['time']>=12)]:
  groups={}
  for group in pg:
   d=pg[group][mask]-tg[group][mask];rms=np.sqrt(np.mean(np.sum(d*d,axis=-1),axis=0));groups[group]=dict(rms_m=float(np.sqrt(np.mean(rms*rms))),mean_site_error_m=float(rms.mean()),scores={str(tau):float(np.mean(100/(1+(rms/tau)**2))) for tau in [.01,.02,.04]})
  report[label]=dict(groups=groups,score=float(np.mean([v['scores']['0.02'] for v in groups.values()])),rms_m=float(np.sqrt(np.mean([v['rms_m']**2 for v in groups.values()]))))
 for row in report.values():
  if not np.isfinite(row['score']) or not 0<=row['score']<=100 or not np.isfinite(row['rms_m']):raise InvalidPrediction('nonfinite or out-of-range score')
 if unified:
  import copy
  report['legacy']=copy.deepcopy(report)
  errors={g:np.linalg.norm(pg[g]-tg[g],axis=2) for g in pg}
  report['full'].update(structure(errors,gt['time']))
  report['aftershock'].update(structure(errors,gt['time'],aftershock_only=True))
  report['metric_version']=metric_version
 return report
