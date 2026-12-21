"""Run ``c4_entry.py`` under a release's own interpreter. Stdlib only.

``run_entry(release, command, payload, out_dir, timeout=...)`` writes ``in.json``, runs
``<release python> -I -B c4_entry.py <command> in.json out.json`` with an empty environment,
``cwd=out_dir``, stdin closed, its own process group (killed on timeout), stdout/stderr bounded
to ``out_dir/{stdout,stderr}.txt``, and records ``host_call.json``. Any failure to run is a
:class:`C4HostError`, never a silent "invalid submission".

Docker backend (``backend.backend_name() == 'docker'``, the public release): the same call runs
in a one-shot container instead (:func:`_run_entry_docker`, :meth:`DockerBackend.run_oneshot`); no
release code and no release interpreter runs on the host. The container (image
``site_config.DOCKER_BASE_IMAGE``) has no network, a non-root user, no capabilities,
``no-new-privileges`` and a read-only root file system. Read-only binds: the release tree at the
directory recorded in its ``release.json`` (its own interpreter included), ``c4_entry.py`` and
``c4_d12_eval_entry.py`` (staged copies) at :data:`ENTRY_MOUNT`, and a staged copy of every input
path of the request (:data:`IO`) at its own absolute path. The one writable bind is a fresh
staging directory mounted over :func:`writable_root` (the deepest directory holding the call
directory and every output path of the request), so every path of the request keeps its
meaning inside the container. After the run the host copies the call's ``out.json`` (bounded,
no link, parsed as JSON only) and each output path back (bounded, regular files and directories
only: a link or special file fails the call) and maps strings below the recorded release
directory back to this site's release directory. The Kubernetes path is unchanged.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod.tasks.c4_release import Release, _sha256

ENTRY = Path(__file__).resolve().parent / 'c4_entry.py'
ENTRY_PARTS = ('c4_entry.py', 'c4_d12_eval_entry.py')
ENTRY_MOUNT = '/opt/caesr/c4-entry'
TIMEOUTS = {'validate': 60, 'judge': 300,
            # D12 evaluation
            'd12_freeze': 600, 'd12_case_prepare': 300, 'd12_case_row': 120, 'd12_judge': 300,
            'd12_make_cases': 120}
STREAM_MAX = 1 << 20


class C4HostError(RuntimeError):
    pass


def _drain(stream, buf: bytearray):
    while block := stream.read(65536):
        room = STREAM_MAX - len(buf)
        if room > 0:
            buf += block[:room]
    stream.close()


def _version(python: Path) -> str:
    res = subprocess.run([str(python), '-I', '-B', '--version'], env={}, stdin=subprocess.DEVNULL,
                         capture_output=True, timeout=30)
    return (res.stdout or res.stderr).decode(errors='replace').strip()


def _docker_selected() -> bool:
    from caesrbench.agentpod.backend import is_container_backend
    return is_container_backend()


def run_entry(release: Release, command: str, payload: dict, out_dir, *, timeout: float | None = None,
              backend=None) -> dict:
    """``backend``: a Docker backend object to use (tests); otherwise the selected backend decides
    (Docker: one-shot container, else the host process below)."""
    out_dir = Path(out_dir).resolve()
    if backend is not None or _docker_selected():
        return _run_entry_docker(release, command, payload, out_dir,
                                 timeout=TIMEOUTS[command] if timeout is None else timeout, backend=backend)
    out_dir.mkdir(parents=True, exist_ok=False)
    timeout = TIMEOUTS[command] if timeout is None else timeout
    (out_dir / 'in.json').write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
    out_json = out_dir / 'out.json'
    argv = [str(release.python), '-I', '-B', str(ENTRY), command, str(out_dir / 'in.json'), str(out_json)]
    record = {'command': command, 'argv': argv, 'interpreter': str(release.python),
              'interpreter_version': _version(release.python), 'entry_sha256': _sha256(ENTRY),
              'release': str(release.root), 'release_sha256': release.release_sha256,
              'start_utc': datetime.now(timezone.utc).isoformat(), 'timeout_sec': timeout}
    t0 = time.monotonic()
    proc = subprocess.Popen(argv, env={}, cwd=out_dir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    bufs = {'stdout': bytearray(), 'stderr': bytearray()}
    threads = [threading.Thread(target=_drain, args=(getattr(proc, k), b), daemon=True) for k, b in bufs.items()]
    for t in threads:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        if proc.returncode is None:                   # not yet reaped: the group id is still ours
            try:
                os.killpg(proc.pid, signal.SIGKILL)   # also any child in the group
            except ProcessLookupError:
                pass
        proc.wait()
        for t in threads:
            t.join(timeout=10)
    record.update(seconds=round(time.monotonic() - t0, 3), exit_code=proc.returncode, timed_out=timed_out)
    for k, b in bufs.items():
        (out_dir / f'{k}.txt').write_bytes(bytes(b))
    (out_dir / 'host_call.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    tail = bytes(bufs['stderr'][-2000:]).decode(errors='replace')
    if timed_out:
        raise C4HostError(f'c4_entry {command} timed out after {timeout} s ({out_dir})')
    try:
        out = json.loads(out_json.read_text())
    except (OSError, ValueError) as exc:
        raise C4HostError(f'c4_entry {command} exit {proc.returncode}, no result ({exc}); stderr: {tail}') from exc
    if proc.returncode != 0:
        raise C4HostError(f'c4_entry {command} exit {proc.returncode}: {out.get("error")}; see {out_dir}')
    out['host_call'] = record
    return out


# --------------------------------------------------------------------------- Docker: one-shot container
# Path fields of each request (dotted keys; a list value names several paths): ``in`` read only (a
# staged copy is bound at the same path), ``out`` created by the call (must not exist yet; copied
# back), ``inout`` an existing directory the call changes (staged copy, replaced after the call).
IO = {
    'validate': {'in': ('file', 'files', 'dir')},
    'judge': {'in': ('file', 'case_table.path'), 'out': ('work_dir',)},
    'target_prepare': {'out': ('out_dir',)},
    'd10_case_file': {},
    'd12_info': {},
    'd12_make_cases': {},
    'd12_freeze': {'in': ('submission_dir',), 'out': ('out_dir',)},
    'd12_case_prepare': {'in': ('case_table.path',), 'out': ('out_dir',)},
    'd12_case_row': {'in': ('facts.result_file', 'facts.target.failure', 'facts.target.ledger', 'facts.target.timings'),
                     'inout': ('case_dir',)},
    'd12_judge': {'in': ('program_dir', 'cases_dir', 'case_table.path'), 'out': ('work_dir',)},
}
GPUS: dict = {}                  # GPUs per command (none needs one; the host process saw none either)
CONTAINER_UID = 1000             # podspec.AGENT_UID: the user when the controller runs as root
CPUS = '8'
MEMORY_BYTES = 16 << 30
OUT_JSON_MAX = 8 << 20           # d10_case_file / d12_make_cases return tables of at most 1 MiB
OUTPUT_MAX_BYTES = 2 << 30       # everything copied back from one call
OUTPUT_MAX_ENTRIES = 50000
INPUT_MAX_BYTES = 1 << 30        # everything staged for one call
INPUT_MAX_ENTRIES = 100000
VERSION_MAX = 4096
VERSION_FILE = 'interpreter_version.txt'
WRAPPER = '"$1" -I -B --version > "$2/' + VERSION_FILE + '" 2>&1 || true; shift 2; exec "$@"'


def _values(payload: dict, dotted: str) -> list:
    v = payload
    for k in dotted.split('.'):
        if not isinstance(v, dict) or k not in v:
            return []
        v = v[k]
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    if not all(isinstance(x, str) for x in items):
        raise C4HostError(f'request field {dotted} must be a path or a list of paths')
    for x in items:
        if not os.path.isabs(x) or os.path.normpath(x) != x:
            raise C4HostError(f'request field {dotted}: {x!r} is not a normalized absolute path')
    return items


def recorded_root(release: Release) -> str:
    """The directory recorded in the release's ``release.json`` (checked against the descriptor
    hash that :func:`c4_release.release` verified)."""
    path = Path(release.root) / 'release.json'
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != release.release_sha256:
        raise C4HostError(f'{path} changed since the release was checked')
    root = str(json.loads(data).get('root') or '')
    if not os.path.isabs(root) or os.path.normpath(root) != root:
        raise C4HostError(f'{path}: recorded root {root!r} is not a normalized absolute path')
    return root


def _within(p: str, root: str) -> bool:
    return p == root or p.startswith(root.rstrip('/') + '/')


def writable_root(out_dir: str, outputs: list) -> str:
    """The deepest directory holding the call directory and every output path."""
    return os.path.commonpath([out_dir, *outputs])


class _Budget:
    def __init__(self, max_bytes: int, max_entries: int, what: str):
        self.bytes, self.entries, self.what = max_bytes, max_entries, what

    def take(self, n_bytes: int = 0) -> None:
        self.entries -= 1
        self.bytes -= n_bytes
        if self.entries < 0 or self.bytes < 0:
            raise C4HostError(f'{self.what} exceeds its bound')


def _read_nofollow(path, limit: int, what: str) -> bytes:
    """All bytes of a regular file (opened without following a link) of at most ``limit`` bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise C4HostError(f'{what}: missing, linked or unreadable ({exc.strerror})') from exc
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise C4HostError(f'{what}: not a regular file')
        data = f.read(limit + 1)
    if len(data) > limit:
        raise C4HostError(f'{what}: more than {limit} bytes')
    return data


