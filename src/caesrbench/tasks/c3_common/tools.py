"""Public network-free client. Copy this and transport.py into the public SDK."""
import json
import fcntl
import os
from pathlib import Path
import stat
import time
import uuid

try:
    from c3_transport import encode, decode, MAX_FRAME
except ImportError:
    from .transport import encode, decode, MAX_FRAME


class Client:
    def __init__(self, rpc_dir='/work/c3_rpc', timeout=120, max_request_bytes=65536):
        self.directory = Path(rpc_dir)
        self.timeout = timeout
        self.max_request_bytes = min(1024*1024, max(65536, int(max_request_bytes)))
        self.episode_id = None
        self.tick = None

    def call(self, op, *, request_id=None, **arguments):
        # Keep the inode: unlinking a flock file can create two independent locks.
        # Kernel ownership is released even on SIGKILL. Pending requests survive
        # the caller and are retried with the SAME gateway idempotency key.
        fd = os.open(self.directory/'client.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('Regular client lock required')
            try:fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('Another SDK request is active; use one client at a time') from None
            pending = self.directory/'pending.json'
            if pending.exists():
                with os.fdopen(os.open(pending, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
                    raw = stream.read(self.max_request_bytes + 1)
                if len(raw)>self.max_request_bytes:raise ValueError('Pending request bound')
                previous=json.loads(raw)
                recovered=self._exchange(previous)
                # An expired response still means the gateway processed the id;
                # observe serializes behind it and establishes authoritative state.
                if not recovered.get('ok') and recovered.get('error',{}).get('code') not in ('response_expired','stale_tick'):
                    return recovered
                observed=self._exchange({'op':'observe','request_id':uuid.uuid4().hex})
                if op=='observe' or not observed.get('ok'):return observed
                return {**observed,'ok':False,'error':{'code':'recovered_request',
                    'message':'Recovered an interrupted request. Inspect current observation before issuing a new operation.',
                    'operation':previous['op'],'request_id':previous['request_id']}}
            request = {'op': op, 'request_id': request_id or uuid.uuid4().hex, **arguments}
            if op in ('step', 'execute'):
                request.setdefault('episode_id', self.episode_id)
                request.setdefault('expected_tick', self.tick)
            return self._exchange(request)
        finally:
            os.close(fd)

    def _exchange(self, request):
        """Caller holds flock. Never clear pending state on an ambiguous failure."""
        raw = json.dumps(request, allow_nan=False).encode()
        if len(raw) > self.max_request_bytes:raise ValueError('request bound')
        temp = self.directory / ('request-' + uuid.uuid4().hex)
        with temp.open('xb') as out:out.write(raw)
        temp.replace(self.directory/'pending.json')
        with temp.open('xb') as out:out.write(raw)
        temp.replace(self.directory/'request.json')
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                response = self.directory/'response.bin'
                descriptor = os.open(response, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                time.sleep(.001)
                continue
            with os.fdopen(descriptor, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FRAME:
                    raise ValueError('response file bound')
                value = decode(stream.read(MAX_FRAME + 1))
            response.unlink(missing_ok=True)
            if value.get('request_id') != request['request_id']:continue
            result = value['response']
            obs = result.get('observation')
            if obs is None and result.get('observations'):obs=result['observations'][-1]
            if obs:self.episode_id,self.tick=obs['episode_id'],obs['tick']
            (self.directory/'pending.json').unlink(missing_ok=True)
            return {**dict(observation=None,observations=[],terminal=None,error=None),**result}
        raise TimeoutError('simulator response deadline; call observe() to recover before further actions')

    def observe(self):
        return self.call('observe')

    def step(self, action):
        return self.call('step', action=action)

    def finish(self):
        return self.call('finish')
