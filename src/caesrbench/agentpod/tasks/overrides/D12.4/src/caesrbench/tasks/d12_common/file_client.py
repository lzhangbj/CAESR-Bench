"""Public client for the live target, reached over the network.
Same interface: call(op, ...) sends one request and returns the decoded reply."""
import json
import os
from pathlib import Path
import time
import urllib.request
import uuid
from .client import decode

ENDPOINT = '/opt/caesrbench/sim/endpoint.json'


class FileClient:
    def __init__(self,directory='/work',timeout=1200):
        self.directory=Path(directory);self.timeout=timeout;self.episode=0;self.tick=0;self.last_request=None
        self._opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _url(self):
        with open(os.environ.get('CAESRBENCH_SIM_ENDPOINT',ENDPOINT),'rb') as f:
            return json.loads(f.read(65536))['url']

    def call(self,op,*,request_id=None,**kwargs):
        rid=request_id or uuid.uuid4().hex
        request=dict(request_id=rid,op=op,**kwargs)
        self.last_request=json.loads(json.dumps(request,allow_nan=False))
        raw=json.dumps(request,sort_keys=True,allow_nan=False).encode()
        if len(raw)>1_000_000:raise ValueError('Request too large')
        start=time.monotonic()
        while (left:=self.timeout-(time.monotonic()-start))>0:
            try:
                post=urllib.request.Request(self._url(),data=raw,headers={'Content-Type':'application/json'})
                with self._opener.open(post,timeout=left) as response:
                    reply=json.loads(response.read())
            except (OSError,ValueError,KeyError,TypeError):reply=None
            if isinstance(reply,dict):
                value=decode(reply)
                if 'observation' in value:
                    self.episode=value['episode'];self.tick=value['observation']['tick']
                return value
            time.sleep(min(.2,max(0.,self.timeout-(time.monotonic()-start))))
        raise TimeoutError('Target response deadline; retry the same request_id, never a new action id')

    def retry_last(self):
        if self.last_request is None:raise ValueError('No request to retry')
        request=dict(self.last_request);op=request.pop('op');return self.call(op,**request)

    def observe(self):return self.call('observe')
    def step(self,action):return self.call('step',action=list(action),episode=self.episode,expected_tick=self.tick)
    def execute(self,actions):return self.call('execute',actions=[list(a) for a in actions],episode=self.episode,expected_tick=self.tick)
    def reset(self):return self.call('reset')
    def get_time(self):return self.call('get_time')
    def time_left(self):return self.call('time_left')
    def end_episode(self):return self.call('end_episode')
    def finish(self):return self.call('finish')
