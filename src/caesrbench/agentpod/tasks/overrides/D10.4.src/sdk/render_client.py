"""Persistent three-view Blender client. Local state only; no target service."""
import hashlib,json,os,queue,signal,subprocess,threading,time
from pathlib import Path

class Renderer:
    def __init__(self, public, *, blender, cache, remaining=lambda:6000.0, device='GPU'):
        if device not in ('GPU','CPU'):raise ValueError('device must be GPU or CPU')
        self.public=Path(public).resolve();self.cache=Path(cache).resolve();self.cache.mkdir(parents=True,exist_ok=True)
        self.remaining=remaining;self.process=None;self.messages=queue.Queue()
        version=subprocess.run([str(blender),'--version'],capture_output=True,text=True,check=True,timeout=min(10,remaining())).stdout.splitlines()[0]
        if version!='Blender 4.5.3 LTS':raise ValueError('Blender 4.5.3 LTS required')
        self.version=version
        files=[self.public/'render.py',*sorted(self.public.glob('environment_*.py')),*sorted(self.public.glob('native_layout.py')),self.public/'terrain.npz',*sorted((self.public/'assets').rglob('*'))]
        digest=hashlib.sha256()
        for path in files:
            if path.is_file():digest.update(str(path.relative_to(self.public)).encode());digest.update(path.read_bytes())
        digest.update(device.encode());self.config_hash=digest.hexdigest()
        cmd=[str(blender),'-b','--python-exit-code','2','--python',str(self.public/'render.py'),'--','--trajectory',str(self.cache/'unused.npz'),'--terrain',str(self.public/'terrain.npz'),'--assets',str(self.public/'assets'),'--output',str(self.cache),'--device',device,'--serve']
        self.log=(self.cache/'renderer.log').open('w')
        child_env={k:v for k,v in os.environ.items() if k in ('PATH','LD_LIBRARY_PATH','CUDA_VISIBLE_DEVICES','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','__EGL_VENDOR_LIBRARY_FILENAMES')}
        child_env['PYTHONDONTWRITEBYTECODE']='1'
        child_env['HOME']=str(self.cache)
        child_env['CUDA_CACHE_PATH']=os.environ.get('CUDA_CACHE_PATH',str(Path.home()/'.nv/ComputeCache'))
        self.process=subprocess.Popen(cmd,env=child_env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
        def drain():
            for line in self.process.stdout:
                self.log.write(line);self.log.flush()
                if line.startswith('D104_RENDER_'):self.messages.put(line.strip())
            self.messages.put('EXIT')
        self.thread=threading.Thread(target=drain,daemon=True);self.thread.start()
        try:self._wait('D104_RENDER_READY')
        except BaseException:self.close();raise

    def _wait(self,prefix):
        while True:
            remaining=self.remaining()
            if remaining<=0:self.close();raise TimeoutError('session deadline expired during render')
            try:message=self.messages.get(timeout=min(0.2,remaining))
            except queue.Empty:continue
            if message.startswith(prefix):return message
            if message=='EXIT' or message.startswith('D104_RENDER_ERROR'):raise RuntimeError(message+'; inspect renderer.log')

    def render(self, trajectory, *, frames):
        if self.remaining()<=0:raise TimeoutError('session deadline expired')
        if not isinstance(frames,list) or not frames or any(type(x) is not int or x<0 for x in frames):raise ValueError('nonempty nonnegative integer frames required')
        trajectory=Path(trajectory).resolve()
        key=hashlib.sha256(self.config_hash.encode()+trajectory.read_bytes()+json.dumps(frames).encode()).hexdigest()
        output=self.cache/key;receipt=output/'complete.json'
        if not receipt.exists():
            if self.process is None or self.process.poll() is not None:raise RuntimeError('renderer closed')
            self.process.stdin.write(json.dumps(dict(trajectory=str(trajectory),output=str(output),frames=','.join(map(str,frames))))+'\n');self.process.stdin.flush()
            self._wait('D104_RENDER_DONE')
            receipt.write_text(json.dumps(dict(config_hash=self.config_hash,frames=frames,blender=self.version)))
        paths=[output/f'{v}_{i:05d}.png' for i in frames for v in ['front','left_mirror','right_mirror']]
        if not all(p.exists() for p in paths):raise RuntimeError('incomplete cache')
        return paths

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                os.killpg(self.process.pid,signal.SIGKILL)
            self.process.wait();self.thread.join(timeout=2);self.process=None
        if hasattr(self,'log') and not self.log.closed:self.log.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
