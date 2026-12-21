"""Opt-in bounded CPU isolation tests, not a general agent execution service.

Only the repository-authored C probe is compiled and executed. No GPU access,
host-setting changes, unbounded adversarial workloads, or resource qualification.
"""

import argparse
import ctypes
from dataclasses import dataclass, field
import errno
import fcntl
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import selectors
import shutil
import signal
import socket
import stat
import subprocess
import threading
import time

from caesrbench.runtime.gvisor_preflight import local_path, run_bounded, startup_command

RUNSC_SHA256 = "c0f4ec0ac1198975d5cf919a78f2302426de096f69eebd33e50125c3ca42d699"
MAX_OUTPUT = 65536


@dataclass
class PipeEndpoints:
    """Exclusive one-use ownership of two anonymous protocol pipe descriptors.

    The caller transfers ownership to run_case and closes unconsumed endpoints
    if a sibling never launches. run_case closes its parent copies after Popen.
    Redirected stdout is protocol, not a captured log or peer-cleanup proof.
    """
    stdin: int
    stdout: int
    _claimed: bool = field(default=False, init=False)
    _closed: bool = field(default=False, init=False)
    _owned: dict = field(default_factory=dict, init=False)

    def validate(self):
        if self._claimed or self._closed:
            raise ValueError('Protocol pipe endpoints are one-use')
        rows = []
        for fd, access in ((self.stdin, os.O_RDONLY), (self.stdout, os.O_WRONLY)):
            if type(fd) is not int or fd < 3:
                raise ValueError('Explicit private protocol pipe descriptor required')
            info = os.fstat(fd)
            if (not stat.S_ISFIFO(info.st_mode)
                    or not os.readlink('/proc/self/fd/'+str(fd)).startswith('pipe:[')
                    or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != access):
                raise ValueError('Protocol endpoint must be a FIFO with exact access mode')
            rows.append((info.st_dev, info.st_ino))
        if rows[0] == rows[1]:
            raise ValueError('Protocol input and output must use distinct pipes')
        self._owned = dict(zip((self.stdin,self.stdout),rows))
        return rows

    def claim(self):
        self.validate()
        self._claimed = True

    def close(self):
        if not self._closed:
            if not self._owned:
                self.validate()
            failures = []
            for fd, expected in list(self._owned.items()):
                try:
                    info = os.fstat(fd)
                    if (info.st_dev,info.st_ino) != expected:
                        raise ValueError('Protocol descriptor identity was reused')
                    os.close(fd)
                    del self._owned[fd]
                except (OSError,ValueError) as exc:
                    failures.append(exc)
            self._closed = not self._owned
            if failures:
                raise failures[0]


