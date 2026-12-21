"""Harbor environment that runs the agent in an ordinary Kubernetes Pod.

The host drives the Pod with short, repeatable ``kubectl exec`` calls:

* ``exec`` starts the command detached (``setsid``) inside the container; its
  stdout, stderr, pid and exit code live under ``/work/.caesrbench/exec/<id>/``.
  The host polls until it finishes or ``timeout_sec`` passes (then kills the
  process group). A dropped ``kubectl exec`` stream loses nothing: the command
  keeps running and the next poll picks it up.
* Environment variables travel through stdin, never argv.
* Copies use tar over exec; downloads are size-bounded, never follow links and
  only materialise regular files and directories on the host.
* A download whose tar stream was cut or invalid while its source is still in the
  Pod is retried (``$CAESRBENCH_AGENTPOD_DOWNLOAD_RETRIES``, default 2, 0 = off) inside the
  same transfer time bound; each attempt extracts into a fresh staging directory next to the
  destination, moved into place only after the whole stream validated. Retries are recorded
  (events ``download_retry``/``download_retry_not_started``, also to ``queue_log``).
* The download scripts keep the Pod side of the stream open after tar ended
  (stdout closed, exit after ``$CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC``, default 2, 0 = off,
  with tar's exit status), so ``kubectl exec`` does not drop the tail of the stream.

Harbor is optional: without it (e.g. system ``python3``) ``AgentPodEnvironment``
is a plain class with the same public methods.
"""
from __future__ import annotations

import asyncio
import copy
import errno
import inspect
import io
import json
import os
import random
import re
import shlex
import shutil
import stat
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from caesrbench.agentpod import load_slots, podspec
from caesrbench.agentpod import nodes as node_exclusion
from caesrbench.agentpod import sweep as sweep_mod
from caesrbench.agentpod.backend import get_backend, retry_placement, scheduler_present
from caesrbench.agentpod.backend_common import (
    queue_allowance_sec, GATE_CHECK_INTERVAL_SEC, GATE_CONFIRM_SEC, GATE_STALL_FALLBACK_SEC,
    GATE_STALL_SEC, QUEUE_CHECK_INTERVAL_SEC, QUEUE_NOTE_SEC, GateStallWatch, PodBackend, KubeError,
    QueueAllowanceExhausted, QueueWatch, SchedulingGateStalled, call_queue_aware, kueue_termination,
    admission_rejection, pod_end_state, pod_status_message, provisioning_failed_claim,
    provisioning_failure)

try:  # Harbor is only importable from Harbor's own interpreter.
    from harbor.environments.base import BaseEnvironment, ExecResult
    from harbor.environments.capabilities import EnvironmentCapabilities
    HAVE_HARBOR = True
except ImportError:  # pragma: no cover - depends on interpreter
    HAVE_HARBOR = False
    BaseEnvironment = None

    @dataclass
    class ExecResult:  # same fields as harbor.environments.base.ExecResult
        stdout: str | None = None
        stderr: str | None = None
        return_code: int = 0


EXEC_ROOT = '/work/.caesrbench/exec'
TIMEOUT_RC = 124
NONCE_KEY = 'caesrbench-agentpod/create-nonce'
_ENV_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
LOST_RC = 137


class PodSpecError(RuntimeError):
    pass


class VolumeProvisioningFailed(KubeError):
    """One of the Pod's own claims cannot be provisioned on the node another (bound) claim pins it to
    (``kube.provisioning_failure``). ``detail``: the recognition record."""

    def __init__(self, detail: dict):
        self.detail = dict(detail)
        super().__init__(f'volume_provisioning_failed: claim {detail.get("claim")} on node {detail.get("node")}: '
                         f'{detail.get("message")} ({detail.get("count")}x over {detail.get("span_s")} s)')


class AdmissionPermitYield(RuntimeError):
    """the Pod of an admission-permit holder was not scheduled within
    ``load_slots.admission_yield_sec()`` while other drivers wait for a permit. The attempt's Pod is
    deleted (UID-confirmed), the permit given up and the start retried (free, cause
    ``admission_permit_yield``) with the original queue place. ``detail``: the record."""

    def __init__(self, detail: dict):
        self.detail = dict(detail)
        super().__init__(f'admission_permit_yield: not scheduled after {detail.get("held_sec")} s, '
                         f'{detail.get("waiters")} driver(s) waiting for an admission permit')


PERMIT_CHECK_INTERVAL_SEC = 15.0      # between checks of a permit holder's Pod
ADMISSION_YIELD_LIMIT = 500           # yields of one environment (each follows >= the yield time queued)


# Provisioning watch while a Pod with two or more per-run claims waits to start.
PROVISION_CHECK_INTERVAL_SEC = 15.0   # between reads of Pod, claims and claim events
PROVISION_CONFIRM_SEC = 20.0          # the confirmed state must hold on two reads this far apart
WAITER_END_SEC = 120.0                # the old wait must end (it sees the Pod gone) before a replacement


# Init containers whose failure (or not finishing) makes ``start`` retry on another node; a kubelet
# admission rejection (``kube.admission_rejection``), a volume provisioning failure
# and a scheduling gate left on an admitted Pod (``kube.gate_stall``) do too. All share
# START_RETRIES.
RETRY_INIT_CONTAINERS = (podspec.FIREWALL_CONTAINER, podspec.PREP_CONTAINER)
START_RETRIES = 2
QUEUE_MOVE_LIMIT = 40   # queue moves + reclaims before readiness, per environment
GATE_NOTE_SEC = 60.0   # an admitted Pod still gated this long is noted once (event), before any retry


def init_failure_reason(pod: dict | None) -> str | None:
    """Why the Pod's firewall/prep init container failed or did not finish, or ``None`` when
    that is not the cause (no node assigned yet, no such status, or both finished with 0)."""
    if not pod or not ((pod.get('spec') or {}).get('nodeName')):
        return None
    st = pod.get('status') or {}
    for cs in st.get('initContainerStatuses') or []:
        name = cs.get('name')
        if name not in RETRY_INIT_CONTAINERS:
            # with the loader before the firewall (prep, loader, egress-fw) a firewall that has
            # not run yet because the loader has not finished is not a firewall failure. Containers
            # after one that has not succeeded cannot have run (statuses are in spec order).
            t = (cs.get('state') or {}).get('terminated')
            if not (t and t.get('exitCode', 0) == 0):
                break
            continue
        state = cs.get('state') or {}
        term = state.get('terminated') or (cs.get('lastState') or {}).get('terminated')
        if term:
            if term.get('exitCode', 0) == 0:
                continue
            return f'init container {name} failed (exit {term.get("exitCode")}, {term.get("reason")})'
        waiting = (state.get('waiting') or {}).get('reason')
        return f'init container {name} did not finish ({"running" if state.get("running") else waiting or "waiting"})'
    return None


class AgentPodGone(KubeError):
    """the agent Pod is known to be gone or terminated (:meth:`_AgentPodCore.mark_pod_gone`);
    no further command is sent to it and every retry loop stops at its next attempt."""

    def __init__(self, state: dict | None):
        self.state = state or {}
        super().__init__(f'agent Pod gone or terminated; nothing more is sent to it ({self.state.get("why")})')


class TransferLimitError(RuntimeError):
    pass


class SourceRefused(KubeError):
    """A download source that is not copied because of what it is, not because the transfer
    failed. ``kind``: ``link`` (a symbolic link, never followed), ``missing``, ``not_file``
    (``download_file`` of something that is not a regular file), ``not_dir`` or ``special``.
    Callers decide what it means (for a candidate's declared output: a candidate failure)."""

    def __init__(self, source: str, kind: str):
        super().__init__(f'download of {source} refused: WB_{kind.upper()}')
        self.source, self.kind = source, kind


# --------------------------------------------------------------------------- remote scripts
# All scripts take their parameters as positional args (paths and ids only).
LAUNCH = r'''
set -eu
d="$1"
mkdir -p "${d%/*}"
mkdir "$d"
(umask 077; cat > "$d/cmd.sh.tmp")
mv "$d/cmd.sh.tmp" "$d/cmd.sh"
setsid sh -c 'echo $$ > "$1/pid.tmp"; mv "$1/pid.tmp" "$1/pid"; sh "$1/cmd.sh" > "$1/stdout" 2> "$1/stderr" < /dev/null; echo $? > "$1/exit.tmp"; mv "$1/exit.tmp" "$1/exit"' wb-exec "$d" > /dev/null 2>&1 < /dev/null &
i=0
while [ ! -f "$d/pid" ] && [ "$i" -lt 200 ]; do sleep 0.05; i=$((i+1)); done
[ -f "$d/pid" ] && echo "WB_STARTED $(cat "$d/pid")"
'''

# Prints exactly one status line.
POLL = r'''
d="$1"
if [ -f "$d/exit" ]; then echo "WB_EXIT $(cat "$d/exit")"
elif [ -f "$d/pid" ] && kill -0 "$(cat "$d/pid")" 2>/dev/null; then echo WB_RUNNING
elif [ -f "$d/exit" ]; then echo "WB_EXIT $(cat "$d/exit")"
elif [ -f "$d/pid" ]; then echo WB_LOST
elif [ -d "$d" ]; then echo WB_STARTING
else echo WB_MISSING
fi
'''

STATE = r'''
d="$1"
if [ -f "$d/pid" ]; then echo WB_HAS_PID; elif [ -d "$d" ]; then echo WB_NO_PID; else echo WB_NO_DIR; fi
'''

KILL_GROUP = r'''
d="$1"
p=$(cat "$d/pid" 2>/dev/null) || exit 0
kill -s KILL -- "-$p" 2>/dev/null; kill -s KILL "$p" 2>/dev/null; echo WB_KILLED
'''

# kill(-1) signals every process this uid may signal in the container's PID
# namespace, except the caller and PID 1 (the idle main process). The count of
# survivors ignores zombies and PID 1's own respawned idle `sleep 3600`.
KILL_ALL = r'''
for i in 1 2 3; do kill -s STOP -- -1 2>/dev/null; kill -s KILL -- -1 2>/dev/null; done
sleep 0.2
n=0
for d in /proc/[0-9]*; do
  p=${d#/proc/}
  [ "$p" = 1 ] && continue
  [ "$p" = "$$" ] && continue
  s=$(exec 2>/dev/null; while read -r k v r; do case "$k" in State:) st=$v;; PPid:) pp=$v;; Uid:) echo "$v $st $pp"; break;; esac; done < "$d/status")
  case "$s" in
    ""|"1000 Z"*) continue ;;
    1000\ *\ 1) [ "$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null)" = "sleep 3600 " ] && continue ;;
    1000\ *) ;;
    *) continue ;;
  esac
  n=$((n+1))
  echo "WB_LEFT $p $s $(tr '\0' ' ' < "$d/cmdline" 2>/dev/null | head -c 120)"
done
echo "WB_REMAINING $n"
'''

CAT_BOUNDED = r'''f="$1"; n="$2"; [ -f "$f" ] && head -c "$n" "$f"; exit 0'''

