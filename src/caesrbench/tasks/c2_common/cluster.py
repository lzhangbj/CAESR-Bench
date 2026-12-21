"""Task-neutral use of the qualified nested Kubernetes boundary.

The inherited transfer/provisioning routines install the pinned general-purpose
toolchain. They do not install cloth physics or a reference simulator. Candidate
commands are always executed by KubernetesSandbox, never on the controller.
"""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import time
import uuid

from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, BackendError, BackendTransportError
from caesrbench.tasks.d4_3_cloth.cluster_backend import D43ClusterSandbox
from caesrbench.tasks.d4_2.media import media_bundle, INSTALL_MEDIA
from .contract import GIB
from .basic_tools import bundle_awk, INSTALL_AWK


D6_BASE_RECEIPT_SHA256 = "e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece"
D6_BASE_FILES_SHA256 = "2932ab641e62dffddd0e61fa3768fb47586f7dc76f5475ffea3f80610dc87bdf"


def validate_renderer_extension(manifest, base_receipt_sha256, base_files_sha256):
    """Admit only the pinned base plus an explicit renderer extension."""
    from caesrbench.runtime.probes.blender_runtime import VERSION, ARCHIVE_SHA256
    if manifest.get("base_runtime_manifest_sha256") != base_receipt_sha256:
        raise ValueError("D6 runtime base receipt differs")
    base_files = manifest.get("base_file_inventory", {})
    observed = hashlib.sha256(json.dumps(
        base_files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if not base_files or observed != base_files_sha256:
        raise ValueError("D6 runtime base inventory differs")
    files = manifest.get("files", {})
    if any(files.get(name) != digest for name, digest in base_files.items()):
        raise ValueError("D6 extension changes an inherited runtime file")
    extras = set(files)-set(base_files)
    if (not {"opt/blender/blender", "opt/blender_runner.py"} <= extras or
            any(not (name.startswith(("opt/blender/", "opt/blender_system/")) or
                     name == "opt/blender_runner.py") for name in extras)):
        raise ValueError("Unexpected D6 runtime extension")
    blender = manifest.get("blender", {})
    if blender.get("version") != VERSION or blender.get("archive_sha256") != ARCHIVE_SHA256:
        raise ValueError("D6 renderer pin differs")


USAGE = r'''
import json,os,pathlib,stat
base=pathlib.Path('/workspace/session');size=entries=0
roots=[base/'work',*base.glob('command-tmp-*'),*base.glob('query-work-*')]
for root in roots:
 for directory,dirs,files in os.walk(root,followlinks=False):
  for name in dirs+files:
   try:s=(pathlib.Path(directory)/name).lstat()
   except FileNotFoundError:continue
   if not (pathlib.Path(directory)/name).is_relative_to(base/'work'/'submission'):entries+=1
   if stat.S_ISREG(s.st_mode) or stat.S_ISLNK(s.st_mode):size+=s.st_size
print(json.dumps({'bytes':size,'entries':entries}))
'''

SERVICE_START = r'''
import json,os,pathlib,subprocess,sys
service=pathlib.Path('/workspace/session/c2-services')
env=dict(os.environ,PYTHONHOME='/runtime/opt/python',PYTHONPATH=str(service)+':/runtime/public/sdk',
 LD_LIBRARY_PATH='/runtime/opt/lib',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
rpc=pathlib.Path('/workspace/session/work/geometry')
if rpc.is_symlink():raise ValueError('Linked geometry RPC directory')
rpc.mkdir(exist_ok=True);rpc.chmod(0o777)
for name in ('request.json','response.json'):
 p=rpc/name
 if p.is_symlink() or p.exists():p.unlink()
log=open('/workspace/session/c2-service.log','ab',buffering=0)
p=subprocess.Popen(['/runtime/opt/python/bin/python',str(service/'main.py'),'--public','/runtime/public',
 '--rpc-dir',str(rpc)],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
print(json.dumps({'pid':p.pid}))
'''

SERVICE_STOP = r'''
import os,signal,sys,time
pid=int(sys.argv[1])
try:os.killpg(pid,signal.SIGTERM)
except ProcessLookupError:pass
time.sleep(.1)
try:os.killpg(pid,signal.SIGKILL)
except ProcessLookupError:pass
print('stopped')
'''

EXEC_PERSIST = r'''import json,os,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=False)
with (root/'stdout').open('wb') as out,(root/'stderr').open('wb') as err:
 result=subprocess.run(json.loads(sys.argv[2]),stdin=sys.stdin.buffer,stdout=out,stderr=err)
(root/'result.json').write_text(json.dumps({'returncode':result.returncode}))
print('persisted',flush=True)
'''

EXEC_READ = r'''import base64,hashlib,json,os,pathlib,stat,sys
root=pathlib.Path(sys.argv[1]);name=sys.argv[2];offset=int(sys.argv[3]);limit=int(sys.argv[4])
fd=os.open(root/name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
with os.fdopen(fd,'rb') as stream:
 info=os.fstat(stream.fileno())
 if not stat.S_ISREG(info.st_mode) or info.st_size>limit:raise ValueError('Trusted response bound')
 stream.seek(offset);data=stream.read(65536)
print(json.dumps({'size':info.st_size,'data':base64.b64encode(data).decode(),'sha256':hashlib.sha256(data).hexdigest()}),flush=True)
'''


class C2ClusterSandbox(D43ClusterSandbox):
    def validate_runtime_kind(self, manifest):
        if manifest.get("kind") == "d6-material-process-runtime":
            validate_renderer_extension(
                manifest, D6_BASE_RECEIPT_SHA256, D6_BASE_FILES_SHA256)
        else:
            super().validate_runtime_kind(manifest)

    def __init__(self, directory, *, role, resources, phase_seconds=None, queue_seconds=86400,
                 queue_start=None, max_queue_attempts=None):
        seconds = resources['seconds'] if phase_seconds is None else phase_seconds
        if not 0 < seconds <= resources['seconds']:
            raise ValueError('Requested phase budget exceeds declared task limit')
        super().__init__(directory, role=role, phase_seconds=seconds, queue_seconds=queue_seconds,
                         queue_start=queue_start, max_queue_attempts=max_queue_attempts)
        self.profile = ExecutionProfile(cpu_cores=resources['cpu'],
            memory_mib=resources['ram_gib'] * 1024, gpu_count=resources['gpu'],
            workspace_mib=resources['storage_gib'] * 1024, workspace_medium='Disk',
            runtime_storage_mib=24 * 1024, command_wall_seconds=seconds,
            guest_processes=256, guest_open_files=1024, guest_file_bytes=max(5, resources['storage_gib']) * GIB,
            guest_tmp_mib=0, guest_shm_mib=256)
        self._service_ready = False

    async def _exec(self, command, data=b'', timeout=30, *, output_limit=2*1024**2):
        """Persist trusted command output; only replay bounded, read-only reads.

        Candidate execution remains in the existing worker/supervisor. This
        wrapper protects its control channel and preparation commands equally.
        """
        root = '/workspace/c2-transport/' + uuid.uuid4().hex
        raw_exec = super()._exec
        await raw_exec(['/usr/bin/python3', '-c', EXEC_PERSIST, root, json.dumps(command)],
                       data, timeout, output_limit=4096)
        async def read_file(name, limit):
            chunks = []
            offset = 0
            while True:
                for attempt in range(3):
                    raw = await raw_exec(['/usr/bin/python3', '-c', EXEC_READ,
                                          root, name, str(offset), str(limit)],
                                         timeout=30, output_limit=100000)
                    try:
                        packet = json.loads(raw)
                        block = base64.b64decode(packet['data'], validate=True)
                        if (type(packet['size']) is not int or not 0 <= packet['size'] <= limit or
                            hashlib.sha256(block).hexdigest() != packet['sha256'] or
                            len(block) != min(65536, packet['size'] - offset)):
                            raise ValueError('Invalid durable response chunk')
                        break
                    except (ValueError, KeyError, TypeError):
                        self._record('c2-transport-retry.json', dict(file=name, offset=offset,
                            attempt=attempt+1, bytes=len(raw), command_replayed=False))
                        if attempt == 2:
                            raise BackendTransportError('Invalid persisted trusted response')
                        await asyncio.sleep(.2)
                chunks.append(block)
                offset += len(block)
                if offset == packet['size']:
                    return b''.join(chunks)
        try:
            result = json.loads(await read_file('result.json', 1024))
            out = await read_file('stdout', output_limit)
            err = await read_file('stderr', output_limit)
            if result['returncode']:
                raise BackendTransportError('Trusted command failed: ' + err.decode(errors='replace')[-2000:])
            return out
        finally:
            await raw_exec(['/usr/bin/python3', '-c',
                'import shutil,sys;shutil.rmtree(sys.argv[1])', root], timeout=30)

    async def put_file(self, source, remote, **kwargs):
        # The inherited upload streams a potentially multi-GiB file and does not
        # use _exec. A lost ACK must not trigger a second exclusive-create write.
        try:
            return await super().put_file(source, remote, **kwargs)
        except json.JSONDecodeError as exc:
            from caesrbench.tasks.d4_1_rigid_collision.package import digest
            limit = kwargs.get('max_bytes', 16*GIB)
            code = """import hashlib,json,os,pathlib,stat,sys
p=pathlib.Path(sys.argv[1]);limit=int(sys.argv[2])
if any(a.is_symlink() for a in p.parents):raise ValueError('Linked upload ancestor')
fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
with os.fdopen(fd,'rb') as f:
 s=os.fstat(f.fileno())
 if not stat.S_ISREG(s.st_mode) or s.st_size>limit:raise ValueError('Invalid upload')
 h=hashlib.sha256()
 while b:=f.read(8388608):h.update(b)
print(json.dumps({'bytes':s.st_size,'sha256':h.hexdigest()}))
"""
            raw = await self._exec(['/usr/bin/python3', '-c', code, remote, str(limit)], timeout=180)
            receipt = json.loads(raw)
            expected = dict(bytes=Path(source).stat().st_size,
                            sha256=await asyncio.to_thread(digest, source))
            if receipt != expected:
                raise BackendTransportError('Upload ACK lost and content differs') from exc
            self._record('c2-upload-ack-recovered.json', dict(remote=remote,
                receipt=receipt, upload_replayed=False, readonly_verification=True))
            return receipt

    async def prepare_cluster(self, runtime, public, *, services=None):
        # Only the trusted runtime root may be a release alias. Nested runtime
        # links and agent submission links remain subject to strict validation.
        runtime = Path(runtime).resolve(strict=True)
        report = await super().prepare_cluster(runtime, public)
        cores = self.profile.cpu_cores
        # Preserve the validated launch environment; adjust only declared thread
        # defaults and add offline decoder tools to the development stage.
        patch = """import pathlib,sys
root=pathlib.Path('/runtime/usr/bin')
for name in ('python','python3','d43-exec'):
 p=root/name;s=p.read_text()
 for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMBA_NUM_THREADS','TORCHINDUCTOR_COMPILE_THREADS'):
  s=s.replace(key+'=8',key+'='+sys.argv[1])
 p.write_text(s)
print('configured')
"""
        await self.trusted_exec(['/usr/bin/python3', '-c', patch, str(cores)])
        # Available in development and simulation so submissions may rely on the
        # same commands. The private loader cannot replace numerical libraries.
        with tempfile.TemporaryDirectory(prefix='c2-tools-') as temp:
            bundle = Path(temp) / 'bundle'
            report['basic_tools_inventory'] = await asyncio.to_thread(bundle_awk, bundle)
            await self.put_directory(bundle, '/runtime/opt/c2-tools', max_bytes=32 * 1024**2)
        report['basic_tools'] = json.loads(await self.trusted_exec(
            ['/usr/bin/python3', '-c', INSTALL_AWK]))
        if self.role in ('development', 'simulation'):
            with tempfile.TemporaryDirectory(prefix='c2-media-') as temp:
                bundle = Path(temp) / 'bundle'
                bundle.mkdir()
                report['decoder'] = await asyncio.to_thread(media_bundle, bundle)
                await self.put_directory(bundle, '/runtime/opt/d42-media', max_bytes=512 * 1024**2)
            await self.trusted_exec(['/usr/bin/python3', '-c', INSTALL_MEDIA])
        if services is not None:
            if self.role == 'scoring':
                raise ValueError('No geometry service in private scoring')
            report['services'] = await self.put_directory(services, '/workspace/session/c2-services', max_bytes=GIB)
            self._service_ready = True
        report['storage_enforcement'] = 'work + command tmp monitored; Kubernetes disk eviction limit, not hard filesystem quota'
        report['cluster_qualified'] = False
        self._record('c2-provisioning.json', report)
        return report

    async def workspace_usage(self):
        # This query is read-only. A transient transport timeout must not cancel
        # an otherwise healthy long-running simulation/render. Retry only this
        # observation, never the candidate command, and fail closed if exhausted.
        for attempt in range(3):
            try:
                raw = await self.trusted_exec(['/usr/bin/python3', '-c', USAGE], timeout=15)
                break
            except (TimeoutError, BackendTransportError, ConnectionError, OSError) as exc:
                self._record('workspace-query-retry.json', dict(attempt=attempt+1,
                    error_type=type(exc).__name__, command_replayed=False,
                    resource_limit_unchanged=True))
                if attempt == 2:
                    raise
                await asyncio.sleep(.2)
        value = json.loads(raw)
        if set(value) != {'bytes', 'entries'} or any(type(v) is not int or v < 0 for v in value.values()):
            raise BackendError('Invalid workspace accounting response')
        return value

    async def execute(self, argv, seconds, *, _setup=False):
        began = time.monotonic()
        service = None
        execution = None
        try:
            if self._service_ready:
                service = json.loads(await self.trusted_exec(['/usr/bin/python3', '-c', SERVICE_START]))
            remaining = seconds - (time.monotonic() - began)
            if remaining <= 0:
                raise TimeoutError('Command budget exhausted during support startup')
            if self._d43_environment_ready:
                argv = ['/usr/bin/d43-exec', *argv]
            execution = asyncio.create_task(KubernetesSandbox.execute(self, argv, remaining, _setup=_setup))
            exceeded = None
            while not execution.done():
                done, _ = await asyncio.wait({execution}, timeout=2)
                if done:
                    break
                usage = await self.workspace_usage()
                if usage['bytes'] > self.profile.workspace_mib * 1024**2 or usage['entries'] > 200000:
                    exceeded = usage
                    execution.cancel()
                    await asyncio.gather(execution, return_exceptions=True)
                    break
            if exceeded is None:
                result = await execution
                usage = await self.workspace_usage()
                if usage['bytes'] > self.profile.workspace_mib * 1024**2 or usage['entries'] > 200000:
                    exceeded = usage
                result['workspace_usage'] = usage
            if exceeded is not None:
                clean = await self.close()
                return dict(exit_code=137, status='resource_limit', resource_failure='workspace_limit',
                    stdout='', stderr='Task scratch storage limit exceeded', cleanup_confirmed=clean,
                    workspace_usage=exceeded)
            return result
        finally:
            if execution is not None and not execution.done():
                execution.cancel()
                await asyncio.gather(execution, return_exceptions=True)
            if service is not None and not self.closed:
                try:
                    await self.trusted_exec(['/usr/bin/python3', '-c', SERVICE_STOP, str(service['pid'])])
                except BaseException:
                    self.clean = False
                    await self.close()
                    raise
