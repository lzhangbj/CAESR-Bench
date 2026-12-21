"""Task-neutral use of the qualified nested Kubernetes boundary.

The inherited transfer/provisioning routines install the pinned general-purpose
toolchain. They do not install cloth physics or a reference simulator. Candidate
commands are always executed by KubernetesSandbox, never on the controller.
"""
import asyncio
import base64
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time
import uuid

from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, BackendError, BackendTransportError
from caesrbench.tasks.d4_3_cloth.cluster_backend import D43ClusterSandbox
from caesrbench.tasks.d4_2.media import media_bundle, INSTALL_MEDIA
from .contract import GIB
from . import workspace_monitor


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
temporary=root/'result.tmp'
temporary.write_text(json.dumps({'returncode':result.returncode}))
temporary.replace(root/'result.json')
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
    MONITOR_ATTEMPT_SECONDS = 3
    MONITOR_RECOVERY_SECONDS = 10
    MONITOR_GRACE_SECONDS = 45
    MONITOR_MAX_AGE_SECONDS = 15
    MONITOR_POLL_SECONDS = 2

    def validate_runtime_kind(self, manifest):
        # This admits provisioning for qualification, not qualification itself.
        # The full file receipt is validated by prepare_cluster and bound into
        # the later rehearsal identity; never relabel an extended runtime as D4.3.
        if manifest.get('kind') == 'd60-basin-v3-cupy-runtime':
            if (manifest.get('cupy') != '13.6.0' or
                    manifest.get('fastrlock') != '0.8.3' or
                    manifest.get('gpu_enabled') is not True):
                raise ValueError('Unexpected C2 CuPy runtime dependencies')
            return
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
        self.flexible_resources = resources.get('flexible_resources', False)

    async def _exec(self, command, data=b'', timeout=30, *, output_limit=2*1024**2):
        """Persist trusted command output; only replay bounded, read-only reads.

        Candidate execution remains in the existing worker/supervisor. This
        wrapper protects its control channel and preparation commands equally.
        """
        root = '/workspace/c2-transport/' + uuid.uuid4().hex
        raw_exec = super()._exec
        launch_error = None
        try:
            await raw_exec(['/usr/bin/python3', '-c', EXEC_PERSIST, root, json.dumps(command)],
                           data, timeout, output_limit=4096)
        except (BackendTransportError, TimeoutError, ConnectionError, OSError) as exc:
            # The command may have completed. Recover its receipt, never replay it.
            launch_error = exc
            self._record('c2-launch-ack-lost.json', dict(root=root,
                error_type=type(exc).__name__, command_replayed=False))
        async def read_file(name, limit):
            chunks = []
            offset = 0
            while True:
                for attempt in range(3):
                    raw = b''
                    try:
                        raw = await raw_exec(['/usr/bin/python3', '-c', EXEC_READ,
                                              root, name, str(offset), str(limit)],
                                             timeout=30, output_limit=100000)
                        packet = json.loads(raw)
                        block = base64.b64decode(packet['data'], validate=True)
                        if (type(packet['size']) is not int or not 0 <= packet['size'] <= limit or
                            hashlib.sha256(block).hexdigest() != packet['sha256'] or
                            len(block) != min(65536, packet['size'] - offset)):
                            raise ValueError('Invalid durable response chunk')
                        break
                    except (ValueError, KeyError, TypeError, BackendTransportError, TimeoutError, OSError):
                        self._record('c2-transport-retry.json', dict(file=name, offset=offset,
                            attempt=attempt+1, bytes=len(raw), command_replayed=False))
                        if attempt == 2:
                            raise BackendTransportError('Invalid persisted trusted response')
                        await asyncio.sleep(.2)
                chunks.append(block)
                offset += len(block)
                if offset == packet['size']:
                    return b''.join(chunks)
        completed = False
        try:
            result = json.loads(await read_file('result.json', 1024))
            out = await read_file('stdout', output_limit)
            err = await read_file('stderr', output_limit)
            completed = True
            if result['returncode']:
                raise BackendTransportError('Trusted command failed: ' + err.decode(errors='replace')[-2000:])
            if launch_error is not None:
                self._record('c2-launch-ack-recovered.json', dict(root=root, command_replayed=False))
            return out
        finally:
            # A still-running/uncertain command owns its directory until Pod cleanup.
            # Cleanup errors must not discard a successful result or mask its error.
            if completed:
                try:
                    await raw_exec(['/usr/bin/python3', '-c',
                        'import shutil,sys;shutil.rmtree(sys.argv[1])', root], timeout=3)
                except (BackendTransportError, TimeoutError, ConnectionError, OSError) as exc:
                    self._record('c2-transport-cleanup-deferred.json', dict(root=root,
                        error_type=type(exc).__name__, cleanup='pod teardown', command_replayed=False))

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

    async def prepare_cluster(self, runtime, public, *, services=None,
                              setup_seconds=None, training_pool=False):
        """Optional split queue/setup; the setup deadline covers every provisioner."""
        if setup_seconds is not None:
            if type(setup_seconds) not in (int, float) or not math.isfinite(setup_seconds) or not 0 < setup_seconds <= 86400:
                raise ValueError('setup_seconds must be positive and at most 86400')
            if type(training_pool) is not bool:
                raise ValueError('training_pool must be boolean')
            if self.setup_deadline is None:
                await self.prepare_allocation(setup_seconds=setup_seconds, training_pool=training_pool)
            elif (setup_seconds != self._split_setup_seconds or
                  (training_pool and not self._training_pool)):
                raise BackendError('allocated setup budget or placement cannot change')
        elif training_pool:
            raise ValueError('training_pool requires explicit setup_seconds')
        return await self.supervise_setup(lambda: self._prepare_cluster(runtime, public, services=services))

    def prepare_media_bundle(self, directory):
        """Default original decoder closure; typed owners may supply pinned bytes."""
        return media_bundle(directory)

    async def _prepare_cluster(self, runtime, public, *, services=None):
        # Runtime roots are selected by the trusted launcher and may be release
        # aliases. Resolve only this root; the inherited receipt check still
        # rejects links inside it. Submission/public transfer rules stay strict.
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
        if self.role == 'development':
            with tempfile.TemporaryDirectory(prefix='c2-media-', dir=self.controller_temporary_root()) as temp:
                bundle = Path(temp) / 'bundle'
                bundle.mkdir()
                report['decoder'] = await asyncio.to_thread(self.prepare_media_bundle, bundle)
                await self.put_directory(bundle, '/runtime/opt/d42-media', max_bytes=512 * 1024**2)
            await self.trusted_exec(['/usr/bin/python3', '-c', INSTALL_MEDIA])
        if services is not None:
            if self.role == 'scoring':
                raise ValueError('No geometry service in private scoring')
            report['services'] = await self.put_directory(services, '/workspace/session/c2-services', max_bytes=GIB)
            self._service_ready = True
        await self._start_workspace_monitor()
        report['workspace_monitor'] = dict(kind='pod-local', sample_interval_seconds=2,
            transport_grace_seconds=self.MONITOR_GRACE_SECONDS, hard_quota=False)
        report['storage_enforcement'] = 'work + command tmp monitored; Kubernetes disk eviction limit, not hard filesystem quota'
        report['cluster_qualified'] = False
        self._record('c2-provisioning.json', report)
        return report

    async def _start_workspace_monitor(self):
        self._monitor_root = '/workspace/session/c2-monitor/' + uuid.uuid4().hex
        await self.put_file(Path(workspace_monitor.__file__), self._monitor_root + '/monitor.py')
        # Idempotent daemon start: its flock prevents duplicate scanners after lost ACKs.
        for attempt in range(3):
            try:
                await asyncio.wait_for(super()._exec(['/usr/bin/python3', '-c', workspace_monitor.START,
                    self._monitor_root, 'full' if self.flexible_resources else 'legacy',
                    str(self.profile.workspace_mib * 1024**2)], timeout=3), 3)
                break
            except (BackendTransportError, TimeoutError, ConnectionError, OSError):
                if attempt == 2:
                    raise

    async def _monitor_read(self, barrier, timeout):
        return await super()._exec(['/usr/bin/python3', '-c', workspace_monitor.READ,
            self._monitor_root, barrier], timeout=timeout, output_limit=16384)

    async def workspace_usage(self, *, barrier=''):
        """Read a trusted local sample; transient failures never become zero usage."""
        identifier = 'workspace-' + uuid.uuid4().hex
        began = time.monotonic()
        failures = []
        for attempt in range(3):
            remaining = self.MONITOR_RECOVERY_SECONDS - (time.monotonic() - began)
            timeout = min(self.MONITOR_ATTEMPT_SECONDS, remaining)
            try:
                if timeout <= 0:
                    raise TimeoutError('workspace monitor recovery budget exhausted')
                raw = await asyncio.wait_for(self._monitor_read(barrier, timeout), timeout)
                try:
                    packet = json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    raise BackendTransportError('Invalid or truncated workspace monitor transport response') from exc
                try:
                    sample = packet['sample']
                    now, required = packet['now'], packet['required']
                    if not isinstance(sample, dict) or any(type(v) not in (int, float) or
                            not math.isfinite(v) for v in (now, required)):
                        raise ValueError('Invalid monitor envelope')
                except (ValueError, KeyError, TypeError) as exc:
                    raise BackendError('Invalid workspace accounting response') from exc
                if not sample:
                    raise BackendTransportError('workspace monitor warming up')
                if 'error_type' in sample and not sample.get('exceeded'):
                    raise BackendTransportError('workspace scan failed: ' + str(sample['error_type']))
                try:
                    start, finish = sample['scan_started'], sample['scan_finished']
                    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, finish)):
                        raise ValueError('Invalid sample time')
                    if not 0 <= start <= finish <= now:
                        raise ValueError('Invalid sample chronology')
                    if type(sample['sequence']) is not int or sample['sequence'] < 1:
                        raise ValueError('Invalid sample sequence')
                    value = sample.get('exceeded') or sample['usage']
                    if set(value) != {'bytes', 'entries'} or any(type(v) is not int or v < 0 for v in value.values()):
                        raise ValueError('Invalid usage')
                except (ValueError, KeyError, TypeError) as exc:
                    raise BackendError('Invalid workspace accounting response') from exc
                # A sticky exceeded receipt remains authoritative even if stale.
                if not sample.get('exceeded') and (now-start > self.MONITOR_MAX_AGE_SECONDS or start < required):
                    raise BackendTransportError('workspace sample stale or final scan pending')
                self._record('workspace-last-success.json', dict(usage=value,
                    scan_seconds=finish-start, sample_age_seconds=now-finish,
                    round_trip_seconds=time.monotonic()-began, time_utc=time.time(),
                    sequence=sample['sequence'], final_barrier=bool(barrier)))
                if failures:
                    self._record(identifier + '.json', dict(attempts=attempt+1, recovered=True,
                        failures=failures, guest_command_replayed=False, deadline_extended=False))
                return value
            except (BackendTransportError, TimeoutError, ConnectionError, OSError) as exc:
                failures.append(dict(error_type=type(exc).__name__, error=str(exc)[:1000],
                    elapsed_seconds=time.monotonic()-began, attempt_timeout_seconds=timeout))
                if attempt < 2:
                    await asyncio.sleep(.2 * (attempt+1))
        self._record(identifier + '.json', dict(attempts=len(failures), recovered=False,
            failures=failures, guest_command_replayed=False, deadline_extended=False))
        raise BackendTransportError('workspace monitor unavailable after bounded recovery')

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
            unavailable_since = None
            async def usage_or_grace(barrier=''):
                nonlocal unavailable_since
                if unavailable_since is None:
                    unavailable_since = time.monotonic()
                try:
                    # Enforce the grace even across a probe that starts near its end.
                    left = self.MONITOR_GRACE_SECONDS - (time.monotonic()-unavailable_since)
                    usage = await asyncio.wait_for(self.workspace_usage(barrier=barrier), max(.001, left))
                    unavailable_since = None
                    return usage
                except (BackendTransportError, TimeoutError, ConnectionError, OSError) as exc:
                    elapsed = time.monotonic()-unavailable_since
                    self._record('workspace-monitor-degraded.json', dict(elapsed_seconds=elapsed,
                        error_type=type(exc).__name__, error=str(exc)[:1000],
                        guest_command_replayed=False, deadline_extended=False))
                    if elapsed >= self.MONITOR_GRACE_SECONDS:
                        try:
                            await asyncio.wait_for(self._command_diagnostics('workspace-monitor', exc), 5)
                        except Exception:
                            pass
                        raise BackendTransportError('workspace monitor unavailable beyond grace') from exc
                    return None
            while not execution.done():
                done, _ = await asyncio.wait({execution}, timeout=self.MONITOR_POLL_SECONDS)
                if done:
                    break
                usage = await usage_or_grace()
                if usage is None:
                    continue
                if usage['bytes'] > self.profile.workspace_mib * 1024**2 or (not self.flexible_resources and usage['entries'] > 200000):
                    exceeded = usage
                    execution.cancel()
                    await asyncio.gather(execution, return_exceptions=True)
                    break
            if exceeded is None:
                result = await execution
                # Keep the completed result; do not re-execute the command while
                # awaiting a post-completion sample. Outer stage cancellation wins.
                barrier = uuid.uuid4().hex
                usage = await usage_or_grace(barrier)
                while usage is None:
                    await asyncio.sleep(.2)
                    usage = await usage_or_grace(barrier)
                if usage['bytes'] > self.profile.workspace_mib * 1024**2 or (not self.flexible_resources and usage['entries'] > 200000):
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
