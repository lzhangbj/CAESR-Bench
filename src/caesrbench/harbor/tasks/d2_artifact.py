"""D2 v0.2 task plans and trusted result consumption, without a backend owner.

Historical source staging remains separate from shared C1 public generation.
The controller owns admission and trusted lifecycle facts. No method
here grants admission or allocates a Pod independently of pipeline.run_stage.
"""
from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation, ValidationResult
from caesrbench.harbor.artifact_data import DataInput, StageDataPlan
from caesrbench.harbor.c1_public import prepare_public, verify_public, replace_public_binding
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff, StageFailure, run_stage
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, single_case_result
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes
from .d2 import D2Preparation, TASKS, PACKAGE_BYTES, VALIDATOR_FILES, check_profile, file_hash, score_case_report

JUDGE = 'runtime/judge.py'
REPORT = 'report.json'
STAGE_SOURCE = 'source/src/caesrbench/runtime/d2_reconstruction_stages.py'


def _static_value(node, variables=None):
    """Only the literal path-list grammar used by the pinned runtime function."""
    variables = variables or {}
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return node.value
    if isinstance(node, ast.Name) and node.id in variables:
        return variables[node.id]
    if isinstance(node, (ast.List, ast.Tuple)):
        result = []
        for item in node.elts:
            if isinstance(item, ast.Starred):
                result.extend(_static_value(item.value, variables))
            else:
                result.append(_static_value(item, variables))
        return result
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _static_value(node.left, variables) + _static_value(node.right, variables)
    if isinstance(node, ast.ListComp) and len(node.generators) == 1:
        generator = node.generators[0]
        if isinstance(generator.target, ast.Name) and not generator.ifs and not generator.is_async:
            return [_static_value(node.elt, {**variables, generator.target.id: value})
                    for value in _static_value(generator.iter, variables)]
    raise ContractError('Selected D2 runtime path grammar changed; review source explicitly')


def source_judge_payload(source: D2Preparation) -> tuple[dict[str, bytes], dict]:
    """Extract original worker and exact curated module list, without imports.

    Does not call runtime_files/_provisioning_files, download wheels, provision a
    runtime, or import the old Kubernetes launcher. Native dependencies remain
    explicit unresolved requirements of the real profile.
    """
    identity = source.identity(STAGE_SOURCE)
    identity.verify(source.root)
    tree = ast.parse((source.root / STAGE_SOURCE).read_bytes())
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'runtime_files')
    paths, workers = [], []
    for node in function.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == 'paths' for t in node.targets):
                paths = _static_value(node.value)
            if any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == 'result'
                   and isinstance(t.slice, ast.Constant) and t.slice.value == 'judge.py' for t in node.targets):
                workers.append(_static_value(node.value))
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id == 'paths':
            if not isinstance(node.op, ast.Add):
                raise ContractError('Unexpected runtime list mutation')
            paths += _static_value(node.value)
    if not paths or len(paths) != len(set(paths)) or len(workers) != 1 or not isinstance(workers[0], bytes):
        raise ContractError('Incomplete original D2 worker declaration')
    payload = {JUDGE: workers[0], 'runtime/caesrbench/__init__.py': b''}
    origins = {}
    for name in paths:
        member = source.identity('source/src/caesrbench/' + name)
        member.verify(source.root)
        target = 'runtime/caesrbench/' + name
        payload[target] = (source.root / member.path).read_bytes()
        origins[target] = {'path': member.path, 'sha256': member.sha256}
        parent = Path(name).parent
        while parent.as_posix() != '.':
            payload['runtime/caesrbench/' + parent.as_posix() + '/__init__.py'] = b''
            parent = parent.parent
    native_sources = {}
    for name in ('blender_runtime.py', 'scientific_runtime.py'):
        member = source.identity('source/src/caesrbench/runtime/probes/' + name)
        member.verify(source.root)
        native_sources[name] = {'path': member.path, 'sha256': member.sha256}
    fcl = next(_static_value(n.value) for n in tree.body if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == 'FCL_WHEEL' for t in n.targets))
    provenance = dict(native_provisioner_sources=native_sources,
                      d22_fcl={'abi': fcl[0], 'wheel_path': fcl[1], 'sha256': fcl[2]},
                      stage_source={'path': identity.path, 'sha256': identity.sha256},
                      extraction='runtime_files literal paths and judge.py bytes; no provisioning',
                      module_origins=origins, native_runtime_installed=False,
                      unresolved_dependencies=['Blender 4.5.3 LTS/CUDA', 'selected scientific Python',
                                               'D2.2 python-fcl 0.7.0.11 cp310 fixed wheel'])
    payload['runtime/provenance.json'] = canonical_bytes(provenance) + b'\n'
    return payload, provenance


