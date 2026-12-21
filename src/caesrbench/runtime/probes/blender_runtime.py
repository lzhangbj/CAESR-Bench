"""Trusted, opt-in Blender provisioning; never called by an agent tool.

Official binary archive is pinned, bounded, and extracted without links. All
writes stay in the disposable pod workspace; nothing is installed on its host.
"""
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import urllib.request
import urllib.error

VERSION = '4.5.3'
ARCHIVE_SHA256 = '975c58fcb244273838534bba771e64ad87739216b0f9b39a888531a49a72d845'
URL = 'https://download.blender.org/release/Blender4.5/blender-4.5.3-linux-x64.tar.xz'


PREFIX = 'blender-4.5.3-linux-x64'

# Official Ubuntu Jammy package hashes from signed local apt metadata. Extract
# only these shared libraries into the disposable guest, without apt/root installs
# or package maintainer scripts. No node filesystem is modified.
SYSTEM_PACKAGES = (
    ('pool/main/libs/libsm/libsm6_1.2.3-1build2_amd64.deb',
     'e652e286a79d9e8e15189d79b290bdce20aca83651f3dfed1b9b7dc0bbf0702f','libSM.so.6'),
    ('pool/main/libi/libice/libice6_1.0.10-1build2_amd64.deb',
     'eea6d52d12ad610d70b0f70c825ed3c560dafb09f4c272e3c6b0b493d984d13f','libICE.so.6'),
)


def deb_library(data, soname):
    """Read one bounded regular ELF payload from a hash-verified Debian archive."""
    if not data.startswith(b'!<arch>\n') or len(data)>1024*1024:
        raise ValueError('invalid bounded Debian archive')
    position=8
    payload=None
    while position<len(data):
        header=data[position:position+60]
        if len(header)!=60 or header[58:60]!=b'`\n':
            raise ValueError('invalid ar header')
        name=header[:16].strip().rstrip(b'/')
        size=int(header[48:58])
        position+=60
        if size<0 or position+size>len(data):
            raise ValueError('invalid ar member length')
        if name in (b'data.tar.xz',b'data.tar.gz',b'data.tar',b'data.tar.zst'):
            if payload is not None:
                raise ValueError('duplicate Debian payload')
            payload=data[position:position+size]
            if name==b'data.tar.zst':
                # Jammy debs use zstd; use the installed system decoder with a
                # fixed output buffer, not an unbounded external decompressor.
                import ctypes
                codec=ctypes.CDLL('libzstd.so.1')
                codec.ZSTD_decompress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t]
                codec.ZSTD_decompress.restype=ctypes.c_size_t
                codec.ZSTD_isError.argtypes=[ctypes.c_size_t]
                codec.ZSTD_isError.restype=ctypes.c_uint
                buffer=ctypes.create_string_buffer(4*1024*1024)
                decoded=codec.ZSTD_decompress(buffer,len(buffer),payload,len(payload))
                if codec.ZSTD_isError(decoded):
                    raise ValueError('invalid or oversized Debian zstd payload')
                payload=buffer.raw[:decoded]
        position+=size+(size%2)
    if payload is None:
        raise ValueError('missing supported Debian payload')
    libraries=[]
    with tarfile.open(fileobj=io.BytesIO(payload),mode='r:*') as archive:
        for index,member in enumerate(archive):
            if index>256 or member.size>4*1024*1024:
                raise ValueError('Debian payload limit')
            path=member.name.removeprefix('./')
            if member.isfile() and path.startswith('usr/lib/x86_64-linux-gnu/'+soname+'.'):
                stream=archive.extractfile(member)
                content=stream.read(4*1024*1024+1)
                if len(content)!=member.size or not content.startswith(b'\x7fELF'):
                    raise ValueError('invalid shared library payload')
                libraries.append(content)
    if len(libraries)!=1:
        raise ValueError('expected one regular shared library')
    return libraries[0]


def install_system_libraries(root):
    library_root=root/'usr/lib/x86_64-linux-gnu'
    library_root.mkdir(parents=True,exist_ok=True)
    installed=[]
    for path,digest,soname in SYSTEM_PACKAGES:
        # Both official mirrors carry the same pinned package. Network failure
        # may change the origin, never the expected content hash or TLS checks.
        data=None
        failures=[]
        for host in ('archive.ubuntu.com','security.ubuntu.com')*2:
            request=urllib.request.Request('https://'+host+'/ubuntu/'+path,
                                          headers={'User-Agent':'CaesrBench/0.1'})
            try:
                with urllib.request.urlopen(request,timeout=20) as response:
                    data=response.read(1024*1024+1)
                break
            except (urllib.error.URLError,TimeoutError) as exc:
                failures.append(host+': '+str(exc))
                continue
        if data is None:
            raise RuntimeError('pinned renderer library unavailable from official mirrors: '+
                               path+'; '+'; '.join(failures))
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('renderer system package hash mismatch')
        destination=library_root/soname
        if destination.exists():
            raise ValueError('refusing to replace renderer library')
        destination.write_bytes(deb_library(data,soname))
        destination.chmod(0o755)
        installed.append({'soname':soname,'package_sha256':digest})
    return installed


def _member_parts(entry):
    parts = entry.name.split('/')
    if (parts[0] != PREFIX or any(p in ('.', '..') for p in parts)
            or '\\' in entry.name or any(not p for p in parts[:-1])):
        raise ValueError('renderer archive path')
    return parts