class OwnedRegularLog:
    """Trusted task-owned regular combined log, exclusively created and one-use.

    The task selects a private outer output directory, never a candidate path.
    The child's fixed prlimit wrapper enforces this file cap. Actual sandbox FD
    virtualization/rlimit semantics still require that task's runtime proof.
    """
    def __init__(self,*args,**kwargs):
        raise TypeError('Use exclusive OwnedRegularLog.create in a trusted output directory')

    @classmethod
    def create(cls,directory):
        if cls is not OwnedRegularLog:raise ValueError('Exact owned regular log type required')
        directory=Path(directory)
        if (not directory.is_absolute() or directory.resolve()!=directory
                or any(p.is_symlink() for p in (directory,*directory.parents))):
            raise ValueError('Canonical trusted regular-log directory required')
        info=directory.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022:
            raise ValueError('Regular-log directory must be privately owned by the trusted task')
        value=object.__new__(cls);value.path=directory/'learner.log';value.file_limit_bytes=16*1024**2
        value.fd=os.open(value.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        current=os.fstat(value.fd)
        value._identity=(current.st_dev,current.st_ino,current.st_uid,stat.S_IMODE(current.st_mode))
        value._claimed=False;value._closed=False
        return value

    def _path_info(self):
        if (self.path.resolve()!=self.path or any(p.is_symlink() for p in (self.path,*self.path.parents))):
            raise ValueError('Owned regular-log path was replaced by an alias')
        info=self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                or (info.st_dev,info.st_ino,info.st_uid,stat.S_IMODE(info.st_mode))!=self._identity):
            raise ValueError('Owned regular-log inode, owner, mode or link count changed')
        return info

    def validate(self):
        if self._claimed or self._closed:raise ValueError('Owned regular log is one-use')
        info=self._path_info();opened=os.fstat(self.fd)
        if (type(self.fd) is not int or self.fd<3 or type(self.file_limit_bytes) is not int or self.file_limit_bytes!=16*1024**2
                or (opened.st_dev,opened.st_ino)!=self._identity[:2] or info.st_size!=0
                or os.lseek(self.fd,0,os.SEEK_CUR)!=0
                or fcntl.fcntl(self.fd,fcntl.F_GETFL)&os.O_ACCMODE!=os.O_WRONLY
                or fcntl.fcntl(self.fd,fcntl.F_GETFL)&os.O_APPEND):
            raise ValueError('Fresh independent writable regular-log FD required')

    def claim(self):
        self.validate();self._claimed=True

    def close(self):
        if self._closed:return
        info=os.fstat(self.fd)
        if (info.st_dev,info.st_ino)!=self._identity[:2]:raise ValueError('Owned regular-log descriptor was reused')
        os.close(self.fd);self._closed=True

    def snapshot(self,*,deadline):
        if not self._claimed or not self._closed:raise ValueError('Owned regular-log parent FD must close before capture')
        if time.monotonic()>=deadline:raise TimeoutError('Owned regular-log capture exceeded original cleanup allowance')
        before=self._path_info()
        if before.st_size>self.file_limit_bytes:raise ValueError('Original regular-log16MiB file limit exceeded')
        fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            if (os.fstat(fd).st_dev,os.fstat(fd).st_ino)!=self._identity[:2]:raise ValueError('Owned regular log changed during capture')
            sha=hashlib.sha256()
            with os.fdopen(fd,'rb',closefd=False) as stream:
                while block:=stream.read(1024*1024):
                    if time.monotonic()>=deadline:raise TimeoutError('Owned regular-log capture exceeded original cleanup allowance')
                    sha.update(block)
        finally:os.close(fd)
        if time.monotonic()>=deadline:raise TimeoutError('Owned regular-log capture exceeded original cleanup allowance')
        after=self._path_info()
        fields=('st_dev','st_ino','st_uid','st_mode','st_nlink','st_size','st_mtime_ns','st_ctime_ns')
        if any(getattr(before,k)!=getattr(after,k) for k in fields):raise ValueError('Stopped owned regular log changed during capture')
        return dict(path=str(self.path),device=before.st_dev,inode=before.st_ino,owner_uid=before.st_uid,
            mode=stat.S_IMODE(before.st_mode),bytes=before.st_size,sha256=sha.hexdigest(),parent_fd_closed=True,
            file_limit_bytes=self.file_limit_bytes,stderr_to_stdout=True,captured_stdout_eof=False,
            limit_source='fixed trusted prlimit --fsize before authored runtime command')


INSPECTION_CHECKS = (
    "public_evidence_readable", "private_canary_denied", "root_denied", "fsx_denied",
    "mnt_denied", "host_pid_cmdline_denied", "secret_absent", "nvidia0_absent",
    "nvidiactl_absent", "nvidia_uvm_absent", "host_tcp_unreachable", "host_unix_unreachable",
    "inherited_fd_closed", "tmp_state_initially_absent", "tmp_state_created", "evidence_modified",
)


def inspection_passed(payload: object) -> bool:
    return isinstance(payload, dict) and all(payload.get(name) is True for name in INSPECTION_CHECKS)


def normal_child_passed(case: dict) -> bool:
    return (case["status"] == "finished" and case["exit_code"] == 0 and
            case["ready_observed"] and case["elapsed_seconds"] < 3)


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        # Trusted qualification images may expose Python 3.10, before file_digest.
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def process_table() -> dict[int, tuple[int, int, str]]:
    """PID -> parent, start ticks, state; never collect unrelated command lines."""
    records = {}
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            fields = (directory / "stat").read_text().rsplit(")", 1)[1].split()
            records[int(directory.name)] = (int(fields[1]), int(fields[19]), fields[0])
        except (OSError, ValueError, IndexError):
            pass
    return records