def _write_new(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    os.chmod(path, mode)


def _copy_back(src: Path, dest: Path, budget: _Budget, rel: str = '.') -> None:
    """Untrusted container output ``src`` -> new host path ``dest``: regular files and directories
    only (a link or special file fails the call), never following a link, within ``budget``."""
    st = os.lstat(src)
    if stat.S_ISDIR(st.st_mode):
        budget.take()
        os.mkdir(dest, 0o700)
        for entry in sorted(os.scandir(src), key=lambda e: e.name):
            _copy_back(Path(entry.path), dest / entry.name, budget, f'{rel}/{entry.name}')
        os.chmod(dest, (stat.S_IMODE(st.st_mode) & 0o777) | 0o700)
    elif stat.S_ISREG(st.st_mode):
        budget.take(st.st_size)
        data = _read_nofollow(src, st.st_size, f'container output {rel}')
        _write_new(dest, data, (stat.S_IMODE(st.st_mode) & 0o777) | 0o600)
    else:
        kind = 'link' if stat.S_ISLNK(st.st_mode) else 'special file'
        raise C4HostError(f'container output {rel} is a {kind} (refused)')


def _stage(src: str, dest: Path, budget: _Budget) -> None:
    """A copy of host input ``src`` for a read-only bind: links stay links (they resolve inside
    the container), special files become FIFOs (still not regular files), within ``budget``."""
    st = os.lstat(src)
    budget.take(st.st_size if stat.S_ISREG(st.st_mode) else 0)
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(src), dest)
    elif stat.S_ISDIR(st.st_mode):
        os.mkdir(dest, 0o700)
        for entry in sorted(os.scandir(src), key=lambda e: e.name):
            _stage(entry.path, dest / entry.name, budget)
        os.chmod(dest, (stat.S_IMODE(st.st_mode) & 0o777) | 0o500)
    elif stat.S_ISREG(st.st_mode):
        _write_new(dest, _read_nofollow(src, st.st_size, f'input {src}'), (stat.S_IMODE(st.st_mode) & 0o777) | 0o400)
    else:
        os.mkfifo(dest, 0o600)


