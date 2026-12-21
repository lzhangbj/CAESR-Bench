"""Persistent Blender 4.5.3 RGB transport, isolated from flight dynamics."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import uuid
from collections import deque
from pathlib import Path
import numpy as np
from PIL import Image
from caesrbench.tasks.d1_common.oracle_scene import blender_executable

class Renderer:
    def __init__(self, *, blender=None, env=None, visual_version='terrain-v4', response_timeout=120, lossless_format='BMP'):
        if visual_version != 'terrain-v4':raise ValueError('Use the current terrain visual contract')
        if lossless_format not in ('BMP','PNG'):raise ValueError('Expected lossless BMP or PNG transport')
        self.frame_suffix=lossless_format.lower()
        env=dict(os.environ if env is None else env,D83_RGB_FORMAT=lossless_format)
        binary=blender_executable(blender) if blender else blender_executable()
        self.binary=str(binary);self.env=env;self.worker='blender_worker.py'
        self.response_timeout=response_timeout;self.closed=False;self.failed=False
        self.process=None;self.reader=None;self.tail=deque(maxlen=24)
        self.directory=tempfile.TemporaryDirectory(prefix='d83-rgb-')
        self.log=open(Path(self.directory.name)/'blender.log','w')
        try:self._launch()
        except BaseException:
            self.close()
            raise
    def _launch(self):
        # A failed request must never consume an old worker's late DONE message.
        self.messages=queue.Queue()
        self.tail.clear();self.failed=False
        self.process=subprocess.Popen([self.binary,'-b','-t','8','--python',str(Path(__file__).with_name(self.worker)),'--',self.directory.name],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,env=self.env)
        process=self.process;messages=self.messages
        def drain():
            for line in process.stdout:
                self.tail.append(line.rstrip());self.log.write(line);self.log.flush()
                if line.startswith('D83_'):messages.put(line.strip())
            messages.put('D83_ERROR worker exited')
        self.reader=threading.Thread(target=drain,daemon=True)
        self.reader.start()
        self.wait('D83_READY')
    def _abort_worker(self):
        self.failed=True
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
            if self.reader is not None:self.reader.join(timeout=10)
            for stream in (self.process.stdin,self.process.stdout):
                if stream is not None:stream.close()
    def wait(self, expected):
        try:message=self.messages.get(timeout=self.response_timeout)
        except queue.Empty:
            self._abort_worker()
            detail=' | '.join(self.tail)[-1800:]
            raise RuntimeError(f'D8.3 Blender worker timeout waiting for {expected} after {self.response_timeout}s; worker stopped; {detail}') from None
        if message!=expected:
            self._abort_worker()
            raise RuntimeError(message)
    def render(self, state, names):
        if self.closed:raise RuntimeError('D8.3 renderer is closed')
        try:
            if self.failed:self._launch()
            request_id=uuid.uuid4().hex
            self.process.stdin.write(json.dumps({'state':state,'cameras':names,'request_id':request_id})+'\n');self.process.stdin.flush()
            self.wait('D83_DONE '+request_id)
            self.last_startup_receipt={'request_id':request_id,'pid':self.process.pid}
            frames={}
            for name in names:
                with Image.open(Path(self.directory.name)/(name+'.'+getattr(self,'frame_suffix','png'))) as image:
                    frames[name]=np.array(image.convert('RGB'))
            return frames
        except (OSError,RuntimeError):
            self._abort_worker()
            raise
    def close(self):
        if self.closed:return
        self.closed=True
        self._abort_worker()
        self.log.close();self.directory.cleanup()