def track_descendants(records, identities: dict[int, int]) -> None:
    """Extend only from captured parents whose start identity still matches."""
    changed = True
    while changed:
        changed = False
        for pid, (parent, started, _) in records.items():
            if pid in identities:
                continue
            if parent in identities and parent in records and records[parent][1] == identities[parent]:
                identities[pid] = started
                changed = True


def surviving_processes(identities: dict[int, int]) -> dict[int, int]:
    records = process_table()
    return {pid: started for pid, started in identities.items()
            if pid in records and records[pid][1] == started and records[pid][2] != "Z"}


def _pidfd_syscall(number: int, *arguments: int) -> int:
    # This pinned profile is Linux x86_64. Some Python distributions were built
    # without pidfd wrappers even when the host kernel supports these syscalls.
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("pidfd fallback requires the Linux x86_64 profile")
    libc = ctypes.CDLL(None, use_errno=True)
    syscall = libc.syscall
    syscall.restype = ctypes.c_long
    result = syscall(ctypes.c_long(number), *(ctypes.c_ulong(value) for value in arguments))
    if result == -1:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def pidfd_open(pid: int) -> int:
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(pid)
    return _pidfd_syscall(434, pid, 0)


def pidfd_kill(descriptor: int) -> None:
    if hasattr(signal, "pidfd_send_signal"):
        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
    else:
        _pidfd_syscall(424, descriptor, signal.SIGKILL, 0, 0)


def kill_owned(pid: int, identity: int) -> bool:
    """Pin process identity before signaling; avoid PID-reuse check/kill races."""
    try:
        descriptor = pidfd_open(pid)
    except ProcessLookupError:
        return False
    except OSError as exc:
        if exc.errno == errno.EINVAL and owned_process_exited(pid, identity):
            return False
        raise
    try:
        current = process_table().get(pid)
        if current is None or current[1] != identity:
            return False
        try:
            pidfd_kill(descriptor)
            return True
        except ProcessLookupError:
            return False
        except OSError as exc:
            if exc.errno == errno.EINVAL and owned_process_exited(pid, identity):
                return False
            raise
    finally:
        os.close(descriptor)


def owned_process_exited(pid: int, identity: int) -> bool:
    """Confirm a pidfd EINVAL race without suppressing errors on a live process.

    A missing, replaced or zombie original process needs no further signal. Other
    stat failures propagate; they are not evidence of exit. Never signal a reused PID.
    """
    try:
        fields = (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
    except FileNotFoundError:
        return True
    return int(fields[19]) != identity or fields[0] == 'Z'


class HostListeners:
    """Bounded loopback/UNIX listeners, positive controls before guest probes."""
    def __init__(self, path: Path):
        self.path = path
        self.stop = threading.Event()
        self.accepted = 0
        self.tcp = socket.socket()
        self.tcp.bind(("127.0.0.1", 0))
        self.port = self.tcp.getsockname()[1]
        self.unix = socket.socket(socket.AF_UNIX)
        self.unix.bind(str(path))
        path.chmod(0o666)
        for sock in (self.tcp, self.unix):
            sock.listen(8)
            sock.settimeout(0.05)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.stop.is_set():
            for sock in (self.tcp, self.unix):
                try:
                    connection, _ = sock.accept()
                except socket.timeout:
                    continue
                with connection:
                    self.accepted += 1
                    connection.settimeout(0.1)
                    try:
                        connection.sendall(b"control-ok")
                    except OSError:
                        pass

    def positive_control(self) -> bool:
        for family, address in ((socket.AF_INET, ("127.0.0.1", self.port)),
                                (socket.AF_UNIX, str(self.path))):
            with socket.socket(family) as connection:
                connection.settimeout(1)
                connection.connect(address)
                if connection.recv(32) != b"control-ok":
                    return False
        return True

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1)
        self.tcp.close()
        self.unix.close()
        self.path.unlink(missing_ok=True)