def _regular_member(source, entry):
    seen = set()
    for _ in range(16):
        _member_parts(entry)
        if entry.name in seen:
            raise ValueError('renderer archive link cycle')
        seen.add(entry.name)
        if entry.isfile():
            return entry
        if not entry.issym():
            raise ValueError('non-regular renderer archive member')
        link = entry.linkname
        if not link or link in ('.', '..') or '/' in link or '\\' in link:
            raise ValueError('renderer archive link target')
        entry = source.getmember(entry.name.rsplit('/', 1)[0]+'/'+link)
    raise ValueError('renderer archive link depth')


def install(base, root, *, archive_path=None):
    base, root = Path(base).resolve(), Path(root).resolve()
    target = root/'opt/blender'
    if target.exists():
        raise ValueError('renderer already provisioned')
    archive = Path(archive_path).resolve() if archive_path is not None else base/'blender.tar.xz'
    digest = hashlib.sha256(); total = 0
    if archive_path is None:
        request=urllib.request.Request(URL, headers={'User-Agent':'CaesrBench/0.1'})
        with urllib.request.urlopen(request, timeout=60) as response, archive.open('xb') as out:
            while block := response.read(1024*1024):
                total += len(block)
                if total > 500*1024*1024:
                    raise ValueError('renderer download limit')
                digest.update(block); out.write(block)
    else:
        # Trusted maintainer cache only; pinned digest always rechecked.
        with archive.open('rb') as incoming:
            while block := incoming.read(1024*1024):
                total += len(block)
                if total > 500*1024*1024:
                    raise ValueError('renderer download limit')
                digest.update(block)
    if digest.hexdigest() != ARCHIVE_SHA256:
        raise ValueError('renderer archive hash mismatch')
    target.mkdir(parents=True)
    unpacked = 0; count = 0; links = []
    with tarfile.open(archive, 'r:xz') as source:
        for entry in source:
            count += 1
            if count > 50000:
                raise ValueError('renderer extraction limit')
            parts = _member_parts(entry)
            name = '/'.join(parts[1:]).rstrip('/')
            if not name:
                continue
            if any(not p for p in name.split('/')) or '\\' in name:
                raise ValueError('renderer archive path')
            destination = target/name
            if entry.isdir():
                destination.mkdir(parents=True, exist_ok=True); continue
            # Defer links until the entire xz stream has been extracted once.
            # Looking up link targets here would repeatedly seek/decompress it.
            if entry.issym():
                if (not entry.linkname or entry.linkname in ('.', '..')
                        or '/' in entry.linkname or '\\' in entry.linkname):
                    raise ValueError('renderer archive link target')
                links.append((entry, destination))
                continue
            if not entry.isfile():
                raise ValueError('non-regular renderer archive member')
            item = entry
            unpacked += item.size
            if unpacked > 2500*1024*1024 or count > 50000:
                raise ValueError('renderer extraction limit')
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(item) as incoming, destination.open('xb') as output:
                shutil.copyfileobj(incoming, output, 1024*1024)
            destination.chmod(0o755 if item.mode & 0o111 else 0o644)
        # Headers are cached now. Resolve bounded soname chains to already
        # validated regular files and copy bytes; never create archive links.
        for entry, destination in links:
            item = _regular_member(source, entry)
            unpacked += item.size
            if unpacked > 2500*1024*1024:
                raise ValueError('renderer extraction limit')
            regular = target/'/'.join(_member_parts(item)[1:])
            destination.parent.mkdir(parents=True, exist_ok=True)
            with regular.open('rb') as incoming, destination.open('xb') as output:
                shutil.copyfileobj(incoming, output, 1024*1024)
            destination.chmod(0o755 if item.mode & 0o111 else 0o644)
    if archive_path is None:
        archive.unlink()
    # Bundled libraries stay next to Blender; copy only external system deps.
    # CPU Cycles and its transitive dependencies are linked by this executable.
    # Do not require optional GPU/GUI plugin dependencies (e.g. MaterialX/Xt).
    # Actual headless CPU rendering still requires separate live qualification.
    candidates = [target/'blender']
    system_packages=[]
    for binary in candidates:
        process = subprocess.run(['ldd', str(binary)], capture_output=True, text=True, timeout=15,
                                 env={'PATH':'/usr/bin:/bin','LANG':'C'})
        missing_sonames=set(re.findall(r'(\S+)\s+=>\s+not found',process.stdout))
        if missing_sonames and missing_sonames<={package[2] for package in SYSTEM_PACKAGES}:
            system_packages=install_system_libraries(root)
            process=subprocess.run(['ldd',str(binary)],capture_output=True,text=True,timeout=15,
                                   env={'PATH':'/usr/bin:/bin','LANG':'C',
                                        'LD_LIBRARY_PATH':str(root/'usr/lib/x86_64-linux-gnu')})
        if process.returncode != 0 or 'not found' in process.stdout:
            missing='\n'.join(line.strip() for line in process.stdout.splitlines() if 'not found' in line)
            raise RuntimeError('missing renderer system dependency: '+
                               (missing or process.stderr or process.stdout)[:4000])
        for library in re.findall(r'(?:=>\s+)?(/[^\s()]+)', process.stdout):
            source_path = Path(library)
            if source_path.is_relative_to(root):
                continue
            destination = root/library.lstrip('/')
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_path, destination); destination.chmod(0o755)
    return {'renderer':'Blender', 'version':VERSION, 'archive_sha256':digest.hexdigest(),
            'system_packages':system_packages,
            'engine':'CYCLES', 'device':'CPU', 'gpu_graphics_qualified':False,
            'download_bytes':total, 'extracted_bytes':unpacked}
