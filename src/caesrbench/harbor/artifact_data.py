"""Declarative, admission-bound data projection for artifact stages.

Plans contain guest paths and JSON templates, never host paths or callbacks.
Only the controller resolves authenticated accepted/static/predecessor payloads.
"""
from __future__ import annotations

from dataclasses import dataclass
from bisect import bisect_left
import hashlib
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Mapping

from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path


@dataclass(frozen=True)
class DataInput:
    name: str
    source: str
    path: str
    guest_path: str
    stage_id: str | None = None
    allow_missing_on_candidate_failure: bool = False


@dataclass(frozen=True)
class InputPath:
    name: str


@dataclass(frozen=True)
class ReceiptValue:
    source: str
    key: tuple[str | int, ...]
    stage_id: str | None = None


@dataclass(frozen=True)
class ConfigFile:
    guest_path: str
    template: object


@dataclass(frozen=True)
class StageDataPlan:
    inputs: tuple[DataInput, ...] = ()
    configs: tuple[ConfigFile, ...] = ()
    output_root: str = '/output'


@dataclass(frozen=True)
class ResolvedInput:
    name: str
    source: str
    path: str
    guest_path: str
    files: Mapping[str, FileIdentity]
    root: Path
    receipt_sha256: str | None


@dataclass(frozen=True)
class ResolvedData:
    inputs: Mapping[str, ResolvedInput]
    configs: Mapping[str, bytes]
    output_root: str
    sha256: str

    def verify(self):
        for item in self.inputs.values():
            for file in item.files.values():
                file.verify(item.root)
        if self.sha256 != digest(_resolved_identity(self.inputs, self.configs, self.output_root)):
            raise ContractError('Resolved stage data identity changed')


def guest_path(value):
    if (not isinstance(value, str) or not value.startswith('/') or value == '/'
            or value.startswith('//') or '\\' in value or '\x00' in value or str(PurePosixPath(value)) != value
            or '..' in PurePosixPath(value).parts):
        raise ContractError('Guest path must be canonical absolute POSIX path')
    # Do not project data onto the guest OS, devices, credential homes or procfs.
    if PurePosixPath(value).parts[1] in ('proc', 'sys', 'dev', 'etc', 'root', 'home', 'run', 'bin', 'sbin', 'usr', 'lib', 'lib64', 'opt'):
        raise ContractError('Guest data path overlaps reserved operating system namespace')
    return value


