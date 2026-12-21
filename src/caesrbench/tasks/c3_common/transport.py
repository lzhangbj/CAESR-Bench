"""Bounded lossless framing for the trusted C3 persistent TLS channel.

Only numerical arrays and JSON values cross this interface; pickle is forbidden.
The guest-facing file client uses the same framing without receiving credentials.
"""
import json
import math
import struct

MAX_FRAME = 24 * 1024 * 1024
MAX_HEADER = 2 * 1024 * 1024  # bounded metadata for larger declared action batches
DTYPES = {'|u1': 1, '<f4': 4, '<f8': 8}


def encode(value):
    blocks = []
    size = 0
    def visit(item, depth=0):
        nonlocal size
        if depth > 24:
            raise ValueError('metadata nesting bound')
        if type(item) is dict:
            if '__array__' in item or any(type(k) is not str for k in item):
                raise ValueError('reserved/non-string metadata key')
            return {k: visit(v, depth + 1) for k, v in item.items()}
        if type(item) in (list, tuple):
            return [visit(v, depth + 1) for v in item]
        if hasattr(item, 'dtype') and hasattr(item, 'shape'):
            import numpy as np
            if item.dtype.str not in DTYPES or not 1 <= item.ndim <= 4:
                raise ValueError('unsupported array dtype/shape')
            raw = np.ascontiguousarray(item).tobytes()
            out = {'__array__': len(blocks), 'dtype': item.dtype.str,
                   'shape': list(item.shape), 'bytes': len(raw)}
            size += len(raw)
            if size > MAX_FRAME:
                raise ValueError('array byte bound')
            blocks.append(raw)
            return out
        if item is None or type(item) in (bool, str, int):
            return item
        if type(item) is float and math.isfinite(item):
            return item
        raise ValueError('unsupported metadata value')
    metadata = json.dumps(visit(value), separators=(',', ':'), allow_nan=False).encode()
    if len(metadata) > MAX_HEADER or size + len(metadata) + 4 > MAX_FRAME:
        raise ValueError('frame bound')
    return struct.pack('!I', len(metadata)) + metadata + b''.join(blocks)


def decode(payload):
    if not 4 <= len(payload) <= MAX_FRAME:
        raise ValueError('frame bound')
    n = struct.unpack('!I', payload[:4])[0]
    if not 0 < n <= MAX_HEADER or 4 + n > len(payload):
        raise ValueError('metadata bound')
    def unique(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError('duplicate metadata key')
            out[k] = v
        return out
    meta = json.loads(payload[4:4+n], object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')))
    offset, index = 4 + n, 0
    def visit(item, depth=0):
        nonlocal offset, index
        if depth > 24:
            raise ValueError('metadata nesting bound')
        if type(item) is dict:
            if '__array__' not in item:
                return {k: visit(v, depth + 1) for k, v in item.items()}
            if set(item) != {'__array__', 'dtype', 'shape', 'bytes'} or type(item['__array__']) is not int or item['__array__'] != index:
                raise ValueError('array descriptor order')
            shape, dtype = item['shape'], item['dtype']
            if dtype not in DTYPES or type(shape) is not list or not 1 <= len(shape) <= 4 or any(type(v) is not int or not 0 < v <= 4096 for v in shape):
                raise ValueError('array descriptor bounds')
            count = math.prod(shape) * DTYPES[dtype]
            if type(item['bytes']) is not int or item['bytes'] != count or offset + count > len(payload):
                raise ValueError('array payload size')
            import numpy as np
            array = np.frombuffer(payload, dtype=dtype, count=math.prod(shape), offset=offset).reshape(shape).copy()
            offset += count
            index += 1
            return array
        if type(item) is list:
            return [visit(v, depth + 1) for v in item]
        return item
    result = visit(meta)
    if offset != len(payload):
        raise ValueError('trailing bytes')
    return result


def receive(stream):
    def read(count):
        result = bytearray()
        while len(result) < count:
            block = stream.recv(count - len(result))
            if not block:
                raise EOFError('channel ended')
            result.extend(block)
        return bytes(result)
    length = struct.unpack('!I', read(4))[0]
    if not 0 < length <= MAX_FRAME:
        raise ValueError('channel frame bound')
    return decode(read(length))


def send(stream, value):
    payload = encode(value)
    stream.sendall(struct.pack('!I', len(payload)) + payload)
