"""Build a D10 v2 release tree from a frozen release and an overlay (D10 v2 design, part A).

    python3 -B -m caesrbench.agentpod.tasks.c4_d10_v2_build --task D10.N --overlay OVERLAY --out OUT [--frozen REL]

Stdlib only; no release code is imported or run (the result is checked afterwards by
:func:`c4_release.release` and, by the caller, through ``c4_host.run_entry``).

Steps
1. Refuse when ``OUT/D10.N``, its descriptor or its build record exists (a tree is built once), when
   ``OUT`` lies inside ``REL`` (or the reverse), or when ``OUT`` is not a canonical path (the release
   code compares absolute path strings). Nothing is ever written under ``REL``.
2. Copy ``REL/D10.N`` to ``OUT/D10.N`` with ordinary byte copies (new inodes, ``nlink == 1``, no
   links to frozen files) and the frozen permission bits. Every copied file is hashed while copying
   and compared with the frozen ``verified.json`` (so a damaged frozen tree is refused). A symbolic
   link, special file or hard-linked file in the frozen tree is refused: the D10 releases contain
   none (``verified.json`` ``rootfs_symlinks`` is ``{}`` in all five), so there is nothing to
   preserve.
3. Apply the overlay: ``files/<path>`` (regular files only) are added or replace a file;
   ``remove.txt`` (one release-relative path per line; blank lines ignored) deletes files, and
   directories left empty by a removal are deleted too. ``overlay.json`` = ``{"task", "note"}``.
   Refused overlay targets: ``release.json``, ``verified.json`` (generated), anything under
   ``runtime/`` or ``cuda/`` (inventory-pinned by receipts; not supported) and every ``.py`` file
   and ``__pycache__`` under ``controller/`` (the controller code stays byte-identical).
   Exception, only with ``--code-patch PATH`` (a reviewed trusted-code patch, e.g.
   ``tasks/c4_d10_count_patch.json``: ``{name, files: [{file, copies, frozen_sha256,
   patched_sha256, edits}]}``): an overlay file at exactly a listed copy path (``<public python
   root>`` resolved per task to the public directory holding ``caesrbench/``) is accepted if and
   only if the frozen file there has ``frozen_sha256`` and the overlay file has ``patched_sha256``;
   every listed copy must then be in the overlay (the copies stay byte-identical). The patch's
   controller files enter the ``d54-controller`` result like any controller file; the build record
   names the patch (name, sha256 of the JSON, the files replaced). Without the option nothing
   changes.
4. Re-pin until a fixed point. Pin kinds handled, each one explicitly:

   ``public-manifest``   the public hash manifest named by ``static_config.c4_publication.public
                         .manifest`` (``files``; ``sha256`` for D10.1) is set to exactly the public
                         files of the new tree with their sha256 (added, replaced and removed files);
                         key order and JSON format are kept (format detected by an exact round trip).
   ``file-sha256``       for every file whose bytes changed, its old sha256 is replaced by the new one
                         in every text file of the tree (64-hex token with non-hex boundaries): e.g.
                         the index ``archive_binding.manifest_sha256``, the private case
                         ``public_manifest_sha256``, ``controller/.../harbor/data/task_profiles_c4.json``
                         (index sha256). An old sha256 that some file of the new tree still has
                         (identical content elsewhere) is ambiguous and is not replaced; if it occurs
                         in a text file the build stops. A removed file's sha256 that is still
                         referenced (and no remaining file has it) stops the build ("stale").
   ``contract-sha256``   the field-contract identity ``sha256(canonical JSON)`` of the task's
                         ``field_contract.json`` copies (``FieldContract.sha256``); old -> new replaced
                         like a file sha256 (index row, ``instruction_config.json``, public manifest
                         ``field_contract_sha256``, private case truth, ``task_profiles_c4.json``,
                         ``static_config.expected``). All copies of the task's contract in the tree
                         must agree afterwards (the release code compares them).
   ``model-sha256``      ``model_fingerprint(public)`` (sha256 of canonical JSON of the public
                         ``model.py``/``model_v3.py``/``parameters.py``/``inertia.py``/``physics.py``
                         hashes), replaced like a file sha256 (private case truth, task-spec result).
   ``private-snapshot``  ``snapshot_sha256`` of every case truth in the private case file, recomputed
                         over the truth body (``bindings.validate_snapshot``) after the other pins.
   ``release-root``      the absolute frozen root path, rewritten to the new root in text files
                         (in the D10 releases it occurs only in ``release.json``/``verified.json``).
   ``verified.json``     ``files`` (every file except ``release.json``/``verified.json``), ``trees``
                         (per-directory ``allocation_bytes``/``entries`` as the publisher counts them),
                         ``static_config`` (root paths; index, manifest, private-case and expected
                         hashes, each checked against the recomputed value), ``recipe`` (file lists of
                         the ``doc``/``artifacts``/``src``/``private`` sources follow the added/removed
                         files; the source roots still name the frozen publication's sources) and
                         ``results``: the publisher's static-verifier cache, keyed by
                         ``sha256(canonical JSON [name, key])`` with absolute paths and hashes in the
                         key. All six entries are recomputed: ``c4.task-spec-v1`` (paths, contract,
                         manifest, model, index, runtime-receipt hashes), ``c4.private-cases-v1`` (case
                         count), ``c4.source-mirror-v1`` (``src`` member count),
                         ``c4.runtime-inventory-v1`` / ``c4.cuda-inventory-v1`` (unchanged values, new
                         keys), ``d54-controller`` (controller root and file hashes). Each recomputation
                         is first checked to reproduce the frozen entry exactly on the frozen tree.
   ``release.json``      ``root``, ``verified_sha256``, ``storage_identity`` (device and inode of the new
                         root, as the publisher records them); other fields unchanged. Both metadata
                         files are written in the release's canonical JSON, mode 0444.
   ``descriptor``        ``OUT/D10.N.descriptor.json`` = ``{path, sha256}`` of the new ``release.json``.

   Editing a ``.py`` file, or any file under ``runtime/``/``cuda/``, during re-pinning stops the build.
5. Directories get mode 0555 (as published); ``c4_release.release`` is run on the result; the build
   record ``OUT/D10.N.build.json`` lists the frozen and new ``release.json`` sha256, the overlay content
   hash, every added/replaced/removed file with old/new sha256 and every re-pinned location with its
   pin kinds and digest replacements. It holds hashes and paths only, never case values.

A D10 private case file holds exactly one case (``validate_cases``: ``expected = 1`` for D10), bound to
the task id, the public manifest sha256 (``public_manifest_sha256``), the contract sha256, the task
version and the model fingerprint (inside ``truth``, sealed by ``snapshot_sha256``).
:func:`case_binding` returns these values for a built tree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import time
from pathlib import Path, PurePosixPath

from caesrbench.agentpod.tasks import c4_release

SCHEMA = 'c4-d10-v2-build-v1'
TASKS = tuple(f'D10.{n}' for n in range(1, 6))
GENERATED = ('release.json', 'verified.json')
TEXT_MAX = 64 << 20
NO_TEXT_SCAN = ('runtime/python/', 'cuda/cache/')
FROZEN_ONLY = ('runtime/', 'cuda/')          # neither overlaid nor re-pinned
MODULES = {'D10.1': 'd10_1_workbench', 'D10.2': 'd10_2_sweeper_v5', 'D10.3': 'd10_3_airflow_v3',
           'D10.4': 'd10_4_offroad', 'D10.5': 'd10_5_softgripper_v5'}     # c4_field_delivery.TASK_MODULE
MODEL_NAMES = ('model.py', 'model_v3.py', 'parameters.py', 'inertia.py', 'physics.py')
HEX64 = re.compile(rb'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])')
MAX_PASSES = 32


class BuildError(RuntimeError):
    pass


# --------------------------------------------------------------------------- helpers
def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def canonical_publication(value) -> bytes:
    """``harbor.schema.canonical_bytes`` (release.json, verified.json, result-cache tokens)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def canonical_field(value) -> bytes:
    """``tasks.c4_common.field_contract.canonical_bytes`` (contract, model and snapshot hashes)."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def token(name: str, key) -> str:
    return sha_bytes(canonical_publication([name, key]))


def contract_sha(data: bytes) -> str:
    return sha_bytes(canonical_field(json.loads(data.decode('utf-8'))))


def json_format(raw: bytes) -> dict:
    """``json.dumps`` options that reproduce ``raw`` exactly (else BuildError)."""
    value = json.loads(raw)
    for indent in (2, None, 1, 4):
        for sort_keys in (False, True):
            for ensure_ascii in (True, False):
                for separators in (None, (',', ':')):
                    for end in ('\n', ''):
                        opts = dict(indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii,
                                    separators=separators)
                        if (json.dumps(value, **opts) + end).encode() == raw:
                            return dict(opts, end=end)
    raise BuildError('cannot reproduce the JSON format of a file to be rewritten')


def dump_like(value, fmt: dict) -> bytes:
    opts = {k: v for k, v in fmt.items() if k != 'end'}
    return (json.dumps(value, **opts) + fmt['end']).encode()


def rel_path(value: str, label: str) -> str:
    p = PurePosixPath(value)
    if (not value or '\\' in value or '\0' in value or p.is_absolute()
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise BuildError(f'{label}: bad relative path {value!r}')
    return value


def canonical_dir(path) -> Path:
    p = Path(os.path.abspath(path))
    if p.resolve() != p:
        raise BuildError(f'{p}: not a canonical path (symbolic link in it)')
    return p


def map_strings(value, fn):
    if isinstance(value, dict):
        return {k: map_strings(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [map_strings(v, fn) for v in value]
    return fn(value) if isinstance(value, str) else value


def model_fingerprint(files: dict, public_prefix: str) -> str:
    """``c4_field_delivery.model_fingerprint`` from a ``{release path: sha256}`` map."""
    pre = public_prefix + '/'
    found = {k[len(pre):]: v for k, v in files.items()
             if k.startswith(pre) and k.endswith('.py') and PurePosixPath(k).name in MODEL_NAMES}
    if not found:
        raise BuildError('public physical model inventory missing')
    return sha_bytes(canonical_field(found))


def tree_counts(root: Path) -> dict:
    """``published_release._finish`` ``trees`` (without the generated metadata files)."""
    trees = {}
    skip = {root / n for n in GENERATED}
    for path in sorted(root.rglob('*')):
        if path in skip:
            continue
        info = path.lstat()
        relative = path.relative_to(root)
        if stat.S_ISDIR(info.st_mode):
            trees.setdefault(relative.as_posix(), dict(allocation_bytes=0, entries=0))
        allocation = max(4096, ((info.st_size + 4095) // 4096) * 4096) if stat.S_ISREG(info.st_mode) else 0
        for parent in relative.parents:
            row = trees.setdefault(parent.as_posix(), dict(allocation_bytes=0, entries=0))
            row['entries'] += 1
            row['allocation_bytes'] += allocation
    trees.pop('.', None)
    return trees


def result_keys(c: dict) -> dict:
    """``{cache name: key}`` of the six static-verifier results of a C4 publication."""
    r, rt, cu, pc = c['repository_root'], c['runtime'], c['cuda_cache'], c['private_cases']
    return {
        'c4.source-mirror-v1': [r, c['task_id'], c['index']['sha256']],
        'c4.runtime-inventory-v1': [rt['root'], rt['receipt_sha256'], rt['inventory_sha256']],
        'c4.cuda-inventory-v1': [cu['root'], cu['receipt_sha256'], cu['inventory_sha256']],
        'c4.task-spec-v1': [r, c['task_id'], c['index']['sha256'], c['public']['manifest_sha256'],
                            rt['root'], rt['receipt_sha256'], rt['inventory_sha256'],
                            cu['root'], cu['receipt_sha256'], cu['inventory_sha256']],
        'c4.private-cases-v1': [str(Path(pc['root']) / pc['file']), pc['sha256'],
                                c['expected']['public_manifest_sha256']],
        'd54-controller': r + '/controller/caesrbench',
    }


# --------------------------------------------------------------------------- tree state
class Tree:
    """The new tree under construction: current sha256 of every file and a text-token index."""

    def __init__(self, root: Path, frozen_root: Path, frozen_files: dict):
        self.root, self.frozen_root, self.frozen_files = root, frozen_root, frozen_files
        self.files: dict = {}                    # rel -> sha256 (generated metadata excluded)
        self.history: dict = {}                  # rel -> every sha256 the path held in this build
        self.text: dict = {}                     # rel -> set of 64-hex tokens (text files only)
        self.root_ref: set = set()               # text files naming the frozen root path
        self.repins: dict = {}                   # rel -> {kinds, replacements, frozen_sha256}
        self.frozen_root_bytes = str(frozen_root).encode()

    def scannable(self, rel: str) -> bool:
        return not rel.startswith(NO_TEXT_SCAN)

    def index(self, rel: str, data: bytes | None):
        self.text.pop(rel, None)
        self.root_ref.discard(rel)
        if data is None or not self.scannable(rel) or len(data) > TEXT_MAX:
            return
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            return
        self.text[rel] = {m.decode() for m in HEX64.findall(data)}
        if self.frozen_root_bytes in data:
            self.root_ref.add(rel)

    def set_file(self, rel: str, data: bytes, mode: int):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            path.unlink()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.chmod(path, mode)
        digest = sha_bytes(data)
        self.files[rel] = digest
        self.history.setdefault(rel, set()).add(digest)
        self.index(rel, data)

    def remove(self, rel: str):
        (self.root / rel).unlink()
        self.files.pop(rel)
        self.index(rel, None)

    def mode(self, rel: str) -> int:
        return stat.S_IMODE((self.root / rel).lstat().st_mode)

    def repin(self, rel: str, kind: str, before: str, after: str, replacements=None):
        if rel.endswith('.py') or rel.startswith(FROZEN_ONLY) or '__pycache__' in rel.split('/'):
            raise BuildError(f'{rel}: re-pinning would edit code or an inventory-pinned file ({kind})')
        row = self.repins.setdefault(rel, dict(kinds=[], replacements=[], frozen_sha256=self.frozen_files.get(rel)))
        if kind not in row['kinds']:
            row['kinds'].append(kind)
        for old, new, count in replacements or ():
            row['replacements'].append(dict(kind=kind, old=old, new=new, count=count))
        row['sha256'] = after


# --------------------------------------------------------------------------- copy and overlay
def copy_release(src: Path, dst: Path, frozen_files: dict, tree: Tree) -> dict:
    """Byte copy of ``src`` into the fresh ``dst``; every file checked against ``frozen_files``."""
    seen, nbytes = set(), 0
    dst.mkdir(mode=0o700)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        here = Path(dirpath)
        for name in sorted(dirnames):
            p = here / name
            if p.is_symlink() or not stat.S_ISDIR(p.lstat().st_mode):
                raise BuildError(f'frozen tree has a linked or special directory entry: {p}')
            (dst / p.relative_to(src)).mkdir(mode=0o700)
        for name in sorted(filenames):
            p = here / name
            info = p.lstat()
            rel = p.relative_to(src).as_posix()
            if not stat.S_ISREG(info.st_mode):
                raise BuildError(f'frozen tree has a symbolic link or special file: {rel}')
            if info.st_nlink != 1:
                raise BuildError(f'frozen tree has a hard-linked file: {rel}')
            target = dst / rel
            h = hashlib.sha256()
            keep = bytearray() if tree.scannable(rel) and info.st_size <= TEXT_MAX else None
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with open(p, 'rb') as fin, os.fdopen(fd, 'wb') as fout:
                while block := fin.read(1 << 22):
                    h.update(block)
                    fout.write(block)
                    if keep is not None:
                        keep += block
            os.chmod(target, stat.S_IMODE(info.st_mode))
            digest = h.hexdigest()
            nbytes += info.st_size
            if rel in GENERATED:
                continue
            if frozen_files.get(rel) != digest:
                raise BuildError(f'frozen file differs from its verified.json hash: {rel}')
            seen.add(rel)
            tree.files[rel] = digest
            tree.history[rel] = {digest}
            tree.index(rel, bytes(keep) if keep is not None else None)
    if seen != set(frozen_files):
        raise BuildError(f'frozen tree and verified.json list different files ({len(seen ^ set(frozen_files))})')
    return dict(files=len(seen) + len(GENERATED), bytes=nbytes)


def load_code_patch(path, task: str, frozen_files: dict, public: str) -> dict:
    """``{name, sha256, path, copies: {release path: (frozen sha256, patched sha256)}}`` of a
    reviewed code patch, its ``<public python root>`` resolved in the frozen tree of ``task``."""
    path = Path(path)
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('name'), str) or not isinstance(data.get('files'), list) \
            or not data['files']:
        raise BuildError(f'{path}: not a code patch ({{name, files}})')
    copies = {}
    for entry in data['files']:
        f = rel_path(entry.get('file', ''), 'code patch file')
        fs, ps = entry.get('frozen_sha256'), entry.get('patched_sha256')
        if not (isinstance(fs, str) and isinstance(ps, str) and re.fullmatch('[0-9a-f]{64}', fs)
                and re.fullmatch('[0-9a-f]{64}', ps)) or not entry.get('copies'):
            raise BuildError(f'{path}: malformed entry for {f}')
        for copy in entry['copies']:
            if copy.startswith('<public python root>/'):
                tail = copy[len('<public python root>/'):]
                hits = [k for k in frozen_files if k.startswith(public + '/') and k.endswith('/' + tail)
                        and k[len(public) + 1:-len(tail)].count('/') <= 1]
                if len(hits) != 1:
                    raise BuildError(f'{task}: <public python root> of {tail} not unique in the frozen tree: {hits}')
                copy = hits[0]
            copy = rel_path(copy, 'code patch copy')
            if copy in copies:
                raise BuildError(f'{path}: {copy} listed twice')
            if frozen_files.get(copy) != fs:
                raise BuildError(f'{task}: frozen {copy} does not have the patch\'s frozen_sha256')
            copies[copy] = (fs, ps)
    return dict(name=data['name'], sha256=sha_bytes(raw), path=str(path.resolve()), copies=copies)


def overlay_refusal(rel: str, patch: dict | None = None) -> str | None:
    if patch is not None and rel in patch['copies']:
        return None                       # checked by hash in read_overlay
    if rel in GENERATED:
        return 'generated by the builder'
    if rel.startswith(FROZEN_ONLY):
        return 'runtime/ and cuda/ are inventory-pinned and not supported'
    parts = rel.split('/')
    if parts[0] == 'controller' and (rel.endswith(('.py', '.pyc')) or '__pycache__' in parts):
        return 'controller code stays byte-identical'
    return None


def read_overlay(overlay: Path, task: str, patch: dict | None = None) -> dict:
    overlay = canonical_dir(overlay)
    if not overlay.is_dir():
        raise BuildError(f'{overlay}: overlay directory missing')
    extra = {p.name for p in overlay.iterdir()} - {'files', 'remove.txt', 'overlay.json'}
    if extra:
        raise BuildError(f'overlay has unknown members: {sorted(extra)}')
    meta_path = overlay / 'overlay.json'
    if meta_path.is_symlink() or not meta_path.is_file():
        raise BuildError('overlay.json missing')
    meta_raw = meta_path.read_bytes()
    meta = json.loads(meta_raw)
    if not isinstance(meta, dict) or set(meta) != {'task', 'note'} or meta['task'] != task \
            or not isinstance(meta['note'], str):
        raise BuildError(f'overlay.json must be {{"task": "{task}", "note": str}}')
    files = {}
    base = overlay / 'files'
    if base.exists():
        if base.is_symlink() or not base.is_dir():
            raise BuildError('overlay files/ must be a directory')
        for p in sorted(base.rglob('*')):
            info = p.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            rel = rel_path(p.relative_to(base).as_posix(), 'overlay file')
            if not stat.S_ISREG(info.st_mode):
                raise BuildError(f'overlay file is not a regular file: {rel}')
            why = overlay_refusal(rel, patch)
            if why:
                raise BuildError(f'overlay may not write {rel}: {why}')
            if patch is not None and rel in patch['copies'] and sha_file(p) != patch['copies'][rel][1]:
                raise BuildError(f'overlay file {rel} does not have the code patch\'s patched_sha256')
            files[rel] = p
    removes, remove_raw = [], b''
    rp = overlay / 'remove.txt'
    if rp.exists():
        if rp.is_symlink() or not rp.is_file():
            raise BuildError('remove.txt must be a regular file')
        remove_raw = rp.read_bytes()
        for line in remove_raw.decode('utf-8').splitlines():
            line = line.strip()
            if not line:
                continue
            rel = rel_path(line, 'remove.txt')
            why = overlay_refusal(rel)
            if why or (patch is not None and rel in patch['copies']):
                raise BuildError(f'overlay may not remove {rel}: {why or "a code patch copy is replaced, not removed"}')
            if rel in files:
                raise BuildError(f'{rel} is both added and removed')
            if rel in removes:
                raise BuildError(f'{rel} listed twice in remove.txt')
            removes.append(rel)
    if patch is not None:
        missing = sorted(set(patch['copies']) - set(files))
        if missing:
            raise BuildError(f'the code patch {patch["name"]} lists copies the overlay lacks: {missing}')
    file_hashes = {rel: sha_file(p) for rel, p in files.items()}
    content = dict(overlay_json=sha_bytes(meta_raw), remove_txt=sha_bytes(remove_raw), files=file_hashes)
    return dict(path=str(overlay), meta=meta, files=files, file_hashes=file_hashes, removes=removes,
                content_sha256=sha_bytes(canonical_publication(content)))


def apply_overlay(tree: Tree, ov: dict) -> dict:
    added, replaced, removed, removed_dirs = [], [], [], []
    for rel in ov['removes']:
        if rel not in tree.files:
            raise BuildError(f'remove.txt names a file not in the release: {rel}')
        old = tree.files[rel]
        tree.remove(rel)
        removed.append(dict(path=rel, old_sha256=old))
        parent = (tree.root / rel).parent
        while parent != tree.root and not any(parent.iterdir()):
            parent.rmdir()
            removed_dirs.append(parent.relative_to(tree.root).as_posix())
            parent = parent.parent
    for rel, src in ov['files'].items():
        data = src.read_bytes()
        if sha_bytes(data) != ov['file_hashes'][rel]:
            raise BuildError(f'overlay file changed while building: {rel}')
        target = tree.root / rel
        for parent in PurePosixPath(rel).parents:
            p = tree.root / str(parent)
            if p.is_symlink() or (p.exists() and not p.is_dir()):
                raise BuildError(f'overlay path crosses a non-directory: {rel}')
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise BuildError(f'overlay target is not a regular file: {rel}')
        if rel in tree.files:
            old = tree.files[rel]
            tree.set_file(rel, data, tree.mode(rel))
            replaced.append(dict(path=rel, old_sha256=old, new_sha256=tree.files[rel]))
        else:
            mode = 0o755 if src.stat().st_mode & 0o111 else 0o644
            tree.set_file(rel, data, mode)
            added.append(dict(path=rel, new_sha256=tree.files[rel]))
    return dict(added=added, replaced=replaced, removed=removed, removed_dirs=removed_dirs)


# --------------------------------------------------------------------------- re-pinning
class Pins:
    def __init__(self, tree: Tree, task: str, c: dict, frozen_root: Path):
        self.tree, self.task, self.c = tree, task, c
        self.frozen_root = frozen_root
        self.public = c['public']['path']
        self.manifest_rel = f"{self.public}/{c['public']['manifest']}"
        self.manifest_key = 'sha256' if task == 'D10.1' else 'files'
        self.private_rel = Path(c['private_cases']['root']).relative_to(frozen_root).as_posix() \
            + '/' + c['private_cases']['file']
        self.contract_paths = self._contract_paths()
        self.frozen_contract = {rel: contract_sha((frozen_root / rel).read_bytes()) for rel in self.contract_paths}
        self.frozen_model = model_fingerprint(tree.frozen_files, self.public)

    def _contract_paths(self) -> list:
        """Every copy of the task's field contract: all ``field_contract.json`` in the public package
        and every ``.../<task module>/field_contract.json`` (src mirror, controller)."""
        suffix = f'/{MODULES[self.task]}/field_contract.json'
        return sorted(k for k in self.tree.files if k.endswith('/field_contract.json')
                      and (k.startswith(self.public + '/') or k.endswith(suffix)))

    def read(self, rel: str) -> bytes:
        return (self.tree.root / rel).read_bytes()

    # ----- derived digests
    def current_contracts(self) -> dict:
        return {rel: contract_sha(self.read(rel)) for rel in self.contract_paths if rel in self.tree.files}

    def digest_map(self) -> tuple[dict, dict]:
        """``(replace, ambiguous)``: old -> new (None for removed) digests and kinds."""
        t = self.tree
        current = set(t.files.values())
        pairs = []
        for rel, seen in t.history.items():
            now = t.files.get(rel)
            for old in seen:
                if old != now:
                    pairs.append((old, now, 'file-sha256'))
        contracts = self.current_contracts()
        for rel, old in self.frozen_contract.items():
            if contracts.get(rel) != old:
                pairs.append((old, contracts.get(rel), 'contract-sha256'))
        now_model = model_fingerprint(t.files, self.public)
        if now_model != self.frozen_model:
            pairs.append((self.frozen_model, now_model, 'model-sha256'))
        still = current | set(contracts.values()) | {now_model}
        replace, ambiguous = {}, {}
        for old, new, kind in pairs:
            if new is None and old in still:
                continue          # removed, but the same bytes remain elsewhere: nothing to re-pin
            if old in still:
                ambiguous.setdefault(old, set()).add(kind)
            elif old in replace and replace[old][0] != new:
                ambiguous.setdefault(old, set()).add(kind)
            else:
                replace[old] = (new, kind)
        for old in ambiguous:
            replace.pop(old, None)
        return replace, ambiguous

    # ----- explicit pins
    def pin_manifest(self) -> bool:
        t, rel = self.tree, self.manifest_rel
        if rel not in t.files:
            raise BuildError(f'public manifest {rel} missing')
        raw = self.read(rel)
        fmt = json_format(raw)
        data = json.loads(raw)
        old = data.get(self.manifest_key)
        if not isinstance(old, dict):
            raise BuildError('malformed public manifest')
        pre = self.public + '/'
        actual = {k[len(pre):]: v for k, v in t.files.items() if k.startswith(pre) and k != rel}
        keys = [k for k in old if k in actual] + sorted(k for k in actual if k not in old)
        if list(old) == sorted(old):
            keys = sorted(keys)
        data[self.manifest_key] = {k: actual[k] for k in keys}
        new_raw = dump_like(data, fmt)
        if new_raw == raw:
            return False
        before = t.files[rel]
        t.set_file(rel, new_raw, t.mode(rel))
        t.repin(rel, 'public-manifest', before, t.files[rel])
        return True

    def pin_snapshots(self) -> bool:
        t, rel = self.tree, self.private_rel
        if rel not in t.files:
            raise BuildError(f'private case file {rel} missing')
        raw = self.read(rel)
        fmt = json_format(raw)
        data = json.loads(raw)
        cases = data.get('cases')
        if not isinstance(cases, list) or not cases:
            raise BuildError('private case file has no cases')
        for case in cases:
            truth = case.get('truth') if isinstance(case, dict) else None
            if not isinstance(truth, dict) or 'snapshot_sha256' not in truth:
                raise BuildError('private case without a sealed truth snapshot')
            body = {k: v for k, v in truth.items() if k != 'snapshot_sha256'}
            truth['snapshot_sha256'] = sha_bytes(canonical_field(body))
        new_raw = dump_like(data, fmt)
        if new_raw == raw:
            return False
        before = t.files[rel]
        t.set_file(rel, new_raw, t.mode(rel))
        t.repin(rel, 'private-snapshot', before, t.files[rel])
        return True

    def pin_text(self, replace: dict, ambiguous: dict) -> bool:
        t = self.tree
        new_root = str(t.root).encode()
        root_re = re.compile(re.escape(t.frozen_root_bytes) + rb'(?=[/"\'\s]|$)')
        changed = False
        problems = []
        for rel in sorted(t.text):
            tokens = t.text[rel]
            hits = [h for h in tokens if h in replace]
            # the public manifest's path -> sha256 map is set explicitly (pin_manifest)
            bad = [] if rel == self.manifest_rel else [h for h in tokens if h in ambiguous]
            if bad:
                problems.append(f'{rel}: ambiguous digest(s) {[b[:12] for b in bad]} '
                                f'({sorted(set().union(*(ambiguous[b] for b in bad)))})')
            stale = [h for h in hits if replace[h][0] is None]
            if stale:
                problems.append(f'{rel}: still names removed content {[s[:12] for s in stale]}')
            if (not hits or stale) and rel not in t.root_ref:
                continue
            raw = self.read(rel)
            counts = {}

            def sub(m):
                old = m.group(0).decode()
                if old in replace and replace[old][0] is not None:
                    counts[old] = counts.get(old, 0) + 1
                    return replace[old][0].encode()
                return m.group(0)
            new_raw = HEX64.sub(sub, raw)
            root_hits = len(root_re.findall(new_raw))
            new_raw = root_re.sub(new_root, new_raw)
            if new_raw == raw:
                continue
            before = t.files[rel]
            for old, n in counts.items():
                t.repin(rel, replace[old][1], before, before, [(old, replace[old][0], n)])
            if root_hits:
                t.repin(rel, 'release-root', before, before, [(str(t.frozen_root), str(t.root), root_hits)])
            t.set_file(rel, new_raw, t.mode(rel))
            t.repins[rel]['sha256'] = t.files[rel]
            changed = True
        if problems:
            raise BuildError('cannot re-pin unambiguously:\n  ' + '\n  '.join(problems[:40]))
        return changed

    def run(self) -> int:
        for n in range(1, MAX_PASSES + 1):
            changed = self.pin_manifest()
            replace, ambiguous = self.digest_map()
            changed |= self.pin_text(replace, ambiguous)
            changed |= self.pin_snapshots()
            if not changed:
                return n
        raise BuildError('re-pinning did not reach a fixed point')


# --------------------------------------------------------------------------- verified.json
def private_case_count(path: Path) -> int:
    cases = json.loads(path.read_bytes()).get('cases')
    if not isinstance(cases, list):
        raise BuildError('private case file has no case list')
    return len(cases)


def index_row(path: Path, task: str) -> dict:
    rows = [r for r in json.loads(path.read_bytes())['tasks'] if r.get('task_id') == task]
    if len(rows) != 1:
        raise BuildError(f'{task} missing from the interface index')
    return rows[0]


def compute_results(root: Path, files: dict, c: dict, frozen_results_values: dict) -> dict:
    """``{cache name: value}`` recomputed for the tree at ``root`` (paths from ``c``)."""
    task, public = c['task_id'], c['public']['path']
    row = index_row(root / c['index']['path'], task)
    spec = frozen_results_values['c4.task-spec-v1']
    controller_pre = 'controller/caesrbench/'
    return {
        'c4.source-mirror-v1': sum(1 for k in files if k.startswith('src/')),
        'c4.runtime-inventory-v1': frozen_results_values['c4.runtime-inventory-v1'],
        'c4.cuda-inventory-v1': frozen_results_values['c4.cuda-inventory-v1'],
        'c4.task-spec-v1': dict(
            task=task, module=spec['module'], public=str(root / public), runtime=c['runtime']['root'],
            cuda_cache=c['cuda_cache']['root'], contract_sha256=row['contract_sha256'],
            public_sha256=files[f"{public}/{c['public']['manifest']}"],
            model_sha256=model_fingerprint(files, public), index_sha256=files[c['index']['path']],
            runtime_receipt_sha256=files['runtime/receipt.json'], case_protocol=spec['case_protocol']),
        'c4.private-cases-v1': private_case_count(Path(c['private_cases']['root']) / c['private_cases']['file']),
        'd54-controller': dict(root=str(root / 'controller/caesrbench'),
                               files={k[len(controller_pre):]: v for k, v in files.items()
                                      if k.startswith(controller_pre)}),
    }


def frozen_result_values(verified: dict) -> dict:
    c = verified['static_config']['c4_publication']
    keys = result_keys(c)
    tokens = {token(n, k): n for n, k in keys.items()}
    if set(tokens) != set(verified['results']):
        raise BuildError('frozen verified.json results are not exactly the six known C4 entries')
    return {n: verified['results'][t] for t, n in tokens.items()}


def check_static(c: dict, root: Path, files: dict, contract: str):
    def need(ok, what):
        if not ok:
            raise BuildError(f'static_config pin does not match the tree: {what}')
    manifest = files[f"{c['public']['path']}/{c['public']['manifest']}"]
    need(c['repository_root'] == str(root), 'repository_root')
    need(c['index']['sha256'] == files[c['index']['path']] == c['expected']['index_sha256'], 'index sha256')
    need(c['public']['manifest_sha256'] == manifest == c['expected']['public_manifest_sha256'], 'manifest sha256')
    pc = c['private_cases']
    rel = Path(pc['root']).relative_to(root).as_posix() + '/' + pc['file']
    need(pc['sha256'] == files[rel], 'private case sha256')
    need(c['expected']['contract_sha256'] == contract, 'contract sha256')
    need(c['runtime']['receipt_sha256'] == files['runtime/receipt.json'] == c['expected']['runtime_receipt_sha256'],
         'runtime receipt')
    need(c['cuda_cache']['receipt_sha256'] == files['cuda/receipt.json'], 'cuda receipt')
    for name in ('runtime', 'cuda_cache', 'private_cases'):
        need(Path(c[name]['root']).is_relative_to(root), f'{name} root')


# --------------------------------------------------------------------------- build
def case_binding(release_root) -> dict:
    """What binds a private D10 case file to the tree at ``release_root`` (hashes only)."""
    root = Path(release_root)
    verified = json.loads((root / 'verified.json').read_bytes())
    c = verified['static_config']['c4_publication']
    task = c['task_id']
    contract = json.loads((root / c['public']['path'] / 'field_contract.json').read_bytes())
    return dict(version='c4-agent-cases-v1', task_id=task,
                public_manifest_sha256=c['expected']['public_manifest_sha256'],
                contract_sha256=c['expected']['contract_sha256'], task_version=contract['task_version'],
                model_sha256=model_fingerprint(verified['files'], c['public']['path']), cases_per_file=1)


def _finish_modes(root: Path):
    for path in sorted(root.rglob('*'), reverse=True):
        if not path.is_symlink() and path.is_dir():
            path.chmod(0o555)
    root.chmod(0o555)


def build(task: str, overlay, out, frozen=None, code_patch=None) -> dict:
    t0 = time.monotonic()
    if task not in TASKS:
        raise BuildError(f'not a D10 task: {task!r}')
    frozen = canonical_dir(frozen or c4_release.DEFAULT_RELEASES)
    out = canonical_dir(out)
    if out.is_relative_to(frozen) or frozen.is_relative_to(out):
        raise BuildError('the output directory and the frozen releases must not contain each other')
    if not out.is_dir():
        raise BuildError(f'{out}: output directory missing')
    dst = out / task
    desc_path, record_path = out / f'{task}.descriptor.json', out / f'{task}.build.json'
    for p in (dst, desc_path, record_path):
        if p.exists() or p.is_symlink():
            raise BuildError(f'{p} exists: a tree is built once (choose a new output directory)')
    rel = c4_release.release(task, releases=frozen)
    src = rel.root
    frozen_desc_raw = (frozen / f'{task}.descriptor.json').read_bytes()
    frozen_release_raw = (src / 'release.json').read_bytes()
    frozen_verified_raw = (src / 'verified.json').read_bytes()
    if sha_bytes(frozen_verified_raw) != rel.verified_sha256:
        raise BuildError('frozen verified.json differs from release.json')
    for raw, name in ((frozen_release_raw, 'release.json'), (frozen_verified_raw, 'verified.json')):
        if canonical_publication(json.loads(raw)) != raw:
            raise BuildError(f'frozen {name} is not in the canonical publication format')
    verified = json.loads(frozen_verified_raw)
    release_meta = json.loads(frozen_release_raw)
    if verified.get('rootfs_symlinks') != {}:
        raise BuildError('frozen release declares rootfs links; not supported')
    c_old = verified['static_config']['c4_publication']
    frozen_values = frozen_result_values(verified)
    patch = None if code_patch is None else load_code_patch(
        code_patch, task, verified['files'], c_old['public']['path'])
    ov = read_overlay(Path(overlay), task, patch)
    if Path(ov['path']).is_relative_to(frozen) or Path(ov['path']).is_relative_to(dst):
        raise BuildError('overlay must lie outside the frozen releases and the new tree')

    tree = Tree(dst, src, verified['files'])
    copied = None
    try:
        copied = copy_release(src, dst, verified['files'], tree)
        # the recomputations used below reproduce the frozen pins on the frozen tree
        recomputed = compute_results(src, verified['files'], c_old, frozen_values)
        if recomputed != frozen_values:
            raise BuildError('result recomputation does not reproduce the frozen verified.json results: '
                             + str([n for n in recomputed if recomputed[n] != frozen_values[n]]))
        if tree_counts(src) != verified['trees']:
            raise BuildError('tree counts do not reproduce the frozen verified.json trees')
        pins = Pins(tree, task, c_old, src)
        frozen_row = index_row(src / c_old['index']['path'], task)
        if any(v != frozen_row['contract_sha256'] for v in pins.frozen_contract.values()):
            raise BuildError('contract sha256 recomputation does not reproduce the frozen index')

        changes = apply_overlay(tree, ov)
        passes = pins.run()

        # contract copies agree (the release compares public, embedded, src and controller copies)
        contracts = pins.current_contracts()
        row = index_row(dst / c_old['index']['path'], task)
        if set(contracts.values()) != {row['contract_sha256']}:
            raise BuildError('field-contract copies disagree with each other or with the index')
        replace, _ = pins.digest_map()

        def remap(s: str) -> str:
            if s == str(src) or s.startswith(str(src) + '/'):
                return str(dst) + s[len(str(src)):]
            if s in replace:
                if replace[s][0] is None:
                    raise BuildError('static_config names removed content')
                return replace[s][0]
            return s
        static = map_strings(verified['static_config'], remap)
        c_new = static['c4_publication']
        check_static(c_new, dst, tree.files, row['contract_sha256'])

        values = compute_results(dst, tree.files, c_new, frozen_values)
        old_tokens = {n: token(n, k) for n, k in result_keys(c_old).items()}
        new_tokens = {n: token(n, k) for n, k in result_keys(c_new).items()}
        results = {new_tokens[n]: values[n] for n in values}

        recipe = json.loads(json.dumps(verified['recipe']))
        added = [a['path'] for a in changes['added']]
        gone = {r['path'] for r in changes['removed']}
        for source in recipe['sources']:
            if source['files'] is None:
                continue
            pre = source['name'] + '/'
            kept = [f for f in source['files'] if pre + f not in gone]
            source['files'] = kept + sorted(a[len(pre):] for a in added if a.startswith(pre))
        orphans = [a for a in added if not a.startswith('controller/') and not any(
            a.startswith(s['name'] + '/') and s['files'] is not None for s in recipe['sources'])]
        if orphans:
            raise BuildError(f'added files outside the doc/artifacts/src/private sources: {orphans}')

        new_verified = dict(verified, files=dict(sorted(tree.files.items())), trees=tree_counts(dst),
                            results=results, recipe=recipe, static_config=static)
        v_raw = canonical_publication(new_verified)
        v_path = dst / 'verified.json'
        v_path.unlink()
        v_path.write_bytes(v_raw)
        v_path.chmod(0o444)
        info = dst.stat()
        new_release = dict(release_meta, root=str(dst), verified_sha256=sha_bytes(v_raw),
                           storage_identity=[info.st_dev, info.st_ino])
        r_raw = canonical_publication(new_release)
        r_path = dst / 'release.json'
        r_path.unlink()
        r_path.write_bytes(r_raw)
        r_path.chmod(0o444)
        new_release_sha = sha_bytes(r_raw)
        _finish_modes(dst)
        desc_raw = dump_like({'path': str(r_path), 'sha256': new_release_sha}, json_format(frozen_desc_raw))
        with open(desc_path, 'xb') as f:
            f.write(desc_raw)
        built = c4_release.release(task, releases=out)
        if built.release_sha256 != new_release_sha:
            raise BuildError('the built release does not check')
    except BaseException:
        sys.stderr.write(f'c4_d10_v2_build: failed; the partial tree {dst} is left for inspection '
                         '(delete it before building again)\n')
        raise

    for row in changes['added'] + changes['replaced']:
        row['final_sha256'] = tree.files[row['path']]       # differs from new_sha256 when re-pinned
    record = dict(
        schema=SCHEMA, task_id=task, tool=str(Path(__file__).resolve()), tool_sha256=sha_file(Path(__file__)),
        python=sys.version.split()[0], built_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        seconds=round(time.monotonic() - t0, 1),
        frozen=dict(root=str(src), descriptor=str(frozen / f'{task}.descriptor.json'),
                    descriptor_sha256=sha_bytes(frozen_desc_raw), release_sha256=sha_bytes(frozen_release_raw),
                    verified_sha256=rel.verified_sha256),
        overlay=dict(path=ov['path'], content_sha256=ov['content_sha256'], note=ov['meta']['note'],
                     files=ov['file_hashes'], removes=ov['removes']),
        code_patch=None if patch is None else dict(
            name=patch['name'], path=patch['path'], sha256=patch['sha256'],
            files=[dict(path=k, frozen_sha256=v[0], patched_sha256=v[1]) for k, v in sorted(patch['copies'].items())]),
        copied=copied, passes=passes,
        added=changes['added'], replaced=changes['replaced'], removed=changes['removed'],
        removed_dirs=changes['removed_dirs'],
        repinned=[dict(path=k, **v) for k, v in sorted(tree.repins.items())],
        digest_map=[dict(old=o, new=n, kind=k) for o, (n, k) in sorted(replace.items())],
        results=[dict(name=n, old_token=old_tokens[n], new_token=new_tokens[n]) for n in sorted(new_tokens)],
        metadata=dict(verified_json=dict(path='verified.json', old_sha256=rel.verified_sha256,
                                         new_sha256=sha_bytes(v_raw)),
                      release_json=dict(path='release.json', old_sha256=sha_bytes(frozen_release_raw),
                                        new_sha256=new_release_sha),
                      descriptor=dict(path=str(desc_path), sha256=sha_bytes(desc_raw))),
        root=str(dst), release_sha256=new_release_sha, case_binding=case_binding(dst),
    )
    with open(record_path, 'x') as f:
        f.write(json.dumps(record, indent=2, sort_keys=True) + '\n')
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--task', required=True, choices=TASKS)
    ap.add_argument('--overlay', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--frozen', default=None, help=f'frozen releases (default {c4_release.DEFAULT_RELEASES})')
    ap.add_argument('--code-patch', default=None, metavar='PATH',
                    help='reviewed trusted-code patch JSON: its listed copies may be replaced (hash-checked)')
    args = ap.parse_args(argv)
    try:
        rec = build(args.task, args.overlay, args.out, args.frozen, code_patch=args.code_patch)
    except BuildError as exc:
        print(f'c4_d10_v2_build: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(dict(root=rec['root'], release_sha256=rec['release_sha256'], seconds=rec['seconds'],
                          added=len(rec['added']), replaced=len(rec['replaced']), removed=len(rec['removed']),
                          repinned=[r['path'] for r in rec['repinned']]), indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
