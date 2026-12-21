"""Typed per-case cloth factory over the shared ordinary stage backend.

A production registration requires an already-running independent case owner
and its exact finite admission. Legacy batch owners/scopes are never accepted.
"""
import time

from .artifact import ArtifactRegistration
from .c2_ordinary_backend import OrdinaryFactory, OrdinaryBackend
from .c2_ordinary_runtime import selected_profile
from .c2_ordinary_native import installed_adapter
from .d43_case_owner import CaseOwnerClient
from .schema import ContractError, digest
from .tasks.d4_case_config import VERSION


class D43CaseFactory(OrdinaryFactory):
    def __init__(self, runtime, *, owner=None, **kwargs):
        binding, profile = kwargs['binding'], kwargs['profile']
        if (binding.task_id != 'D4.3' or profile.sha256 != selected_profile('D4.3', revision=VERSION).sha256
                or len(binding.case_ids) != 12 or tuple(kwargs['case_ids']) != tuple(binding.case_ids)):
            raise ContractError('Exact complete twelve-case cloth factory required')
        if kwargs.get('transport_factory') is None and owner is not None:
            if type(owner) is not CaseOwnerClient:
                raise ContractError('Independent per-case parent owner required')
            owner.check()
            if (owner.scope['binding_sha256'] != binding.sha256 or owner.scope['profile_sha256'] != profile.sha256
                    or tuple(owner.scope['case_ids']) != tuple(binding.case_ids)):
                raise ContractError('Case owner binding/profile differs')
        elif kwargs.get('transport_factory') is not None and owner is not None:
            raise ContractError('Recording transport cannot consume a production owner')
        self.owner = owner
        self.owner_admission = None
        super().__init__(runtime, **kwargs)
        self.backend_id = 'native-d43-per-case-v1:' + digest(self.backend_id)

    def bind_admission(self, admission):
        if self.owner is None or self.owner_admission is not None:
            raise ContractError('Case owner admission binds exactly once')
        admission.validate(self.binding, self.profile)
        row = admission.data
        if (admission.sha256 != self.owner.scope['admission_sha256'] or row['backend_id'] != self.backend_id
                or row['scope'] != 'cluster_diagnostic' or row['case_chain_slots'] != 2
                or tuple(admission.selected_case_ids) != self.case_ids
                or row['not_before'] != self.owner.scope['not_before'] or row['expires_at'] != self.owner.scope['expires_at']):
            raise ContractError('Case owner differs from finite two-chain admission')
        self.owner_admission = admission

    def verify_controller(self):
        super().verify_controller()
        if self.transport_factory is None:
            if self.owner is None:raise ContractError('Independent per-case parent owner required before allocation')
            self.owner.check()
            if self.owner_admission is None:raise ContractError('Case owner has no authenticated admission')
            self.owner_admission.check_allocation(backend_id=self.backend_id, scope='cluster_diagnostic')

    def __call__(self, request):
        # Reuse the shared exact invocation/resource validation before selecting
        # the subclass that attaches parent-owned activity/release evidence.
        if (request.binding != self.binding or request.profile.sha256 != self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id, request.invocation.stage_id)) != request.invocation):
            raise ContractError('Cloth request differs from admitted case/stage')
        if self.owner is not None and request.accepted.receipt_sha256 != self.owner.scope['accepted_receipt_sha256']:
            raise ContractError('Case owner accepted artifact changed')
        return D43CaseBackend(request, self)


class D43CaseBackend(OrdinaryBackend):
    async def allocate(self):
        owner = self.factory.owner
        if owner is not None:owner.before_allocate(self.request.case_id, self.stage.stage_id, self.directory)
        return await super().allocate()

    def bind_activity_deadline(self, started, deadline):
        import math
        if (getattr(self, '_activity_deadline', None) is not None
                or any(type(v) not in (int,float) or not math.isfinite(v) for v in (started,deadline))
                or not started < deadline <= started + self.stage.data['active_seconds']):
            raise ContractError('Case pipeline activity deadline cannot reset or extend')
        self._activity_deadline = (started, deadline)
        if self.factory.owner is not None:
            self.factory.owner.begin(self.request.case_id, self.stage.stage_id, started, deadline)

    async def execute(self, seconds):
        owner = self.factory.owner
        if owner is not None and getattr(self, '_activity_deadline', None) is None:
            raise ContractError('Case activity requires the original pipeline deadline')
        result = await super().execute(seconds)
        if owner is not None:owner.finish(self.request.case_id, self.stage.stage_id)
        return result

    async def close(self):
        result = await super().close()
        if self.factory.owner is not None and self.transport is not None:
            proof = await self.factory.owner.release(self.request.case_id, self.stage.stage_id)
            result.update(cleanup_confirmed=proof['cleanup_confirmed'], independent_case_release=proof)
        return result


