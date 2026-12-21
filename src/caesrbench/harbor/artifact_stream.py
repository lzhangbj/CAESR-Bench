"""Trusted stdlib file streams for native artifact staging and collection.

No tar archive or second remote payload is created. The wire has one bounded
JSON inventory followed by exact file bytes. This module is also sent verbatim
to the trusted outer Pod; it imports no task code or third-party dependencies.
"""
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import stat
import struct
import sys
import time

CHUNK=1024**2


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def _json(raw):
    def pairs(items):
        out={}
        for key,value in items:
            if key in out:raise ValueError('Duplicate stream metadata key')
            out[key]=value
        return out
    return json.loads(raw,object_pairs_hook=pairs)


def _name(value):
    if (not isinstance(value,str) or not value or '\\' in value or '\0' in value
            or value.startswith('/') or any(p in ('','.','..') for p in value.split('/'))):
        raise ValueError('Noncanonical relative stream path')
    return value


def _trusted(path):
    path=Path(path).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Linked stream path')
    return path


def _limits(value):
    if set(value)!={'max_bytes','max_entries','max_metadata_bytes','seconds'}:
        raise ValueError('Exact stream limits required')
    for name in ('max_bytes','max_entries','max_metadata_bytes'):
        if type(value[name]) is not int or value[name]<=0:raise ValueError('Positive stream protection required')
    if type(value['seconds']) not in (int,float) or not math.isfinite(value['seconds']) or not 0<value['seconds']<=86400:
        raise ValueError('Finite stream deadline required')
    return value


def _check(deadline):
    if time.monotonic()>=deadline:raise TimeoutError('Original stream deadline exhausted')


def _chunks(path,deadline,expected=None):
    path=_trusted(path)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        before=os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:raise ValueError('Nonregular or multiply linked stream file')
        if expected is not None and before.st_size!=expected['bytes']:raise ValueError('Source size changed')
        h=hashlib.sha256();size=0
        while True:
            _check(deadline);chunk=stream.read(CHUNK)
            if not chunk:break
            size+=len(chunk);h.update(chunk);yield chunk
        after=os.fstat(stream.fileno())
        if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError('Source changed during stream')
        if expected is not None and (size!=expected['bytes'] or h.hexdigest()!=expected['sha256']):
            raise ValueError('Source hash changed during stream')


def inventory(source,limits,deadline):
    source=_trusted(source);files={};directories=[];total=entries=metadata_size=0
    if not source.is_dir():raise ValueError('Ordinary stream root required')
    for base,dirs,names in os.walk(source,followlinks=False):
        for name in sorted(dirs+names):
            _check(deadline);path=Path(base)/name;relative=_name(path.relative_to(source).as_posix())
            info=path.lstat();entries+=1
            if entries>limits['max_entries']:raise ValueError('Stream entry protection exceeded')
            if stat.S_ISDIR(info.st_mode):directories.append(relative);metadata_size+=len(_canonical(relative))+1
            elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                total+=info.st_size
                if total>limits['max_bytes']:raise ValueError('Stream byte protection exceeded')
                h=hashlib.sha256()
                for chunk in _chunks(path,deadline):h.update(chunk)
                files[relative]=dict(bytes=info.st_size,sha256=h.hexdigest(),executable_bits=info.st_mode&0o111)
                metadata_size+=len(_canonical({relative:files[relative]}))
            else:raise ValueError('Links and special stream files are forbidden')
            if metadata_size>limits['max_metadata_bytes']:raise ValueError('Stream metadata protection exceeded')
    value=dict(schema='harbor-file-stream-v1',directories=sorted(directories),files=dict(sorted(files.items())))
    raw=_canonical(value)
    if len(raw)>limits['max_metadata_bytes']:raise ValueError('Stream metadata protection exceeded')
    return value,raw


