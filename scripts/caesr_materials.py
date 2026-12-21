#!/usr/bin/env python3
"""Download and rebuild the CAESR-Bench task materials (standard library only, Python >= 3.12).

The materials are published in the Hugging Face dataset ``Linz99/CAESR-Bench`` as content-addressed packs
(``index.json``, ``manifests/*.json.gz`` and ``packs/<bucket>/*.tar[.gz]``). This tool turns a downloaded copy back into the materials
root the harness reads::

    <materials root>/tasks/<task>/...      one directory per task
    <materials root>/shared/...            objects shared between tasks (hard links into the task trees)

Subcommands::

    list        [--from DIR]                      tasks, status and download sizes (needs DIR/index.json)
    fetch       --to DIR [--tasks T ...]          download what the tasks need (huggingface_hub if
                                                  installed; otherwise prints the exact ``hf download``
                                                  commands)
    materialize --from DIR --to ROOT [--tasks T ...]
                                                  rebuild tasks/<task>/ and shared/ under ROOT; hard links
                                                  where the source had them (copy fallback, reported);
                                                  every written file is checked against its sha256;
                                                  idempotent (verified files are kept)
    verify      --root ROOT [--from DIR] [--tasks T ...]
                                                  re-check an existing tree against the manifests

Downloaded files are untrusted input: the index, manifests and packs are checked by size and sha256 along
the chain index.json -> manifests -> packs -> objects; only the declared paths are written (no absolute
paths, no ``..``, nothing below a symbolic link, links may not point outside ROOT, except absolute links
inside a container root filesystem ``.../rootfs/...``, which name files of the container and are created
as recorded without being followed); pack members are read
as plain data (never extracted by name); no existing file is modified in place (new files are written
beside it and renamed over it).
"""
from __future__ import annotations

import argparse
import errno
import gzip
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import zlib
from pathlib import Path

REPO_ID = 'Linz99/CAESR-Bench'
INDEX = 'index.json'
INDEX_SCHEMA = 'caesr-hf-index-v1'
MANIFEST_SCHEMA = 'caesr-hf-manifest-v1'
COMMON = '_shared'          # shared files no task links (always materialized)
ORPHANS = '_orphans'        # store objects no task links (materialized only for a full tree)
STATE_DIR = '.caesr-hf'     # <root>/.caesr-hf/: index and manifests used by the last materialize
DISTRIBUTED = 'distributed'
SHA_RE = re.compile(r'[0-9a-f]{64}')
UNIT_RE = re.compile(r'(D\d+\.\d+|_shared|_orphans)')
CHUNK = 1 << 20
FICLONE = 0x40049409


class Error(Exception):
    """Refused input or failed check (message for the user)."""


def task_key(name: str):
    """Natural order of task ids (D1.1 < D1.2 < D10.1)."""
    return [int(p) if p.isdigit() else p for p in re.split(r'(\d+)', name)]


def sha256_file(path, *, dir_fd=None) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    h = hashlib.sha256()
    with os.fdopen(fd, 'rb') as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- manifests (shared with the packer)
def check_rel(path: str) -> list[str]:
    """Components of a safe relative POSIX path (refused: absolute, empty, '.', '..', NUL, backslash)."""
    if not isinstance(path, str) or not path or path.startswith('/') or '\x00' in path or '\\' in path:
        raise Error(f'unsafe path {path!r}')
    parts = path.split('/')
    if any(p in ('', '.', '..') for p in parts):
        raise Error(f'unsafe path {path!r}')
    return parts


def container_link(path: str, target: str) -> bool:
    """An absolute link inside a container root filesystem (a directory named ``rootfs`` above it): its
    target names a file of the container, not of the host (e.g. a venv's ``bin/python -> /usr/bin/python3``).
    It is created as recorded; nothing is ever written or read through it here."""
    return target.startswith('/') and 'rootfs' in path.split('/')[:-1]


