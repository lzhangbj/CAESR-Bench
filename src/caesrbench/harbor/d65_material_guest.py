"""Two separate D65 guest entrypoints; no candidate import in the solver guest."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import struct
import sys

if __package__:
    from .d65_material_protocol import (MAX_FRAME, MaterialProxy, MaterialService,
        ProtocolError, isolated_environment, json_boundary, pack, unpack)
else:
    from d65_material_protocol import (MAX_FRAME, MaterialProxy, MaterialService,
        ProtocolError, isolated_environment, json_boundary, pack, unpack)

ADAPTER = 'e49f4b4383d6da55fc1c507dfc575db90d44f8f07e646e9a159cdd1f7f811af8'
RUNNER = 'b8a6e35bd9c815dee5d342d8939ad040b27120284bcc5f2d92c6d39994eac6e7'


def read_frame(stream):
    def exact(size):
        pieces = []
        while size:
            chunk = stream.read(min(size, 1024**2))
            if not chunk:
                raise ProtocolError('Material channel closed before a complete frame')
            pieces.append(chunk)
            size -= len(chunk)
        return b''.join(pieces)
    size = struct.unpack('>Q', exact(8))[0]
    if not 0 < size <= MAX_FRAME:
        raise ProtocolError('Material channel frame outside bounded envelope')
    return unpack(exact(size))


def write_frame(stream, value):
    raw = pack(value)
    stream.write(struct.pack('>Q', len(raw)))
    stream.write(raw)
    stream.flush()


class PipeTransport:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.sequence = 0

    def _call(self, operation, argument):
        self.sequence += 1
        write_frame(self.writer, dict(sequence=self.sequence, operation=operation, argument=argument))
        reply = read_frame(self.reader)
        if type(reply) is not dict or reply.get('sequence') != self.sequence:
            raise ProtocolError('Replayed or foreign material response')
        if set(reply) == {'sequence', 'result'}:
            return reply['result']
        if set(reply) != {'sequence', 'error'} or type(reply['error']) is not dict:
            raise ProtocolError('Malformed material response')
        error = reply['error']
        if set(error) != {'category', 'type', 'message'}:
            raise ProtocolError('Malformed material error')
        classes = dict(value=ValueError, runtime=RuntimeError, type=TypeError,
                       key=KeyError, index=IndexError, overflow=OverflowError, other=Exception)
        if error['category'] not in classes or type(error['message']) is not str:
            raise ProtocolError('Unknown material exception category')
        # RuntimeError classification is significant: the unchanged original
        # adaptive solver catches it to subdivide the original control step.
        raise classes[error['category']](error['type']+': '+error['message'])

    def initial_state(self, context):
        return self._call('initial_state', context)

    def evaluate(self, frame):
        return self._call('evaluate', frame)

    def check_state(self, value):
        return self._call('check_state', value)

    def deepcopy_state(self, value):
        return self._call('deepcopy_state', value)

    def checkpoint_state(self, value):
        return self._call('checkpoint_state', value)

    def serialize_checkpoint(self, value):
        return self._call('serialize_checkpoint', value)

    def restore_checkpoint(self, value):
        return self._call('restore_checkpoint', value)

    def decode_state(self, value):
        return self._call('decode_state', value)

    def release(self, value):
        return self._call('release', value)



def serve(service, reader, writer):
    sequence = 0
    while True:
        request = read_frame(reader)
        if (type(request) is not dict or set(request) != {'sequence', 'operation', 'argument'}
                or type(request['sequence']) is not int or request['sequence'] != sequence+1
                or request['operation'] not in ('initial_state', 'evaluate', 'check_state', 'deepcopy_state', 'checkpoint_state', 'serialize_checkpoint', 'restore_checkpoint', 'decode_state', 'release')):
            raise ProtocolError('Material request order or operation changed')
        sequence += 1
        try:
            result = getattr(service, request['operation'])(request['argument'])
            reply = dict(sequence=sequence, result=result)
        except Exception as exc:
            category = 'other'
            for cls, label in ((RuntimeError,'runtime'),(ValueError,'value'),(TypeError,'type'),
                               (KeyError,'key'),(IndexError,'index'),(OverflowError,'overflow')):
                if isinstance(exc, cls):
                    category = label
                    break
            reply = dict(sequence=sequence, error=dict(category=category,
                type=type(exc).__name__, message=str(exc)[:65536]))
        write_frame(writer, reply)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('role', choices=('solver','material'))
    parser.add_argument('--inputs')
    parser.add_argument('--out')
    parser.add_argument('--material', default='/work/submission/material.py')
    args = parser.parse_args()
    # stdout is a private bounded protocol pipe. Original task/candidate prints
    # remain visible in the role's bounded diagnostic stderr.
    channel = os.fdopen(os.dup(sys.stdout.fileno()), 'wb', buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    from caesrbench.tasks.d6_5_permanent import adapter
    if hashlib.sha256(Path(adapter.__file__).read_bytes()).hexdigest() != ADAPTER:
        raise ProtocolError('Original D65 adapter source changed')
    if args.role == 'material':
        if args.inputs or args.out:
            raise ProtocolError('Material guest must not receive trusted case/output paths')
        material = adapter.load_material(args.material)
        serve(MaterialService(adapter,material), sys.stdin.buffer, channel)
    else:
        if not args.inputs or not args.out:
            raise ProtocolError('Solver guest requires exact public inputs and output')
        from caesrbench.tasks.d6_5_permanent import runner
        if hashlib.sha256(Path(runner.__file__).read_bytes()).hexdigest() != RUNNER:
            raise ProtocolError('Original D65 runner source changed')
        if Path('/work/submission').exists():
            raise ProtocolError('Candidate files exposed in trusted solver guest')
        proxy = MaterialProxy(adapter,PipeTransport(sys.stdin.buffer,channel))
        runner.Environment = isolated_environment(adapter)
        runner.json = json_boundary(runner.json)
        runner.load_material = lambda ignored_path: proxy
        runner.run(args.inputs, '/unmounted/material.py', args.out)


if __name__ == '__main__':
    main()
