"""Operation-local byte verification for a fixed trusted installation.

Only explicitly inventoried installation members participate. Each operation
hashes each member before reuse; reuse requires unchanged file and ancestor
identity. Agent submissions, generated outputs and receipts never enter this
context. This is a controller filesystem check, not proof of guest immutability.
"""
from contextvars import ContextVar
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import time

from .schema import ContractError

_current = ContextVar('harbor_installation_verification', default=None)


def current_verification():
    return _current.get()


def _fingerprint(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
            value.st_ctime_ns, value.st_mode, value.st_nlink)


class InstallationVerification:
    """Bounded, fail-closed memo for one complete operation and exact root.

    ContextVar scopes concurrent controllers independently. An inherited child
    context becomes unusable after exit; no successful bytes survive reentry.
    Changes fail even if the new file would have the same digest. Callers must
    create a new operation to establish a new installation snapshot.
    """
    def __init__(self, root, identities):
        self.root = Path(root).absolute()
        self.identities = frozenset(identities)
        self._files = {}
        self._directories = {}
        self._paths = {}
        self._active = False
        self._batch_directories = None
        self._ancestors_by_parent = {}
        self.hash_checks = 0
        self.reuse_checks = 0

    def __enter__(self):
        if self._active:
            raise ContractError('Installation verification context already active')
        self._files.clear(); self._directories.clear(); self._paths.clear(); self._ancestors_by_parent.clear()
        self.hash_checks = self.reuse_checks = 0
        self._active = True
        self._token = _current.set(self)
        return self

    def __exit__(self, *exc):
        self._active = False
        _current.reset(self._token)
        self._files.clear(); self._directories.clear(); self._paths.clear(); self._ancestors_by_parent.clear()

    def _directory(self, parent):
        info = os.lstat(parent)
        if not stat.S_ISDIR(info.st_mode):
            raise ContractError('Symlink or non-directory in installation: '+str(parent))
        identity = (info.st_dev, info.st_ino, info.st_mode)
        previous = self._directories.setdefault(parent, identity)
        if identity != previous:
            raise ContractError('Installation ancestor changed: '+str(parent))

    def _ancestors(self, file):
        parent = file.parent
        ancestors = self._ancestors_by_parent.get(parent)
        if ancestors is None:
            ancestors = (parent, *parent.parents)
            self._ancestors_by_parent[parent] = ancestors
        checked = self._batch_directories
        for parent in ancestors:
            if checked is None or parent not in checked:
                self._directory(parent)
                if checked is not None: checked.add(parent)

    @contextmanager
    def batch(self):
        """Synchronous only: verify every ancestor again before returning.

        There is no await or caller callback between entry and the final check.
        A directory snapshot cannot cross allocation/activity boundaries.
        """
        if self._batch_directories is not None:
            raise ContractError('Nested installation verification batch')
        self._batch_directories = set()
        try:
            yield
        finally:
            checked = self._batch_directories
            self._batch_directories = None
            for parent in checked: self._directory(parent)

    def verify(self, identity, root):
        if not self._active or Path(root) != self.root or identity not in self.identities:
            return False
        file = self._paths.get(identity)
        if file is None:
            file = self.root / identity.path
            self._paths[identity] = file
        self._ancestors(file)
        info = os.lstat(file)
        if not stat.S_ISREG(info.st_mode):
            raise ContractError('Installation file is not regular: '+identity.path)
        before = _fingerprint(info)
        previous = self._files.get(identity)
        if previous is not None:
            if before != previous:
                raise ContractError('Verified installation changed: '+identity.path)
            # Linux filesystems can expose coarse ctime (4 ms on the test
            # host). Same-tick writes + restored mtime must still be hashed.
            # Future timestamps/clock reversal also take this safe path.
            if time.time_ns() - info.st_ctime_ns < 1_000_000_000:
                identity._verify_bytes(self.root)
                if _fingerprint(os.lstat(file)) != before:
                    raise ContractError('Installation changed during byte verification: '+identity.path)
                self.hash_checks += 1
            self.reuse_checks += 1
            return True
        identity._verify_bytes(self.root)
        self._ancestors(file)
        if _fingerprint(os.lstat(file)) != before:
            raise ContractError('Installation changed during byte verification: '+identity.path)
        self._files[identity] = before
        self.hash_checks += 1
        return True


def installation_verification(binding, root):
    return InstallationVerification(root, (binding.selector, binding.release_manifest,
        *binding.public_files, *binding.private_files, *(binding.runtime_files or ())))


def verify_files(identities, root):
    """Batch only synchronous installation checks; all other files hash normally."""
    context = current_verification()
    if context is not None and context._active and Path(root) == context.root:
        with context.batch():
            for identity in identities: identity.verify(root)
    else:
        for identity in identities: identity.verify(root)


def _publication():
    """Optional controller hooks; never import them into closed guest payloads."""
    import sys
    active = [getattr(sys.modules.get(name), '_active', None) for name in (
        'caesrbench.harbor.published_release', 'caesrbench.harbor.d54_published_release')]
    active = [value for value in active if value is not None]
    if len(active) > 1:
        raise ContractError('Cannot mix shared and legacy publication contexts')
    return active[0] if active else None


def published_result(name, key, compute):
    """Reuse an explicitly registered static verifier in a guarded publication."""
    publication = _publication()
    return compute() if publication is None else publication.result(name, key, compute)


def published_file(identity, root):
    publication = _publication()
    return publication is not None and publication.file(identity, root)


def shared_static_result(name, key, compute):
    """New shared-only static hooks leave the historical D54 protocol alone."""
    import sys
    publication = getattr(sys.modules.get('caesrbench.harbor.published_release'), '_active', None)
    if publication is None:
        return compute()
    _publication()
    return publication.result(name, key, compute)


def published_directory_usage(directory):
    """Publication-time allocation/entry counts for static capacity arithmetic."""
    import sys
    publication = getattr(sys.modules.get('caesrbench.harbor.published_release'), '_active', None)
    directory = Path(directory)
    if publication is None or publication.collecting or not directory.is_relative_to(publication.root):
        return None
    _publication()
    if '..' in directory.parts:
        raise ContractError('Canonical published capacity path required')
    publication.check()
    row = publication.data.get('trees', {}).get(directory.relative_to(publication.root).as_posix())
    if row is None:
        raise ContractError('Published directory counts missing; publish a new version')
    return dict(row)


def published_full_verification(name, key, full, verify):
    """Shared runtime proof: publish fully once, reuse for full/metadata calls.

    Old/unpublished/outside-root verification retains its original `full` mode.
    No time, allocation, acceptance or deployment check belongs in this helper.
    """
    import sys
    publication = getattr(sys.modules.get('caesrbench.harbor.published_release'), '_active', None)
    if publication is None or not Path(key[0]).is_relative_to(publication.root):
        return verify(full)
    _publication()  # Reject accidental shared/legacy context mixing as other hooks do.
    return publication.result(name, key, lambda: verify(True))
