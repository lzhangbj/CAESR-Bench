"""Non-executable D6.5 material wire format and deferred trial-state boundary.

The solver keeps the original adapter, assembly, commit and rollback methods.
Only material calls cross this boundary. In particular an invalid proposed
state on a rejected trial is not an error until the original accepted commit.
No deadline, process launcher, numerical solver or resource policy lives here.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import struct

SCHEMA = 'harbor-d65-material-rpc-v2'
MAX_FRAME = 128 * 1024**2  # transport overhead ceiling, not a material-state cap
STATE_BYTES = 8 * 1024**2


class ProtocolError(ValueError):
    pass


def pack(value):
    """Preserve array bytes, dtype, shape, float bits and shared mutable values.

    The original state validator remains authoritative. This encoding never
    imports a class, calls a reducer, or evaluates a supplied type name.
    """
    import numpy as np
    nodes = []
    memo = {}

    def visit(item):
        if item is None or type(item) in (str, bool, int):
            return ['scalar', item]
        if type(item) is bytes:
            return ['bytes', base64.b64encode(item).decode('ascii')]
        if type(item) is float:
            return ['float', struct.pack('>d', item).hex()]
        if type(item) is np.float64:
            # Original encode_state accepts this NumPy scalar as a float.
            # Preserve its actual scalar type and bits without reducers.
            return ['numpy_float64', item.tobytes().hex()]
        key = id(item)
        if key in memo:
            return ['ref', memo[key]]
        index = len(nodes)
        memo[key] = index
        nodes.append(None)
        if isinstance(item, np.ndarray):
            if item.dtype.kind not in 'fiu':
                raise ProtocolError('Only real numeric arrays cross the material boundary')
            row = ['array', item.dtype.str, list(item.shape),
                   base64.b64encode(item.tobytes(order='C')).decode('ascii')]
        elif type(item) in (list, tuple):
            row = ['tuple' if type(item) is tuple else 'list', [visit(v) for v in item]]
        elif type(item) is dict:
            if not all(type(k) is str for k in item):
                raise ProtocolError('Material state keys must be strings')
            row = ['dict', [[k, visit(v)] for k, v in item.items()]]
        else:
            raise ProtocolError('Unsupported material wire value')
        nodes[index] = row
        return ['ref', index]

    root = visit(value)
    raw = json.dumps({'schema': SCHEMA, 'root': root, 'nodes': nodes},
                     ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > MAX_FRAME:
        raise ProtocolError('Material transport frame exceeds its bounded envelope')
    return raw


def unpack(raw):
    import numpy as np
    if type(raw) is not bytes or len(raw) > MAX_FRAME:
        raise ProtocolError('Invalid material transport frame')
    def unique(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ProtocolError('Duplicate wire key')
            result[key] = value
        return result
    data = json.loads(raw, object_pairs_hook=unique)
    if (type(data) is not dict or set(data) != {'schema', 'root', 'nodes'}
            or data['schema'] != SCHEMA or type(data['nodes']) is not list):
        raise ProtocolError('Invalid material wire schema')
    nodes = data['nodes']
    memo = {}
    active = set()

    def visit(tag):
        if type(tag) is not list or len(tag) != 2:
            raise ProtocolError('Invalid wire value')
        kind, value = tag
        if kind == 'scalar':
            if value is not None and type(value) not in (str, bool, int):
                raise ProtocolError('Invalid scalar')
            return value
        if kind == 'float':
            if type(value) is not str or len(value) != 16:
                raise ProtocolError('Invalid float bits')
            return struct.unpack('>d', bytes.fromhex(value))[0]
        if kind == 'numpy_float64':
            if type(value) is not str or len(value) != 16:
                raise ProtocolError('Invalid NumPy float64 bits')
            return np.frombuffer(bytes.fromhex(value), dtype=np.float64)[0]
        if kind == 'bytes':
            if type(value) is not str:
                raise ProtocolError('Invalid byte payload')
            return base64.b64decode(value, validate=True)
        if kind != 'ref' or type(value) is not int or not 0 <= value < len(nodes):
            raise ProtocolError('Invalid wire reference')
        if value in active:
            raise ProtocolError('Cyclic material state is not JSON state')
        if value in memo:
            return memo[value]
        active.add(value)
        row = nodes[value]
        if type(row) is not list or not row:
            raise ProtocolError('Invalid wire node')
        if row[0] == 'array' and len(row) == 4:
            dtype = np.dtype(row[1])
            shape = row[2]
            if (dtype.kind not in 'fiu' or type(shape) is not list or len(shape) > 32
                    or any(type(n) is not int or n < 0 for n in shape)
                    or math.prod(shape) * dtype.itemsize > MAX_FRAME):
                raise ProtocolError('Invalid array dtype/shape')
            payload = base64.b64decode(row[3], validate=True)
            if len(payload) != math.prod(shape) * dtype.itemsize:
                raise ProtocolError('Array bytes do not match shape')
            result = np.frombuffer(payload, dtype=dtype).copy().reshape(shape)
        elif row[0] in ('list', 'tuple') and len(row) == 2 and type(row[1]) is list:
            result = [visit(v) for v in row[1]]
            if row[0] == 'tuple':
                result = tuple(result)
        elif row[0] == 'dict' and len(row) == 2 and type(row[1]) is list:
            result = {}
            for pair in row[1]:
                if (type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str
                        or pair[0] in result):
                    raise ProtocolError('Invalid material dictionary')
                result[pair[0]] = visit(pair[1])
        else:
            raise ProtocolError('Unknown wire node')
        active.remove(value)
        memo[value] = result
        return result

    result = visit(data['root'])
    if len(memo) != len(nodes):
        raise ProtocolError('Unreachable material wire nodes')
    return result


class MaterialService:
    """Material-owned objects; only inert capabilities cross into the solver.

    Original validation, deepcopy and checkpoint codecs run here. Retained
    candidate aliases and executable subclass methods never leave this guest.
    Rejected objects live only as long as their solver capability is live.
    """
    def __init__(self, adapter, material):
        self.adapter, self.material = adapter, material
        self.sequence = 0
        self.initialized = False
        self.objects = {}

    def _put(self, value, kind='state'):
        import secrets
        token = secrets.token_hex(16)
        self.objects[token] = (kind, value)
        return token

    def _get(self, token, kind='state'):
        if type(token) is not str or token not in self.objects or self.objects[token][0] != kind:
            raise ProtocolError('Foreign, released or wrong-kind material capability')
        return self.objects[token][1]

    def release(self, tokens):
        if type(tokens) is not list or any(type(t) is not str for t in tokens) or len(set(tokens)) != len(tokens):
            raise ProtocolError('Invalid material release list')
        for token in tokens:
            if token not in self.objects:
                raise ProtocolError('Replayed material capability release')
        for token in tokens:
            del self.objects[token]
        return True

    def initial_state(self, context):
        if self.initialized:
            raise ProtocolError('One material initial_state per episode')
        self.initialized = True
        return self._put(self.material.initial_state(unpack(context)))

    def check_state(self, token):
        self.adapter.Environment._check_state(self._get(token))
        return True

    def deepcopy_state(self, token):
        # Validation is deliberately NOT repeated here: original commit checks
        # before deepcopy, and a candidate's deepcopy may return another type.
        return self._put(copy.deepcopy(self._get(token)))

    def evaluate(self, frame):
        import numpy as np
        if not self.initialized or type(frame) is not dict or set(frame) != {'F', 'state'}:
            raise ProtocolError('Exact initialized material trial required')
        self.sequence += 1
        F = unpack(frame['F'])
        self._get(frame['state'])
        _, state = self.objects.pop(frame['state'])
        try:
            # Original energy already copied F and deepcopied its state. The
            # latter operation was executed by the handle's __deepcopy__ RPC.
            U, P, proposed = self.material.evaluate(F, state)
        except self.adapter.DomainError:
            return dict(schema=SCHEMA, sequence=self.sequence, domain_error=True)
        finally:
            # Original call temporaries die before U/P conversion. A custom
            # state destructor may affect a returned array, so keep that order.
            del state
        response = pack((np.asarray(U, dtype=float), np.asarray(P, dtype=float)))
        return dict(schema=SCHEMA, sequence=self.sequence, domain_error=False,
                    response=response, trial=self._put(proposed))

    def checkpoint_state(self, token):
        encoded = self.adapter.encode_state(self._get(token))
        return self._put(encoded, 'checkpoint')

    def serialize_checkpoint(self, token):
        # Serialization occurs only where the original runner serializes its
        # checkpoint, never on in-memory checkpoint/rollback operations.
        raw = json.dumps(self._get(token, 'checkpoint')).encode()
        if len(raw) > MAX_FRAME:
            raise ProtocolError('Checkpoint JSON exceeds transport envelope')
        return raw

    def restore_checkpoint(self, token):
        return self._put(self.adapter.decode_state(self._get(token, 'checkpoint')))

    def decode_state(self, raw):
        if type(raw) is not bytes or len(raw) > MAX_FRAME:
            raise ProtocolError('Invalid external checkpoint JSON')
        return self._put(self.adapter.decode_state(json.loads(raw)))


class StateHandle:
    __slots__ = ('owner', 'token', '__weakref__')

    def __init__(self, owner, token):
        self.owner, self.token = owner, token

    def __deepcopy__(self, memo):
        result = self.owner.deepcopy_state(self)
        memo[id(self)] = result
        return result

    def __del__(self):
        # Never start an RPC from a destructor (including during another RPC).
        # The next explicit operation drains these exact one-use releases.
        if self.token is not None:
            self.owner._retired.append(self.token)


class CheckpointState:
    __slots__ = ('owner', 'token')

    def __init__(self, owner, token):
        self.owner, self.token = owner, token

    def __del__(self):
        self.owner._retired.append(self.token)


class MaterialProxy:
    def __init__(self, adapter, transport):
        import weakref
        self.adapter, self.transport = adapter, transport
        self.sequence = 0
        self._retired = []
        self._handles = weakref.WeakValueDictionary()

    def _call(self, operation, value):
        retired, self._retired = self._retired, []
        if retired:
            if self.transport.release(retired) is not True:
                raise ProtocolError('Material capability cleanup unconfirmed')
        return getattr(self.transport, operation)(value)

    def _handle(self, token):
        if (type(token) is not str or len(token) != 32
                or any(c not in '0123456789abcdef' for c in token) or token in self._handles):
            raise ProtocolError('Invalid or replayed material capability')
        handle = StateHandle(self, token)
        self._handles[token] = handle
        return handle

    def _require(self, handle):
        if (type(handle) is not StateHandle or handle.owner is not self
                or self._handles.get(handle.token) is not handle):
            raise ProtocolError('Foreign or stale material state capability')
        return handle.token

    def initial_state(self, context):
        return self._handle(self._call('initial_state', pack(context)))

    def check_state(self, handle):
        if self._call('check_state', self._require(handle)) is not True:
            raise ProtocolError('Original state validation unconfirmed')

    def deepcopy_state(self, handle):
        return self._handle(self._call('deepcopy_state', self._require(handle)))

    def evaluate(self, F, state):
        token = self._require(state)
        try:
            row = self._call('evaluate', dict(F=pack(F), state=token))
        finally:
            # The fixed original energy method passes its temporary deepcopy.
            # Ownership ends at the original material call return, not GC.
            self._handles.pop(token, None)
            state.token = None
        if (type(row) is not dict or row.get('schema') != SCHEMA
                or type(row.get('sequence')) is not int or row['sequence'] != self.sequence + 1
                or type(row.get('domain_error')) is not bool
                or set(row) != ({'schema', 'sequence', 'domain_error'} if row.get('domain_error')
                                else {'schema', 'sequence', 'domain_error', 'response', 'trial'})):
            raise ProtocolError('Invalid or replayed material trial response')
        self.sequence = row['sequence']
        if row['domain_error']:
            raise self.adapter.DomainError('Material rejected trial geometry')
        U, P = unpack(row['response'])
        return U, P, self._handle(row['trial'])

    def checkpoint(self, handle):
        token = self._call('checkpoint_state', self._require(handle))
        if (type(token) is not str or len(token) != 32
                or any(c not in '0123456789abcdef' for c in token)):
            raise ProtocolError('Invalid material checkpoint capability')
        return CheckpointState(self, token)

    def restore(self, state):
        if type(state) is CheckpointState:
            if state.owner is not self:
                raise ProtocolError('Foreign checkpoint capability')
            return self._handle(self._call('restore_checkpoint', state.token))
        raw = json.dumps(state).encode()
        return self._handle(self._call('decode_state', raw))

    def serialize_checkpoint(self, state):
        if type(state) is not CheckpointState or state.owner is not self:
            raise ProtocolError('Foreign checkpoint capability')
        raw = self._call('serialize_checkpoint', state.token)
        if type(raw) is not bytes or len(raw) > MAX_FRAME:
            raise ProtocolError('Invalid checkpoint JSON response')
        return json.loads(raw)

    def flush(self):
        # The harmless validation operation also flushes queued releases without
        # allocating another handle; caller keeps the current handle alive.
        retired, self._retired = self._retired, []
        if retired and self.transport.release(retired) is not True:
            raise ProtocolError('Material capability cleanup unconfirmed')


def isolated_environment(adapter):
    """Run original methods, adapting only their state-codec global bindings.

    No numerical method or original source byte is changed. Original commit's
    check then deepcopy, and restore's temporary validation order are retained.
    """
    import types
    def codec_method(method, name, codec):
        globals_ = dict(method.__globals__)
        globals_[name] = codec
        return types.FunctionType(method.__code__, globals_, method.__name__, method.__defaults__, method.__closure__)

    class IsolatedEnvironment(adapter.Environment):
        def _check_state(self, state):
            if type(self.material) is not MaterialProxy:
                raise ProtocolError('Exact isolated material proxy required')
            return self.material.check_state(state)

        def checkpoint(self):
            return codec_method(adapter.Environment.checkpoint, 'encode_state', self.material.checkpoint)(self)

        def restore(self, data):
            return codec_method(adapter.Environment.restore, 'decode_state', self.material.restore)(self, data)

    return IsolatedEnvironment


def json_boundary(original):
    """Only the trusted runner's final checkpoint serialization sees this view."""
    class JsonBoundary:
        def __getattr__(self, name):
            return getattr(original, name)

        def dumps(self, value, *args, **kwargs):
            fallback = kwargs.get('default')
            def encode(item):
                if type(item) is CheckpointState:
                    return item.owner.serialize_checkpoint(item)
                if fallback is not None:
                    return fallback(item)
                raise TypeError('Object is not JSON serializable: '+type(item).__name__)
            return original.dumps(value, *args, **dict(kwargs, default=encode))
    return JsonBoundary()