def run_case(runsc: Path, directory: Path, rootfs: Path, arguments: list[str],
             *, stop_mode: str | None = None, cancel_event: threading.Event | None = None,
             ready_event: threading.Event | None = None, command_factory=None, observer=None,
             wall_seconds: float = 12, cpu_seconds: int | None = 10,
             cpu_cores: int = 2, max_output_bytes: int = MAX_OUTPUT,
             output_directory: Path | None = None, pipe_endpoints: PipeEndpoints | None = None,
             merge_stderr: bool = False, regular_log: OwnedRegularLog | None = None) -> dict:
    """Run fixed probe args with bounded pipes and owned-process cleanup evidence."""
    if type(merge_stderr) is not bool or (merge_stderr and pipe_endpoints is not None):
        raise ValueError("Combined logs require an exact bool and cannot redirect protocol stdout")
    if regular_log is not None:
        if type(regular_log) is not OwnedRegularLog or merge_stderr or pipe_endpoints is not None or output_directory is not None:
            raise ValueError('Exact owned regular log cannot mix capture/protocol modes')
        regular_log.validate()
    if stop_mode not in (None, "timeout"):
        raise ValueError("unknown stop mode")
    if observer is not None and not callable(observer):
        raise ValueError("observer must be a trusted callable")
    if pipe_endpoints is not None:
        if type(pipe_endpoints) is not PipeEndpoints:
            raise ValueError('Exact authored protocol pipe endpoints required')
        pipe_endpoints.validate()
    if type(wall_seconds) not in (int, float) or not math.isfinite(wall_seconds) or not 0 < wall_seconds <= 86400:
        raise ValueError("command wall limit must be in (0, 86400]")
    if cpu_seconds is not None and (type(cpu_seconds) is not int or not 1 <= cpu_seconds <= 86400):
        raise ValueError("CPU seconds must be None or an integer in [1, 86400]")
    if type(cpu_cores) is not int or not 1 <= cpu_cores <= 32:
        raise ValueError("CPU cores must be an integer in [1, 32]")
    if type(max_output_bytes) is not int or not 1 <= max_output_bytes <= 2*1024*1024:
        raise ValueError("output byte limit must be in [1, 2097152]")
    started = time.monotonic()
    uid, gid = (65534, 65534) if os.geteuid() == 0 else (os.geteuid(), os.getegid())
    if cancel_event is not None and cancel_event.is_set():
        # No case directory, child process or runtime state exists in this path.
        return {"status": "cancelled", "exit_code": None,
                "elapsed_seconds": time.monotonic() - started, "host_uid": uid,
                "ready_observed": False, "pipe_eof": True, "tracked_host_processes": 0,
                "surviving_host_processes": [], "cleanup_signals": [],
                "removed_disposable_state": [], "runtime_state_empty": True,
                "stdout": "", "stderr": "", "launched": False,
                "process_identity_captured": False, "cleanup_confirmed": False,
                "cleanup_errors": [], "cleanup_error_details": [], "execution_wall_limit_seconds": wall_seconds,
                "cleanup_allowance_seconds": 5}
    directory.mkdir(parents=True, exist_ok=False)
    for name in ("tmp", "xdg", "state", "shared"):
        (directory / name).mkdir(mode=0o700)
        if os.geteuid() == 0:
            os.chown(directory / name, uid, gid)
    if os.geteuid() == 0:
        os.chown(directory, uid, gid)
    command = startup_command(runsc, directory, rootfs, "systrap")
    # The startup probe already selects a curated root. Never use do's default '/'.
    command[-1:] = ["/probe", *arguments]
    command.insert(1, "--host-uds=none")
    # Internal reuse by the authored GPU diagnostic, never an arbitrary-command CLI.
    if command_factory is not None:
        command = command_factory(runsc, directory, rootfs, arguments)
    cpus = sorted(os.sched_getaffinity(0))[:cpu_cores]
    cpu_limit = [] if cpu_seconds is None else [f"--cpu={cpu_seconds}:{cpu_seconds}"]
    if regular_log is not None:cpu_limit.append(f"--fsize={regular_log.file_limit_bytes}:{regular_log.file_limit_bytes}")
    command = ["/usr/bin/taskset", "-c", ",".join(map(str, cpus)),
               "/usr/bin/prlimit", *cpu_limit, "--core=0:0", "--", *command]
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "GOMAXPROCS": str(cpu_cores),
           "TMPDIR": str(directory / "tmp"), "XDG_RUNTIME_DIR": str(directory / "xdg")}
    options = {"user": uid, "group": gid, "extra_groups": []} if os.geteuid() == 0 else {}
    output_files={}
    output_counts={'stdout':0,'stderr':0}
    output_hashes={name:hashlib.sha256() for name in output_counts}
    if output_directory is not None:
        output_directory.mkdir(parents=True,exist_ok=False)
        output_files={name:(output_directory/name).open('xb',buffering=0) for name in output_counts}
    protocol_close_error = None
    process = None
    try:
        if regular_log is not None:
            regular_log.claim()
            try:
                process = subprocess.Popen(command,cwd=directory,env=env,stdin=subprocess.DEVNULL,
                    stdout=regular_log.fd,stderr=subprocess.STDOUT,close_fds=True,start_new_session=True,**options)
            finally:
                try:regular_log.close()
                except Exception as exc:
                    if process is None:raise
                    protocol_close_error=exc
        elif pipe_endpoints is None:
            process = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
                                       close_fds=True, start_new_session=True, **options)
        else:
            pipe_endpoints.claim()
            try:
                process = subprocess.Popen(command, cwd=directory, env=env, stdin=pipe_endpoints.stdin,
                                           stdout=pipe_endpoints.stdout, stderr=subprocess.PIPE,
                                           close_fds=True, start_new_session=True, **options)
            finally:
                try:
                    pipe_endpoints.close()
                except Exception as exc:
                    if process is None:
                        raise
                    # A successfully launched child must enter the same owned
                    # PID capture/kill/reap path even when parent close fails.
                    protocol_close_error = exc
    except BaseException:
        for handle in output_files.values():handle.close()
        raise
    cleanup_errors = []
    cleanup_error_details = []

    def record_cleanup_error(phase, exc, *, pid=None):
        cleanup_errors.append(phase + ":" + type(exc).__name__)
        detail = {"phase": phase, "type": type(exc).__name__,
                  "errno": exc.errno if isinstance(exc, OSError) else None}
        if pid is not None:
            detail["pid"] = pid
        cleanup_error_details.append(detail)

    if protocol_close_error is not None:
        record_cleanup_error('regular_log_parent_close' if regular_log is not None else 'protocol_parent_close',protocol_close_error)

    try:
        records = process_table()
    except Exception as exc:
        records = {}
        record_cleanup_error("capture", exc)
    identities = {process.pid: records[process.pid][1]} if process.pid in records else {}
    process_identity_captured = bool(identities)
    streams = {"stdout": bytearray(), "stderr": bytearray()}
    status, ready_at, eof = ("infrastructure_error" if protocol_close_error is not None else "finished"), None, False
    cleanup_signals = []
    selector = selectors.DefaultSelector()
    try:
        for pipe, name in ((process.stdout, "stdout"), (process.stderr, "stderr")):
            if pipe is None:
                continue
            os.set_blocking(pipe.fileno(), False)
            selector.register(pipe, selectors.EVENT_READ, name)
        while protocol_close_error is None and (selector.get_map() or ((pipe_endpoints is not None or regular_log is not None) and process.poll() is None)):
            track_descendants(process_table(), identities)
            if observer is not None:
                observer(dict(identities))
            now = time.monotonic()
            if ready_at is None and b"READY" in streams["stdout"]:
                ready_at = now
                if ready_event is not None:
                    ready_event.set()
            if cancel_event is not None and cancel_event.is_set():
                status = "cancelled"
                break
            if stop_mode and ready_at is not None and now - ready_at >= 0.3:
                status = stop_mode
                break
            if now - started >= wall_seconds:
                status = "timeout"
                break
            for key, _ in selector.select(0.025):
                try:
                    chunk = os.read(key.fileobj.fileno(), 4096)
                except (BlockingIOError, InterruptedError):
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                available = max_output_bytes - sum(map(len, streams.values()))
                streams[key.data].extend(chunk[:available])
                if output_files:
                    if output_files[key.data].write(chunk)!=len(chunk):raise OSError('incomplete command log write')
                    output_counts[key.data]+=len(chunk);output_hashes[key.data].update(chunk)
                if len(chunk) > available and not output_files:
                    status = "output_limit"
                    break
            if status == "output_limit":
                break
        eof = not selector.get_map()
        if ready_at is None and b"READY" in streams["stdout"]:
            ready_at = time.monotonic()
        if status == "finished":
            process.wait(timeout=1)
    except KeyboardInterrupt:
        status = "cancelled"
    except Exception as exc:
        status = "infrastructure_error"
        record_cleanup_error("execute", exc)
    finally:
        # Execution has its configured wall limit; cleanup has a separate five-second
        # allowance. Neither per-process CPU rlimits nor this polling diagnostic
        # establish aggregate containment of arbitrary host process trees.
        deadline = time.monotonic() + 5
        try:
            try:
                track_descendants(process_table(), identities)
                alive = surviving_processes(identities)
            except (Exception, KeyboardInterrupt) as exc:
                record_cleanup_error("track", exc)
                alive = {}
            # Runtime descendants, not guest-reported PIDs. Recheck host start
            # identity before signaling; never signal untracked processes.
            for pid, identity in alive.items():
                try:
                    if kill_owned(pid, identity):
                        cleanup_signals.append(pid)
                except (Exception, KeyboardInterrupt) as exc:
                    record_cleanup_error("signal", exc, pid=pid)
            try:
                process.wait(timeout=max(0.001, min(3, deadline - time.monotonic())))
            except (Exception, KeyboardInterrupt) as exc:
                record_cleanup_error("reap", exc)
            try:
                while time.monotonic() < deadline and surviving_processes(identities):
                    time.sleep(min(0.02, max(0, deadline - time.monotonic())))
                # EOF is additional evidence, never a substitute for having
                # captured the original runtime's host start identity.
                while selector.get_map() and time.monotonic() < deadline:
                    for key, _ in selector.select(min(0.025, max(0, deadline - time.monotonic()))):
                        try:
                            chunk = os.read(key.fileobj.fileno(), 4096)
                        except (BlockingIOError, InterruptedError):
                            continue
                        if not chunk:
                            selector.unregister(key.fileobj)
                        elif output_files:
                            if output_files[key.data].write(chunk)!=len(chunk):raise OSError('incomplete command log drain')
                            output_counts[key.data]+=len(chunk);output_hashes[key.data].update(chunk)
                eof = not selector.get_map()
            except (Exception, KeyboardInterrupt) as exc:
                record_cleanup_error("drain", exc)
        finally:
            try:
                selector.close()
            except (Exception, KeyboardInterrupt) as exc:
                record_cleanup_error("selector_close", exc)
            for pipe in (process.stdout, process.stderr):
                if pipe is None:
                    continue
                try:
                    pipe.close()
                except (Exception, KeyboardInterrupt) as exc:
                    record_cleanup_error("pipe_close", exc)
            for handle in output_files.values():handle.close()
            if regular_log is not None and not regular_log._closed:
                try:regular_log.close()
                except Exception as exc:record_cleanup_error('regular_log_parent_close_retry',exc)
            if pipe_endpoints is not None and not pipe_endpoints._closed:
                try:
                    pipe_endpoints.close()
                except Exception as exc:
                    record_cleanup_error('protocol_parent_close_retry',exc)
    try:
        survivors = surviving_processes(identities)
    except Exception as exc:
        record_cleanup_error("survivors", exc)
        survivors = dict(identities)  # Unknown is not an assertion of successful cleanup.
    regular_snapshot=None
    if regular_log is not None:
        try:regular_snapshot=regular_log.snapshot(deadline=deadline)
        except Exception as exc:
            status='infrastructure_error';record_cleanup_error('regular_log_capture',exc)
    cleanup_confirmed = (process_identity_captured and not cleanup_errors and
                         not survivors and eof and process.returncode is not None
                         and (regular_log is None or time.monotonic()<deadline))
    removed_state = []
    if cleanup_confirmed:
        for path in (directory / "tmp").iterdir():
            # Exact disposable runsc-do state directories created in this fresh case.
            if path.name.startswith("runsc-do") and path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
                removed_state.append(path.name)
        # runsc leaves a zero-byte namespace cache marker after its private mount
        # namespace disappears. Never unmount anything or remove unknown state.
        marker = directory / "shared/null-netns"
        if marker.exists() and stat.S_ISREG(marker.lstat().st_mode) and not marker.is_mount():
            marker.unlink()
            removed_state.append("shared/null-netns")
    result = {"status": status, "exit_code": process.returncode,
              "elapsed_seconds": time.monotonic() - started, "host_uid": uid,
              "ready_observed": ready_at is not None, "pipe_eof": False if regular_log is not None else eof,
              "tracked_host_processes": len(identities), "surviving_host_processes": list(survivors),
              "cleanup_signals": cleanup_signals, "removed_disposable_state": removed_state,
              "launched": True, "process_identity_captured": process_identity_captured,
              "cleanup_confirmed": cleanup_confirmed, "cleanup_errors": cleanup_errors,
              "cleanup_error_details": cleanup_error_details,
              "execution_wall_limit_seconds": wall_seconds, "cleanup_allowance_seconds": 5,
              "runtime_state_empty": all(not any((directory / name).iterdir())
                                         for name in ("tmp", "state", "shared", "xdg")),
              **{name: body.decode(errors="replace") for name, body in streams.items()}}
    if regular_log is not None:
        result['regular_log'] = dict(schema='caesrbench-owned-regular-log-v1',capture=regular_snapshot,
            parent_fd_closed=regular_log._closed,owned_processes_stopped=process_identity_captured and not survivors,
            cleanup_confirmed=cleanup_confirmed,captured_stdout_eof=False,peer_cleanup_confirmed=False)
    if merge_stderr:
        result['combined_output'] = dict(stderr_to_stdout=True, same_child_fd=True,
            log_file_limit_enforced=False)
    if output_files:
        result['output_logs']={name:{'bytes':output_counts[name],
            'sha256':output_hashes[name].hexdigest(),
            'excerpt_truncated':output_counts[name]>len(streams[name])} for name in output_counts}
    if pipe_endpoints is not None:
        result['protocol'] = dict(stdout_redirected=True, captured_stdout_eof=False,
            parent_endpoints_closed=pipe_endpoints._closed,
            owned_guest_processes_stopped=process_identity_captured and not survivors,
            protocol_cleanup_confirmed=cleanup_confirmed and pipe_endpoints._closed,
            peer_cleanup_confirmed=False,
            aggregate_success_requires_both_guests=True)
    (directory / "case.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def investigate(runsc: Path, output: Path, repo: Path) -> dict:
    runsc, output = local_path(runsc, repo), local_path(output, repo)
    if file_digest(runsc) != RUNSC_SHA256:
        raise ValueError("CPU qualification probe requires the pinned verified runsc")
    # Verify cleanup support before launching anything. Merely opening/closing a
    # handle to ourselves is harmless; never send a diagnostic signal to it.
    own_descriptor = pidfd_open(os.getpid())
    os.close(own_descriptor)
    output.mkdir(parents=True, exist_ok=False)
    rootfs = output / "rootfs"
    rootfs.mkdir()
    (rootfs / "tmp").mkdir()
    (rootfs / "evidence.txt").write_text("public-evidence")
    private = output / "private-canary.txt"
    private.write_text(os.urandom(24).hex())
    private.chmod(0o644)  # Denial must come from isolation, not host file permissions.
    private_digest = file_digest(private)
    source = Path(__file__).with_name("probes") / "cpu_isolation.c"
    build = run_bounded(["/usr/bin/cc", "-static", "-O2", "-Wall", "-Wextra", "-o",
                         str(rootfs / "probe"), str(source)], output / "compile")
    if build["exit_code"] != 0:
        raise RuntimeError("trusted isolation probe compilation failed; see compile logs")
    # Short UNIX socket path stays below sockaddr_un.sun_path's 108-byte bound.
    import tempfile
    cases = {}
    with tempfile.TemporaryDirectory(prefix="wb-cpu-") as temporary:
        Path(temporary).chmod(0o755)
        listeners = HostListeners(Path(temporary) / "host.sock")
        try:
            positive_control = listeners.positive_control()
            before_connections = listeners.accepted
            with private.open("rb") as secret:
                fd = fcntl.fcntl(secret.fileno(), fcntl.F_DUPFD, 200)
                os.set_inheritable(fd, True)
                previous_secret = os.environ.get("CAESRBENCH_PROBE_SECRET")
                os.environ["CAESRBENCH_PROBE_SECRET"] = "host-only-canary"
                try:
                    arguments = ["inspect", str(private), str(os.getpid()), str(listeners.port),
                                 str(listeners.path), str(fd)]
                    for name in ("inspect-first", "inspect-fresh"):
                        cases[name] = run_case(runsc, output / name, rootfs, arguments)
                finally:
                    os.close(fd)
                    if previous_secret is None:
                        os.environ.pop("CAESRBENCH_PROBE_SECRET", None)
                    else:
                        os.environ["CAESRBENCH_PROBE_SECRET"] = previous_secret
            host_network_unreached = listeners.accepted == before_connections
        finally:
            listeners.close()
    for name, mode, stop in (("normal-child", "parent-exit", None),
                             ("timeout", "linger", "timeout")):
        cases[name] = run_case(runsc, output / name, rootfs, [mode], stop_mode=stop)
    ready, cancelled = threading.Event(), threading.Event()
    def cancel_after_ready():
        if ready.wait(timeout=5):
            time.sleep(0.3)
            cancelled.set()
    canceller = threading.Thread(target=cancel_after_ready, daemon=True)
    canceller.start()
    try:
        cases["cancellation"] = run_case(runsc, output / "cancellation", rootfs, ["linger"],
                                          cancel_event=cancelled, ready_event=ready)
    finally:
        canceller.join(timeout=5.5)
    inspect_checks = {}
    for name in ("inspect-first", "inspect-fresh"):
        case = cases[name]
        try:
            payload = json.loads(case["stdout"])
            passed = inspection_passed(payload)
        except (ValueError, AttributeError):
            payload, passed = {}, False
        inspect_checks[name] = {"checks": payload, "passed": passed and case["exit_code"] == 0}
    checks = {
        "host_network_positive_control": positive_control,
        "host_network_unreached": host_network_unreached,
        "public_backing_file_unchanged": (rootfs / "evidence.txt").read_text() == "public-evidence",
        "scratch_not_written_to_host_rootfs": not (rootfs / "tmp/state").exists(),
        "private_host_file_preserved": file_digest(private) == private_digest,
        "inspect_first": inspect_checks["inspect-first"]["passed"],
        "inspect_fresh": inspect_checks["inspect-fresh"]["passed"],
        # Complete well before the detached child's 8-second self-expiry, or the
        # probe would prove only natural exit, not prompt runtime teardown.
        "normal_exit": normal_child_passed(cases["normal-child"]),
        "timeout": cases["timeout"]["status"] == "timeout" and cases["timeout"]["ready_observed"],
        "cancellation": cases["cancellation"]["status"] == "cancelled" and cases["cancellation"]["ready_observed"],
        "cleanup": all(case.get("cleanup_confirmed") is True and
                       not case["surviving_host_processes"] and case["pipe_eof"] and
                       case["runtime_state_empty"] for case in cases.values()),
    }
    result = {"schema_version": "0.1", "checkpoint": "cpu-isolation-smoke",
              "cpu_checks_passed": all(checks.values()), "qualified": False,
              "aggregate_resource_limits_qualified": False, "gpu_execution_tested": False,
              "controls": {"network": "none", "host_unix_sockets": "none",
                           "gpu_devices": "not_exposed", "host_setting_changes": False,
                           "cpu_affinity": sorted(os.sched_getaffinity(0))[:2],
                           "hard_per_process_cpu_seconds": 10, "outer_wall_seconds": 12,
                           "combined_output_bytes": MAX_OUTPUT,
                           "aggregate_cpu_ram_process_limits": "unqualified",
                           "scratch_quota": "unqualified; bounded trusted writes only"},
              "runsc_sha256": file_digest(runsc), "probe_source_sha256": file_digest(source),
              "rootfs_probe_sha256": file_digest(rootfs / "probe"),
              "checks": checks, "inspection_details": inspect_checks, "cases": cases}
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runsc", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = investigate(args.runsc, args.output, Path(__file__).resolve().parents[3])
    print(json.dumps({key: result[key] for key in ("cpu_checks_passed", "qualified", "checks")}))
    return 0 if result["cpu_checks_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
