"""D4.3 provisioning on the standard Kubernetes/gVisor stage backend.

Only allocation, opaque transfers and trusted preparation belong here. Candidate
commands always use KubernetesSandbox.execute; no local/Bubblewrap fallback.
Admission requires a current passing qualification bound to source and artifacts.
"""
import asyncio
import hashlib
import fcntl
import importlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import stat
import tarfile
import tempfile
import time
import uuid
import urllib.request

from caesrbench.runtime.coding_controller import fixture_wheel
from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import BackendError, KubernetesSandbox
from caesrbench.runtime.d1_1_stages import verify_resources
from caesrbench.tasks.d4_1_rigid_collision.package import validate_receipt

GIB = 1024 ** 3
TRUSTED = '/workspace/session/d43-trusted'
MAX_ENTRIES = 200000
MAX_RUNTIME_BYTES = 16 * GIB
DRIVER = re.compile(r'^(?:libcuda(?:\.|$)|libnvidia)')
SCORING_DEPENDENCIES = (('trimesh','trimesh','5.1.0'), ('igl','libigl','2.6.3'))
PILLOW_WHEEL_URL = ('https://files.pythonhosted.org/packages/55/77/'
    '40daddf677897a923d5d33329acd52a2144d54a9644f2a5422c028c6bf2d/'
    'pillow-10.4.0-cp312-cp312-manylinux_2_28_x86_64.whl')
PILLOW_WHEEL_SHA256 = '86dcb5a1eb778d8b25659d5e4341269e8590ad6b4e8b44d9f4b07f8d136c414a'


def image_dependency_identity():
    return dict(package='Pillow',version='10.4.0',abi='cp312',
                url=PILLOW_WHEEL_URL,sha256=PILLOW_WHEEL_SHA256)


def _controller_cache_root(cache_root):
    if cache_root is None:
        return Path(__file__).resolve().parents[4]/'artifacts/d4_3/cluster_cache'
    root = Path(cache_root).absolute()
    if any(path.is_symlink() for path in (root, *root.parents)):
        raise ValueError('linked controller cache root')
    return root


