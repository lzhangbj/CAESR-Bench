"""D5.5 observation metrics: candidate v0.3 and explicit historical v0.2."""
from pathlib import Path
import zipfile
import numpy as np
from caesrbench.tasks.c2_common.evaluation_support import numeric_npz, reference_checked, ReferenceError
FIELDS={'time_s':(), 'body_positions_m':(3,3), 'body_quaternions_xyzw':(3,4), 'body_linear_velocities_m_s':(3,3), 'body_angular_velocities_rad_s':(3,3), 'fluid_positions_m':(None,3), 'fluid_velocities_m_s':(None,3), 'fluid_volumes_m3':(None,)}
MAX_BYTES=32*1024**2
METRIC_VERSION='d5.5-observation-v0.3'
LEGACY_METRIC_VERSION='d5.5-observation-v0.2'
class InvalidOutput(ValueError):pass

def validate(state,time_s,volume):
 if set(state)!=set(FIELDS):raise InvalidOutput('state fields')
 n=len(state['fluid_volumes_m3']);
 if not 0<n<=250000:raise InvalidOutput('sample count')
 for key,shape in FIELDS.items():
  array=state[key];expected=tuple(n if x is None else x for x in shape)
  if array.dtype!=np.dtype('float64') or array.shape!=expected or not np.isfinite(array).all():raise InvalidOutput('invalid '+key)
 if abs(float(state['time_s'])-time_s)>1e-8:raise InvalidOutput('clock mismatch')
 if np.max(abs(np.linalg.norm(state['body_quaternions_xyzw'],axis=1)-1))>1e-6:raise InvalidOutput('nonunit quaternion')
 weights=state['fluid_volumes_m3']
 if np.any(weights<=0) or abs(weights.sum()-volume)>volume*1e-6:raise InvalidOutput('fluid volume')
 pos=state['fluid_positions_m']
 if np.any(pos<[-1.6,-.8,-.2]) or np.any(pos>[1.6,.8,3.8]):raise InvalidOutput('fluid observation domain')
 return state

def load_state(path,time_s,volume):
 shapes={key:(lambda s,expected=expected:len(s)==len(expected) and
  all(a==b if b is not None else 0<a<=250000 for a,b in zip(s,expected))) for key,expected in FIELDS.items()}
 state=numeric_npz(path,shapes,max_bytes=MAX_BYTES,preserve_dtype=True,exact_dtype='float64')
 return validate(state,time_s,volume)

def rotation(q):
 x,y,z,w=np.asarray(q);return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],[2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],[2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])

def observe(state,h):
 origin=np.array([-1.6,-.8,-.2]);shape=np.ceil(np.array([3.2,1.6,4.0])/h).astype(int)+2
 points=(state['fluid_positions_m']-origin)/h;lo=np.floor(points).astype(int);fraction=points-lo
 size=int(np.prod(shape));v=np.zeros(size);p=np.zeros((size,3));weights=state['fluid_volumes_m3'];vel=state['fluid_velocities_m_s']
 for dx in (0,1):
  for dy in (0,1):
   for dz in (0,1):
    d=np.array([dx,dy,dz]);index=np.ravel_multi_index((lo+d).T,shape);w=weights*np.prod(np.where(d,fraction,1-fraction),axis=1)
    v+=np.bincount(index,weights=w,minlength=size)
    for axis in range(3):p[:,axis]+=np.bincount(index,weights=w*vel[:,axis],minlength=size)
 return v,np.divide(p,v[:,None],out=np.zeros_like(p),where=v[:,None]>0)

def velocity_error(va,ua,vb,ub,metric_version=METRIC_VERSION):
 """Reference-only denominators prevent invented motion diluting existing error.

 Reference motion keeps its own normalization. False motion outside that set
 adds a nonnegative term normalized by total reference volume. The 0.05 m/s
 activity threshold and 1 m/s error scale remain unchanged.
 """
 active_ref=np.linalg.norm(ub,axis=1)>.05
 active_pred=np.linalg.norm(ua,axis=1)>.05
 weights=np.maximum(va,vb)
 difference=np.linalg.norm(ua-ub,axis=1)
 if metric_version==LEGACY_METRIC_VERSION:
  active=active_ref|active_pred;w=weights[active]
  return float(np.sum(w*difference[active])/w.sum()) if w.sum()>0 else 0.
 if metric_version!=METRIC_VERSION:raise ValueError('unknown metric version')
 reference_motion_volume=float(vb[active_ref].sum())
 moving=float(np.sum(weights[active_ref]*difference[active_ref])/reference_motion_volume) if reference_motion_volume>0 else 0.
 false_motion=(~active_ref)&active_pred
 false=float(np.sum(weights[false_motion]*difference[false_motion])/vb.sum())
 return moving+false

