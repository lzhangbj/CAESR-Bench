"""Two RGB cameras; private compiled geometry cache and pinned Blender runtime."""
import os,tempfile,shutil
import copy
import time
import hashlib,json
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
import mujoco as mj
from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
RENDER_REVISION='d75-eevee-manufactured-v4'

def visual_geometry_digest(model):
 fields=('geom_type','geom_bodyid','geom_size','geom_pos','geom_quat','geom_dataid','mesh_vert','mesh_face')
 h=hashlib.sha256()
 for name in fields:h.update(name.encode());h.update(getattr(model,name).tobytes())
 return h.hexdigest()

def verify_visual_assets(model):
 directory=Path(__file__).with_name('derived')
 if not directory.is_dir():directory=Path(__file__).with_name('assets')
 manifest=json.loads((directory/'visual_v10.json').read_text())
 if visual_geometry_digest(model)!=manifest['geometry_sha256']:
  raise ValueError('Baked visual geometry differs from physics model; rebuild visual_v10 assets')
 if hashlib.sha256((directory/'visual_v10.blend').read_bytes()).hexdigest()!=manifest['asset_sha256']:
  raise ValueError('Baked visual asset hash mismatch')

class CameraBridge:
 """Two independent persistent Blender contexts on the same allocated GPU.

 Both receive the same completed physics snapshot. Wait for both images before
 returning; neither process advances physics or changes observation timestamps.
 """
 def __init__(self,model,cameras,**kwargs):
  self.cameras=dict(cameras);self.workers={};self.pool=ThreadPoolExecutor(max_workers=len(cameras))
  directory=Path(kwargs.pop('out_dir'))
  try:
   for name in cameras:
    self.workers[name]=BlenderRenderer(model,cameras,out_dir=directory/name,**kwargs)
  except BaseException:
   self.close();raise
  self.hello={**next(iter(self.workers.values())).hello,'camera_workers':len(self.workers)}
  self.last_render_s=None;self.last_camera_spans=None
 def sync(self,data):
  for worker in self.workers.values():worker.sync(data)
 def render(self,cameras=None):
  names=list(self.cameras if cameras is None else cameras)
  if len(set(names))!=len(names) or any(n not in self.workers for n in names):raise ValueError('Unknown or duplicate camera')
  began=time.perf_counter()
  futures={n:self.pool.submit(self.workers[n].render,[n]) for n in names}
  wait(futures.values())
  frames={n:futures[n].result()[n] for n in names}
  self.last_render_s=time.perf_counter()-began
  self.last_camera_spans={n:self.workers[n].last_camera_spans[n] for n in names}
  return frames
 def export_scene(self,path):
  return next(iter(self.workers.values())).export_scene(path)
 def close(self):
  self.pool.shutdown(wait=True)
  errors=[]
  for worker in self.workers.values():
   try:worker.close()
   except Exception as exc:errors.append(exc)
  if errors:raise errors[0]

class Renderer:
 def __init__(self,model,*,blender=None,blender_env=None,cameras=None,parallel=True,rgb_format='TARGA_RAW',render_threads=None,process_threads=None,style_path=None):
  model=copy.copy(model)  # Renderer material preparation must not mutate authoritative physics.
  if style_path is None:verify_visual_assets(model)
  self.directory=Path(tempfile.mkdtemp(prefix='d75_'));mesh=self.directory/'meshes';mesh.mkdir()
  for i in range(model.nmesh):
   a=int(model.mesh_vertadr[i]);b=int(model.mesh_faceadr[i])
   with (mesh/(model.mesh(i).name+'.obj')).open('w') as f:
    for v in model.mesh_vert[a:a+model.mesh_vertnum[i]]:f.write('v %.9g %.9g %.9g\n'%tuple(v))
    for face in model.mesh_face[b:b+model.mesh_facenum[i]]:f.write('f %d %d %d\n'%tuple(face+1))
  for g in range(model.ngeom):
   if model.geom_matid[g]>=0:model.geom_rgba[g]=model.mat_rgba[model.geom_matid[g]]
  env=dict(os.environ if blender_env is None else blender_env);env.pop('PYTHONHOME',None);env.pop('PYTHONPATH',None);env['OMP_NUM_THREADS']='4'
  cameras=cameras or {'head_rgb':(960,720),'left_wrist_rgb':(640,480)}
  bridge=CameraBridge if parallel and len(cameras)==2 else BlenderRenderer
  self.bridge=bridge(model,cameras,blender=blender,style=Path(style_path) if style_path else Path(__file__).with_name('blender_style.py'),geom_filter=lambda m,g:m.geom_group[g]!=3,mesh_dir=mesh,out_dir=self.directory/'bridge',env=env,depth_mode='none',eevee_samples=16,rgb_format=rgb_format,render_threads=render_threads,process_threads=process_threads)
  self.bridge.hello['render_revision']=RENDER_REVISION
  self.bridge.hello['render_pipeline']={'parallel':bridge is CameraBridge,'rgb_format':rgb_format,'render_threads':render_threads,'process_threads':process_threads}
 def __call__(self,data):
  self.bridge.sync(data);return {k:v[0] for k,v in self.bridge.render().items()}
 def close(self):
  self.bridge.close();shutil.rmtree(self.directory,ignore_errors=True)