def make_binding(*, task_id: str, profile: TaskProfile, source_commit: str,
                 selector: FileIdentity, release_manifest: FileIdentity,
                 public_files: tuple[FileIdentity, ...], private_files: tuple[FileIdentity, ...],
                 runtime_files: tuple[FileIdentity, ...]) -> TaskBinding:
    """One numeric scene/case; only judge consumes private inputs or scorer code."""
    check_profile(profile)
    if task_id != profile.task_id:
        raise ContractError('D2 task/profile mismatch')
    public = tuple(f.path for f in public_files)
    runtime = tuple(f.path for f in runtime_files)
    inputs = {stage.stage_id: () for stage in profile.stages}
    inputs['development'] = public
    inputs['judge'] = public + tuple(f.path for f in private_files) + runtime
    tool = f'cases/{task_id}/public/interface/caesrbench/domains/reconstruction_tool.py'
    binding = TaskBinding(task_id=task_id, profile_sha256=profile.sha256, source_commit=source_commit,
                          selector=selector, release_manifest=release_manifest,
                          public_files=public_files, private_files=private_files, runtime_files=runtime_files,
                          entrypoints={'development': tool, 'judge': JUDGE}, case_ids=(task_id,),
                          stage_inputs=inputs, runtime_contract_version=RUNTIME_CONTRACT_VERSION)
    binding.validate_identity(profile)
    return binding


def stage_source_package(source: D2Preparation, destination: Path) -> tuple[TaskBinding, ...]:
    """Install reviewed inputs and original worker bytes in a NEW portable root.

    Not an operational-public generator. Original 6000-second budget bytes and
    frozen release identities are retained, and real runtime blockers stay set.
    """
    destination = Path(destination).absolute()
    if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('D2 destination must be absent with trusted ancestors')
    if destination.resolve().is_relative_to(source.root):
        raise ContractError('Cannot stage inside a frozen release')
    payload, _ = source_judge_payload(source)
    profiles = load_profiles(revision='round2')
    destination.mkdir(parents=True)
    try:
        for name in ('release.json', 'task-selection.json', 'inventory.json'):
            # D2Preparation verified the pinned metadata at construction; recheck
            # so a later mutation cannot be copied into a new package identity.
            from .d2 import PINS
            FileIdentity(name, PINS[name]).verify(source.root)
            shutil.copyfile(source.root/name, destination/name)
        runtime = []
        for name, data in sorted(payload.items()):
            path = destination/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            runtime.append(FileIdentity(name, hashlib.sha256(data).hexdigest()))
        bindings = []
        for task_id in TASKS:
            old = source.binding(task_id)
            private = tuple(f for f in old.private_files if f.path.startswith(f'cases/{task_id}/private/'))
            for member in (*old.public_files, *private):
                member.verify(source.root)
                path = destination/member.path
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source.root/member.path, path)
                member.verify(destination)
            binding = make_binding(task_id=task_id, profile=profiles[task_id], source_commit=source.source_commit,
                                   selector=old.selector, release_manifest=old.release_manifest,
                                   public_files=old.public_files, private_files=private, runtime_files=tuple(runtime))
            binding.verify(destination, profiles[task_id])
            path = destination/f'bindings/{task_id}.json'
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(canonical_bytes(binding.to_dict()) + b'\n')
            bindings.append(binding)
        return tuple(bindings)
    except BaseException:
        shutil.rmtree(destination)
        raise


