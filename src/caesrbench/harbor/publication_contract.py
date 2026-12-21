"""Version 1 maintainer adapter contract for fixed, reusable task publications.

Adapters describe/relocate/validate static inputs only. They must never allocate
resources, call a model, or cache acceptance, deadlines or other run state.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import posixpath
import re
from typing import Protocol

from .schema import ContractError, relative_path

VERSION = 'harbor-publication-recipe-v1'
# Shared pure validators are enrolled by the core; dimensions need not repeat
# these names in each recipe. Their results still require publication-time proof.
SHARED_CACHE_NAMES = frozenset({
    'd54-controller', 'shared.runtime-bundle-v1', 'shared.development-runtime-v1',
    'shared.ordinary-runtime-v1', 'shared.d5-runtime-v1', 'shared.c3-payload-v1',
    'shared.c3-native-runtime-v1', 'shared.c3-policy-runtime-v1', 'shared.c3-variant-runtime-v1',
    'shared.development-dependencies-v1', 'shared.scoring-dependencies-v1',
    'shared.c2-numerical-files-v1', 'shared.c3-numerical-files-v1', 'shared.c3-numpy-files-v1',
    'shared.c3-context-v1', 'shared.c2-public-v1',
    'shared.d52-numerical-files-v1',
    'shared.d62-sealed-v1', 'shared.d65-sealed-v1',
})
# These belong to a new run, even when a caller reuses the same task version.
DYNAMIC_KEYS = frozenset({
    'published_release', 'harness', 'model', 'route', 'credential_file', 'api_key',
    'token', 'authorization', 'admission', 'controls', 'scheduling', 'destination',
    'run_id', 'creation_ledger', 'deadline', 'accepted', 'development', 'released',
    'submission', 'capture', 'result', 'job_sha256', 'factory_sha256', 'frozen', 'launch', 'approval',
})


def _names(values, label):
    if (type(values) is not tuple or any(type(v) is not str or not v for v in values)
            or len(set(values)) != len(values)):
        raise ContractError('Explicit unique '+label+' required')


@dataclass(frozen=True)
class StaticSource:
    """One source directory; files=None explicitly selects its entire tree.

    Use an exact member tuple for task packages. For a standalone metadata file,
    select its parent directory and name only that file. Paths are maintainer
    inputs, never inferred from a user's cache or from an agent submission.
    """
    name: str
    root: str
    files: tuple[str, ...] | None
    rootfs_symlinks: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if (type(self.name) is not str or not re.fullmatch(r'[a-z][a-z0-9_-]*', self.name)
                or self.name == 'controller'):
            raise ContractError('Unique named static source required; controller is reserved')
        if (type(self.root) is not str or not Path(self.root).is_absolute()
                or '..' in Path(self.root).parts):
            raise ContractError('Absolute static source root required')
        if self.files is not None:
            _names(self.files, 'static source members')
            for name in self.files:
                relative_path(name)
        if type(self.rootfs_symlinks) is not tuple:
            raise ContractError('Explicit rootfs link pairs required')
        if self.rootfs_symlinks:
            if self.files is None or any(type(row) is not tuple or len(row) != 2
                    or any(type(v) is not str for v in row) for row in self.rootfs_symlinks):
                raise ContractError('Rootfs links require explicit regular members and link pairs')
            links = dict(self.rootfs_symlinks)
            if len(links) != len(self.rootfs_symlinks):
                raise ContractError('Duplicate rootfs link')
            files = {p.removeprefix('rootfs/') for p in self.files if p.startswith('rootfs/')}
            for name in links:
                relative_path(name)
                if name in files or not links[name] or '\x00' in links[name]:
                    raise ContractError('Invalid rootfs link')
            for name in files | set(links):
                if any(p.as_posix() in links for p in Path(name).parents):
                    raise ContractError('Rootfs member descends through a link')
            for name in links:
                current = name
                seen = set()
                for _ in range(40):
                    relative_path(current)
                    if current in seen:
                        raise ContractError('Cyclic rootfs link')
                    seen.add(current)
                    parts = current.split('/')
                    for index in range(len(parts)):
                        prefix = '/'.join(parts[:index+1])
                        if prefix in links:
                            target = links[prefix]
                            target = target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(prefix), target)
                            current = posixpath.normpath(posixpath.join(target, *parts[index+1:]))
                            break
                    else:
                        if current not in files and not any(p.startswith(current+'/') for p in files | set(links)):
                            raise ContractError('Unresolved rootfs link')
                        break
                else:
                    raise ContractError('Rootfs link depth exceeded')


@dataclass(frozen=True)
class PublicationRecipe:
    task_id: str
    sources: tuple[StaticSource, ...]
    static_keys: tuple[str, ...]
    cache_names: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.task_id) is not str or not re.fullmatch(r'[A-Za-z0-9_.-]+', self.task_id):
            raise ContractError('Exact publication task identity required')
        if (type(self.sources) is not tuple or not self.sources
                or any(type(s) is not StaticSource for s in self.sources)
                or len({s.name for s in self.sources}) != len(self.sources)):
            raise ContractError('Explicit unique static sources required')
        _names(self.static_keys, 'static configuration keys')
        _names(self.cache_names, 'static verifier names')
        if not self.static_keys or set(self.static_keys) & DYNAMIC_KEYS:
            raise ContractError('Run state must not be published as static configuration')

    def to_dict(self):
        value = asdict(self)
        value['schema'] = VERSION
        return value

    @classmethod
    def from_dict(cls, value):
        if (type(value) is not dict or set(value) != {
                'schema', 'task_id', 'sources', 'static_keys', 'cache_names'}
                or value['schema'] != VERSION):
            raise ContractError('Exact publication recipe schema required')
        try:
            sources = tuple(StaticSource(s['name'], s['root'],
                None if s['files'] is None else tuple(s['files']),
                tuple(tuple(row) for row in s.get('rootfs_symlinks', ()))) for s in value['sources']
                if type(s) is dict and set(s) in ({'name', 'root', 'files'},
                    {'name', 'root', 'files', 'rootfs_symlinks'}))
            if len(sources) != len(value['sources']):
                raise ValueError('Malformed source')
            return cls(value['task_id'], sources, tuple(value['static_keys']), tuple(value['cache_names']))
        except (KeyError, TypeError, ValueError) as exc:
            raise ContractError('Malformed publication recipe') from exc


class PublicationAdapter(Protocol):
    def describe(self, config: dict) -> PublicationRecipe:
        """Read existing pinned metadata and declare exact static sources."""

    def relocate(self, static_config: dict, roots: dict[str, str]) -> dict:
        """Rebind copied paths/sidecars; roots includes the copied controller.

        Only independent destination copies may be changed. Return the same
        static top-level keys. Embedded base-runtime paths/receipts must also be
        rebound when needed; scientific bytes and source files stay unchanged.
        """

    def validate_static(self, static_config: dict) -> None:
        """Run original complete static validators, with no run/harness state.

        A successful return means validation succeeded; raise on failure. Wrap
        only pure static verifiers in verification.published_result with a
        cache name declared in the recipe and an exact path/identity key.
        """
