"""C3 simulator source overlays (convention ``OVERLAY_SPEC.md``).

The frozen prepared packages and the task sources under ``src/caesrbench/tasks`` stay unchanged.
When the simulator Pod must run a source file that differs from the frozen package, the changed
**whole file** is kept here, in ``sim_overlays/<set>/files/<relative path>``, with
``sim_overlays/<set>/overlay.json``::

    {"files": {"<rel>": {"replaces_sha256": "<frozen original>", "sha256": "<files/<rel>>"}},
     "reason": "...", "schema": "c3-sim-overlay-v1", "set": "<set>", "version": "r1"}

written as ``json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + '\\n'``. ``<rel>`` is
relative to the simulator service's source root (``runtime/services/<service>/src`` of the frozen
package; ``/workspace/session/c3-private/src`` in the Pod).

:func:`resolve` checks a set list against one frozen service source directory **on the host,
before anything is uploaded** (every file exists there with ``replaces_sha256``; the overlay file
has ``sha256``; no relative path in two sets) and returns the :class:`Overlay` that
``SimPod.upload_runtime`` writes into the Pod after the six runtime uploads (then reads the
sha256 back in the Pod). Any problem raises :class:`OverlayError` (the run does not start).

The sets are read from the directory of the running code (``Path(__file__).parent``), so a run
from a commit snapshot (``--eval-only``, ``--rerun``) uses the overlay files of that commit.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SCHEMA = 'c3-sim-overlay-v1'
ROOT = Path(__file__).resolve().parent / 'sim_overlays'
VERSION_RE = re.compile(r'r[1-9][0-9]*')
SHA_RE = re.compile(r'[0-9a-f]{64}')
KEYS = {'files', 'reason', 'schema', 'set', 'version'}

# Task -> overlay sets. D9.5 uses the shared D9 set and its own (scoring rules r1).
TASK_SETS: dict[str, tuple[str, ...]] = {
    'D7.1': ('D7.1',),
    'D9.1': ('D9',), 'D9.2': ('D9',), 'D9.3': ('D9',), 'D9.4': ('D9',),
    'D9.5': ('D9', 'D9.5'),
}


class OverlayError(ValueError):
    """An overlay set or its frozen base does not match: the run must not start."""


def sets_for(task_id: str) -> tuple[str, ...]:
    """The overlay sets of a task (``()`` for every task without one)."""
    return TASK_SETS.get(task_id, ())


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + '\n'


def _rel_ok(rel) -> bool:
    if not isinstance(rel, str) or not rel or '\\' in rel or '\0' in rel:
        return False
    p = PurePosixPath(rel)
    return not p.is_absolute() and all(part not in ('', '.', '..') for part in rel.split('/'))


def load_set(name: str, root: Path | None = None) -> dict:
    """``overlay.json`` of one set, checked: format, set name, version, files present with their
    sha256. Returns ``{'set', 'version', 'reason', 'files': {rel: {'replaces_sha256', 'sha256',
    'data'}}}``."""
    root = Path(root or ROOT)
    d = root / name
    if not d.is_dir():
        raise OverlayError(f'overlay set {name}: directory {d} missing')
    path = d / 'overlay.json'
    try:
        text = path.read_text(encoding='utf-8')
        doc = json.loads(text)
    except (OSError, ValueError) as exc:
        raise OverlayError(f'overlay set {name}: {path} unreadable: {exc}') from None
    if not isinstance(doc, dict) or set(doc) != KEYS:
        raise OverlayError(f'overlay set {name}: overlay.json keys must be {sorted(KEYS)}')
    if text != canonical(doc):
        raise OverlayError(f'overlay set {name}: overlay.json is not in the fixed form '
                           '(json.dumps(indent=1, sort_keys=True, ensure_ascii=False) + newline)')
    if doc['schema'] != SCHEMA:
        raise OverlayError(f'overlay set {name}: schema {doc["schema"]!r} is not {SCHEMA!r}')
    if doc['set'] != name:
        raise OverlayError(f'overlay set {name}: "set" is {doc["set"]!r}, not the directory name')
    if not isinstance(doc['version'], str) or not VERSION_RE.fullmatch(doc['version']):
        raise OverlayError(f'overlay set {name}: version {doc["version"]!r} is not r<n>')
    if not isinstance(doc['reason'], str) or not doc['reason'].strip():
        raise OverlayError(f'overlay set {name}: reason missing')
    files = doc['files']
    if not isinstance(files, dict) or not files:
        raise OverlayError(f'overlay set {name}: files must be a non-empty object')
    out = {}
    for rel, entry in files.items():
        if not _rel_ok(rel):
            raise OverlayError(f'overlay set {name}: bad relative path {rel!r}')
        if (not isinstance(entry, dict) or set(entry) != {'replaces_sha256', 'sha256'}
                or not all(isinstance(entry[k], str) and SHA_RE.fullmatch(entry[k]) for k in entry)):
            raise OverlayError(f'overlay set {name}: {rel}: entry must have replaces_sha256 and sha256 (hex)')
        f = d / 'files' / rel
        if f.is_symlink() or not f.is_file():
            raise OverlayError(f'overlay set {name}: {rel}: overlay file {f} missing or not a regular file')
        data = f.read_bytes()
        if _sha(data) != entry['sha256']:
            raise OverlayError(f'overlay set {name}: {rel}: overlay file sha256 {_sha(data)} differs from '
                               f'overlay.json sha256 {entry["sha256"]}')
        out[rel] = {'replaces_sha256': entry['replaces_sha256'], 'sha256': entry['sha256'], 'data': data}
    return {'set': name, 'version': doc['version'], 'reason': doc['reason'], 'files': out}


@dataclass(frozen=True)
class OverlayFile:
    set: str
    rel: str
    data: bytes
    sha256: str
    replaces_sha256: str


@dataclass(frozen=True)
class Overlay:
    sets: tuple            # ((name, version), ...)
    files: tuple           # (OverlayFile, ...)
    source: str            # the frozen service source directory it was checked against

    def __bool__(self) -> bool:
        return bool(self.files)

    def note(self) -> str:
        """``sim overlay: D9@r1, D9.5@r1`` ('' without sets)."""
        return note_of(self.sets)

    def evidence(self) -> dict:
        return {'schema': SCHEMA, 'sets': [{'set': s, 'version': v} for s, v in self.sets],
                'source': self.source,
                'files': [{'set': f.set, 'path': f.rel, 'replaces_sha256': f.replaces_sha256,
                           'sha256': f.sha256, 'bytes': len(f.data)} for f in self.files]}


EMPTY = Overlay((), (), '')


def note_of(sets) -> str:
    """The record-note sentence for ``[(set, version), ...]`` ('' when empty)."""
    sets = list(sets or ())
    return 'sim overlay: ' + ', '.join(f'{s}@{v}' for s, v in sets) if sets else ''


def resolve(sets, source_dir, root: Path | None = None) -> Overlay:
    """Check ``sets`` against the frozen service source directory ``source_dir`` (host side,
    before upload) and return the files to write into the Pod. ``()`` -> :data:`EMPTY`."""
    sets = tuple(sets or ())
    if not sets:
        return EMPTY
    if len(set(sets)) != len(sets):
        raise OverlayError(f'overlay sets {sets}: a set is listed twice')
    src = Path(source_dir)
    if not src.is_dir():
        raise OverlayError(f'overlay: frozen source directory {src} missing')
    seen: dict[str, str] = {}
    files, versions = [], []
    for name in sets:
        doc = load_set(name, root)
        versions.append((name, doc['version']))
        for rel, e in sorted(doc['files'].items()):
            if rel in seen:
                raise OverlayError(f'overlay: {rel} is replaced by both set {seen[rel]} and set {name}')
            seen[rel] = name
            frozen = src / rel
            if frozen.is_symlink() or not frozen.is_file():
                raise OverlayError(f'overlay set {name}: {rel}: not a regular file in the frozen source {src}')
            got = _sha(frozen.read_bytes())
            if got != e['replaces_sha256']:
                raise OverlayError(f'overlay set {name}: {rel}: frozen file sha256 {got} differs from '
                                   f'replaces_sha256 {e["replaces_sha256"]} ({src})')
            files.append(OverlayFile(name, rel, e['data'], e['sha256'], e['replaces_sha256']))
    return Overlay(tuple(versions), tuple(files), str(src))


def for_task(task_id: str, source_dir, root: Path | None = None) -> Overlay:
    """:func:`resolve` with the task's sets (:data:`TASK_SETS`)."""
    return resolve(sets_for(task_id), source_dir, root)


def set_versions(sets, root: Path | None = None) -> list:
    """``[(set, version), ...]`` of ``sets`` (format and file hashes checked; no frozen base)."""
    return [(s, load_set(s, root)['version']) for s in tuple(sets or ())]

