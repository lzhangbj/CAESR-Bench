"""Published C4 releases: locate, check, and describe one release per task.

Stdlib only. Nothing here imports C4 task code; all C4 logic runs in a subprocess from the
release itself (:mod:`c4_host`, ``c4_entry.py``).

A release ``RELEASES/<task>/`` (mode 0555) holds ``release.json``, ``verified.json`` (file
hashes and ``static_config``), ``controller/caesrbench`` (the old controller source),
``artifacts/.../public``, ``runtime/python`` (CPython 3.12.14 tree), ``cuda/`` and
``private/`` (host only). Next to it, ``<task>.descriptor.json`` = ``{path, sha256}`` of
``release.json``.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

DEFAULT_RELEASES = str(site_config.C4_DEFAULT_RELEASES)


class ReleaseError(RuntimeError):
    pass


def releases_root() -> Path:
    return Path(os.environ.get('CAESRBENCH_C4_RELEASES') or DEFAULT_RELEASES)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


@functools.lru_cache(maxsize=16)
def _verified(root: str, expected_sha256: str) -> dict:
    """Parsed ``verified.json`` (about 2 MiB), cached per release and content hash."""
    path = Path(root) / 'verified.json'
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ReleaseError(f'{path}: sha256 differs from release.json verified_sha256')
    return json.loads(data)


@dataclass(frozen=True)
class Release:
    task_id: str
    root: Path
    public: Path
    python_tree: Path
    python: Path
    cuda: Path
    private_cases: Path
    static_config: dict
    release_sha256: str
    verified_sha256: str

    def verified(self) -> dict:
        return _verified(str(self.root), self.verified_sha256)

    def manifest(self, prefix: str) -> dict:
        """``{path relative to prefix: sha256}`` of the ``verified.json`` files under ``prefix``
        (a path relative to the release root, e.g. ``runtime/python``)."""
        prefix = prefix.strip('/') + '/'
        out = {k[len(prefix):]: v for k, v in self.verified()['files'].items() if k.startswith(prefix)}
        if not out:
            raise ReleaseError(f'{self.task_id}: no verified files under {prefix}')
        return out

    def rel(self, path: Path) -> str:
        return Path(path).relative_to(self.root).as_posix()


def _under(path, root: Path) -> bool:
    p = Path(path)
    return p.is_absolute() and '..' not in p.parts and p.is_relative_to(root)


def release(task_id: str, releases: Path | None = None) -> Release:
    """The checked release of ``task_id`` (descriptor hash, task id, roots).

    ``release.json`` ``root``, the descriptor ``path`` and the ``static_config`` roots name the
    directory where the release was published (``<recorded>/<task>``). The release is read below
    this site's releases directory (``<base>/<task>``): on the source store that is the recorded
    directory itself (identity); a published copy of the materials whose recorded paths were
    rewritten follows ``CAESRBENCH_C4_RELEASES``. The release's own code (``c4_entry.py``) still
    requires to run from its recorded directory."""
    base = Path(releases) if releases is not None else releases_root()
    root = base / task_id
    desc_path = base / f'{task_id}.descriptor.json'
    if not desc_path.is_file() or not (root / 'release.json').is_file():
        raise ReleaseError(f'{task_id}: release or descriptor missing under {base}')
    desc = json.loads(desc_path.read_text())
    rel_json = root / 'release.json'
    release_sha = _sha256(rel_json)
    if desc.get('sha256') != release_sha:
        raise ReleaseError(f'{task_id}: release.json sha256 differs from the descriptor')
    meta = json.loads(rel_json.read_text())
    recorded = Path(str(meta.get('root') or ''))
    if meta.get('task_id') != task_id or not recorded.is_absolute() or recorded.name != task_id:
        raise ReleaseError(f'{task_id}: release.json names task {meta.get("task_id")!r} root {meta.get("root")!r}')
    if Path(desc.get('path', '')) != recorded / 'release.json':
        raise ReleaseError(f'{task_id}: descriptor path {desc.get("path")!r} is not {recorded / "release.json"}')
    verified = _verified(str(root), meta['verified_sha256'])
    static = verified['static_config']
    c = static.get('c4_publication') or {}
    if static.get('task_id') != task_id or c.get('task_id') != task_id:
        raise ReleaseError(f'{task_id}: static_config task_id differs')
    if c.get('repository_root') != str(recorded):
        raise ReleaseError(f'{task_id}: repository_root {c.get("repository_root")!r} is not {recorded}')
    roots = [c['repository_root'], c['runtime']['root'], c['cuda_cache']['root'], c['private_cases']['root']]
    bad = [r for r in roots if not _under(r, recorded)]
    if bad:
        raise ReleaseError(f'{task_id}: static_config roots outside the release: {bad}')

    def site(p) -> Path:                       # a recorded path, read below this site's release directory
        return root / Path(p).relative_to(recorded)
    public = root / c['public']['path']
    private = site(c['private_cases']['root']) / c['private_cases']['file']
    if not _under(public, root) or not _under(private, root):
        raise ReleaseError(f'{task_id}: public or private path outside the release')
    python_tree = site(c['runtime']['root']) / 'python'
    return Release(task_id=task_id, root=root, public=public, python_tree=python_tree,
                   python=python_tree / 'bin/python3.12', cuda=site(c['cuda_cache']['root']),
                   private_cases=private, static_config=static, release_sha256=release_sha,
                   verified_sha256=meta['verified_sha256'])
