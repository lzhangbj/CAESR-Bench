"""Persistent CUDA/OIDN observation renderer shared by SDK and video generation."""
import json,os,queue,subprocess,tempfile,threading,time
from pathlib import Path
import mujoco
import numpy as np
from PIL import Image

class Renderer:
 def __init__(self,model,*,width=960,height=720,deadline=None):
  try:
   from caesrbench.tasks.d1_common.oracle_scene import blender_executable
   binary=blender_executable()
  except ImportError:
   binary=os.environ.get("CAESRBENCH_BLENDER_BINARY")
   if not binary:raise RuntimeError("Set CAESRBENCH_BLENDER_BINARY to Blender 4.5.3 LTS")
  version=subprocess.check_output([str(binary),"--version"],text=True).splitlines()[0]
  if version not in ("Blender 4.5.3 LTS","Blender 4.5.3"):raise RuntimeError("Blender 4.5.3 LTS required")
  self.model=model;self.deadline=deadline;self.tmp=tempfile.TemporaryDirectory(prefix='d101-gpu-');self.root=Path(self.tmp.name);self.process=None
  self.scene=mujoco.MjvScene(model,maxgeom=10000);self.option=mujoco.MjvOption();self.camera=mujoco.MjvCamera();self.width=width;self.height=height;self.messages=queue.Queue();self.index=0
  self.binary=binary
 def describe(self,data,camera,full=False):
  m=self.model;cid=m.camera(camera).id;self.camera.type=mujoco.mjtCamera.mjCAMERA_FIXED;self.camera.fixedcamid=cid
  mujoco.mjv_updateScene(m,data,self.option,None,self.camera,mujoco.mjtCatBit.mjCAT_ALL,self.scene)
  geoms=[];meshes={}
  for g in self.scene.geoms[:self.scene.ngeom]:
   if g.objtype!=mujoco.mjtObj.mjOBJ_GEOM or g.rgba[3]<0.01:continue
   gid=g.objid;row={'name':m.geom(gid).name or f'unnamed_{gid}','pos':g.pos.tolist(),'mat':g.mat.reshape(3,3).tolist()}
   if full:
    mid=int(m.geom_matid[gid]);mesh=None
    if g.type==mujoco.mjtGeom.mjGEOM_MESH:
     mi=int(m.geom_dataid[gid]);mesh=m.mesh(mi).name
     if mesh not in meshes:
      va=m.mesh_vertadr[mi];vn=m.mesh_vertnum[mi];fa=m.mesh_faceadr[mi];fn=m.mesh_facenum[mi];meshes[mesh]={'vertices':m.mesh_vert[va:va+vn].tolist(),'faces':m.mesh_face[fa:fa+fn].tolist()}
    row.update(type=int(g.type),mesh=mesh,size=g.size.tolist(),rgba=g.rgba.tolist(),material=m.mat(mid).name if mid>=0 else '')
   geoms.append(row)
  job={'key':'live','geoms':geoms,'camera':{'position':data.cam_xpos[cid].tolist(),'rotation':data.cam_xmat[cid].reshape(3,3).tolist(),'fovy':float(m.cam_fovy[cid]),'near':float(m.stat.extent*m.vis.map.znear)}}
  if full:
   from .model import ASSETS
   return {'resolution':[self.width,self.height],'meshes':meshes,'jobs':[job],'wood':str(Path(ASSETS)/'workshop_visuals/wood.png')}
  return job
 def wait(self,prefix):
  while True:
   if self.deadline is not None and time.monotonic()>=self.deadline:self.close();raise TimeoutError('Existing render deadline reached')
   try:line=self.messages.get(timeout=0.2)
   except queue.Empty:continue
   if line.startswith(prefix):return line
   if line=='EXIT':raise RuntimeError('Blender exited; inspect '+str(self.root/'render.log'))
 def render(self,data,camera,output=None):
  if self.process is None:
   description=self.describe(data,camera,True);source=self.root/'scene.json';source.write_text(json.dumps(description))
   cmd=[str(self.binary),'-b','-t','4','--python-exit-code','1','--python',str(Path(__file__).with_name('blender_render.py')),'--','--engine','cycles','--device','CUDA','--gpu-denoise','--input',str(source),'--out',str(self.root)]
   self.process=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
   def drain():
    with (self.root/'render.log').open('w') as log:
     for line in self.process.stdout:
      log.write(line);log.flush()
      if line.startswith('D101_'):self.messages.put(line.strip())
    self.messages.put('EXIT')
   self.thread=threading.Thread(target=drain,daemon=True);self.thread.start();self.wait('D101_READY')
  target=Path(output) if output else self.root/'frame.png';target.parent.mkdir(parents=True,exist_ok=True)
  job=self.describe(data,camera);job['output']=str(target.resolve());self.process.stdin.write(json.dumps(job)+'\n');self.process.stdin.flush();self.last_receipt=json.loads(self.wait('D101_DONE ').split(' ',1)[1])
  with Image.open(target) as im:return np.array(im.convert('RGB'))
 def close(self):
  if self.process is not None:
   if self.process.poll() is None:
    import signal
    os.killpg(self.process.pid,signal.SIGKILL)
   self.process.wait();self.thread.join(timeout=2);self.process=None
  self.tmp.cleanup()
