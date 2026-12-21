"""Trusted-engine protocol clock. This module is not loaded in the learner worker."""
import json,os,sys
from pathlib import Path
import numpy as np
from .scoring import validate,rotation
from caesrbench.tasks.c2_common.evaluation_support import numeric_npz

from caesrbench.tasks.d5_common.raw_output import raw_state
class Clock:
 def __init__(self,output_dir,volume,duration,fps):
  self.output_dir=Path(output_dir).resolve();self.output_dir.mkdir(parents=True,exist_ok=True)
  self.body_centers=np.array(json.loads(os.environ.get('D55_BODY_CENTERS','[[0,0,0],[0,0,0],[0,0,0]]')))
  self.volume=volume;self.duration=duration;self.fps=fps;self.initialized=False;self.target=0.;self.pending=None
  self.stream=os.fdopen(os.dup(1),'w',buffering=1)
  os.dup2(2,1) # Native stdout is diagnostic, protocol responses use the saved descriptor.
 def reply(self,request,status='ok',**output):
  value=dict(request_id=request.get('request_id') if isinstance(request,dict) else None,status=status)
  value['output' if status=='ok' else 'error']=output
  self.stream.write(json.dumps(value,allow_nan=False)+'\n')
 def public_state(self,path,t):
  raw=raw_state(path,t);original_time=float(raw['time']);n=len(raw['positions'])
  result=dict(time_s=np.array(original_time,dtype='float64'),body_positions_m=raw['body_positions'].astype('float64'),body_quaternions_xyzw=raw['body_quaternions_xyzw'].astype('float64'),body_linear_velocities_m_s=raw['body_velocities'].astype('float64'),body_angular_velocities_rad_s=raw['body_angular_velocities'].astype('float64'),fluid_positions_m=raw['positions'].astype('float64'),fluid_velocities_m_s=raw['velocities'].astype('float64'),fluid_volumes_m3=np.full(n,self.volume/n,dtype='float64'))
  result['body_positions_m']+=np.array([rotation(q)@center for q,center in zip(result['body_quaternions_xyzw'],self.body_centers)])
  return validate(result,t,self.volume)
 def pause(self,path,t):
  if t+1e-8<self.target:return
  if self.pending is not None:self.reply(self.pending,time_s=t);self.pending=None
  while True:
   line=sys.stdin.readline()
   if not line:raise EOFError('protocol stream closed')
   request={}
   try:
    request=json.loads(line,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite JSON')))
    if not isinstance(request,dict) or set(request)!={'request_id','method','payload'} or not isinstance(request.get('request_id'),str) or not request['request_id']:raise ValueError('invalid request envelope')
    method=request['method'];payload=request['payload']
    keys={'init':set(),'advance':{'target_time_s'},'export_state':{'time_s','state_path'},'close':set()}
    if method not in keys or not isinstance(payload,dict) or set(payload)!=keys[method]:raise ValueError('invalid method payload')
    if method=='init':
     if self.initialized:raise ValueError('one init per case process')
     self.initialized=True;self.reply(request,time_s=0.)
    elif not self.initialized:raise ValueError('init required')
    elif method=='advance':
     target=payload['target_time_s']
     if isinstance(target,bool) or not isinstance(target,(float,int)) or not np.isfinite(target) or not t+1e-8<target<=self.duration+1e-8 or abs(target*self.fps-round(target*self.fps))>1e-8:raise ValueError('target must be a later declared output time')
     self.target=float(target);self.pending=request;return
    elif method=='export_state':
     if isinstance(payload['time_s'],bool) or not isinstance(payload['time_s'],(int,float)) or not np.isfinite(payload['time_s']) or abs(float(payload['time_s'])-t)>1e-8:raise ValueError('export clock mismatch')
     name=payload['state_path']
     if not isinstance(name,str) or Path(name).is_absolute() or Path(name).suffix!='.npz':raise ValueError('relative NPZ path required')
     dest=(self.output_dir/name).resolve()
     if not dest.is_relative_to(self.output_dir):raise ValueError('output path escape')
     dest.parent.mkdir(parents=True,exist_ok=True);np.savez_compressed(dest,**self.public_state(path,t));self.reply(request,time_s=t,state_path=name)
    elif method=='close':self.reply(request,time_s=t);raise SystemExit(0)
    else:raise ValueError('unknown method')
   except (ValueError,KeyError,TypeError,OSError) as e:self.reply(request,'error',message=str(e))
