"""D7 task-side C3 recording integration; never launches a World or a provider.

The source-preparation API in d7 remains historical. New sessions explicitly use
round7, the shared paired lifecycle and the original online tool dispatcher.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath

from caesrbench.harbor.artifact_data import DataInput, StageDataPlan
from caesrbench.harbor.c3_contract import C3ContractContext
from caesrbench.harbor.c3_modes import OnlineTerminalReceipt, read_native_reports, run_online
from caesrbench.harbor.c3_public import RELEASE_MANIFEST, prepare_public, materialize_binding
from caesrbench.harbor.c3_session import C3SessionRequest
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding
from caesrbench.tasks.c3_common.online_runner import OnlineTools, OnlineEpisodeEnded
from caesrbench.tasks.c3_common.effective_contract import resolve
from caesrbench.tasks.d4_3_cloth.cluster_tools import DevelopmentResourceLimit, READ_FILE

from .d7 import TASKS, PREFIX, decode_source_report


def role_inputs(binding):
    """Exact static projection, with no controller metadata on the agent side.

    These are data destinations, not an implicit executable installation. The
    simulator's selected frozen source and reviewed controller delta stay in
    distinct trees. Production composition/launch is a separate shared gate.
    """
    plans = {}
    for role in ('development', 'development_simulator'):
        inputs = []
        for index, name in enumerate(binding.stage_inputs[role]):
            if name.startswith('public/'):
                guest = '/' + name
            elif name.startswith(('runtime/', 'metadata/')):
                guest = '/stage/' + name
            else:
                guest = '/stage/source/' + name
            inputs.append(DataInput(f'file_{index:04d}', 'static', name, guest))
        plans[role] = StageDataPlan(tuple(inputs), output_root='/output')
    return plans


def prepare_task(task_id, *, source_root, source_inventory, destination,
                 runtime_root, runtime_files, source_manifest=RELEASE_MANIFEST):
    """Consume the prior D7 allowlist and shared exporter for one complete task.

    Runtime files are explicit, reviewed inputs (possibly descriptors), never
    guessed or silently borrowed from the host. The release itself is read-only.
    """
    if task_id not in TASKS:
        raise ContractError('D7 task required')
    profile = load_profiles(revision='round7')[task_id]
    source_root, destination = Path(source_root), Path(destination)
    source_manifest.verify(source_root)
    manifest = json.loads((source_root / source_manifest.path).read_text())
    selected = json.loads(Path(source_inventory).read_text())
    row = selected['tasks'][task_id]
    private = {}
    for group in ('private_task', 'shared_source'):
        for item in row['inventory'][group]:
            if not item['path'].startswith(PREFIX):
                raise ContractError('D7 inventory must name the selected release')
            name = item['path'][len(PREFIX):]
            if manifest['files'].get(name, {}).get('sha256') != item['sha256']:
                raise ContractError('D7 source inventory differs from selected release')
            private[name] = FileIdentity(name, item['sha256'])
    public = tuple(FileIdentity(p, r['sha256']) for p, r in manifest['files'].items()
                   if p.startswith(f'public/{task_id}/'))
    selector = 'doc/release/task_spec/C3_CURRENT.json'
    source_binding = TaskBinding(task_id, profile.sha256, selected['source_commit'],
        FileIdentity(selector, manifest['files'][selector]['sha256']), source_manifest,
        public, tuple(private.values()), {})
    if destination.exists() or destination.is_symlink():
        raise ContractError('Fresh D7 task destination required')
    prepared = prepare_public(source_root, destination / 'package', profile, source_manifest=source_manifest)
    names = tuple('public/' + name for name in prepared.receipt()['public_files'])
    trusted = tuple(dict.fromkeys((*names, *private, *(f.path for f in runtime_files),
                                  'metadata/c3_context.json')))
    entry = 'src/caesrbench/tasks/' + TASKS[task_id].directory + '/' + TASKS[task_id].interface
    binding = materialize_binding(prepared, source_root, source_binding,
        destination / 'binding', profile, runtime_files=tuple(runtime_files), runtime_root=runtime_root,
        entrypoints={'development_simulator': entry},
        stage_inputs={s.stage_id: names if s.stage_id == 'development' else
                      trusted if s.stage_id == 'development_simulator' else () for s in profile.stages})
    adapter = D7OnlineAdapter(binding, destination / 'binding', prepared.context)
    adapter.verify()
    return adapter, prepared


class SessionOnlineTools(OnlineTools):
    """Keep original tool validation/dispatch/recording, replace transport only."""
    def __init__(self, session):
        super().__init__(session, session.request.package_root / 'public',
                         session.directory / 'tools', deadline=session.active_clock.deadline.end)
        self.session = session

    def remaining(self):
        return self.session.remaining()

    async def guest(self, argv, seconds=None):
        result = await self.session.execute(argv, seconds)
        if result.get('status') == 'resource_limit' or result.get('resource_failure'):
            raise DevelopmentResourceLimit(result)
        return result

    async def read_feedback(self, path, limit=2 * 1024**2):
        # Original inspect_image writes this bounded JSON envelope inside /work.
        # Execute the original no-follow reader in the guest through the shared
        # transport; never resolve a guest path on the controller filesystem.
        p = PurePosixPath(path)
        if '..' in p.parts or not p.is_relative_to('/work/feedback'):
            raise ContractError('Online image feedback requires /work/feedback')
        result = await self.session.execute(('python3', '-c', READ_FILE, '/work',
                                            str(p.relative_to('/work')), str(limit)),
                                           min(30, self.remaining()))
        raw = result.get('stdout')
        if result.get('exit_code') != 0 or not isinstance(raw, str) or len(raw.encode()) > limit:
            raise ContractError('Online feedback transfer is incomplete or oversized')
        return raw


async def drive_agent(session, agent):
    """Original next_action/OnlineTools loop on one shared fixed deadline.

    run_online owns wait_live_operation, cancellation, finalize and cleanup.
    Both provider wait and tool wait are covered for all five D7 tasks. Nothing
    here creates a provider, accepts an artifact, or starts another clock.
    """
    tools = SessionOnlineTools(session)
    feedback = None
    while session.remaining() > 0:
        context = dict(task=session.request.binding.task_id, task_path='/public/TASK.md',
                       tool_guide='/public/INTERFACE.md',
                       finalization_guidance='Read /public/AGENT_INSTRUCTIONS.md and /public/EVALUATION.md. '
                       'One live episode; finish is optional early stopping, without a submission package.')
        context.update(session.time_context())
        context.pop('remaining_seconds', None)  # notices/get_time own numeric time delivery
        action = await agent.next_action(context, feedback)
        # A terminal could arrive while next_action was pending. The shared
        # watcher handles blocked operations; also check immediately before any
        # newly returned action, including finish/stop.
        status = await session.online_status()
        if status['ended']:
            raise OnlineEpisodeEnded(status)
        if action.get('type') in ('finish', 'stop'):
            return {'reason': 'finish' if action['type'] == 'finish' else 'agent_stop'}
        if action.get('type') == 'get_time':
            feedback = session.get_time()
            continue
        try:
            feedback = await tools.execute(action)
        except DevelopmentResourceLimit:
            return {'reason': 'resource_limit'}
    return {'reason': 'stage_timeout'}


@dataclass(frozen=True)
class D7OnlineAdapter:
    binding: TaskBinding
    package_root: Path
    context: C3ContractContext

    @property
    def profile(self):
        return load_profiles(revision='round7')[self.binding.task_id]

    def verify(self):
        if self.binding.task_id not in TASKS:
            raise ContractError('D7 task required')
        self.binding.validate_identity(self.profile)
        self.binding.verify(self.package_root, self.profile)
        from caesrbench.harbor.verification import published_result
        published_result('d7.context-static-v1',
            [str(self.package_root.absolute()), self.binding.sha256,
             self.profile.sha256, self.context.sha256],
            lambda: self.context.verify(profile=self.profile, binding=self.binding,
                                        public_root=self.package_root / 'public'))
        # Execute the native explicit-context resolver, never its old defaults.
        contract = resolve(self.profile.data['profile'], context=self.context.native)
        if contract.active_stage_seconds != 3600 or contract.final_evaluation_seconds is not None:
            raise ContractError('D7 requires one fixed 3600-second live episode')
        return contract

    def request(self, controls):
        self.verify()
        request = C3SessionRequest(self.binding, self.profile, self.package_root, self.context,
            'online', 'live_episode', controls, input_plans=role_inputs(self.binding))
        request.verify()
        return request

    async def run(self, agent, *, controls, admission, backend, directory, **runtime):
        request = self.request(controls)
        async def driver(session):
            return await drive_agent(session, agent)
        terminal = await run_online(request, driver, admission=admission, backend=backend,
                                    directory=directory, **runtime)
        return terminal, self.decode(terminal)

    def decode(self, terminal):
        self.verify()
        if not isinstance(terminal, OnlineTerminalReceipt):
            raise ContractError('D7 needs an authenticated OnlineTerminalReceipt')
        receipt = terminal.verify()
        expected = dict(task_id=self.binding.task_id, case_id='live_episode', mode='online',
                        binding_sha256=self.binding.sha256, profile_sha256=self.profile.sha256,
                        context_sha256=self.context.sha256, accepted_receipt_sha256=None)
        if any(receipt.get(key) != value for key, value in expected.items()):
            raise ContractError('D7 terminal identity differs from this execution context')
        reports = read_native_reports(terminal)
        result = reports['world-result.json']
        if result.get('termination_reason') != receipt['terminal'].get('reason'):
            raise ContractError('Native terminal reason differs from trusted session terminal')
        if result.get('control_ticks', 0) and receipt['terminal'].get('last_complete_action') is None:
            raise ContractError('Completed native actions have no trusted last complete action')
        decoded = decode_source_report(self.binding.task_id, dict(task_id=self.binding.task_id,
            status='resource_limit' if result.get('termination_reason') in ('stage_timeout', 'resource_limit')
                   else 'evaluated', cleanup_confirmed=receipt['cleanup_confirmed'], result=result))
        # Keep the scientific report and original gate/unit, while preventing a
        # diagnostic projection from masquerading as a qualified evaluation.
        return dict(task_id=self.binding.task_id, case_id='live_episode',
            scope=receipt['scope'], production_transport=receipt['production_transport'], primary_score=None,
            native_projection=decoded, native_reports=reports,
            last_complete_action=receipt['terminal']['last_complete_action'],
            terminal_receipt_sha256=terminal.receipt_sha256,
            context_sha256=self.context.sha256, runtime_qualified=False)
