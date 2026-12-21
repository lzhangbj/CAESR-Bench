"""Trusted artifact stage orchestration, with explicit backend and control quotas.

The backend implements isolation and process termination. This controller enforces
ordering, fixed active deadlines, immutable handoff identities and fail-closed
results. A scripted backend is not evidence that a real environment is qualified.
"""
from __future__ import annotations

import asyncio
from dataclasses import InitVar, asdict, dataclass
import hashlib
import json
from pathlib import Path
import time
from typing import Callable, Protocol

from caesrbench.runtime.allocation_timing import allocation_scope

from . import RUNTIME_CONTRACT_VERSION
from .budgets import Deadline, CumulativeActivityBudget, cumulative_activity_scope
from .lifecycle import AcceptedArtifact, TransferProtection, _walk
from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes, digest, positive


@dataclass(frozen=True, eq=False)
class ControlLimits:
    """Explicit operational protections, not task activity budgets or evidence."""
    queue_seconds: int
    setup_seconds: int
    transfer_seconds: int
    cleanup_seconds: int
    controller_cpu: int
    controller_memory_mib: int
    controller_storage_bytes: int
    transfer: TransferProtection
    pod_create_seconds: InitVar[int | None] = None

    def __post_init__(self, pod_create_seconds):
        for field in ('queue_seconds', 'setup_seconds', 'transfer_seconds', 'cleanup_seconds',
                      'controller_cpu', 'controller_memory_mib', 'controller_storage_bytes'):
            positive(getattr(self, field), field, integer=True)
        if not isinstance(self.transfer, TransferProtection):
            raise ContractError('Transfer protection must be explicit')
        if any(v is None for v in self.transfer.to_dict().values()):
            raise ContractError('Runtime transfer protection requires all measured limits')
        if pod_create_seconds is not None:
            from caesrbench.runtime.allocation_timing import validate_split
            try: validate_split(pod_create_seconds, self.queue_seconds)
            except ValueError as exc: raise ContractError(str(exc)) from exc
        # InitVar preserves legacy dataclasses.asdict bytes. New identities must
        # use to_dict; replace reads this stored value and preserves the opt-in.
        object.__setattr__(self, 'pod_create_seconds', pod_create_seconds)

    @property
    def allocation_seconds(self):
        return self.queue_seconds + (self.pod_create_seconds or 0)

    def to_dict(self):
        value = asdict(self)
        if self.pod_create_seconds is not None:
            value['pod_create_seconds'] = self.pod_create_seconds
        return value

    def __eq__(self, other):
        return type(other) is type(self) and self.to_dict() == other.to_dict()

    def __hash__(self):
        return hash(canonical_bytes(self.to_dict()))



@dataclass(frozen=True)
class StageExecution:
    status: str
    process_cleanup_confirmed: bool
    evidence: dict

    def __post_init__(self):
        if self.status not in ('completed', 'candidate_failed', 'infrastructure_error', 'unknown'):
            raise ContractError('Unknown execution outcome')
        if type(self.process_cleanup_confirmed) is not bool:
            raise ContractError('Process cleanup must be explicit')
        canonical_bytes(self.evidence)


class StageBackend(Protocol):
    async def prepare(self) -> dict: ...
    async def execute(self, seconds: float) -> StageExecution: ...
    async def collect(self, destination: Path) -> None: ...
    async def close(self) -> dict: ...


@dataclass(frozen=True)
class ReleasedDevelopment:
    """Trusted controller record; writer quiescence alone is insufficient."""
    binding_sha256: str
    accepted_receipt_sha256: str
    cleanup: dict

    def verify(self, binding, accepted):
        if (self.binding_sha256 != binding.sha256 or self.accepted_receipt_sha256 != accepted.receipt_sha256
                or self.cleanup.get('cleanup_confirmed') is not True):
            raise ContractError('Development resource release is not confirmed for this acceptance')
        canonical_bytes(self.cleanup)