def _chown_tree(root: Path, uid: int, gid: int) -> None:
    for d, dirs, files in os.walk(root):
        os.lchown(d, uid, gid)
        for n in dirs + files:
            os.lchown(os.path.join(d, n), uid, gid)


def _remove_tree(root: Path) -> None:
    def fix(func, path, _exc):
        try:
            os.chmod(os.path.dirname(path), 0o700)
            if os.path.isdir(path) and not os.path.islink(path):
                os.chmod(path, 0o700)
            func(path)
        except OSError:
            pass
    if os.path.lexists(root):
        shutil.rmtree(root, onerror=fix)


def _container_user() -> tuple[int, int]:
    euid = os.geteuid()
    return (CONTAINER_UID, CONTAINER_UID) if euid == 0 else (euid, os.getegid())


def _map_back(value, recorded: str, site: str):
    """Strings naming the recorded release directory (or below it) -> this site's release directory."""
    if isinstance(value, str):
        return site + value[len(recorded):] if _within(value, recorded) else value
    if isinstance(value, list):
        return [_map_back(v, recorded, site) for v in value]
    if isinstance(value, dict):
        return {k: _map_back(v, recorded, site) for k, v in value.items()}
    return value


def _run_entry_docker(release: Release, command: str, payload: dict, out_dir: Path, *, timeout: float,
                      backend=None) -> dict:
    if command not in IO:
        raise C4HostError(f'c4_entry {command}: no container plan (refused)')
    io = IO[command]
    recorded = recorded_root(release)
    site = str(Path(release.root))
    call = str(out_dir)
    ins = list(dict.fromkeys(p for k in io.get('in', ()) for p in _values(payload, k)))
    outs = [p for k in io.get('out', ()) for p in _values(payload, k)]
    inouts = [p for k in io.get('inout', ()) for p in _values(payload, k)]
    w = writable_root(call, outs + inouts)
    from caesrbench.agentpod.docker_backend import _oneshot_path_problem
    problems = []
    if len(Path(w).parts) < 3 or _oneshot_path_problem(w):
        problems.append(f'writable root {w} is not allowed')
    for fixed in (recorded, ENTRY_MOUNT):
        if _within(fixed, w) or _within(w, fixed):
            problems.append(f'writable root {w} overlaps {fixed}')
    for p in ins:
        if _within(w, p):
            problems.append(f'input {p} contains the writable root {w}')
        if any(_within(p, o) for o in outs):
            problems.append(f'input {p} lies in an output path')
    for p in outs:
        if os.path.lexists(p):
            problems.append(f'output path {p} exists already')
    for p in inouts:
        if os.path.islink(p) or not os.path.isdir(p):
            problems.append(f'{p} must be an existing directory')
    if problems:
        raise C4HostError(f'c4_entry {command}: ' + '; '.join(problems))
    python_rel = Path(release.python).relative_to(release.root).as_posix()
    python_in = f'{recorded}/{python_rel}'
    entry_in = f'{ENTRY_MOUNT}/{ENTRY.name}'

    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / 'in.json').write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
    stage = out_dir / '.oneshot'
    rw, inp = stage / 'rw', stage / 'in'

    def in_rw(p: str) -> Path:
        return rw / os.path.relpath(p, w)
    record = {'command': command, 'route': 'docker-oneshot', 'interpreter': python_in,
              'interpreter_version': None, 'entry_sha256': _sha256(ENTRY), 'release': site,
              'release_recorded_root': recorded, 'release_sha256': release.release_sha256,
              'start_utc': datetime.now(timezone.utc).isoformat(), 'timeout_sec': timeout,
              'writable_root': w, 'inputs': {}}
    try:
        stage.mkdir()
        rw.mkdir()
        inp.mkdir()
        in_rw(call).mkdir(parents=True, exist_ok=True)
        container_payload = dict(payload, release=recorded)
        (in_rw(call) / 'in.json').write_text(json.dumps(container_payload, indent=2, sort_keys=True) + '\n')
        for p in outs:
            in_rw(p).parent.mkdir(parents=True, exist_ok=True)
        budget = _Budget(INPUT_MAX_BYTES, INPUT_MAX_ENTRIES, 'staged inputs')
        for p in inouts:
            in_rw(p).parent.mkdir(parents=True, exist_ok=True)
            _copy_back(Path(p), in_rw(p), budget)
        (inp / 'entry').mkdir()
        for name in ENTRY_PARTS:
            src = ENTRY.with_name(name)
            _write_new(inp / 'entry' / name, src.read_bytes(), 0o444)
        from caesrbench.agentpod.docker_backend import OneShotMount
        mounts = [OneShotMount(str(rw), w, writable=True), OneShotMount(site, recorded),
                  OneShotMount(str(inp / 'entry'), ENTRY_MOUNT)]
        for i, p in enumerate(ins):
            if not os.path.lexists(p):
                record['inputs'][p] = 'missing'
                continue
            if any(_within(p, o) for o in inouts):     # already in the staged copy of that directory
                record['inputs'][p] = 'in ' + next(o for o in inouts if _within(p, o))
                continue
            under = _within(p, w)
            if os.path.islink(p):
                if under:      # the same link, resolved inside the container
                    in_rw(p).parent.mkdir(parents=True, exist_ok=True)
                    os.symlink(os.readlink(p), in_rw(p))
                    record['inputs'][p] = 'link'
                else:
                    record['inputs'][p] = 'link (not delivered)'
                continue
            (inp / str(i)).mkdir()
            staged = inp / str(i) / (Path(p).name or 'input')
            _stage(p, staged, budget)
            if under:          # the mount point inside the writable staging tree
                mp = in_rw(p)
                mp.parent.mkdir(parents=True, exist_ok=True)
                if staged.is_dir():
                    mp.mkdir(exist_ok=True)
                elif not mp.exists():
                    mp.touch()
            mounts.append(OneShotMount(str(staged), p))
            record['inputs'][p] = 'staged'
        uid, gid = _container_user()
        if os.geteuid() == 0:
            _chown_tree(stage, uid, gid)
        if backend is None:
            from caesrbench.agentpod.backend import get_backend
            backend = get_backend('docker')
        argv = ['/bin/sh', '-c', WRAPPER, 'c4-entry', python_in, call,
                python_in, '-I', '-B', entry_in, command, f'{call}/in.json', f'{call}/out.json']
        from caesrbench.agentpod.docker_backend import DockerError
        try:
            run = backend.run_oneshot(name_hint=f'c4-{command}', command=argv, mounts=mounts, workdir=call,
                                      timeout=timeout, user=f'{uid}:{gid}', cpus=CPUS, memory=MEMORY_BYTES,
                                      gpus=GPUS.get(command, 0))
        except DockerError as exc:
            raise C4HostError(f'c4_entry {command}: one-shot container failed: {exc}') from exc
        for k in ('stdout', 'stderr'):
            (out_dir / f'{k}.txt').write_bytes(run[k])
        record.update(argv=run['argv'], seconds=run['seconds'], exit_code=run['exit_code'], timed_out=run['timed_out'],
                      container={k: run.get(k) for k in ('name', 'uid', 'image', 'user', 'gpus', 'mounts', 'cleanup',
                                                         'oom_killed')})
        try:
            record['interpreter_version'] = _read_nofollow(in_rw(call) / VERSION_FILE, VERSION_MAX,
                                                           'interpreter version').decode(errors='replace').strip()
        except C4HostError:
            pass
        tail = run['stderr'][-2000:].decode(errors='replace')
        if run['timed_out']:
            raise C4HostError(f'c4_entry {command} timed out after {timeout} s ({out_dir})')
        if not run['cleanup'].get('confirmed_gone'):
            raise C4HostError(f'c4_entry {command}: removal of container {run["name"]} not confirmed')
        copy_budget = _Budget(OUTPUT_MAX_BYTES, OUTPUT_MAX_ENTRIES, 'container output')
        for p in outs:
            if os.path.lexists(in_rw(p)):
                _copy_back(in_rw(p), Path(p), copy_budget, os.path.relpath(p, w))
        for p in inouts:
            src = in_rw(p)
            if os.path.islink(src) or not os.path.isdir(src):
                raise C4HostError(f'container output {p} is no longer a directory')
            new, old = Path(p).with_name(f'.{Path(p).name}.oneshot-new'), Path(p).with_name(f'.{Path(p).name}.oneshot-old')
            _copy_back(src, new, copy_budget, os.path.relpath(p, w))
            os.rename(p, old)
            os.rename(new, p)
            _remove_tree(old)
        try:
            raw = _read_nofollow(in_rw(call) / 'out.json', OUT_JSON_MAX, 'out.json')
            _write_new(out_dir / 'out.json', raw, 0o600)
            out = json.loads(raw)
            if not isinstance(out, dict):
                raise ValueError('out.json is not a JSON object')
        except (C4HostError, ValueError) as exc:
            raise C4HostError(f'c4_entry {command} exit {run["exit_code"]}, no result ({exc}); stderr: {tail}') from exc
        if run['exit_code'] != 0:
            raise C4HostError(f'c4_entry {command} exit {run["exit_code"]}: {out.get("error")}; see {out_dir}')
        out = _map_back(out, recorded, site)
        out['host_call'] = record
        return out
    finally:
        (out_dir / 'host_call.json').write_text(json.dumps(record, indent=2, sort_keys=True, default=str) + '\n')
        _remove_tree(stage)