def _validate(value,limits):
    if set(value)!={'schema','directories','files'} or value['schema']!='harbor-file-stream-v1':raise ValueError('Invalid stream schema')
    dirs=value['directories'];files=value['files']
    if not isinstance(dirs,list) or not isinstance(files,dict) or len(dirs)+len(files)>limits['max_entries']:
        raise ValueError('Stream entry protection exceeded')
    dir_set=set(dirs)
    if len(dir_set)!=len(dirs) or dir_set&set(files):raise ValueError('Duplicate stream paths')
    total=0
    for name in [*dirs,*files]:
        _name(name)
        if any(str(p) not in dir_set for p in PurePosixPath(name).parents if str(p)!='.'):
            raise ValueError('Missing stream parent directory')
    for row in files.values():
        if set(row)!={'bytes','sha256','executable_bits'}:raise ValueError('Invalid file descriptor')
        if type(row['bytes']) is not int or row['bytes']<0:raise ValueError('Invalid file length')
        if type(row['executable_bits']) is not int or row['executable_bits']&~0o111:raise ValueError('Invalid file mode')
        if not isinstance(row['sha256'],str) or len(row['sha256'])!=64 or any(c not in '0123456789abcdef' for c in row['sha256']):
            raise ValueError('Invalid file hash')
        total+=row['bytes']
    if total>limits['max_bytes']:raise ValueError('Stream byte protection exceeded')
    return total


def send_tree(source,stream,limits):
    limits=_limits(limits);end=time.monotonic()+limits['seconds']
    value,raw=inventory(source,limits,end)
    stream.write(struct.pack('!Q',len(raw)));stream.write(raw)
    for name,row in value['files'].items():
        for chunk in _chunks(Path(source)/name,end,row):stream.write(chunk)
    stream.flush();_check(end)


def _exact(stream,length,deadline):
    parts=[];remaining=length
    while remaining:
        _check(deadline);chunk=stream.read(min(CHUNK,remaining))
        if not chunk:raise ValueError('Truncated artifact stream')
        parts.append(chunk);remaining-=len(chunk)
    return b''.join(parts)


def receive_tree(stream,destination,limits):
    limits=_limits(limits);end=time.monotonic()+limits['seconds'];destination=_trusted(destination)
    if destination.exists():raise ValueError('Stream destination must be new')
    length=struct.unpack('!Q',_exact(stream,8,end))[0]
    if not 0<length<=limits['max_metadata_bytes']:raise ValueError('Stream metadata protection exceeded')
    raw=_exact(stream,length,end);value=_json(raw)
    if _canonical(value)!=raw:raise ValueError('Noncanonical stream inventory')
    total=_validate(value,limits);destination.mkdir(parents=True)
    try:
        for name in value['directories']:(destination/name).mkdir(parents=True,exist_ok=True)
        for name,row in value['files'].items():
            path=destination/name;h=hashlib.sha256();remaining=row['bytes']
            with path.open('xb') as out:
                while remaining:
                    chunk=_exact(stream,min(CHUNK,remaining),end);out.write(chunk);h.update(chunk);remaining-=len(chunk)
            if h.hexdigest()!=row['sha256']:raise ValueError('Artifact stream hash mismatch')
            path.chmod(0o444|row['executable_bits'])
        if stream.read(1):raise ValueError('Trailing artifact stream bytes')
        _check(end)
        # Root and child directories remain traversable by the nonroot guest.
        # Immutability is enforced by the guest readonly mounts, not chmod alone.
        return dict(schema='harbor-file-stream-receipt-v1',bytes=total,files=len(value['files']),
            entries=len(value['files'])+len(value['directories']),inventory_sha256=hashlib.sha256(raw).hexdigest(),
            remote_archive_bytes=0,chunk_bytes=CHUNK)
    except BaseException:
        shutil.rmtree(destination)
        raise


def move_capture(source,destination,names,max_bytes):
    """Original declared-file legality, then same-filesystem rename after quiescence."""
    destination=_trusted(destination);files=[];total=0
    try:
        source=_trusted(source)
        if not source.is_dir():raise ValueError('Capture directory missing')
        if not isinstance(names,list) or not names or len(set(names))!=len(names):raise ValueError('Explicit unique capture names required')
        for name in names:
            _name(name);path=_trusted(source/name);info=path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Nonregular capture')
            total+=info.st_size
            if total>max_bytes:raise ValueError('Capture size exceeded')
            files.append((path,name))
    except (OSError,ValueError) as exc:return dict(valid=False,error=str(exc))
    # Operational move failures are infrastructure errors, never candidate zero.
    destination.mkdir(parents=True,exist_ok=False)
    if source.stat().st_dev!=destination.stat().st_dev:raise ValueError('Capture move requires one filesystem')
    for path,name in files:
        target=destination/name;target.parent.mkdir(parents=True,exist_ok=True)
        os.rename(path,target)
    return dict(valid=True,bytes=total,method='same_filesystem_move',duplicate_payload_bytes=0)


