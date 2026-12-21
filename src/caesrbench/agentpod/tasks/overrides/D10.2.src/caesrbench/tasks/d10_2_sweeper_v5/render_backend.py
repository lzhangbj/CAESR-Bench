"""Exact-version Cycles observation; same renderer used for evidence batches."""
import os,shutil,subprocess,tempfile,json
from pathlib import Path
from PIL import Image
import numpy as np
from .scene_export import scene_job

SAMPLES=8

def executable():
 binary=os.environ.get('CAESRBENCH_BLENDER_BINARY')
 if not binary:
  try:
   from caesrbench.tasks.d1_common.oracle_scene import blender_executable
   binary=str(blender_executable())
  except ImportError:binary=shutil.which('blender')
 if not binary:raise RuntimeError('Blender 4.5.3 LTS required; set CAESRBENCH_BLENDER_BINARY to its executable')
 version=subprocess.check_output([binary,'--version'],text=True).splitlines()[0]
 if version not in ('Blender 4.5.3','Blender 4.5.3 LTS'):raise RuntimeError(f'Expected Blender 4.5.3, got {version}')
 return binary

class PersistentRenderer:
 def __init__(self,world):
  import queue,threading
  self.tmp=tempfile.TemporaryDirectory(prefix='d102-observe-');self.root=Path(self.tmp.name);self.messages=queue.Queue();self.world=world
  job=self.root/'initial.json';job.write_text(json.dumps(scene_job(world)))
  args=[executable(),'-b','-t','4','--python-exit-code','1','--python',str(Path(__file__).with_name('blender_render.py')),'--','--jobs',str(job),'--output',str(self.root),'--samples',str(SAMPLES),'--width','640','--serve']
  self.process=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
  self.log=(self.root/'render.log').open('w')
  def drain():
   for line in self.process.stdout:
    self.log.write(line);self.log.flush()
    if line.startswith('D102_'):self.messages.put(line)
   self.messages.put('EXIT')
  self.thread=threading.Thread(target=drain,daemon=True);self.thread.start()
  try:self.wait('D102_READY')
  except BaseException:self.close();raise
 def wait(self,prefix):
  import queue
  while True:
   try:line=self.messages.get(timeout=max(0.01,self.world.get_time()))
   except queue.Empty:self.close();raise TimeoutError('Render deadline expired')
   if line.startswith(prefix):return line
   if line=='EXIT':raise RuntimeError((self.root/'render.log').read_text()[-3000:])
 def observe(self):
  job=self.root/'request.json';job.write_text(json.dumps(scene_job(self.world)));image=self.root/'rgb.png'
  self.process.stdin.write(json.dumps({'job':str(job),'output':str(image)})+'\n');self.process.stdin.flush();self.wait('D102_DONE')
  with Image.open(image) as im:return np.asarray(im.convert('RGB')).copy()
 def close(self):
  import signal
  if self.process.poll() is None:os.killpg(self.process.pid,signal.SIGKILL)
  self.process.wait();self.thread.join(timeout=2);self.log.close();self.tmp.cleanup()

def observe(world):
 if world.renderer is None:world.renderer=PersistentRenderer(world)
 return world.renderer.observe()