def supports_per_case(registration):
    factory = registration.backend_factory
    return (type(factory) is D43CaseFactory and registration.binding == factory.binding
            and registration.profile.sha256 == factory.profile.sha256 and registration.backend_id == factory.backend_id
            and ((registration.scope == 'model_free_fixture' and factory.transport_factory is not None and factory.owner is None)
                 or (registration.scope == 'cluster_diagnostic' and factory.transport_factory is None
                     and type(factory.owner) is CaseOwnerClient and factory.owner_admission is not None)))


def registration(*, binding, profile, package_root, accepted, runtime, scheduling, creation_ledger,
                 case_ids, gate, owner=None, admission=None, transport_factory=None, continuation=None):
    if transport_factory is None and type(owner) is not CaseOwnerClient:
        raise ContractError('Independent per-case parent owner required')
    adapter, capture, reports = installed_adapter(package_root, binding, profile)
    if not adapter.plan.per_case_cloth:raise ContractError('New cloth registration cannot consume a batch plan')
    factory = D43CaseFactory(runtime, binding=binding, profile=profile,
        invocations=adapter.post_submit_stages(binding, accepted.verify()), case_ids=case_ids, launch_check=gate,
        scheduling=scheduling, creation_ledger=creation_ledger, capture_bytes=capture,
        owner=owner, transport_factory=transport_factory, continuation=continuation)
    if owner is not None:
        if admission is None:raise ContractError('Production case registration requires bound admission')
        factory.bind_admission(admission)
    elif admission is not None:raise ContractError('Recording registration does not accept production owner admission')
    result = ArtifactRegistration(binding, profile, adapter, factory.backend_id, factory,
        'model_free_fixture' if transport_factory is not None else 'cluster_diagnostic', reports, gate)
    if owner is not None:
        from .artifact import invocation_plan
        if (accepted.receipt_sha256 != owner.scope['accepted_receipt_sha256']
                or digest(invocation_plan(result, accepted)) != admission.data['invocation_sha256']):
            raise ContractError('Case owner accepted invocation identity changed')
    return result


def planning_registration(*, binding, profile, package_root, accepted, runtime, scheduling,
                          creation_ledger, case_ids, gate, continuation=None):
    """Inert production identity for issuing a fresh admission before owner startup.

    Call invocation_plan(row, accepted, planning_only=True). The default
    dispatcher rejects this row; no backend can allocate until registration()
    reconstructs the same identity with a live owner and the issued admission.
    """
    adapter, capture, reports = installed_adapter(package_root, binding, profile)
    if not adapter.plan.per_case_cloth:raise ContractError('Static case planning cannot consume batch metadata')
    factory = D43CaseFactory(runtime, binding=binding, profile=profile,
        invocations=adapter.post_submit_stages(binding, accepted.verify()), case_ids=case_ids,
        launch_check=gate, scheduling=scheduling, creation_ledger=creation_ledger, capture_bytes=capture, continuation=continuation)
    return ArtifactRegistration(binding, profile, adapter, factory.backend_id, factory,
        'cluster_diagnostic', reports, gate)


def owner_scope(planning_row, accepted, admission, *, root, evaluation_destination):
    """Parent-side scope for a newly issued admission; creates no files/resources.

    Publish as case-owner-scope.json, start CaseOwnerService in the parent,
    then reconstruct registration() in its monitored worker using CaseOwnerClient.
    The independent controller must retain its own whole-job/phase watchdog.
    """
    import os
    from .artifact import invocation_plan
    from .artifact_groups import _trusted
    from .d43_case_owner import SCHEMA, validate_scope, process_start
    factory = planning_row.backend_factory
    if (type(factory) is not D43CaseFactory or factory.owner is not None or factory.transport_factory is not None
            or planning_row.scope != 'cluster_diagnostic'):
        raise ContractError('Exact inert production case planning registration required')
    root, destination = _trusted(root), _trusted(evaluation_destination)
    if not destination.is_relative_to(root) or not factory.creation_ledger.is_relative_to(root):
        raise ContractError('Case evaluation/creation ledger must remain inside owner root')
    admission.validate(planning_row.binding, planning_row.profile)
    data = admission.data
    if (data['scope'] != 'cluster_diagnostic' or data['backend_id'] != factory.backend_id
            or data['case_chain_slots'] != 2 or tuple(admission.selected_case_ids) != factory.case_ids
            or data['invocation_sha256'] != digest(invocation_plan(planning_row, accepted, planning_only=True))):
        raise ContractError('Parent case scope requires its exact fresh two-chain admission')
    scope = dict(schema=SCHEMA, owner_pid=os.getpid(), owner_start=process_start(os.getpid()),
        binding_sha256=factory.binding.sha256, profile_sha256=factory.profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256, admission_sha256=admission.sha256,
        case_ids=list(factory.case_ids), case_chain_slots=2, post_units=24,
        audit_directories={c+'/'+s:str(destination/c/(s+'_backend')/'backend') for c in factory.case_ids for s in ('execution','judge')},
        not_before=data['not_before'], expires_at=data['expires_at'], cleanup_seconds=data['controls']['cleanup_seconds'])
    return validate_scope(scope)