def check_link_target(path: str, target: str) -> None:
    """A symbolic link at ``path`` may only point (lexically) inside the materials root, except an absolute
    link inside a container root filesystem (:func:`container_link`)."""
    if not isinstance(target, str) or not target or '\x00' in target:
        raise Error(f'unsafe symbolic link {path!r} -> {target!r}')
    if container_link(path, target):
        return
    if target.startswith('/'):
        raise Error(f'unsafe symbolic link {path!r} -> {target!r}')
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    if joined == '..' or joined.startswith('../') or joined.startswith('/'):
        raise Error(f'symbolic link points outside the materials root: {path!r} -> {target!r}')


def resolve_link(path: str, links: dict[str, str], max_links: int = 40) -> None:
    """Resolve the link ``path`` the way the kernel would, following the other links of the manifests
    (``links``: path -> target): every step must stay inside the materials root; a chain may end at a
    container link (:func:`container_link`), whose target is a file of the container. Refused: a step
    above the root, an absolute target elsewhere, a loop (more than ``max_links`` links)."""
    todo = posixpath.dirname(path).split('/') + links[path].split('/')
    if container_link(path, links[path]):
        return
    stack: list[str] = []
    seen = 1
    while todo:
        part = todo.pop(0)
        if part in ('', '.'):
            continue
        if part == '..':
            if not stack:
                raise Error(f'symbolic link points outside the materials root: {path}')
            stack.pop()
            continue
        stack.append(part)
        cur = '/'.join(stack)
        if cur in links:
            seen += 1
            if seen > max_links:
                raise Error(f'symbolic link {path}: too many levels of links')
            tgt = links[cur]
            if container_link(cur, tgt):
                return
            if tgt.startswith('/'):
                raise Error(f'symbolic link {path} resolves through {cur} to an absolute path')
            stack.pop()
            todo = tgt.split('/') + todo


def unit_prefixes(unit: str) -> tuple[str, ...]:
    return ('shared/',) if unit.startswith('_') else (f'tasks/{unit}/', 'shared/')


def check_manifest(unit: str, man: dict) -> list[dict]:
    """Validated entries of one manifest (schema, unit, paths inside the unit, links inside the root)."""
    if not isinstance(man, dict) or man.get('schema') != MANIFEST_SCHEMA or man.get('unit') != unit:
        raise Error(f'manifest of {unit}: wrong schema or unit')
    packs = man.get('packs')
    if not isinstance(packs, list):
        raise Error(f'manifest of {unit}: no pack list')
    for p in packs:
        check_pack_name(p)
    prefixes = unit_prefixes(unit)
    out = []
    for e in man.get('entries', []):
        path = e.get('path')
        check_rel(path)
        kind = e.get('type')
        top = path in ('tasks', 'shared') or (not unit.startswith('_') and path == f'tasks/{unit}')
        if not (path.startswith(prefixes) or (top and kind == 'dir')):
            raise Error(f'manifest of {unit}: path outside its unit: {path!r}')
        if kind == 'file':
            if not (isinstance(e.get('sha256'), str) and SHA_RE.fullmatch(e['sha256'])
                    and isinstance(e.get('size'), int) and e['size'] >= 0 and isinstance(e.get('mode'), int)
                    and isinstance(e.get('pack'), int) and 0 <= e['pack'] < len(packs)):
                raise Error(f'manifest of {unit}: bad file entry {path!r}')
            if 'link' in e:
                check_rel(e['link'])
        elif kind == 'dir':
            if not isinstance(e.get('mode'), int):
                raise Error(f'manifest of {unit}: bad directory entry {path!r}')
        elif kind == 'symlink':
            check_link_target(path, e.get('target'))
        else:
            raise Error(f'manifest of {unit}: unknown entry type {kind!r} at {path!r}')
        out.append(e)
    return out


def check_pack_name(name: str) -> None:
    parts = check_rel(name)
    if parts[0] != 'packs' or not (name.endswith('.tar') or name.endswith('.tar.gz')):
        raise Error(f'unexpected pack name {name!r}')