async def _bounded_output(stream,limit=1024**2):
    data=bytearray()
    while chunk:=await stream.read(65536):
        data.extend(chunk)
        if len(data)>limit:raise ValueError('Transfer diagnostic output exceeded protection')
    return bytes(data)


async def _pipe(sender,receiver,seconds):
    """Two owned processes, one kernel pipe; terminate/join both on any failure."""
    end=time.monotonic()+seconds;read_fd,write_fd=os.pipe();processes=[];readers=[]
    try:
        first=await asyncio.create_subprocess_exec(*sender,stdin=asyncio.subprocess.DEVNULL,
            stdout=write_fd,stderr=asyncio.subprocess.PIPE,start_new_session=True)
        processes.append(first);os.close(write_fd);write_fd=None
        second=await asyncio.create_subprocess_exec(*receiver,stdin=read_fd,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
        processes.append(second);os.close(read_fd);read_fd=None
        readers=[asyncio.create_task(_bounded_output(first.stderr)),asyncio.create_task(_bounded_output(second.stderr)),
                 asyncio.create_task(_bounded_output(second.stdout))]
        values=await asyncio.wait_for(asyncio.gather(*readers,first.wait(),second.wait()),max(.001,end-time.monotonic()))
        if first.returncode or second.returncode:
            raise RuntimeError('Artifact stream failed: '+(values[0]+values[1]).decode(errors='replace')[-2000:])
        _check(end)
        return _json(values[2])
    finally:
        for fd in (read_fd,write_fd):
            if fd is not None:os.close(fd)
        for process in processes:
            if process.returncode is None:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
        for reader in readers:
            if not reader.done():reader.cancel()
        # Repeated caller cancellation cannot detach the same owned processes.
        # No transfer may return while its local kubectl/helper is still alive.
        joined=asyncio.gather(*(p.wait() for p in processes),*readers,return_exceptions=True)
        cancelled=None
        while not joined.done():
            try:await asyncio.shield(joined)
            except asyncio.CancelledError as exc:cancelled=exc
        if cancelled is not None:raise cancelled


def program():return Path(__file__).read_text()


async def transfer_tree(sandbox,source,destination,*,upload,max_bytes,protection,seconds):
    limits=dict(max_bytes=max_bytes,max_entries=protection.max_entries,
                max_metadata_bytes=protection.max_metadata_bytes,seconds=seconds)
    _limits(limits);encoded=json.dumps(limits)
    local=source if upload else destination
    _trusted(local)
    remote=str(destination if upload else source)
    if not remote.startswith('/workspace/session/work/') or '..' in Path(remote).parts:
        raise ValueError('Artifact streams require explicitly monitored workspace paths')
    local_cmd=[sys.executable,'-B',str(Path(__file__).resolve()),'send' if upload else 'receive',str(local),encoded]
    remote_cmd=sandbox._transfer_command(['/usr/bin/python3','-c',program(),'receive' if upload else 'send',remote,encoded],seconds)
    if not upload and Path(destination).exists():raise ValueError('New collection destination required')
    try:
        return await _pipe(local_cmd if upload else remote_cmd,remote_cmd if upload else local_cmd,seconds)
    except BaseException:
        if not upload and Path(destination).exists():shutil.rmtree(destination)
        raise


if __name__=='__main__':
    if sys.argv[1]=='send':send_tree(sys.argv[2],sys.stdout.buffer,_json(sys.argv[3]))
    elif sys.argv[1]=='receive':print(json.dumps(receive_tree(sys.stdin.buffer,sys.argv[2],_json(sys.argv[3]))))
    elif sys.argv[1]=='capture':
        print(json.dumps(move_capture(sys.argv[2],sys.argv[3],_json(sys.argv[4]),int(sys.argv[5]))))
    else:raise ValueError('Unknown trusted artifact stream operation')
