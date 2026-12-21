"""Shared publish-once / consume-many controller mechanism (no execution grant).

The trusted publisher creates independent copies and never edits old releases.
Consumers use the existing D54 kernel readonly launcher/guards. Dimension
adapters own source selection, relocation and original static validation.
"""
import argparse
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

from . import d54_published_release as legacy
from .publication_contract import PublicationRecipe, SHARED_CACHE_NAMES
from .schema import ContractError, canonical_bytes, digest

SCHEMA = 'harbor-published-release-v1'
_active = None


def _clone(value):
    return json.loads(canonical_bytes(value))


def _adapter(name):
    if (type(name) is not str or not re.fullmatch(r'caesrbench\.harbor\.[A-Za-z0-9_.]+', name)):
        raise ContractError('Explicit installed maintainer publication adapter required')
    module = importlib.import_module(name)
    if any(not callable(getattr(module, method, None))
           for method in ('describe', 'relocate', 'validate_static')):
        raise ContractError('Publication adapter must implement describe/relocate/validate_static')
    return module


def _scoped(root, key):
    value = key if isinstance(key, str) else key[0] if isinstance(key, (list, tuple)) and key else None
    if not isinstance(value, str):
        raise ContractError('Static verifier key must start with its absolute input path')
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts:
        raise ContractError('Canonical absolute static verifier path required')
    return path.is_relative_to(root)


class _Collector:
    collecting = True

    def __init__(self, root, names):
        self.root = root
        self.names = frozenset(names) | SHARED_CACHE_NAMES
        self.data = {'results': {}}

    def file(self, identity, root):
        return False  # Publication is the full byte-validation boundary.

    def result(self, name, key, compute):
        if name not in self.names or not _scoped(self.root, key):
            return compute()
        token = digest([name, key])
        if token not in self.data['results']:
            self.data['results'][token] = _clone(compute())
        return _clone(self.data['results'][token])


class Publication(legacy.Publication):
    """Same seal and file-verification boundary as D54, with versioned recipes."""
    def __init__(self, descriptor):
        if type(descriptor) is not dict or set(descriptor) != {'path', 'sha256'}:
            raise ContractError('Exact published-release descriptor required')
        self.descriptor = dict(descriptor)
        self.path = legacy._plain(descriptor['path'])
        self.value = legacy._read(self.path, descriptor['sha256'])
        if self.value.get('schema') != SCHEMA or self.path != Path(self.value['root'])/'release.json':
            raise ContractError('Published release schema/path changed')
        self.root = legacy._plain(self.value['root'])
        self.controller = self.root/'controller/caesrbench'
        self.check()
        if (str(Path(sys.executable).resolve()) != self.value['interpreter']['path'] or
                legacy._sha(Path(sys.executable).resolve()) != self.value['interpreter']['sha256']):
            raise ContractError('Published interpreter identity changed')
        self.data = legacy._read(self.root/'verified.json', self.value['verified_sha256'],
                                 limit=legacy.VERIFIED_INDEX_LIMIT)
        self.recipe = PublicationRecipe.from_dict(self.data['recipe'])
        if self.recipe.task_id != self.value['task_id']:
            raise ContractError('Published task identity changed')
        self.collecting = False

    def result(self, name, key, compute):
        if name not in (*self.recipe.cache_names, *SHARED_CACHE_NAMES) or not _scoped(self.root, key):
            return compute()
        self.check()
        token = digest([name, key])
        if token not in self.data['results']:
            raise ContractError('Static verifier inputs changed; publish a new version')
        return _clone(self.data['results'][token])

    def check_config(self, config):
        self.check()
        for key, value in self.data['static_config'].items():
            if key not in config or config[key] != value:
                raise ContractError('Per-run config changed published '+key)


def activate(descriptor):
    """Activate after entering launch(); one fixed release per process."""
    global _active
    if legacy._active is not None:
        raise ContractError('Cannot mix legacy D54 and shared publications in one process')
    if _active is not None:
        if _active.collecting or _active.descriptor != descriptor:
            raise ContractError('One published version per controller process')
        _active.check()
    else:
        _active = Publication(descriptor)
    return _active


def bind_run(descriptor, dynamic_config):
    """Combine published static config with entirely new per-run fields.

    This only constructs configuration. Original provider validation, fresh
    authorization, claims, deadlines and resource setup still apply.
    """
    publication = activate(descriptor)
    if type(dynamic_config) is not dict:
        raise ContractError('Explicit per-run configuration required')
    static_config = publication.data['static_config']
    if (set(dynamic_config) & set(static_config) or 'published_release' in dynamic_config):
        raise ContractError('Per-run fields must not replace published static inputs')
    return dict(_clone(static_config), **_clone(dynamic_config), published_release=dict(descriptor))


