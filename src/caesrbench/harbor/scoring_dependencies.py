"""Offline geometry packages with the original D4/D5.2 scorer inventories.

No package discovery or import occurs here. The source pins are the inventories
recorded by the original D5.2 demo preparation, not merely version constraints.
Native transports bind this independent bundle before any resource allocation.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import stat
import time

from .c3_runtime import _json, _root
from .schema import ContractError, canonical_bytes, relative_path

SCHEMA = 'harbor-original-scoring-dependencies-v1'
RECEIPT = 'scoring-dependencies.json'
PROVENANCE = ('d5_short_agents_20261031/D5.2_agent/unified_evaluation/1/'
              'evaluation/0/demo_D2_box_diagonal/prepare.json')
DEPENDENCIES = {
    'trimesh': dict(module='trimesh', version='5.1.0', files=138, bytes=2034549,
        inventory_sha256='bce3c4aee92197356e490c3214889499da7bad1d43d72715aa50ef6416716824'),
    'libigl': dict(module='igl', version='2.6.3', files=27, bytes=16549649,
        inventory_sha256='dc0a6d296e62b236c26654f864f6bddedd395e13320b96e8bdbbca93d361d773'),
}


def _inventory(directory, *, source=False, deadline):
    root = _root(directory)
    if not root.is_dir():
        raise ContractError('Scorer package directory missing')
    files = {}; total = 0; entries = 0
    for path in sorted(root.rglob('*')):
        if time.monotonic() >= deadline:
            raise TimeoutError('Scorer dependency verification deadline')
        entries += 1
        if entries > 4096:
            raise ContractError('Scorer package entry protection exceeded')
        _root(path)
        name = relative_path(path.relative_to(root).as_posix())
        mode = path.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ContractError('Scorer dependency contains a special file')
        cached = '__pycache__' in path.relative_to(root).parts or path.suffix in ('.pyc', '.pyo')
        if cached:
            if source:
                continue
            raise ContractError('Installed scorer dependency contains Python bytecode')
        if stat.S_ISDIR(mode):
            continue
        if path.stat().st_nlink != 1:
            raise ContractError('Scorer dependency must be an independent regular file')
        total += path.stat().st_size
        if total > 64 * 1024**2:
            raise ContractError('Scorer dependency byte protection exceeded')
        raw = path.read_bytes()
        files[name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                           executable=bool(mode & 0o111))
    return files


def _check_inventory(files, expected):
    # Preserve the original serializer, including its spaces and ASCII default.
    actual = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    if (actual != expected['inventory_sha256'] or len(files) != expected['files']
            or sum(row['bytes'] for row in files.values()) != expected['bytes']):
        raise ContractError('Scorer dependency differs from its original inventory')


@dataclass(frozen=True)
class PinnedScoringDependencies:
    directory: Path
    receipt_sha256: str

    def __post_init__(self):
        object.__setattr__(self, 'directory', _root(self.directory))
        if (not isinstance(self.receipt_sha256, str) or len(self.receipt_sha256) != 64
                or any(c not in '0123456789abcdef' for c in self.receipt_sha256)):
            raise ContractError('Exact scorer dependency receipt digest required')

    def verify(self):
        from .verification import shared_static_result
        return shared_static_result('shared.scoring-dependencies-v1',
            [str(self.directory), self.receipt_sha256], self._verify_static)

    def _verify_static(self):
        root = _root(self.directory); receipt_path = _root(root / RECEIPT)
        if not root.is_dir() or not receipt_path.is_file() or receipt_path.stat().st_nlink != 1:
            raise ContractError('Independent scorer dependency receipt required')
        if receipt_path.stat().st_size > 1024**2:
            raise ContractError('Scorer dependency receipt protection exceeded')
        if hashlib.sha256(receipt_path.read_bytes()).hexdigest() != self.receipt_sha256:
            raise ContractError('Scorer dependency receipt changed')
        receipt = _json(receipt_path, maximum=1024**2)
        if (set(receipt) != {'schema', 'dependencies', 'files', 'provenance', 'independent_copy'}
                or receipt['schema'] != SCHEMA or receipt['dependencies'] != DEPENDENCIES
                or receipt['provenance'] != PROVENANCE or receipt['independent_copy'] is not True):
            raise ContractError('Original scorer dependency receipt required')
        modules = {row['module'] for row in DEPENDENCIES.values()}
        if {p.name for p in root.iterdir()} != modules | {RECEIPT}:
            raise ContractError('Unexpected scorer dependency root entry')
        if not isinstance(receipt['files'], dict) or set(receipt['files']) != modules:
            raise ContractError('Complete scorer dependency inventory required')
        end = time.monotonic() + 180
        for expected in DEPENDENCIES.values():
            module = expected['module']
            files = _inventory(root / module, deadline=end)
            _check_inventory(files, expected)
            if files != receipt['files'][module]:
                raise ContractError('Scorer receipt inventory differs from installed files')
        return receipt

    @property
    def identity(self):
        self.verify()
        return dict(schema=SCHEMA, root=str(self.directory), receipt_sha256=self.receipt_sha256,
                    dependencies=deepcopy(DEPENDENCIES))

    def scoring_dependency_sources(self):
        self.verify()
        return deepcopy(DEPENDENCIES), {r['module']: self.directory / r['module']
                                       for r in DEPENDENCIES.values()}


def install_scoring_dependencies(source_site_packages, destination):
    """Copy only original package bytes into a fresh, offline bundle.

    Ambient metadata, scripts and caches are never copied. Existing destinations
    are preserved. A failed partial copy is retained for inspection, not reused.
    """
    source = _root(source_site_packages); root = _root(destination)
    if root.exists():
        raise ContractError('Fresh scorer dependency destination required')
    end = time.monotonic() + 180; inventories = {}
    for expected in DEPENDENCIES.values():
        module = expected['module']
        files = _inventory(source / module, source=True, deadline=end)
        _check_inventory(files, expected)
        inventories[module] = files
    root.mkdir(parents=True, exist_ok=False)
    for module, files in inventories.items():
        for name, row in sorted(files.items()):
            if time.monotonic() >= end:
                raise TimeoutError('Scorer dependency installation deadline')
            original = _root(source / module / name); raw = original.read_bytes()
            if len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ContractError('Scorer dependency changed during installation')
            target = root / module / name; target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(raw)
            target.chmod(0o555 if row['executable'] else 0o444)
    receipt = dict(schema=SCHEMA, dependencies=deepcopy(DEPENDENCIES), files=inventories,
                   provenance=PROVENANCE, independent_copy=True)
    raw = canonical_bytes(receipt) + b'\n'
    with (root / RECEIPT).open('xb') as stream:
        stream.write(raw)
    (root / RECEIPT).chmod(0o444)
    bundle = PinnedScoringDependencies(root, hashlib.sha256(raw).hexdigest())
    bundle.verify()
    return bundle
