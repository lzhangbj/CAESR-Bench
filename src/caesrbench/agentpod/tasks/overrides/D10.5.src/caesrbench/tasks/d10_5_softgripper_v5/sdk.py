"""Local hypothesis simulator. No target connection or trusted deadline state."""
from copy import deepcopy
import json,math,subprocess,tempfile,hashlib,os,signal
from pathlib import Path
import mujoco
import numpy as np
from .model import World,VERSION
from .experiments import EXPERIMENTS,DT,schedule
from .native import rollout

class Client:
 def __init__(self,sequence='s01'):
  if sequence not in EXPERIMENTS:raise ValueError('Unknown sequence')
  self.sequence=sequence;self.history={};self.reset()
 def reset(self):
  c=EXPERIMENTS[self.sequence]
  self.world=World(fingers=3,fixture='object',dt=DT,object_kind=c['object_kind'],object_mass=c['object_mass'],object_yaw=c['object_yaw'])
  self.history={};return self.inspect()
 def inspect(self):return self.world.snapshot()
 def checkpoint(self,name):
  if not isinstance(name,str) or not name:raise ValueError('Nonempty checkpoint name required')
  w=self.world;spec=mujoco.mjtState.mjSTATE_INTEGRATION
  state=np.empty(mujoco.mj_stateSize(w.model,spec));mujoco.mj_getState(w.model,w.data,state,spec)
  extra={k:deepcopy(getattr(w,k)) for k in ('mass','supply_mass','valves','mass_initial','external_mass','pressure_work','external_work')}
  self.history[name]=(state,extra,[(x.number,x.lastinfo) for x in w.data.warning])
 def rewind(self,name):
  if name not in self.history:raise ValueError('Unknown/invalidated checkpoint')
  state,extra,warnings=self.history[name];w=self.world
  mujoco.mj_setState(w.model,w.data,state,mujoco.mjtState.mjSTATE_INTEGRATION)
  for k,v in extra.items():setattr(w,k,deepcopy(v))
  mujoco.mj_kinematics(w.model,w.data)
  for row,(number,last) in zip(w.data.warning,warnings):row.number=number;row.lastinfo=last
  return self.inspect()
 def execute(self,seconds,controls=None):
  if isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not math.isfinite(seconds) or seconds<=0:raise ValueError('Positive finite duration required')
  requested=round(seconds/DT)
  if abs(requested*DT-seconds)>1e-09:raise ValueError('Duration must be an integer number of fixed steps')
  step=round(self.world.data.time/DT);count=min(requested,100000-step)
  if count<=0:return {'executed_steps':0,'clipped':True,'state':self.inspect()}
  if controls is None:u=schedule(self.sequence)[step:step+count]
  else:
   u=np.asarray(controls,dtype=float)
   if u.shape==(9,):u=np.repeat(u[None,:],count,axis=0)
   elif u.shape==(requested,9):u=u[:count]
   else:raise ValueError('Controls must be one row or one row per requested step')
  rollout(self.world,u,count)
  return {'executed_steps':count,'clipped':count<requested,'state':self.inspect()}
 def render_jobs(self):
  w=self.world;mujoco.mj_kinematics(w.model,w.data)
  geoms=[dict(name=mujoco.mj_id2name(w.model,mujoco.mjtObj.mjOBJ_GEOM,i),type=int(w.model.geom_type[i]),size=w.model.geom_size[i].tolist(),rgba=w.model.geom_rgba[i].tolist()) for i in range(w.model.ngeom)]
  return dict(version=VERSION,sequence=self.sequence,geoms=geoms,frames=[dict(time=float(w.data.time),position=w.data.geom_xpos.tolist(),rotation=w.data.geom_xmat.reshape(-1,3,3).tolist())])
 def close(self):
  process=getattr(self,'_render_process',None)
  if process is not None:
   if process.poll() is None:os.killpg(process.pid,signal.SIGKILL)
   process.wait();self._render_process=None
  temporary=getattr(self,'_render_tmp',None)
  if temporary is not None:temporary.cleanup();self._render_tmp=None
 def __del__(self):
  try:self.close()
  except Exception:pass
 def observe(self,directory,*,blender,view='oblique'):
  if view not in ('oblique','wrist'):raise ValueError('Unknown view')
  job=self.render_jobs();key=hashlib.sha256(json.dumps([job['geoms'],view,str(blender)],sort_keys=True).encode()).hexdigest()
  process=getattr(self,'_render_process',None)
  if process is None or process.poll() is not None or getattr(self,'_render_key',None)!=key:
   self.close()
   version=subprocess.run([str(blender),'--version'],check=True,capture_output=True,text=True).stdout.splitlines()[0]
   if version!='Blender 4.5.3 LTS':raise RuntimeError('Blender 4.5.3 LTS required')
   self._render_tmp=tempfile.TemporaryDirectory(prefix='d105-render-');tmp=Path(self._render_tmp.name);jobs=tmp/'jobs.json';jobs.write_text(json.dumps(job))
   self._render_process=subprocess.Popen([str(blender),'-b','-t','4','--python-exit-code','1','--python',str(Path(__file__).with_name('render.py')),'--','--jobs',str(jobs),'--output',str(tmp/'output'),'--camera',view,'--serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
   self._render_key=key;self._wait_renderer('D105_READY')
  dest=Path(directory).resolve();dest.mkdir(parents=True,exist_ok=True)
  self._render_process.stdin.write(json.dumps({'job':job,'output':str(dest)})+'\n');self._render_process.stdin.flush();self._wait_renderer('D105_DONE')
  return {'rgb':str(dest/'00000.png'),'calibration':str(dest/'receipt.json'),'time':float(self.world.data.time)}
 def _wait_renderer(self,marker):
  lines=[]
  for line in self._render_process.stdout:
   lines.append(line)
   if line.strip()==marker:return
  raise RuntimeError('Renderer exited: '+''.join(lines[-15:]))

def main():
 import argparse
 p=argparse.ArgumentParser();p.add_argument('--sequence',choices=EXPERIMENTS,default='s01');p.add_argument('--seconds',type=float,default=0.1);p.add_argument('--output',type=Path,required=True);p.add_argument('--blender');p.add_argument('--view',default='oblique');a=p.parse_args()
 c=Client(a.sequence);r=c.execute(a.seconds)
 a.output.mkdir(parents=True,exist_ok=True)
 (a.output/'local_state.json').write_text(json.dumps(r,default=lambda x:x.tolist()))
 if a.blender:c.observe(a.output,blender=a.blender,view=a.view)
 print(json.dumps({'time':float(c.world.data.time),'output':str(a.output)}))
if __name__=='__main__':main()