def load_index(src: Path) -> dict:
    p = src / INDEX
    if not p.is_file():
        raise Error(f'{p} not found (download index.json first: see "fetch")')
    idx = json.loads(p.read_bytes())
    if idx.get('schema') != INDEX_SCHEMA:
        raise Error(f'{p}: unknown schema {idx.get("schema")!r}')
    return idx


def load_manifest(src: Path, idx: dict, unit: str) -> list[dict]:
    """Entries of ``unit`` (checked against the size and sha256 in the index)."""
    meta = idx['units'][unit]['manifest']
    check_rel(meta['path'])
    p = src / meta['path']
    if not p.is_file():
        raise Error(f'manifest {meta["path"]} missing in {src}')
    raw = p.read_bytes()
    if len(raw) != meta['size'] or hashlib.sha256(raw).hexdigest() != meta['sha256']:
        raise Error(f'manifest {meta["path"]}: size or sha256 differs from index.json')
    man = json.loads(gzip.decompress(raw) if meta['path'].endswith('.gz') else raw)
    entries = check_manifest(unit, man)
    for e in entries:
        if e['type'] == 'file':
            e['pack'] = man['packs'][e['pack']]
    return entries


def select_units(idx: dict, tasks: list[str] | None, *, orphans: bool | None = None) -> list[str]:
    """Units to materialize: the chosen distributed tasks plus the common shared unit (and, for a full
    tree, the orphan store objects)."""
    all_tasks = sorted(idx['tasks'], key=task_key)
    if tasks:
        unknown = [t for t in tasks if t not in idx['tasks']]
        if unknown:
            raise Error(f'unknown task(s): {", ".join(unknown)}')
        nd = [t for t in tasks if idx['tasks'][t]['status'] != DISTRIBUTED]
        if nd:
            raise Error('no data distributed for: ' + ', '.join(
                f'{t} ({idx["tasks"][t].get("note", idx["tasks"][t]["status"])})' for t in nd))
        chosen = sorted(set(tasks), key=task_key)
    else:
        chosen = [t for t in all_tasks if idx['tasks'][t]['status'] == DISTRIBUTED]
    units = list(chosen)
    if COMMON in idx['units']:
        units.append(COMMON)
    if (orphans if orphans is not None else not tasks) and ORPHANS in idx['units']:
        units.append(ORPHANS)
    return units


def merged_entries(src: Path, idx: dict, units: list[str]) -> dict[str, dict]:
    """``{path: entry}`` over the units (a path listed by several units must agree)."""
    out: dict[str, dict] = {}
    for unit in units:
        for e in load_manifest(src, idx, unit):
            old = out.get(e['path'])
            if old is None:
                out[e['path']] = e
            elif {k: v for k, v in old.items() if k != 'link'} != {k: v for k, v in e.items() if k != 'link'}:
                raise Error(f'{e["path"]}: manifests disagree')
    links = {p for p, e in out.items() if e['type'] == 'symlink'}
    for p in out:                                   # nothing below a symbolic link
        parts = p.split('/')
        for i in range(1, len(parts)):
            if '/'.join(parts[:i]) in links:
                raise Error(f'{p}: below the symbolic link {"/".join(parts[:i])}')
    for p in sorted(links):                         # resolved through other links, a target stays inside
        resolve_link(p, {q: out[q]['target'] for q in links})
    for p, e in out.items():
        if e['type'] != 'dir':
            parent = posixpath.dirname(p)
            if parent and parent in out and out[parent]['type'] != 'dir':
                raise Error(f'{p}: parent is not a directory')
    return out


def needed_packs(entries: dict[str, dict]) -> list[str]:
    return sorted({e['pack'] for e in entries.values() if e['type'] == 'file'})


