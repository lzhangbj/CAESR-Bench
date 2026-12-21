"""Private local controller archive; never mount this tree into agent sandboxes.

The archive root and its ancestors must be trusted, controller-owned storage.
No agent paths are opened: collected submissions enter as bounded byte mappings.
Read-only snapshots prevent accidents, not writes by the owning user/root.
One controller owns a run; concurrent processes and reopening runs are unsupported.
Local fsync is not an independent backup or a guarantee of volume persistence.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping
from typing import Callable


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode()


def _parts(name: str) -> list[str]:
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise ValueError("invalid relative submission path")
    if len(name.encode("utf-8")) > 1024:
        raise ValueError("submission path exceeds byte limit")
    parts = name.split("/")
    if len(parts) > 32 or any(p in ("", ".", "..") for p in parts):
        raise ValueError("submission paths must be normalized and relative")
    return parts


def _directory(path: Path, *, create: bool = False) -> int:
    """Open every component without following symlinks."""
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.absolute().parts[1:]:
            if part in (".", ".."):
                raise ValueError("archive paths cannot contain dot components")
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _write(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    parent = _directory(path.parent)
    try:
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     mode, dir_fd=parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(parent)
    finally:
        os.close(parent)


class LocalArchive:
    """Incremental traces, immutable submission snapshots, separate private results.

    ``secrets`` performs exact string redaction recursively, including mapping
    keys. It is not a detector of unknown, encoded or transformed credentials.
    Submission bytes are preserved exactly and must never be auto-published.
    """

    def __init__(self, root: Path, *, run_id: str | None = None,
                 config: Mapping | None = None, secrets: tuple[str, ...] = (),
                 max_trace_bytes: int = 65536, max_submission_bytes: int = 10485760,
                 max_files: int = 1024, max_agent_audit_bytes: int | None = 64*1024*1024,
                 bound_results_to_trace: bool = True):
        for value in (max_trace_bytes, max_submission_bytes):
            if type(value) is not int or value <= 0:
                raise ValueError("archive limits must be positive integers")
        if max_files is not None and (type(max_files) is not int or max_files<=0):
            raise ValueError('archive file limit must be positive or None')
        if max_agent_audit_bytes is not None and (type(max_agent_audit_bytes) is not int or max_agent_audit_bytes<=0):
            raise ValueError('archive audit limit must be positive or None')
        if type(bound_results_to_trace) is not bool:raise ValueError('result bound flag must be boolean')
        self.bound_results_to_trace=bound_results_to_trace
        if max_trace_bytes < 256:
            raise ValueError("trace limit must be at least 256 bytes")
        if any(not isinstance(secret, str) or not secret for secret in secrets):
            raise ValueError("redaction secrets must be nonempty strings")
        self.secrets = tuple(sorted(secrets, key=len, reverse=True))
        self.max_trace_bytes = max_trace_bytes
        self.max_submission_bytes = max_submission_bytes
        self.max_agent_audit_bytes = max_agent_audit_bytes
        self.max_files = max_files
        self.run_id = uuid.uuid4().hex if run_id is None else run_id
        if not isinstance(self.run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.run_id):
            raise ValueError("invalid run id")
        self.path = Path(root).absolute() / "evaluations" / self.run_id
        config_bytes = _json(self._redact(dict(config or {})))
        if len(config_bytes) > max_trace_bytes:
            raise ValueError("configuration exceeds record byte limit")
        parent = _directory(self.path.parent, create=True)
        try:
            os.mkdir(self.run_id, 0o700, dir_fd=parent)
            os.fsync(parent)
        finally:
            os.close(parent)
        for name in ("traces", "submission", "results"):
            fd = _directory(self.path / name, create=True)
            os.close(fd)
        _write(self.path / "config.json", config_bytes)
        _write(self.path / "traces" / "events.jsonl", b"")
        self._lock = threading.RLock()
        self._latest: dict | None = None
        self._frozen = False

    def _redact(self, value):
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[REDACTED]")
            return value
        if isinstance(value, Mapping):
            if any(not isinstance(key, str) for key in value):
                raise ValueError("archive object keys must be strings")
            result = {}
            for key, item in value.items():
                new_key = self._redact(key)
                if new_key in result:
                    raise ValueError("redaction causes duplicate object keys")
                result[new_key] = self._redact(item)
            return result
        if isinstance(value, (tuple, list)):
            return [self._redact(item) for item in value]
        return value

    def append_event(self, event: Mapping) -> dict:
        """Append one durable bounded JSONL record; oversized records are marked."""
        with self._lock:
            record = self._redact(dict(event))
            data = _json(record)
            if len(data) + 1 > self.max_trace_bytes:
                record = {"truncated": True, "original_bytes": len(data)}
                # Prefix is diagnostic text, never a partial JSONL record.
                preview = data[:self.max_trace_bytes].decode("ascii")
                while True:
                    record["preview"] = preview
                    data = _json(record)
                    if len(data) + 1 <= self.max_trace_bytes:
                        break
                    preview = preview[:len(preview) // 2]
            parent = _directory(self.path / "traces")
            try:
                fd = os.open("events.jsonl", os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=parent)
                with os.fdopen(fd, "ab") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError("trace must be a regular, non-hardlinked file")
                    stream.write(data + b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(parent)
            return record

    def publish_submission(self, files: Mapping[str, bytes], *,
                           deadline: float | None = None,
                           clock: Callable[[], float] = time.monotonic) -> dict:
        """Collect bytes, selecting a snapshot only strictly before ``deadline``.

        A late or interrupted write can leave an unselected snapshot directory.
        It is not a valid fallback: only ``freeze`` records the final selection.
        Such orphans are retained for trusted inspection, never auto-recovered.
        """
        def check_deadline():
            if deadline is not None:
                if type(deadline) not in (int, float) or not math.isfinite(deadline):
                    raise ValueError("deadline must be a finite monotonic timestamp")
                now = clock()
                if type(now) not in (int, float) or not math.isfinite(now):
                    raise ValueError("clock must return a finite monotonic timestamp")
                if now >= deadline:
                    raise TimeoutError("submission publication deadline expired")

        check_deadline()
        with self._lock:
            check_deadline()
            if self._frozen:
                raise ValueError("submission is frozen")
            if not files or (self.max_files is not None and len(files) > self.max_files):
                raise ValueError("invalid submission file count")
            captured = dict(files)
            total = 0
            for name, data in captured.items():
                _parts(name)
                if type(data) is not bytes:
                    raise ValueError("submission payloads must be bytes")
                total += len(data)
                if total > self.max_submission_bytes:
                    raise ValueError("submission exceeds byte limit")
            for name in captured:
                parts = _parts(name)
                if any("/".join(parts[:i]) in captured for i in range(1, len(parts))):
                    raise ValueError("submission file/directory path collision")
            entries = [{"path": name, "size_bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest()}
                       for name, data in sorted(captured.items())]
            manifest = {"files": entries, "total_bytes": total}
            digest = hashlib.sha256(_json(manifest)).hexdigest()
            snapshot = self.path / "submission" / digest
            parent = _directory(snapshot.parent)
            try:
                os.mkdir(digest, 0o700, dir_fd=parent)
                os.fsync(parent)
            finally:
                os.close(parent)
            for name, data in sorted(captured.items()):
                target = snapshot / "files" / name
                fd = _directory(target.parent, create=True)
                os.close(fd)
                _write(target, data, mode=0o400)
            _write(snapshot / "manifest.json", _json(manifest), mode=0o400)
            for directory, _, _ in os.walk(snapshot, topdown=False):
                fd = _directory(Path(directory))
                try:
                    os.fchmod(fd, 0o500)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            check_deadline()
            self._latest = {"digest": digest, "path": str(snapshot), **manifest}
            return json.loads(_json(self._latest))

    def select_directory(self, path: Path) -> dict:
        """Select a stopped, streamed snapshot already inside this private archive.

        Unlike publish_submission this never materializes an entire package in
        memory. Only the trusted collector may create this directory, after guest
        cleanup; descriptors and hashes detect links/mutation, not live writers.
        """
        from caesrbench.runtime.artifact_transport import snapshot
        path = Path(path).absolute()
        if not path.is_relative_to(self.path) or path == self.path:
            raise ValueError('directory must be a collected snapshot inside this archive')
        with self._lock:
            if self._frozen:
                raise ValueError('archive already frozen')
            manifest = snapshot(path)
            size = sum(item['bytes'] for item in manifest.values())
            if (self.max_files is not None and len(manifest) > self.max_files) or size > self.max_submission_bytes:
                raise ValueError('directory submission exceeds archive bounds')
            for name in manifest:
                file = path / name
                with file.open('rb') as handle:
                    os.fsync(handle.fileno())
                file.chmod(0o400)
            # Permissions prevent accidental writes; hash rechecks at transfer
            # remain necessary because the owning controller can change modes.
            self._latest = {'directory': str(path.relative_to(self.path)),
                'manifest': manifest, 'total_bytes': size,
                'digest': hashlib.sha256(_json(manifest)).hexdigest()}
            return json.loads(_json(self._latest))

    def freeze(self) -> dict | None:
        """Persist the final selection once; idempotent within this controller."""
        with self._lock:
            if not self._frozen:
                _write(self.path / "submission" / "frozen.json", _json(self._latest), mode=0o400)
                self._frozen = True
            return json.loads(_json(self._latest))

    def write_results(self, results: Mapping) -> Path:
        """Store private final results exactly once, after freezing submission.

        ``agent_audit`` (including image payloads and compacted conversations)
        is stored without truncation in private ``results/agent_audit.json``.
        The results record replaces it with a relative path, byte count and hash
        of the redacted audit. By default other result fields retain the trace
        cap; D1.1 disables incidental final-result/audit caps explicitly. Actual
        controller storage/memory failures remain infrastructure failures.
        Configured limits and JSON validity are checked before publishing files.
        A filesystem interruption may leave an unreferenced audit; results.json
        is written last and is the publication marker. Inputs are never mutated.
        """
        with self._lock:
            if not self._frozen:
                raise ValueError("freeze submission before saving results")
            record = self._redact(dict(results))
            audit_data = None
            if "agent_audit" in record:
                audit_data = _json(record["agent_audit"])
                if self.max_agent_audit_bytes is not None and len(audit_data) > self.max_agent_audit_bytes:
                    raise ValueError("agent audit exceeds byte limit")
                record["agent_audit"] = {
                    "kind": "private_json_reference",
                    "path": "results/agent_audit.json",
                    "size_bytes": len(audit_data),
                    "sha256": hashlib.sha256(audit_data).hexdigest(),
                }
            data = _json(record)
            if self.bound_results_to_trace and len(data) > self.max_trace_bytes:
                raise ValueError("results exceed record byte limit")
            path = self.path / "results" / "results.json"
            # One owning controller; this is an early duplicate/symlink guard,
            # not a substitute for O_EXCL|O_NOFOLLOW in each actual write.
            if os.path.lexists(path):
                raise FileExistsError(path)
            if audit_data is not None:
                _write(self.path / "results" / "agent_audit.json", audit_data, mode=0o400)
            _write(path, data, mode=0o400)
            return path