UPLOAD = r'''mkdir -p -- "$1" && cd -- "$1" && exec tar -x -f - --no-same-owner'''
DOWNLOAD_DIR = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" && exec tar -c -f - .'''
CLASSIFY = r'''if [ -L "$1" ]; then echo WB_LINK; elif [ ! -e "$1" ]; then echo WB_MISSING
elif [ -f "$1" ]; then echo WB_FILE; elif [ -d "$1" ]; then echo WB_DIR; else echo WB_SPECIAL; fi'''
DOWNLOAD_FILE = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; [ -f "$1" ] || { echo "WB_NOT_FILE" >&2; exit 4; }
cd -- "$(dirname -- "$1")" && exec tar -c -f - -- "$(basename -- "$1")"'''
# Selected files of one directory tree in ONE tar stream: the relative names come on
# stdin, one per line (``./a/b``: never read as an option). No recursion, links are archived as links (never followed; the
# host refuses them), a file that vanished in between is skipped (``--ignore-failed-read``).
DOWNLOAD_LIST = r'''[ -L "$1" ] && { echo "WB_LINK" >&2; exit 3; }; cd -- "$1" || exit 4
exec tar -c -f - --no-recursion --ignore-failed-read -T -'''

# ``kubectl exec`` can lose the last few MB of a download's stdout when the remote command
# exits while that output is still in flight (rc 0, empty stderr, stream a few MB short). The remote
# shell therefore runs tar as a child, keeps its exit status, closes its stdout (the container
# runtime sees end-of-file on the stream while the process is still alive, so it can hand over the
# rest) and waits ``$CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC`` seconds before it exits with tar's
# status. Nothing else changes: the same tar stream, the same markers and exit statuses before tar
# runs. 0 sends exactly the scripts above. The download retry stays as the safety net.
DOWNLOAD_DRAIN_ENV = 'CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC'
DOWNLOAD_DRAIN_DEFAULT = 2.0
DOWNLOAD_DRAIN_MAX = 30.0


def download_drain_sec() -> float:
    """``$CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC`` (0..30 seconds; unset or empty: 2; 0: today's
    download scripts unchanged)."""
    raw = (os.environ.get(DOWNLOAD_DRAIN_ENV) or '').strip()
    if not raw:
        return DOWNLOAD_DRAIN_DEFAULT
    try:
        sec = float(raw)
    except ValueError:
        sec = -1.0
    if not 0.0 <= sec <= DOWNLOAD_DRAIN_MAX:     # also refuses nan and inf
        raise ValueError(f'{DOWNLOAD_DRAIN_ENV}={raw!r} is not a number of seconds from 0 to '
                         f'{DOWNLOAD_DRAIN_MAX:g}')
    return sec


def drained_script(script: str, sec: float) -> str:
    """``script`` (one of the DOWNLOAD_* scripts, ending in ``exec tar -c ...``) with tar run as a child
    whose status is kept, stdout closed and a pause of ``sec`` seconds before the exit.
    ``sec`` 0: ``script`` itself, unchanged."""
    if not sec:
        return script
    head, sep, tar = script.rpartition('exec tar -c ')
    if not sep or '\n' in tar:
        raise ValueError('not a download script ending in "exec tar -c ..."')
    n = f'{sec:.3f}'.rstrip('0').rstrip('.')      # plain decimal (no exponent) for sleep
    return f'{head}{{ tar -c {tar}; rc=$?; exec 1>&-; sleep {n}; exit $rc; }}'


def download_script(script: str) -> str:
    """The download script sent to the Pod under the current drain setting."""
    return drained_script(script, download_drain_sec())


def _abs_posix(path: str) -> str:
    p = PurePosixPath(path)
    if not p.is_absolute() or '..' in p.parts:
        raise ValueError(f'container path must be absolute without "..": {path!r}')
    return str(p)


def build_command_script(command: str, cwd: str | None, env: dict[str, str]) -> bytes:
    """Script sent on stdin: it deletes itself, exports env, cds and runs the command."""
    lines = ['rm -f -- "$0"', 'umask 022']
    for k, v in env.items():
        if not _ENV_NAME.fullmatch(k):
            raise ValueError(f'invalid environment variable name {k!r}')
        lines.append(f'export {k}={shlex.quote(str(v))}')
    if cwd:
        lines.append(f'cd -- {shlex.quote(cwd)} || exit 1')
    lines.append(f'c={shlex.quote(command)}')
    lines.append('if command -v bash >/dev/null 2>&1; then exec bash -c "$c"; else exec sh -c "$c"; fi')
    return ('\n'.join(lines) + '\n').encode()


class _BoundedReader(io.RawIOBase):
    def __init__(self, raw, limit: int):
        self.raw, self.limit, self.count = raw, limit, 0

    def readable(self):
        return True

    def readinto(self, b):
        data = self.raw.read(len(b))
        self.count += len(data)
        if self.count > self.limit:
            raise TransferLimitError(f'transfer exceeded {self.limit} bytes')
        b[:len(data)] = data
        return len(data)


def _member_parts(name: str) -> list[str] | None:
    parts = [p for p in PurePosixPath(name).parts if p not in ('', '.')]
    if name.startswith('/') or any(p == '..' for p in parts):
        return None
    return parts


def _ensure_dir(root: Path, parts: list[str]) -> Path:
    cur = root
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            os.mkdir(cur, 0o755)
            continue
        if not stat.S_ISDIR(st.st_mode):
            raise TransferLimitError(f'refusing to write through non-directory {cur}')
    return cur


def safe_extract(fileobj, dest: Path, *, max_bytes: int, max_members: int = 100000,
                 single_file_target: Path | None = None, names: list | None = None,
                 require_end: bool = False, progress: dict | None = None) -> dict:
    """Extract an untrusted tar stream: regular files and dirs only, no links,
    nothing outside ``dest``, bounded size and member count. ``names`` (optional list) receives
    the relative path of every regular file written, in stream order.

    ``require_end`` -- a stream that stops without the end-of-archive block (Python's
    tarfile silently accepts a stream cut exactly at a member boundary or inside a header) raises
    ``tarfile.ReadError``. ``progress`` (optional dict) receives ``stream_bytes``, the raw bytes
    read from ``fileobj``, also when extraction fails."""
    # Stream bound: the data bound plus tar overhead (per member a 512-byte header, up to 511
    # bytes of padding and up to two extra header blocks for long names). The data itself is
    # still bounded by ``max_bytes`` below.
    bounded = _BoundedReader(fileobj, max_bytes + (1 << 20) + 2048 * int(max_members))
    try:
        return _safe_extract(io.BufferedReader(bounded, 1 << 16), dest, max_bytes=max_bytes,
                             max_members=max_members, single_file_target=single_file_target,
                             names=names, require_end=require_end)
    finally:
        if progress is not None:
            progress['stream_bytes'] = bounded.count


def _safe_extract(reader, dest: Path, *, max_bytes: int, max_members: int,
                  single_file_target: Path | None, names: list | None, require_end: bool) -> dict:
    files = dirs = 0
    total = 0
    skipped: list[str] = []
    with tarfile.open(fileobj=reader, mode='r|') as tf:
        for i, m in enumerate(tf):
            if i >= max_members:
                raise TransferLimitError(f'more than {max_members} tar members')
            parts = _member_parts(m.name)
            if parts is None:
                skipped.append(m.name)
                continue
            if single_file_target is not None:
                if not m.isreg():
                    skipped.append(m.name)
                    continue
                out_path = single_file_target
                out_path.parent.mkdir(parents=True, exist_ok=True)
            elif m.isdir():
                _ensure_dir(dest, parts)
                dirs += 1
                continue
            elif m.isreg() and parts:
                out_path = _ensure_dir(dest, parts[:-1]) / parts[-1]
            else:
                skipped.append(m.name)
                continue
            total += m.size
            if total > max_bytes:
                raise TransferLimitError(f'download exceeded {max_bytes} bytes')
            mode = 0o755 if m.mode & 0o111 else 0o644
            fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
            with os.fdopen(fd, 'wb') as out:
                src = tf.extractfile(m)
                for chunk in iter(lambda: src.read(1 << 20), b''):
                    out.write(chunk)
            os.chmod(out_path, mode, follow_symlinks=False)
            files += 1
            if names is not None:
                names.append('/'.join(parts))
        if require_end:
            # After the last member tarfile reads one more 512-byte block: all zeros at a real
            # end of archive; empty or short when the stream was cut.
            pos = getattr(tf.fileobj, 'pos', None)
            if isinstance(pos, int) and pos - tf.offset < tarfile.BLOCKSIZE:
                raise tarfile.ReadError('unexpected end of data (no end-of-archive block)')
    return {'files': files, 'dirs': dirs, 'bytes': total, 'skipped': skipped}


# --------------------------------------------------------------------------- download retry
DOWNLOAD_RETRIES_ENV = 'CAESRBENCH_AGENTPOD_DOWNLOAD_RETRIES'
DOWNLOAD_RETRIES_DEFAULT = 2
DOWNLOAD_RETRIES_MAX = 2
DOWNLOAD_RETRY_PAUSES = (2.0, 5.0)     # seconds before the 2nd and the 3rd attempt
DOWNLOAD_RETRY_MIN_SEC = 1.0           # never start an attempt with less time than this


def download_retries() -> int:
    """``$CAESRBENCH_AGENTPOD_DOWNLOAD_RETRIES``: retries of a download whose tar stream was cut
    or invalid while the source is still there (0..2; unset or empty: 2; 0: no retry, a single
    transfer attempt)."""
    raw = (os.environ.get(DOWNLOAD_RETRIES_ENV) or '').strip()
    if not raw:
        return DOWNLOAD_RETRIES_DEFAULT
    try:
        n = int(raw)
    except ValueError:
        n = -1
    if not 0 <= n <= DOWNLOAD_RETRIES_MAX:
        raise ValueError(f'{DOWNLOAD_RETRIES_ENV}={raw!r} is not an integer from 0 to {DOWNLOAD_RETRIES_MAX}')
    return n


class _StreamInvalid(Exception):
    """One attempt's tar stream was cut or invalid while the source is still there: retryable.
    ``error``: the exception raised when no further attempt is made; ``cause``: the tar error."""

    def __init__(self, error: Exception, cause: BaseException):
        super().__init__(str(error))
        self.error, self.cause = error, cause


def _place_file(src: Path, dst: Path) -> None:
    """Move a staged regular file to ``dst``; refuses what a direct extraction refused (writing
    through a link: ``O_NOFOLLOW``; over a directory)."""
    try:
        st = os.lstat(dst)
    except FileNotFoundError:
        st = None
    if st is not None and stat.S_ISLNK(st.st_mode):
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(dst))
    if st is not None and stat.S_ISDIR(st.st_mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(dst))
    os.replace(src, dst)


def _merge_tree(src: Path, dst: Path) -> None:
    """Move the staged tree ``src`` (regular files and directories only) into the existing
    directory ``dst``; never writes through a link or another non-directory."""
    for name in sorted(os.listdir(src)):
        s, d = src / name, dst / name
        if stat.S_ISDIR(os.lstat(s).st_mode):
            try:
                st = os.lstat(d)
            except FileNotFoundError:
                os.rename(s, d)
                continue
            if not stat.S_ISDIR(st.st_mode):
                raise TransferLimitError(f'refusing to write through non-directory {d}')
            _merge_tree(s, d)
        else:
            _place_file(s, d)


class _AgentPodCore:
    """Harbor-independent implementation. All public methods are async."""

    pod_gone: dict | None = None      # class default: also for objects built without __init__
    # Class defaults, as above. ``load_gate``: the caller's ``before_ready`` loads materials
    # under a host load slot; then (unless ``load_slots.admission_gate_enabled()`` is False) each start
    # attempt takes an admission permit before the Pod is created and keeps it until ``before_ready``
    # returned (load finished) or the attempt ended. ``load_gate_allowance_sec``: the load-slot wait
    # allowance the caller gives its load (None: ``load_slots.slot_wait_allowance_sec()``); the permit
    # wait is charged to it. ``admission_permits``: one record per permit taken.
    load_gate = False
    load_gate_allowance_sec: float | None = None
    admission_permits: list | None = None
    permit_check_interval_sec = PERMIT_CHECK_INTERVAL_SEC
    _permit = None
    _permit_rec: dict | None = None
    _permit_stem: str | None = None
    _permit_yielded: int | None = None
    _gate_charged_s = 0.0             # allowance used waiting for permits since the last finished load
    _gate_total_s = 0.0               # every permit wait of this environment (all attempts)
    _admission_queue_s = 0.0          # the queue-attributed part of it (also in queue_used_s)
    # Class defaults, as above: seconds waited before a create call for room in ``training``
    # or a borrow queue (``borrow.QueuePlanner.choose_initial_waiting``), all attempts; also in
    # ``queue_used_s`` (the same per-logical-Pod queue allowance). ``_borrow_wait_t0``: the wait in progress.
    _borrow_wait_s = 0.0
    _borrow_wait_t0: float | None = None
    _queue_chosen = False
    _gate_wait_t0: float | None = None

    def __init__(self, *, order_id: str, name: str | None = None,
                 image: str = podspec.DEFAULT_IMAGE, egress=(), workspace_size: str = '2Gi',
                 cpu='1', memory='2Gi', ephemeral_storage='1Gi', pod_env: dict | None = None,
                 extra_volumes=(), extra_mounts=(), queue: str = 'training',
                 active_deadline_seconds: int | None = None, pod_spec: dict | None = None,
                 kube: PodBackend | None = None, ready_timeout_sec: float = 900,
                 poll_interval_sec: float = 2.0, max_output_bytes: int = 8 << 20,
                 max_transfer_bytes: int = 1 << 30, transfer_timeout_sec: float = 600,
                 transport_failure_sec: float = 300, delete_timeout_sec: float = 180,
                 start_retries: int = START_RETRIES):
        self.order_id = order_id
        self.pod_name = name or f'{podspec.NAME_PREFIX}{order_id}-{uuid.uuid4().hex[:8]}'
        self.pod_spec = copy.deepcopy(pod_spec) if pod_spec else podspec.build_agent_pod(
            name=self.pod_name, order_id=order_id, image=image, egress=egress,
            workspace_size=workspace_size, cpu=cpu, memory=memory,
            ephemeral_storage=ephemeral_storage, env=pod_env, extra_volumes=extra_volumes,
            extra_mounts=extra_mounts, queue=queue,
            active_deadline_seconds=active_deadline_seconds)
        self.pod_name = self.pod_spec['metadata']['name']
        self._nonce = uuid.uuid4().hex
        self.pod_spec['metadata'].setdefault('annotations', {})[NONCE_KEY] = self._nonce
        self.kube = kube or get_backend()
        self.ready_timeout_sec = ready_timeout_sec
        self.poll_interval_sec = poll_interval_sec
        self.max_output_bytes = max_output_bytes
        self.max_transfer_bytes = max_transfer_bytes
        self.max_transfer_members = 100000      # tar entries per download (files + dirs)
        self.transfer_timeout_sec = transfer_timeout_sec
        self.transport_failure_sec = transport_failure_sec
        self.delete_timeout_sec = delete_timeout_sec
        self.exec_root = EXEC_ROOT
        self.pod_uid: str | None = None
        # set by mark_pod_gone(); every call into the container then raises AgentPodGone.
        self.pod_gone: dict | None = None
        self.pvc_uid: str | None = None
        self.pvc_uids: dict[str, str] = {}   # claim name -> uid, every generic ephemeral volume
        # Optional ``async before_ready(env)``: runs after the Pod is created and before
        # waiting for readiness (e.g. to stream materials into a loader init container).
        self.before_ready = None
        self.events: list[dict] = []
        # Set when ``start`` fails after the create call: {'error', 'pod_status'} (bounded).
        self.start_failure: dict | None = None
        # ``start`` retries on another node (at most ``start_retries`` times in total) when the
        # firewall/prep init container failed or did not finish, or the node's kubelet rejected the
        # Pod at admission. One record per attempt: attempt, pod_uid, node, outcome ('ready'/
        # 'failed'), reason, cause ('init_failure'/'admission_rejected'/None), seconds, retry
        # (eligible), deleted, pvc_uids, retried (a replacement was created) or retry_refused.
        self.start_retries = int(start_retries)
        self.start_attempts: list[dict] = []
        # Intent records: name, claims and labels of every Pod this environment is about
        # to create, recorded before the create request. Callers point ``intents.path`` at the run's
        # evidence (``intents.jsonl``) or share one ``Intents`` per run; cleanups sweep from them.
        self.intents = sweep_mod.Intents()
        # watch for a per-run claim that cannot be provisioned on the node a bound claim pins the
        # Pod to (0 disables); evidence of a failure whose node could not be told: provisioning_unresolved.
        self.provision_check_interval_sec = PROVISION_CHECK_INTERVAL_SEC
        self.provision_confirm_sec = PROVISION_CONFIRM_SEC
        self.provisioning_unresolved: dict | None = None
        # watch for a scheduling gate left on the Pod after its Kueue Workload was admitted
        # (``kube.gate_stall``; ``gate_stall_sec`` 0 disables). Never fires while waiting for admission.
        self.gate_stall_sec = GATE_STALL_SEC
        self.gate_fallback_sec = GATE_STALL_FALLBACK_SEC
        self.gate_check_interval_sec = GATE_CHECK_INTERVAL_SEC
        self.gate_confirm_sec = GATE_CONFIRM_SEC
        # time the Pod waits in the Kueue queue for quota (``kube.quota_queued``) is not charged
        # to the start wait; it is bounded by ``queue_allowance_sec`` (None: the scheduling policy's
        # per-logical-Pod value, ``kube.queue_allowance_sec``), cumulative over every attempt of this
        # environment (``queue_used_s``). ``queue_watch``: the current attempt's watch (callers' own
        # waits in ``before_ready`` pass it on). ``queue_log(kind, **fields)``: optional live evidence
        # sink (e.g. the run's phase log) besides ``events``.
        self.queue_allowance_sec: float | None = None
        self.queue_used_s = 0.0
        self.queue_watch: QueueWatch | None = None
        self.queue_log = None
        self.queue_check_interval_sec = QUEUE_CHECK_INTERVAL_SEC
        self.queue_note_sec = QUEUE_NOTE_SEC
        # borrow-queue fallback (``borrow.QueuePlanner``, created at the first start when
        # None) and the run's/case's ``borrow.QueueGroup`` (or None). Queue moves and reclaims before
        # the Pod was ready recreate the Pod without using ``start_retries`` (at most
        # ``queue_move_limit`` of them).
        self.queue_planner = None
        self.queue_group = None
        self.queue_move_limit = QUEUE_MOVE_LIMIT
        self.workload_name: str | None = None

    # ------------------------------------------------------------------ helpers
    def _event(self, kind: str, **fields):
        self.events.append({'t': time.time(), 'event': kind, **fields})

    def _merged_env(self, env: dict | None) -> dict:
        return dict(env or {})

    def _queue_event(self, kind: str, **fields):
        self._event(kind, **fields)
        sink = getattr(self, 'queue_log', None)
        if sink is not None:
            try:
                sink(kind, **fields)
            except Exception:  # noqa: BLE001 - evidence only
                pass


    def _check_user(self, user):
        if user is None or user == podspec.AGENT_UID or user == str(podspec.AGENT_UID):
            return
        if user in ('root', 0, '0'):
            raise PermissionError('agent Pod container is non-root (uid 1000); '
                                  'user="root" is not available')
        raise ValueError(f'agent Pod runs only as uid 1000; cannot run as user {user!r}')

    def mark_pod_gone(self, state: dict | None = None) -> None:
        """the controller knows the Pod is gone or terminal. Every later container call
        (and every attempt of a retry loop already running in a worker thread) raises
        :class:`AgentPodGone` instead of retrying until ``transport_failure_sec``."""
        self.pod_gone = dict(state or {'why': 'marked'})
        self._event('pod_gone_marked', why=self.pod_gone.get('why'))

    def _alive(self) -> None:
        if self.pod_gone is not None:
            raise AgentPodGone(self.pod_gone)

    def _exec(self, script: str, *args: str, stdin: bytes | None = None,
              timeout: float | None = None):
        self._alive()
        return self.kube.exec(self.pod_name, ['sh', '-c', script, 'wb', *args], stdin=stdin,
                              timeout=timeout, container=podspec.MAIN_CONTAINER)

    def _require_started(self):
        if not self.pod_uid:
            raise RuntimeError('environment not started')

    # ------------------------------------------------------------------ lifecycle
    async def start(self, force_build: bool = False) -> None:
        """Create the Pod and wait until it is ready. If the firewall/prep init container fails
        or does not finish, or the node's kubelet rejects the Pod at admission (``OutOfcpu`` etc.,
        no container ran), or a per-run claim cannot be provisioned, or the admitted Pod keeps a
        scheduling gate, the Pod is deleted (UID-confirmed, also its PVCs) and created again
        with its node (if known) excluded, at most ``start_retries`` times; every attempt is recorded in
        ``start_attempts`` and as a ``start_attempt`` event. The last failure is raised."""
        borrow = apply_queue = None
        if scheduler_present(self.kube):     # queues and borrowing exist only with a cluster scheduler
            from caesrbench.agentpod import borrow
            from caesrbench.agentpod.pool import apply_queue   # queue + matching node-pool rule
        # off (default, CAESRBENCH_BORROW not 1): no planner, so no move, no reclaim recreate, no
        # extra reads; a planner set by the caller (tests) is used as given
        if getattr(self, 'queue_planner', None) is None and borrow is not None and borrow.enabled():
            self.queue_planner = borrow.QueuePlanner(self.kube, log=self._queue_event,
                                                     group=getattr(self, 'queue_group', None))
            group = getattr(self, 'queue_group', None)
            if group is not None and not self.start_attempts:
                apply_queue(self.pod_spec, group.initial_queue(borrow.pod_gpus(self.pod_spec)))
        free = ('queue_move', 'reclaimed_before_ready', 'admission_permit_yield')
        while True:
            try:
                await self._start_once()
                self.start_failure = None
                return
            except Exception:  # noqa: BLE001 - cancellation (BaseException) is never retried
                last = self.start_attempts[-1] if self.start_attempts else {}
                counted = sum(1 for a in self.start_attempts if a.get('cause') not in free)
                yields = sum(1 for a in self.start_attempts if a.get('cause') == 'admission_permit_yield')
                moves = len(self.start_attempts) - counted - yields
                if last.get('cause') == 'admission_permit_yield' and yields > ADMISSION_YIELD_LIMIT:
                    last['retry_refused'] = 'admission permit yield limit reached'
                    raise
                if last.get('cause') in free:
                    if moves > getattr(self, 'queue_move_limit', QUEUE_MOVE_LIMIT):
                        last['retry_refused'] = 'queue move limit reached'
                        raise
                    if last.get('cause') == 'queue_move':
                        apply_queue(self.pod_spec, last['queue_move']['to_queue'])
                        if last['queue_move']['to_queue'] != borrow.TRAINING and self.queue_planner.group:
                            self.queue_planner.group.moved(last['queue_move']['to_queue'], self.pod_name)
                    if not last.get('retry') or not await self._prepare_retry(last):
                        raise
                    continue
                if (counted > self.start_retries or not last.get('retry')
                        or not await self._prepare_retry(last)):
                    raise

    async def _prepare_retry(self, last: dict) -> bool:
        """After a failed attempt (Pod already deleted by UID): exclude its node and reset the
        object identity. False when the old Pod or a same-named PVC may still exist."""
        if not last.get('deleted'):
            return False
        for claim, uid in (last.get('pvc_uids') or {}).items():   # every per-run claim, also a bound one
            try:
                await asyncio.to_thread(self.kube.delete, claim, uid, 'pvc')
            except Exception:  # noqa: BLE001 - already gone or not ours: the wait below decides
                pass
        for claim in self.ephemeral_claims():   # the new Pod's claims reuse these names
            deadline = time.monotonic() + 120
            while True:
                try:
                    present = await asyncio.to_thread(self.kube.get_uid, claim, 'pvc')
                except KubeError:
                    present = 'unknown'
                if present is None:
                    break
                if time.monotonic() >= deadline:
                    last['retry_refused'] = f'pvc {claim} still present'
                    return False
                await asyncio.sleep(2)
        placement = retry_placement(last['node'], self.kube)
        if placement['excluded_node']:
            node_exclusion.add_excluded(self.pod_spec, [placement['excluded_node']])
        self.provisioning_unresolved = None
        errors = podspec.check_agent_pod(self.pod_spec)
        if errors:
            last['retry_refused'] = '; '.join(errors)[:300]
            return False
        self._nonce = uuid.uuid4().hex
        self.pod_spec['metadata'].setdefault('annotations', {})[NONCE_KEY] = self._nonce
        self.pod_uid = None
        self.pvc_uid = None
        self.pvc_uids = {}
        last['retried'] = True
        last.update(placement)
        return True

    def _record_attempt(self, **fields) -> dict:
        rec = {'attempt': len(self.start_attempts) + 1, **fields}
        self.start_attempts.append(rec)
        self._event('start_attempt', **rec)
        return rec

    # ------------------------------------------------------------------ admission permits
    def admission_wait_s(self) -> float:
        """Seconds this environment waited for admission permits (all attempts, the current wait
        included), both attributions."""
        t0 = getattr(self, '_gate_wait_t0', None)
        return float(getattr(self, '_gate_total_s', 0.0)) + (time.monotonic() - t0 if t0 is not None else 0.0)

    def admission_wait_outside_queue_s(self) -> float:
        """:meth:`admission_wait_s` without the finished waits' queue-attributed part, which is already
        in ``queue_used_s`` (and so in the queue watch's ``used_sec``). A caller that extends its own
        wait by the queue watch's seconds adds this, and counts no second twice."""
        return self.admission_wait_s() - float(getattr(self, '_admission_queue_s', 0.0))

    def admission_record(self) -> dict | None:
        """Run evidence: whether the gate was on for this environment and its permit waits."""
        if not getattr(self, 'load_gate', False):
            return None
        return {'gate': self._gated(), 'permits': [dict(r) for r in (self.admission_permits or [])],
                'wait_s': round(self.admission_wait_s(), 3),
                'queue_attributed_s': round(float(getattr(self, '_admission_queue_s', 0.0)), 3)}

    def queue_record(self) -> dict | None:
        """The current attempt's queue record, or ``None`` before the first create. With
        queue-attributed permit waiting, ``admission_queue_s`` (included in ``queued_total_s``)."""
        w = getattr(self, 'queue_watch', None)
        rec = w.record() if w is not None else None
        q = float(getattr(self, '_admission_queue_s', 0.0))
        if q:
            rec = dict(rec or {'pod': self.pod_name, 'queued_total_s': round(self.queue_used_s, 1)})
            rec['admission_queue_s'] = round(q, 3)
        b = float(getattr(self, '_borrow_wait_s', 0.0))
        if b:                                 # included in queued_total_s
            rec = dict(rec or {'pod': self.pod_name, 'queued_total_s': round(self.queue_used_s, 1)})
            rec['borrow_wait_s'] = round(b, 3)
        return rec

    # ------------------------------------------------------------------ borrow wait
    def borrow_wait_current_s(self) -> float:
        """Seconds of the wait for room in progress (0 when none). Finished waits are in
        ``queue_used_s`` already."""
        t0 = getattr(self, '_borrow_wait_t0', None)
        return max(0.0, time.monotonic() - t0) if t0 is not None else 0.0

    async def _borrow_choose(self) -> None:
        """Before the admission permit and the create call: with the wait on
        (``borrow.wait_on``), a GPU Pod waits until ``training`` or a borrow queue allows it and gets that
        queue. Not for the replacement made by a queue move (it keeps the move's queue). The wait is
        charged to the queue allowance (``queue_used_s``, ``_borrow_wait_s``); used up: attempt recorded
        (``queue_allowance_exhausted``, nothing created) and :class:`QueueAllowanceExhausted` raised."""
        planner = getattr(self, 'queue_planner', None)
        last = self.start_attempts[-1] if self.start_attempts else {}
        self._queue_chosen = False
        if (planner is None or not getattr(planner, 'waits', False) or last.get('cause') == 'queue_move'):
            return
        q_allow = queue_allowance_sec(getattr(self, 'queue_allowance_sec', None))
        budget = max(0.0, q_allow - float(getattr(self, 'queue_used_s', 0.0)))
        t = self._borrow_wait_t0 = time.monotonic()
        waits_before = len(planner.wait_log)
        res = None

        def account() -> float:              # only a real wait (a blocked first poll) is charged
            w = time.monotonic() - t
            self._borrow_wait_t0 = None
            if len(planner.wait_log) > waits_before:
                self._borrow_wait_s = float(getattr(self, '_borrow_wait_s', 0.0)) + w
                self.queue_used_s = float(getattr(self, 'queue_used_s', 0.0)) + w
            return w
        from caesrbench.agentpod.borrow import BorrowWaitExhausted
        try:
            res = await planner.choose_initial_waiting(self.pod_spec, self.pod_name, budget_sec=budget)
        except BorrowWaitExhausted as e:
            w = account()
            detail = {'pod': self.pod_name, 'pod_uid': None, 'queued_s': 0.0,
                      'queued_total_s': round(self.queue_used_s, 1), 'allowance_s': q_allow,
                      'borrow_wait_s': round(self._borrow_wait_s, 3), 'reason': 'borrow_wait',
                      'message': str(e)[:300], 'workload': None, 'borrow': e.record}
            self._record_attempt(pod_uid=None, node=None, outcome='failed', reason=str(e)[:500],
                                 cause='queue_allowance_exhausted', seconds=round(w, 3), retry=False,
                                 deleted=True, queue=detail, created=False)
            self._queue_event('queue_allowance_exhausted', **detail)
            raise QueueAllowanceExhausted(detail) from e
        finally:
            if self._borrow_wait_t0 is not None:
                account()
        if res is None:                       # no GPU / direct start off
            return
        self._queue_chosen = True
        errors = podspec.check_agent_pod(self.pod_spec)
        if errors:
            raise PodSpecError('refusing to launch agent Pod: ' + '; '.join(errors))

    async def _borrow_recheck(self) -> bool:
        """After a permit wait of at least one poll interval the decision made before it may be
        stale: decide once more (no wait). False: no room now; the caller gives the permit back and
        waits again without it."""
        planner = getattr(self, 'queue_planner', None)
        rec = getattr(self, '_permit_rec', None)
        if (not self._queue_chosen or planner is None or getattr(self, '_permit', None) is None or rec is None
                or float(rec.get('waited_sec') or 0.0) < float(planner.conf.get('wait_poll_sec') or 30.0)):
            return True
        dec, blocked = await asyncio.to_thread(planner.decide_initial, self.pod_spec, self.pod_name)
        if dec is None:
            return True
        if blocked is not None:
            out = dict(dec, decision='recheck_wait', blocked=blocked, permit_waited_sec=rec.get('waited_sec'))
            out.pop('queue', None)
            out.pop('priority_class', None)
            planner.decisions.append(out)
            planner._emit('borrow_decision', **out)
            return False
        dec['recheck_after_permit'] = True
        planner.apply_initial(self.pod_spec, dec)
        errors = podspec.check_agent_pod(self.pod_spec)
        if errors:
            raise PodSpecError('refusing to launch agent Pod: ' + '; '.join(errors))
        return True

    def _gated(self) -> bool:
        return bool(getattr(self, 'load_gate', False)) and load_slots.admission_gate_enabled()

    async def _admission_acquire(self) -> None:
        """Before the create call of a gated attempt: (after a yield: step aside until a waiter behind
        took the permit given up) wait for an admission permit in arrival order, charged to the
        load-slot wait allowance. Raises :class:`load_slots.LoadSlotTimeout` (attempt recorded, no Pod
        created) when the allowance is used up."""
        if not self._gated():
            return
        if self.admission_permits is None:
            self.admission_permits = []
        if self._permit_stem is None:
            self._permit_stem = load_slots.new_stem()
        allowance = load_slots.slot_wait_allowance_sec(getattr(self, 'load_gate_allowance_sec', None))
        poll = load_slots.POLL_SEC
        t = self._gate_wait_t0 = time.monotonic()
        stepped = 0.0
        try:
            if self._permit_yielded is not None:
                pdir, index = load_slots.permit_dir(), self._permit_yielded
                self._permit_yielded = None
                end = t + load_slots.STEP_ASIDE_SEC
                while time.monotonic() < end and time.monotonic() - t + self._gate_charged_s < allowance:
                    if (await asyncio.to_thread(load_slots.held_by_other, pdir, index)
                            or not await asyncio.to_thread(load_slots.live_waiters, pdir)):
                        break
                    await asyncio.sleep(poll * random.uniform(0.25, 0.75))
                stepped = time.monotonic() - t
            q_allow = queue_allowance_sec(getattr(self, 'queue_allowance_sec', None))
            permit = load_slots.admission_permit(
                f'admit {self.pod_name}', stem=self._permit_stem, charged_sec=self._gate_charged_s + stepped,
                timeout_sec=allowance, poll_sec=poll,
                queue_budget_sec=max(0.0, q_allow - float(getattr(self, 'queue_used_s', 0.0))))

            def account():                    # the two parts of this wait (step-aside: load-slot side)
                waited = time.monotonic() - t
                q = min(permit.queue_attr_sec, waited)
                self._gate_charged_s += waited - q
                self._gate_total_s += waited
                self._admission_queue_s = float(getattr(self, '_admission_queue_s', 0.0)) + q
                self.queue_used_s = float(getattr(self, 'queue_used_s', 0.0)) + q
                self._gate_wait_t0 = None
                return waited, q
            try:
                info = await permit.__aenter__()
            except load_slots.LoadSlotTimeout as e:
                waited, q = account()
                e.detail['queue_attributed_sec'] = round(q, 3)        # addition
                rec = e.record()
                self._record_attempt(pod_uid=None, node=None, outcome='failed', reason=str(e)[:500],
                                     cause=load_slots.EXHAUSTED_REASON, seconds=round(waited, 3), retry=False,
                                     deleted=True, load_slot=rec, created=False)
                self._queue_event(load_slots.EXHAUSTED_REASON, pod=self.pod_name, uid=None, **rec)
                raise
            except load_slots.PermitQueueExhausted as e:
                waited, q = account()
                detail = {'pod': self.pod_name, 'pod_uid': None, 'queued_s': 0.0,
                          'queued_total_s': round(self.queue_used_s, 1), 'allowance_s': q_allow,
                          'admission_queue_s': round(self._admission_queue_s, 3),
                          'reason': 'admission_permit', 'message': str(e)[:300], 'workload': None}
                self._record_attempt(pod_uid=None, node=None, outcome='failed', reason=str(e)[:500],
                                     cause='queue_allowance_exhausted', seconds=round(waited, 3), retry=False,
                                     deleted=True, queue=detail, created=False)
                self._queue_event('queue_allowance_exhausted', **detail)
                raise QueueAllowanceExhausted(detail) from e
        except BaseException:
            if self._gate_wait_t0 is not None:
                self._gate_total_s += time.monotonic() - self._gate_wait_t0
                self._gate_wait_t0 = None
            raise
        waited, q = account()
        self._permit = permit
        self._permit_rec = rec = {
            'attempt': len(self.start_attempts) + 1, 'index': info.index, 'permits': permit.n,
            'waited_sec': round(waited, 3), 'step_aside_sec': round(stepped, 3) if stepped else None,
            'queue_attributed_sec': round(q, 3), 'slot_charged_sec': round(waited - q, 3),
            'charged_sec': round(self._gate_charged_s, 3), 'allowance_sec': allowance,
            'queue_allowance_s': q_allow, 'queue_used_total_s': round(self.queue_used_s, 3),
            'queue_ahead_at_arrival': info.queue_ahead_at_arrival, 'queue_ahead_at_grant': info.queue_ahead_at_grant,
            'gate': 'on', 'held_sec': None, 'outcome': None}
        self.admission_permits.append(rec)
        load_slots.set_carry(self.pod_name, self._gate_charged_s, self._permit_stem, permit)
        self._queue_event('admission_permit_acquired', pod=self.pod_name,
                          **{k: v for k, v in rec.items() if k not in ('held_sec', 'outcome')})

    def _admission_release(self, outcome: str) -> None:
        """Give the permit back (idempotent). ``outcome`` 'loaded' (``before_ready`` returned: the
        charge starts again from zero for a later load), 'yielded' or 'ended'."""
        permit, self._permit = self._permit, None
        if permit is None:
            return
        load_slots.clear_carry(self.pod_name)
        try:
            permit._release()
        finally:
            rec = self._permit_rec or {}
            rec['held_sec'] = (permit.info.held_sec if permit.info is not None else None)
            rec['outcome'] = outcome
            if outcome == 'loaded':
                self._gate_charged_s = 0.0
            if outcome == 'yielded':
                self._permit_yielded = rec.get('index')
            self._queue_event('admission_permit_released', pod=self.pod_name, index=rec.get('index'),
                              held_sec=rec['held_sec'], outcome=outcome)

    async def _watch_permit(self, t_created: float) -> dict:
        """Return a yield record once this attempt still holds its permit, its Pod has not been
        scheduled for ``load_slots.admission_yield_sec()`` since the create call, and another driver
        waits for a permit. Never returns once the Pod is scheduled or the permit was given back."""
        ysec = load_slots.admission_yield_sec()
        interval = float(getattr(self, 'permit_check_interval_sec', PERMIT_CHECK_INTERVAL_SEC))
        uid = self.pod_uid
        while self._permit is not None:
            await asyncio.sleep(interval)
            permit = self._permit
            if permit is None:
                break
            held = time.monotonic() - t_created
            try:
                pod = await asyncio.to_thread(self.kube.get_pod, self.pod_name)
            except Exception:  # noqa: BLE001 - checked again next time
                continue
            if pod is None or (pod.get('metadata') or {}).get('uid') != uid:
                continue                      # gone: the waiter reports it
            if (pod.get('spec') or {}).get('nodeName'):
                if permit.state == 'created':
                    permit.set_state('scheduled')     # waiters behind it: load-slot waiting from now on
                break                         # scheduled: it loads soon, never yields
            if ysec <= 0 or held < ysec:
                continue
            try:
                waiters = await asyncio.to_thread(load_slots.live_waiters, load_slots.permit_dir())
            except OSError:
                continue
            if waiters > 0:
                rec = self._permit_rec or {}
                return {'held_sec': round(held, 3), 'yield_sec': ysec, 'waiters': waiters,
                        'permit_index': rec.get('index'), 'pod_uid': uid}
        await asyncio.Event().wait()          # nothing to report: wait until cancelled
        return {}

    async def _start_once(self) -> None:
        errors = podspec.check_agent_pod(self.pod_spec)
        if errors:
            raise PodSpecError('refusing to launch agent Pod: ' + '; '.join(errors))
        while True:
            await self._borrow_choose()           # before the permit: no permit held while waiting
            await self._admission_acquire()
            try:
                room = await self._borrow_recheck()
            except BaseException:
                self._admission_release('ended')
                raise
            if room:
                break
            self._admission_release('borrow_wait')    # room gone during the permit wait: wait again
        try:
            await self._start_attempt()
        finally:
            last = self.start_attempts[-1] if self.start_attempts else {}
            yielded = (last.get('cause') == 'admission_permit_yield'
                       and last.get('attempt') == (getattr(self, '_permit_rec', None) or {}).get('attempt'))
            self._admission_release('yielded' if yielded else 'ended')

    async def _start_attempt(self) -> None:
        planner = getattr(self, 'queue_planner', None)
        last = self.start_attempts[-1] if self.start_attempts else {}
        if getattr(self, '_queue_chosen', False):
            self._queue_chosen = False            # chosen (after waiting) before the permit
        elif planner is not None and getattr(planner, 'direct', False) and last.get('cause') != 'queue_move':
            # Only with CAESRBENCH_BORROW=1 and CAESRBENCH_BORROW_TRAINING_KEEP_FREE set: a GPU Pod
            # chooses its start queue just before it is created (bounded reads; failure: training).
            # A replacement made by a queue move keeps the move's queue.
            await asyncio.to_thread(planner.choose_initial, self.pod_spec, self.pod_name)
            errors = podspec.check_agent_pod(self.pod_spec)
            if errors:
                raise PodSpecError('refusing to launch agent Pod: ' + '; '.join(errors))
        t0 = time.monotonic()
        try:
            self.pod_uid = await sweep_mod.create(self.kube.apply, self.pod_spec, self.intents, role='agentpod')
        except BaseException:
            # The create may have succeeded although the call failed. Only an object
            # carrying our creation nonce is ours; delete that one by UID.
            try:
                pod = await asyncio.to_thread(self.kube.get_pod, self.pod_name)
            except KubeError:
                pod = None
            meta = (pod or {}).get('metadata') or {}
            uid = meta.get('uid')
            if uid and (meta.get('annotations') or {}).get(NONCE_KEY) == self._nonce:
                self.pod_uid = uid
                if self.intents.records and self.intents.records[-1]['name'] == self.pod_name:
                    self.intents.outcome(self.intents.records[-1], uid=uid, recovered_by_nonce=True)
                self._event('created', pod=self.pod_name, uid=uid, recovered=True)
                self.start_failure = {'error': 'create call failed; created Pod recovered by nonce',
                                      'pod_status': pod_status_message(pod)}
                await self.stop(delete=True)
            raise
        self._event('created', pod=self.pod_name, uid=self.pod_uid)
        planner = getattr(self, 'queue_planner', None)
        if planner is not None:
            planner.created(((self.pod_spec.get('metadata') or {}).get('labels') or {}).get(
                'kueue.x-k8s.io/queue-name'), self.pod_uid)
        self.queue_watch = qwatch = QueueWatch(
            self.kube, self.pod_name, self.pod_uid, allowance_sec=getattr(self, 'queue_allowance_sec', None),
            used_sec=getattr(self, 'queue_used_s', 0.0), log=self._queue_event,
            interval_sec=getattr(self, 'queue_check_interval_sec', QUEUE_CHECK_INTERVAL_SEC),
            note_sec=getattr(self, 'queue_note_sec', QUEUE_NOTE_SEC), planner=planner)

        async def wait_started():
            if self.before_ready is not None:
                await self.before_ready(self)
                self._admission_release('loaded')     # the load has finished
            return await asyncio.to_thread(call_queue_aware, self.kube.wait_ready, self.pod_name,
                                           self.ready_timeout_sec, queue_watch=qwatch)
        waiter = asyncio.ensure_future(wait_started())
        watchers = {}    # watcher task -> the exception its record is raised as
        scheduler = scheduler_present(self.kube)    # Docker: no claims to provision, no scheduling gates
        if scheduler and self.provision_check_interval_sec and len(self.ephemeral_claims()) >= 2:
            watchers[asyncio.ensure_future(self._watch_provisioning())] = VolumeProvisioningFailed
        if scheduler and self.gate_stall_sec:
            watchers[asyncio.ensure_future(self._watch_gate())] = SchedulingGateStalled
        if getattr(self, '_permit', None) is not None:      # holder state, and the yield
            watchers[asyncio.ensure_future(self._watch_permit(t0))] = AdmissionPermitYield
        try:
            if not watchers:
                ready = await waiter
            else:
                done, _ = await asyncio.wait({waiter, *watchers}, return_when=asyncio.FIRST_COMPLETED)
                if waiter in done:
                    ready = waiter.result()
                else:
                    first = next(w for w in watchers if w in done)
                    raise watchers[first](first.result())
        except BaseException as e:
            for w in watchers:
                if not w.done():
                    w.cancel()
            watched = isinstance(e, (VolumeProvisioningFailed, SchedulingGateStalled, AdmissionPermitYield))
            if not watched and not waiter.done():
                waiter.cancel()
            pod = None
            try:  # the scheduler's/kubelet's reason, read before the Pod is deleted
                pod = await asyncio.to_thread(self.kube.get_pod, self.pod_name)
                status = pod_status_message(pod)
            except Exception as exc:  # noqa: BLE001
                status = f'pod status unavailable: {exc}'[:300]
            if ((pod or {}).get('metadata') or {}).get('uid') != self.pod_uid:
                pod = None          # node and retry only from our own object
            node = ((pod or {}).get('spec') or {}).get('nodeName')
            admission = admission_rejection(pod)
            init_reason = None if admission else init_failure_reason(pod)
            self.start_failure = {'error': f'{type(e).__name__}: {e}'[:500], 'pod_status': status}
            if scheduler:
                logs = await asyncio.to_thread(self.kube.logs, self.pod_name, podspec.FIREWALL_CONTAINER)
            else:       # Docker: no egress-fw container; the network plan is the firewall evidence
                try:
                    logs = json.dumps(await asyncio.to_thread(self.kube.network_evidence, self.pod_name),
                                      sort_keys=True)
                except Exception as exc:  # noqa: BLE001 - evidence only
                    logs = f'network evidence unavailable: {exc}'[:300]
            if init_reason and podspec.PREP_CONTAINER in init_reason:
                logs = await asyncio.to_thread(self.kube.logs, self.pod_name, podspec.PREP_CONTAINER)
            self._event('start_failed', error=str(e)[:500], pod_status=status, init_log_tail=logs[-2000:])
            provisioning = e.detail if isinstance(e, VolumeProvisioningFailed) else None
            gate = e.detail if isinstance(e, SchedulingGateStalled) else None
            permit_yield = e.detail if isinstance(e, AdmissionPermitYield) else None
            queue_out = isinstance(e, QueueAllowanceExhausted)
            slot_out = isinstance(e, load_slots.LoadSlotTimeout)       # before_ready's load-slot wait
            move = None
            if planner is not None:          # only a queue planner raises QueueMove
                from caesrbench.agentpod.borrow import QueueMove
                move = e if isinstance(e, QueueMove) else None
            reclaim = None
            if move is None and not queue_out and not gate and permit_yield is None and planner is not None:
                # evicted/preempted by Kueue before the Pod was ready: it never ran
                wname = getattr(qwatch, 'workload_name', None)
                wl = None
                if wname:
                    try:
                        wl = await asyncio.to_thread(self.kube.get_workload, wname)
                    except Exception:  # noqa: BLE001 - evidence only
                        wl = None
                reclaim = kueue_termination(pod, wl)
                if reclaim is not None:
                    reclaim['workload'] = wname
            if move is not None or reclaim is not None or permit_yield is not None:
                admission = init_reason = None
            if provisioning:
                admission = init_reason = None
                node = provisioning.get('node')     # the Pod has no nodeName: the bound claim's node
            if gate:
                admission = init_reason = None
                node = gate.get('assigned_node')    # no nodeName: the Workload's topology assignment, or None
            retry_reason = (str(e) if provisioning or gate else None) or admission or init_reason
            rec = self._record_attempt(
                pod_uid=self.pod_uid, node=node, outcome='failed',
                reason=(retry_reason or f'{type(e).__name__}: {e}')[:500],
                cause=('admission_permit_yield' if permit_yield is not None
                       else 'queue_move' if move is not None else 'reclaimed_before_ready' if reclaim is not None
                       else 'volume_provisioning_failed' if provisioning else 'scheduling_gate_stalled' if gate
                       else 'admission_rejected' if admission else 'init_failure' if init_reason
                       else 'queue_allowance_exhausted' if queue_out
                       else load_slots.EXHAUSTED_REASON if slot_out else None),
                seconds=round(time.monotonic() - t0, 3),
                # a stalled gate is retried also without a node to exclude (the Pod never had one)
                retry=bool((move is not None or reclaim is not None or permit_yield is not None
                            or (retry_reason and (node or gate)))
                           and isinstance(e, Exception)), deleted=False)
            rec['queue'] = qwatch.record()
            if slot_out:
                rec['load_slot'] = e.record()
                self._event(load_slots.EXHAUSTED_REASON, pod=self.pod_name, uid=self.pod_uid, **e.record())
            if move is not None:
                rec['queue_move'] = {**move.record, 'to_queue': move.queue}
                rec['node'] = None          # never on a node: nothing to exclude
            if reclaim is not None:
                rec['reclaim'] = reclaim
                rec['node'] = None
            if permit_yield is not None:
                rec['admission_permit_yield'] = permit_yield
                rec['node'] = None          # never scheduled: nothing to exclude
                self._queue_event('admission_permit_yield', pod=self.pod_name, uid=self.pod_uid, **permit_yield)
            if (getattr(self, '_permit_rec', None) or {}).get('attempt') == rec['attempt']:
                rec['admission_permit'] = dict(self._permit_rec)
            if provisioning:
                rec['provisioning'] = provisioning
            elif gate:
                rec['gate_stall'] = gate
            elif self.provisioning_unresolved:
                rec['provisioning_unresolved'] = self.provisioning_unresolved
            try:
                await self.stop(delete=True)
            finally:
                if watchers and not waiter.done():
                    # the old wait polls by name: it must have ended before a same-named replacement
                    await asyncio.wait({waiter}, timeout=WAITER_END_SEC)
                    if not waiter.done():
                        rec['retry'] = False
                        rec['retry_refused'] = 'the previous wait did not end after the Pod was deleted'
                        waiter.cancel()
                if waiter.done() and not waiter.cancelled():
                    waiter.exception()       # retrieved (it reports the deleted Pod)
            rec['deleted'] = True
            rec['pvc_uids'] = dict(self.pvc_uids)
            if planner is not None:
                planner.deleted(move.queue if move is not None else None,
                                (move.record.get('why') or move.record.get('decision')) if move is not None
                                else 'reclaimed by Kueue before ready' if reclaim is not None
                                else rec.get('cause') or 'start failed')
            raise
        finally:
            for w in watchers:
                if not w.done():
                    w.cancel()
            self.queue_used_s = getattr(self, 'queue_used_s', 0.0) + qwatch.queued_s
        await asyncio.to_thread(self.record_pvcs)
        self.pvc_uid = self.pvc_uids.get(f'{self.pod_name}-{podspec.WORK_VOLUME}')
        extra = {}
        if getattr(self, '_permit_rec', None) is not None and self._permit_rec.get('attempt') == len(self.start_attempts) + 1:
            extra['admission_permit'] = dict(self._permit_rec)
        self._record_attempt(pod_uid=self.pod_uid, node=((ready or {}).get('spec') or {}).get('nodeName'),
                             outcome='ready', reason=None, seconds=round(time.monotonic() - t0, 3),
                             retry=False, queue=qwatch.record(), **extra)
        self._event('ready', pvc_uid=self.pvc_uid, pvc_uids=dict(self.pvc_uids))

    async def _watch_provisioning(self) -> dict:
        """Return the recognition record (``kube.provisioning_failure``) once a per-run claim's
        capacity provisioning failure is confirmed (thresholds met, seen on two reads at least
        ``provision_confirm_sec`` apart) and its node is known. A failure whose node cannot be told is
        recorded in ``provisioning_unresolved`` and the start waits as before (no blind retry). Read
        errors count as "nothing seen". Never returns for a slow but healthy provision."""
        seen: list[float] = []
        logged_unknown = False
        while True:
            await asyncio.sleep(self.provision_check_interval_sec)
            try:
                pod = await asyncio.to_thread(self.kube.get_pod, self.pod_name)
                if ((pod or {}).get('metadata') or {}).get('uid') != self.pod_uid:
                    continue
                claims = {}
                for claim in self.ephemeral_claims():
                    pvc = await asyncio.to_thread(self.kube.get_pvc, claim)
                    owners = [o.get('uid') for o in ((pvc or {}).get('metadata') or {}).get('ownerReferences') or []]
                    claims[claim] = pvc if pvc and self.pod_uid in owners else None
                claim = provisioning_failed_claim(pod, claims)
                res = None
                if claim is not None:     # the scheduler names one of our claims: read its events
                    events = {claim: await asyncio.to_thread(self.kube.events_for, claim, 'PersistentVolumeClaim')}
                    res = provisioning_failure(pod, claims, events)
            except Exception:  # noqa: BLE001 - an unreadable state is not a failure
                res = None
            if not res or not res['confirmed']:
                seen.clear()
                continue
            seen.append(time.monotonic())
            if seen[-1] - seen[0] < self.provision_confirm_sec:
                continue
            if not res['node']:
                self.provisioning_unresolved = res
                if not logged_unknown:
                    self._event('provisioning_failure_node_unknown', **res)
                    logged_unknown = True
                continue
            self._event('provisioning_failure', **res)
            return res

    async def _watch_gate(self) -> dict:
        """Return the recognition record (``kube.gate_stall``) once the Pod's admitted Kueue Workload
        has left a scheduling gate on it past ``gate_stall_sec`` (or, with the Workload unreadable,
        past ``gate_fallback_sec`` of our own observation), confirmed on two reads at least
        ``gate_confirm_sec`` apart. The record carries the Pod's gates and the Workload's conditions
        and is saved as a ``scheduling_gate_stalled`` event before the Pod is deleted. Never returns
        while the Pod waits for admission."""
        watch = GateStallWatch(self.kube, self.pod_name, self.pod_uid, threshold_sec=self.gate_stall_sec,
                               fallback_sec=self.gate_fallback_sec, interval_sec=0,
                               confirm_sec=self.gate_confirm_sec)
        noted = False
        while True:
            await asyncio.sleep(self.gate_check_interval_sec)
            res = await asyncio.to_thread(watch.poll)
            if res:
                self._event('scheduling_gate_stalled', **res)
                return res
            last = watch.last
            if last and not noted and (last.get('stalled_s') or 0) >= GATE_NOTE_SEC:
                noted = True        # an admitted Pod gated this long (not yet confirmed): evidence, once
                self._event('scheduling_gate_after_admission', **last)

    def ephemeral_claims(self) -> list[str]:
        return [f'{self.pod_name}-{v["name"]}' for v in self.pod_spec['spec'].get('volumes') or []
                if 'ephemeral' in v]

    def record_pvcs(self) -> dict:
        """Record the UID of every ephemeral PVC owned by this Pod (by owner UID)."""
        if not self.pod_uid:
            return self.pvc_uids
        for claim in self.ephemeral_claims():
            if claim in self.pvc_uids:
                continue
            out = self.kube.run(['get', 'pvc', claim, '-o',
                                 'jsonpath={.metadata.uid} {.metadata.ownerReferences[*].uid}'])
            if out.returncode != 0:
                continue
            parts = out.stdout.decode().split()
            if len(parts) >= 2 and self.pod_uid in parts[1:]:
                self.pvc_uids[claim] = parts[0]
        return self.pvc_uids

    async def stop(self, delete: bool = True):
        if not self.pod_uid:
            return
        if not delete:
            await self.kill_all()
            return
        try:  # PVC UIDs must be known before the Pod goes (garbage collection follows)
            await asyncio.to_thread(self.record_pvcs)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.to_thread(self.kube.delete, self.pod_name, self.pod_uid)
        gone = await asyncio.to_thread(self.kube.confirm_gone, self.pod_name, self.pod_uid,
                                       'pod', self.delete_timeout_sec)
        self._event('deleted', uid=self.pod_uid, confirmed=gone)
        if not gone:
            raise KubeError(f'pod {self.pod_name} uid {self.pod_uid} still present after delete')
        for claim, uid in self.pvc_uids.items():
            pvc_gone = await asyncio.to_thread(self.kube.confirm_gone, claim, uid, 'pvc', 120)
            self._event('pvc_gone', claim=claim, uid=uid, confirmed=pvc_gone)

    POD_STATUS_TIMEOUT_SEC = 15.0

    def _pod_status_sync(self, timeout_sec: float) -> dict:
        get = self.kube.get_pod
        try:
            takes_timeout = 'timeout' in inspect.signature(get).parameters
        except (TypeError, ValueError):
            takes_timeout = False
        pod = get(self.pod_name, timeout=timeout_sec) if takes_timeout else get(self.pod_name)
        rec = pod_end_state(pod, self.pod_uid, podspec.MAIN_CONTAINER)
        if rec.get('terminated') and getattr(self, 'queue_planner', None) is not None:
            # Only with the fallback on: which queue, and whether Kueue preempted it
            rec['queue'] = ((self.pod_spec.get('metadata') or {}).get('labels') or {}).get(
                'kueue.x-k8s.io/queue-name')
            wname = getattr(getattr(self, 'queue_watch', None), 'workload_name', None)
            wl = None
            if wname and getattr(self.kube, 'get_workload', None) is not None:
                try:
                    wl = self.kube.get_workload(wname)
                except Exception:  # noqa: BLE001 - evidence only
                    wl = None
            rec['kueue'] = kueue_termination(pod, wl)
        return rec

    async def pod_status(self, timeout_sec: float | None = None) -> dict:
        """What the cluster says about this agent Pod: one read-only ``get pod``
        bounded by ``timeout_sec`` (default :attr:`POD_STATUS_TIMEOUT_SEC`), checked against the
        recorded UID; see :func:`kube.pod_end_state`. Raises on a failed read."""
        self._require_started()
        t = self.POD_STATUS_TIMEOUT_SEC if timeout_sec is None else float(timeout_sec)
        return await asyncio.to_thread(self._pod_status_sync, t)

    # ------------------------------------------------------------------ exec
    def _start_detached_sync(self, command: str, cwd: str | None, env: dict) -> str:
        script = build_command_script(command, cwd, env)
        deadline = time.monotonic() + self.transport_failure_sec
        while True:
            exec_id = uuid.uuid4().hex[:16]
            d = f'{self.exec_root}/{exec_id}'
            out = self._exec(LAUNCH, d, stdin=script, timeout=60)
            if out.returncode == 0 and out.stdout.startswith(b'WB_STARTED'):
                self._event('exec_started', id=exec_id)
                return exec_id
            # Stream dropped or launch unclear: did the command start anyway? Give a
            # half-finished launch time to write its pid before trying a fresh id.
            for _ in range(5):
                st = self._exec(STATE, d, timeout=30)
                state = st.stdout.strip() if st.returncode == 0 else b''
                if state == b'WB_HAS_PID':
                    self._event('exec_started', id=exec_id, recovered=True)
                    return exec_id
                if state == b'WB_NO_DIR':
                    break
                time.sleep(2)
            if time.monotonic() >= deadline:
                raise KubeError('could not start command: '
                                + out.stderr.decode(errors='replace')[:300])
            time.sleep(2)

    async def start_detached(self, command: str, cwd: str | None = None,
                             env: dict | None = None, user=None) -> str:
        """Start ``command`` detached; return its exec id (poll with ``poll_detached``)."""
        self._require_started()
        self._check_user(user)
        return await asyncio.to_thread(self._start_detached_sync, command, cwd,
                                       self._merged_env(env))

    def _read_output_sync(self, exec_id: str, which: str) -> str:
        n = self.max_output_bytes
        out = self._exec(CAT_BOUNDED, f'{self.exec_root}/{exec_id}/{which}', str(n + 1), timeout=120)
        data = out.stdout
        text = data[:n].decode(errors='replace')
        if len(data) > n:
            text += f'\n[caesrbench: {which} truncated at {n} bytes]'
        return text

    def _poll_sync(self, exec_id: str) -> str | None:
        out = self._exec(POLL, f'{self.exec_root}/{exec_id}', timeout=30)
        line = out.stdout.decode(errors='replace').strip()
        if out.returncode != 0 or not line.startswith('WB_'):
            return None  # transport problem; caller retries
        return line

    async def _finish(self, exec_id: str, line: str) -> ExecResult:
        stdout = await asyncio.to_thread(self._read_output_sync, exec_id, 'stdout')
        stderr = await asyncio.to_thread(self._read_output_sync, exec_id, 'stderr')
        if line.startswith('WB_EXIT'):
            try:
                rc = int(line.split()[1])
            except (IndexError, ValueError):
                rc = LOST_RC
            return ExecResult(stdout=stdout, stderr=stderr, return_code=rc)
        return ExecResult(stdout=stdout, stderr=stderr + '\n[caesrbench: process ended '
                          'without an exit status (killed)]', return_code=LOST_RC)

    async def poll_detached(self, exec_id: str) -> ExecResult | None:
        """``None`` while running (or on a transient transport failure)."""
        line = await asyncio.to_thread(self._poll_sync, exec_id)
        if line is None or line in ('WB_RUNNING', 'WB_STARTING'):
            return None
        if line == 'WB_MISSING':
            raise KubeError(f'exec {exec_id} not found in the Pod')
        return await self._finish(exec_id, line)

    async def kill_detached(self, exec_id: str) -> None:
        await asyncio.to_thread(self._exec, KILL_GROUP, f'{self.exec_root}/{exec_id}', timeout=30)

    async def exec(self, command: str, cwd: str | None = None, env: dict | None = None,
                   timeout_sec: int | None = None, user=None) -> ExecResult:
        if hasattr(self, '_resolve_user'):
            user = self._resolve_user(user)
        exec_id = await self.start_detached(command, cwd=cwd, env=env, user=user)
        started = time.monotonic()
        delay = 0.25
        last_ok = time.monotonic()
        try:
            while True:
                line = await asyncio.to_thread(self._poll_sync, exec_id)
                now = time.monotonic()
                if line is None:  # dropped stream / transport failure: retry
                    if now - last_ok > self.transport_failure_sec:
                        raise KubeError(f'lost contact with pod {self.pod_name} for '
                                        f'{self.transport_failure_sec:.0f}s during exec {exec_id}')
                else:
                    last_ok = now
                    if line == 'WB_MISSING':
                        raise KubeError(f'exec {exec_id} not found in the Pod')
                    if line not in ('WB_RUNNING', 'WB_STARTING'):
                        return await self._finish(exec_id, line)
                if timeout_sec is not None and now - started >= timeout_sec:
                    await self.kill_detached(exec_id)
                    stdout = await asyncio.to_thread(self._read_output_sync, exec_id, 'stdout')
                    stderr = await asyncio.to_thread(self._read_output_sync, exec_id, 'stderr')
                    self._event('exec_timeout', id=exec_id, seconds=timeout_sec)
                    return ExecResult(stdout=stdout, stderr=(stderr + f'\nCommand timed out after '
                                      f'{timeout_sec} seconds'), return_code=TIMEOUT_RC)
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.poll_interval_sec)
        except asyncio.CancelledError:
            await asyncio.shield(self.kill_detached(exec_id))
            raise

    async def exec_argv(self, argv, timeout_sec: float, max_output_bytes: int = 1 << 20) -> ExecResult:
        """Run ``argv`` directly with one ``kubectl exec`` (no shell wrapper, no files in the Pod:
        the output streams to the controller, so the agent cannot change it on disk). Used for the
        submit-time checks. Output bounded to ``max_output_bytes`` per stream; on the
        time limit the return code is ``TIMEOUT_RC``. Nothing secret may be in ``argv``."""
        self._require_started()
        self._alive()
        argv = [str(a) for a in argv]
        if not argv:
            raise ValueError('argv must not be empty')
        out = await asyncio.to_thread(self.kube.exec, self.pod_name, argv, timeout=float(timeout_sec),
                                      container=podspec.MAIN_CONTAINER)
        n = int(max_output_bytes)
        rc = TIMEOUT_RC if getattr(out, 'timed_out', False) else out.returncode
        return ExecResult(stdout=(out.stdout or b'')[:n].decode(errors='replace'),
                          stderr=(out.stderr or b'')[:n].decode(errors='replace'), return_code=rc)

    async def kill_all(self) -> int:
        """Kill every uid-1000 process except PID 1. Returns the number still alive."""
        self._require_started()
        remaining = -1
        for _ in range(5):
            out = await asyncio.to_thread(self._exec, KILL_ALL, timeout=60)
            text = out.stdout.decode(errors='replace')
            left = [l for l in text.splitlines() if l.startswith('WB_LEFT')]
            for line in text.splitlines():
                if line.startswith('WB_REMAINING'):
                    remaining = int(line.split()[1])
            if remaining == 0:
                break
        self._event('kill_all', remaining=remaining, left=left[:20])
        return remaining

    # ------------------------------------------------------------------ files
    def _upload_sync(self, target_dir: str, add, nbytes: int = 0) -> None:
        def writer(fobj):
            with tarfile.open(fileobj=fobj, mode='w|', format=tarfile.PAX_FORMAT) as tf:
                add(tf)
        self._alive()
        # uploads above LARGE_TRANSFER_BYTES hold a host-wide load slot for the transfer
        with load_slots.large_transfer_slot(f'upload {self.pod_name} {target_dir}', nbytes) as slot:
            out = self.kube.exec_stream_in(
                self.pod_name, ['sh', '-c', UPLOAD, 'wb', target_dir], writer,
                timeout=self.transfer_timeout_sec, container=podspec.MAIN_CONTAINER)
        if slot is not None:
            self._event('load_slot', target=target_dir, bytes=nbytes, load_slot=slot.evidence())
        if out.returncode != 0:
            raise KubeError(f'upload to {target_dir} failed (rc={out.returncode}): '
                            + out.stderr.decode(errors='replace')[:500])

    @staticmethod
    def _tree_size(path: Path) -> int:
        total = 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                total += os.lstat(os.path.join(root, f)).st_size
        return total

    async def upload_file(self, source_path, target_path: str):
        self._require_started()
        source = Path(source_path)
        target = PurePosixPath(_abs_posix(target_path))
        if source.stat().st_size > self.max_transfer_bytes:
            raise TransferLimitError(f'{source} exceeds {self.max_transfer_bytes} bytes')
        await asyncio.to_thread(self._upload_sync, str(target.parent),
                                lambda tf: tf.add(str(source), arcname=target.name), source.stat().st_size)

    async def upload_dir(self, source_dir, target_dir: str):
        self._require_started()
        source = Path(source_dir)
        if not source.is_dir():
            raise NotADirectoryError(str(source))
        size = self._tree_size(source)
        if size > self.max_transfer_bytes:
            raise TransferLimitError(f'{source} exceeds {self.max_transfer_bytes} bytes')
        await asyncio.to_thread(self._upload_sync, _abs_posix(target_dir),
                                lambda tf: tf.add(str(source), arcname='.'), size)

    async def put_file_bytes(self, path: str, data: bytes, mode: int = 0o644):
        self._require_started()
        target = PurePosixPath(_abs_posix(path))

        def add(tf):
            info = tarfile.TarInfo(target.name)
            info.size, info.mode, info.mtime = len(data), mode, int(time.time())
            tf.addfile(info, io.BytesIO(data))
        await asyncio.to_thread(self._upload_sync, str(target.parent), add, len(data))

    def _download_sync(self, script: str, source: str, dest: Path,
                       single_file_target: Path | None) -> dict:
        retries = download_retries()
        if retries == 0:      # retry off: a single attempt
            result = self._download_attempt(script, source, dest, single_file_target,
                                            self.transfer_timeout_sec, strict=False)
            attempts = 1
        else:
            name = (single_file_target or dest).name
            parent = (single_file_target.parent if single_file_target is not None else dest.parent)

            def attempt(stage: Path, timeout: float, progress: dict) -> dict:
                sft = None if single_file_target is None else stage / single_file_target.name
                return self._download_attempt(script, source, stage, sft, timeout, strict=True,
                                              progress=progress)

            def place(stage: Path) -> None:
                if single_file_target is None:
                    _merge_tree(stage, dest)
                elif os.path.lexists(stage / single_file_target.name):
                    _place_file(stage / single_file_target.name, single_file_target)
            result, attempts = self._with_download_retries(source, retries, self.transfer_timeout_sec,
                                                           parent, name, attempt, place)
        self._event('download', source=source, **{k: v for k, v in result.items()
                                                  if k != 'skipped'},
                    skipped=result['skipped'][:50], **({'attempts': attempts} if attempts > 1 else {}))
        return result

    def _download_attempt(self, script: str, source: str, dest: Path,
                          single_file_target: Path | None, timeout: float, *, strict: bool,
                          progress: dict | None = None) -> dict:
        """One ``kubectl exec`` tar stream extracted into ``dest``. ``strict`` (retry on): a
        stream without its end-of-archive block is invalid, and an invalid stream of a source that
        is still there raises :class:`_StreamInvalid` (retryable) around today's error."""
        self._alive()
        try:
            result, out = self.kube.exec_stream_out(
                self.pod_name, ['sh', '-c', download_script(script), 'wb', source],
                lambda f: safe_extract(f, dest, max_bytes=self.max_transfer_bytes,
                                       max_members=getattr(self, 'max_transfer_members', 100000),
                                       single_file_target=single_file_target,
                                       require_end=strict, progress=progress),
                timeout=timeout, container=podspec.MAIN_CONTAINER)
        except tarfile.TarError as e:
            # The script printed its marker to stderr and sent no tar stream; ask what the
            # source is, so a link or a missing path is not reported as a transfer failure.
            want_file = single_file_target is not None
            raw = self._classify_source(source)
            kind = self._kind_of(raw, want_file=want_file)
            if kind:
                raise SourceRefused(source, kind) from e
            err = KubeError(f'download of {source} failed: no valid tar stream ({e}); '
                            'the path may be missing or a symlink')
            if strict and raw == ('WB_FILE' if want_file else 'WB_DIR'):
                raise _StreamInvalid(err, e) from e
            raise err from e
        if out.returncode != 0:
            err = out.stderr.decode(errors='replace')
            for marker, kind in (('WB_LINK', 'link'), ('WB_NOT_FILE', 'not_file')):
                if marker in err:
                    raise SourceRefused(source, kind)
            raise KubeError(f'download of {source} failed (rc={out.returncode}): ' + err[:500])
        return result

    def _with_download_retries(self, source: str, retries: int, timeout: float, parent: Path,
                               name: str, attempt, place) -> tuple[dict, int]:
        """Run ``attempt(stage, timeout, progress)`` into a fresh staging directory next
        to the destination (``parent``) and ``place(stage)`` it only after the whole stream
        validated; nothing of a failed attempt remains. A :class:`_StreamInvalid` is retried (at
        most ``retries`` times, pauses ``DOWNLOAD_RETRY_PAUSES``) while the time left of
        ``timeout`` (the bound of a single transfer, counted from the first attempt)
        covers the pause and at least the failed attempt's duration again. Returns
        ``(result, attempts)``."""
        t0 = time.monotonic()
        n = 0
        budget = float(timeout)
        while True:
            n += 1
            progress: dict = {}
            stage = Path(tempfile.mkdtemp(prefix=f'.{name}.wb-dl-', dir=parent))
            ta = time.monotonic()
            try:
                result = attempt(stage, budget, progress)
                place(stage)
                return result, n
            except _StreamInvalid as exc:
                secs = time.monotonic() - ta
                pause = DOWNLOAD_RETRY_PAUSES[min(n - 1, len(DOWNLOAD_RETRY_PAUSES) - 1)]
                left = float(timeout) - (time.monotonic() - t0) - pause
                fields = {'source': source, 'attempt': n, 'error': type(exc.cause).__name__,
                          'message': str(exc.cause)[:200],
                          'bytes_received': progress.get('stream_bytes'), 'seconds': round(secs, 3),
                          'kubectl_rc': getattr(exc.cause, 'kube_rc', None),
                          'kubectl_stderr': (getattr(exc.cause, 'kube_stderr', b'') or b'')
                          .decode(errors='replace')[-300:]}
                gone = self.pod_gone is not None
                if n > retries or gone or left < max(secs, DOWNLOAD_RETRY_MIN_SEC):
                    if n <= retries:
                        self._queue_event('download_retry_not_started', **fields,
                                          reason='pod_gone' if gone else 'deadline',
                                          seconds_left=round(left + pause, 3))
                    if n == 1:
                        raise exc.error from exc.cause
                    raise KubeError(f'{exc.error} ({n} attempts)') from exc.cause
                self._queue_event('download_retry', **fields, pause_sec=pause,
                                  next_timeout_sec=round(left, 3))
                budget = left
            finally:
                shutil.rmtree(stage, ignore_errors=True)
            time.sleep(pause)

    def _classify_source(self, source: str) -> str | None:
        """The CLASSIFY marker of ``source`` (``WB_LINK``/``WB_MISSING``/``WB_FILE``/``WB_DIR``/
        ``WB_SPECIAL``), ``''`` when the query failed in the Pod, None when it could not be asked."""
        try:
            out = self.kube.exec(self.pod_name, ['sh', '-c', CLASSIFY, 'wb', source], timeout=60,
                                 container=podspec.MAIN_CONTAINER)
        except Exception:  # noqa: BLE001 - the caller reports the transfer failure
            return None
        return out.stdout.decode(errors='replace').strip() if out.returncode == 0 else ''

    @staticmethod
    def _kind_of(text: str | None, *, want_file: bool) -> str | None:
        return {'WB_LINK': 'link', 'WB_MISSING': 'missing', 'WB_SPECIAL': 'special',
                'WB_FILE': None if want_file else 'not_dir',
                'WB_DIR': 'not_file' if want_file else None}.get(text)

    def _source_kind(self, source: str, *, want_file: bool) -> str | None:
        """``link``/``missing``/``not_file``/``not_dir``/``special`` when the source itself is
        the reason nothing was sent; None when it looks fine or cannot be asked."""
        return self._kind_of(self._classify_source(source), want_file=want_file)

    async def download_file(self, source_path: str, target_path) -> dict:
        self._require_started()
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        result = await asyncio.to_thread(self._download_sync, DOWNLOAD_FILE,
                                         _abs_posix(source_path), target.parent, target)
        if result['files'] != 1:
            raise KubeError(f'{source_path} is not a regular file')
        return result

    def _download_list_sync(self, source: str, rels: list[str], dest: Path, max_bytes: int,
                            max_members: int, timeout: float) -> dict:
        retries = download_retries()
        if retries == 0:      # retry off: a single attempt
            result = self._download_list_attempt(source, rels, dest, max_bytes, max_members,
                                                 timeout, strict=False)
            attempts = 1
        else:
            def attempt(stage: Path, budget: float, progress: dict) -> dict:
                return self._download_list_attempt(source, rels, stage, max_bytes, max_members,
                                                   budget, strict=True, progress=progress)
            result, attempts = self._with_download_retries(
                source, retries, timeout, dest.parent, dest.name, attempt,
                lambda stage: _merge_tree(stage, dest))
        self._event('download_list', source=source, requested=len(rels),
                    **{k: v for k, v in result.items() if k in ('files', 'bytes', 'rc')},
                    **({'attempts': attempts} if attempts > 1 else {}))
        return result

    def _download_list_attempt(self, source: str, rels: list[str], dest: Path, max_bytes: int,
                               max_members: int, timeout: float, *, strict: bool,
                               progress: dict | None = None) -> dict:
        self._alive()
        written: list[str] = []
        listing = ''.join(f'./{r}\n' for r in rels).encode()
        try:
            result, out = self.kube.exec_stream_out(
                self.pod_name, ['sh', '-c', download_script(DOWNLOAD_LIST), 'wb', source],
                lambda f: safe_extract(f, dest, max_bytes=max_bytes, max_members=max_members,
                                       names=written, require_end=strict, progress=progress),
                timeout=timeout, container=podspec.MAIN_CONTAINER, stdin=listing)
        except tarfile.TarError as e:
            err = KubeError(f'download of {len(rels)} file(s) from {source} failed: '
                            f'no valid tar stream ({e})')
            # retryable only while the source directory is still there (asked only then)
            if strict and self._classify_source(source) == 'WB_DIR':
                raise _StreamInvalid(err, e) from e
            raise err from e
        result['names'] = written
        result['rc'] = out.returncode
        if out.returncode != 0:
            err = out.stderr.decode(errors='replace')
            if 'WB_LINK' in err:
                raise SourceRefused(source, 'link')
            result['stderr'] = err[:500]
        return result

    async def download_paths(self, source_dir: str, rel_paths, target_dir, *,
                             max_bytes: int | None = None, max_members: int | None = None,
                             timeout_sec: float | None = None) -> dict:
        """Copy the listed files (paths relative to ``source_dir``, no ``..``) into ``target_dir``
        with ONE ``kubectl exec`` (tar stream; same safety as :meth:`download_dir`). Returns
        ``{files, dirs, bytes, skipped, names, rc}``; ``names`` = the files actually written. A
        nonzero ``rc`` with a valid stream (e.g. a file vanished) is reported, not raised."""
        self._require_started()
        rels = []
        for r in rel_paths:
            parts = _member_parts(str(r))
            if not parts or '\n' in str(r):
                raise ValueError(f'bad relative path {r!r}')
            rels.append('/'.join(parts))
        target = Path(target_dir)
        target.mkdir(parents=True, exist_ok=True)
        if not rels:
            return {'files': 0, 'dirs': 0, 'bytes': 0, 'skipped': [], 'names': [], 'rc': 0}
        return await asyncio.to_thread(
            self._download_list_sync, _abs_posix(source_dir), rels, target,
            int(self.max_transfer_bytes if max_bytes is None else max_bytes),
            int(self.max_transfer_members if max_members is None else max_members),
            float(self.transfer_timeout_sec if timeout_sec is None else timeout_sec))

    async def download_dir(self, source_dir: str, target_dir) -> dict:
        self._require_started()
        target = Path(target_dir)
        target.mkdir(parents=True, exist_ok=True)
        return await asyncio.to_thread(self._download_sync, DOWNLOAD_DIR,
                                       _abs_posix(source_dir), target, None)


if HAVE_HARBOR:
    class AgentPodEnvironment(_AgentPodCore, BaseEnvironment):
        """Harbor ``BaseEnvironment`` for the agent Pod.

        Plain use: ``AgentPodEnvironment(order_id=..., ...)``. From Harbor's
        factory, the standard Harbor keyword arguments are passed through too.
        """

        def __init__(self, *, order_id: str, **kwargs):
            harbor_keys = ('environment_dir', 'environment_name', 'session_id', 'trial_paths',
                           'task_env_config', 'logger', 'override_cpus', 'override_memory_mb',
                           'override_storage_mb', 'override_gpus', 'override_tpu',
                           'cpu_enforcement_policy', 'memory_enforcement_policy',
                           'persistent_env', 'mounts', 'network_policy',
                           'phase_network_policies', 'extra_docker_compose', 'stream',
                           'enable_environment_dir_upload', 'auto_mounts', 'auto_mounting',
                           'suppress_override_warnings')
            harbor_kwargs = {k: kwargs.pop(k) for k in list(kwargs) if k in harbor_keys}
            _AgentPodCore.__init__(self, order_id=order_id, **kwargs)
            if harbor_kwargs:
                BaseEnvironment.__init__(self, **harbor_kwargs)
            else:
                import contextvars
                import logging
                self.default_user = None
                self._persistent_env = {}
                self._exec_env_overlays = contextvars.ContextVar('exec_env_overlays', default=())
                self._output_callbacks = contextvars.ContextVar('output_callbacks', default=())
                self.logger = logging.getLogger(__name__)
                self.session_id = self.pod_name
                self.environment_name = self.pod_name

        @staticmethod
        def type() -> str:
            return 'caesrbench-agentpod'

        @property
        def capabilities(self) -> EnvironmentCapabilities:
            return EnvironmentCapabilities(disable_internet=True)

        def _validate_definition(self):
            return None

        def _merged_env(self, env):
            return BaseEnvironment._merge_env(self, env) or {}
else:
    class AgentPodEnvironment(_AgentPodCore):
        """Plain (Harbor-free) agent Pod environment with the same public methods."""

        default_user = None

        def _resolve_user(self, user):
            return user if user is not None else self.default_user