# --------------------------------------------------------------------------- safe writes below a root
class Root:
    """Directory operations below one root directory, never following a symbolic link (``O_NOFOLLOW`` on
    every component, ``dir_fd`` relative calls)."""

    def __init__(self, path: Path, *, create: bool):
        if create:
            path.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self._cache: dict[str, int] = {}

    def close(self):
        for fd in self._cache.values():
            os.close(fd)
        self._cache.clear()
        os.close(self.fd)

    def dir_fd(self, rel_dir: str, *, create: bool) -> int:
        """fd of ``rel_dir`` ('' = root); missing directories are created when ``create``."""
        if rel_dir == '':
            return self.fd
        fd = self._cache.get(rel_dir)
        if fd is not None:
            return fd
        parent, name = posixpath.split(rel_dir)
        pfd = self.dir_fd(parent, create=create)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            fd = os.open(name, flags, dir_fd=pfd)
        except FileNotFoundError:
            if not create:
                raise
            try:
                os.mkdir(name, 0o755, dir_fd=pfd)
            except FileExistsError:
                pass
            fd = os.open(name, flags, dir_fd=pfd)
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR):
                raise Error(f'{rel_dir}: exists and is not a directory (or is a symbolic link)') from None
            raise
        if len(self._cache) >= 512:
            for k in list(self._cache)[:256]:
                os.close(self._cache.pop(k))
        self._cache[rel_dir] = fd
        return fd

    def split(self, rel: str, *, create: bool) -> tuple[int, str]:
        parent, name = posixpath.split(rel)
        return self.dir_fd(parent, create=create), name

    def lstat(self, rel: str):
        try:
            pfd, name = self.split(rel, create=False)
            return os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def tmp_name(self, name: str) -> str:
        return f'.{name[:180]}.caesr-tmp-{os.getpid()}'

    def write_stream(self, rel: str, reader, size: int, sha: str, mode: int) -> None:
        """Write ``size`` bytes of ``reader`` to ``rel`` (new inode, renamed into place) and check sha256."""
        pfd, name = self.split(rel, create=True)
        tmp = self.tmp_name(name)
        self._unlink_quiet(tmp, pfd)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=pfd)
        h = hashlib.sha256()
        left = size
        try:
            with os.fdopen(fd, 'wb') as out:
                while left:
                    chunk = reader.read(min(CHUNK, left))
                    if not chunk:
                        raise Error(f'{rel}: data ends early')
                    h.update(chunk)
                    out.write(chunk)
                    left -= len(chunk)
                os.fchmod(out.fileno(), mode & 0o777)
            if h.hexdigest() != sha:
                raise Error(f'{rel}: sha256 mismatch (corrupted pack?)')
            os.replace(tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
        except BaseException:
            self._unlink_quiet(tmp, pfd)
            raise

    def copy_from(self, src_rel: str, rel: str, sha: str, size: int, mode: int) -> str:
        """Copy ``src_rel`` to ``rel`` (reflink when the filesystem supports it), checked by sha256."""
        sfd_dir, sname = self.split(src_rel, create=False)
        sfd = os.open(sname, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=sfd_dir)
        with os.fdopen(sfd, 'rb') as src:
            pfd, name = self.split(rel, create=True)
            tmp = self.tmp_name(name)
            self._unlink_quiet(tmp, pfd)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                         dir_fd=pfd)
            how = 'copy'
            try:
                with os.fdopen(fd, 'wb') as out:
                    try:
                        import fcntl
                        fcntl.ioctl(out.fileno(), FICLONE, src.fileno())
                        how = 'reflink'
                    except (OSError, ImportError):
                        shutil.copyfileobj(src, out, CHUNK)
                    os.fchmod(out.fileno(), mode & 0o777)
                got = os.stat(tmp, dir_fd=pfd, follow_symlinks=False).st_size
                if got != size or sha256_file(tmp, dir_fd=pfd) != sha:
                    raise Error(f'{rel}: copy differs from {src_rel}')
                os.replace(tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            except BaseException:
                self._unlink_quiet(tmp, pfd)
                raise
        return how

    def hardlink(self, src_rel: str, rel: str) -> None:
        sfd0, sname = self.split(src_rel, create=False)
        sfd = os.dup(sfd0)                              # the next lookup may close cached descriptors
        try:
            pfd, name = self.split(rel, create=True)
            tmp = self.tmp_name(name)
            self._unlink_quiet(tmp, pfd)
            os.link(sname, tmp, src_dir_fd=sfd, dst_dir_fd=pfd, follow_symlinks=False)
            try:
                os.replace(tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            except BaseException:
                self._unlink_quiet(tmp, pfd)
                raise
        finally:
            os.close(sfd)

    def symlink(self, rel: str, target: str) -> None:
        pfd, name = self.split(rel, create=True)
        tmp = self.tmp_name(name)
        self._unlink_quiet(tmp, pfd)
        os.symlink(target, tmp, dir_fd=pfd)
        os.replace(tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)

    def chmod_dir(self, rel: str, mode: int) -> None:
        fd = self.dir_fd(rel, create=True)
        os.fchmod(fd, mode & 0o777)

    @staticmethod
    def _unlink_quiet(name: str, pfd: int) -> None:
        try:
            os.unlink(name, dir_fd=pfd)
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------- checks of an existing tree
class Checker:
    """Existing entries of a tree compared with manifest entries (sha256 cached per inode)."""

    def __init__(self, root: Root):
        self.root = root
        self.digest: dict[tuple[int, int], str] = {}

    def file_ok(self, e: dict, st) -> bool:
        if st is None or not stat.S_ISREG(st.st_mode) or st.st_size != e['size'] \
                or stat.S_IMODE(st.st_mode) != e['mode'] & 0o777:
            return False
        key = (st.st_dev, st.st_ino)
        if key not in self.digest:
            pfd, name = self.root.split(e['path'], create=False)
            self.digest[key] = sha256_file(name, dir_fd=pfd)
        return self.digest[key] == e['sha256']

    def problems(self, entries: dict[str, dict]) -> tuple[list[str], list[str]]:
        """(failures, notes): failures are content/mode/type differences; a link group whose members do
        not share one inode is a note (materialize falls back to copies where hard links fail)."""
        bad, notes = [], []
        groups: dict[str, set] = {}
        for p in sorted(entries):
            e = entries[p]
            try:
                st = self.root.lstat(p)
            except Error as exc:
                bad.append(str(exc))
                continue
            if e['type'] == 'dir':
                if st is None or not stat.S_ISDIR(st.st_mode):
                    bad.append(f'{p}: directory missing')
                elif stat.S_IMODE(st.st_mode) & 0o777 != e['mode'] & 0o777:
                    bad.append(f'{p}: directory mode {oct(stat.S_IMODE(st.st_mode))} != {oct(e["mode"])}')
            elif e['type'] == 'symlink':
                if st is None or not stat.S_ISLNK(st.st_mode):
                    bad.append(f'{p}: symbolic link missing')
                else:
                    pfd, name = self.root.split(p, create=False)
                    if os.readlink(name, dir_fd=pfd) != e['target']:
                        bad.append(f'{p}: symbolic link target differs')
            elif not self.file_ok(e, st):
                bad.append(f'{p}: missing or differs (type, size, mode or sha256)')
            elif 'link' in e:
                groups.setdefault(e['link'], set()).add((st.st_dev, st.st_ino))
        split = [g for g, inodes in groups.items() if len(inodes) > 1]
        if split:
            notes.append(f'{len(split)} hard-link group(s) stored as separate copies (e.g. {split[0]})')
        return bad, notes


# --------------------------------------------------------------------------- materialize
def materialize(src: Path, dst: Path, tasks: list[str] | None, *, orphans: bool | None = None,
                log=print) -> dict:
    idx = load_index(src)
    units = select_units(idx, tasks, orphans=orphans)
    entries = merged_entries(src, idx, units)
    packs = needed_packs(entries)
    for name in packs:
        meta = idx['packs'].get(name)
        if meta is None:
            raise Error(f'{name}: not listed in index.json')
        p = src / name
        if not p.is_file() or p.stat().st_size != meta['size']:
            raise Error(f'{name}: missing or incomplete in {src} (download it first: see "fetch")')
    root = Root(dst, create=True)
    stats = {'units': units, 'files_kept': 0, 'files_written': 0, 'hard_links': 0, 'copies': 0,
             'reflinks': 0, 'link_fallbacks': 0, 'packs_read': 0, 'bytes_from_packs': 0}
    try:
        files = {p: e for p, e in entries.items() if e['type'] == 'file'}
        for p in sorted(p for p, e in entries.items() if e['type'] == 'dir'):
            root.dir_fd(p, create=True)
        # 1. what is already there (verified by sha256); hard-link groups anchored on the first good member
        chk = Checker(root)
        have: dict[str, str] = {}                     # sha256 -> a verified path of the target
        anchor: dict[str, tuple[str, tuple]] = {}     # link label -> (path, inode)
        todo: list[str] = []
        for p in sorted(files):
            e = files[p]
            st = root.lstat(p)
            ok = chk.file_ok(e, st)
            if ok and 'link' in e:
                a = anchor.get(e['link'])
                if a is None:
                    anchor[e['link']] = (p, (st.st_dev, st.st_ino))
                elif a[1] != (st.st_dev, st.st_ino):
                    ok = False
            if ok:
                have.setdefault(e['sha256'], p)
                stats['files_kept'] += 1
            else:
                todo.append(p)
        # 2. objects not present anywhere in the target come from the packs (streamed, members as data)
        want: dict[str, list[str]] = {}
        for p in todo:
            sha = files[p]['sha256']
            if sha not in have:
                want.setdefault(sha, []).append(p)
        by_pack: dict[str, dict[str, int]] = {}
        for sha, paths in want.items():
            e = files[paths[0]]
            by_pack.setdefault(e['pack'], {})[sha] = e['size']
        for name in sorted(by_pack):
            expected = by_pack[name]
            got = read_pack(src / name, idx['packs'][name], expected, lambda sha, reader, size: (
                root.write_stream(want[sha][0], reader, size, sha, files[want[sha][0]]['mode'])))
            for sha in got:
                first = want[sha][0]
                have[sha] = first
                e = files[first]
                if 'link' in e and e['link'] not in anchor:
                    st = root.lstat(first)
                    anchor[e['link']] = (first, (st.st_dev, st.st_ino))
                stats['files_written'] += 1
                stats['bytes_from_packs'] += expected[sha]
            stats['packs_read'] += 1
            log(f'  {name}: {len(got)} objects')
        written = {want[sha][0] for sha in want}
        # 3. every other path: hard link to its group's anchor, else a checked copy of a verified file
        warned = False
        for p in todo:
            if p in written:
                continue
            e = files[p]
            a = anchor.get(e.get('link')) if 'link' in e else None
            if a is not None and a[0] != p:
                try:
                    root.hardlink(a[0], p)
                    stats['hard_links'] += 1
                    continue
                except OSError as exc:
                    if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.EOPNOTSUPP,
                                         errno.ENOTSUP, errno.EACCES):
                        raise
                    if not warned:
                        log(f'note: hard links not possible here ({exc.strerror}); using reflinks or copies '
                            f'instead (the tree is equivalent for the harness, but uses more space)')
                        warned = True
                    stats['link_fallbacks'] += 1
            how = root.copy_from(have[e['sha256']], p, e['sha256'], e['size'], e['mode'])
            stats['reflinks' if how == 'reflink' else 'copies'] += 1
            if 'link' in e and e['link'] not in anchor:
                st = root.lstat(p)
                anchor[e['link']] = (p, (st.st_dev, st.st_ino))
        # 4. symbolic links, then directory modes (deepest first)
        for p in sorted(p for p, e in entries.items() if e['type'] == 'symlink'):
            st = root.lstat(p)
            if st is not None and stat.S_ISLNK(st.st_mode):
                pfd, name = root.split(p, create=False)
                if os.readlink(name, dir_fd=pfd) == entries[p]['target']:
                    continue
            elif st is not None and stat.S_ISDIR(st.st_mode):
                raise Error(f'{p}: a directory is in the way of a symbolic link')
            root.symlink(p, entries[p]['target'])
        for p in sorted((p for p, e in entries.items() if e['type'] == 'dir'), key=lambda s: -s.count('/')):
            root.chmod_dir(p, entries[p]['mode'])
        # 5. keep the index and manifests used, for a later "verify --root"
        state = dst / STATE_DIR
        (state / 'manifests').mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / INDEX, state / INDEX)
        for unit in units:
            m = idx['units'][unit]['manifest']['path']
            shutil.copyfile(src / m, state / m)
        bad, notes = Checker(root).problems(entries)
        if bad:
            raise Error(f'{len(bad)} problem(s) after materialize, e.g. {bad[0]}')
        stats['notes'] = notes
    finally:
        root.close()
    return stats


