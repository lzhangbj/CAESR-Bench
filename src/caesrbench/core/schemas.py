"""Small versioned wire contracts; scientific payloads remain task-specific.

``from_dict`` is the untrusted-input boundary. Dataclass constructors are for
trusted code, not a substitute for parsing and structural validation.
"""

from dataclasses import asdict, dataclass
import math
import re

from . import codec
from .errors import ContractError

SCHEMA_VERSION = "0.1"
_TASK_ID = re.compile(r"(?:D(?:[1-9]|1[0-2])\.[1-5]|R[1-3]|fixture\.[a-z][a-z0-9_.-]*)\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?\Z")


def _object(value, required):
    if type(value) is not dict or set(value) != set(required):
        raise ContractError("Object has missing or unknown fields")
    codec.dumps(value)


def _text(value, name, max_length=512):
    if type(value) is not str or not value or len(value) > max_length:
        raise ContractError(f"{name} must be a nonempty bounded string")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ContractError(f"{name} contains control characters")
    return value


def _schema(value):
    if value != SCHEMA_VERSION:
        raise ContractError("Unsupported schema version")


def validate_task_id(value: str) -> str:
    if type(value) is not str or not _TASK_ID.fullmatch(value):
        raise ContractError("Invalid task ID")
    return value


def safe_relative_path(value: str) -> str:
    _text(value, "path", 4096)
    if "\\" in value or ":" in value or any(part in ("", ".", "..") for part in value.split("/")):
        raise ContractError("Path must be normalized and relative")
    return value


def _texts(value, name, *, nonempty=False):
    if type(value) is not list or (nonempty and not value):
        raise ContractError(f"{name} must be a list")
    items = tuple(_text(item, name, 4096) for item in value)
    if len(set(items)) != len(items):
        raise ContractError(f"{name} contains duplicates")
    return items


@dataclass(frozen=True, slots=True)
class FileEntry:
    path: str
    size_bytes: int
    sha256: str

    @classmethod
    def from_dict(cls, value):
        _object(value, ("path", "size_bytes", "sha256"))
        safe_relative_path(value["path"])
        if type(value["size_bytes"]) is not int or value["size_bytes"] < 0:
            raise ContractError("File size must be a nonnegative integer")
        if type(value["sha256"]) is not str or not _SHA.fullmatch(value["sha256"]):
            raise ContractError("File hash must be 64 lowercase hexadecimal characters")
        return cls(**value)

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    schema_version: str
    task_id: str
    task_version: str
    profile: str
    entrypoint: tuple[str, ...]
    files: tuple[FileEntry, ...]
    dependencies: tuple[str, ...]
    units: str
    frames: dict
    methods: tuple[str, ...]

    @classmethod
    def from_dict(cls, value):
        _object(value, cls.__dataclass_fields__)
        _schema(value["schema_version"])
        validate_task_id(value["task_id"])
        if type(value["task_version"]) is not str or not _VERSION.fullmatch(value["task_version"]):
            raise ContractError("Invalid task version")
        _text(value["profile"], "profile")
        if type(value["entrypoint"]) is not list or not value["entrypoint"]:
            raise ContractError("Entrypoint must be a nonempty argument list")
        entrypoint = tuple(_text(arg, "entrypoint argument", 4096) for arg in value["entrypoint"])
        if type(value["files"]) is not list or not value["files"]:
            raise ContractError("Artifact requires a file inventory")
        files = tuple(sorted((FileEntry.from_dict(item) for item in value["files"]), key=lambda item: item.path))
        paths = {item.path for item in files}
        if len(paths) != len(files):
            raise ContractError("Duplicate artifact path")
        for path in paths:
            parts = path.split("/")
            if any("/".join(parts[:index]) in paths for index in range(1, len(parts))):
                raise ContractError("Artifact path is both a file and a directory")
        dependencies = _texts(value["dependencies"], "dependencies")
        methods = _texts(value["methods"], "methods", nonempty=True)
        _text(value["units"], "units")
        if type(value["frames"]) is not dict:
            raise ContractError("frames must be an object")
        return cls(value["schema_version"], value["task_id"], value["task_version"],
                   value["profile"], entrypoint, files, dependencies, value["units"],
                   codec.loads(codec.dumps(value["frames"])), methods)

    def to_dict(self):
        result = asdict(self)
        result["entrypoint"] = list(self.entrypoint)
        result["files"] = [item.to_dict() for item in self.files]
        result["dependencies"] = list(self.dependencies)
        result["methods"] = list(self.methods)
        return result


@dataclass(frozen=True, slots=True)
class QueryEnvelope:
    schema_version: str
    query_id: str
    method: str
    payload: dict
    reset: bool

    @classmethod
    def from_dict(cls, value):
        _object(value, cls.__dataclass_fields__)
        _schema(value["schema_version"])
        _text(value["query_id"], "query_id")
        _text(value["method"], "method")
        if type(value["payload"]) is not dict or type(value["reset"]) is not bool:
            raise ContractError("Query requires an object payload and Boolean reset")
        return cls(**codec.loads(codec.dumps(value)))

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class QueryResponse:
    schema_version: str
    query_id: str
    status: str
    output: dict | None = None
    error: dict | None = None

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict:
            raise ContractError("Response must be an object")
        status = value.get("status")
        if status not in ("ok", "error"):
            raise ContractError("Unknown response status")
        _object(value, ("schema_version", "query_id", "status", "output" if status == "ok" else "error"))
        _schema(value["schema_version"])
        _text(value["query_id"], "query_id")
        if status == "ok":
            if type(value["output"]) is not dict:
                raise ContractError("Response output must be an object")
        else:
            _object(value["error"], ("code", "message"))
            _text(value["error"]["code"], "error code")
            _text(value["error"]["message"], "error message", 4096)
        return cls(**codec.loads(codec.dumps(value)))

    def to_dict(self):
        result = asdict(self)
        result.pop("error" if self.status == "ok" else "output")
        return result


@dataclass(frozen=True, slots=True)
class ResourceBudget:
    development_seconds: float = 6000
    grading_seconds: float = 1200
    query_seconds: float = 10
    message_bytes: int = 1_048_576
    artifact_bytes: int = 10_485_760
    diagnostic_bytes: int = 1_048_576

    def __post_init__(self):
        for name in ("development_seconds", "grading_seconds", "query_seconds"):
            value = getattr(self, name)
            try:
                valid = type(value) in (int, float) and math.isfinite(value) and value > 0
            except OverflowError:
                valid = False
            if not valid:
                raise ContractError(f"{name} must be positive and finite")
        for name in ("message_bytes", "artifact_bytes", "diagnostic_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ContractError(f"{name} must be a positive integer")

    @classmethod
    def from_dict(cls, value):
        _object(value, cls.__dataclass_fields__)
        return cls(**value)

    def to_dict(self):
        return asdict(self)