def frame_error(pred,ref,surface_points,metric_version=METRIC_VERSION):
 if metric_version not in (METRIC_VERSION,LEGACY_METRIC_VERSION):raise ValueError('unknown metric version')
 body=[]
 for i,points in enumerate(surface_points):
  a=points@rotation(pred['body_quaternions_xyzw'][i]).T+pred['body_positions_m'][i];b=points@rotation(ref['body_quaternions_xyzw'][i]).T+ref['body_positions_m'][i]
  body.append(float(np.linalg.norm(a-b,axis=1).mean()))
 water=[]
 for h in (.08,.16):
  va,ua=observe(pred,h);vb,ub=observe(ref,h);dv=float(abs(va-vb).sum()/(2*vb.sum()))
  du=velocity_error(va,ua,vb,ub,metric_version)
  water.append((dv,du))
 return dict(body_surface_m=float(np.mean(body)),water=water,error=.5*min(1,float(np.mean(body))/.1)+.5*float(np.mean([.5*min(1,v)+.5*min(1,u) for v,u in water])))

def score_case(predictions,references,times,volume,surface_points,metric_version=METRIC_VERSION):
 if metric_version not in (METRIC_VERSION,LEGACY_METRIC_VERSION,'c2-observable-v1:D5.5'):raise ValueError('unknown metric version')
 times=np.asarray(times,dtype=float)
 if (times.ndim!=1 or not len(times) or not np.isfinite(times).all() or
     np.any(times<0) or np.any(np.diff(times)<=0) or not np.any(times>0) or
     not np.isfinite(volume) or volume<=0):raise ReferenceError('invalid scoring clock/volume')
 if len(references)!=len(times):raise ReferenceError('missing reference frames')
 if len(surface_points)!=3 or any(np.asarray(p).ndim!=2 or np.asarray(p).shape[1]!=3 or
     not len(p) or not np.isfinite(p).all() for p in surface_points):raise ReferenceError('invalid surface configuration')
 # Validate the entire reference first, including any declared initial frame.
 # Stream frames twice instead of retaining a potentially multi-GB trajectory.
 for r,t in zip(references,times):reference_checked('D5.5',str(t),r,lambda path:load_state(path,t,volume))
 try:
  if len(predictions)!=len(times):raise InvalidOutput('missing frames')
  if metric_version=='c2-observable-v1:D5.5':
   from .unified_metric import score_stream
   def pairs():
    for p,r,t in zip(predictions,references,times):
     ref=reference_checked('D5.5',str(t),r,lambda path:load_state(path,t,volume))
     pred=load_state(p,t,volume)
     if t>0:yield pred,ref
   return score_stream(pairs(),surface_points)
  errors=[]
  for p,r,t in zip(predictions,references,times):
   ref=reference_checked('D5.5',str(t),r,lambda path:load_state(path,t,volume))
   pred=load_state(p,t,volume)
   if t>0:
    with np.errstate(over='raise',invalid='raise',divide='raise'):
     row=frame_error(pred,ref,surface_points,metric_version)
    if not np.isfinite([row['error'],row['body_surface_m'],*np.asarray(row['water']).ravel()]).all():raise InvalidOutput('nonfinite metric')
    errors.append(row)
  return dict(valid=True,score=100*(1-float(np.mean([e['error'] for e in errors]))),frames=errors,metric_version=metric_version)
 except (InvalidOutput,ValueError,KeyError,OSError,zipfile.BadZipFile,EOFError,FloatingPointError) as error:
  result=dict(valid=False,score=0.,reason=str(error),metric_version=metric_version)
  if metric_version=='c2-observable-v1:D5.5':result.update(whole_mean=0.,**{f'score_tail_{f}':0. for f in (10,25,50,100)})
  return result
