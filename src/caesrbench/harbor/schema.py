"""Validated migration profiles and portable source bindings.

Draft profiles are inspectable even with unknown resources; they are never runnable
by implication. Validation does not import task engines or read private datasets.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any
from types import MappingProxyType

from . import SCHEMA_VERSION, RUNTIME_CONTRACT_VERSION


class ContractError(ValueError):
    pass


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def relative_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ContractError("Expected a nonempty portable relative path")
    p = PurePosixPath(value)
    if p.is_absolute() or any(v in ("..", ".", "") for v in value.split("/")) or ":" in value:
        raise ContractError(f"Unsafe package path: {value!r}")
    return value


def positive(value: Any, name: str, *, zero=False, integer=False, nullable=False):
    if value is None and nullable:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ContractError(f"{name}: expected finite number")
    if (integer and not isinstance(value, int)) or value < 0 or (value == 0 and not zero):
        raise ContractError(f"{name}: invalid limit {value!r}")


RESOURCE_FIELDS = ("cpu_request", "cpu_limit", "memory_request_mib", "memory_limit_mib",
                   "gpu_count", "workspace_mib", "runtime_mib")
KINDS = {"prepare", "development", "simulator", "build", "capture", "replay", "policy",
         "judge", "transfer", "cleanup", "summary"}


@dataclass(frozen=True)
class StageSpec:
    _json: str

    @property
    def data(self) -> dict:
        return json.loads(self._json)

    @classmethod
    def from_dict(cls, value: dict) -> StageSpec:
        data = deepcopy(value)
        for key in ("stage_id", "kind", "role", "resource_group", "budget_scope"):
            if not isinstance(data.get(key), str) or not data[key]:
                raise ContractError(f"Stage requires {key}")
        if data['kind'] not in KINDS:
            raise ContractError(f"Unknown stage kind: {data['kind']}")
        dependencies = data.get('depends_on')
        if not isinstance(dependencies, list) or any(not isinstance(x, str) for x in dependencies):
            raise ContractError("depends_on must be a list of stage IDs")
        if len(dependencies) != len(set(dependencies)):
            raise ContractError("Duplicate dependencies")
        resources = data.get('resources')
        if not isinstance(resources, dict):
            raise ContractError("Explicit resources required (unknown fields use null)")
        for key in RESOURCE_FIELDS:
            if key not in resources:
                raise ContractError(f"Missing resource {key}")
            positive(resources[key], key, zero=key in ('gpu_count', 'runtime_mib', 'workspace_mib'),
                     integer=key not in ('cpu_request', 'cpu_limit'), nullable=True)
        for request, limit in [('cpu_request','cpu_limit'), ('memory_request_mib','memory_limit_mib')]:
            if resources[request] is not None and resources[limit] is not None and resources[request] > resources[limit]:
                raise ContractError(f"{request} exceeds {limit}")
        if 'gpu_types' not in resources:
            raise ContractError('Explicit gpu_types field required')
        gpu_types = resources['gpu_types']
        if gpu_types is not None and (not isinstance(gpu_types, list) or any(not isinstance(x,str) or not x for x in gpu_types)):
            raise ContractError("gpu_types must be a list or explicit null")
        if resources['gpu_count'] and not gpu_types:
            raise ContractError("GPU allocation requires an explicit type")
        if resources['gpu_count'] == 0 and gpu_types:
            raise ContractError("Zero GPUs must not select a GPU type")
        positive(data.get('active_seconds'), 'active_seconds', nullable=True)
        positive(data.get('concurrency'), 'concurrency', integer=True, nullable=True)
        unresolved = data.get('unresolved')
        if not isinstance(unresolved, list) or any(not isinstance(x, str) for x in unresolved):
            raise ContractError("Explicit unresolved list required")
        unknown = any(resources[k] is None for k in RESOURCE_FIELDS) or data.get('active_seconds') is None or data.get('concurrency') is None
        if unknown and not unresolved:
            raise ContractError("Unknown limits require an unresolved explanation")
        return cls(canonical_bytes(data).decode())

    @property
    def stage_id(self) -> str:
        return self.data['stage_id']

    def resource_request(self) -> dict:
        """Render quantity requests only; this is not proof of cluster enforcement."""
        r = self.data['resources']
        if any(r[k] is None for k in RESOURCE_FIELDS):
            raise ContractError(f"{self.stage_id}: cannot render unknown resources")
        return {'requests': {'cpu': str(r['cpu_request']), 'memory': f"{r['memory_request_mib']}Mi",
                             'ephemeral-storage': f"{r['workspace_mib'] + r['runtime_mib']}Mi",
                             'nvidia.com/gpu': str(r['gpu_count'])},
                'limits': {'cpu': str(r['cpu_limit']), 'memory': f"{r['memory_limit_mib']}Mi",
                           'ephemeral-storage': f"{r['workspace_mib'] + r['runtime_mib']}Mi",
                           'nvidia.com/gpu': str(r['gpu_count'])},
                'gpu_types': r['gpu_types'], 'enforcement_verified': False}


@dataclass(frozen=True)
class TaskProfile:
    _json: str
    stages: tuple[StageSpec, ...]

    @property
    def data(self) -> dict:
        return json.loads(self._json)

    @classmethod
    def from_dict(cls, value: dict) -> TaskProfile:
        data = deepcopy(value)
        match = re.fullmatch(r'D([1-9])\.([1-5])', data.get('task_id', ''))
        if not match:
            raise ContractError("Expected task D1.1 through D9.5")
        dimension = int(match[1])
        if data.get('dimension') not in (dimension, f'D{dimension}') or data.get('category') != f'C{(dimension - 1)//3 + 1}':
            raise ContractError("Task/category/dimension mismatch")
        mode = 'artifact' if dimension <= 6 else {7:'online',8:'replay',9:'policy'}[dimension]
        if data.get('execution_mode') != mode:
            raise ContractError("Execution mode does not match dimension")
        if not isinstance(data.get('profile'), str) or not data['profile']:
            raise ContractError("Explicit profile identity required")
        stages = tuple(StageSpec.from_dict(s) for s in data.get('stages', []))
        ids = {s.stage_id for s in stages}
        if not stages or len(ids) != len(stages):
            raise ContractError("Stages must be nonempty with unique IDs")
        dependencies = {s.stage_id: set(s.data['depends_on']) for s in stages}
        if any(not deps <= ids for deps in dependencies.values()):
            raise ContractError("Unknown stage dependency")
        visited = set()
        while len(visited) < len(ids):
            ready = {name for name, deps in dependencies.items() if name not in visited and deps <= visited}
            if not ready:
                raise ContractError("Stage dependency cycle")
            visited.update(ready)
        if not any(s.data['kind'] == 'development' for s in stages):
            raise ContractError("Task requires a development stage")
        task_unresolved = data.get('unresolved', [])
        if not isinstance(task_unresolved, list) or any(not isinstance(x, str) for x in task_unresolved):
            raise ContractError("Task unresolved must be a list of explanations")
        allocations = {}
        scope_limits = {}
        implicit_scope_limits = {}
        for stage in stages:
            s = stage.data
            group = s['resource_group']
            if group in allocations and allocations[group] != s['resources']:
                raise ContractError("Shared resource group has conflicting allocations")
            allocations[group] = s['resources']
            if 'shared_scope_limit_seconds' in s:
                shared_limit = s['shared_scope_limit_seconds']
                positive(shared_limit, 'shared_scope_limit_seconds')
                scope = s['budget_scope']
                if scope in scope_limits and scope_limits[scope] != shared_limit:
                    raise ContractError("Shared deadline has conflicting limits")
                scope_limits[scope] = shared_limit
                if s['kind'] in {'build','capture','replay','policy','simulator'} and scope != 'development' and shared_limit > 1200:
                    raise ContractError("Shared case deadline exceeds 1200 seconds")
                if s['active_seconds'] is not None and s['active_seconds'] > shared_limit:
                    raise ContractError("Stage sublimit exceeds shared deadline")
            else:
                scope = s['budget_scope']
                limit = s['active_seconds']
                if scope in implicit_scope_limits and implicit_scope_limits[scope] != limit:
                    raise ContractError("Shared clock with different sublimits requires an explicit total limit")
                implicit_scope_limits[scope] = limit
            if s['kind'] == 'development' and s['active_seconds'] != 3600:
                raise ContractError("Migration development budget must be 3600 seconds")
            development = s['budget_scope'] == 'development'
            if development:
                if s['kind'] not in {'development', 'simulator'} or (s['kind'] == 'simulator' and s['stage_id'] != 'development_simulator'):
                    raise ContractError("Only development and its paired simulator share the development clock")
                if s['active_seconds'] != 3600:
                    raise ContractError("Shared development clock must be 3600 seconds")
            if s['kind'] == 'development' and not development:
                raise ContractError("Development must use the development budget scope")
            if s['kind'] in {'build','capture','replay','policy','simulator'} and not development:
                if s['budget_scope'] == 'batch':
                    raise ContractError("Case execution cannot borrow a batch budget; declare batch limits separately")
                if s['active_seconds'] is not None and s['active_seconds'] > 1200:
                    raise ContractError("Case execution exceeds 1200 seconds")
        for scope, limit in implicit_scope_limits.items():
            if scope in scope_limits and scope_limits[scope] != limit:
                raise ContractError("Every stage in a shared scope must declare compatible deadline limits")
        return cls(canonical_bytes(data).decode(), stages)

    @property
    def task_id(self):
        return self.data['task_id']

    @property
    def sha256(self):
        return digest(self.data)

    def blockers(self) -> list[str]:
        return list(self.data.get("unresolved", [])) + [f"{s.stage_id}: {item}" for s in self.stages for item in s.data['unresolved']]


@dataclass(frozen=True)
class FileIdentity:
    path: str
    sha256: str

    def __post_init__(self):
        relative_path(self.path)
        if not re.fullmatch('[0-9a-f]{64}', self.sha256):
            raise ContractError("SHA-256 must be 64 lowercase hex characters")

    def verify(self, root: Path):
        from .verification import current_verification, published_file
        if published_file(self, root):
            return
        context = current_verification()
        if context is not None and context.verify(self, root):
            return
        self._verify_bytes(root)

    def _verify_bytes(self, root: Path):
        root = root.resolve()
        file = root.joinpath(self.path)
        # Do not permit package members to escape via symlinks.
        if any(p.is_symlink() for p in [file, *file.parents] if p != root and p.is_relative_to(root)):
            raise ContractError(f"Symlink in package identity: {self.path}")
        if not file.resolve().is_relative_to(root) or not file.is_file():
            raise ContractError(f"Missing or escaped package file: {self.path}")
        h = hashlib.sha256()
        from .verification import _fingerprint
        with file.open('rb') as stream:
            before = _fingerprint(os.fstat(stream.fileno()))
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                h.update(chunk)
            after = _fingerprint(os.fstat(stream.fileno()))
        if before != after or after != _fingerprint(file.lstat()):
            raise ContractError(f'Source changed during byte verification: {self.path}')
        if h.hexdigest() != self.sha256:
            raise ContractError(f"Source hash changed: {self.path}")


@dataclass(frozen=True)
class TaskBinding:
    """Installation-local identity, optionally complete for runtime dispatch.

    Legacy v0.1 draft bindings remain valid for static inspection. Missing runtime,
    case, or stage-input declarations are ``None``, never implicitly empty. Use
    ``verify_runtime`` before dispatch; ``verify`` proves only declared bytes.
    Stage inputs describe installation files, not generated artifacts: accepted
    submissions/captures still require separate trusted lifecycle receipts.
    """
    task_id: str
    profile_sha256: str
    source_commit: str
    selector: FileIdentity
    release_manifest: FileIdentity
    public_files: tuple[FileIdentity, ...]
    private_files: tuple[FileIdentity, ...]
    entrypoints: dict[str, str]
    schema_version: str = SCHEMA_VERSION
    runtime_files: tuple[FileIdentity, ...] | None = None
    case_ids: tuple[str, ...] | None = None
    stage_inputs: dict[str, tuple[str, ...]] | None = None
    runtime_contract_version: str | None = None

    def __post_init__(self):
        if self.schema_version != SCHEMA_VERSION:
            raise ContractError("Unsupported binding version")
        if self.runtime_contract_version not in (None, RUNTIME_CONTRACT_VERSION):
            raise ContractError("Unsupported runtime binding version")
        if not isinstance(self.task_id, str) or not re.fullmatch(r'D[1-9]\.[1-5]', self.task_id):
            raise ContractError("Invalid bound task")
        if (not isinstance(self.profile_sha256, str) or not re.fullmatch('[0-9a-f]{64}', self.profile_sha256)
                or not isinstance(self.source_commit, str) or not re.fullmatch('[0-9a-f]{40}', self.source_commit)):
            raise ContractError("Invalid profile or commit hash")
        if not isinstance(self.selector, FileIdentity) or not isinstance(self.release_manifest, FileIdentity):
            raise ContractError("Selector and manifest require file identities")
        for field in ('public_files', 'private_files', 'runtime_files'):
            value = getattr(self, field)
            if field == 'runtime_files' and value is None:
                continue
            if not isinstance(value, (list, tuple)) or any(not isinstance(f, FileIdentity) for f in value):
                raise ContractError(f"{field} must be a sequence of file identities")
            object.__setattr__(self, field, tuple(value))
        paths = [f.path for f in (*self.public_files, *self.private_files, *(self.runtime_files or ()))]
        if len(paths) != len(set(paths)):
            raise ContractError("Duplicate or overlapping public/private/runtime files")
        # Metadata may also be explicitly inventoried, but never with another hash.
        identities = {}
        for f in (self.selector, self.release_manifest, *self.public_files,
                  *self.private_files, *(self.runtime_files or ())):
            if f.path in identities and identities[f.path] != f.sha256:
                raise ContractError(f"Conflicting file identity: {f.path}")
            identities[f.path] = f.sha256
        if not isinstance(self.entrypoints, dict) and not isinstance(self.entrypoints, MappingProxyType):
            raise ContractError("Entrypoints must be a mapping")
        object.__setattr__(self, 'entrypoints', MappingProxyType(dict(self.entrypoints)))
        for name, path in self.entrypoints.items():
            if not isinstance(name, str) or not name:
                raise ContractError("Entrypoint names must be nonempty strings")
            relative_path(path)
            if path not in paths:
                raise ContractError("Entrypoints must belong to the hashed public/private/runtime inventory")
        if self.case_ids is not None:
            if (not isinstance(self.case_ids, (list, tuple))
                    or any(not isinstance(case, str) or not case or case != case.strip() for case in self.case_ids)):
                raise ContractError("case_ids must be a sequence of nonempty stable identifiers")
            if len(self.case_ids) != len(set(self.case_ids)):
                raise ContractError("Duplicate case identity")
            object.__setattr__(self, 'case_ids', tuple(self.case_ids))
        if self.stage_inputs is not None:
            if not isinstance(self.stage_inputs, (dict, MappingProxyType)):
                raise ContractError("stage_inputs must be a mapping of stage IDs to file paths")
            normalized = {}
            for stage_id, members in self.stage_inputs.items():
                if not isinstance(stage_id, str) or not stage_id:
                    raise ContractError("Stage input identity must be nonempty")
                if not isinstance(members, (list, tuple)):
                    raise ContractError("Stage inputs must be explicit sequences, not a wildcard or directory")
                for path in members:
                    relative_path(path)
                    if path not in identities:
                        raise ContractError(f"Stage input is not a bound file: {path}")
                if len(members) != len(set(members)):
                    raise ContractError(f"Duplicate stage input: {stage_id}")
                normalized[stage_id] = tuple(members)
            object.__setattr__(self, 'stage_inputs', MappingProxyType(normalized))

    def to_dict(self) -> dict:
        """Portable JSON form; omission preserves legacy static binding shapes."""
        def file(f):
            return {'path': f.path, 'sha256': f.sha256}
        result = dict(task_id=self.task_id, profile_sha256=self.profile_sha256,
                      source_commit=self.source_commit, selector=file(self.selector),
                      release_manifest=file(self.release_manifest),
                      public_files=[file(f) for f in self.public_files],
                      private_files=[file(f) for f in self.private_files],
                      entrypoints=dict(self.entrypoints), schema_version=self.schema_version)
        if self.runtime_contract_version is not None:
            result['runtime_contract_version'] = self.runtime_contract_version
        if self.runtime_files is not None:
            result['runtime_files'] = [file(f) for f in self.runtime_files]
        if self.case_ids is not None:
            result['case_ids'] = list(self.case_ids)
        if self.stage_inputs is not None:
            result['stage_inputs'] = {name: list(paths) for name, paths in self.stage_inputs.items()}
        return result

    @classmethod
    def from_dict(cls, value: dict) -> TaskBinding:
        if not isinstance(value, dict):
            raise ContractError("Binding must be an object")
        data = deepcopy(value)
        allowed = {'task_id', 'profile_sha256', 'source_commit', 'selector', 'release_manifest',
                   'public_files', 'private_files', 'entrypoints', 'schema_version',
                   'runtime_files', 'case_ids', 'stage_inputs', 'runtime_contract_version'}
        if set(data) - allowed:
            raise ContractError(f"Unknown binding fields: {sorted(set(data) - allowed)}")
        def file(item):
            if not isinstance(item, dict) or set(item) != {'path', 'sha256'}:
                raise ContractError("File identity must contain only path and sha256")
            if not isinstance(item['sha256'], str):
                raise ContractError("File SHA-256 must be a string")
            return FileIdentity(**item)
        try:
            for key in ('selector', 'release_manifest'):
                data[key] = file(data[key])
            for key in ('public_files', 'private_files', 'runtime_files'):
                if key == 'runtime_files' and data.get(key) is None:
                    continue
                if not isinstance(data[key], (list, tuple)):
                    raise ContractError(f"{key} must be a file-identity list")
                data[key] = tuple(file(item) for item in data[key])
            return cls(**data)
        except (KeyError, TypeError) as exc:
            raise ContractError("Incomplete or malformed binding") from exc

    @cached_property
    def sha256(self) -> str:
        """Binds runtime, exact cases and stage allowlists as well as source files."""
        return digest(self.to_dict())

    def verify(self, root: Path, profile: TaskProfile):
        """Static byte verification only; this does not authorize runtime dispatch."""
        if self.task_id != profile.task_id or self.profile_sha256 != profile.sha256:
            raise ContractError("Binding/profile identity mismatch")
        from .verification import verify_files
        verify_files((self.selector, self.release_manifest, *self.public_files,
                      *self.private_files, *(self.runtime_files or ())), root)

    def validate_identity(self, profile: TaskProfile):
        """Validate complete runtime identity even while profile limits are unresolved.

        This checks declarations, not backend enforcement or dependency closure.
        Cases and allowlists are maintainer-private and must not be public exports.
        Explicit private inputs to non-development stages still require task-owned
        trust review; a kind/role name alone cannot identify a hidden control vs truth.
        """
        if self.task_id != profile.task_id or self.profile_sha256 != profile.sha256:
            raise ContractError("Binding/profile identity mismatch")
        if self.runtime_contract_version != RUNTIME_CONTRACT_VERSION:
            raise ContractError('Explicit runtime binding version required; legacy bindings are static only')
        if self.runtime_files is None or self.case_ids is None or self.stage_inputs is None:
            raise ContractError("Runtime binding requires runtime_files, case_ids and stage_inputs declarations")
        if not self.case_ids:
            raise ContractError("Runtime binding requires a nonempty case set")
        count = profile.data.get('case_count')
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            raise ContractError("Runtime profile must declare an explicit positive case_count")
        if len(self.case_ids) != count:
            raise ContractError("Binding case set does not match profile case_count")
        stage_ids = {stage.stage_id for stage in profile.stages}
        if set(self.stage_inputs) != stage_ids:
            raise ContractError("Stage input allowlists must cover exactly the profile stages")
        private = {f.path for f in self.private_files}
        for stage in profile.stages:
            s = stage.data
            inputs = set(self.stage_inputs[stage.stage_id])
            if s['kind'] == 'development' and inputs & private:
                raise ContractError("Development inputs must not expose private files")
            if s['kind'] in {'build', 'capture', 'simulator', 'replay', 'policy', 'judge'}:
                entrypoint = self.entrypoints.get(stage.stage_id)
                if entrypoint is None or entrypoint not in inputs:
                    raise ContractError(f"Runtime stage needs its bound entrypoint in its input allowlist: {stage.stage_id}")

    def stage_files(self, stage_id: str) -> dict[str, tuple[FileIdentity, ...]]:
        """Resolve one declared allowlist without exposing all private/runtime files."""
        if self.stage_inputs is None or stage_id not in self.stage_inputs:
            raise ContractError("Missing stage input allowlist")
        allowed = set(self.stage_inputs[stage_id])
        grouped = {'public': self.public_files, 'private': self.private_files,
                   'runtime': self.runtime_files or ()}
        result = {role: tuple(f for f in files if f.path in allowed) for role, files in grouped.items()}
        inventoried = {f.path for files in grouped.values() for f in files}
        result['metadata'] = tuple({f.path: f for f in (self.selector, self.release_manifest)
                                    if f.path in allowed and f.path not in inventoried}.values())
        return result

    def validate_runtime(self, profile: TaskProfile):
        """Reject incomplete identities and unresolved runtime profiles; no dispatch."""
        self.validate_identity(profile)
        blockers = profile.blockers()
        if blockers:
            raise ContractError("Runtime profile still has unresolved limits or dependencies: " + '; '.join(blockers))

    def verify_runtime(self, root: Path, profile: TaskProfile):
        """Runtime declaration gate followed by all declared byte verification."""
        self.validate_runtime(profile)
        self.verify(root, profile)
