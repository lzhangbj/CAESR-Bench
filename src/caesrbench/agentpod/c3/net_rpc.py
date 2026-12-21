"""Public C3 SDK transport over the network (shipped to the agent as ``c3_rpc.py``).

Same interface as the file-mailbox client it replaces
(``c3_common/tools.py``): ``Client(rpc_dir, timeout, max_request_bytes)``,
``call(op, request_id=None, **fields)``, ``observe()``, ``step()``,
``finish()``, ``episode_id`` and ``tick``. Instead of writing ``/work/c3_rpc``
it talks directly to the simulator Pod's front end. The endpoint (host, port,
per-run public token) is read from ``$CAESRBENCH_C3_ENDPOINT`` or
``/opt/caesrbench/sim/endpoint.json``; ``rpc_dir`` is accepted and ignored.

Every reply carries ``time_left_s`` (seconds of development time left, or None
before the clock starts); the latest value is also ``Client.time_left_s``.
A lost connection is retried with the same request id (the simulator treats
repeated ids idempotently); after that, call ``observe()`` before acting again.
"""
import json
import os
import socket
import struct
import time
import uuid

try:
    from c3_transport import encode, decode, MAX_FRAME
except ImportError:  # maintainer tree
    from caesrbench.tasks.c3_common.transport import encode, decode, MAX_FRAME

PROTOCOL = 'c3-net-v1'
ENDPOINT_FILE = '/opt/caesrbench/sim/endpoint.json'


def load_endpoint(path=None):
    path = path or os.environ.get('CAESRBENCH_C3_ENDPOINT') or ENDPOINT_FILE
    with open(path) as fh:
        value = json.load(fh)
    if not isinstance(value, dict) or not {'host', 'port', 'token'} <= set(value):
        raise ValueError('Endpoint file needs host, port and token')
    return value


class SimulatorConnectionError(ConnectionError):
    pass


def _read_exact(sock, count):
    buf = bytearray()
    while len(buf) < count:
        block = sock.recv(count - len(buf))
        if not block:
            raise EOFError('simulator closed the connection')
        buf.extend(block)
    return bytes(buf)


def _receive(sock):
    (length,) = struct.unpack('!I', _read_exact(sock, 4))
    if not 0 < length <= MAX_FRAME:
        raise ValueError('response frame bound')
    return decode(_read_exact(sock, length))


def _send(sock, value):
    payload = encode(value)
    sock.sendall(struct.pack('!I', len(payload)) + payload)


class Client:
    def __init__(self, rpc_dir=None, timeout=120, max_request_bytes=65536, endpoint=None,
                 retries=3):
        self.endpoint = endpoint if isinstance(endpoint, dict) else load_endpoint(endpoint)
        self.timeout = timeout
        self.max_request_bytes = min(1024 * 1024, max(65536, int(max_request_bytes)))
        self.retries = max(1, int(retries))
        self.episode_id = None
        self.tick = None
        self.time_left_s = None
        self._sock = None

    # ---- connection
    def _connect(self):
        sock = socket.create_connection((self.endpoint['host'], int(self.endpoint['port'])), timeout=30)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            _send(sock, {'hello': PROTOCOL, 'token': self.endpoint['token']})
            reply = _receive(sock)['response']
            if not reply.get('ok'):
                error = reply.get('error') or {}
                raise PermissionError('%s: %s' % (error.get('code'), error.get('message')))
            sock.settimeout(self.timeout)
        except BaseException:
            sock.close()
            raise
        self.time_left_s = reply.get('time_left_s')
        self._sock = sock

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    # ---- requests
    def call(self, op, *, request_id=None, **arguments):
        request = {'op': op, 'request_id': request_id or uuid.uuid4().hex, **arguments}
        if op in ('step', 'execute'):
            request.setdefault('episode_id', self.episode_id)
            request.setdefault('expected_tick', self.tick)
        return self._exchange(request)

    def _exchange(self, request):
        if len(json.dumps(request, allow_nan=False).encode()) > self.max_request_bytes:
            raise ValueError('request bound')
        last = None
        for attempt in range(self.retries):
            try:
                if self._sock is None:
                    self._connect()
                _send(self._sock, request)
                while True:
                    value = _receive(self._sock)
                    if value.get('request_id') == request['request_id']:
                        break
                result = value['response']
                break
            except PermissionError:
                self.close()
                raise
            except (OSError, EOFError, ValueError) as exc:
                last = exc
                self.close()
                time.sleep(min(2.0, 0.2 * (attempt + 1)))
        else:
            raise SimulatorConnectionError('simulator unreachable (%s); call observe() to recover before '
                                           'further actions' % type(last).__name__)
        self.time_left_s = result.get('time_left_s')
        obs = result.get('observation')
        if obs is None and result.get('observations'):
            obs = result['observations'][-1]
        if obs:
            self.episode_id, self.tick = obs['episode_id'], obs['tick']
        return {**dict(observation=None, observations=[], terminal=None, error=None), **result}

    def observe(self):
        return self.call('observe')

    def step(self, action):
        return self.call('step', action=action)

    def finish(self):
        return self.call('finish')
