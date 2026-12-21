"""Trusted explicit artifact acceptance, independent of Harbor's later collection.

The controller must quiesce writers before snapshotting. This module never runs
submitted programs. A receipt is issued only for validated snapshot bytes before
the original deadline; it is not an online-mode termination protocol.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
from typing import Callable

from .adapters import ValidationResult
from .budgets import Deadline
from .schema import ContractError, FileIdentity, canonical_bytes, digest, positive


class AcceptanceError(ContractError):
    pass


class CandidateSubmissionError(AcceptanceError):
    """Known original task cap/structure rejection on an initial stopped snapshot.

    Identity drift, deadlines, controller capacity and post-validation changes
    must never use this subtype to authorize writer recovery.
    """


class TransferProtectionError(AcceptanceError):
    """Controller capacity failure, never a task-invalid/zero-score verdict."""


@dataclass(frozen=True)
class TransferProtection:
    """Optional controller limits, separate from the task's application limits.

    None explicitly means this helper does not enforce that protection. The
    caller must supply measured controller quotas before declaring runtime ready.
    Metadata is charged as UTF-8 path bytes plus 256 bytes per entry; this is a
    transport accounting unit, not an estimate of Python heap consumption.
    """
    max_bytes: int | None = None
    max_entries: int | None = None
    max_metadata_bytes: int | None = None

    def __post_init__(self):
        for name in ('max_bytes', 'max_entries', 'max_metadata_bytes'):
            positive(getattr(self, name), name, integer=True, nullable=True)

    def to_dict(self):
        return {name: getattr(self, name) for name in
                ('max_bytes', 'max_entries', 'max_metadata_bytes')}


@dataclass(frozen=True)
class AcceptedArtifact:
    directory: Path
    receipt_sha256: str

    def verify(self) -> dict:
        import json
        receipt_path = self.directory / 'acceptance.json'
        FileIdentity('acceptance.json', self.receipt_sha256).verify(self.directory)
        receipt = json.loads(receipt_path.read_text())
        artifact = self.directory / 'artifact'
        expected = {row['path']: row['sha256'] for row in receipt['files']}
        metadata = {}
        observed = _walk(artifact, max_bytes=receipt['limits']['max_bytes'],
                         max_entries=receipt['limits']['max_entries'], metadata=metadata,
                         protection=TransferProtection(**receipt.get('transfer_protection', {})))
        if observed != expected or digest(observed) != receipt['inventory_sha256'] or metadata != receipt['entry_metadata']:
            raise AcceptanceError('Accepted bytes changed after freeze')
        return receipt


def _open_directory(source: Path):
    # O_NOFOLLOW on only the final component does not protect mutable ancestors.
    absolute = Path(os.path.abspath(source))
    fd = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in absolute.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _walk(source: Path, *, max_bytes: int | None, max_entries: int | None,
          destination: Path | None = None, metadata: dict | None = None,
          check_active: Callable[[], None] | None = None,
          protection: TransferProtection | None = None, _candidate_rejection: bool = False):
    """Traverse pinned descriptors; never follow links or open a device/FIFO."""
    positive(max_bytes, 'max_bytes', integer=True, nullable=True)
    positive(max_entries, 'max_entries', integer=True, nullable=True)
    protection = protection or TransferProtection()
    if not isinstance(protection, TransferProtection):
        raise ContractError('Explicit TransferProtection required')
    if any(p.is_symlink() for p in [source, *source.parents]):
        raise AcceptanceError('Linked submission root or ancestor')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    total = entries = metadata_bytes = 0
    files = {}
    root_fd = _open_directory(source)

    def reject_candidate(message):
        raise (CandidateSubmissionError if _candidate_rejection else AcceptanceError)(message)

    def walk(fd, prefix):
        nonlocal total, entries, metadata_bytes
        # Stream entries: an explicitly uncapped file count must not require an
        # unbounded per-directory name list before deadline/protection checks.
        with os.scandir(fd) as listing:
            for item in listing:
                name = item.name
                if check_active:
                    check_active()
                relative = f'{prefix}/{name}' if prefix else name
                # Also enforce the portable package path grammar.
                from .schema import relative_path
                try:relative_path(relative)
                except ContractError:reject_candidate('Submission contains an invalid path entry')
                entries += 1
                metadata_bytes += len(relative.encode('utf-8')) + 256
                if protection.max_entries is not None and entries > protection.max_entries:
                    raise TransferProtectionError('Controller transfer entry protection exceeded')
                if protection.max_metadata_bytes is not None and metadata_bytes > protection.max_metadata_bytes:
                    raise TransferProtectionError('Controller transfer metadata protection exceeded')
                if max_entries is not None and entries > max_entries:
                    reject_candidate('Submission entry limit exceeded')
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    child = os.open(name, flags | os.O_DIRECTORY, dir_fd=fd)
                    try:
                        if destination:
                            (destination / relative).mkdir()
                        if metadata is not None:
                            metadata[relative] = {'kind': 'directory'}
                        walk(child, relative)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    child = os.open(name, flags, dir_fd=fd)
                    with os.fdopen(child, 'rb') as stream:
                        start = os.fstat(stream.fileno())
                        if not stat.S_ISREG(start.st_mode) or start.st_nlink != 1:
                            raise AcceptanceError('Submission file changed type')
                        if (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=(
                                start.st_dev,start.st_ino,start.st_size,start.st_mtime_ns,start.st_ctime_ns):
                            raise AcceptanceError('Submission changed before snapshot read')
                        if protection.max_bytes is not None and total + start.st_size > protection.max_bytes:
                            raise TransferProtectionError('Controller transfer byte protection exceeded')
                        if max_bytes is not None and total + start.st_size > max_bytes:
                            reject_candidate('Submission byte limit exceeded')
                        h = hashlib.sha256()
                        out = (destination / relative).open('xb') if destination else None
                        try:
                            count = 0
                            while chunk := stream.read(1024 * 1024):
                                if check_active:
                                    check_active()
                                count += len(chunk)
                                total += len(chunk)
                                if protection.max_bytes is not None and total > protection.max_bytes:
                                    raise TransferProtectionError('Controller transfer byte protection exceeded')
                                if max_bytes is not None and total > max_bytes:
                                    raise AcceptanceError('Submission byte limit exceeded')
                                h.update(chunk)
                                if out:
                                    out.write(chunk)
                            end = os.fstat(stream.fileno())
                            if (start.st_ino, start.st_size, start.st_mtime_ns, start.st_ctime_ns) != (end.st_ino, end.st_size, end.st_mtime_ns, end.st_ctime_ns) or count != start.st_size:
                                raise AcceptanceError('Submission changed during snapshot')
                        finally:
                            if out:
                                out.close()
                        if destination:
                            (destination / relative).chmod(0o444 | (start.st_mode & 0o111))
                        files[relative] = h.hexdigest()
                        if metadata is not None:
                            metadata[relative] = {'kind': 'file', 'executable_bits': start.st_mode & 0o111}
                else:
                    reject_candidate('Submission contains link or nonregular entry')
    try:
        walk(root_fd, '')
    finally:
        os.close(root_fd)
    return files


def inventory(source: Path, *, max_bytes: int | None, max_entries: int | None,
              protection: TransferProtection | None = None) -> dict[str, str]:
    return _walk(Path(source), max_bytes=max_bytes, max_entries=max_entries, protection=protection)


def accept_artifact(source: Path, destination: Path, *, task_id: str,
                    profile_sha256: str, deadline: Deadline,
                    stop_writers: Callable[[], bool], validator: Callable[[Path], ValidationResult],
                    max_bytes: int | None, max_entries: int | None,
                    protection: TransferProtection | None = None,
                    binding_sha256: str | None = None,
                    clock: Callable[[], float] = time.monotonic,
                    wall_clock: Callable[[], float] = time.time) -> AcceptedArtifact:
    """Explicit submit only. Failed validation creates no acceptance receipt.

    destination's parent is a trusted controller-owned directory. The caller
    serializes acceptance requests for a trial; existing destinations are never
    replaced. Original guest bytes are not authoritative after acceptance.
    A runtime supervisor must enforce cancellation of a hung synchronous validator;
    this helper checks deadlines during copies and refuses late acceptance.
    max_bytes/max_entries are required arguments: explicit None means no task
    application cap, never unknown. Unknown catalog values must not be passed as
    None without checking their documented semantics. Transfer protection failures
    are controller failures; they do not invalidate a candidate or award zero.
    """
    import re
    if not re.fullmatch(r'D[1-9]\.[1-5]', task_id) or not re.fullmatch('[0-9a-f]{64}', profile_sha256):
        raise AcceptanceError('Invalid task/profile identity')
    if binding_sha256 is not None and (not isinstance(binding_sha256, str) or not re.fullmatch('[0-9a-f]{64}', binding_sha256)):
        raise AcceptanceError('Invalid runtime binding identity')
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise AcceptanceError('Submission already accepted or destination occupied')
    if deadline.remaining(now=clock()) <= 0:
        raise AcceptanceError('Development deadline expired')
    if stop_writers() is not True:
        raise AcceptanceError('Writer cleanup is not confirmed')
    if deadline.remaining(now=clock()) <= 0:
        raise AcceptanceError('Deadline expired while stopping writers')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in [destination.parent, *destination.parent.parents]):
        raise AcceptanceError('Acceptance store must not have linked ancestors')
    if destination.resolve().is_relative_to(source.resolve()) or source.resolve().is_relative_to(destination.resolve()):
        raise AcceptanceError('Submission and acceptance store overlap')
    temporary = Path(tempfile.mkdtemp(prefix='.accept-', dir=destination.parent))
    try:
        snapshot = temporary / 'artifact'
        snapshot.mkdir()
        def check_active():
            if deadline.remaining(now=clock()) <= 0:
                raise AcceptanceError('Development deadline expired during snapshot')
        metadata = {}
        files = _walk(source, max_bytes=max_bytes, max_entries=max_entries, destination=snapshot,
                      metadata=metadata, check_active=check_active, protection=protection,
                      _candidate_rejection=True)
        validation = validator(snapshot)
        if not isinstance(validation, ValidationResult) or validation.valid is not True:
            raise AcceptanceError('Task rejected submission snapshot')
        if {f.path: f.sha256 for f in validation.files} != files or len(validation.files) != len(files):
            raise AcceptanceError('Validation did not bind exactly the frozen inventory')
        # Validators are trusted, but their result must bind the bytes remaining.
        if deadline.remaining(now=clock()) <= 0:
            raise AcceptanceError('Submission validation finished after deadline')
        after_metadata = {}
        if _walk(snapshot, max_bytes=max_bytes, max_entries=max_entries, metadata=after_metadata,
                 check_active=check_active, protection=protection) != files or after_metadata != metadata:
            raise AcceptanceError('Snapshot changed during validation')
        accepted_at = clock()
        if deadline.remaining(now=accepted_at) <= 0:
            raise AcceptanceError('Submission validation finished after deadline')
        receipt = {'schema_version': 'harbor-artifact-acceptance-v0.1', 'task_id': task_id,
                   'profile_sha256': profile_sha256, 'accepted_monotonic': accepted_at,
                   'binding_sha256': binding_sha256,
                   'deadline_monotonic': deadline.end,
                   'accepted_utc': datetime.fromtimestamp(wall_clock(), timezone.utc).isoformat(),
                   'writer_cleanup_confirmed': True,
                   'files': [{'path': p, 'sha256': sha} for p, sha in sorted(files.items())],
                   'inventory_sha256': digest(files), 'entry_metadata': metadata,
                   'limits': {'max_bytes': max_bytes, 'max_entries': max_entries},
                   'limit_semantics': {'null': 'not_enforced', 'unknown': 'not_accepted'},
                   'transfer_protection': (protection or TransferProtection()).to_dict()}
        receipt_bytes = canonical_bytes(receipt) + b'\n'
        (temporary / 'acceptance.json').write_bytes(receipt_bytes)
        (temporary / 'acceptance.json').chmod(0o444)
        # Recheck after writing metadata; no post-deadline acceptance is issued.
        if deadline.remaining(now=clock()) <= 0:
            raise AcceptanceError('Deadline expired before acceptance publication')
        if destination.exists():
            raise AcceptanceError('Duplicate acceptance publication')
        temporary.rename(destination)
        return AcceptedArtifact(destination, hashlib.sha256(receipt_bytes).hexdigest())
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