class _HashingReader:
    def __init__(self, fh):
        self.fh, self.h, self.n = fh, hashlib.sha256(), 0

    def read(self, n=-1):
        b = self.fh.read(n)
        self.h.update(b)
        self.n += len(b)
        return b


def read_pack(path: Path, meta: dict, expected: dict[str, int], sink) -> set[str]:
    """Stream one pack: members are named by the sha256 of their content; the wanted ones go to ``sink``.
    Refused: any member that is not a regular file named by a sha256, a wanted member of the wrong size,
    a wanted object missing, and a pack whose size or sha256 differs from the index."""
    got: set[str] = set()
    with open(path, 'rb') as raw:
        hr = _HashingReader(raw)
        mode = 'r|gz' if path.name.endswith('.gz') else 'r|'
        try:
            with tarfile.open(fileobj=hr, mode=mode) as tf:
                for m in tf:
                    if not m.isreg() or not SHA_RE.fullmatch(m.name):
                        raise Error(f'{path.name}: unexpected member {m.name!r}')
                    if m.name in expected and m.name not in got:
                        if m.size != expected[m.name]:
                            raise Error(f'{path.name}: member {m.name} has the wrong size')
                        sink(m.name, tf.extractfile(m), m.size)
                        got.add(m.name)
            while hr.read(CHUNK):
                pass
        except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:
            raise Error(f'{path.name}: corrupted pack ({exc})') from None
    if hr.n != meta['size'] or hr.h.hexdigest() != meta['sha256']:
        raise Error(f'{path.name}: size or sha256 differs from index.json (corrupted download?)')
    missing = set(expected) - got
    if missing:
        raise Error(f'{path.name}: {len(missing)} object(s) missing')
    return got


