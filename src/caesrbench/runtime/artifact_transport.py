"""Bounded opaque artifact transfer. No deserialization or submitted execution.

Callers must stop all sandbox writers before snapshotting. Descriptor-relative
reads reject links and mutation, but cannot by themselves stop a hostile writer.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat

MAX_BYTES = 16 * 1024**3  # Internal preparation workspace envelope; task validators enforce source caps.
MAX_FILES = None
CHUNK_BYTES = 1024**2
MANIFEST_BYTES = MAX_BYTES
BATCH_ENTRIES = 128
BATCH_METADATA_BYTES = 256 * 1024


class CandidateStructureError(ValueError):
    """Known static candidate structure failure, never copy drift/capacity."""


def safe_name(name):
    if (type(name) is not str or not name or len(name.encode()) > 4096
            or '\\' in name or '\0' in name or name.startswith('/')
            or len(name.split('/')) > 64
            or any(len(p.encode()) > 255 for p in name.split('/'))
            or any(p in ('', '.', '..') for p in name.split('/'))):
        raise ValueError('artifact path bounds')
    return name


def validate_manifest(manifest):
    if type(manifest) is not dict or not manifest:
        raise ValueError('artifact requires a nonempty inventory')
    total = 0
    for name, item in manifest.items():
        safe_name(name)
        if (type(item) is not dict or set(item) != {'bytes', 'sha256'}
                or type(item['bytes']) is not int or not 0 <= item['bytes'] <= MAX_BYTES
                or type(item['sha256']) is not str or len(item['sha256']) != 64
                or any(c not in '0123456789abcdef' for c in item['sha256'])):
            raise ValueError('artifact manifest entry')
        total += item['bytes']
        parts = name.split('/')
        if any('/'.join(parts[:i]) in manifest for i in range(1,len(parts))):
            raise ValueError('artifact path collision')
    if total > MAX_BYTES:
        raise ValueError('artifact aggregate bounds or path collision')
    if sum(len(part.encode()) for part in json.JSONEncoder(ensure_ascii=False).iterencode(manifest)) > MANIFEST_BYTES:
        raise ValueError('artifact manifest byte bounds')
    return manifest


def open_file(root, name):
    """Open through descriptor-relative, no-follow directory components."""
    safe_name(name)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = name.split('/')
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        result = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        info = os.fstat(result)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(result)
            raise ValueError('artifact must contain single-link regular files')
        return result
    finally:
        os.close(fd)


def snapshot(source, destination=None, *, candidate_recovery=False):
    """Hash, optionally copy, a stopped artifact with O(chunk size) buffers."""
    source = Path(source)
    destination = Path(destination) if destination is not None else None
    if destination is not None:
        destination.mkdir(mode=0o700)  # Never merge/overwrite an existing directory.
    manifest = {}
    total = directories = metadata_bytes = 0

    def visit(fd, prefix='', depth=0):
        nonlocal total, directories, metadata_bytes
        if depth > 64:
            raise ValueError('artifact directory depth')
        # scandir streams hostile directories instead of allocating listdir output.
        with os.scandir(fd) as entries:
            for entry in entries:
                try:
                    name = safe_name(prefix + entry.name)
                except ValueError as exc:
                    if not candidate_recovery:raise
                    raise CandidateStructureError('artifact path structure') from exc
                info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    directories += len(name.encode())+1
                    if directories > MANIFEST_BYTES:
                        raise ValueError('artifact directory metadata byte budget')
                    child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        visit(child, name + '/', depth + 1)
                    finally:
                        os.close(child)
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise (CandidateStructureError if candidate_recovery else ValueError)('artifact links and special files forbidden')
                if total + info.st_size > MAX_BYTES:
                    raise ValueError('artifact aggregate bounds')
                # Account inventory growth before retaining another record.
                metadata_bytes += len(json.dumps({name:{'bytes':info.st_size,'sha256':'0'*64}},ensure_ascii=False).encode())
                if metadata_bytes > MANIFEST_BYTES:
                    raise ValueError('artifact inventory metadata byte budget')
                child = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                output = None
                try:
                    before = os.fstat(child)
                    if ((before.st_dev, before.st_ino) != (info.st_dev, info.st_ino)
                            or not stat.S_ISREG(before.st_mode) or before.st_nlink!=1):
                        raise ValueError('artifact changed during open')
                    if destination is not None:
                        target = destination / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        output = target.open('xb')
                    digest = hashlib.sha256()
                    size = 0
                    while block := os.read(child, CHUNK_BYTES):
                        size += len(block)
                        if size > before.st_size or total + size > MAX_BYTES:
                            raise ValueError('artifact grew')
                        digest.update(block)
                        if output is not None:
                            output.write(block)
                    after = os.fstat(child)
                    identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
                    if size != before.st_size or identity(before) != identity(after):
                        raise ValueError('artifact changed while copying')
                    manifest[name] = {'bytes': size, 'sha256': digest.hexdigest()}
                    total += size
                finally:
                    os.close(child)
                    if output is not None:
                        output.close()
    try:
        fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError) as exc:
        if not candidate_recovery:raise
        raise CandidateStructureError('artifact source must be a regular directory') from exc
    try:
        visit(fd)
    finally:
        os.close(fd)
    if candidate_recovery and not manifest:
        raise CandidateStructureError('artifact requires a nonempty inventory')
    return validate_manifest(manifest)


def read_chunk(root, manifest, name, offset, size=None):
    if name not in manifest or type(offset) is not int or not 0 <= offset <= manifest[name]['bytes']:
        raise ValueError('artifact chunk position')
    fd = open_file(root, name)
    try:
        if os.fstat(fd).st_size != manifest[name]['bytes']:
            raise ValueError('artifact changed size')
        length=min(CHUNK_BYTES,manifest[name]['bytes']-offset)
        if size is not None:
            if type(size) is not int or not 0<size<=length:raise ValueError('artifact chunk length')
            length=size
        return os.pread(fd,length,offset)
    finally:
        os.close(fd)


def create_empty_files(root, manifest):
    validate_manifest(manifest)
    root = Path(root)
    root.mkdir(mode=0o700)
    for name in manifest:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=False)


def append_chunk(root, manifest, name, offset, encoded):
    if name not in manifest or type(offset) is not int or offset < 0:
        raise ValueError('artifact chunk position')
    if type(encoded) is not str or len(encoded) > 4 * ((CHUNK_BYTES + 2) // 3):
        raise ValueError('artifact chunk size')
    data = base64.b64decode(encoded, validate=True)
    if not data or len(data) > CHUNK_BYTES or offset + len(data) > manifest[name]['bytes']:
        raise ValueError('artifact chunk bounds')
    # Only trusted-created staging directories reach this writer.
    path = Path(root) / safe_name(name)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != offset:
            raise ValueError('artifact chunk sequence or type')
        with os.fdopen(fd, 'ab', closefd=False) as output:
            output.write(data)
    finally:
        os.close(fd)


def batches(manifest):
    """Describe bounded batches without reading payloads or materializing a package."""
    pending=[]
    total=metadata=0
    for name,item in manifest.items():
        for offset in range(0,item['bytes'],CHUNK_BYTES):
            chunk={'name':name,'offset':offset,'bytes':min(CHUNK_BYTES,item['bytes']-offset)}
            encoded_size=len(json.dumps(chunk,ensure_ascii=False).encode())+2
            if pending and (len(pending)>=BATCH_ENTRIES or total+chunk['bytes']>CHUNK_BYTES
                            or metadata+encoded_size>BATCH_METADATA_BYTES):
                yield pending
                pending=[]; total=metadata=0
            pending.append(chunk); total+=chunk['bytes']; metadata+=encoded_size
    if pending:yield pending


def validate_batch(manifest, chunks, *, payload=False):
    if type(chunks) is not list or not 0<len(chunks)<=BATCH_ENTRIES:
        raise ValueError('artifact batch entry count')
    total=0
    descriptors=[]
    positions=set()
    for chunk in chunks:
        keys={'name','offset','bytes'}|({'data'} if payload else set())
        if type(chunk) is not dict or set(chunk)!=keys:
            raise ValueError('artifact batch shape')
        name,offset,size=chunk['name'],chunk['offset'],chunk['bytes']
        if (type(name) is not str or name not in manifest or type(offset) is not int or offset<0
                or type(size) is not int or not 0<size<=CHUNK_BYTES
                or offset+size>manifest[name]['bytes'] or (name,offset) in positions):
            raise ValueError('artifact batch position or length')
        positions.add((name,offset)); total+=size
        if total>CHUNK_BYTES:raise ValueError('artifact batch byte bounds')
        descriptors.append({'name':name,'offset':offset,'bytes':size})
    if len(json.dumps(descriptors,ensure_ascii=False).encode())>BATCH_METADATA_BYTES:
        raise ValueError('artifact batch metadata bounds')
    return descriptors


def read_batch(root, manifest, chunks):
    validate_batch(manifest,chunks)
    result=[]
    for chunk in chunks:
        data=read_chunk(root,manifest,chunk['name'],chunk['offset'],chunk['bytes'])
        if len(data)!=chunk['bytes']:raise ValueError('artifact truncated during batch read')
        result.append({**chunk,'data':base64.b64encode(data).decode()})
    return result


def append_batch(root, manifest, chunks):
    descriptors=validate_batch(manifest,chunks,payload=True)
    # Validate every encoded size before changing any file. The total decoded
    # payload is <=1MiB; append_chunk retains per-file sequence/type checks.
    for chunk in chunks:
        encoded=chunk['data']
        if (type(encoded) is not str or len(encoded)!=4*((chunk['bytes']+2)//3)
                or len(base64.b64decode(encoded,validate=True))!=chunk['bytes']):
            raise ValueError('artifact batch payload size')
    for chunk in chunks:
        append_chunk(root,manifest,chunk['name'],chunk['offset'],chunk['data'])
    return descriptors