def cached_pillow_wheel(cache_root=None):
    """Maintainer-only pinned fetch; the agent guest has no network access."""
    root=_controller_cache_root(cache_root)/'wheels'
    if cache_root is not None and root.is_symlink():raise ValueError('linked controller cache directory')
    root.mkdir(parents=True,exist_ok=True)
    wheel=root/PILLOW_WHEEL_URL.rsplit('/',1)[-1]
    with (root/'pillow.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if wheel.exists():
            if sha256(wheel)!=PILLOW_WHEEL_SHA256:raise ValueError('cached Pillow wheel checksum')
            return wheel
        temporary=root/('pillow-'+uuid.uuid4().hex+'.tmp')
        try:
            total=0;value=hashlib.sha256()
            with urllib.request.urlopen(PILLOW_WHEEL_URL,timeout=60) as response,temporary.open('xb') as out:
                while block:=response.read(1024**2):
                    total+=len(block)
                    if total>32*1024**2:raise ValueError('Pillow download byte bound')
                    value.update(block);out.write(block)
            if value.hexdigest()!=PILLOW_WHEEL_SHA256:raise ValueError('Pillow wheel checksum')
            temporary.replace(wheel)
        finally:temporary.unlink(missing_ok=True)
    return wheel


INSTALL_PILLOW = r'''
import hashlib,json,pathlib,stat,sys,zipfile
wheel=pathlib.Path(sys.argv[1]);expected=sys.argv[2]
if hashlib.sha256(wheel.read_bytes()).hexdigest()!=expected:raise ValueError('wheel checksum')
root=pathlib.Path('/runtime/opt/python/lib/python3.12/site-packages');total=0;files={}
with zipfile.ZipFile(wheel) as source:
 if len(source.infolist())>2000:raise ValueError('wheel entry bound')
 for member in source.infolist():
  name=member.filename.rstrip('/')
  if not name or name.startswith('/') or '\\' in name or any(p in ('','.','..') for p in name.split('/')):raise ValueError('unsafe wheel path')
  if name.split('/')[0] not in ('PIL','pillow.libs','pillow-10.4.0.dist-info'):raise ValueError('unexpected wheel package')
  if stat.S_ISLNK(member.external_attr>>16):raise ValueError('wheel link')
  total+=member.file_size
  if total>64*1024**2:raise ValueError('wheel expansion bound')
  target=root/name
  if target.is_symlink() or any(p.is_symlink() for p in target.parents):raise ValueError('linked wheel destination')
  if member.is_dir():target.mkdir(parents=True,exist_ok=True);continue
  target.parent.mkdir(parents=True,exist_ok=True)
  data=source.read(member)
  with target.open('xb') as out:out.write(data)
  target.chmod(0o644);files[name]=hashlib.sha256(data).hexdigest()
wheel.unlink()
print(json.dumps({'version':'10.4.0','wheel_sha256':expected,'files':len(files),'bytes':total,'inventory_sha256':hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()}))
'''


LINKER_CLOSURE = r'''
import hashlib,json,pathlib,re,shutil,subprocess,sys

def complete_linker_closure(guest_root,source_root='/'):
 root=pathlib.Path(guest_root);host=pathlib.Path(source_root)
 allowed=('/lib/x86_64-linux-gnu/','/usr/lib/x86_64-linux-gnu/','/lib64/','/usr/lib/gcc/')
 def digest(path):
  h=hashlib.sha256()
  with path.open('rb') as f:
   while b:=f.read(1048576):h.update(b)
  return h.hexdigest()
 def safe(name):
  if not name.startswith(allowed) or '\\' in name or any(p in ('','.','..') for p in name[1:].split('/')):raise ValueError('linker dependency outside public library roots: '+name)
  if not re.search(r'(?:\.so(?:\.[A-Za-z0-9_.+-]+)?|\.a|\.o)$',name):raise ValueError('unexpected linker target: '+name)
  if re.match(r'(?:libcuda(?:\.|$)|libnvidia)',pathlib.PurePosixPath(name).name):raise ValueError('driver library is not a compiler supplement')
  return name
 def host_file(name):
  safe(name);path=host/name.lstrip('/')
  resolved=path.resolve(strict=True)
  try:relative=resolved.relative_to(host.resolve()).as_posix()
  except ValueError:raise ValueError('host library escaped source root')
  safe('/'+relative)
  if not resolved.is_file():raise ValueError('nonregular compiler library')
  return resolved
 # Supplement only an identical glibc environment from the digest-pinned image.
 base={}
 for name in ('/lib/x86_64-linux-gnu/libc.so.6','/lib/x86_64-linux-gnu/libm.so.6','/lib64/ld-linux-x86-64.so.2'):
  guest=root/name.lstrip('/');source=host_file(name)
  if not guest.is_file() or guest.is_symlink() or digest(guest)!=digest(source):raise ValueError('glibc differs from pinned outer image: '+name)
  base[name]=digest(guest)
 copied={};scripts={};queue=[];total=0;seen=set()
 def references(path):
  if path.stat().st_size>65536:return []
  try:text=path.read_text()
  except UnicodeDecodeError:return []
  text=re.sub(r'/\*.*?\*/','',text,flags=re.S)
  if not re.search(r'\b(?:GROUP|INPUT)\s*\(',text):return []
  scripts[str(path.relative_to(root))]=digest(path)
  return [safe(n) for n in re.findall(r'/[A-Za-z0-9_.+/@=-]+',text)]
 for prefix in ('usr/lib','lib','lib64'):
  for path in (root/prefix).rglob('*.so'):
   if path.is_symlink():raise ValueError('linked guest library')
   if path.is_file():queue.extend(references(path))
 while queue:
  name=queue.pop();safe(name)
  if name in seen:continue
  seen.add(name)
  if len(seen)>512:raise ValueError('compiler closure entry bound')
  target=root/name.lstrip('/')
  if target.is_symlink() or any(p.is_symlink() for p in target.parents):raise ValueError('linked compiler destination')
  if target.exists():
   if not target.is_file():raise ValueError('nonregular compiler destination')
   continue
  source=host_file(name);size=source.stat().st_size;total+=size
  if size>64*1024**2 or total>256*1024**2:raise ValueError('compiler closure byte bound')
  target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target);target.chmod(0o644)
  copied[name]={'sha256':digest(target),'bytes':size,'source':str(source)}
  queue.extend(references(target))
  with source.open('rb') as f:elf=f.read(4)==b'\x7fELF'
  if elf:
   result=subprocess.run(['/usr/bin/ldd',str(source)],capture_output=True,text=True,timeout=15,env={'PATH':'/usr/bin:/bin','LANG':'C'})
   if result.returncode or 'not found' in result.stdout:raise ValueError('incomplete compiler ELF closure')
   queue.extend(safe(n) for n in re.findall(r'(?:=>\s+|^\s*)(/[^\s()]+)',result.stdout,flags=re.M))
 return {'glibc_identity':base,'linker_scripts':scripts,'copied':copied,'copied_bytes':total,'source':'digest-pinned outer pod image'}

if __name__=='__main__':print(json.dumps(complete_linker_closure(sys.argv[1])))
'''


CUDA_LINKER_ALIASES = r'''
import hashlib,json,pathlib,shutil,sys

def install_cuda_linker_aliases(guest_root):
 root=pathlib.Path(guest_root)
 source=root/'lib/x86_64-linux-gnu/libcuda.so.1'
 if source.is_symlink() or not source.is_file() or any(p.is_symlink() for p in source.parents):raise ValueError('ordinary assigned-cluster driver required')
 size=source.stat().st_size
 if size>256*1024**2:raise ValueError('driver alias byte bound')
 def digest(path):
  h=hashlib.sha256()
  with path.open('rb') as f:
   while block:=f.read(8388608):h.update(block)
  return h.hexdigest()
 expected=digest(source);aliases={}
 for name in ('libcuda.so','libcuda.so.1'):
  target=root/'usr/lib/x86_64-linux-gnu'/name
  if target.is_symlink() or any(p.is_symlink() for p in target.parents):raise ValueError('linked driver alias destination')
  if target.exists():
   if not target.is_file() or digest(target)!=expected:raise ValueError('existing driver alias differs from assigned cluster driver')
  else:
   target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target);target.chmod(0o644)
  actual=digest(target)
  if actual!=expected:raise ValueError('driver alias hash mismatch')
  aliases[str(target.relative_to(root))]=actual
 return {'source':str(source.relative_to(root)),'source_sha256':expected,'source_bytes':size,'max_source_bytes':256*1024**2,'aliases':aliases,'origin':'already-provisioned assigned cluster driver; no controller-host driver copied'}

if __name__=='__main__':print(json.dumps(install_cuda_linker_aliases(sys.argv[1])))
'''


def sha256(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(8 * 1024 ** 2):
            value.update(block)
    return value.hexdigest()


def safe_name(name):
    if (not isinstance(name, str) or not name or '\\' in name or '\0' in name
            or name.startswith('/') or any(p in ('', '.', '..') for p in name.split('/'))):
        raise ValueError('normalized relative archive name required')
    return name


def checked_remote(path):
    """Trusted-controller paths; never accept these directly from model tool args."""
    if not isinstance(path, str) or not path.startswith('/'):
        raise ValueError('absolute remote path required')
    safe_name(path[1:])
    p = PurePosixPath(path)
    if not any(p == PurePosixPath(root) or p.is_relative_to(root)
               for root in ('/runtime', '/workspace/session')):
        raise ValueError('remote path outside this pod runtime/workspace')
    return path


def directory_inventory(source, *, max_bytes=MAX_RUNTIME_BYTES, runtime=False,
                        exclude_python_cache=False, max_entries=MAX_ENTRIES):
    """Reject links/special files, including links to otherwise safe targets."""
    root = Path(source)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('ordinary source directory required')
    files = {}; total = 0
    entries = sorted(root.rglob('*'))
    if max_entries is not None and len(entries) > max_entries:
        raise ValueError('directory entry bound exceeded')
    for path in entries:
        name = safe_name(path.relative_to(root).as_posix())
        mode = path.lstat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise ValueError('links and special files are forbidden: ' + name)
        if exclude_python_cache and ('__pycache__' in path.relative_to(root).parts
                                     or path.suffix == '.pyc'):
            continue
        if path.is_dir():
            continue
        # Pod-assigned driver libraries must survive runtime provisioning. The
        # frozen source manifest stays in the controller receipt, not in /public.
        if runtime and (DRIVER.match(path.name) or name == 'runtime_manifest.json'):
            continue
        total += path.stat().st_size
        if total > max_bytes:
            raise ValueError('directory byte bound exceeded')
        files[name] = {'bytes': path.stat().st_size, 'sha256': sha256(path),
                       'executable': bool(mode & 0o111)}
    return files


def inventory_digest(files):
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()


def scoring_dependency_identity():
    """Version and content pin, stable across imports/bytecode generation."""
    result = {}
    for module_name, distribution, version in SCORING_DEPENDENCIES:
        actual = importlib.metadata.version(distribution)
        if actual != version:
            raise ValueError('Pinned scoring dependency differs: '+distribution)
        package = Path(importlib.util.find_spec(module_name).origin).parent
        files = directory_inventory(package,max_bytes=GIB,exclude_python_cache=True)
        result[distribution] = dict(module=module_name,version=actual,
            inventory_sha256=inventory_digest(files),files=len(files),
            bytes=sum(item['bytes'] for item in files.values()))
    return result


def pack_directory(source, destination, files):
    """No links/hardlinks in the wire format; recheck files against inventory."""
    with tarfile.open(destination, 'w:gz', compresslevel=1, dereference=False) as archive:
        for name, expected in files.items():
            path = Path(source) / name
            if path.is_symlink() or not path.is_file() or sha256(path) != expected['sha256']:
                raise ValueError('source changed while preparing transfer')
            info = tarfile.TarInfo(name)
            info.size = expected['bytes']; info.mode = 0o755 if expected['executable'] else 0o644
            with path.open('rb') as stream:
                archive.addfile(info, stream)


def cached_runtime_archive(source, files, cache_root=None):
    """One authenticated public runtime cache, serialized across pilot workers."""
    key = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    cache = _controller_cache_root(cache_root)/key
    if cache_root is not None and cache.is_symlink():raise ValueError('linked controller cache directory')
    cache.mkdir(parents=True, exist_ok=True)
    with (cache/'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        wire, manifest, receipt = cache/'runtime.tar.gz', cache/'inventory.json', cache/'receipt.json'
        if receipt.exists():
            value = json.loads(receipt.read_text())
            if (json.loads(manifest.read_text()) != files or wire.stat().st_size != value['bytes']
                    or sha256(wire) != value['sha256']):
                raise ValueError('cached public runtime failed integrity checks')
            return wire, manifest
        staging = cache/('staging-'+uuid.uuid4().hex+'.tar.gz')
        try:
            pack_directory(source, staging, files)
            value = {'bytes':staging.stat().st_size,'sha256':sha256(staging),'inventory_sha256':key}
            staging.replace(wire); manifest.write_text(json.dumps(files))
            receipt.write_text(json.dumps(value,indent=2)+'\n')
        finally:
            staging.unlink(missing_ok=True)
        return wire, manifest


# Self-contained stdlib program: runs in the trusted outer pod, never the guest.
EXTRACT = r'''
import hashlib,json,pathlib,shutil,stat,sys,tarfile
archive,root,manifest,max_bytes=sys.argv[1:5]
entry_limit=int(sys.argv[5]) if len(sys.argv)>5 else 200000
root=pathlib.Path(root);root.mkdir(parents=True,exist_ok=True)
if root.is_symlink() or any(p.is_symlink() for p in root.parents):raise ValueError('linked root')
expected=json.loads(pathlib.Path(manifest).read_text());seen=set();total=0
if entry_limit and len(expected)>entry_limit:raise ValueError('too many files')
with tarfile.open(archive,'r:gz') as source:
 for member in source:
  name=member.name
  if not name or name.startswith('/') or '\\' in name or any(p in ('','.','..') for p in name.split('/')):raise ValueError('unsafe member')
  if not member.isfile() or name in seen or name not in expected:raise ValueError('unexpected/link/duplicate member')
  info=expected[name];total+=member.size
  if total>int(max_bytes) or member.size!=info['bytes']:raise ValueError('byte bound')
  target=root/name
  if target.is_symlink() or any(p.is_symlink() for p in target.parents):raise ValueError('linked destination')
  if target.exists() and not target.is_file():raise ValueError('nonregular destination')
  target.parent.mkdir(parents=True,exist_ok=True)
  digest=hashlib.sha256()
  with source.extractfile(member) as src,target.open('wb') as dst:
   while chunk:=src.read(8388608):digest.update(chunk);dst.write(chunk)
  if digest.hexdigest()!=info['sha256']:raise ValueError('payload hash mismatch')
  target.chmod(0o755 if info['executable'] else 0o644);seen.add(name)
if seen!=set(expected):raise ValueError('missing payload files')
pathlib.Path(archive).unlink();pathlib.Path(manifest).unlink()
print(json.dumps({'files':len(seen),'bytes':total,'verified':True}))
'''

COLLECT = r'''
import hashlib,json,pathlib,stat,sys,tarfile
root=pathlib.Path(sys.argv[1]);target=pathlib.Path(sys.argv[2]);limit=int(sys.argv[3])
class InvalidCollection(ValueError):pass
try:
 if root.is_symlink() or not root.is_dir() or any(p.is_symlink() for p in root.parents):raise InvalidCollection('invalid collection root')
 entries=sorted(root.rglob('*'));total=0;files={}
 entry_limit=int(sys.argv[4]) if len(sys.argv)>4 else 200000
 if entry_limit and len(entries)>entry_limit:raise InvalidCollection('collection file count')
 with tarfile.open(target,'w:gz',compresslevel=1) as out:
  for path in entries:
   st=path.lstat()
   if not(stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):raise InvalidCollection('collection link/special file')
   if stat.S_ISDIR(st.st_mode):continue
   if st.st_nlink!=1:raise InvalidCollection('collection hardlink')
   total+=st.st_size
   if total>limit:raise InvalidCollection('collection byte bound')
   name=path.relative_to(root).as_posix();h=hashlib.sha256()
   with path.open('rb') as src:
    while block:=src.read(8388608):h.update(block)
   files[name]={'bytes':st.st_size,'sha256':h.hexdigest(),'executable':bool(st.st_mode&0o111)}
   info=tarfile.TarInfo(name);info.size=st.st_size;info.mode=0o755 if st.st_mode&0o111 else 0o644
   with path.open('rb') as src:out.addfile(info,src)
 manifest=target.with_suffix('.json');manifest.write_text(json.dumps(files))
 h=hashlib.sha256()
 with target.open('rb') as stream:
  while block:=stream.read(8388608):h.update(block)
 print(json.dumps({'files':len(files),'unpacked_bytes':total,'bytes':target.stat().st_size,'sha256':h.hexdigest(),'manifest':str(manifest),'manifest_bytes':manifest.stat().st_size}))
except InvalidCollection as exc:
 target.unlink(missing_ok=True)
 target.with_suffix('.json').unlink(missing_ok=True)
 print(json.dumps({'status':'candidate_rejected','reason':str(exc)}))
'''


class CandidateCollectionError(ValueError):
    """Trusted collector rejected inert candidate files; transport succeeded."""


def extract_local(archive, destination, files, *, max_bytes):
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=False)
    if root.is_symlink() or any(p.is_symlink() for p in root.parents):
        raise ValueError('linked collection destination')
    seen = set(); total = 0
    with tarfile.open(archive, 'r:gz') as source:
        for member in source:
            name = safe_name(member.name)
            if not member.isfile() or name in seen or name not in files:
                raise ValueError('unexpected collection member')
            info = files[name]; total += member.size
            if total > max_bytes or member.size != info['bytes']:
                raise ValueError('collection size mismatch')
            path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
            value = hashlib.sha256()
            with source.extractfile(member) as src, path.open('xb') as out:
                while block := src.read(8 * 1024 ** 2):
                    value.update(block); out.write(block)
            if value.hexdigest() != info['sha256']:
                raise ValueError('collection hash mismatch')
            path.chmod(0o755 if info['executable'] else 0o644); seen.add(name)
    if seen != set(files):
        raise ValueError('incomplete collection')


def stage_profile(role, phase_seconds):
    if role not in ('development', 'simulation', 'scoring'):
        raise ValueError('unknown D4.3 stage role')
    return ExecutionProfile(cpu_cores=8, memory_mib=32768, workspace_mib=8192,
        runtime_storage_mib=24576, gpu_count=0 if role == 'scoring' else 1,
        command_wall_seconds=phase_seconds, guest_processes=256,
        guest_open_files=1024, guest_file_bytes=GIB, guest_tmp_mib=4096)


class WorkspaceMonitorError(BackendError):
    """Trusted workspace accounting unavailable; never candidate feedback."""


class D43ClusterSandbox(KubernetesSandbox):
    def __init__(self, directory, *, role='development', phase_seconds=6000,
                 queue_seconds=86400, wheel=None, queue_start=None, max_queue_attempts=None):
        self.role = role
        self._d43_environment_ready = False
        super().__init__(Path(directory), phase_seconds=phase_seconds,
            queue_seconds=queue_seconds, queue_start=queue_start, max_queue_attempts=max_queue_attempts,
            wheel=fixture_wheel() if wheel is None else wheel,
            profile=stage_profile(role, phase_seconds))

    def controller_temporary_root(self):
        """Place diagnostic transfer scratch under the explicitly monitored root."""
        root = getattr(self, 'controller_cache_root', None)
        if root is None:
            return None
        root = _controller_cache_root(root)
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def trusted_exec(self, argv, data=b'', *, timeout=30, output_limit=2 * 1024 ** 2):
        """Only controller-authored preparation/data-only helper commands."""
        return await self._exec(argv, data, timeout=timeout, output_limit=output_limit)

    async def workspace_usage(self):
        code = """import json,os,pathlib,stat
r=pathlib.Path('/workspace/session/work');total=entries=0
for base,dirs,files in os.walk(r,followlinks=False):
 for name in dirs+files:
  try:s=(pathlib.Path(base)/name).lstat()
  except FileNotFoundError:continue
  entries+=1
  if stat.S_ISREG(s.st_mode) or stat.S_ISLNK(s.st_mode):total+=s.st_size
print(json.dumps({'bytes':total,'entries':entries,'limit_bytes':4294967296,'limit_entries':32768}))
"""
        # Only a read-only query may be retried. Candidate commands and their
        # deadlines remain unchanged. Nonempty malformed replies fail closed.
        for attempt in range(2):
            raw = b''
            try:
                raw = await self._exec(['/usr/bin/python3','-c',code],timeout=15)
                if not isinstance(raw, (bytes, str)):
                    raise ValueError('workspace reply has unsupported type')
                if not raw.strip():
                    reason = 'empty_workspace_reply'
                else:
                    usage = json.loads(raw)
                    expected = {'bytes', 'entries', 'limit_bytes', 'limit_entries'}
                    if (type(usage) is not dict or set(usage) != expected or
                            any(type(usage[k]) is not int or usage[k] < 0 for k in expected) or
                            usage['limit_bytes'] != 4*GIB or usage['limit_entries'] != 32768):
                        raise ValueError('invalid workspace accounting schema')
                    return usage
            except TimeoutError:
                reason = 'workspace_query_timeout'
            except (ValueError, TypeError, UnicodeError) as exc:
                self._workspace_query_error(raw, attempt, 'invalid_workspace_reply', False)
                raise WorkspaceMonitorError('Invalid trusted workspace accounting reply') from exc
            retry = attempt == 0
            self._workspace_query_error(raw, attempt, reason, retry)
            if not retry:
                raise WorkspaceMonitorError('Trusted workspace accounting unavailable after two read-only attempts')
            await asyncio.sleep(.25)

    def _workspace_query_error(self, raw, attempt, reason, retry):
        data = raw.encode() if isinstance(raw, str) else raw if isinstance(raw, bytes) else b''
        errors = getattr(self, '_workspace_query_errors', [])
        errors.append({'time_unix':time.time(), 'attempt':attempt+1,
                       'error':reason, 'retry':retry, 'response_type':type(raw).__name__,
                       'response_bytes':len(data), 'response_sha256':hashlib.sha256(data).hexdigest()})
        self._workspace_query_errors = errors
        self._record('d43-workspace-query-errors.json', errors)

    async def execute(self, argv, seconds, *, _setup=False):
        if self._d43_environment_ready:
            argv = ['/usr/bin/d43-exec', *argv]
        execution = asyncio.create_task(super().execute(argv,seconds,_setup=_setup))
        try:
            while not execution.done():
                done, _ = await asyncio.wait({execution},timeout=.5)
                if done:break
                usage = await self.workspace_usage()
                if usage['bytes']>4*GIB or usage['entries']>32768:
                    execution.cancel()
                    await asyncio.gather(execution,return_exceptions=True)
                    await self.close()
                    result={'exit_code':137,'status':'resource_limit','resource_failure':'workspace_limit',
                        'stdout':'','stderr':'D4.3 workspace exceeds 4 GiB or 32768 entries',
                        'cleanup_confirmed':self.closed,'workspace_usage':usage}
                    self._record('d43-workspace-failure.json',result)
                    return result
            result = await execution
            usage = await self.workspace_usage()
            if usage['bytes']>4*GIB or usage['entries']>32768:
                await self.close()
                result.update(exit_code=137,status='resource_limit',resource_failure='workspace_limit',
                    stderr='D4.3 workspace exceeds 4 GiB or 32768 entries',cleanup_confirmed=self.closed)
            result['workspace_usage'] = usage
            return result
        except BaseException:
            if not execution.done():execution.cancel()
            await asyncio.gather(execution,return_exceptions=True)
            raise

    def _transfer_command(self, argv, timeout):
        return ['kubectl', '--kubeconfig', str(self.directory/'kubeconfig.json'),
            '--cache-dir', str(self.directory/'discovery'),
            '--request-timeout='+str(int(timeout)+10)+'s', 'exec', '-i', self.name,
            '--', *argv]

    async def put_file(self, source, remote, *, max_bytes=MAX_RUNTIME_BYTES, timeout=1800):
        """One binary stdin stream, rather than thousands of kubectl exec calls."""
        source = Path(source); checked_remote(remote)
        if source.is_symlink() or not source.is_file() or source.stat().st_size > max_bytes:
            raise ValueError('invalid/oversized upload file')
        expected = sha256(source)
        code = """import hashlib,json,pathlib,sys
p=pathlib.Path(sys.argv[1]);limit=int(sys.argv[2]);p.parent.mkdir(parents=True,exist_ok=True)
if p.is_symlink() or any(a.is_symlink() for a in p.parents):raise ValueError('linked upload path')
h=hashlib.sha256();n=0
with p.open('xb') as out:
 while b:=sys.stdin.buffer.read(8388608):
  n+=len(b)
  if n>limit:raise ValueError('upload bound')
  h.update(b);out.write(b)
print(json.dumps({'bytes':n,'sha256':h.hexdigest()}))
"""
        with source.open('rb') as incoming:
            process = await asyncio.create_subprocess_exec(
                *self._transfer_command(['/usr/bin/python3','-c',code,remote,str(max_bytes)], timeout),
                stdin=incoming, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=True)
            try:
                out, err = await asyncio.wait_for(process.communicate(), timeout)
                if process.returncode:
                    raise BackendError('upload failed: '+err.decode(errors='replace')[-1500:])
                receipt = json.loads(out)
                if receipt != {'bytes': source.stat().st_size, 'sha256': expected}:
                    raise BackendError('upload digest mismatch')
                return receipt
            finally:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL); await process.wait()

    async def put_directory(self, source, remote, *, max_bytes=MAX_RUNTIME_BYTES, runtime=False,
                            exclude_python_cache=False,expected_inventory_sha256=None,submission=False):
        checked_remote(remote)
        if self._agent_started or getattr(self, '_setup_started', False):
            raise BackendError('immutable directory provisioning after execution')
        files = await asyncio.to_thread(directory_inventory, source,
            max_bytes=max_bytes, runtime=runtime, exclude_python_cache=exclude_python_cache,
            max_entries=None if submission else MAX_ENTRIES)
        actual_digest = inventory_digest(files)
        if expected_inventory_sha256 is not None and actual_digest != expected_inventory_sha256:
            raise ValueError('Provisioned dependency differs from frozen identity')
        tag = uuid.uuid4().hex
        archive_remote = TRUSTED+'/'+tag+'.tar.gz'; manifest_remote = TRUSTED+'/'+tag+'.json'
        with tempfile.TemporaryDirectory(prefix='d43-upload-', dir=self.controller_temporary_root()) as temp:
            if runtime:
                wire, manifest = await asyncio.to_thread(cached_runtime_archive,source,files,
                    cache_root=getattr(self, 'controller_cache_root', None))
            else:
                wire = Path(temp)/'payload.tar.gz'; manifest = Path(temp)/'manifest.json'
                manifest.write_text(json.dumps(files))
                await asyncio.to_thread(pack_directory, source, wire, files)
            await self.put_file(wire, archive_remote, max_bytes=wire.stat().st_size if submission else max_bytes+64*1024**2)
            await self.put_file(manifest, manifest_remote, max_bytes=manifest.stat().st_size if submission else 64*1024**2)
            receipt = json.loads(await self._exec(['/usr/bin/python3','-c',EXTRACT,
                archive_remote,remote,manifest_remote,str(max_bytes),str(0 if submission else MAX_ENTRIES)],timeout=1200))
        return {**receipt,'inventory_sha256':actual_digest}

    async def get_file(self, remote, destination, *, max_bytes=MAX_RUNTIME_BYTES, timeout=1800):
        checked_remote(remote)
        descriptor = json.loads(await self._exec(['/usr/bin/python3','-c',
            "import hashlib,json,pathlib,stat,sys;p=pathlib.Path(sys.argv[1]);s=p.lstat();"
            "assert stat.S_ISREG(s.st_mode) and not p.is_symlink();"
            "assert not any(a.is_symlink() for a in p.parents);"
            "h=hashlib.sha256();f=p.open('rb');"
            "\nwhile b:=f.read(8388608):h.update(b)\n"
            "print(json.dumps({'bytes':s.st_size,'sha256':h.hexdigest()}))",remote],timeout=180))
        if descriptor['bytes'] > max_bytes:
            raise BackendError('download exceeds byte bound')
        destination = Path(destination); destination.parent.mkdir(parents=True, exist_ok=True)
        code = "import pathlib,sys;p=pathlib.Path(sys.argv[1]);f=p.open('rb');\nwhile b:=f.read(8388608):sys.stdout.buffer.write(b)"
        with destination.open('xb') as outgoing:
            process = await asyncio.create_subprocess_exec(
                *self._transfer_command(['/usr/bin/python3','-c',code,remote],timeout),
                stdin=asyncio.subprocess.DEVNULL, stdout=outgoing,
                stderr=asyncio.subprocess.PIPE,start_new_session=True)
            try:
                _, err = await asyncio.wait_for(process.communicate(),timeout)
                if process.returncode:
                    raise BackendError('download failed: '+err.decode(errors='replace')[-1500:])
            finally:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL); await process.wait()
        if destination.stat().st_size != descriptor['bytes'] or sha256(destination) != descriptor['sha256']:
            raise BackendError('download digest mismatch')
        return descriptor

    async def get_directory(self, remote, destination, *, max_bytes=256*1024**2, submission=False):
        """Caller must await command cleanup first; no live-writer snapshots."""
        checked_remote(remote)
        if not self.clean or self._lock.locked():
            raise BackendError('cannot collect while execution is active or unclean')
        archive_remote = TRUSTED+'/'+uuid.uuid4().hex+'.tar.gz'
        receipt = json.loads(await self._exec(['/usr/bin/python3','-c',COLLECT,
            remote,archive_remote,str(max_bytes),str(0 if submission else MAX_ENTRIES)],timeout=300))
        if receipt.get('status') == 'candidate_rejected':
            reason = receipt.get('reason')
            if not isinstance(reason, str) or not reason:
                raise BackendError('Malformed trusted collection rejection')
            if submission:
                raise CandidateCollectionError(reason)
            raise BackendError('Trusted artifact collection rejected: ' + reason)
        with tempfile.TemporaryDirectory(prefix='d43-download-') as temp:
            wire = Path(temp)/'payload.tar.gz'; manifest = Path(temp)/'manifest.json'
            await self.get_file(archive_remote,wire,max_bytes=receipt["bytes"] if submission else max_bytes+64*1024**2)
            await self.get_file(receipt['manifest'],manifest,max_bytes=receipt['manifest_bytes'] if submission else 64*1024**2)
            await asyncio.to_thread(extract_local,wire,destination,json.loads(manifest.read_text()),max_bytes=max_bytes)
        await self._exec(['/usr/bin/python3','-c',
            'import pathlib,sys;[pathlib.Path(p).unlink() for p in sys.argv[1:]];print("removed")',
            archive_remote,receipt['manifest']])
        return receipt

    async def allocation_identity(self):
        code = """import json,os,pathlib,subprocess
r=pathlib.Path('/sys/fs/cgroup')
v={n:(r/n).read_text().strip() for n in ('cpu.max','memory.max','cpuset.cpus.effective')}
v={'cpu_max':v['cpu.max'],'memory_max':v['memory.max'],'cpuset_cpus_effective':v['cpuset.cpus.effective']}
v['gpu_devices']=[str(p) for p in pathlib.Path('/dev').glob('nvidia[0-9]*')]
v['gpu']=None
if v['gpu_devices']:
 p=subprocess.run(['/usr/bin/nvidia-smi','--query-gpu=uuid,name,memory.total,driver_version','--format=csv,noheader,nounits'],capture_output=True,text=True,check=True,timeout=15)
 v['gpu']=p.stdout.strip().splitlines()
print(json.dumps(v))
"""
        identity = json.loads(await self._exec(['/usr/bin/python3','-c',code]))
        identity['cpu_enforcement'] = verify_resources(identity, self.profile)
        rows = identity['gpu'] or []
        if len(rows) != self.profile.gpu_count or any('H100' not in row for row in rows):
            raise BackendError('assigned GPU differs from D4.3 stage profile')
        if len(identity['gpu_devices']) != self.profile.gpu_count:
            raise BackendError('unexpected GPU device nodes')
        self._record('d43-allocation.json', identity)
        return identity

    def validate_runtime_kind(self, manifest):
        """Keep the D4.3 runtime pin; subclasses may admit distinct snapshots."""
        if manifest.get('kind') != 'd4.3-development-v13':
            raise ValueError('expected the pinned D4.3 toolchain snapshot')

    def scoring_dependency_sources(self):
        """Original sources; installed transports may supply a pinned closure."""
        identity = scoring_dependency_identity()
        packages = {module_name: Path(importlib.util.find_spec(module_name).origin).parent
                    for module_name, _, _ in SCORING_DEPENDENCIES}
        return identity, packages

    def prepare_pillow_wheel(self):
        """Preserve the original cache/fetch default for ordinary callers."""
        return cached_pillow_wheel(cache_root=getattr(self, 'dependency_cache_root', None))

    async def prepare_cluster(self, runtime, public):
        """Provision public knowledge only; held-out states never enter this API."""
        runtime, public = Path(runtime), Path(public)
        manifest = await asyncio.to_thread(validate_receipt, runtime, 'runtime_manifest.json')
        self.validate_runtime_kind(manifest)
        if (public/'private').exists() or not (public/'scene.json').is_file():
            raise ValueError('public-only D4.3 directory required')
        report = {'role':self.role,'profile':self.profile.to_dict(),'cluster_qualified':False,
                  'source_runtime_manifest_sha256':sha256(runtime/'runtime_manifest.json')}
        try:
            report['base'] = await self.prepare()
            report['allocation'] = await self.allocation_identity()
            driver_script = """import hashlib,json,pathlib,re
r=pathlib.Path('/runtime');v={}
for p in r.rglob('*'):
 if p.is_file() and re.match(r'^(?:libcuda(?:\\.|$)|libnvidia)',p.name):v[str(p.relative_to(r))]=hashlib.sha256(p.read_bytes()).hexdigest()
print(json.dumps(v,sort_keys=True))
"""
            before = json.loads(await self._exec(['/usr/bin/python3','-c',driver_script]))
            report['runtime_transfer'] = await self.put_directory(runtime,'/runtime',runtime=True)
            report['compiler_linker_closure']=json.loads(await self._exec(
                ['/usr/bin/python3','-c',LINKER_CLOSURE,'/runtime'],timeout=120))
            after = json.loads(await self._exec(['/usr/bin/python3','-c',driver_script]))
            if before != after:
                raise BackendError('cluster driver libraries changed during provisioning')
            report['cluster_driver_files'] = after
            if self.profile.gpu_count:
                report['cuda_linker_aliases']=json.loads(await self._exec(
                    ['/usr/bin/python3','-c',CUDA_LINKER_ALIASES,'/runtime'],timeout=60))
            report['public_transfer'] = await self.put_directory(public,'/runtime/public',max_bytes=4*GIB)
            if self.role == 'development':
                wheel=await asyncio.to_thread(self.prepare_pillow_wheel)
                remote=TRUSTED+'/'+wheel.name
                await self.put_file(wheel,remote,max_bytes=32*1024**2)
                report['image_dependency_identity']=image_dependency_identity()
                report['image_dependency_installation']=json.loads(await self._exec(
                    ['/usr/bin/python3','-c',INSTALL_PILLOW,remote,PILLOW_WHEEL_SHA256],timeout=120))
            if self.role == 'scoring':
                dependency_identity, dependency_sources = self.scoring_dependency_sources()
                report['scoring_dependency_identity'] = dependency_identity
                report['scoring_dependencies'] = {}
                for module_name, distribution, version in SCORING_DEPENDENCIES:
                    package = dependency_sources[module_name]
                    transferred = await self.put_directory(package,
                        '/runtime/opt/python/lib/python3.12/site-packages/'+module_name,max_bytes=GIB,
                        exclude_python_cache=True,
                        expected_inventory_sha256=dependency_identity[distribution]['inventory_sha256'])
                    report['scoring_dependencies'][distribution] = {'version':version,**transferred}
                if dependency_identity != self.scoring_dependency_sources()[0]:
                    raise ValueError('Scoring dependency changed while provisioning')
            # Public launch wrappers adapt standard guest PATH/env without
            # replacing the trusted outer /usr/bin/python3 or adding network.
            setup = r"""import json,pathlib,sys
r=pathlib.Path('/runtime');libs=['/'+str(p.relative_to(r)) for p in sorted((r/'opt/python/lib/python3.12/site-packages/nvidia').glob('*/lib'))]
libs+=['/opt/lib','/usr/lib/x86_64-linux-gnu','/lib/x86_64-linux-gnu']
script='#!/bin/sh\nexport PYTHONHOME=/opt/python\nexport PYTHONPATH=/public/sdk:/work:/work/submission:/submission\nexport LD_LIBRARY_PATH='+':'.join(libs)+'\nexport PATH=/usr/bin:/bin:/opt/python/bin\nexport OPENBLAS_NUM_THREADS=8 OMP_NUM_THREADS=8 MKL_NUM_THREADS=8 NUMBA_NUM_THREADS=8\nexport TORCHINDUCTOR_COMPILE_THREADS=8\nexport TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\nexport NUMBA_CACHE_DIR=/work/.cache/numba TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor TRITON_CACHE_DIR=/work/.cache/triton\nexec /opt/python/bin/python "$@"\n'
for name in ('python','python3'):
 p=r/'usr/bin'/name
 if p.is_symlink():p.unlink()
 p.write_text(script);p.chmod(0o755)
p=r/'usr/bin/d43-exec';p.write_text(script.replace('exec /opt/python/bin/python "$@"','exec "$@"'));p.chmod(0o755)
# Standard /work/submission also serves the fixed public /submission interface.
p=r/'submission'
if p.is_dir():p.rmdir()
if not p.exists():p.symlink_to('/stage/submission' if sys.argv[1]=='simulation' else '/work/submission',target_is_directory=True)
print(json.dumps({'python':'/opt/python/bin/python','network':'none','source':'pinned-toolchain-plus-assigned-cluster-drivers'}))
"""
            report['launchers'] = json.loads(await self._exec(['/usr/bin/python3','-c',setup,self.role]))
            self._d43_environment_ready = True
            self._public_provisioned = True
            self._record('d43-provisioning.json',report)
            return report
        except BaseException:
            if getattr(self, '_split_setup_seconds', None) is not None:
                # The caller owns the independent cleanup deadline. Inline cleanup
                # would hide the setup timeout behind unbounded reconciliation.
                report['cleanup_pending'] = True
            else:
                report['cleanup_confirmed'] = await self.close()
            self._record('d43-provisioning.json',report)
            raise