# --------------------------------------------------------------------------- fetch / list / verify
def download_files(idx: dict, tasks: list[str] | None) -> list[str]:
    units = select_units(idx, tasks)
    files = [INDEX] + [idx['units'][u]['manifest']['path'] for u in units]
    for u in units:
        files += idx['units'][u]['packs']
    return sorted(set(files))


def hf_commands(repo: str, local: Path, files: list[str], revision: str | None) -> list[str]:
    rev = f' --revision {revision}' if revision else ''
    inc = ' '.join(f'--include "{f}"' for f in files)
    return [f'hf download {repo} --repo-type dataset{rev} --local-dir {local} {inc}',
            f'# or, with an older huggingface_hub: huggingface-cli download {repo} --repo-type dataset{rev} '
            f'--local-dir {local} {inc}']


def cmd_fetch(a) -> int:
    dst = Path(a.to)
    try:
        import huggingface_hub as hh        # optional
    except ImportError:
        hh = None
    if not (dst / INDEX).is_file():
        if hh is None or a.print_only:
            for c in hf_commands(a.repo, dst, [INDEX], a.revision):
                print(c)
            print('then run this command again')
            return 3
        hh.hf_hub_download(a.repo, INDEX, repo_type='dataset', revision=a.revision, local_dir=dst)
    idx = load_index(dst)
    files = download_files(idx, a.tasks)
    total = sum(idx['packs'][f]['size'] for f in files if f in idx['packs'])
    print(f'{len(files)} files, {total / 2**30:.2f} GiB of packs')
    if hh is None or a.print_only:
        for c in hf_commands(a.repo, dst, files, a.revision):
            print(c)
        return 0 if a.print_only else 3
    hh.snapshot_download(a.repo, repo_type='dataset', revision=a.revision, local_dir=dst, allow_patterns=files)
    print(f'downloaded into {dst}; next: materialize --from {dst} --to <materials root>')
    return 0


