"""Curated offline Bubblewrap runtime and bounded persistent submission runner.

No /proc mount, host directories, physics engine or network are exposed. A public
geometry-only Unix socket is the sole extra capability. Never fall back to host
execution if namespace setup fails. Linux-specific qualification candidate.
"""
import hashlib
import ctypes
import errno
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time

from .state import read_json, write_json


# A single untrusted process is deliberate: hard per-process limits then also
# bound all untrusted computation. The trusted geometry service is separate.
RESOURCE_BUDGET = dict(memory_bytes=4294967296, cpu_seconds=300,
                       scratch_bytes=268435456, scratch_inodes=4096,
                       file_bytes=67108864, open_files=64, processes=1,
                       threads=1, wall_seconds=300, output_bytes=1048576)

PERSISTENT_WORKSPACE_BYTES = 1024**3
PERSISTENT_WORKSPACE_ENTRIES = 4096

RESOURCE_PROFILE = dict(
    name='offline-single-process-tmpfs-v1',
    **RESOURCE_BUDGET,
    persistent_workspace_bytes=PERSISTENT_WORKSPACE_BYTES,
    persistent_workspace_entries=PERSISTENT_WORKSPACE_ENTRIES,
    submission_bytes=PERSISTENT_WORKSPACE_BYTES,
    scratch='shared /work and /tmp; kernel tmpfs byte and inode quotas; disposable',
    enforcement='seccomp denies processes, threads, namespace/mount creation; hard RLIMIT_AS/CPU/FSIZE/NOFILE',
    geometry_queries_per_case=20000, geometry_request_bytes=65536,
    rpc_response_bytes=1048576, json_max_nesting=64, development_combined_output_bytes=1048576,
    rollout_stderr_file_bytes=67108864, rollout_stderr_return_bytes=8192,
    development_source_bytes=65536, rpc_response_timeout_seconds=120,
    helper_accounting='Trusted fixed-scene geometry helper is outside submission address-space/CPU limits; '
                      'its latency counts against the case wall deadline; fixed geometry, bounded request size '
                      'and query count; no arbitrary assets or stepping.',
    cgroup='Host cgroup hierarchy read-only; no cgroup enforcement claimed',
    workspace='Controller file tools edit persistent sources; executed code reads /submission and writes only disposable scratch',
)


def _seccomp_file():
    """Build a kernel-enforced no-process/thread/no-new-mount filter."""
    lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError('Cannot create required seccomp policy')
    stream = tempfile.TemporaryFile()
    try:
        for name in ('clone', 'clone3', 'fork', 'vfork', 'unshare', 'setns',
                     'mount', 'umount2', 'fsopen', 'fsconfig', 'fsmount',
                     'move_mount', 'open_tree', 'mount_setattr'):
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and lib.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, number, 0):
                raise RuntimeError('Cannot install required syscall restriction: ' + name)
        if lib.seccomp_export_bpf(ctx, stream.fileno()):
            raise RuntimeError('Cannot export required seccomp policy')
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
    finally:
        lib.seccomp_release(ctx)


def _limited_command(command, work, seccomp_fd, *, cpu_seconds=300):
    """Mount bounded scratch in an outer private namespace, then launch bwrap.

    This works on hosts without writable cgroups. Mount size and inode limits
    are enforced by tmpfs, not polling. No fallback to an unbounded bind exists.
    """
    unshare = shutil.which('unshare')
    if not unshare:
        raise RuntimeError('unshare is required for hard scratch quotas')
    command = command[:1] + ['--seccomp', str(seccomp_fd)] + command[1:]
    launcher = (
        "import ctypes,os,resource; "
        "c=ctypes.CDLL(None,use_errno=True); "
        "c.mount.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_char_p,ctypes.c_ulong,ctypes.c_char_p]; "
        "r=c.mount(b'tmpfs'," + repr(os.fsencode(work)) + ",b'tmpfs',6,b'size=268435456,nr_inodes=4096'); "
        "assert r==0, ('required bounded tmpfs failed',ctypes.get_errno()); "
        "resource.setrlimit(resource.RLIMIT_CORE,(0,0)); "
        "resource.setrlimit(resource.RLIMIT_AS,(4294967296,4294967296)); "
        "resource.setrlimit(resource.RLIMIT_FSIZE,(67108864,67108864)); "
        "resource.setrlimit(resource.RLIMIT_NOFILE,(64,64)); "
        "resource.setrlimit(resource.RLIMIT_CPU,(" + str(cpu_seconds) + "," + str(cpu_seconds) + ")); "
        "os.execv(" + repr(command[0]) + "," + repr(command) + ")")
    return [unshare, '-Urnm', sys.executable, '-c', launcher]


