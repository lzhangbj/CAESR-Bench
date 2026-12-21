"""large material trees sent into Pods as cached compressed archives.

Off by default. ``CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS`` unset, empty, ``0`` or ``off``: every
load is exactly as before (one uncompressed tar stream per source, no extra record fields).
``gzip`` or ``zstd``: a directory source (``tar``, ``tar-all`` or ``tree`` delivery step) of at least
:data:`DEFAULT_MIN_MIB` MiB of file data goes as a compressed archive kept in a host cache; anything
else is refused (:class:`MaterialCacheError`).

The archive is the byte stream today's writer produces (``materials._tar_dir`` or
``sim_pod.tar_writer``: same entries, exclusions, ownership, modes and symlinks), piped through the
compressor, so extracting it in the loader gives the same tree. The loader extracts it with
``tar -xzf -`` (gzip) or ``tar -I zstd -xf -`` (zstd); tar reports a failed decompressor in its exit
status.

Clocks. Archives are built only by :func:`prepare`, which the launchers call before the Pod is
created (``runner`` before ``agent_pod_start``, ``evaluate_common.start_offline_pod`` before the
create call): before the admission permit, the load slot, the loader's start wait and loading time
(``WB_LOAD_TIMEOUT``) and the Pod's ``activeDeadlineSeconds``. :func:`plan` (inside
``materials.load``, before the load slot) never builds: it uses an archive that exists for the
tree's current listing, or the uncompressed path.

Cache (:func:`cache_dir`): ``<key>.tar.gz|.tar.zst`` named by a digest of the tree listing (relative
path, type, size, mtime_ns, mode and symlink target of every entry), the writer kind, the format and
the level. A changed tree has a new key; old archives age out by least-recent use under a size cap
(:data:`DEFAULT_CAP_GIB`). A loader holds a shared ``flock`` on the archive while streaming it;
eviction takes an exclusive non-blocking lock, so an archive in use is never removed. Building is
refused (uncompressed path) when the cache's filesystem has less than :data:`DEFAULT_FLOOR_GIB` free.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import stat
import subprocess
import tarfile
import threading
import time
from pathlib import Path
from caesrbench import site_config

ENV_COMPRESS = 'CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS'
ENV_LEVEL = 'CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS_LEVEL'
ENV_MIN_MIB = 'CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS_MIN_MIB'
ENV_DIR = 'CAESRBENCH_AGENTPOD_MATERIAL_CACHE_DIR'
ENV_CAP_GIB = 'CAESRBENCH_AGENTPOD_MATERIAL_CACHE_CAP_GIB'
ENV_FLOOR_GIB = 'CAESRBENCH_AGENTPOD_MATERIAL_CACHE_FREE_FLOOR_GIB'
OFF_VALUES = ('', '0', 'off')
FORMATS = {
    'gzip': {'suffix': '.tar.gz', 'level': 1, 'levels': range(1, 10),
             'compress': lambda lvl: ['gzip', f'-{lvl}', '-n', '-c'],
             'decompress': ['gzip', '-dc'], 'tar_flags': '-xzf -'},
    'zstd': {'suffix': '.tar.zst', 'level': 3, 'levels': range(1, 20),
             'compress': lambda lvl: ['zstd', f'-{lvl}', '-T1', '-q', '-c'],
             'decompress': ['zstd', '-dc', '-q'], 'tar_flags': '-I zstd -xf -'},
}
DEFAULT_MIN_MIB = 256
# 100 GiB: every task has its own copy of the Python runtime tree (about
# 2.5 GB compressed each, keyed by its own listing), so 40 GiB could not hold the fifteen C2 tasks' trees next to
# the per-case packages and the large archives were being evicted and rebuilt. A typical scratch disk has
# several hundred GiB free; the free-space floor below still stops builds when space is short.
DEFAULT_CAP_GIB = 100.0
DEFAULT_FLOOR_GIB = 300.0
WORKSPACE = site_config.WORKSPACE
REPO_ROOT = Path(__file__).resolve().parents[3]
_SUBDIR = Path('.cache') / 'harbor' / 'agentpod' / 'material-cache'
DEFAULT_DIR = (WORKSPACE if WORKSPACE.is_dir() else REPO_ROOT) / _SUBDIR
FORBIDDEN_PREFIXES = ('/root', '/tmp', '/var/tmp') + site_config.EXTRA_FORBIDDEN_PREFIXES
TREE_KINDS = ('tar', 'tar-all', 'tree')
DIGEST_VERSION = 1
NICE = 15
_TMP_PREFIX = '.tmp-'
_BUILT: dict = {}          # key -> build seconds, for the first load record after a build here


class MaterialCacheError(ValueError):
    pass


def mode() -> str | None:
    """The configured format, or None (off). Unknown values are refused."""
    raw = os.environ.get(ENV_COMPRESS)
    if raw is None or raw.strip().lower() in OFF_VALUES:
        return None
    v = raw.strip().lower()
    if v not in FORMATS:
        raise MaterialCacheError(f'{ENV_COMPRESS}={raw!r}: expected one of off, gzip, zstd')
    return v


def _number(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        v = float(raw)
    except ValueError:
        raise MaterialCacheError(f'{name}={raw!r} is not a number') from None
    if not v >= minimum:
        raise MaterialCacheError(f'{name}={raw!r} below {minimum}')
    return v


def level(fmt: str) -> int:
    lvl = int(_number(ENV_LEVEL, FORMATS[fmt]['level'], minimum=1))
    if lvl not in FORMATS[fmt]['levels']:
        raise MaterialCacheError(f'{ENV_LEVEL}={lvl} not a valid {fmt} level')
    return lvl


def min_bytes() -> int:
    return int(_number(ENV_MIN_MIB, DEFAULT_MIN_MIB) * (1 << 20))


def cap_bytes() -> int:
    return int(_number(ENV_CAP_GIB, DEFAULT_CAP_GIB) * (1 << 30))


def floor_bytes() -> int:
    return int(_number(ENV_FLOOR_GIB, DEFAULT_FLOOR_GIB) * (1 << 30))


def cache_dir() -> Path:
    """The cache directory: never on the root filesystem nor under FORBIDDEN_PREFIXES."""
    raw = os.environ.get(ENV_DIR)
    if raw is not None and not raw.strip():
        raise MaterialCacheError(f'{ENV_DIR} is empty')
    d = Path(raw) if raw is not None else DEFAULT_DIR
    if not d.is_absolute():
        raise MaterialCacheError(f'material cache directory {d} is not absolute')
    resolved = Path(os.path.realpath(d))
    for p in FORBIDDEN_PREFIXES:
        if resolved == Path(p) or str(resolved).startswith(p + '/'):
            raise MaterialCacheError(f'material cache directory {resolved} is under {p}')
    probe = resolved
    while not probe.exists():
        probe = probe.parent
    if os.stat(probe).st_dev == os.stat('/').st_dev:
        raise MaterialCacheError(f'material cache directory {resolved} is on the root filesystem')
    return resolved


# --------------------------------------------------------------------------- listing digest
def listing(root: Path) -> tuple[str, int, int]:
    """``(sha256, file bytes, entries)`` over every entry below ``root`` (not following symlinks):
    relative path, type, size, mtime_ns, mode and, for symlinks, the target. Wider than what is
    delivered (``__pycache__`` included): any change below the tree gives a new key."""
    root = Path(root)
    h = hashlib.sha256(f'wb-material-listing-v{DIGEST_VERSION}\0'.encode())
    nbytes = count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        rel_dir = Path(dirpath).relative_to(root)
        for name in sorted(dirnames + filenames):
            p = Path(dirpath) / name
            st = os.lstat(p)
            link = os.readlink(p) if stat.S_ISLNK(st.st_mode) else ''
            h.update(f'{(rel_dir / name).as_posix()}\0{st.st_mode:o}\0{st.st_size}\0{st.st_mtime_ns}\0'
                     f'{link}\0'.encode('utf-8', 'surrogateescape'))
            count += 1
            if stat.S_ISREG(st.st_mode):
                nbytes += st.st_size
    return h.hexdigest(), nbytes, count


def writer_for(kind: str, path: Path):
    """Today's stream writer for a ``delivery_steps`` kind (the one ``materials.load`` uses)."""
    if kind == 'tree':
        from caesrbench.agentpod.sim_pod import tar_writer
        return tar_writer(path)
    from caesrbench.agentpod.materials import _tar_dir
    return _tar_dir(path, keep_pycache=(kind == 'tar-all'))


