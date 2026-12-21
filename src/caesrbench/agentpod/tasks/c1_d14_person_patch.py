"""Code patches of the frozen D1.4 judge runtime: ``d14-person-geometry-v1`` (list
``c1_d14_person_patch.json``: only the people are scored) and
``d14-person-geometry-v2`` (list ``c1_d14_person_patch_v2.json``: v1's edits plus the half-turn
registration tie; see the list's note). :data:`PATCHES` maps each name to
its list; :func:`load_patch` loads one by name (default v1, as before).

A patch list names, for each patched scorer file, its path under the
judge's ``/stage/runtime`` (``file``), its package path in the frozen release (``package_path``),
``frozen_sha256``, ``patched_sha256`` and exact ``{old, new}`` text edits (each ``old`` occurs exactly
once in the frozen file). :func:`apply_patch` rewrites a laid-out judge runtime tree whose files may
be HARD LINKS to the frozen package (``d1.guest_trees``): every patched file is written to a fresh
temporary file in the same directory and ``os.replace``d over the entry, so the frozen package
file behind the old link is never written. Nothing here reads anything but the given paths.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path, PurePosixPath

PATCH_PATH = Path(__file__).resolve().parent / 'c1_d14_person_patch.json'
NAME = 'd14-person-geometry-v1'
NAME_V2 = 'd14-person-geometry-v2'
PATCH_PATH_V2 = Path(__file__).resolve().parent / 'c1_d14_person_patch_v2.json'
PATCHES = {NAME: PATCH_PATH, NAME_V2: PATCH_PATH_V2}          # name -> patch list
TASK = 'D1.4'
STAGE = 'judge_score'
RUNTIME_ROOT = '/stage/runtime'


class PatchError(ValueError):
    """The patch list is malformed, or a tree does not match it."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(value, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise PatchError(f'{what}: not a path')
    p = PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or p.as_posix() != value or '\\' in value:
        raise PatchError(f'{what}: not a plain relative path: {value!r}')
    return value


def load_patch(path=None, name: str | None = None) -> dict:
    """The patch list, shape-checked: ``{name, note, runtime_root, files: [{file, package_path,
    frozen_sha256, patched_sha256, edits: [{old, new, ...}]}]}``. ``name`` (a key of :data:`PATCHES`,
    default :data:`NAME`) selects the list and is the name the list must carry; ``path`` overrides
    the file read (the list there must still carry ``name``)."""
    name = NAME if name is None else name
    if name not in PATCHES:
        raise PatchError(f'unknown judge patch {name!r} (known: {", ".join(sorted(PATCHES))})')
    raw = Path(path or PATCHES[name]).read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('name') != name or not isinstance(data.get('note'), str):
        raise PatchError(f'not the {name} patch list')
    if data.get('runtime_root') != RUNTIME_ROOT:
        raise PatchError(f'runtime_root must be {RUNTIME_ROOT}')
    files = data.get('files')
    if not isinstance(files, list) or not files:
        raise PatchError('files: non-empty list required')
    seen = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise PatchError('files: entries must be objects')
        rel = _rel(entry.get('file'), 'file')
        _rel(entry.get('package_path'), f'{rel}: package_path')
        if rel in seen:
            raise PatchError(f'{rel}: listed twice')
        seen.add(rel)
        for key in ('frozen_sha256', 'patched_sha256'):
            if not isinstance(entry.get(key), str) or not re.fullmatch('[0-9a-f]{64}', entry[key]):
                raise PatchError(f'{rel}: {key} must be a sha256 hex digest')
        if entry['frozen_sha256'] == entry['patched_sha256']:
            raise PatchError(f'{rel}: patch does not change the file')
        edits = entry.get('edits')
        if not isinstance(edits, list) or not edits:
            raise PatchError(f'{rel}: edits: non-empty list required')
        for e in edits:
            if not isinstance(e, dict) or not isinstance(e.get('old'), str) or not isinstance(e.get('new'), str) \
                    or not e['old'] or e['old'] == e['new']:
                raise PatchError(f'{rel}: every edit needs a non-empty old and a different new text')
    data['sha256'] = _sha(raw)
    return data


def patched_bytes(entry: dict, frozen: bytes) -> bytes:
    """``frozen`` with the entry's edits applied; checks both hashes and that each ``old`` occurs
    exactly once (in the text as it stands when the edit is applied)."""
    if _sha(frozen) != entry['frozen_sha256']:
        raise PatchError(f'{entry["file"]}: file does not have the patch\'s frozen_sha256')
    text = frozen.decode('utf-8')
    for i, e in enumerate(entry['edits']):
        n = text.count(e['old'])
        if n != 1:
            raise PatchError(f'{entry["file"]}: edit {i} old text occurs {n} times (exactly once required)')
        text = text.replace(e['old'], e['new'])
    data = text.encode('utf-8')
    if _sha(data) != entry['patched_sha256']:
        raise PatchError(f'{entry["file"]}: patched bytes do not have the patch\'s patched_sha256')
    return data


def _replace(path: Path, data: bytes) -> None:
    """Write ``data`` to a new file next to ``path`` and rename it over ``path`` (the old directory
    entry, possibly a hard link to a frozen file, is replaced, never written through)."""
    mode = path.stat().st_mode & 0o777
    fd, tmp = tempfile.mkstemp(prefix='.wb-patch-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def apply_patch(runtime_dir, manifest: dict, patch: dict | None = None) -> dict:
    """Patch the laid-out runtime tree ``runtime_dir`` (``/stage/runtime`` of the judge) and its
    ``{relative path: sha256}`` ``manifest`` in place. All files are checked and all patched bytes
    built before anything is replaced; a mismatch raises :class:`PatchError` with nothing changed.
    Returns ``{name, sha256, files: [{file, frozen_sha256, patched_sha256}]}``."""
    patch = patch or load_patch()
    root = Path(runtime_dir)
    planned = []
    for entry in patch['files']:
        rel = entry['file']
        path = root / rel
        if path.is_symlink() or not path.is_file():
            raise PatchError(f'{rel}: not a regular file in {root}')
        if manifest.get(rel) != entry['frozen_sha256']:
            raise PatchError(f'{rel}: manifest does not list the patch\'s frozen_sha256')
        planned.append((entry, path, patched_bytes(entry, path.read_bytes())))
    for entry, path, data in planned:
        _replace(path, data)
        if _sha(path.read_bytes()) != entry['patched_sha256']:
            raise PatchError(f'{entry["file"]}: replaced file does not have the patched_sha256')
        manifest[entry['file']] = entry['patched_sha256']
    return dict(name=patch['name'], sha256=patch.get('sha256'),
                files=[dict(file=e['file'], frozen_sha256=e['frozen_sha256'], patched_sha256=e['patched_sha256'])
                       for e, _, _ in planned])


def verify_frozen(published, patch: dict | None = None) -> list:
    """Read-only: check every listed file of the frozen release ``published`` (its
    ``package/<package_path>``) has ``frozen_sha256`` and patches to ``patched_sha256``.
    Returns the checked package paths; raises :class:`PatchError` otherwise."""
    patch = patch or load_patch()
    checked = []
    for entry in patch['files']:
        src = Path(published) / 'package' / entry['package_path']
        if src.is_symlink() or not src.is_file():
            raise PatchError(f'{entry["package_path"]}: missing in {published}')
        patched_bytes(entry, src.read_bytes())
        checked.append(entry['package_path'])
    return checked