@dataclass(frozen=True)
class StageHandoff:
    directory: Path
    receipt_sha256: str

    def verify(self) -> dict:
        FileIdentity('receipt.json', self.receipt_sha256).verify(self.directory)
        receipt = json.loads((self.directory/'receipt.json').read_text())
        if receipt['status'] not in ('completed', 'candidate_failed') or receipt['cleanup_confirmed'] is not True:
            raise ContractError('Unsuccessful stage cannot authorize a handoff')
        metadata = {}
        actual = _walk(self.directory/'outputs', max_bytes=None, max_entries=None,
                       protection=TransferProtection(**receipt['transfer_protection']), metadata=metadata)
        if actual != receipt['outputs'] or metadata != receipt['outputs_metadata']:
            raise ContractError('Stage output changed after collection')
        return receipt


class StageFailure(ContractError):
    def __init__(self, message, receipt):
        super().__init__(message)
        self.receipt = receipt


def validate_admission(binding, profile, controls=None, diagnostic_plan=None, case_id=None):
    """An explicit diagnostic scope does not promote the formal runtime profile."""
    if diagnostic_plan is None:
        binding.validate_runtime(profile)
        return
    from .artifact_admission import ArtifactAdmission
    if isinstance(diagnostic_plan, ArtifactAdmission):
        diagnostic_plan.validate(binding, profile, controls, case_id)
        return
    from .diagnostics import DiagnosticPlan
    if not isinstance(diagnostic_plan, DiagnosticPlan):
        raise ContractError('An explicit DiagnosticPlan is required')
    binding.validate_identity(profile)
    data = diagnostic_plan.data
    if (binding.task_id != 'D4.1' or data['binding_sha256'] != binding.sha256
            or data['profile_sha256'] != profile.sha256
            or tuple(data['official_case_ids']) != binding.case_ids):
        raise ContractError('Diagnostic binding/profile identity mismatch')
    if controls is not None and controls != diagnostic_plan.limits.control_limits():
        raise ContractError('Diagnostic control protections differ from the plan')
    if case_id is not None and case_id not in diagnostic_plan.selected_case_ids:
        raise ContractError('Case outside diagnostic selection')
    for name, expected in data['activity'].items():
        actual = next((s.data for s in profile.stages if s.stage_id == name), None)
        if actual is None or any(actual[k] != v for k, v in expected.items()):
            raise ContractError('Diagnostic stage resources/time changed')


async def prepare_backend(backend, controls, *, diagnostic=False, clock=time.monotonic):
    """Scheduling and readiness have separate deadlines in diagnostic mode."""
    if not diagnostic:
        if controls.pod_create_seconds is not None:
            raise ContractError('Split timing requires separate native allocation and setup')
        end = clock() + controls.queue_seconds + controls.setup_seconds
        async with asyncio.timeout(controls.queue_seconds + controls.setup_seconds):
            allocation = await backend.prepare()
        if clock() >= end:
            raise TimeoutError('Preparation protection deadline exceeded')
        return allocation
    if not callable(getattr(backend, 'allocate', None)) or not callable(getattr(backend, 'setup', None)):
        raise ContractError('Diagnostic backend requires independent allocation and setup')
    queue_start = clock()
    async with allocation_scope(controls,clock=clock) as allocation_timing:
        allocation = await backend.allocate()
    scheduled = clock()
    if allocation_timing is None and scheduled >= queue_start + controls.queue_seconds:
        raise TimeoutError('Queue protection deadline exceeded')
    # Native backends start this deadline at PodScheduled, before allocate returns.
    end = min(getattr(backend, 'setup_deadline', None) or float('inf'),
              scheduled + controls.setup_seconds)
    if end <= clock():
        raise TimeoutError('Setup protection deadline expired before readiness')
    async with asyncio.timeout(end - clock()):
        ready = await backend.setup()
    if clock() >= end:
        raise TimeoutError('Setup protection deadline exceeded')
    return dict(allocation=allocation, readiness=ready, queue_started_monotonic=queue_start,
                scheduled_monotonic=scheduled, setup_deadline_monotonic=end,
                ready_monotonic=clock(), independent_queue_setup=True)