def stage_operational_package(source: D2Preparation, destination: Path, *,
                              implementation_commit: str):
    """Build new bindings using shared C1 generation, preserving frozen inputs.

    Controller receipts stay outside all stage allowlists. The caller retains
    the returned PreparedC1Public objects as trusted publication identities.
    This installs source-only judge payloads, not a qualified native runtime.
    """
    destination = Path(destination).absolute()
    bindings = stage_source_package(source, destination)
    profiles = load_profiles(revision='round2')
    prepared, updated = {}, []
    try:
        for old in bindings:
            task = old.task_id
            profile = profiles[task]
            package = prepare_public(source.root, destination/'controller_public'/task, profile)
            verify_public(package, profile)
            prefix = f'cases/{task}/public'
            binding = replace_public_binding(old, profile, package,
                source_public_prefix=prefix, target_public_prefix=prefix)
            binding = replace(binding, source_commit=implementation_commit)
            shutil.rmtree(destination/prefix)
            shutil.copytree(package.public, destination/prefix)
            binding.verify(destination, profile)
            (destination/f'bindings/{task}.json').write_bytes(canonical_bytes(binding.to_dict()) + b'\n')
            prepared[task] = package
            updated.append(binding)
        return tuple(updated), prepared
    except BaseException:
        shutil.rmtree(destination)
        raise