def cmd_list(a) -> int:
    idx = load_index(Path(a.src))
    common = sum(idx['packs'][p]['size'] for u in (COMMON,) if u in idx['units'] for p in idx['units'][u]['packs'])
    print(f'{"task":8} {"family":6} {"status":24} {"files":>8} {"size GiB":>9} {"download GiB":>13}')
    for t in sorted(idx['tasks'], key=task_key):
        m = idx['tasks'][t]
        if m['status'] != DISTRIBUTED:
            print(f'{t:8} {m.get("family", ""):6} {m["status"]:24} {"":>8} {"":>9} {"":>13}  {m.get("note", "")}')
            continue
        u = idx['units'][t]
        dl = sum(idx['packs'][p]['size'] for p in set(u['packs']) | set(idx['units'].get(COMMON, {}).get('packs', [])))
        print(f'{t:8} {m["family"]:6} {m["status"]:24} {u["files"]:>8} {u["unique_bytes"] / 2**30:>9.2f} '
              f'{dl / 2**30:>13.2f}')
    tot = sum(p['size'] for p in idx['packs'].values())
    print(f'all packs: {len(idx["packs"])} files, {tot / 2**30:.2f} GiB (common part {common / 2**30:.2f} GiB)')
    return 0


def cmd_materialize(a) -> int:
    dst = Path(a.to)
    if dst.exists() and not dst.is_dir():
        raise Error(f'{dst} is not a directory')
    st = materialize(Path(a.src), dst, a.tasks, orphans=a.orphans)
    print(json.dumps({k: v for k, v in st.items()}, indent=1))
    return 0


