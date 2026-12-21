"""the content digest of a material tree, shared by the publisher
(``scripts/agentpod_hf_materials.py``) and the harness's content-keyed index lookup (``hf_materials``).

One implementation: the publisher imports it from here.

Digest: over the entries the delivery writer of ``kind`` reads (``__pycache__`` directories left out
unless ``tar-all``, as ``materials._tar_dir`` and ``sim_pod.tar_writer`` do), in ``os.walk`` order with
sorted names: relative path, type, permission bits, size, symlink target, file SHA-256 -- no mtime,
owner or inode -- plus one line per regular file that is a further hard link of a file met
earlier in the walk (both writers use ``tarfile``, which turns such a file into a hard-link entry; the
``tree`` writer drops it): the digest stays at least as strict as either writer. Hard-link-free trees
keep the digest values of the first version.

Equal digest for one kind => the writer of that kind produces the same archive apart from mtimes:
``tree`` (``sim_pod.tar_writer``: regular files with their full mode, symlinks, uid/gid 0, no directory
entries) and ``tar`` / ``tar-all`` (``materials._tar_dir``: regular files with modes normalised to
0644/0755, no symlinks, entries for directories with nothing to deliver) read only path, type, mode,
size, link target, content and hard-link structure, all of which the digest covers.

Cache (:class:`DigestCache`): JSON ``{version, entries: {"<listing digest>:<all|nopycache>:v<N>": rec}}``
(listing digest of ``material_cache.listing``: names, sizes, mtimes, modes; any change gives a new key),
read without a lock (atomic replacement), each update a read-modify-write under ``<file>.lock`` with a
temporary file unique per process and thread. Two processes may hash the same tree; both write the
same record.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

CONTENT_VERSION = 1            # digest header (values unchanged for hard-link-free trees)
CACHE_VERSION = 2              # cache key: v1 entries predate the hard-link lines and are not reused
HASH_BLOCK = 1 << 20
ENV_DIGESTS = 'CAESRBENCH_AGENTPOD_HF_CONTENT_DIGESTS'
_WORKSPACE = site_config.WORKSPACE
_REPO_ROOT = Path(__file__).resolve().parents[3]
_SUBPATH = Path('.cache') / 'harbor' / 'agentpod' / 'hf-materials' / 'content-digests.json'


class DigestTimeout(RuntimeError):
    pass


def default_path() -> Path:
    raw = os.environ.get(ENV_DIGESTS)
    if raw is not None and raw.strip():
        return Path(raw)
    return (_WORKSPACE if _WORKSPACE.is_dir() else _REPO_ROOT) / _SUBPATH


def keeps_pycache(kind: str) -> bool:
    return kind == 'tar-all'


def mode_of(kind: str) -> str:
    return 'all' if keeps_pycache(kind) else 'nopycache'


def content_digest(root: Path, kind: str, *, deadline: float | None = None) -> tuple[str, int, int]:
    """``(sha256, file bytes, entries)`` of the tree as the writer of ``kind`` reads it (module docstring).
    ``deadline`` (``time.monotonic`` value): :class:`DigestTimeout` once passed."""
    root = Path(root)
    keep = keeps_pycache(kind)
    h = hashlib.sha256(f'wb-material-content-v{CONTENT_VERSION}\0{mode_of(kind)}\0'.encode())
    nbytes = count = 0
    first_link: dict = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if keep or d != '__pycache__')
        rel_dir = Path(dirpath).relative_to(root)
        for name in sorted(dirnames + filenames):
            if deadline is not None and time.monotonic() > deadline:
                raise DigestTimeout(f'content digest of {root} not finished in time')
            p = Path(dirpath) / name
            st = os.lstat(p)
            m = st.st_mode
            kind_c, size, target, fsha, link = 'o', 0, '', '', None
            rel = (rel_dir / name).as_posix()
            if stat.S_ISLNK(m):
                kind_c, target = 'l', os.readlink(p)
            elif stat.S_ISDIR(m):
                kind_c = 'd'
            elif stat.S_ISREG(m):
                kind_c, size = 'f', st.st_size
                if st.st_nlink > 1:
                    ino = (st.st_dev, st.st_ino)
                    link = first_link.get(ino)
                    if link is None:
                        first_link[ino] = rel
                fh = hashlib.sha256()
                with open(p, 'rb', buffering=0) as f:
                    while block := f.read(HASH_BLOCK):
                        fh.update(block)
                        if deadline is not None and time.monotonic() > deadline:
                            raise DigestTimeout(f'content digest of {root} not finished in time')
                fsha = fh.hexdigest()
                nbytes += size
            h.update(f'{rel}\0{kind_c}\0{stat.S_IMODE(m):o}\0{size}\0{target}\0{fsha}\n'
                     .encode('utf-8', 'surrogateescape'))
            if link is not None:
                h.update(f'=hardlink\0{rel}\0{link}\n'.encode('utf-8', 'surrogateescape'))
            count += 1
    return h.hexdigest(), nbytes, count


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None                         # damaged: treated as empty, rewritten on the next put
    return data if isinstance(data, dict) else None


class DigestCache:
    """Content digests by listing digest (module docstring). ``hasher(root, kind, deadline=None)``
    defaults to :func:`content_digest` (the publisher passes its own name so tests can count calls)."""

    def __init__(self, path: Path | None = None, *, hasher=None):
        self.path = Path(path) if path is not None else default_path()
        self.hasher = hasher or content_digest

    @staticmethod
    def key(listing: str, kind: str) -> str:
        return f'{listing}:{mode_of(kind)}:v{CACHE_VERSION}'

    def get(self, listing: str, kind: str):
        data = _read(self.path) or {}
        entries = data.get('entries')
        return entries.get(self.key(listing, kind)) if isinstance(entries, dict) else None

    def put(self, listing: str, kind: str, rec: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path.with_name(self.path.name + '.lock'), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            data = _read(self.path) or {}
            if not isinstance(data.get('entries'), dict):
                data = {'version': 1, 'entries': {}}
            data['entries'][self.key(listing, kind)] = rec
            tmp = self.path.with_name(f'.{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
            try:
                tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + '\n')
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
                raise
        finally:
            os.close(fd)

    def digest(self, root: Path, kind: str, listing: str, log=None, *, deadline: float | None = None) -> dict:
        rec = self.get(listing, kind)
        if rec is not None:
            return {**rec, 'cached': True}
        t0 = time.monotonic()
        if deadline is None:
            d, nbytes, entries = self.hasher(root, kind)
        else:
            d, nbytes, entries = self.hasher(root, kind, deadline=deadline)
        secs = round(time.monotonic() - t0, 1)
        rec = {'content_digest': d, 'bytes': nbytes, 'entries': entries, 'seconds': secs, 'path': str(root),
               'hashed_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
        self.put(listing, kind, rec)
        if log:
            log(f'hashed {root} {nbytes} bytes {secs}s ({nbytes / max(secs, 0.1) / 1e6:.0f} MB/s)')
        return {**rec, 'cached': False}