def archive_key(kind: str, digest: str, fmt: str, lvl: int) -> str:
    return hashlib.sha256(f'{kind}\0{digest}\0{fmt}\0{lvl}'.encode()).hexdigest()[:40]


def archive_path(d: Path, key: str, fmt: str) -> Path:
    return d / (key + FORMATS[fmt]['suffix'])


def extract_argv(argv: list[str], fmt: str) -> list[str]:
    """The compressed form of a ``delivery_steps`` tree command
    (``sh -c 'mkdir -p "D" && tar -xf - -C "D" --no-same-owner'``)."""
    if len(argv) != 3 or argv[:2] != ['sh', '-c'] or ' && tar -xf - -C ' not in argv[2]:
        raise MaterialCacheError(f'unexpected tree delivery command {argv!r}')
    return ['sh', '-c', argv[2].replace(' && tar -xf - -C ', f' && tar {FORMATS[fmt]["tar_flags"]} -C ', 1)]


# --------------------------------------------------------------------------- building (prepare only)
class _Tee:
    """File object for the writer: forwards to the compressor and to an entry counter."""

    def __init__(self, out, side):
        self.out, self.side, self.bytes = out, side, 0

    def write(self, b):
        self.out.write(b)
        self.side.write(b)
        self.bytes += len(b)
        return len(b)