async def run_stage(*, binding: TaskBinding, profile: TaskProfile, package_root: Path,
                    accepted: AcceptedArtifact, stage_id: str, case_id: str,
                    destination: Path, controls: ControlLimits,
                    factory: Callable[[], StageBackend], upstream: StageHandoff | None = None,
                    development: ReleasedDevelopment | None = None,
                    deadline: Deadline | None = None, clock=time.monotonic,
                    diagnostic_plan=None, _on_failure: Callable[[], None] | None = None,
                    _start_shared_scope: bool = False, data_predecessors=None,
                    resolved_data=None, released_group=None, released_global=None) -> StageHandoff:
    """One stage, no implicit retry. A shared scope supplies the same deadline.

    Queue/setup precedes the activity clock. Runtime preparation that belongs to
    task execution must be inside backend.execute, not backend.prepare. Output
    transfer and resource cleanup have independent bounded protections.
    The internal synchronous failure observer runs before cleanup so sibling
    stages can stop new allocations without interrupting this stage's cleanup.
    """
    if _on_failure is not None and not callable(_on_failure):
        raise ContractError('Stage failure observer must be callable')
    if type(_start_shared_scope) is not bool:
        raise ContractError('Shared scope start must be explicit')
    validate_admission(binding, profile, controls, diagnostic_plan, case_id)
    if case_id not in binding.case_ids:
        raise ContractError('Case outside bound case set')
    stages = {s.stage_id: s for s in profile.stages}
    if stage_id not in stages:
        raise ContractError('Stage outside bound profile')
    stage = stages[stage_id]
    stage.resource_request()  # Unknown allocation must fail before construction.
    positive(stage.data['active_seconds'], 'stage active_seconds')
    destination = Path(destination)
    if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('Stage destination must be absent and have trusted ancestors')
    artifact = accepted.verify()
    if (artifact['task_id'], artifact['profile_sha256'], artifact.get('binding_sha256')) != (
            binding.task_id, profile.sha256, binding.sha256):
        raise ContractError('Acceptance belongs to another task/profile')
    parent = upstream.verify() if upstream else None
    if released_global is not None:
        if stage_id!='execution' or released_group is not None:
            raise ContractError('Global gate release applies only to its independent execution case')
        from .artifact_global import verify_d52_global
        verify_d52_global(released_global,binding=binding,profile=profile,accepted=accepted,
                          case_id=case_id,admission=diagnostic_plan,upstream=upstream)
    if parent and ((parent['binding_sha256'], parent['accepted_receipt_sha256']) != (
            binding.sha256, accepted.receipt_sha256) or (parent['case_id']!=case_id and released_global is None)):
        raise ContractError('Upstream case/binding/artifact identity mismatch')
    data_predecessors = {} if data_predecessors is None else dict(data_predecessors)
    ancestors, pending = set(), list(stage.data['depends_on'])
    while pending:
        name = pending.pop()
        if name not in ancestors:
            ancestors.add(name)
            pending.extend(stages[name].data['depends_on'])
    if not set(data_predecessors) <= ancestors:
        raise ContractError('Data handoff is not an earlier stage ancestor')
    def verify_data():
        if released_global is not None:
            verify_d52_global(released_global,binding=binding,profile=profile,accepted=accepted,
                              case_id=case_id,admission=diagnostic_plan,upstream=upstream)
        if released_group is not None:
            from .artifact_groups import verify_d55_group
            verify_d55_group(released_group,binding=binding,profile=profile,accepted=accepted,
                             case_id=case_id,admission=diagnostic_plan,upstream=upstream)
        for name, handoff in data_predecessors.items():
            row = handoff.verify()
            expected = dict(task_id=binding.task_id, profile_sha256=profile.sha256,
                binding_sha256=binding.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
                case_id=case_id, stage_id=name)
            if any(row.get(k) != value for k,value in expected.items()):
                raise ContractError('Data predecessor case/binding/acceptance identity mismatch')
        if resolved_data is not None:
            from .artifact_data import ResolvedData
            if not isinstance(resolved_data, ResolvedData):
                raise ContractError('Trusted resolved stage data required')
            resolved_data.verify()
    verify_data()
    prerequisites = [stages[s] for s in stage.data['depends_on']]
    if len([s for s in prerequisites if s.data['kind'] not in ('prepare', 'development')]) > 1:
        raise ContractError('Multiple execution predecessors require a multi-handoff controller')
    if any(s.data['kind'] not in ('prepare', 'development') for s in prerequisites) and parent is None:
        raise ContractError('Stage requires a verified predecessor handoff')
    if any(s.data['kind'] == 'development' for s in prerequisites):
        if development is None:
            raise ContractError('Stage requires development resource release')
        development.verify(binding, accepted)
    if stage.data.get('requires_previous_resource_release') and parent is None:
        raise ContractError('Stage requires a verified predecessor handoff')
    group_receipt = None
    if released_group is not None:
        from .artifact_groups import verify_d55_group
        if stage_id != 'judge': raise ContractError('Released group route only applies to the independent judge')
        group_receipt = verify_d55_group(released_group,binding=binding,profile=profile,
            accepted=accepted,case_id=case_id,admission=diagnostic_plan,upstream=upstream)
    if parent and parent['stage_id'] not in stage.data['depends_on']:
        if not (group_receipt is not None and group_receipt['skipped_stages']==['execution']
                and parent['stage_id']=='compile' and parent['status']=='candidate_failed'):
            raise ContractError('Unexpected predecessor stage')
    shared_stages = [s for s in profile.stages if s.data['budget_scope'] == stage.data['budget_scope']]
    scope_limit = stage.data.get('shared_scope_limit_seconds', stage.data['active_seconds'])
    cumulative = None
    if cumulative_activity_scope(profile, stage_id):
        if deadline is not None or _start_shared_scope:
            raise ContractError('Cumulative judge activity cannot use a shared wall deadline')
        scope_sha = digest(dict(binding_sha256=binding.sha256, profile_sha256=profile.sha256,
            accepted_receipt_sha256=accepted.receipt_sha256, case_id=case_id,
            budget_scope=stage.data['budget_scope'], limit_seconds=scope_limit))
        if parent and parent['budget_scope'] == stage.data['budget_scope']:
            cumulative = CumulativeActivityBudget.resume(scope_sha, scope_limit, parent)
        elif stage_id == shared_stages[0].stage_id:
            cumulative = CumulativeActivityBudget(scope_sha, scope_limit)
        else:
            raise ContractError('Cumulative judge activity requires its original predecessor ledger')
        if cumulative.remaining_seconds <= 0:
            raise TimeoutError('Cumulative activity exhausted before backend construction')
    if _start_shared_scope:
        ancestors, pending = set(), list(stage.data['depends_on'])
        while pending:
            name = pending.pop()
            if name not in ancestors:
                ancestors.add(name)
                pending.extend(stages[name].data['depends_on'])
        if (deadline is not None or len(shared_stages) < 2
                or any(s.stage_id in ancestors for s in shared_stages)):
            raise ContractError('Only the first stage may start an original shared deadline')
    if deadline is not None and deadline.remaining(now=clock()) <= 0:
        raise TimeoutError('Original shared deadline expired before backend construction')
    if len(shared_stages) > 1 and cumulative is None:
        if deadline is None and not _start_shared_scope:
            raise ContractError('Shared budget scope requires its original deadline')
        if parent and parent['budget_scope'] == stage.data['budget_scope'] and (
                deadline is None or deadline.end != parent['deadline_monotonic']):
            raise ContractError('Shared budget deadline cannot be reset')
        if deadline is not None and deadline.end > clock() + scope_limit:
            raise ContractError('Shared budget deadline exceeds its scope limit')
    identities = {f.path: f for f in (*binding.public_files, *binding.private_files, *binding.runtime_files,
                                    binding.selector, binding.release_manifest)}
    selected = {p: identities[p] for p in binding.stage_inputs[stage_id]}
    from .verification import verify_files
    verify_files(selected.values(), package_root)
    destination.mkdir(parents=True)
    receipt = dict(schema_version=RUNTIME_CONTRACT_VERSION, task_id=binding.task_id,
        case_id=case_id, stage_id=stage_id, binding_sha256=binding.sha256,
        profile_sha256=profile.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
        upstream_receipt_sha256=upstream.receipt_sha256 if upstream else None,
        development_cleanup=development.cleanup if development else None,
        **(dict(data_predecessor_receipts={name:h.receipt_sha256 for name,h in data_predecessors.items()},
                resolved_data_sha256=resolved_data.sha256 if resolved_data else None)
           if data_predecessors or resolved_data is not None else {}),
        budget_scope=stage.data['budget_scope'],
        static_inputs={p: f.sha256 for p, f in selected.items()},
        status='infrastructure_error', cleanup_confirmed=False,
        active_seconds=stage.data['active_seconds'], outputs={},
        diagnostic_plan_sha256=diagnostic_plan.sha256 if diagnostic_plan else None,
        transfer_protection=controls.transfer.to_dict(), resource_request=stage.resource_request())
    if released_group is not None:
        receipt['resource_group_receipt_sha256'] = released_group.receipt_sha256
        receipt['skipped_stages'] = group_receipt['skipped_stages']
    if released_global is not None:
        receipt['global_gate_receipt_sha256'] = released_global.receipt_sha256
    if cumulative is not None:
        receipt['activity_budget_before'] = dict(scope_sha256=cumulative.scope_sha256,
            limit_seconds=cumulative.limit_seconds, consumed_seconds=cumulative.consumed_seconds,
            remaining_seconds=cumulative.remaining_seconds,
            previous_receipt_sha256=upstream.receipt_sha256 if upstream else None)
    backend = None
    error = None
    def notify_failure():
        if _on_failure is not None:
            try:
                _on_failure()
            except BaseException as exc:
                # An observer must never bypass resource cleanup or its receipt.
                receipt['failure_observer_error_type'] = type(exc).__name__
    try:
        backend = factory()
        receipt['allocation'] = await prepare_backend(backend, controls,
            diagnostic=diagnostic_plan is not None, clock=clock)
        # Preparation must not have changed any accepted or bound input bytes.
        accepted.verify()
        if upstream: upstream.verify()
        verify_data()
        verify_files(selected.values(), package_root)
        started = clock()
        active = (Deadline.start(cumulative.remaining_seconds, now=started) if cumulative is not None else
                  deadline or Deadline.start(scope_limit if _start_shared_scope else stage.data['active_seconds'], now=started))
        effective = Deadline(min(active.end, started + stage.data['active_seconds']))
        remaining = effective.remaining(now=started)
        if remaining <= 0:
            raise TimeoutError('Original stage deadline expired')
        receipt['deadline_monotonic'] = active.end
        receipt['effective_deadline_monotonic'] = effective.end
        receipt['started_monotonic'] = started
        bind_deadline=getattr(backend,'bind_activity_deadline',None)
        if callable(bind_deadline):bind_deadline(started,effective.end)
        activity_timeout = asyncio.timeout(remaining)
        if binding.task_id == "D6.5":
            from .d65_timeout_backend import pipeline_timeout
            activity_timeout = pipeline_timeout(backend, remaining, effective.end)
        try:
            async with activity_timeout:
                if binding.task_id == "D6.5":
                    from .d65_timeout_backend import bind_pipeline_timeout
                    bind_pipeline_timeout(backend, activity_timeout, binding=binding, profile=profile, accepted=accepted,
                        stage_id=stage_id, case_id=case_id, started=started, deadline=effective.end)
                outcome = await backend.execute(remaining)
        finally:
            receipt['finished_monotonic'] = clock()
            if cumulative is not None:
                receipt['activity_budget'] = cumulative.record(stage_id=stage_id,
                    previous_receipt_sha256=upstream.receipt_sha256 if upstream else None,
                    started=started, finished=receipt['finished_monotonic'])
        observed = clock()
        if effective.remaining(now=observed) <= 0:
            completed_cleanup = False
            if binding.task_id == 'D5.4':
                from .d54_native_backend import completion_after_deadline
                completed_cleanup = completion_after_deadline(backend, binding=binding, profile=profile, accepted=accepted,
                    stage_id=stage_id, case_id=case_id, started=started, deadline=effective.end,
                    observed=observed, outcome=outcome)
            elif binding.task_id == "D6.5":
                from .d65_timeout_backend import completion_after_deadline
                completed_cleanup = completion_after_deadline(backend, binding=binding, profile=profile, accepted=accepted,
                    stage_id=stage_id, case_id=case_id, started=started, deadline=effective.end,
                    observed=observed, outcome=outcome)
            if not completed_cleanup:
                raise TimeoutError('Execution returned after original deadline')
        if not isinstance(outcome, StageExecution) or not outcome.process_cleanup_confirmed:
            raise ContractError('Execution process cleanup not confirmed')
        verify_data()
        receipt['execution_evidence'] = outcome.evidence
        if outcome.status not in ('completed', 'candidate_failed'):
            raise ContractError('Uncertain or infrastructure execution outcome')
        if outcome.status == 'candidate_failed' and stage.data['kind'] == 'judge':
            raise ContractError('Scorer failure is infrastructure failure')
        outputs = destination/'outputs'
        transfer_deadline = Deadline.start(controls.transfer_seconds, now=clock())
        def check_transfer():
            if transfer_deadline.remaining(now=clock()) <= 0:
                raise TimeoutError('Transfer protection deadline exceeded')
        async with asyncio.timeout(controls.transfer_seconds):
            await backend.collect(outputs)
            receipt['outputs'] = _walk(outputs, max_bytes=None, max_entries=None,
                                       protection=controls.transfer, check_active=check_transfer)
        for path in receipt['outputs']:
            (outputs/path).chmod(0o444)
        metadata = {}
        if _walk(outputs, max_bytes=None, max_entries=None, protection=controls.transfer,
                 metadata=metadata, check_active=check_transfer) != receipt['outputs']:
            raise ContractError('Outputs changed during collection')
        check_transfer()
        receipt['outputs_metadata'] = metadata
        receipt['status'] = outcome.status
    except BaseException as exc:
        error = exc
        receipt['status'] = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'infrastructure_error'
        receipt['error_type'] = type(exc).__name__
        notify_failure()
    finally:
        if backend is not None:
            try:
                cleanup_deadline = Deadline.start(controls.cleanup_seconds, now=clock())
                async with asyncio.timeout(controls.cleanup_seconds):
                    cleanup = await backend.close()
                receipt['cleanup'] = cleanup
                receipt['cleanup_confirmed'] = (isinstance(cleanup, dict) and cleanup.get('cleanup_confirmed') is True
                                                and cleanup_deadline.remaining(now=clock()) > 0)
            except BaseException as exc:
                receipt['cleanup_error_type'] = type(exc).__name__
        if receipt['cleanup_confirmed'] is not True:
            receipt['status'] = 'infrastructure_error'
            notify_failure()
        raw = canonical_bytes(receipt) + b'\n'
        (destination/'receipt.json').write_bytes(raw)
        (destination/'receipt.json').chmod(0o444)
    if isinstance(error, asyncio.CancelledError):
        raise error
    if receipt['status'] not in ('completed', 'candidate_failed'):
        raise StageFailure('Stage failed; primary result is unavailable', receipt) from error
    handoff = StageHandoff(destination, hashlib.sha256(raw).hexdigest())
    handoff.verify()
    return handoff