def cmd_verify(a) -> int:
    root_path = Path(a.root)
    src = Path(a.src) if a.src else root_path / STATE_DIR
    idx = load_index(src)
    units = select_units(idx, a.tasks, orphans=a.orphans)
    units = [u for u in units if (src / idx['units'][u]['manifest']['path']).is_file()]
    entries = merged_entries(src, idx, units)
    root = Root(root_path, create=False)
    try:
        bad, notes = Checker(root).problems(entries)
    finally:
        root.close()
    for n in notes:
        print('note:', n)
    for b in bad[:50]:
        print('FAIL', b)
    print(f'{len(entries)} entries of {", ".join(units)}: {"OK" if not bad else f"{len(bad)} problem(s)"}')
    return 0 if not bad else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list')
    p.add_argument('--from', dest='src', default='.')
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser('fetch')
    p.add_argument('--to', required=True)
    p.add_argument('--tasks', nargs='+')
    p.add_argument('--repo', default=REPO_ID)
    p.add_argument('--revision')
    p.add_argument('--print-only', action='store_true', help='print the hf download commands only')
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser('materialize')
    p.add_argument('--from', dest='src', required=True)
    p.add_argument('--to', required=True)
    p.add_argument('--tasks', nargs='+')
    p.add_argument('--orphans', action=argparse.BooleanOptionalAction, default=None,
                   help='also the store objects no task uses (default: only without --tasks)')
    p.set_defaults(fn=cmd_materialize)
    p = sub.add_parser('verify')
    p.add_argument('--root', required=True)
    p.add_argument('--from', dest='src')
    p.add_argument('--tasks', nargs='+')
    p.add_argument('--orphans', action=argparse.BooleanOptionalAction, default=None)
    p.set_defaults(fn=cmd_verify)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except Error as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