def _count_members(fobj) -> int:
    n = 0
    with tarfile.open(fileobj=fobj, mode='r|') as tf:
        for _ in tf:
            n += 1
    return n


def _build(kind: str, src: Path, dest: Path, fmt: str, lvl: int) -> dict:
    """Write ``dest`` (temp name, verify, rename). Returns build evidence."""
    tmp = dest.with_name(f'{_TMP_PREFIX}{dest.name}.{os.getpid()}.{threading.get_ident()}')
    t0 = time.monotonic()
    rfd, wfd = os.pipe()
    counted: dict = {}

    def count():
        with os.fdopen(rfd, 'rb') as r:
            try:
                counted['n'] = _count_members(r)
            except BaseException as exc:      # noqa: BLE001 - reported below
                counted['error'] = f'{type(exc).__name__}: {exc}'
            finally:
                while r.read(1 << 20):        # never block the writer
                    pass
    th = threading.Thread(target=count, daemon=True)
    th.start()
    side = os.fdopen(wfd, 'wb')
    try:
        try:
            with open(tmp, 'wb') as out:
                p = subprocess.Popen(['nice', '-n', str(NICE), *FORMATS[fmt]['compress'](lvl)],
                                     stdin=subprocess.PIPE, stdout=out)
                tee = _Tee(p.stdin, side)
                try:
                    writer_for(kind, src)(tee)
                finally:
                    p.stdin.close()
                    rc = p.wait()
        finally:
            side.close()
        th.join()
        if rc != 0:
            raise MaterialCacheError(f'{fmt} exited {rc} while building {dest.name}')
        if 'n' not in counted:
            raise MaterialCacheError(f'could not count the stream for {dest.name}: {counted.get("error")}')
        t1 = time.monotonic()
        dec = subprocess.Popen(['nice', '-n', str(NICE), *FORMATS[fmt]['decompress'], str(tmp)],
                               stdout=subprocess.PIPE)
        try:
            listed = _count_members(dec.stdout)
            while dec.stdout.read(1 << 20):
                pass
        finally:
            drc = dec.wait()
        if drc != 0 or listed != counted['n']:
            raise MaterialCacheError(f'archive {dest.name} lists {listed} entries (rc {drc}), '
                                     f'the stream had {counted["n"]}')
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
        return {'entries': listed, 'uncompressed_bytes': tee.bytes, 'compressed_bytes': dest.stat().st_size,
                'build_seconds': round(t1 - t0, 2), 'verify_seconds': round(time.monotonic() - t1, 2)}
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _locked(path: Path, flags: int):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, flags)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _remove_abandoned(d: Path, p: Path, removed: list) -> None:
    """A temp file whose builder is gone (its key's build lock is free) is removed."""
    key = p.name[len(_TMP_PREFIX):].split('.', 1)[0]
    lock = d / 'locks' / f'{key}.lock'
    if not lock.exists():
        return
    try:
        fd = _locked(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return                                    # still being built
    try:
        size = p.stat().st_size
        os.unlink(p)
        removed.append({'archive': p.name, 'bytes': size, 'abandoned_temp': True})
    except FileNotFoundError:
        pass
    finally:
        os.close(fd)


def evict(d: Path, cap: int, keep=()) -> list[dict]:
    """Remove least recently used archives no load is using until the cache is at most ``cap``
    bytes. ``keep``: names never removed. Lock-protected (one evictor at a time)."""
    removed = []
    lk = _locked(d / '.evict.lock', fcntl.LOCK_EX)
    try:
        rows = []
        for p in d.iterdir():
            if p.name.startswith(_TMP_PREFIX):
                _remove_abandoned(d, p, removed)
                continue
            if p.name.startswith('.') or not p.name.endswith(tuple(f['suffix'] for f in FORMATS.values())):
                continue
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            rows.append((st.st_mtime, p, st.st_size))
        total = sum(r[2] for r in rows)
        for _, p, size in sorted(rows, key=lambda r: r[0]):
            if total <= cap:
                break
            if p.name in keep:
                continue
            try:
                fd = os.open(p, os.O_RDONLY)
            except FileNotFoundError:
                total -= size
                continue
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue                      # a load is streaming it
                os.unlink(p)
                total -= size
                removed.append({'archive': p.name, 'bytes': size})
            finally:
                os.close(fd)
    finally:
        os.close(lk)
    return removed


def ensure(kind: str, src: Path, *, fmt: str | None = None, skip_build=None) -> dict:
    """Make sure the archive for ``src`` (delivery ``kind``) exists; build it if not. Returns a
    record ``{'source', 'kind', 'result': small|hit|built|waited|refused_low_space|failed, ...}``.
    ``skip_build`` (optional ``info -> bool``, ``info``: this record so far with ``key``,
    ``archive`` and ``listing_digest``): called for every tree at or above the size threshold; when
    it is true for an archive that does not exist yet, nothing is built (``result`` ``skipped_hf``;
    the Pod pulls it from Hugging Face and the archive is built only if that fails)."""
    fmt = fmt or mode()
    if fmt is None:
        raise MaterialCacheError('material compression is off')
    lvl = level(fmt)
    t0 = time.monotonic()
    digest, nbytes, entries = listing(src)
    rec = {'source': str(src), 'kind': kind, 'format': fmt, 'level': lvl, 'tree_bytes': nbytes,
           'tree_entries': entries, 'listing_digest': digest}
    if nbytes < min_bytes():
        return {**rec, 'result': 'small'}
    d = cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    key = archive_key(kind, digest, fmt, lvl)
    dest = archive_path(d, key, fmt)
    rec.update(key=key, archive=str(dest))
    # asked for every archived tree (the HF lookup is recorded there), its answer used only here
    skip = skip_build is not None and skip_build(dict(rec))
    if dest.exists():
        os.utime(dest)
        return {**rec, 'result': 'hit', 'compressed_bytes': dest.stat().st_size}
    if skip:
        return {**rec, 'result': 'skipped_hf'}
    (d / 'locks').mkdir(exist_ok=True)
    lk = _locked(d / 'locks' / f'{key}.lock', fcntl.LOCK_EX)     # one builder per archive
    try:
        if dest.exists():
            os.utime(dest)
            return {**rec, 'result': 'waited', 'waited_seconds': round(time.monotonic() - t0, 2),
                    'compressed_bytes': dest.stat().st_size}
        free = shutil.disk_usage(d).free
        if free < floor_bytes():
            return {**rec, 'result': 'refused_low_space', 'free_bytes': free, 'floor_bytes': floor_bytes()}
        try:
            built = _build(kind, Path(src), dest, fmt, lvl)
        except (OSError, MaterialCacheError, tarfile.TarError) as exc:
            return {**rec, 'result': 'failed', 'error': f'{type(exc).__name__}: {exc}'[:300]}
        if listing(src)[0] != digest:            # changed while building: the archive is not current
            os.unlink(dest)
            return {**rec, 'result': 'failed', 'error': 'source tree changed while the archive was built'}
        rec.update(built, result='built')
        _BUILT[key] = built['build_seconds']
    finally:
        os.close(lk)
    rec['evicted'] = evict(d, cap_bytes(), keep={dest.name})
    return rec


def tree_steps(mounts, volume_root: str):
    from caesrbench.agentpod.runtime_layout import delivery_steps

    class _L:
        pass
    layout = _L()
    layout.mounts = tuple(mounts)
    return [(k, p, a) for k, p, a in delivery_steps(layout, volume_root) if k in TREE_KINDS]


def prepare(mounts, *, log=None, volume_root: str = '/m', skip_build=None) -> list[dict]:
    """Build (or wait for another process's build of) every archive the loads of ``mounts`` will
    use. Call before the Pod is created. Off: returns [] and does nothing. ``skip_build``: see
    :func:`ensure` (None: unchanged)."""
    fmt = mode()
    if fmt is None:
        return []
    out, seen = [], set()
    for kind, path, _ in tree_steps(mounts, volume_root):
        if (kind, str(path)) in seen:
            continue
        seen.add((kind, str(path)))
        rec = (ensure(kind, Path(path), fmt=fmt) if skip_build is None
               else ensure(kind, Path(path), fmt=fmt, skip_build=skip_build))
        rec.pop('listing_digest', None)
        if rec['result'] != 'small':
            out.append(rec)
            if log:
                log(rec)
    return out


# --------------------------------------------------------------------------- loading (never builds)
class Planned:
    """A cached archive chosen for one load step; holds a shared lock until :meth:`close`."""

    def __init__(self, path: Path, fd: int, fmt: str, lvl: int, key: str, nbytes: int):
        self.path, self.fd, self.fmt, self.level, self.key, self.bytes = path, fd, fmt, lvl, key, nbytes

    def writer(self):
        fd = self.fd

        def write(fobj):
            with os.fdopen(os.dup(fd), 'rb') as f:
                f.seek(0)
                while block := f.read(1 << 20):
                    fobj.write(block)
        return write

    def evidence(self) -> dict:
        built = _BUILT.pop(self.key, None)
        return {'used': True, 'format': self.fmt, 'level': self.level, 'compressed_bytes': self.bytes,
                'cache': 'hit' if built is None else 'built', 'build_seconds': built, 'key': self.key}

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def plan(kind: str, path: Path, fmt: str) -> tuple[Planned | None, dict | None]:
    """The archive to send for one step, or ``(None, reason record)``; ``(None, None)`` when the
    step is not a candidate (not a tree, or small). Never builds."""
    if kind not in TREE_KINDS:
        return None, None
    lvl = level(fmt)
    digest, nbytes, _ = listing(path)
    if nbytes < min_bytes():
        return None, None
    d = cache_dir()
    key = archive_key(kind, digest, fmt, lvl)
    dest = archive_path(d, key, fmt)
    try:
        fd = os.open(dest, os.O_RDONLY)
    except FileNotFoundError:
        return None, {'used': False, 'format': fmt, 'level': lvl, 'reason': 'no archive for the current tree',
                      'key': key}
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        st = os.fstat(fd)
        if st.st_nlink == 0:                     # evicted before the lock was taken
            os.close(fd)
            return None, {'used': False, 'format': fmt, 'level': lvl, 'reason': 'archive evicted', 'key': key}
        os.utime(dest)                           # least-recently-used order
    except BaseException:
        os.close(fd)
        raise
    return Planned(dest, fd, fmt, lvl, key, st.st_size), None


def main(argv=None) -> int:
    """``python -m caesrbench.agentpod.material_cache KIND:PATH ...`` (KIND tree, tar or tar-all):
    build the archives ahead of a batch (with the switch set), e.g. for companion Pods whose first
    build would otherwise happen while the run's proxy Pod already exists. Prints one JSON line each."""
    import json
    import sys
    args = sys.argv[1:] if argv is None else argv
    fmt = mode()
    if fmt is None or not args:
        print(f'usage: {ENV_COMPRESS}=gzip|zstd python -m caesrbench.agentpod.material_cache KIND:PATH ...',
              file=sys.stderr)
        return 2
    for a in args:
        kind, _, path = a.partition(':')
        if kind not in TREE_KINDS or not Path(path).is_dir():
            print(f'bad argument {a!r}', file=sys.stderr)
            return 2
        rec = ensure(kind, Path(path), fmt=fmt)
        print(json.dumps(rec, sort_keys=True), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
