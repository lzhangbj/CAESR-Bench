"""Explicit resource leases for D5 shared stages; model-free protocol only.

An internal member is not a StageHandoff. Cross-lease handoffs are published only
once the complete lease has been released. evaluate_artifact supports an explicit
D5.5 fixture registration; the native production group backend remains unwired.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import time
from typing import Protocol

from caesrbench.runtime.allocation_timing import allocation_scope

from .adapters import StageInvocation
from .budgets import Deadline
from .lifecycle import _walk
from .pipeline import StageExecution, StageFailure, StageHandoff
from .schema import ContractError, FileIdentity, canonical_bytes, digest
from . import RUNTIME_CONTRACT_VERSION

GATE_CASE = 'D2_box_diagonal'


def invocation_data(invocation):
    from .artifact_data import plan_data
    return dict(argv=list(invocation.argv),
        inputs=[dict(path=f.path, sha256=f.sha256) for f in invocation.inputs],
        expected_outputs=list(invocation.expected_outputs),
        **({'data_plan':plan_data(invocation.data_plan)} if invocation.data_plan is not None else {}),
        **({'failure_outputs':list(invocation.failure_outputs)} if invocation.failure_outputs is not None else {}))


def group_invocation_sha256(binding, accepted, invocations):
    return digest(dict(schema='harbor-group-plan-v1', binding_sha256=binding.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,
        invocations=[dict(stage_id=i.stage_id, case_id=i.case_key, **invocation_data(i)) for i in invocations]))


def _write(path, value):
    raw = canonical_bytes(value) + b'\n'
    with path.open('xb') as stream:
        stream.write(raw)
    path.chmod(0o444)
    return hashlib.sha256(raw).hexdigest()


def _trusted(path):
    path = Path(path).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Unlinked controller-owned directory required')
    return path


@dataclass(frozen=True)
class LeaseIdentity:
    lease_id: str
    resource_request_sha256: str

    def __post_init__(self):
        if not isinstance(self.lease_id, str) or not self.lease_id:
            raise ContractError('Explicit actual resource lease identity required')
        FileIdentity('resource_request', self.resource_request_sha256)


@dataclass(frozen=True)
class LeaseRelease:
    lease_id: str
    resource_released: bool
    processes_stopped: bool
    evidence: dict

    def __post_init__(self):
        if type(self.resource_released) is not bool or type(self.processes_stopped) is not bool:
            raise ContractError('Lease release and process termination must be explicit')
        canonical_bytes(self.evidence)


@dataclass(frozen=True)
class InternalMember:
    """Quiescent bytes inside a retained lease, never a cross-resource permit."""
    stage_id: str
    lease_id: str
    directory: Path
    files: tuple[FileIdentity, ...]

    def verify(self):
        observed = _walk(self.directory, max_bytes=None, max_entries=None)
        if observed != {identity.path:identity.sha256 for identity in self.files}:
            raise ContractError('Internal member bytes changed while retaining lease')


class GroupBackend(Protocol):
    """Trusted implementation owns one allocation, not one allocation per member.

    Member completion must quiesce writers but retain the allocation. Reused
    plugin/compiler outputs stay immutable through subsequent member execution.
    release must attest the actual allocation deletion, not merely process exit.
    """
    async def allocate(self) -> LeaseIdentity: ...
    async def setup(self, lease: LeaseIdentity) -> dict: ...
    async def execute_member(self, invocation: StageInvocation, lease: LeaseIdentity,
                             seconds: float, *, upstream: InternalMember | None) -> StageExecution: ...
    async def collect_member(self, invocation: StageInvocation, lease: LeaseIdentity,
                             destination: Path) -> None: ...
    async def release(self, lease: LeaseIdentity | None) -> LeaseRelease: ...


@dataclass(frozen=True)
class GlobalGateMember:
    """Released global member evidence, deliberately not a per-case handoff."""
    directory: Path
    receipt_sha256: str

    def verify(self):
        # Reuse file/inventory verification only; this type conveys no existing
        # pipeline permission to treat the demo as an official case.
        value = StageHandoff(self.directory, self.receipt_sha256).verify()
        if value.get('scope') != 'global_gate' or value.get('case_id') != GATE_CASE:
            raise ContractError('Global member scope mismatch')
        return value


@dataclass(frozen=True)
class GroupResult:
    directory: Path
    receipt_sha256: str
    handoffs: tuple[StageHandoff | GlobalGateMember, ...]

    def verify(self):
        FileIdentity('group.json', self.receipt_sha256).verify(self.directory)
        receipt = json.loads((self.directory/'group.json').read_text())
        release = receipt['release']
        if (receipt['status'] not in ('completed', 'candidate_failed')
                or release['resource_released'] is not True or release['processes_stopped'] is not True
                or release['lease_id'] != receipt['lease']['lease_id']):
            raise ContractError('Group resource release is unconfirmed')
        if receipt.get('mode')=='cluster_diagnostic':
            evidence=release.get('evidence',{})
            if receipt.get('task_id')=='D5.2':
                from .d52_native_owner import validate_release
                unit='gate'
            elif receipt.get('task_id')=='D5.5':
                from .d55_native_owner import validate_release
                unit=evidence.get('unit_id')
                cases=receipt.get('official_case_ids',[])
                if (len(cases)!=12 or len(set(cases))!=12 or receipt.get('case_id') not in cases
                        or unit!=f"case_{cases.index(receipt['case_id']):02d}_group"):
                    raise ContractError('Exact D5.5 native group owner unit required')
            else:raise ContractError('Only typed D5.2/D5.5 native groups are admitted')
            if evidence.get('recording_only') is not False:raise ContractError('Native group release cannot be recorded')
            validate_release(evidence.get('independent_owner'),unit_id=unit,lease_id=release['lease_id'],
                scope_sha256=evidence.get('native_owner_scope_sha256'),admission_sha256=receipt['admission_sha256'],require_success=True)
        if [h.receipt_sha256 for h in self.handoffs] != receipt['member_receipts']:
            raise ContractError('Group member identities changed')
        previous = None
        for handoff in self.handoffs:
            member = handoff.verify()
            if (member['lease_id'] != release['lease_id'] or member['group_release_sha256'] != digest(release)
                    or member['upstream_receipt_sha256'] != previous
                    or member['accepted_receipt_sha256'] != receipt['accepted_receipt_sha256']
                    or member['binding_sha256'] != receipt['binding_sha256']):
                raise ContractError('Member lease or identity differs from released group')
            previous = handoff.receipt_sha256
        return receipt


def _validate(binding, profile, invocations, case_id):
    binding.validate_identity(profile)
    from .tasks.d5 import audit_profile
    audit_profile(profile)
    expected = {'D5.5': ('compile', 'execution'), 'D5.2': ('gate_compile', 'gate_rollout')}
    if binding.task_id not in expected or tuple(i.stage_id for i in invocations) != expected[binding.task_id]:
        raise ContractError('Only explicit original D5 shared stage pairs are supported')
    if binding.task_id == 'D5.2':
        if case_id != GATE_CASE or GATE_CASE in binding.case_ids or len(binding.case_ids) != 12:
            raise ContractError('The demo gate is separate from the twelve official cases')
    elif case_id not in binding.case_ids:
        raise ContractError('Group case is outside the official case set')
    stages = {s.stage_id: s for s in profile.stages}
    members = tuple(stages[i.stage_id] for i in invocations)
    first = members[0]
    identities = {f.path:f for f in (*binding.public_files, *binding.private_files, *binding.runtime_files)}
    for index, (invocation, stage) in enumerate(zip(invocations, members)):
        if invocation.data_plan is not None:
            from .artifact_data import validate_plan
            validate_plan(invocation.data_plan, invocation=invocation,
                          earlier_stage_ids=[s.stage_id for s in members[:index]])
        allowed = set(binding.stage_inputs[stage.stage_id])
        if invocation.case_key != case_id or any(
                identities.get(f.path) != f or f.path not in allowed
                for f in invocation.inputs):
            raise ContractError('Group invocation input or case identity mismatch')
        if any(stage.data.get(k) != first.data.get(k) for k in
               ('resource_group', 'budget_scope', 'shared_scope_limit_seconds')):
            raise ContractError('Members must share the original resource lease and deadline')
        if stage.resource_request() != first.resource_request():
            raise ContractError('One lease cannot change resources between members')
    return members, identities


async def _run_group(*, binding, profile, accepted, development, invocations, case_id,
                     package_root, destination, controls, backend, admission, mode, clock, wall_clock,
                     admitted_plan=None, allocation_check=None, on_failure=None):
    if mode=='cluster_diagnostic':
        from .d52_native import D52NativeGate
        from .d55_native_backend import D55NativeGroup
        d52=(type(backend) is D52NativeGate and not backend.recording_only and binding.task_id=='D5.2'
            and backend.provider.admission is admission and backend.provider.plan is admitted_plan)
        d55=(type(backend) is D55NativeGroup and not backend.recording_only and binding.task_id=='D5.5'
            and backend.factory.admission is admission)
        if not (d52 or d55) or clock is not time.monotonic or wall_clock is not time.time:
            raise ContractError('Exact independently supervised D5.2 native gate or D5.5 native group required')
    elif mode != 'model_free_fixture':
        raise ContractError('Production resource-group backend/admission is not wired')
    from .d55_native_backend import D55NativeGroup
    if type(backend) is D55NativeGroup:
        admitted_plan=backend.admitted_plan(admitted_plan)
    invocations = tuple(invocations)
    members, identities = _validate(binding, profile, invocations, case_id)
    from .artifact_admission import ArtifactAdmission
    if not isinstance(admission, ArtifactAdmission):
        raise ContractError('Finite explicit resource-group admission required')
    admission.validate(binding, profile, controls, case_id if binding.task_id == 'D5.5' else None)
    def verify_plan():
        if admitted_plan is None:
            valid = admission.data['invocation_sha256'] == group_invocation_sha256(binding, accepted, invocations)
        elif not isinstance(admitted_plan, dict):
            # The versioned immutable global plan validates its canonical bytes
            # and exact gate invocations once; legacy dict callers retain v1.
            from .artifact_global import D52GlobalPlan
            from .d55_native_plan import D55GroupPlan,D55OperationGroupPlan
            if type(admitted_plan) not in (D52GlobalPlan,D55GroupPlan,D55OperationGroupPlan):
                raise ContractError('Typed global or shared-group plan required')
            valid = admitted_plan.matches_group(binding=binding, profile=profile,
                accepted=accepted, backend_id=backend.backend_id,
                invocations=invocations, admission=admission)
        else:
            identity = dict(schema='harbor-artifact-invocations-v1', binding_sha256=binding.sha256,
                profile_sha256=profile.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
                backend_id=backend.backend_id)
            wanted = [dict(case_id=case_id, stage_id=i.stage_id, **invocation_data(i)) for i in invocations]
            rows = [row for row in admitted_plan.get('rows',[]) if row.get('case_id')==case_id
                    and row.get('stage_id') in [i.stage_id for i in invocations]]
            valid = (digest(admitted_plan)==admission.data['invocation_sha256']
                and all(admitted_plan.get(k)==v for k,v in identity.items()) and rows==wanted)
        if not valid: raise ContractError('Admission does not bind this exact accepted group plan')
    verify_plan()
    if on_failure is not None and not callable(on_failure): raise ContractError('Failure hook must be callable')
    def failed():
        if on_failure is not None:
            try: on_failure()
            except BaseException: pass
    if binding.task_id == 'D5.2' and admission.selected_case_ids != binding.case_ids:
        raise ContractError('Global gate admission must bind all twelve official fanout cases')
    def check_window():
        admission.check_allocation(backend_id=backend.backend_id, scope=mode, now=wall_clock())
    check_window()
    for name in ('allocate', 'setup', 'execute_member', 'collect_member', 'release'):
        if not callable(getattr(backend, name, None)):
            raise ContractError('Explicit resource-group backend protocol required')
    destination = _trusted(destination)
    if destination.exists(): raise ContractError('Group requires a fresh controller destination')
    def verify_inputs():
        verify_plan()
        record = accepted.verify()
        if (record['task_id'], record['profile_sha256'], record['binding_sha256']) != (
                binding.task_id, profile.sha256, binding.sha256):
            raise ContractError('Acceptance differs from group identity')
        development.verify(binding, accepted)
        binding.selector.verify(package_root)
        binding.release_manifest.verify(package_root)
        paths = set().union(*(binding.stage_inputs[s.stage_id] for s in members))
        from .verification import verify_files
        verify_files((identities[path] for path in paths), package_root)
    verify_inputs()
    destination.mkdir(parents=True)
    lease = None
    release = None
    error = None
    records = []
    upstream = None
    group = dict(schema='harbor-resource-group-v1', task_id=binding.task_id,
        binding_sha256=binding.sha256, profile_sha256=profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256, case_id=case_id,
        official_case_ids=list(binding.case_ids),
        mode=mode, production_wired=False, resource_group=members[0].data['resource_group'],
        status='infrastructure_error', skipped_stages=[], member_receipts=[],
        admission_sha256=admission.sha256, invocation_sha256=admission.data['invocation_sha256'],
        integration_status=('model_free_generic_executor' if admitted_plan is not None
                            else 'unwired_special_group_reader_and_judge_route'))
    try:
        check_window()
        if allocation_check is not None: await allocation_check()
        verify_inputs()
        check_window()
        queue_started = clock()
        async with allocation_scope(controls,clock=clock) as allocation_timing: lease = await backend.allocate()
        if allocation_timing is None and clock() >= queue_started+controls.queue_seconds:
            raise TimeoutError('Resource group queue deadline exhausted')
        if not isinstance(lease, LeaseIdentity) or lease.resource_request_sha256 != digest(members[0].resource_request()):
            raise ContractError('Allocation did not establish the requested resource lease')
        group['lease'] = dict(lease_id=lease.lease_id, resource_request_sha256=lease.resource_request_sha256)
        setup_started = clock()
        async with asyncio.timeout(controls.setup_seconds):
            group['setup'] = await backend.setup(lease)
        if clock() >= setup_started+controls.setup_seconds:
            raise TimeoutError('Resource group setup deadline exhausted')
        verify_inputs()
        deadline = Deadline.start(members[0].data['shared_scope_limit_seconds'], now=clock())
        group['deadline_monotonic'] = deadline.end
        hook=getattr(backend,'bind_activity_deadline',None)
        if callable(hook):hook(deadline.end-members[0].data['shared_scope_limit_seconds'],deadline.end)
        for index, (invocation, stage) in enumerate(zip(invocations, members)):
            verify_inputs()
            check_window()
            if allocation_check is not None: await allocation_check()
            verify_inputs()
            check_window()
            if upstream: upstream.verify()
            check_window()
            started = clock()
            remaining = deadline.child_limit(stage.data['active_seconds'], now=started)
            if remaining <= 0: raise TimeoutError('Original group deadline exhausted')
            hook=getattr(backend,'bind_member_deadline',None)
            if callable(hook):hook(invocation,started,started+remaining)
            async with asyncio.timeout(remaining):
                outcome = await backend.execute_member(invocation, lease, remaining, upstream=upstream)
            finished = clock()
            if finished >= started+remaining: raise TimeoutError('Original member/group deadline exhausted')
            if (not isinstance(outcome, StageExecution) or not outcome.process_cleanup_confirmed
                    or outcome.status not in ('completed', 'candidate_failed')):
                raise ContractError('Member infrastructure/process cleanup failure')
            if outcome.status=='candidate_failed' or index==len(invocations)-1:
                hook=getattr(backend,'finish_activity_budget',None)
                if callable(hook):hook(finished)
            verify_inputs()
            if binding.task_id == 'D5.2' and stage.stage_id == 'gate_rollout':
                plugin_sha = records[0]['outputs'].get('candidate.so')
                if (outcome.evidence.get('fixed_plugin_sha256') != plugin_sha
                        or outcome.evidence.get('plugin_readonly') is not True):
                    raise ContractError('Gate backend did not bind the immutable compiled plugin')
            folder = destination/stage.stage_id
            folder.mkdir()
            metadata = {}
            transfer_started = clock()
            async with asyncio.timeout(controls.transfer_seconds):
                await backend.collect_member(invocation, lease, folder/'outputs')
                outputs = _walk(folder/'outputs', max_bytes=None, max_entries=None,
                                protection=controls.transfer, metadata=metadata)
            if clock() >= transfer_started+controls.transfer_seconds:
                raise TimeoutError('Group member transfer deadline exhausted')
            required = invocation.expected_outputs if outcome.status == 'completed' else invocation.failure_outputs
            if required is None: required = invocation.expected_outputs
            if any(not any(p == name or p.startswith(name+'/') for p in outputs) for name in required):
                raise ContractError('Member is missing required output')
            for path in outputs: (folder/'outputs'/path).chmod(0o444 | metadata[path]['executable_bits'])
            records.append(dict(task_id=binding.task_id, case_id=case_id, stage_id=stage.stage_id,
                binding_sha256=binding.sha256, profile_sha256=profile.sha256,
                accepted_receipt_sha256=accepted.receipt_sha256, development_cleanup=development.cleanup,
                budget_scope=stage.data['budget_scope'], resource_request=stage.resource_request(),
                active_seconds=stage.data['active_seconds'], deadline_monotonic=deadline.end,
                effective_deadline_monotonic=started+remaining, started_monotonic=started,
                finished_monotonic=finished, status=outcome.status, execution_evidence=outcome.evidence,
                lease_id=lease.lease_id, process_cleanup_confirmed=True,
                admission_sha256=admission.sha256, scope='global_gate' if binding.task_id=='D5.2' else 'case_group',
                static_inputs={p:identities[p].sha256 for p in binding.stage_inputs[stage.stage_id]},
                outputs=outputs, outputs_metadata=metadata, transfer_protection=controls.transfer.to_dict()))
            upstream = InternalMember(stage.stage_id, lease.lease_id, folder/'outputs',
                                      tuple(FileIdentity(p, sha) for p, sha in outputs.items()))
            if outcome.status == 'candidate_failed':
                group['skipped_stages'] = [s.stage_id for s in members[index+1:]]
                break
        group['status'] = records[-1]['status']
        group['downstream_route'] = ('task_gate_validation_then_fixed_plugin_fanout'
            if binding.task_id == 'D5.2' else 'trusted_judge_with_skipped_execution'
            if group['skipped_stages'] else 'trusted_judge')
    except BaseException as exc:
        error = exc
        failed()
        group.update(status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'infrastructure_error',
                     error_type=type(exc).__name__)
    finally:
        release_task = None
        cleanup_end = time.monotonic()+controls.cleanup_seconds
        try:
            release_task = asyncio.create_task(backend.release(lease))
            while True:
                remaining = cleanup_end-time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Group lease cleanup deadline exhausted')
                try:
                    release = await asyncio.wait_for(asyncio.shield(release_task),remaining)
                    break
                except asyncio.CancelledError as exc:
                    error = exc
                    group['status'] = 'cancelled'
                    failed()
                    if release_task.cancelled(): raise
                    # Join this same in-flight release; never invoke a second
                    # deletion and never publish a handoff after cancellation.
                except TimeoutError:
                    raise
            if time.monotonic() >= cleanup_end:
                raise TimeoutError('Group lease cleanup returned after original deadline')
            if (not isinstance(release, LeaseRelease) or lease is None or release.lease_id != lease.lease_id
                    or release.resource_released is not True or release.processes_stopped is not True):
                raise ContractError('Actual resource lease release is not confirmed')
            group['release'] = dict(lease_id=release.lease_id, resource_released=True,
                                   processes_stopped=True, evidence=release.evidence)
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError): error = exc
            failed()
            group.update(status='infrastructure_error', release_error_type=type(exc).__name__)
            # Cancellation requests do not prove termination. In fixture mode,
            # join this exact release task even if it suppresses cancellation.
            # An uncooperative backend can keep this join pending; no handoff or
            # cleanup success is published. Production groups remain disabled
            # until an independently terminable backend/supervisor exists.
            if release_task is not None and not release_task.done():
                release_task.cancel()
                try:
                    _write(destination/'cleanup-pending.json', dict(
                        status='cleanup_unconfirmed', release_task_terminated=False,
                        production_wired=False, cleanup_deadline_exhausted=time.monotonic()>=cleanup_end,
                        lease_id=lease.lease_id if lease is not None else None))
                except OSError as receipt_error:
                    # A full controller disk must not detach a live release.
                    group['pending_receipt_error_type']=type(receipt_error).__name__
                while not release_task.done():
                    try:
                        await asyncio.shield(release_task)
                    except asyncio.CancelledError as cancelled:
                        if not release_task.done(): error=cancelled
                    except BaseException:
                        break
                _write(destination/'cleanup-drained.json', dict(
                    status='failed_release_joined', release_task_terminated=release_task.done(),
                    release_task_cancelled=release_task.cancelled(), resource_release_confirmed=False))
            # Retrieve a late failure, but never accept a late successful return
            # as evidence that the original cleanup deadline was met.
            if release_task is not None and release_task.done() and not release_task.cancelled(): release_task.exception()
        finally:
            group['release_task_terminated']=release_task is not None and release_task.done()
    handoffs = []
    if group['status'] in ('completed', 'candidate_failed'):
        try:
            verify_inputs()
            for record in records:
                folder = destination/record['stage_id']
                metadata = {}
                actual = _walk(folder/'outputs', max_bytes=None, max_entries=None,
                               protection=controls.transfer, metadata=metadata)
                if actual != record['outputs'] or metadata != record['outputs_metadata']:
                    raise ContractError('Group output changed before actual resource release')
            if binding.task_id == 'D5.2' and len(records) == 2 and records[1]['status'] == 'completed':
                if not records[0]['outputs'].get('candidate.so') or records[0]['outputs']['candidate.so'] != records[1]['outputs'].get('candidate.so'):
                    raise ContractError('Gate executed/transferred a different plugin identity')
            for record in records:
                record.update(schema_version=RUNTIME_CONTRACT_VERSION, cleanup_confirmed=True,
                    cleanup=group['release'], group_release_sha256=digest(group['release']),
                    upstream_receipt_sha256=handoffs[-1].receipt_sha256 if handoffs else None)
                folder = destination/record['stage_id']
                member_type = GlobalGateMember if binding.task_id == 'D5.2' else StageHandoff
                handoffs.append(member_type(folder, _write(folder/'receipt.json', record)))
            group['member_receipts'] = [h.receipt_sha256 for h in handoffs]
        except BaseException as exc:
            error = exc
            failed()
            group.update(status='infrastructure_error', error_type=type(exc).__name__)
    sha = _write(destination/'group.json', group)
    if isinstance(error, asyncio.CancelledError): raise error
    if group['status'] not in ('completed', 'candidate_failed'):
        raise StageFailure('Resource group cannot authorize a cross-lease handoff', group) from error
    result = GroupResult(destination, sha, tuple(handoffs))
    result.verify()
    return result


async def run_resource_group(*, binding, mode='unwired', clock=time.monotonic, wall_clock=time.time, **kwargs):
    """D5.5 compile/execution. On compile failure, only compile is handed off.

    The caller must route that released failure directly to the trusted judge;
    there is deliberately no invented successful execution receipt.
    """
    if binding.task_id != 'D5.5': raise ContractError('Use GlobalGateOnce for D5.2')
    return await _run_group(binding=binding, mode=mode, clock=clock, wall_clock=wall_clock, **kwargs)


class GlobalGateOnce:
    """One durable gate claim per controller run; no implicit rebuild/retry.

    Fanout is authorization metadata, not scheduling or a scientific validator.
    The task-owned validator must supply the actual gate validity decision.
    """
    def __init__(self, root, *, binding, accepted):
        if binding.task_id != 'D5.2' or len(binding.case_ids) != 12 or GATE_CASE in binding.case_ids:
            raise ContractError('D5.2 requires exactly its twelve official cases')
        self.root, self.binding, self.accepted = _trusted(root), binding, accepted
        self.root.mkdir(parents=True, exist_ok=True)

    async def run(self, *, mode='unwired', clock=time.monotonic, wall_clock=time.time, **kwargs):
        if mode=='cluster_diagnostic':
            from .d52_native import D52NativeGate
            backend=kwargs.get('backend')
            if type(backend) is not D52NativeGate or backend.recording_only:
                raise ContractError('Exact native D5.2 gate required')
        elif mode != 'model_free_fixture': raise ContractError('Production global gate is not wired')
        self.accepted.verify()
        _write(self.root/'claim.json', dict(binding_sha256=self.binding.sha256,
            accepted_receipt_sha256=self.accepted.receipt_sha256, case_ids=list(self.binding.case_ids)))
        return await _run_group(binding=self.binding, accepted=self.accepted, case_id=GATE_CASE,
                                destination=self.root/'gate', mode=mode, clock=clock, wall_clock=wall_clock, **kwargs)

    def fanout(self, result, *, gate_valid):
        receipt = result.verify()
        claim = json.loads((self.root/'claim.json').read_text())
        if (result.directory != self.root/'gate' or receipt['binding_sha256'] != self.binding.sha256
                or receipt['accepted_receipt_sha256'] != self.accepted.receipt_sha256
                or claim != dict(binding_sha256=self.binding.sha256,
                    accepted_receipt_sha256=self.accepted.receipt_sha256,case_ids=list(self.binding.case_ids))
                or type(gate_valid) is not bool):
            raise ContractError('Global gate result/claim/decision identity mismatch')
        self.accepted.verify()
        if gate_valid and receipt['status'] != 'completed':
            raise ContractError('Candidate-failed gate cannot authorize probes')
        if not gate_valid:
            return dict(disposition='candidate_invalid_no_probes', case_ids=self.binding.case_ids,
                        gate_receipt_sha256=result.receipt_sha256, primary_score=None)
        plugin = result.handoffs[-1].verify()['outputs'].get('candidate.so')
        if not plugin: raise ContractError('Successful gate lacks fixed plugin')
        return FixedPluginFanout(result, FileIdentity('candidate.so', plugin), self.binding.case_ids,
                                 self.accepted.receipt_sha256)


@dataclass(frozen=True)
class FixedPluginFanout:
    gate: GroupResult
    plugin: FileIdentity
    case_ids: tuple[str, ...]
    accepted_receipt_sha256: str

    def verify_copy(self, case_id, root):
        receipt = self.gate.verify()
        if (case_id not in self.case_ids or tuple(receipt['official_case_ids']) != self.case_ids
                or receipt['accepted_receipt_sha256'] != self.accepted_receipt_sha256
                or self.gate.handoffs[-1].verify()['outputs'].get('candidate.so') != self.plugin.sha256):
            raise ContractError('Probe or plugin differs from fixed gate identity')
        from .tasks.d5 import verify_d52_plugin_copy
        verify_d52_plugin_copy(self.plugin, _trusted(root))
        return dict(case_id=case_id, plugin_sha256=self.plugin.sha256,
                    gate_receipt_sha256=self.gate.receipt_sha256, rebuild_allowed=False)


def verify_d55_group(group, *, binding, profile, accepted, case_id, admission=None, upstream=None):
    """Authenticate the sole supported per-case released group and skip route."""
    if not isinstance(group, GroupResult) or binding.task_id != 'D5.5':
        raise ContractError('Explicit released D5.5 GroupResult required')
    record=group.verify()
    expected=dict(task_id=binding.task_id,binding_sha256=binding.sha256,profile_sha256=profile.sha256,
                  accepted_receipt_sha256=accepted.receipt_sha256,case_id=case_id)
    if any(record.get(k)!=v for k,v in expected.items()):
        raise ContractError('Released group belongs to another case/binding/acceptance')
    if admission is not None and record['admission_sha256']!=admission.sha256:
        raise ContractError('Released group admission differs from judge admission')
    stages={s.stage_id:s for s in profile.stages}
    skipped=record['skipped_stages']
    names=['compile'] if skipped==['execution'] else ['compile','execution'] if not skipped else None
    if names is None or [h.verify()['stage_id'] for h in group.handoffs]!=names:
        raise ContractError('Invalid D5.5 group member/skip sequence')
    if skipped and group.handoffs[0].verify()['status']!='candidate_failed':
        raise ContractError('Only a candidate-failed compile can skip execution')
    for handoff in group.handoffs:
        row=handoff.verify();stage=stages[row['stage_id']]
        files={f.path:f.sha256 for role in binding.stage_files(stage.stage_id).values() for f in role}
        if (any(row.get(k)!=v for k,v in expected.items()) or row['static_inputs']!=files
                or row['resource_request']!=stage.resource_request()
                or row['deadline_monotonic']!=record['deadline_monotonic']
                or row['active_seconds']!=stage.data['active_seconds']
                or row['admission_sha256']!=record['admission_sha256']):
            raise ContractError('D5.5 group member static/resource/time identity mismatch')
    if upstream is not None and (upstream.directory!=group.handoffs[-1].directory
            or upstream.receipt_sha256!=group.handoffs[-1].receipt_sha256):
        raise ContractError('Judge upstream is not the actual released group tail')
    return record
