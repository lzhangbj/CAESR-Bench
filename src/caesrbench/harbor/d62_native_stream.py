"""Stream the sealed D6 rootfs without a remote archive or host OS additions."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import struct
import sys
import tarfile
import time


def _name(name):
    if not isinstance(name, str) or name.startswith('/') or any(x in ('', '.', '..') for x in name.split('/')) or '\\' in name:
        raise ValueError('Invalid rootfs member')
    return name


def send(bundle, out, seconds):
    root = Path(bundle)
    value = json.loads((root/'manifest.json').read_bytes())
    metadata = {k: value[k] for k in ('files', 'symlinks', 'oci', 'payload_bytes')}
    raw = json.dumps(metadata, sort_keys=True, separators=(',', ':')).encode()
    out.write(struct.pack('!Q', len(raw))); out.write(raw)
    end = time.monotonic()+seconds
    with (root/'oci/blobs/sha256'/value['oci']['layer_sha256']).open('rb') as src:
        while block := src.read(1024**2):
            if time.monotonic() >= end: raise TimeoutError('Rootfs send deadline')
            out.write(block)
    out.flush()


def receive(stream, destination, seconds, expected_manifest):
    """Validate each file and the complete pinned OCI layer before publishing."""
    root = Path(destination)
    if root.exists() or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError('Fresh unlinked rootfs destination required')
    end = time.monotonic()+seconds
    def exact(n):
        parts=[]
        while n:
            if time.monotonic() >= end: raise TimeoutError('Rootfs receive deadline')
            block=stream.read(min(n,1024**2))
            if not block: raise ValueError('Truncated rootfs stream')
            parts.append(block); n-=len(block)
        return b''.join(parts)
    size=struct.unpack('!Q',exact(8))[0]
    if not 0<size<=16*1024**2: raise ValueError('Rootfs metadata bound')
    raw=exact(size)
    if hashlib.sha256(raw).hexdigest()!=expected_manifest: raise ValueError('Rootfs metadata identity')
    value=json.loads(raw); files=value['files']; links=value['symlinks']
    if len(files)+len(links)>100000 or value['payload_bytes']>18*1024**3:
        raise ValueError('Rootfs payload bound')
    for name in [*files,*links]:
        _name(name)
        if any(str(p) in links for p in PurePosixPath(name).parents): raise ValueError('Linked rootfs parent')
    root.mkdir(parents=True)
    class Reader:
        def __init__(self): self.bytes=0; self.hash=hashlib.sha256()
        def read(self,n):
            if time.monotonic()>=end: raise TimeoutError('Rootfs receive deadline')
            n=min(n,value['oci']['layer_bytes']-self.bytes)
            if n<=0:return b''
            block=stream.read(n);self.bytes+=len(block);self.hash.update(block);return block
    reader=Reader(); seen=set(); pending=[]; total=0
    with tarfile.open(fileobj=reader,mode='r|') as archive:
        for member in archive:
            name=_name(member.name)
            if name in seen:raise ValueError('Duplicate rootfs member')
            seen.add(name);target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
            if name in links:
                if not member.issym() or member.linkname!=links[name]:raise ValueError('Rootfs link drift')
                pending.append((target,member.linkname));continue
            row=files.get(name)
            if row is None or not member.isfile() or member.size!=row['bytes'] or member.mode!=row['mode']:
                raise ValueError('Rootfs inventory drift')
            h=hashlib.sha256()
            with archive.extractfile(member) as src,target.open('xb') as out:
                while block:=src.read(1024**2):
                    if time.monotonic()>=end:raise TimeoutError('Rootfs receive deadline')
                    out.write(block);h.update(block);total+=len(block)
            if h.hexdigest()!=row['sha256']:raise ValueError('Rootfs file hash drift')
            target.chmod(row['mode'])
    while reader.read(1024**2):pass
    if (seen!=set(files)|set(links) or total!=value['payload_bytes'] or reader.bytes!=value['oci']['layer_bytes']
            or reader.hash.hexdigest()!=value['oci']['layer_sha256'] or stream.read(1)):
        raise ValueError('Rootfs complete OCI layer identity')
    for target,link in pending:target.symlink_to(link)
    return dict(files=len(files),symlinks=len(links),bytes=total,layer_sha256=reader.hash.hexdigest(),
                remote_archive_bytes=0,host_os_files_added=0)


if __name__=='__main__':
    if sys.argv[1]=='send':send(sys.argv[2],sys.stdout.buffer,float(sys.argv[3]))
    elif sys.argv[1]=='receive':print(json.dumps(receive(sys.stdin.buffer,sys.argv[2],float(sys.argv[3]),sys.argv[4])))
    else:raise ValueError('Unknown rootfs stream operation')