def _template(value, *, inputs=None, receipts=None):
    if isinstance(value, InputPath):
        if not isinstance(value.name, str) or not value.name:
            raise ContractError('Named input reference required')
        if inputs is None:
            return {'type': 'input_path', 'name': value.name}
        if value.name not in inputs:
            raise ContractError('Config refers to an undeclared input')
        return inputs[value.name].guest_path
    if isinstance(value, ReceiptValue):
        if (value.source not in ('accepted', 'stage') or not isinstance(value.key, tuple)
                or not value.key or any(type(k) not in (str, int) or isinstance(k, int) and k < 0 for k in value.key)
                or (value.source == 'stage') != (isinstance(value.stage_id, str) and bool(value.stage_id))):
            raise ContractError('Explicit authenticated receipt value reference required')
        if value.source == 'accepted' and value.stage_id is not None:
            raise ContractError('Accepted receipt has no stage identity')
        if receipts is None:
            return {'type': 'receipt_value', 'source': value.source, 'stage_id': value.stage_id, 'key': list(value.key)}
        try:
            result = receipts[value.source, value.stage_id]
            for key in value.key:
                result = result[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise ContractError('Config receipt value is unavailable') from exc
        canonical_bytes(result)
        return result
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise ContractError('Config object keys must be strings')
        # Tagged encoding prevents a literal JSON dict impersonating a reference.
        pairs = {k: _template(v, inputs=inputs, receipts=receipts) for k, v in value.items()}
        return {'type': 'object', 'value': pairs} if inputs is None else pairs
    if isinstance(value, (list, tuple)):
        items = [_template(v, inputs=inputs, receipts=receipts) for v in value]
        return {'type': 'array', 'value': items} if inputs is None else items
    if value is not None and type(value) not in (bool, str, int, float):
        raise ContractError('Config templates accept finite JSON and explicit references only')
    canonical_bytes(value)
    return {'type': 'literal', 'value': value} if inputs is None else value


def referenced_stages(plan):
    result = {item.stage_id for item in plan.inputs if item.source == 'stage'}
    def visit(value):
        if isinstance(value, ReceiptValue) and value.source == 'stage':
            result.add(value.stage_id)
        elif isinstance(value, dict):
            for item in value.values(): visit(item)
        elif isinstance(value, (list, tuple)):
            for item in value: visit(item)
    for config in plan.configs: visit(config.template)
    return result


def plan_data(plan):
    if not isinstance(plan, StageDataPlan) or not isinstance(plan.inputs, tuple) or not isinstance(plan.configs, tuple):
        raise ContractError('Explicit immutable StageDataPlan required')
    rows, names, paths = [], set(), []
    for item in plan.inputs:
        if not isinstance(item, DataInput) or not isinstance(item.name, str) or not item.name or item.name in names:
            raise ContractError('Unique named DataInput required')
        names.add(item.name)
        if (type(item.allow_missing_on_candidate_failure) is not bool
                or item.allow_missing_on_candidate_failure and item.source != 'stage'):
            raise ContractError('Missing payload exception is limited to authenticated candidate-failed stages')
        if item.source not in ('static', 'accepted', 'stage'):
            raise ContractError('Unknown stage data source')
        if item.source == 'stage':
            if not isinstance(item.stage_id, str) or not item.stage_id:
                raise ContractError('Stage data requires explicit predecessor')
        elif item.stage_id is not None:
            raise ContractError('Only stage data has a predecessor')
        if item.path != '': relative_path(item.path)
        if item.source == 'static' and not item.path:
            raise ContractError('Static data must select a bound file')
        paths.append(guest_path(item.guest_path))
        rows.append(dict(name=item.name, source=item.source, path=item.path,
                         guest_path=item.guest_path, stage_id=item.stage_id,
                         allow_missing_on_candidate_failure=item.allow_missing_on_candidate_failure))
    configs = []
    for config in plan.configs:
        if not isinstance(config, ConfigFile): raise ContractError('Explicit ConfigFile required')
        paths.append(guest_path(config.guest_path))
        configs.append(dict(guest_path=config.guest_path, template=_template(config.template)))
    paths.append(guest_path(plan.output_root))
    # Sort by path components so a directory immediately precedes its first
    # descendant. Plain string order can put /a- between /a and /a/child.
    # Adjacent checks preserve the same overlap rule without quadratic scans.
    ordered_paths = sorted(paths, key=lambda path: path.split('/'))
    for previous, path in zip(ordered_paths, ordered_paths[1:]):
        if path == previous or path.startswith(previous + '/'):
            raise ContractError('Guest inputs/configs/output paths overlap')
    # Check named references without requiring runtime receipts.
    def check(value):
        if isinstance(value, InputPath) and value.name not in names:
            raise ContractError('Config refers to an undeclared input')
        if isinstance(value, dict):
            for v in value.values(): check(v)
        elif isinstance(value, (tuple, list)):
            for v in value: check(v)
    for config in plan.configs: check(config.template)
    return dict(schema='harbor-stage-data-v1', inputs=rows, configs=configs, output_root=plan.output_root)


def validate_plan(plan, *, invocation, earlier_stage_ids):
    result = plan_data(plan)
    if not referenced_stages(plan) <= set(earlier_stage_ids):
        raise ContractError('Stage data references a future, self or unknown predecessor')
    selected = {f.path for f in invocation.inputs}
    if any(i.path not in selected for i in plan.inputs if i.source == 'static'):
        raise ContractError('Static projection is outside selected stage inputs')
    return result


def _resolved_identity(inputs, configs, output_root):
    return dict(output_root=output_root, inputs={name: dict(source=i.source, path=i.path,
        guest_path=i.guest_path, receipt_sha256=i.receipt_sha256,
        files={p:f.sha256 for p,f in i.files.items()}) for name,i in inputs.items()},
        configs={path:hashlib.sha256(raw).hexdigest() for path,raw in configs.items()})


class _InventoryIndex:
    """One synchronous resolve call's names, never cached payload verification."""
    def __init__(self,inventory):
        self.inventory=inventory
        self.names=sorted(inventory)
        self.positions={name:index for index,name in enumerate(inventory)}

    def select(self,path):
        if not path:return dict(self.inventory)
        selected=[path] if path in self.inventory else []
        prefix=path+'/'
        index=bisect_left(self.names,prefix)
        while index<len(self.names) and self.names[index].startswith(prefix):
            selected.append(self.names[index]);index+=1
        # Preserve the old inventory iteration order, including exact paths
        # coexisting with descendants in a synthetic/invalid inventory.
        selected.sort(key=self.positions.__getitem__)
        return {name:self.inventory[name] for name in selected}


def resolve_data(plan, *, binding, profile, invocation, package_root, accepted, case_id, predecessors):
    validate_plan(plan, invocation=invocation, earlier_stage_ids=predecessors)
    acceptance = accepted.verify()
    identity = dict(task_id=binding.task_id, binding_sha256=binding.sha256, profile_sha256=profile.sha256)
    if any(acceptance.get(k) != v for k,v in identity.items()):
        raise ContractError('Dynamic data acceptance identity mismatch')
    receipts = {('accepted', None): acceptance}
    for stage_id in referenced_stages(plan):
        handoff = predecessors[stage_id]
        row = handoff.verify()
        if any(row.get(k) != v for k,v in dict(identity, case_id=case_id, stage_id=stage_id,
                                               accepted_receipt_sha256=accepted.receipt_sha256).items()):
            raise ContractError('Dynamic predecessor task/case/acceptance identity mismatch')
        receipts['stage', stage_id] = row
    inputs = {}
    sources = {}
    for item in plan.inputs:
        source_key=(item.source,item.stage_id)
        if source_key not in sources:
            if item.source == 'static':
                root = Path(package_root)
                inventory = {f.path:f for f in invocation.inputs}
                receipt_sha = None
            elif item.source == 'accepted':
                root = accepted.directory/'artifact'
                inventory = {f['path']:FileIdentity(f['path'], f['sha256']) for f in acceptance['files']}
                receipt_sha = accepted.receipt_sha256
            else:
                handoff = predecessors[item.stage_id]
                root = handoff.directory/'outputs'
                inventory = {p:FileIdentity(p, sha) for p,sha in receipts['stage',item.stage_id]['outputs'].items()}
                receipt_sha = handoff.receipt_sha256
            sources[source_key]=(root,_InventoryIndex(inventory),receipt_sha)
        root,index,receipt_sha=sources[source_key]
        files = index.select(item.path)
        if not files and not (item.allow_missing_on_candidate_failure and item.source == 'stage'
                              and receipts['stage', item.stage_id]['status'] == 'candidate_failed'):
            raise ContractError('Declared stage data payload is absent')
        for file in files.values(): file.verify(root)
        inputs[item.name] = ResolvedInput(item.name, item.source, item.path, item.guest_path,
            MappingProxyType(files), root, receipt_sha)
    configs = {c.guest_path: canonical_bytes(_template(c.template, inputs=inputs, receipts=receipts)) + b'\n' for c in plan.configs}
    result = ResolvedData(MappingProxyType(inputs), MappingProxyType(configs), plan.output_root,
                          digest(_resolved_identity(inputs, configs, plan.output_root)))
    result.verify()
    return result
