"""Exact shared-runtime NumPy/SciPy for dedicated C2 native controllers.

The original receipt validator imports scientific modules. Keep that validator
and its original numerical bytes, with no ambient environment fallback.
"""
from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
import sys
import sysconfig
import time

from .artifact_backend import C2_KIND, RuntimeBundle, _plain
from .schema import ContractError, FileIdentity, digest

SITE_PREFIX = 'opt/python/lib/python3.12/site-packages/'
DEPENDENCIES = ('numpy', 'numpy.libs', 'scipy', 'scipy.libs')
VERSIONS = {'numpy': '1.26.4', 'scipy': '1.13.1'}
MANIFEST = 'e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
TASKS = ('D4.1', 'D4.2', 'D4.3')
SCHEMA = 'harbor-c2-controller-numerics-v1'


def numerical_inventory(runtime, *, task_id):
    """Return the original manifest inventory; ownership must be explicit."""
    if not isinstance(task_id, str) or task_id not in TASKS:
        raise ContractError('Explicit supported C2 controller task ownership required')
    if type(runtime) is not RuntimeBundle or runtime.kind != C2_KIND or runtime.manifest.sha256 != MANIFEST:
        raise ContractError('Exact original shared C2 numerical runtime required')
    manifest = runtime.verify(full=False)
    prefixes = tuple(SITE_PREFIX + name + '/' for name in DEPENDENCIES)
    files = {p.removeprefix(SITE_PREFIX): sha for p, sha in manifest['files'].items() if p.startswith(prefixes)}
    if any(name + '/__init__.py' not in files or not any(p.startswith(name + '.libs/') for p in files)
           for name in VERSIONS):
        raise ContractError('Complete original NumPy/SciPy module and library inventories required')
    return files


def install_controller_numerics(runtime, destination, *, task_id):
    """Copy original bytes into fresh adjacent namespaces; no fetch or import."""
    files = numerical_inventory(runtime, task_id=task_id)
    root = _plain(destination)
    if any((root/name).exists() or (root/name).is_symlink() for name in DEPENDENCIES):
        raise ContractError('Controller numerical dependency namespaces must be fresh')
    source = _plain(runtime.root)
    sizes = {name: _plain(source/SITE_PREFIX/name).stat().st_size for name in files}
    if len(files) > 10000 or sum(sizes.values()) > 512*1024**2:
        raise ContractError('Controller numerical copy exceeds finite protection')
    deadline = time.monotonic() + 180
    for name, sha in sorted(files.items()):
        if time.monotonic() >= deadline:
            raise TimeoutError('Controller numerical copy deadline')
        original = FileIdentity(SITE_PREFIX + name, sha)
        original.verify(source)
        path = _plain(source/original.path)
        raw = path.read_bytes()
        if len(raw) != sizes[name]:
            raise ContractError('Original numerical dependency size changed')
        target = root/name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(raw)
        target.chmod(0o444 | (path.stat().st_mode & 0o111))
        FileIdentity(name, sha).verify(root)
        original.verify(source)
    _verify_files(root, files)
    return dict(schema=SCHEMA, task_id=task_id, root=str(root), files_sha256=digest(files),
                files=len(files), bytes=sum(sizes.values()), runtime_manifest_sha256=MANIFEST,
                independent_copy=True)


def _verify_files(root, files):
    from .verification import shared_static_result
    return shared_static_result('shared.c2-numerical-files-v1', [str(root), digest(files)],
                                lambda: _verify_files_static(root, files))


def _verify_files_static(root, files):
    actual = set()
    for name in DEPENDENCIES:
        directory = _plain(root/name)
        if not directory.is_dir():
            raise ContractError('C2 controller numerical dependency is incomplete')
        for path in directory.rglob('*'):
            _plain(path)
            if path.is_file():
                if path.stat().st_nlink != 1:
                    raise ContractError('Controller numerical files must be independent copies')
                actual.add(path.relative_to(root).as_posix())
            elif not path.is_dir():
                raise ContractError('Nonregular controller numerical member')
    if actual != set(files):
        raise ContractError('Controller numerical inventory differs from original runtime')
    for name, sha in files.items():
        FileIdentity(name, sha).verify(root)


def _check_loaded(root):
    for name, module in tuple(sys.modules.items()):
        package = next((p for p in VERSIONS if name == p or name.startswith(p + '.')), None)
        if package:
            origin = getattr(module, '__file__', None)
            if origin is not None and not _plain(origin).is_relative_to(root/package):
                raise ContractError('Foreign preloaded numerical module cannot enter the C2 controller')


def verify_controller_numerics(runtime, *, task_id):
    """Verify adjacent byte inventory and loaded origins before native allocation."""
    files = numerical_inventory(runtime, task_id=task_id)
    root = _plain(Path(__file__).parents[2])
    if sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 12):
        raise ContractError('Original C2 controller NumPy requires CPython 3.12 ABI')
    _verify_files(root, files)
    _check_loaded(root)
    expected = {name: root/name/'__init__.py' for name in VERSIONS}
    for name, path in expected.items():
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin is None or _plain(spec.origin) != path:
            raise ContractError('C2 numerical dependencies must resolve from the exact adjacent installation')
    for name, version in VERSIONS.items():
        module = importlib.import_module(name)
        if module.__version__ != version or _plain(module.__file__) != expected[name]:
            raise ContractError('Original NumPy 1.26.4/SciPy 1.13.1 controller dependencies required')
    _check_loaded(root)
    return dict(schema=SCHEMA, task_id=task_id, root=str(root), versions=dict(VERSIONS),
                files_sha256=digest(files), files=len(files), runtime_manifest_sha256=MANIFEST,
                interpreter=dict(implementation=sys.implementation.name, version=list(sys.version_info[:3]),
                                 cache_tag=sys.implementation.cache_tag, soabi=sysconfig.get_config_var('SOABI')))
