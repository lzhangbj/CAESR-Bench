"""Streaming transport for an already frozen, independently hashed artifact.

The inventory travels separately over the trusted controller protocol. The gzip
member contains only file bytes in sorted inventory order: no archive paths,
permissions, links, or executable extraction hooks. This is not a user ZIP/tar
importer. Both endpoints must validate the inventory before calling this module.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import zlib

from caesrbench.runtime import artifact_transport as transfer

CODEC = 'caesrbench-ordered-gzip-v1'
# Deflate's worst-case overhead is small; leave explicit transport-only headroom.
# This does not increase the allowed expanded submission/capture bytes.
MAX_WIRE_BYTES = transfer.MAX_BYTES + transfer.MAX_BYTES // 1000 + 1024**2
CHUNK_BYTES = 1024 * 1024


def describe_file(path):
    digest=hashlib.sha256()
    size=0
    with Path(path).open('rb') as stream:
        while block:=stream.read(CHUNK_BYTES):
            size+=len(block)
            if size>MAX_WIRE_BYTES:raise ValueError('transport file byte limit')
            digest.update(block)
    return {'bytes':size,'sha256':digest.hexdigest()}


def write_inventory(path,manifest):
    transfer.validate_manifest(manifest)
    with Path(path).open('x') as stream:
        json.dump(manifest,stream,ensure_ascii=False)
    return describe_file(path)


def read_inventory(path,receipt):
    if receipt.get('bytes',MAX_WIRE_BYTES)>transfer.MANIFEST_BYTES or describe_file(path)!=receipt:
        raise ValueError('inventory transport hash/size mismatch')
    with Path(path).open() as stream:manifest=json.load(stream)
    return transfer.validate_manifest(manifest)


def inventory_hash(manifest):
    transfer.validate_manifest(manifest)
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    for fragment in encoder.iterencode(manifest):
        digest.update(fragment.encode())
    return digest.hexdigest()


def validate_receipt(receipt, manifest):
    expected = {'codec', 'bytes', 'sha256', 'inventory_sha256', 'expanded_bytes'}
    if (type(receipt) is not dict or set(receipt) != expected
            or receipt['codec'] != CODEC
            or type(receipt['bytes']) is not int
            or not 0 < receipt['bytes'] <= MAX_WIRE_BYTES
            or type(receipt['expanded_bytes']) is not int
            or receipt['expanded_bytes'] != sum(item['bytes'] for item in manifest.values())
            or receipt['inventory_sha256'] != inventory_hash(manifest)
            or type(receipt['sha256']) is not str or len(receipt['sha256']) != 64
            or any(c not in '0123456789abcdef' for c in receipt['sha256'])):
        raise ValueError('compressed artifact receipt mismatch')
    return receipt


def pack(root, destination, manifest):
    """Compress without materializing the package; refuse any changed file."""
    transfer.validate_manifest(manifest)
    digest = hashlib.sha256()
    total = 0
    compressor = zlib.compressobj(level=1, wbits=31)
    with Path(destination).open('xb') as output:
        def write(block):
            nonlocal total
            total += len(block)
            if total > MAX_WIRE_BYTES:
                raise ValueError('compressed artifact wire limit')
            if output.write(block) != len(block):
                raise OSError('short compressed artifact write')
            digest.update(block)

        for name in sorted(manifest):
            fd = transfer.open_file(root, name)
            try:
                before = os.fstat(fd)
                size = 0
                file_digest = hashlib.sha256()
                while block := os.read(fd, CHUNK_BYTES):
                    size += len(block)
                    if size > manifest[name]['bytes']:
                        raise ValueError('artifact changed during compression')
                    file_digest.update(block)
                    write(compressor.compress(block))
                after = os.fstat(fd)
                identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns,
                                      s.st_ctime_ns, s.st_nlink)
                if (identity(before) != identity(after) or size != manifest[name]['bytes']
                        or file_digest.hexdigest() != manifest[name]['sha256']):
                    raise ValueError('artifact changed during compression')
            finally:
                os.close(fd)
        write(compressor.flush())
    return dict(codec=CODEC, bytes=total, sha256=digest.hexdigest(),
                inventory_sha256=inventory_hash(manifest),
                expanded_bytes=sum(item['bytes'] for item in manifest.values()))


def append_wire(path, receipt, offset, data):
    """Append one bounded chunk to a trusted-created, exclusive staging file."""
    if (type(offset) is not int or offset < 0 or type(data) is not bytes
            or not 0 < len(data) <= CHUNK_BYTES
            or offset + len(data) > receipt['bytes']):
        raise ValueError('compressed artifact chunk bounds')
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != offset:
            raise ValueError('compressed artifact chunk sequence/type')
        with os.fdopen(fd, 'ab', closefd=False) as output:
            if output.write(data) != len(data):
                raise OSError('short compressed artifact chunk write')
    finally:
        os.close(fd)


def unpack(source, destination, manifest, receipt):
    """Bounded expansion with gzip integrity, exact EOF and per-file SHA checks.

    A failed destination is diagnostic-only and must never be handed to a stage.
    The controller owns source/destination; neither can have a concurrent writer.
    """
    validate_receipt(receipt, manifest)
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size != receipt['bytes']):
            raise ValueError('compressed artifact wire size/type')
        digest = hashlib.sha256()
        while block := stream.read(CHUNK_BYTES):
            digest.update(block)
        if digest.hexdigest() != receipt['sha256']:
            raise ValueError('compressed artifact wire hash mismatch')
        stream.seek(0)
        decoder = zlib.decompressobj(wbits=31)

        def blocks():
            expanded = 0
            while block := stream.read(CHUNK_BYTES):
                if decoder.eof:
                    raise ValueError('compressed artifact trailing member/data')
                while block:
                    decoded = decoder.decompress(block, CHUNK_BYTES)
                    block = decoder.unconsumed_tail
                    expanded += len(decoded)
                    if expanded > receipt['expanded_bytes']:
                        raise ValueError('compressed artifact expanded byte limit')
                    if decoder.unused_data:
                        raise ValueError('compressed artifact trailing member/data')
                    if decoded:
                        yield decoded
            if not decoder.eof:
                raise ValueError('compressed artifact truncated stream')
            if expanded != receipt['expanded_bytes']:
                raise ValueError('compressed artifact expanded size mismatch')

        transfer.create_empty_files(destination, manifest)
        iterator = iter(blocks())
        pending = b''
        for name in sorted(manifest):
            file_digest = hashlib.sha256()
            remaining = manifest[name]['bytes']
            path = Path(destination) / name
            with path.open('wb') as output:
                while remaining:
                    if not pending:
                        pending = next(iterator, b'')
                        if not pending:
                            raise ValueError('compressed artifact missing file bytes')
                    count = min(remaining, len(pending))
                    piece, pending = pending[:count], pending[count:]
                    if output.write(piece) != count:
                        raise OSError('short expanded artifact write')
                    file_digest.update(piece)
                    remaining -= count
            if file_digest.hexdigest() != manifest[name]['sha256']:
                raise ValueError('compressed artifact file hash mismatch')
        if pending or next(iterator, None) is not None:
            raise ValueError('compressed artifact extra expanded bytes')
    return receipt