def consume_config(config):
    """Provider hook: authenticate static fields then strip the extra descriptor.

    Unpublished configurations retain their original schema and full validators.
    Call before the provider's original exact-field check, in every fresh worker.
    """
    if type(config) is not dict:
        raise ContractError('Exact provider configuration required')
    if 'published_release' not in config:
        return config
    publication = activate(config['published_release'])
    publication.check_config(config)
    return {key: value for key, value in config.items() if key != 'published_release'}


def _copy_source(source, destination):
    root = legacy._plain(source.root)
    if not root.is_dir():
        raise ContractError('Static source must be a directory')
    if source.files is None:
        members = []
        directories = []
        for path in sorted(root.rglob('*')):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ContractError('Static source tree contains a linked or nonregular member')
            if path.is_file():
                members.append(path.relative_to(root).as_posix())
            else:
                directories.append(path.relative_to(root))
    else:
        members = source.files
        directories = []
    destination.mkdir(parents=True)
    for directory in directories:
        (destination/directory).mkdir(parents=True, exist_ok=True)
    for name in members:
        original = legacy._plain(root/name)
        if not original.is_relative_to(root) or not stat.S_ISREG(original.stat().st_mode):
            raise ContractError('Static member must be an ordinary file')
        target = destination/name
        target.parent.mkdir(parents=True, exist_ok=True)
        before = legacy._sha(original)
        with original.open('rb') as incoming, target.open('xb') as outgoing:
            shutil.copyfileobj(incoming, outgoing, 1024**2)
        # Original receipts may bind the full permission bits. Namespace mounts,
        # not chmod, provide the consumer's write protection.
        target.chmod(stat.S_IMODE(original.stat().st_mode))
        if (legacy._sha(target) != before or legacy._sha(original) != before
                or target.stat().st_nlink != 1):
            raise ContractError('Static source changed during independent copy')
    # Rootfs links are opaque guest metadata, never traversed or added to the
    # regular FileIdentity index. Their targets resolve only in the guest tree.
    for name, link in source.rootfs_symlinks:
        original = root/'rootfs'/name
        legacy._plain(original.parent)
        if not original.is_symlink() or os.readlink(original) != link:
            raise ContractError('Declared rootfs link changed')
        target = destination/'rootfs'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(link)


def publish(adapter, config, destination):
    """Publish using an explicitly selected installed maintainer adapter.

    No dynamic configuration is written into the release or passed to its
    validator. Only the adapter's declared static keys and sources are copied.
    """
    module = _adapter(adapter)
    if type(config) is not dict or 'published_release' in config:
        raise ContractError('Original unpublished configuration required')
    recipe = module.describe(_clone(config))
    if type(recipe) is not PublicationRecipe:
        raise ContractError('Exact PublicationRecipe required')
    if any(key not in config for key in recipe.static_keys):
        raise ContractError('Missing declared static configuration field')
    root = legacy._plain(destination)
    if root.exists():
        raise ContractError('Publication destination must be fresh')
    controller = legacy._plain(Path(__file__).parents[1])
    for source in (*[legacy._plain(s.root) for s in recipe.sources], controller):
        if root.is_relative_to(source) or source.is_relative_to(root):
            raise ContractError('Publication must be independent of every source')
    root.mkdir(parents=True, mode=0o700)
    paths = {}
    for source in recipe.sources:
        paths[source.name] = str(root/source.name)
        _copy_source(source, root/source.name)
    paths['controller'] = str(root/'controller/caesrbench')
    legacy._copy_tree(controller, Path(paths['controller']))
    static_config = {key: _clone(config[key]) for key in recipe.static_keys}
    relocated = module.relocate(static_config, dict(paths))
    if type(relocated) is not dict or set(relocated) != set(recipe.static_keys):
        raise ContractError('Relocation must preserve exactly the declared static keys')
    c3_runtime = _native_c3_runtime(relocated)
    if c3_runtime is not None:
        from .c3_controller_dependencies import install_controller_dependencies
        install_controller_dependencies(c3_runtime, root/'controller')
    pending = root/'publish-input.json'
    legacy._write(pending, dict(adapter=adapter, recipe=recipe.to_dict(), static_config=relocated),
                  limit=legacy.VERIFIED_INDEX_LIMIT)
    env = dict(os.environ, PYTHONPATH=str(root/'controller'), PYTHONDONTWRITEBYTECODE='1')
    try:
        subprocess.run([sys.executable, '-B', '-m', 'caesrbench.harbor.published_release',
                        '_finish', str(root)], env=env, check=True, close_fds=True)
    finally:
        pending.unlink(missing_ok=True)
    for path in sorted(root.rglob('*'), reverse=True):
        if not path.is_symlink() and path.is_dir():
            path.chmod(0o555)
    root.chmod(0o555)
    return dict(path=str(root/'release.json'), sha256=legacy._sha(root/'release.json'))