def _stop_process(process):
    # Kill the entire outer namespace supervisor group; namespace teardown also
    # destroys processes even if they changed session. Fork is denied anyway.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=10)


def clean_env():
    return {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'}


def build_runtime(destination):
    """Snapshot interpreter, stdlib, NumPy/SciPy and their ELF dependencies only."""
    root = Path(destination).resolve()
    if root.exists():
        raise FileExistsError('Runtime builds require a fresh destination')
    python_root = root / 'opt/python'
    version = f'python{sys.version_info.major}.{sys.version_info.minor}'
    stdlib = Path(sysconfig.get_path('stdlib'))
    library = python_root / 'lib' / version
    shutil.copytree(stdlib, library, ignore=shutil.ignore_patterns('site-packages', '__pycache__', 'test', 'tests', 'idlelib', 'tkinter'))
    (python_root / 'bin').mkdir(parents=True)
    shutil.copyfile(sys.executable, python_root / 'bin/python')
    (python_root / 'bin/python').chmod(0o755)
    site = library / 'site-packages'; site.mkdir()
    import numpy, scipy
    for module in (numpy, scipy):
        src = Path(module.__file__).parent
        shutil.copytree(src, site / src.name, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        libs = src.with_name(src.name + '.libs')
        if libs.exists():
            shutil.copytree(libs, site / libs.name)
    # Preserve compiled dependency basenames in one explicit loader search path.
    dependencies = set()
    binary_paths = [Path(sys.executable), *stdlib.joinpath('lib-dynload').glob('*.so')]
    binary_paths += list(Path(numpy.__file__).parent.rglob('*.so')) + list(Path(scipy.__file__).parent.rglob('*.so'))
    for binary in binary_paths:
        result = subprocess.run(['/usr/bin/ldd', str(binary)], capture_output=True, text=True, env=clean_env(), timeout=10)
        for path in re.findall(r'(?:=>\s+|^\s*)(/[^\s]+)', result.stdout, flags=re.M):
            p = Path(path)
            if p.is_file():
                dependencies.add(p)
    loader = root / 'opt/lib'; loader.mkdir(parents=True)
    selected = {}
    for dep in sorted(dependencies):
        # The interpreter's distribution supplies the newest compatible C++/GCC
        # runtime. Record the selection instead of copying arbitrary ldd order.
        if dep.name not in selected or dep.is_relative_to(Path(sys.prefix)):
            selected[dep.name] = dep
    for dep in selected.values():
        target = loader / dep.name
        shutil.copyfile(dep, target)
        if dep.name.startswith('ld-linux'):
            dst = root / 'lib64' / dep.name
            dst.parent.mkdir(exist_ok=True); shutil.copyfile(dep, dst)
            dst.chmod(0o755)
    # Mount targets exist in the immutable root; writable areas are tmpfs or
    # separate per-run directories. There is no shell, pip or external compiler.
    for name in ('dev', 'tmp', 'work', 'public', 'submission', 'rpc'):
        (root / name).mkdir()
    manifest = dict(python=sys.version, numpy=numpy.__version__, scipy=scipy.__version__,
                    allowed_packages=['numpy', 'scipy'], shared_library_sources={k: str(v) for k,v in selected.items()}, files={str(p.relative_to(root)):
                    hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*')) if p.is_file()})
    write_json(root / 'runtime_manifest.json', manifest)
    return manifest


def sandbox_command(root, public, submission, rpc, work, command):
    if not isinstance(command, list) or not command or command[0] != '/opt/python/bin/python':
        raise ValueError('Submission command must use the curated Python interpreter')
    if any(not isinstance(a, str) or '\0' in a for a in command):
        raise ValueError('Invalid command arguments')
    executable = shutil.which('bwrap')
    if not executable:
        raise RuntimeError('Bubblewrap unavailable; refusing host execution')
    return [executable, '--die-with-parent', '--new-session', '--unshare-all', '--cap-drop', 'ALL',
            '--clearenv', '--ro-bind', str(Path(root).resolve()), '/', '--dev', '/dev', '--remount-ro', '/dev',
            '--bind', str(Path(work).resolve()), '/tmp',
            '--ro-bind', str(Path(public).resolve()), '/public',
            '--ro-bind', str(Path(submission).resolve()), '/submission',
            '--ro-bind', str(Path(rpc).resolve()), '/rpc', '--bind', str(Path(work).resolve()), '/work',
            '--chdir', '/work', '--setenv', 'PYTHONHOME', '/opt/python',
            '--setenv', 'LD_LIBRARY_PATH', '/opt/lib', '--setenv', 'PYTHONPATH', '/public/sdk:/submission',
            '--setenv', 'OPENBLAS_NUM_THREADS', '1', '--setenv', 'OMP_NUM_THREADS', '1',
            '--setenv', 'PYTHONDONTWRITEBYTECODE', '1', '--setenv', 'HOME', '/work', *command]


class ContactServer:
    def __init__(self, scene, assets, directory):
        from .contact_service import GeometryService
        self.service = GeometryService(scene, assets)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(Path(directory) / 'contacts.sock'))
        self.socket.listen(1); self.socket.settimeout(.2)
        self.stop = threading.Event()
        self.connection = None
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        from .contact_service import MAX_REQUEST_BYTES
        try:
            while not self.stop.is_set():
                try:
                    self.connection, _ = self.socket.accept()
                    break
                except socket.timeout:
                    pass
            if self.connection is None:
                return
            with self.connection, self.connection.makefile('rwb') as stream:
                while not self.stop.is_set():
                    line = stream.readline(MAX_REQUEST_BYTES+1)
                    if not line or len(line) > MAX_REQUEST_BYTES:
                        break
                    request = None
                    try:
                        request = decode_submission_json(line)
                        response = self.service.dispatch(request)
                    except (ValueError, TypeError, KeyError) as e:
                        response = dict(query_id=request.get('query_id') if isinstance(request, dict) else None,
                                        status='error', error=str(e))
                    stream.write(json.dumps(response, allow_nan=False).encode()+b'\n'); stream.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def close(self):
        self.stop.set()
        if self.connection:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.socket.close(); self.thread.join(timeout=10)
        if self.thread.is_alive():
            raise RuntimeError('Contact service did not stop')
        self.service.close()


def decode_submission_json(raw):
    """Reject ambiguous or nonrepresentable untrusted JSON before persistence."""
    def invalid_constant(value):
        raise ValueError('Nonfinite JSON number: ' + value)
    def floating(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError('Nonfinite JSON number')
        return result
    def integer(value):
        result = int(value)
        try:
            if not math.isfinite(float(result)):
                raise ValueError('JSON integer outside finite numeric range')
        except OverflowError as exc:
            raise ValueError('JSON integer outside finite numeric range') from exc
        return result
    def unique_object(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON object key')
            result[key] = value
        return result
    # Bound depth before the native decoder, independently of host recursion
    # settings. Brackets in JSON strings do not count as structural nesting.
    text = raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else raw
    if not isinstance(text, str):
        raise ValueError('JSON payload must be text or bytes')
    depth = 0
    quoted = escaped = False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == '\\':
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in '[{':
            depth += 1
            if depth > 64:
                raise ValueError('JSON nesting exceeds supported depth')
        elif character in ']}':
            depth -= 1
    try:
        return json.loads(text, parse_constant=invalid_constant, parse_float=floating,
                          parse_int=integer, object_pairs_hook=unique_object)
    except RecursionError as exc:
        raise ValueError('JSON nesting exceeds supported depth') from exc


class RPC:
    def __init__(self, process, deadline, response_timeout=120, max_bytes=1048576):
        self.process, self.deadline = process, deadline
        self.response_timeout, self.max_bytes = response_timeout, max_bytes
        self.sequence = 0
        self.buffer = bytearray()
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)

    def close(self):
        self.selector.close()

    def call(self, method, payload):
        self.sequence += 1
        query_id = str(self.sequence)
        message = json.dumps(dict(query_id=query_id, method=method, payload=payload), allow_nan=False).encode()+b'\n'
        limit = min(self.deadline, time.monotonic()+self.response_timeout)
        fd = self.process.stdin.fileno()
        os.set_blocking(fd, False)
        with selectors.DefaultSelector() as writer:
            writer.register(fd, selectors.EVENT_WRITE)
            offset = 0
            while offset < len(message):
                remaining = limit-time.monotonic()
                if remaining <= 0 or not writer.select(remaining):
                    raise TimeoutError('Submission input deadline exceeded')
                try:
                    offset += os.write(fd, message[offset:])
                except BlockingIOError:
                    pass
        while b'\n' not in self.buffer:
            remaining = limit-time.monotonic()
            if remaining <= 0 or not self.selector.select(remaining):
                raise TimeoutError('Submission response deadline exceeded')
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError('Submission exited before response')
            self.buffer.extend(chunk)
            if len(self.buffer) > self.max_bytes:
                raise ValueError('Submission response too large')
        line, _, rest = self.buffer.partition(b'\n'); self.buffer = bytearray(rest)
        response = decode_submission_json(line)
        if isinstance(response, dict) and response.get('query_id') == query_id and response.get('status') == 'error':
            raise ValueError('Submission reported error: ' + str(response.get('error', 'unspecified'))[:4096])
        if not isinstance(response, dict) or response.get('query_id') != query_id or response.get('status') != 'ok':
            raise ValueError('Invalid/error submission response')
        return response['output']


def run_case(runtime, public, submission, initial, times, *, timeout=300):
    """Private reference states are deliberately absent from this API."""
    public, submission = Path(public).resolve(), Path(submission).resolve()
    scene, physics = read_json(public/'scene.json'), read_json(public/'physics.json')
    from .state import validate_state, validate_times
    validate_state(initial, [b['object_id'] for b in scene['bodies']], 0.)
    validate_times(times, scene['engine']['fixedTimeStep'])
    if type(timeout) not in (float, int) or not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise ValueError('Invalid timeout')
    manifest = read_json(submission/'submission.json')
    if manifest.get('schema_version') != '1.0':
        raise ValueError('Unsupported submission schema')
    # No symlink can redirect the immutable submission bind to a host data tree.
    if any(p.is_symlink() for p in submission.rglob('*')):
        raise ValueError('Submission symlinks are not supported')
    started = time.monotonic()
    states, error = [], None
    with tempfile.TemporaryDirectory(prefix='d41-', dir='/tmp') as temp:
        temp = Path(temp); rpc_dir = temp/'rpc'; rpc_dir.mkdir(); work = temp/'work'; work.mkdir()
        sandbox_command(runtime, public, submission, rpc_dir, work, manifest['command'])
        service = ContactServer(scene, public/'assets', rpc_dir)
        command = sandbox_command(runtime, public, submission, rpc_dir, work, manifest['command'])
        policy = _seccomp_file()
        command = _limited_command(command, work, policy.fileno())
        with (temp/'stderr').open('wb') as log:
            try:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                           env=clean_env(), start_new_session=True, pass_fds=(policy.fileno(),))
            except OSError:
                service.close()
                raise
            finally:
                policy.close()
            rpc = RPC(process, started+timeout)
            try:
                answer = rpc.call('init', dict(scene=scene, physics=physics, initial_state=initial,
                                              actions=[], output_times_s=times))
                if answer != {'time_s': 0}:
                    raise ValueError('Invalid initialization acknowledgement')
                current = 0.
                for target in times:
                    ack = rpc.call('advance', dict(dt_s=target-current, actions=[]))
                    if (not isinstance(ack, dict) or set(ack) != {'time_s'} or type(ack.get('time_s')) not in (int, float)
                            or not math.isfinite(ack['time_s']) or abs(ack['time_s']-target)>1e-8):
                        raise ValueError('Invalid advance acknowledgement')
                    states.append(rpc.call('export_state', {}))
                    current = target
            except (ValueError, KeyError, TypeError, RuntimeError, TimeoutError, BrokenPipeError) as e:
                error = str(e)
            finally:
                rpc.close()
                _stop_process(process)
                process.stdin.close(); process.stdout.close()
                service.close()
        stderr = (temp/'stderr').read_bytes()[:8192].decode(errors='replace')
    return dict(states=states, error=error, stderr=stderr, runtime_seconds=time.monotonic()-started,
                contact_queries=service.service.calls, isolated=True, resource_budget=dict(RESOURCE_BUDGET, wall_seconds=timeout),
                resource_scope="One untrusted process; fixed-scene trusted geometry helper outside memory limit, inside wall deadline")


def execute_python(runtime, public, workspace, source, *, timeout=120, max_output_bytes=1048576):
    """Execute development code with the same hard restrictions as rollouts.

    The controller's persistent workspace is read-only at /submission. Edits use
    controller file tools. /work and /tmp are shared disposable, quota-capped
    scratch. No private references enter this API. The geometry helper is public.
    """
    if not isinstance(source, str) or len(source.encode()) > 65536:
        raise ValueError('Python source must be a string of at most 65536 bytes')
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise ValueError('Invalid development timeout')
    if type(max_output_bytes) is not int or not 1 <= max_output_bytes <= 1048576:
        raise ValueError('Invalid output byte limit')
    public, workspace = Path(public).resolve(), Path(workspace).resolve()
    if any(p.is_symlink() for p in workspace.rglob('*')):
        raise ValueError('Workspace symlinks are not supported')
    scene = read_json(public/'scene.json')
    started = time.monotonic()
    output = {'stdout': bytearray(), 'stderr': bytearray()}
    error = None
    with tempfile.TemporaryDirectory(prefix='d41-dev-') as directory:
        temp = Path(directory)
        rpc_dir = temp/'rpc'; rpc_dir.mkdir()
        work = temp/'work'; work.mkdir()
        service = ContactServer(scene, public/'assets', rpc_dir)
        try:
            with _seccomp_file() as policy:
                command = sandbox_command(runtime, public, workspace, rpc_dir, work,
                                          ['/opt/python/bin/python', '-c', source])
                command = _limited_command(command, work, policy.fileno())
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=clean_env(),
                    start_new_session=True, pass_fds=(policy.fileno(),))
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ, 'stdout')
                    selector.register(process.stderr, selectors.EVENT_READ, 'stderr')
                    total = 0
                    while selector.get_map():
                        remaining = started + timeout - time.monotonic()
                        if remaining <= 0:
                            error = 'Development execution deadline exceeded'
                            break
                        for key, _ in selector.select(remaining):
                            chunk = os.read(key.fileobj.fileno(), 65536)
                            if not chunk:
                                selector.unregister(key.fileobj)
                                continue
                            available = max_output_bytes-total
                            output[key.data].extend(chunk[:available])
                            total += min(available, len(chunk))
                            if len(chunk) > available:
                                error = 'Development output byte limit exceeded'
                                break
                        if error:
                            break
                if error:
                    _stop_process(process)
                else:
                    process.wait(timeout=max(.01, started + timeout - time.monotonic()))
            finally:
                if process.poll() is None:
                    _stop_process(process)
                process.stdout.close(); process.stderr.close()
        finally:
            service.close()
    return dict(exit_code=process.returncode, error=error,
                stdout=output['stdout'].decode(errors='replace'),
                stderr=output['stderr'].decode(errors='replace'),
                runtime_seconds=time.monotonic()-started, isolated=True,
                contact_queries=service.service.calls, resource_budget=dict(RESOURCE_BUDGET, wall_seconds=timeout),
                workspace_semantics='read-only /submission; disposable /work and /tmp',
                resource_scope='One untrusted process; fixed-scene trusted geometry helper outside memory limit, inside wall deadline')


def isolation_probe(runtime, output):
    with tempfile.TemporaryDirectory(prefix='d41-probe-') as temp:
        temp = Path(temp)
        for name in ('public', 'submission', 'rpc', 'work'):
            (temp/name).mkdir()
        # A source-independent probe; no agent/model execution.
        script = '''import importlib.util,json,os,socket
import numpy, scipy
checks = {"numpy_scipy_available": True}
checks["hard_scratch_capacity"] = os.statvfs('/work').f_blocks * os.statvfs('/work').f_frsize == 268435456
checks["hard_scratch_inodes"] = os.statvfs('/work').f_files == 4096
try:
 os.fork(); checks["process_creation_denied"] = False
except OSError: checks["process_creation_denied"] = True
try:
 open('/dev/unbounded', 'w'); checks['dev_readonly'] = False
except OSError: checks['dev_readonly'] = True
checks["engines_absent"] = all(importlib.util.find_spec(x) is None for x in ("pybullet","mujoco","bpy","isaacsim","caesrbench"))
checks["host_paths_absent"] = all(not os.path.exists(x) for x in ("/mnt","/proc","/root","/private","/etc/resolv.conf"))
checks["host_environment_absent"] = "D41_PRIVATE_CANARY" not in os.environ and "LD_PRELOAD" not in os.environ
try:
 open("/public/forbidden", "w"); checks["public_readonly"] = False
except OSError: checks["public_readonly"] = True
try:
 socket.create_connection(("1.1.1.1",443),timeout=1); checks["network_denied"] = False
except OSError: checks["network_denied"] = True
print(json.dumps(checks))
'''
        command = sandbox_command(runtime, temp/'public', temp/'submission', temp/'rpc', temp/'work',
                                  ['/opt/python/bin/python', '-c', script])
        env = clean_env(); env['D41_PRIVATE_CANARY'] = 'must-not-cross'
        try:
            with _seccomp_file() as policy:
                command = _limited_command(command, temp/'work', policy.fileno())
                result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30,
                                        pass_fds=(policy.fileno(),), start_new_session=True)
        except (subprocess.TimeoutExpired, OSError) as e:
            report = dict(passed=False, checks={}, error=str(e))
            write_json(output, report)
            return report
        try:
            checks = json.loads(result.stdout)
        except ValueError:
            checks = {}
        report = dict(passed=result.returncode == 0 and bool(checks) and all(checks.values()), checks=checks,
                      exit_code=result.returncode, stderr=result.stderr,
                      scope='Model-free filesystem/package/network probe, not a hostile-kernel security audit')
        write_json(output, report)
        return report
