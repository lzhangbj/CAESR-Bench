"""D8 task integration with the shared C3 recording protocol.

This module owns task selection, named action validation and result projection.
It does not launch a simulator, define a clock, or publish a scientific result.
The injected trusted replayer must execute the original wave1_replay helper;
recording tests replace only its physical action executor with explicit fixtures.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

from caesrbench.harbor.artifact_data import ConfigFile, DataInput, StageDataPlan
from caesrbench.harbor.c3_contract import C3ContractContext
from caesrbench.harbor.c3_public import (RELEASE_MANIFEST, inventory, materialize_binding,
                                       prepare_public, write)
from caesrbench.harbor.c3_modes import (freeze_submission, read_native_reports,
                                       release_frozen_development, run_replay, validate_candidate)
from caesrbench.harbor.c3_session import C3SessionRequest
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import single_case_result
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile
from .d8 import TASKS, audit_profile, case_report, sha256, task_spec, validate_submission


# These are reviewed migration inputs, explicitly not a complete installation.
CONTEXT_SOURCES = (
    'harbor/c3_contract.py', 'harbor/c3_public.py', 'harbor/c3_session.py',
    'harbor/c3_modes.py', 'harbor/tasks/d8.py', 'harbor/tasks/d8_replay.py',
    'tasks/c3_common/effective_contract.py', 'tasks/c3_common/artifact_identity.py',
    'tasks/c3_common/d8_submission.py', 'tasks/c3_common/interface_spec.py',
    'tasks/c3_common/contract_gateway.py',
    'tasks/c3_common/wave1_replay.py', 'tasks/c3_common/wave1_profiles.py',
    'tasks/d8_1_cable_assembly/submission.py',
)


def selected_source_binding(task_id, audited_inventory):
    """Reuse the accepted per-file inventory without re-auditing archives."""
    profile = load_profiles(revision='round7')[task_id]
    row = audited_inventory['tasks'][task_id]
    if row['profile'] != TASKS[task_id].profile:
        raise ContractError('D8 source inventory profile mismatch')
    return TaskBinding(task_id, profile.sha256, audited_inventory['source_worktree_head'],
        FileIdentity(**audited_inventory['task_selector']),
        FileIdentity(**audited_inventory['release_manifest']),
        tuple(FileIdentity(f['path'], f['sha256']) for f in row['public_files']),
        tuple(FileIdentity(f['path'], f['sha256']) for f in row['private_files']), {})


def prepare_runtime_inputs(source_root, repository, destination, task_id):
    """Pin the external manifest and current helper bytes; never install physics."""
    RELEASE_MANIFEST.verify(source_root)
    manifest = json.loads((source_root / RELEASE_MANIFEST.path).read_text())
    destination.mkdir(parents=True, exist_ok=False)
    manifests = []
    paths = ['data/c3/runtime/simulator/manifest.json']
    if task_id == 'D8.3':
        paths.append('data/d8/runtime/jsbsim-1.2.3/manifest.json')
    for path in paths:
        member = FileIdentity(path, manifest['files'][path]['sha256'])
        member.verify(source_root)
        target = destination / 'runtime/source' / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_root / path, target)
        manifests.append(dict(path=path, sha256=member.sha256))
    for name in CONTEXT_SOURCES:
        source = repository / 'src/caesrbench' / name
        target = destination / 'runtime/controller/caesrbench' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if sha256(source) != sha256(target):
            raise ContractError('D8 reviewed helper changed during snapshot')
    write(destination / 'runtime/descriptor.json', dict(
        version='harbor-d8-runtime-inputs-v1', task_id=task_id,
        source_manifests=manifests,
        external_payload_copied=False, runtime_qualified=False,
        controller_snapshot_is_complete_installation=False,
        guest_controller_root='/runtime/controller',
        blockers=['Pinned scientific payload, Python ABI and system libraries require installation.',
                  'Controller dependency closure and explicit context deployment require qualification.',
                  'Production single replay transport, durable admission and independent supervisor are not supplied.']))
    return tuple(FileIdentity(n, h) for n, h in inventory(destination).items())


@dataclass(frozen=True)
class D8ReplayAdapter:
    binding: TaskBinding
    profile: TaskProfile
    package_root: Path
    context: C3ContractContext
    repository: Path

    def verify(self):
        from caesrbench.harbor.verification import published_result
        return published_result('d8.adapter-static-v1',
            [str(self.package_root.resolve()), self.binding.sha256,
             self.profile.sha256, self.context.sha256], self._verify_static)

    def _verify_static(self):
        if self.binding.task_id not in TASKS:
            raise ContractError('D8 adapter requires a D8 task')
        target = load_profiles(revision='round7')[self.binding.task_id]
        if self.profile.sha256 != target.sha256:
            raise ContractError('D8 new sessions require the round7 profile')
        audit_profile(self.profile)
        self.binding.validate_identity(self.profile)
        self.binding.verify(self.package_root, self.profile)
        self.context.verify(profile=self.profile, binding=self.binding,
                            public_root=self.package_root / 'public')

    @property
    def native_submission(self):
        task_id = self.binding.task_id
        spec = task_spec(task_id, self.repository)
        if task_id == 'D8.1':
            from caesrbench.tasks.d8_1_cable_assembly import submission
            return submission
        from caesrbench.tasks.c3_common.d8_submission import Submission
        return Submission(SimpleNamespace(SPEC=spec, PROFILE=TASKS[task_id].profile,
                                          FINAL_MAX_TICKS=TASKS[task_id].max_actions))

    def validate(self, directory):
        return validate_submission(self.binding.task_id, directory, root=self.repository)

    def bind_gateway(self, gateway_type):
        """Bind the original gateway wrapper to this exact explicit contract.

        The caller supplies the native task gateway or a declared recording body;
        resource ownership and the active clock remain with the shared session.
        """
        from caesrbench.tasks.c3_common.contract_gateway import bind
        self.verify()
        return bind(gateway_type, self.context.contract)

    def input_plans(self, mode, frozen=None):
        """Exact static role allowlists, plus accepted bytes and trusted native receipt."""
        stages = ('development', 'development_simulator') if mode == 'development' else ('replay',)
        plans = {}
        for stage in stages:
            # /public is the SDK/agent view; only trusted roles get /simulator or /runtime.
            items = tuple(DataInput('static_' + str(i), 'static', path,
                '/' + path if path.startswith(('public/', 'runtime/', 'metadata/')) else '/simulator/' + path)
                for i, path in enumerate(self.binding.stage_inputs[stage]))
            configs = ()
            if stage == 'replay':
                if frozen is None:
                    raise ContractError('D8 replay input plan requires the frozen bytes')
                accepted = frozen.accepted.verify()
                items += tuple(DataInput('action_' + str(i), 'accepted', f['path'], '/submission/' + f['path'])
                               for i, f in enumerate(accepted['files']))
                # freeze.json is a trusted receipt, not an agent accepted file.
                native = json.loads((frozen.native_directory / frozen.native_receipt.path).read_text())
                configs = (ConfigFile('/submission/freeze.json', native),)
            plans[stage] = StageDataPlan(items, configs, '/output')
        return plans

    def development_request(self, controls):
        self.verify()
        request = C3SessionRequest(self.binding, self.profile, self.package_root, self.context,
            'development', 'fixed_scene', controls, input_plans=self.input_plans('development'))
        request.verify()
        return request

    def _same_request(self, request):
        request.verify()
        if (request.binding.sha256, request.context.sha256, request.profile.sha256) != (
                self.binding.sha256, self.context.sha256, self.profile.sha256):
            raise ContractError('D8 session differs from the adapter binding/context')

    def freeze(self, session, *, source, destination, stop_writers):
        self._same_request(session.request)
        selected = validate_candidate(session, self.validate, source)
        # Revalidation and native freezing happen again after the shared writer stop.
        # There is no new aggregate task cap. Finite transfer protection is separate.
        return freeze_submission(session, source=source, destination=destination,
            allowlist=tuple(f.path for f in selected.files), validator=self.validate,
            native_freezer=self.native_submission.freeze, stop_writers=stop_writers,
            max_bytes=None, max_entries=None)

    async def release_to_replay(self, session, frozen):
        self._same_request(session.request)
        released = await release_frozen_development(session, frozen)
        request = replace(session.request, mode='replay', accepted=frozen.accepted,
            development=released, input_plans=self.input_plans('replay', frozen))
        request.verify()
        frozen.verify(request)
        return request

    async def replay(self, request, frozen, replayer, **execution):
        self._same_request(request)
        if request.mode != 'replay' or request.input_plans != self.input_plans('replay', frozen):
            raise ContractError('D8 final evaluation requires exact replay role inputs')
        return await run_replay(request, frozen, replayer, **execution)

    def decode(self, request, frozen, handoff):
        """Authenticated recording projection; fixture score never becomes primary score."""
        self._same_request(request)
        if request.mode != 'replay':
            raise ContractError('D8 decoder requires the final replay request')
        native = frozen.verify(request)
        receipt = handoff.verify()
        expected = dict(mode='replay', task_id=self.binding.task_id, case_id='fixed_scene',
            binding_sha256=self.binding.sha256, profile_sha256=self.profile.sha256,
            context_sha256=self.context.sha256, accepted_receipt_sha256=frozen.accepted.receipt_sha256)
        if any(receipt.get(k) != v for k, v in expected.items()):
            raise ContractError('D8 replay handoff identity mismatch')
        mode = receipt['mode_evidence']
        if (mode.get('native_freeze_sha256') != frozen.native_receipt.sha256 or
                mode.get('replay_count') != TASKS[self.binding.task_id].replay_count or
                mode.get('shared_replay_seconds') != 1200):
            raise ContractError('D8 replay handoff freeze/count/deadline mismatch')
        replay = read_native_reports(handoff)['replay.json']
        legacy = dict(task_id=self.binding.task_id, status='evaluated', cleanup_confirmed=True,
            score=replay.get('result', {}).get('score'), result=replay.get('result'),
            evaluation=dict(status='passed', cleanup_confirmed=True, frozen=native, replay=replay))
        case = case_report(self.binding.task_id, legacy)
        result = single_case_result(task_id=self.binding.task_id, case_id='fixed_scene',
                                    reports=[case], metric='score')
        projected=dict(scope=receipt['scope'], primary_score=None, scientific_result=False,
            case=case.data, handoff_sha256=handoff.receipt_sha256)
        projected['native_projection' if receipt['production_transport'] else 'fixture_projection']=result.data
        return projected


def prepare_package(source_root, source_binding, repository, destination, *, runtime_files,
                    runtime_root, source_manifest=RELEASE_MANIFEST):
    """Compose shared public/context/binding APIs for any of the five D8 tasks."""
    profile = load_profiles(revision='round7')[source_binding.task_id]
    audit_profile(profile)
    prepared = prepare_public(source_root, destination / 'package', profile, source_manifest=source_manifest)
    public = tuple('public/' + n for n in prepared.receipt()['public_files'])
    trusted = tuple(dict.fromkeys((*public, *(f.path for f in source_binding.private_files),
        *(f.path for f in runtime_files), 'metadata/c3_context.json')))
    entries = dict(development_simulator=f'src/caesrbench/tasks/{TASKS[profile.task_id].folder}/interface.py',
                   replay='src/caesrbench/tasks/c3_common/wave1_replay.py')
    inputs = {s.stage_id: public if s.stage_id == 'development' else
              trusted if s.stage_id in entries else () for s in profile.stages}
    root = destination / 'binding'
    binding = materialize_binding(prepared, source_root, source_binding, root, profile,
        runtime_files=runtime_files, runtime_root=runtime_root, entrypoints=entries, stage_inputs=inputs)
    adapter = D8ReplayAdapter(binding, profile, root, prepared.context, repository)
    adapter.verify()
    return adapter