def _finish(root):
    global _active
    pending = root/'publish-input.json'
    inputs = legacy._read(pending, legacy._sha(pending), limit=legacy.VERIFIED_INDEX_LIMIT)
    recipe = PublicationRecipe.from_dict(inputs['recipe'])
    _active = _Collector(root, recipe.cache_names)
    try:
        result = _adapter(inputs['adapter']).validate_static(_clone(inputs['static_config']))
        if result is not None:
            raise ContractError('Static validator must raise on failure and return None on success')
        c3_runtime = _native_c3_runtime(inputs['static_config'])
        if c3_runtime is not None:
            from .c3_controller_dependencies import controller_dependency_identity
            controller_dependency_identity(c3_runtime)
            if recipe.task_id == 'D9.1':
                from .c3_native_d91_supervisor import controller_numpy_identity
                controller_numpy_identity(c3_runtime)
        from .artifact_backend import controller_code_identity
        controller_code_identity()
        data = _active.data
    finally:
        _active = None
    # Independent copies only; a relocator cannot introduce an external alias.
    files = {}
    trees = {'.': dict(allocation_bytes=0, entries=0)}
    links = {f'{s.name}/rootfs/{name}': target for s in recipe.sources for name, target in s.rootfs_symlinks}
    observed_links = {}
    for path in sorted(root.rglob('*')):
        if path == pending:
            continue
        info = path.lstat()
        relative = path.relative_to(root)
        if stat.S_ISDIR(info.st_mode):
            trees.setdefault(relative.as_posix(), dict(allocation_bytes=0, entries=0))
        allocation = max(4096, ((info.st_size+4095)//4096)*4096) if stat.S_ISREG(info.st_mode) else 0
        for parent in relative.parents:
            summary = trees.setdefault(parent.as_posix(), dict(allocation_bytes=0, entries=0))
            summary['entries'] += 1
            summary['allocation_bytes'] += allocation
        if stat.S_ISDIR(info.st_mode):
            continue
        name = path.relative_to(root).as_posix()
        if stat.S_ISLNK(info.st_mode):
            if links.get(name) != os.readlink(path):
                raise ContractError('Undeclared or changed published rootfs link')
            observed_links[name] = links[name]
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ContractError('Publication has a linked or nonregular member')
        files[str(path.relative_to(root))] = legacy._sha(path)
    if observed_links != links:
        raise ContractError('Published rootfs link inventory incomplete')
    trees.pop('.', None)  # The release root will acquire index/release metadata next.
    data.update(files=files, rootfs_symlinks=links, trees=trees,
                recipe=recipe.to_dict(), static_config=inputs['static_config'])
    index_sha = legacy._write(root/'verified.json', data, limit=legacy.VERIFIED_INDEX_LIMIT)
    legacy._write(root/'release.json', dict(schema=SCHEMA, root=str(root), task_id=recipe.task_id,
        adapter=inputs['adapter'], verified_sha256=index_sha,
        storage_identity=[root.stat().st_dev, root.stat().st_ino],
        publisher_userns=os.stat('/proc/self/ns/user').st_ino,
        installation_kind='independent-complete-controller-source-copy',
        interpreter=dict(path=str(Path(sys.executable).resolve()),
                         sha256=legacy._sha(Path(sys.executable).resolve())),
        qualification_passed=False))


def _native_c3_runtime(config):
    value = config.get('runtime')
    if isinstance(value, dict) and set(value) == {'directory', 'manifest_sha256'}:
        from .c3_native_backend import runtime_type_for
        return runtime_type_for(config['task_id'])(Path(value['directory']), value['manifest_sha256'])
    return None


def launch(descriptor, argv, *, writable):
    """Reuse the existing readonly namespace and exact-PID cancellation logic."""
    return legacy.launch(descriptor, argv, writable=writable)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('publish')
    p.add_argument('--adapter', required=True); p.add_argument('--config', required=True)
    p.add_argument('--destination', required=True)
    p = commands.add_parser('_finish'); p.add_argument('root')
    p = commands.add_parser('launch')
    p.add_argument('--release', required=True); p.add_argument('--sha256', required=True)
    p.add_argument('--writable', action='append', default=[])
    p.add_argument('argv', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command == 'publish':
        print(json.dumps(publish(args.adapter, json.loads(Path(args.config).read_bytes()), args.destination)))
    elif args.command == '_finish':
        _finish(legacy._plain(args.root))
    else:
        argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
        if not argv:
            parser.error('launch requires a trusted controller command')
        raise SystemExit(launch(dict(path=args.release, sha256=args.sha256), argv, writable=args.writable))


if __name__ == '__main__':
    sys.modules['caesrbench.harbor.published_release'] = sys.modules[__name__]
    main()