class D2ArtifactAdapter:
    """Task-side plans; explicit shared receipts, no invented lifecycle Mapping.

    Profiles default to the explicit round2 catalog. An independently constructed
    synthetic profile may be supplied for recording-backend tests; it is never
    used to replace/clear blockers on a real catalog profile.
    """
    def __init__(self, root: Path, bindings: tuple[TaskBinding, ...], *, profiles=None, public_packages=None):
        self.root = Path(root).resolve()
        self.public_packages = dict(public_packages or {})
        self.profiles = load_profiles(revision='round2') if profiles is None else dict(profiles)
        if not bindings or len({b.task_id for b in bindings}) != len(bindings):
            raise ContractError('Expected unique D2 bindings')
        self._bindings = {b.task_id: b for b in bindings}
        for binding in bindings:
            self._check(binding)

    def bindings(self):
        return tuple(self._bindings.values())

    def _check(self, binding):
        if not isinstance(binding, TaskBinding) or self._bindings.get(binding.task_id) != binding:
            raise ContractError('Unregistered D2 binding')
        profile = self.profiles[binding.task_id]
        expected = make_binding(task_id=binding.task_id, profile=profile, source_commit=binding.source_commit,
                                selector=binding.selector, release_manifest=binding.release_manifest,
                                public_files=binding.public_files, private_files=binding.private_files,
                                runtime_files=binding.runtime_files or ())
        if binding.to_dict() != expected.to_dict():
            raise ContractError('D2 stage allowlists or identities changed')
        if any(not f.path.startswith(f'cases/{binding.task_id}/public/') for f in binding.public_files):
            raise ContractError('Unexpected D2 public layout')
        if any(not f.path.startswith(f'cases/{binding.task_id}/private/') for f in binding.private_files):
            raise ContractError('Runtime must not be mixed into D2 private files')
        if any(not f.path.startswith('runtime/') for f in binding.runtime_files):
            raise ContractError('Unexpected D2 runtime layout')
        return profile

    def prepare_public(self, binding, destination):
        self._check(binding)
        package = self.public_packages.get(binding.task_id)
        if package is None:
            raise ContractError('D2-PUBLIC: a trusted shared C1 package identity is required')
        verify_public(package, self.profiles[binding.task_id])
        prefix = f'cases/{binding.task_id}/public'
        if package.public_files(prefix) != binding.public_files:
            raise ContractError('D2 public package differs from binding')
        destination = Path(destination).absolute()
        if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
            raise ContractError('D2 public destination must be absent with trusted ancestors')
        for member in binding.public_files:
            member.verify(self.root)
        # Export only public bytes, never the controller receipt or source root.
        shutil.copytree(package.public, destination)
        exported = tuple(FileIdentity(f.path.removeprefix(prefix+'/'), f.sha256) for f in binding.public_files)
        for member in exported:
            member.verify(destination)
        return exported

    def validate_submission(self, binding, artifact):
        self._check(binding)
        package = Path(__file__).resolve().parents[2]
        runtime = {f.path: f for f in binding.runtime_files}
        for name in VALIDATOR_FILES:
            relative = Path(name).relative_to('src/caesrbench').as_posix()
            identity = runtime.get('runtime/caesrbench/' + relative)
            if identity is None:
                raise ContractError('D2 validator dependency is not bound')
            identity.verify(self.root)
            if file_hash(package/relative) != identity.sha256:
                raise ContractError('D2 installed validator differs from bound source')
        from caesrbench.runtime.d2_reconstruction_submission import inspect_package
        try:
            result = inspect_package(artifact, binding.task_id)
            return ValidationResult(True, (), tuple(FileIdentity(p, h) for p, h in sorted(result['files'].items())))
        except (ValueError, OSError, RecursionError) as exc:
            return ValidationResult(False, (str(exc),), ())

    def _accepted(self, binding, accepted: AcceptedArtifact, development: ReleasedDevelopment):
        profile = self._check(binding)
        if not isinstance(accepted, AcceptedArtifact) or not isinstance(development, ReleasedDevelopment):
            raise ContractError('D2 requires shared accepted artifact and released development records')
        receipt = accepted.verify()
        if (receipt['task_id'], receipt['profile_sha256'], receipt.get('binding_sha256')) != (
                binding.task_id, profile.sha256, binding.sha256):
            raise ContractError('D2 acceptance task/profile/binding mismatch')
        development.verify(binding, accepted)
        if receipt['limits']['max_bytes'] != PACKAGE_BYTES or receipt['limits']['max_entries'] is not None:
            raise ContractError('D2 acceptance must preserve 512 MiB and no application file-count cap')
        result = self.validate_submission(binding, accepted.directory/'artifact')
        if not result.valid:
            raise ContractError('Accepted D2 package fails original validator: ' + '; '.join(result.reasons))
        return receipt

    def judge_invocation(self, binding, accepted: AcceptedArtifact,
                         development: ReleasedDevelopment) -> StageInvocation:
        self._accepted(binding, accepted, development)
        groups = binding.stage_files('judge')
        inputs = tuple(f for members in groups.values() for f in members)
        for member in inputs:
            member.verify(self.root)
        return self.post_submit_stages(binding, accepted.verify())[0]

    def post_submit_stages(self, binding, accepted_receipt: Mapping):
        """Pure public plan; shared dispatch verifies acceptance and dev release."""
        profile = self._check(binding)
        if not isinstance(accepted_receipt, Mapping) or any(accepted_receipt.get(k) != v for k, v in {
                'task_id': binding.task_id, 'profile_sha256': profile.sha256,
                'binding_sha256': binding.sha256}.items()):
            raise ContractError('D2 accepted receipt identity mismatch')
        limits = accepted_receipt.get('limits', {})
        if limits.get('max_bytes') != PACKAGE_BYTES or limits.get('max_entries', False) is not None:
            raise ContractError('D2 acceptance must preserve 512 MiB and no application file-count cap')
        inputs = tuple(f for members in binding.stage_files('judge').values() for f in members)
        mounts = self.stage_mounts(binding, 'judge')
        # Match the existing production bridge's exact wire plan. No configs or
        # predecessor stages are needed for the original direct-scene judge.
        projected = tuple(DataInput('static_' + str(i), 'static', f.path, mounts[f.path])
                          for i, f in enumerate(inputs))
        data = StageDataPlan(projected + (DataInput('submission', 'accepted', '', '/stage/submission'),),
                             output_root='/work/results')
        return (StageInvocation('judge', ('/usr/bin/python3', '/stage/runtime/judge.py'),
                                inputs, (REPORT,), case_key=binding.task_id, data_plan=data),)

    def register_artifacts(self, registry, *, backend_id, backend_factory,
                           scope, allocation_authorizer=None):
        """Explicit registration only; no default backend or allocation authority."""
        from caesrbench.harbor.artifact import ArtifactRegistration
        registrations = []
        for binding in self.bindings():
            registration = ArtifactRegistration(binding, self.profiles[binding.task_id], self,
                backend_id, backend_factory, scope, {'judge': (REPORT,)}, allocation_authorizer)
            registry.register(registration)
            registrations.append(registration)
        return tuple(registrations)

    def decode_result(self, binding, reports: Mapping, lifecycle_receipt: Mapping):
        """Consume authenticated reader mappings before pruning, without file IO."""
        profile = self._check(binding)
        task = binding.task_id
        lifecycle = lifecycle_receipt
        if not isinstance(lifecycle, Mapping) or any(lifecycle.get(k) != v for k, v in {
                'schema_version': 'harbor-artifact-lifecycle-v1', 'task_id': task,
                'binding_sha256': binding.sha256, 'profile_sha256': profile.sha256,
                'selected_case_ids': [task], 'cleanup_confirmed': True}.items()):
            raise ContractError('D2 lifecycle identity/coverage/cleanup mismatch')
        if (not isinstance(reports, Mapping) or set(reports) != {task}
                or set(lifecycle.get('cases', {})) != {task}
                or lifecycle.get('development_cleanup', {}).get('cleanup_confirmed') is not True):
            raise ContractError('D2 report coverage or development cleanup mismatch')
        case = lifecycle['cases'][task]
        if case.get('cleanup_confirmed') is not True or set(case.get('stages', {})) != {'judge'}:
            raise ContractError('D2 requires one cleaned judge stage')
        receipt = case['stages']['judge']
        expected = dict(task_id=task, case_id=task, stage_id='judge', status='completed',
            binding_sha256=binding.sha256, profile_sha256=profile.sha256,
            accepted_receipt_sha256=lifecycle.get('accepted_receipt_sha256'),
            upstream_receipt_sha256=None, development_cleanup=lifecycle['development_cleanup'],
            cleanup_confirmed=True, budget_scope='judge',
            active_seconds=next(s.data['active_seconds'] for s in profile.stages if s.stage_id=='judge'),
            static_inputs={f.path:f.sha256 for group in binding.stage_files('judge').values() for f in group})
        if any(receipt.get(k) != v for k, v in expected.items()):
            raise ContractError('D2 trusted judge receipt mismatch')
        if (set(reports[task]) != {'judge'} or set(reports[task]['judge']) != {REPORT}
                or REPORT not in receipt.get('outputs', {})):
            raise ContractError('D2 requires the authenticated original report.json')
        return {task: score_case_report(task, reports[task]['judge'][REPORT], cleanup_confirmed=True,
            evidence=[{'report_sha256': receipt['outputs'][REPORT],
                       'accepted_receipt_sha256': lifecycle['accepted_receipt_sha256'],
                       'binding_sha256': binding.sha256}])}

    def stage_mounts(self, binding, stage_id):
        """Static file placement only. Dynamic accepted bytes remain a receipt."""
        self._check(binding)
        if stage_id not in ('development', 'judge'):
            raise ContractError('D2 only has development and judge worker stages')
        mounts = {}
        for role, members in binding.stage_files(stage_id).items():
            for member in members:
                if role == 'public':
                    target = '/public/' + member.path.split('/public/', 1)[1]
                elif role == 'private':
                    target = '/stage/private/' + member.path.split('/private/', 1)[1]
                elif role == 'runtime':
                    target = '/stage/runtime/' + member.path.removeprefix('runtime/')
                else:
                    raise ContractError('Controller metadata must not be mounted into D2 worker')
                mounts[member.path] = target
        return mounts

    async def run_judge(self, binding, accepted, development, *, destination, controls, factory):
        """Delegate one stage to shared admission/supervision; no local fallback.

        factory consumes the verified StageInvocation and implements StageBackend.
        The public registry/evaluate_artifact path is preferred for new controllers.
        """
        plan = self.judge_invocation(binding, accepted, development)
        return await run_stage(binding=binding, profile=self.profiles[binding.task_id], package_root=self.root,
                               accepted=accepted, stage_id=plan.stage_id, case_id=plan.case_key,
                               destination=destination, controls=controls, development=development,
                               factory=lambda: factory(plan))

    def decode_handoffs(self, binding, accepted, development, handoffs):
        """Read only the collected report after complete receipt/byte verification."""
        plan = self.judge_invocation(binding, accepted, development)
        reports = []
        for handoff in handoffs:
            if not isinstance(handoff, StageHandoff):
                raise ContractError('D2 reports must come from shared StageHandoff objects')
            receipt = handoff.verify()
            expected = dict(task_id=binding.task_id, case_id=binding.task_id, stage_id='judge',
                            binding_sha256=binding.sha256, profile_sha256=binding.profile_sha256,
                            accepted_receipt_sha256=accepted.receipt_sha256, upstream_receipt_sha256=None,
                            development_cleanup=development.cleanup, status='completed',
                            budget_scope='judge',
                            active_seconds=next(s.data['active_seconds'] for s in self.profiles[binding.task_id].stages if s.stage_id=='judge'),
                            static_inputs={f.path:f.sha256 for f in plan.inputs})
            if any(receipt.get(k) != v for k, v in expected.items()):
                raise ContractError('D2 judge receipt identity/upstream/status/input mismatch')
            if REPORT not in receipt['outputs']:
                raise ContractError('D2 judge did not collect report.json')
            report = json.loads((handoff.directory/'outputs'/REPORT).read_text())
            reports.append(score_case_report(binding.task_id, report, cleanup_confirmed=receipt['cleanup_confirmed'],
                evidence=[{'judge_receipt_sha256':handoff.receipt_sha256,
                           'report_sha256':receipt['outputs'][REPORT],
                           'accepted_receipt_sha256':accepted.receipt_sha256}]))
        return single_case_result(task_id=binding.task_id, case_id=binding.task_id, reports=reports, metric='overall_score')

    def failure_result(self, binding, accepted, development, failure: StageFailure):
        """A failed shared stage cannot yield a numeric reward or cleanup claim."""
        self._accepted(binding, accepted, development)
        if not isinstance(failure, StageFailure):
            raise ContractError('Expected shared StageFailure')
        receipt = failure.receipt
        if any(receipt.get(k) != v for k, v in dict(task_id=binding.task_id, case_id=binding.task_id,
                stage_id='judge', binding_sha256=binding.sha256,
                profile_sha256=binding.profile_sha256, accepted_receipt_sha256=accepted.receipt_sha256).items()):
            raise ContractError('D2 stage failure belongs to another invocation')
        report = CaseReport.from_dict(dict(task_id=binding.task_id, case_id=binding.task_id,
            status='infrastructure_error', cleanup_confirmed=None,
            scores={'overall_score':{'value':None,'unit':'points [0,100]'}}, raw_report=receipt, evidence=[]))
        return single_case_result(task_id=binding.task_id, case_id=binding.task_id, reports=[report], metric='overall_score')
