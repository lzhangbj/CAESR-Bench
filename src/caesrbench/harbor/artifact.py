"""Maintainer-owned artifact dispatch and authenticated report loading.

Adapters describe commands and interpret native scores. Only this controller
chooses a registered backend, issues stage receipts and constructs the two
decode_result mappings. Registration is explicit; there are no default task
backends, host execution fallbacks, model calls or qualification changes.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import inspect
import json
from pathlib import Path
import re
import time
from types import MappingProxyType
from typing import Callable, Mapping

from .adapters import StageInvocation
from .artifact_admission import ArtifactAdmission
from .artifact_data import (ResolvedData, plan_data as data_plan_data, referenced_stages,
                            resolve_data, validate_plan as validate_data_plan)
from .budgets import Deadline, cumulative_activity_scope
from .lifecycle import AcceptedArtifact
from .pipeline import ReleasedDevelopment, StageHandoff, run_stage, validate_admission
from .results import CaseReport, EvaluationResult, gate_cases
from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path


@dataclass(frozen=True)
class BackendRequest:
    """Trusted allocation input, never passed wholesale to an agent container.

    Static mounts retain public/private/runtime/metadata roles. Dynamic artifacts
    are explicit receipt objects; a backend must expose only needed payloads,
    never the controller receipt tree or credentials. No namespace is inferred
    from a dimension number or from an untrusted native report.
    """
    binding: object
    profile: object
    invocation: StageInvocation
    case_id: str
    package_root: Path
    accepted: AcceptedArtifact
    upstream: StageHandoff | None
    directory: Path
    controls: object
    static_mounts: Mapping[str, FileIdentity]
    resource_request: Mapping
    predecessors: Mapping[str, StageHandoff] = field(default_factory=lambda: MappingProxyType({}))
    data: ResolvedData | None = None


@dataclass(frozen=True)
class GroupBackendRequest:
    """One explicitly registered lease implementation for an ordered stage pair."""
    members: tuple[BackendRequest, ...]
    directory: Path
    backend_id: str


@dataclass(frozen=True)
class ArtifactRegistration:
    binding: object
    profile: object
    adapter: object
    backend_id: str
    backend_factory: Callable[[BackendRequest], object]
    scope: str
    report_outputs: Mapping[str, tuple[str, ...]]
    allocation_authorizer: Callable | None = None
    resource_group_factory: Callable[[GroupBackendRequest], object] | None = None
    candidate_failure_invocations: Mapping[tuple[str,str], StageInvocation] | None = None
    execution_resume: object = None
    resume_runtime_identity: Mapping | None = None
    terminal_policy: object = None


class ArtifactRegistry:
    """An explicit trusted registry keyed by full binding identity, not D4.1."""
    def __init__(self):
        self._items = {}

    def register(self, registration: ArtifactRegistration):
        if not isinstance(registration, ArtifactRegistration):
            raise ContractError('Explicit ArtifactRegistration required')
        r = registration
        r.binding.validate_identity(r.profile)
        _validate_layout(r.binding, r.profile)
        if r.profile.data['execution_mode'] != 'artifact':
            raise ContractError('Only artifact mode is supported by this registry')
        if r.scope not in ('model_free_fixture', 'cluster_diagnostic'):
            raise ContractError('Unknown artifact backend capability')
        if not isinstance(r.backend_id, str) or not r.backend_id.strip() or not callable(r.backend_factory):
            raise ContractError('Named trusted backend factory required')
        if r.scope == 'cluster_diagnostic' and not callable(r.allocation_authorizer):
            raise ContractError('Cluster allocation requires an independent authorizer')
        for name in ('post_submit_stages', 'decode_result'):
            if not callable(getattr(r.adapter, name, None)):
                raise ContractError('Adapter missing ' + name)
        stages = {s.stage_id: s for s in r.profile.stages}
        reports = {}
        if not isinstance(r.report_outputs, Mapping) or not r.report_outputs:
            raise ContractError('Explicit native report output selection required')
        for stage_id, paths in r.report_outputs.items():
            if stage_id not in stages or stages[stage_id].data['kind'] != 'judge':
                raise ContractError('Native score reports must originate in a trusted judge stage')
            if isinstance(paths, (str, bytes)) or not paths or len(set(paths)) != len(paths):
                raise ContractError('Native report paths must be a nonempty unique collection')
            for path in paths:
                relative_path(path)
            reports[stage_id] = tuple(paths)
        key = r.binding.sha256
        if key in self._items:
            raise ContractError('Binding already registered; no implicit factory replacement')
        if r.execution_resume is not None:
            from .artifact_resume import CompletedExecutionResume
            if (not isinstance(r.execution_resume,CompletedExecutionResume) or r.binding.task_id not in ('D4.1','D4.2')
                    or r.scope!='cluster_diagnostic' or r.resource_group_factory is not None):
                raise ContractError('Only finite native D4 completed-execution resume is supported')
            if not isinstance(r.resume_runtime_identity,Mapping):
                raise ContractError('Resume requires the unchanged scientific runtime identity')
        if r.terminal_policy is not None:
            from .artifact_terminal import D1TerminalPolicy
            if (not isinstance(r.terminal_policy,D1TerminalPolicy)
                    or r.resource_group_factory is not None or r.execution_resume is not None):
                raise ContractError('Explicit ordinary-chain D1 terminal policy required')
            r.terminal_policy.verify(r.binding,r.profile)
        branches = r.candidate_failure_invocations
        if r.resource_group_factory is not None:
            from .d55_native_backend import D55Factory,D55NativeGroupFactory
            native=(type(r.backend_factory) is D55Factory and type(r.resource_group_factory) is D55NativeGroupFactory
                and r.resource_group_factory.factory is r.backend_factory and not r.backend_factory.recording_only
                and r.backend_id==r.backend_factory.backend_id)
            if (r.binding.task_id != 'D5.5' or not callable(r.resource_group_factory)
                    or r.scope != 'model_free_fixture' and not (r.scope=='cluster_diagnostic' and native)):
                raise ContractError('Exact independently supervised native or explicit model-free D5.5 group required')
        if r.resource_group_factory is not None and branches is None:
            raise ContractError('D5.5 group registration requires complete trusted judge failure branches')
        if branches is not None:
            d54_native = False
            if r.binding.task_id == 'D5.4':
                from .d54_native_backend import supports_inner_isolation
                d54_native = supports_inner_isolation(r)
            if (r.resource_group_factory is None and not d54_native) or not isinstance(branches, Mapping):
                raise ContractError('Failure branches require an explicit group or exact D54 split factory')
            if set(branches) != {(case,'judge') for case in r.binding.case_ids}:
                raise ContractError('Every official D5.5 case needs an explicit trusted judge failure branch')
            for (case, name), invocation in branches.items():
                _validate_invocation(invocation,r.binding,r.profile)
                if invocation.case_key != case or invocation.stage_id != name:
                    raise ContractError('Failure branch case or stage mismatch')
            branches=MappingProxyType(dict(branches))
        # Snapshot caller-owned mutable mappings.
        self._items[key] = ArtifactRegistration(r.binding, r.profile, r.adapter,
            r.backend_id, r.backend_factory, r.scope, MappingProxyType(reports), r.allocation_authorizer,
            r.resource_group_factory, branches, r.execution_resume,
            json.loads(canonical_bytes(r.resume_runtime_identity)) if r.resume_runtime_identity is not None else None,
            r.terminal_policy)

    def resolve(self, binding):
        try:
            r = self._items[binding.sha256]
        except KeyError as exc:
            raise ContractError('No explicitly registered artifact backend for this binding') from exc
        if r.binding.to_dict() != binding.to_dict():
            raise ContractError('Registered binding changed')
        return r


def _post_stages(profile):
    """One dependency chain per case; reject unsupported DAGs before allocation."""
    remaining = {s.stage_id: s for s in profile.stages
                 if s.data['kind'] not in ('prepare', 'development', 'transfer', 'cleanup', 'summary')}
    if not remaining:
        raise ContractError('Artifact profile has no post-submit stages')
    ordered = []
    while remaining:
        ready = [s for s in remaining.values()
                 if not (set(s.data['depends_on']) & set(remaining))]
        if len(ready) != 1:
            raise ContractError('Artifact controller requires one explicit case stage chain')
        stage = ready[0]
        predecessors = set(stage.data['depends_on']) & {s.stage_id for s in ordered}
        if predecessors != ({ordered[-1].stage_id} if ordered else set()):
            raise ContractError('Multiple or nonadjacent predecessors require a multi-handoff controller')
        ordered.append(stage)
        del remaining[stage.stage_id]
    if ordered[-1].data['kind'] != 'judge':
        raise ContractError('Artifact chain must end at an independent judge')
    return ordered


def _validate_layout(binding, profile):
    # Stable identities need not be filesystem paths. This controller supports
    # single safe components only, and rejects unsupported layouts up front.
    for name in (*binding.case_ids, *(stage.stage_id for stage in profile.stages)):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
            raise ContractError('Case/stage identity is not a safe directory component')
    if set(binding.case_ids) & {'admission.json', 'invocations.json', 'report.json', 'incomplete.json'}:
        raise ContractError('Case identity collides with controller metadata')
    stages = [stage.stage_id for stage in _post_stages(profile)]
    paths = stages + [name + '_backend' for name in stages] + ['prune.json', 'prune.tmp', 'trusted_reports.json']
    if len(set(paths)) != len(paths):
        raise ContractError('Stage identity collides with backend or retention metadata')


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError('Native report contains duplicate JSON keys')
        result[key] = value
    return result


def _validate_invocation(invocation, binding, profile):
    if not isinstance(invocation, StageInvocation):
        raise ContractError('Adapter must return StageInvocation objects')
    if invocation.stage_id not in binding.stage_inputs:
        raise ContractError('Invocation stage not bound')
    if (not isinstance(invocation.argv, tuple) or not invocation.argv
            or any(not isinstance(s, str) or not s or '\x00' in s for s in invocation.argv)):
        raise ContractError('Invocation argv must be a nonempty string tuple, without shell expansion')
    if not isinstance(invocation.inputs, tuple) or any(not isinstance(f, FileIdentity) for f in invocation.inputs):
        raise ContractError('Invocation static inputs must be FileIdentity tuples')
    files = {f.path: f for group in binding.stage_files(invocation.stage_id).values() for f in group}
    supplied = {f.path: f for f in invocation.inputs}
    if (len(supplied) != len(invocation.inputs)
            or any(files.get(name) != file for name, file in supplied.items())
            or binding.entrypoints.get(invocation.stage_id) not in supplied):
        raise ContractError('Invocation inputs must match bound identities and include the stage entrypoint')
    if not isinstance(invocation.expected_outputs, tuple) or not invocation.expected_outputs:
        raise ContractError('Invocation needs explicit output paths')
    if len(set(invocation.expected_outputs)) != len(invocation.expected_outputs):
        raise ContractError('Duplicate invocation output')
    for path in invocation.expected_outputs:
        relative_path(path)
    if invocation.failure_outputs is not None:
        if (not isinstance(invocation.failure_outputs, tuple)
                or len(set(invocation.failure_outputs)) != len(invocation.failure_outputs)):
            raise ContractError('Explicit unique candidate failure output paths required')
        for path in invocation.failure_outputs:
            relative_path(path)
    if invocation.case_key is not None and invocation.case_key not in binding.case_ids:
        raise ContractError('Invocation has an unknown case identity')


def execution_support(profile, *, resource_groups=False, registration=None):
    """Exact preflight boundaries, not scientific or runtime qualification.

    A sequential ordering does not prove that independent Pod stages implement
    a shared resource lease, a task-global gate or a nested learner sandbox.
    """
    ordered = _post_stages(profile)
    issues = []
    groups = {}
    inner_isolation = False
    if profile.task_id == 'D5.4' and registration is not None:
        from .d54_native_backend import supports_inner_isolation
        if type(registration) is ArtifactRegistration and registration.profile.sha256 != profile.sha256:
            raise ContractError('Inner isolation registration/profile mismatch')
        inner_isolation = supports_inner_isolation(registration)
    if profile.task_id == 'D6.5' and registration is not None:
        from .d65_artifact_backend import supports_inner_isolation
        if type(registration) is ArtifactRegistration and registration.profile.sha256 != profile.sha256:
            raise ContractError('Inner isolation registration/profile mismatch')
        inner_isolation = supports_inner_isolation(registration)
    for stage in ordered:
        groups.setdefault(stage.data['resource_group'], []).append(stage.stage_id)
        if stage.data.get('inner_limits') and not (inner_isolation and stage.stage_id=='execution'):
            issues.append(dict(code='inner_isolation_not_implemented', stage_ids=[stage.stage_id]))
    for names in groups.values():
        if len(names) > 1 and not (resource_groups and profile.task_id=='D5.5'
                                             and names==['compile','execution']):
            issues.append(dict(code='shared_resource_lease_not_implemented', stage_ids=names))
    if profile.task_id == 'D4.3':
        from .registry import load_profiles
        from .tasks.d4_case_config import case_profile
        from .tasks.d4_adapter import D4ArtifactAdapter
        per_case = (type(registration) is ArtifactRegistration
                    and type(registration.adapter) is D4ArtifactAdapter
                    and registration.profile.sha256 == profile.sha256
                    and profile.sha256 == case_profile(load_profiles(revision='round2')['D4.3']).sha256
                    and registration.adapter.plan.profile.sha256 == profile.sha256
                    and registration.adapter.plan.binding == registration.binding
                    and registration.adapter.plan.per_case_cloth)
        from .d43_case_native import supports_per_case
        if not (per_case and supports_per_case(registration)):
            code = ('per_case_backend_not_implemented' if per_case
                    else 'batch_execution_and_judge_not_implemented')
            issues.append(dict(code=code, stage_ids=['execution', 'judge']))
    if profile.task_id == 'D5.2':
        issues.append(dict(code='global_gate_fanout_not_implemented', stage_ids=['gate_compile', 'gate_rollout']))
    return dict(supported=not issues, issues=issues)


def build_invocations(registration, accepted, *, planning_only=False):
    """Validate the entire task plan before any backend construction.

    case_key=None broadcasts the same command plan to each case. Each execution
    still receives only its own dynamic handoff. Stage commands are maintainer
    code; this API never calls an old task launcher or interprets argv as shell.
    """
    r = registration
    receipt = accepted.verify()
    if (receipt.get('task_id'), receipt.get('binding_sha256'), receipt.get('profile_sha256')) != (
            r.binding.task_id, r.binding.sha256, r.profile.sha256):
        raise ContractError('Acceptance identity differs from registered task')
    support = execution_support(r.profile, resource_groups=r.resource_group_factory is not None,
                                registration=r)
    if planning_only:
        from .d43_case_native import D43CaseFactory
        if (type(r.backend_factory) is not D43CaseFactory or r.scope != 'cluster_diagnostic'
                or r.backend_factory.transport_factory is not None or r.backend_factory.owner is not None):
            raise ContractError('Static planning requires an inert exact D43 production factory')
    if not support['supported'] and not planning_only:
        raise ContractError('Artifact execution capability unavailable: ' +
                            ', '.join(row['code'] for row in support['issues']))
    ordered = _post_stages(r.profile)
    stage_ids = {s.stage_id for s in ordered}
    plan = r.adapter.post_submit_stages(r.binding, receipt)
    if inspect.isawaitable(plan):
        raise ContractError('Invocation construction must be synchronous and model-free')
    rows = {}
    for invocation in plan:
        _validate_invocation(invocation, r.binding, r.profile)
        if invocation.data_plan is not None:
            earlier = [s.stage_id for s in ordered[:next((i for i,s in enumerate(ordered) if s.stage_id == invocation.stage_id), 0)]]
            validate_data_plan(invocation.data_plan, invocation=invocation, earlier_stage_ids=earlier)
        if invocation.stage_id not in stage_ids:
            raise ContractError('Post-submit plan cannot recreate development or preparation')
        cases = r.binding.case_ids if invocation.case_key is None else (invocation.case_key,)
        for case in cases:
            key = (case, invocation.stage_id)
            if key in rows:
                raise ContractError('Duplicate case/stage invocation')
            rows[key] = invocation
        if not set(r.report_outputs.get(invocation.stage_id, ())) <= set(invocation.expected_outputs):
            raise ContractError('Native report selection is not a declared stage output')
    if set(rows) != {(case, stage) for case in r.binding.case_ids for stage in stage_ids}:
        raise ContractError('Invocation plan must cover every bound case and post-submit stage')
    for key, branch in (r.candidate_failure_invocations or {}).items():
        original=rows[key]
        if (branch.inputs!=original.inputs or branch.expected_outputs!=original.expected_outputs
                or branch.failure_outputs!=original.failure_outputs):
            raise ContractError('Judge branch must retain the declared static/output contract')
        if branch.data_plan is not None:
            if not referenced_stages(branch.data_plan) <= {'compile'}:
                raise ContractError('Compile-failure judge branch cannot reference skipped execution')
            validate_data_plan(branch.data_plan, invocation=branch,
                               earlier_stage_ids=[s.stage_id for s in ordered if s.stage_id!='judge'])
    return tuple(ordered), rows


def invocation_plan(registration, accepted, *, planning_only=False):
    """Canonical private plan, bound into admission before dispatch."""
    _, rows = build_invocations(registration, accepted, planning_only=planning_only)
    return _plan_data(registration, accepted, rows)


def _plan_data(registration, accepted, rows):
    from .artifact_groups import invocation_data
    if registration.binding.task_id=='D5.4':
        from .d54_native_backend import D54Factory,supports_inner_isolation
        if type(registration.backend_factory) is D54Factory:
            if not supports_inner_isolation(registration):raise ContractError('Exact D54 isolation plan required')
            from .d54_native_plan import factor
            return dict(**factor(registration.binding,rows,registration.candidate_failure_invocations),
                binding_sha256=registration.binding.sha256,profile_sha256=registration.profile.sha256,
                accepted_receipt_sha256=accepted.receipt_sha256,backend_id=registration.backend_id)
    if registration.binding.task_id=='D5.5':
        from .d55_native_backend import D55Factory,D55NativeGroupFactory
        if type(registration.backend_factory) is D55Factory:
            from .d55_native_plan import factor
            if (type(registration.resource_group_factory) is not D55NativeGroupFactory
                    or registration.resource_group_factory.factory is not registration.backend_factory
                    or registration.execution_resume is not None or registration.terminal_policy is not None):
                raise ContractError('Exact D5.5 shared-lease compact plan required')
            return dict(**factor(registration.binding,rows,registration.candidate_failure_invocations),
                binding_sha256=registration.binding.sha256,profile_sha256=registration.profile.sha256,
                accepted_receipt_sha256=accepted.receipt_sha256,backend_id=registration.backend_id)
    if registration.binding.task_id in ('D5.1','D5.3'):
        from .d5_native_backend import D5Factory
        if type(registration.backend_factory) is D5Factory:
            from .d5_native_plan import factor
            if any((registration.execution_resume,registration.terminal_policy,registration.candidate_failure_invocations)):
                raise ContractError('D5 v2 ordinary plan does not admit resume, terminal or alternate group branches')
            return dict(**factor(registration.binding,rows),binding_sha256=registration.binding.sha256,
                profile_sha256=registration.profile.sha256,accepted_receipt_sha256=accepted.receipt_sha256,
                backend_id=registration.backend_id)
    return dict(schema='harbor-artifact-invocations-v1', binding_sha256=registration.binding.sha256,
        profile_sha256=registration.profile.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
        backend_id=registration.backend_id,
        **({'resume':registration.execution_resume.identity} if registration.execution_resume is not None else {}),
        **({'terminal_policy':registration.terminal_policy.identity} if registration.terminal_policy is not None else {}),
        rows=[dict(case_id=case, stage_id=stage,
            argv=list(invocation.argv), inputs=[dict(path=f.path, sha256=f.sha256) for f in invocation.inputs],
            expected_outputs=list(invocation.expected_outputs),
            **({"data_plan": data_plan_data(invocation.data_plan)} if invocation.data_plan is not None else {}),
            **({"failure_outputs": list(invocation.failure_outputs)} if invocation.failure_outputs is not None else {}),
            **({'candidate_failure_invocation':invocation_data(registration.candidate_failure_invocations[case,stage])}
               if registration.candidate_failure_invocations and (case,stage) in registration.candidate_failure_invocations else {}))
            for (case, stage), invocation in sorted(rows.items())])


def static_mounts(binding, stage_id, selected_inputs=None):
    """Deterministic role-separated namespaces, including metadata when selected."""
    selected = None if selected_inputs is None else set(selected_inputs)
    return MappingProxyType({f'/inputs/{role}/{file.path}': file
        for role, files in binding.stage_files(stage_id).items() for file in files
        if selected is None or file in selected})


class _AuthorizedBackend:
    """Check shared stop and finite authorization at the allocation boundary."""
    def __init__(self, backend, check):
        self.backend, self.check = backend, check
        setter = getattr(backend, "set_allocation_check", None)
        if callable(setter):
            setter(check)

    @property
    def setup_deadline(self):
        return getattr(self.backend, 'setup_deadline', None)

    async def allocate(self):
        await self.check()
        return await self.backend.allocate()

    async def setup(self):
        return await self.backend.setup()

    async def prepare(self):
        await self.check()
        return await self.backend.prepare()

    def bind_activity_deadline(self, started, deadline):
        hook=getattr(self.backend,'bind_activity_deadline',None)
        if callable(hook):
            result=hook(started,deadline)
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):result.close()
                raise ContractError('Activity deadline hook must be synchronous')

    async def execute(self, seconds):
        return await self.backend.execute(seconds)

    async def collect(self, destination):
        return await self.backend.collect(destination)

    async def close(self):
        return await self.backend.close()


def read_reports(*, binding, profile, accepted, development, handoffs, report_outputs,
                 selected_case_ids=None, max_report_bytes=16 * 1024**2, resource_groups=None,
                 terminal_policy=None, terminal_decisions=None):
    """Authenticate complete stage chains before parsing any native score JSON.

    reports[case_id][stage_id][relative_output] is the unchanged native JSON.
    lifecycle.cases[case_id].stages contains trusted stage receipts, separately
    from reports; its cleanup_confirmed never comes from scorer JSON.
    """
    if type(max_report_bytes) is not int or max_report_bytes <= 0:
        raise ContractError('Explicit finite native report read limit required')
    binding.validate_identity(profile)
    acceptance = accepted.verify()
    if (acceptance.get('task_id'), acceptance.get('profile_sha256'), acceptance.get('binding_sha256')) != (
            binding.task_id, profile.sha256, binding.sha256):
        raise ContractError('Report reader acceptance identity mismatch')
    development.verify(binding, accepted)
    cases = tuple(binding.case_ids if selected_case_ids is None else selected_case_ids)
    if not cases or len(set(cases)) != len(cases) or not set(cases) <= set(binding.case_ids):
        raise ContractError('Report reader case scope mismatch')
    ordered = _post_stages(profile)
    judges = {stage.stage_id for stage in ordered if stage.data['kind'] == 'judge'}
    if not isinstance(report_outputs, Mapping) or not report_outputs or not set(report_outputs) <= judges:
        raise ContractError('Report selection must name bound trusted judge stages')
    group_records={}
    terminal_records={}
    if terminal_decisions:
        from .artifact_terminal import ArtifactTerminalDecision
        if not set(terminal_decisions)<=set(cases) or resource_groups:
            raise ContractError('Terminal decisions must belong to this ordinary case chain')
        for case,decision in terminal_decisions.items():
            if not isinstance(decision,ArtifactTerminalDecision):raise ContractError('Typed terminal decision required')
            terminal_records[case]=decision.verify(policy=terminal_policy,binding=binding,profile=profile,
                accepted=accepted,case_id=case,handoffs={k:v for k,v in handoffs.items() if k[0]==case})
    if resource_groups is not None:
        from .artifact_groups import verify_d55_group
        if set(resource_groups)!=set(cases): raise ContractError('Every group case requires its exact release record')
        for case,group in resource_groups.items():
            group_records[case]=verify_d55_group(group,binding=binding,profile=profile,accepted=accepted,case_id=case)
            for member in group.handoffs:
                if handoffs.get((case,member.verify()['stage_id'])) != member:
                    raise ContractError('Reader handoffs differ from released group members')
    expected = {(case, s.stage_id) for case in cases for s in ordered
                if s.stage_id not in group_records.get(case,{}).get('skipped_stages',[])
                and s.stage_id not in terminal_records.get(case,{}).get('skipped_stages',[])}
    if set(handoffs) != expected:
        raise ContractError('Missing, extra or duplicate case stage handoffs')
    reports, lifecycle_cases = {}, {}
    for case in cases:
        receipts, case_reports = {}, {}
        previous = None
        for stage in ordered:
            if stage.stage_id in group_records.get(case,{}).get('skipped_stages',[]): continue
            if stage.stage_id in terminal_records.get(case,{}).get('skipped_stages',[]): continue
            handoff = handoffs[case, stage.stage_id]
            if not isinstance(handoff, StageHandoff):
                raise ContractError('Trusted StageHandoff object required')
            receipt = handoff.verify()
            identity = dict(task_id=binding.task_id, profile_sha256=profile.sha256,
                binding_sha256=binding.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
                case_id=case, stage_id=stage.stage_id,
                upstream_receipt_sha256=previous.receipt_sha256 if previous else None)
            if any(receipt.get(k) != v for k, v in identity.items()):
                raise ContractError('Native report stage/upstream identity mismatch')
            if stage.data['kind'] == 'judge' and case in group_records:
                if (receipt.get('resource_group_receipt_sha256') != resource_groups[case].receipt_sha256
                        or receipt.get('skipped_stages') != group_records[case]['skipped_stages']
                        or receipt.get('diagnostic_plan_sha256') != group_records[case]['admission_sha256']):
                    raise ContractError('Judge is not bound to the exact released group route')
            if stage.data['kind'] == 'judge' and receipt['status'] != 'completed':
                raise ContractError('A failed judge cannot supply candidate scores')
            for source, sha in receipt.get("data_predecessor_receipts", {}).items():
                if source not in receipts or handoffs[case, source].receipt_sha256 != sha:
                    raise ContractError("Native report data predecessor identity mismatch")
            receipts[stage.stage_id] = receipt
            outputs = {}
            terminal=terminal_records.get(case)
            selected_reports=(terminal['report_outputs'] if terminal and stage.stage_id==terminal['stage_id']
                              else report_outputs.get(stage.stage_id, ()))
            for path in selected_reports:
                relative_path(path)
                if path not in receipt['outputs']:
                    raise ContractError('Native report missing from authenticated outputs')
                file = handoff.directory/'outputs'/path
                if file.stat().st_size > max_report_bytes:
                    raise ContractError('Native report exceeds trusted read protection')
                with file.open('rb') as stream:
                    raw = stream.read(max_report_bytes + 1)
                if len(raw) > max_report_bytes:
                    raise ContractError('Native report grew beyond trusted read protection')
                import hashlib
                if hashlib.sha256(raw).hexdigest() != receipt['outputs'][path]:
                    raise ContractError('Native report changed during read')
                try:
                    value = json.loads(raw, object_pairs_hook=_strict_object)
                    canonical_bytes(value)
                except (ValueError, TypeError) as exc:
                    raise ContractError('Native report is not finite JSON') from exc
                if not isinstance(value, dict):
                    raise ContractError('Native report must be a JSON object')
                outputs[path] = value
            if outputs:
                case_reports[stage.stage_id] = outputs
            previous = handoff
        reports[case] = case_reports
        lifecycle_cases[case] = dict(cleanup_confirmed=True, stages=receipts)
        if case in terminal_records:
            lifecycle_cases[case].update(terminal=terminal_records[case],
                skipped_stages=terminal_records[case]['skipped_stages'])
        if case in group_records:
            lifecycle_cases[case].update(resource_group=group_records[case],
                resource_group_receipt_sha256=resource_groups[case].receipt_sha256,
                skipped_stages=group_records[case]['skipped_stages'])
    lifecycle = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
        binding_sha256=binding.sha256, profile_sha256=profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256,
        development_cleanup=development.cleanup, selected_case_ids=list(cases),
        cleanup_confirmed=True, cases=lifecycle_cases)
    return reports, lifecycle


@dataclass(frozen=True)
class ArtifactEvaluation:
    result: EvaluationResult
    handoffs: Mapping
    reports: Mapping
    lifecycle: Mapping
    directory: Path


async def _d55_prune(root,paths,record,*,binding,accepted,seconds,factory):
    """One exact D55 case's joined cleanup worker, with no installation cache."""
    import contextvars
    import threading
    from .d55_native_backend import D55Factory
    from .verification import current_verification
    expected=factory.artifact_root if type(factory) is D55Factory else None
    if (type(factory) is not D55Factory or factory.binding is not binding or factory.accepted!=accepted
            or root.parent!=expected or root.name not in binding.case_ids or seconds!=factory.controls.cleanup_seconds):
        raise ContractError('Independent pruning requires the exact admitted D5.5 case scope')
    protected=(factory.package_root,factory.runtime.root,accepted.directory)
    if any(root.is_relative_to(p) or p.is_relative_to(root) for p in protected):
        raise ContractError('D5.5 cleanup overlaps immutable installed or accepted input')
    if (root/'prune.json').exists() or (root/'prune-worker.json').exists():
        raise ContractError('D5.5 cleanup cannot restart its original deadline')
    for path in paths:
        if not path.is_relative_to(root):raise ContractError('D5.5 pruning escaped current case')
        relative=path.relative_to(root)
        if (len(relative.parts)!=2 or not (
                relative.parts[0] in ('compile','execution') and relative.parts[1]=='outputs'
                or relative.parts[0] in ('compile_backend','execution_backend','judge_backend') and relative.parts[1]!='backend')):
            raise ContractError('D5.5 pruning path is outside current case scratch or intermediate outputs')
    cancel=threading.Event();end=time.monotonic()+seconds
    original=root.stat();root_identity=(original.st_dev,original.st_ino)
    def check_scope(path):
        if not path.is_relative_to(root) or path==root:raise ContractError('D5.5 pruning escaped current case')
        if any(p.is_symlink() for p in (root,*root.parents,*path.parents)):
            raise ContractError('Linked D5.5 pruning ancestor')
        current=root.stat()
        if (current.st_dev,current.st_ino)!=root_identity:raise ContractError('D5.5 pruning root changed')
    def check(path):
        if cancel.is_set():raise ContractError('D5.5 pruning cancelled')
        if time.monotonic()>=end:raise TimeoutError('Original D5.5 retention cleanup deadline exceeded')
        check_scope(path)
    def write():
        check_scope(root/'prune.json')
        temporary=root/'prune.tmp'
        if temporary.is_symlink() or (root/'prune.json').is_symlink():raise ContractError('Linked D5.5 prune receipt')
        with temporary.open('xb') as stream:stream.write(canonical_bytes(record)+b'\n')
        temporary.replace(root/'prune.json')
    def remove(path):
        check(path)
        if path.is_symlink() or not path.is_dir():path.unlink()
        else:
            for child in path.iterdir():remove(child)
            check(path);path.rmdir()
    def worker():
        if current_verification() is not None:raise ContractError('Pruning cannot inherit installation byte caches')
        record.update(pruning_worker='d55-independent-v1',pruning_deadline_monotonic=end,
            pruning_owned_paths=[str(path.relative_to(root)) for path in paths],
            cleanup_confirmed=False,independent_parent_required_until_join=True)
        write()
        for path in paths:
            check(path)
            if path.exists() or path.is_symlink():
                remove(path);record['removed'].append(str(path.relative_to(root)))
                check(path);write()
        if cancel.is_set():raise ContractError('D5.5 pruning cancelled after deletion')
        if time.monotonic()>=end:raise TimeoutError('Original D5.5 retention cleanup deadline exceeded')
        record['status']='completed';write()
        finished=time.monotonic()
        if finished>=end:
            record.update(status='deadline_exceeded',pruning_finished_monotonic=finished);write()
            raise TimeoutError('D5.5 pruning worker completed after original deadline')
        return finished
    # Start immediately, outside the loop and its default executor. A stuck
    # filesystem syscall must not trap asyncio.run's executor shutdown forever.
    # The admitted independent parent owns final process cleanup on unknown join.
    outcome={}
    def run_worker():
        try:outcome['finished']=worker()
        except BaseException as exc:outcome['error']=exc
    thread=threading.Thread(target=contextvars.Context().run,args=(run_worker,),
        name='d55-retention',daemon=True)
    thread.start();interrupted=None
    while thread.is_alive():
        remaining=end-time.monotonic()
        if remaining<=0:
            cancel.set()
            raise TimeoutError('D5.5 cleanup worker join unknown at original deadline; independent parent recovery required')
        try:await asyncio.sleep(min(.02,remaining))
        except asyncio.CancelledError as exc:
            interrupted=exc;cancel.set()
    thread.join(timeout=0)  # Actual termination, never an unbounded second clock.
    if interrupted is not None:raise interrupted
    if 'error' in outcome:raise outcome['error']
    finished=outcome['finished']
    if finished>=end:raise TimeoutError('D5.5 pruning completion exceeded original deadline')
    # The worker's actual completion decides the existing cleanup budget. A
    # later event-loop acknowledgement cannot renew it or erase a late finish.
    check_scope(root/'prune-worker.json')
    with (root/'prune-worker.json').open('xb') as stream:
        stream.write(canonical_bytes(dict(schema='harbor-d55-prune-worker-v1',
            started_monotonic=end-seconds,deadline_monotonic=end,finished_monotonic=finished,
            acknowledgement_monotonic=time.monotonic(),worker_joined=True,installation_context_inherited=False))+b'\n')


async def _prune_case(root, handoffs, terminal_stage, *, binding, accepted, seconds, resource_group=None,_d55_factory=None):
    """Bounded cooperative pruning; retain receipts and backend ownership audit."""
    if any(path.is_symlink() for path in (root, *root.parents)):
        raise ContractError('Linked artifact prune root')
    paths, receipts = [], {}
    for (_, stage_id), handoff in handoffs.items():
        if handoff.directory != root/stage_id:
            raise ContractError('Pruning handoff directory differs from case root')
        # Already authenticated outputs in read_reports; avoid hashing captures
        # again just to delete them. Preserve exact consumed receipt identity.
        FileIdentity('receipt.json', handoff.receipt_sha256).verify(handoff.directory)
        receipts[stage_id] = handoff.receipt_sha256
        if stage_id != terminal_stage:
            paths.append(handoff.directory/'outputs')
        backend = root/(stage_id + '_backend')
        if backend.is_symlink():
            raise ContractError('Linked backend scratch root')
        if backend.exists():
            paths.extend(path for path in sorted(backend.iterdir()) if path.name != 'backend')
    if resource_group is not None:
        from .artifact_groups import GroupResult
        if not isinstance(resource_group,GroupResult) or resource_group.directory!=root:
            raise ContractError('Retention group root differs from the authenticated case')
        group_backend=root/'execution_backend'
        if group_backend.is_symlink(): raise ContractError('Linked group backend scratch')
        if group_backend.exists():
            paths.extend(path for path in sorted(group_backend.iterdir())
                         if path.name!='backend' and path not in paths)
    marker = root/'prune.json'
    record = dict(status='pending', cleanup_confirmed=True, reusable_intermediate_handoffs=False,
        accepted_receipt_sha256=accepted.receipt_sha256, binding_sha256=binding.sha256,
        stage_receipts=receipts, retained_terminal_receipt_sha256=receipts[terminal_stage], removed=[])
    if _d55_factory is not None:
        await _d55_prune(root,paths,record,binding=binding,accepted=accepted,seconds=seconds,factory=_d55_factory)
        return
    def write():
        temp = root/'prune.tmp'
        temp.write_bytes(canonical_bytes(record) + b'\n')
        temp.replace(marker)
    write()
    end = time.monotonic() + seconds
    async def remove(path):
        if time.monotonic() >= end:
            raise TimeoutError('Artifact retention cleanup deadline exceeded')
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            for child in path.iterdir():
                await remove(child)
            path.rmdir()
        await asyncio.sleep(0)
    for path in paths:
        if any(parent.is_symlink() for parent in path.parents if parent != root and root in parent.parents):
            raise ContractError('Linked artifact prune ancestor')
        if path.exists() or path.is_symlink():
            await remove(path)
            record['removed'].append(str(path.relative_to(root)))
            write()
    if time.monotonic() >= end:
        raise TimeoutError('Artifact retention cleanup deadline exceeded')
    record['status'] = 'completed'
    write()


class ArtifactDecodeError(ContractError):
    """Authenticated native result conversion failed before payload retirement."""


def _decode_reports(adapter, binding, reports, lifecycle):
    decoded = adapter.decode_result(binding, json.loads(canonical_bytes(reports)),
                                    json.loads(canonical_bytes(lifecycle)))
    if not isinstance(decoded, Mapping) or set(decoded) != set(reports):
        raise ContractError('Decoder must return exactly case_id -> CaseReport')
    result = {}
    for case, report in decoded.items():
        if not isinstance(report, CaseReport):
            raise ContractError('Decoder must return validated CaseReport values')
        data = CaseReport.from_dict(report.data).data
        if (data['task_id'], data['case_id'], data['cleanup_confirmed']) != (binding.task_id, case, True):
            raise ContractError('Decoder changed trusted task/case/cleanup identity')
        result[case] = report
    return result


async def evaluate_artifact(*, registry, binding, package_root, accepted, development,
                            controls, admission, destination, case_chain_slots=1,
                            retain_intermediate_outputs=False):
    """Execute one accepted artifact with finite slots and no automatic retry.

    Infrastructure failure stops new allocations immediately, while all already
    started stage cleanup completes. This returns engineering evidence only;
    native aggregation and formal qualification remain separate explicit gates.
    """
    if not isinstance(admission, ArtifactAdmission):
        raise ContractError('Explicit artifact diagnostic admission required')
    if type(case_chain_slots) is not int or not 1 <= case_chain_slots <= 3:
        raise ContractError('This diagnostic controller permits one to three explicitly admitted case slots')
    r = registry.resolve(binding)
    if type(retain_intermediate_outputs) is not bool or (
            retain_intermediate_outputs and r.scope != 'model_free_fixture'):
        raise ContractError('Only explicit model-free fixtures may retain intermediate outputs')
    profile = r.profile
    validate_admission(binding, profile, controls, admission)
    if case_chain_slots != admission.data['case_chain_slots']:
        raise ContractError('Case-chain slots differ from exact admission')
    admission.check_allocation(backend_id=r.backend_id, scope=r.scope)
    binding.verify(package_root, profile)
    development.verify(binding, accepted)
    ordered, invocations = build_invocations(r, accepted)
    plan = _plan_data(r, accepted, invocations)
    if digest(plan) != admission.data['invocation_sha256']:
        raise ContractError('Accepted invocation plan changed after admission')
    resume_context=dict(binding=binding,profile=profile,accepted=accepted,development=development,
                        controls=controls,plan=plan,admission=admission,runtime=r.resume_runtime_identity)
    if r.execution_resume is not None: r.execution_resume.verify(**resume_context)
    destination = Path(destination)
    if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('Artifact run destination must be new with trusted ancestors')
    destination.mkdir(parents=True)
    (destination/'admission.json').write_bytes(canonical_bytes(admission.data) + b'\n')
    (destination/'invocations.json').write_bytes(canonical_bytes(plan) + b'\n')
    evaluation_plan=None
    from .d55_native_backend import D55Factory
    from .verification import current_verification
    if type(r.backend_factory) is D55Factory and current_verification() is not None:
        from .d55_native_plan import D55EvaluationPlan
        evaluation_plan=D55EvaluationPlan(factory=r.backend_factory,registration=r,
            accepted=accepted,rows=invocations,plan=plan,admission=admission)
    elif binding.task_id=='D5.4' and current_verification() is not None:
        from .d54_native_backend import D54Factory
        if type(r.backend_factory) is D54Factory:
            from .d54_native_plan import EvaluationPlan
            evaluation_plan=EvaluationPlan(factory=r.backend_factory,registration=r,
                accepted=accepted,rows=invocations,plan=plan,admission=admission)
    def verify_invocation_plan():
        if evaluation_plan is not None:
            evaluation_plan.verify()
        elif digest(_plan_data(r,accepted,invocations))!=admission.data['invocation_sha256']:
            raise ContractError('Invocation or terminal policy changed during execution')
    if r.execution_resume is not None:
        (destination/'resume_provenance.json').write_bytes(canonical_bytes(r.execution_resume.data)+b'\n')
    stopped = asyncio.Event()
    slots = asyncio.Semaphore(case_chain_slots)
    handoffs = {}
    resource_groups = {}
    terminal_decisions = {}
    collected_reports, collected_lifecycle, collected_decoded = {}, {}, {}

    async def check_allocation():
        if stopped.is_set():
            raise ContractError('Artifact allocation stopped after infrastructure failure')
        admission.validate(binding, profile, controls)
        admission.check_allocation(backend_id=r.backend_id, scope=r.scope)
        if r.allocation_authorizer is not None:
            authorized = r.allocation_authorizer()
            if inspect.isawaitable(authorized):
                authorized = await authorized
            if authorized is not True:
                raise ContractError('Independent allocation authorizer denied launch')
        if stopped.is_set():
            raise ContractError('Artifact allocation stopped during authorization')
        admission.check_allocation(backend_id=r.backend_id, scope=r.scope)

    async def chain(case):
        async with slots:
            upstream = None
            scopes = {}
            try:
                resumed_stages=set()
                if r.execution_resume is not None:
                    await check_allocation()
                    upstream=r.execution_resume.materialize(destination/case/'execution',**resume_context)
                    handoffs[case,'execution']=upstream
                    resumed_stages.add('execution')
                group_stage_ids=set()
                if r.resource_group_factory is not None:
                    from .artifact_groups import run_resource_group
                    await check_allocation()
                    group_stages=tuple(s for s in ordered if s.stage_id in ('compile','execution'))
                    group_invocations=tuple(invocations[case,s.stage_id] for s in group_stages)
                    if any(i.data_plan is not None for i in group_invocations):
                        raise ContractError('Group guest data projection is not implemented; explicit fixture static plans only')
                    members=tuple(BackendRequest(binding,profile,i,case,Path(package_root),accepted,None,
                        destination/case/(s.stage_id+'_backend'),controls,
                        static_mounts(binding,s.stage_id,i.inputs),MappingProxyType(s.resource_request()))
                        for s,i in zip(group_stages,group_invocations))
                    group_request=GroupBackendRequest(members,destination/case/'execution_backend',r.backend_id)
                    backend=r.resource_group_factory(group_request)
                    setter=getattr(backend,'set_allocation_check',None)
                    if callable(setter): setter(check_allocation)
                    group=await run_resource_group(binding=binding,profile=profile,accepted=accepted,
                        development=development,invocations=group_invocations,case_id=case,
                        package_root=Path(package_root),destination=destination/case,controls=controls,
                        backend=backend,admission=admission,mode=r.scope,admitted_plan=evaluation_plan or plan,
                        allocation_check=check_allocation,on_failure=stopped.set)
                    resource_groups[case]=group
                    for member in group.handoffs: handoffs[case,member.verify()['stage_id']]=member
                    upstream=group.handoffs[-1]
                    group_stage_ids={s.stage_id for s in group_stages}
                for stage in ordered:
                    if stage.stage_id in group_stage_ids or stage.stage_id in resumed_stages: continue
                    await check_allocation()
                    invocation = invocations[case, stage.stage_id]
                    if case in resource_groups and resource_groups[case].verify()['status']=='candidate_failed':
                        if not r.candidate_failure_invocations:
                            raise ContractError('Candidate failure requires a pre-admitted trusted judge branch')
                        invocation=r.candidate_failure_invocations[case,stage.stage_id]
                    verify_invocation_plan()
                    predecessors = {name: handoffs[case, name] for name in referenced_stages(invocation.data_plan)} if invocation.data_plan else {}
                    data = resolve_data(invocation.data_plan, binding=binding, profile=profile,
                        invocation=invocation, package_root=package_root, accepted=accepted, case_id=case,
                        predecessors=predecessors) if invocation.data_plan else None
                    request = BackendRequest(binding, profile, invocation, case, Path(package_root),
                        accepted, upstream, destination/case/(stage.stage_id + '_backend'), controls,
                        static_mounts(binding, stage.stage_id, invocation.inputs), MappingProxyType(stage.resource_request()),
                        MappingProxyType(predecessors), data)
                    scope = stage.data['budget_scope']
                    shared = sum(s.data['budget_scope'] == scope for s in profile.stages) > 1
                    cumulative = cumulative_activity_scope(profile, stage.stage_id)
                    # A shared execution deadline starts only once the first
                    # activity is ready. run_stage records it; successors reuse it.
                    deadline = None if cumulative else scopes.get(scope)
                    async def check_stage(deadline=deadline):
                        await check_allocation()
                        if deadline is not None and deadline.remaining(now=time.monotonic()) <= 0:
                            raise TimeoutError('Shared activity deadline expired before allocation')
                    def factory(request=request, check_stage=check_stage):
                        if stopped.is_set():
                            raise ContractError('Artifact allocation stopped before factory construction')
                        return _AuthorizedBackend(r.backend_factory(request), check_stage)
                    upstream = await run_stage(binding=binding, profile=profile, package_root=Path(package_root),
                        accepted=accepted, stage_id=stage.stage_id, case_id=case,
                        destination=destination/case/stage.stage_id, controls=controls, factory=factory,
                        upstream=upstream, development=development, diagnostic_plan=admission,
                        deadline=deadline, _on_failure=stopped.set,
                        _start_shared_scope=shared and deadline is None and not cumulative,
                        data_predecessors=predecessors, resolved_data=data,
                        released_group=resource_groups.get(case))
                    receipt = upstream.verify()
                    verify_invocation_plan()
                    terminal=(r.terminal_policy.decide(upstream,binding=binding,profile=profile,accepted=accepted,
                        case_id=case) if r.terminal_policy is not None else None)
                    if terminal is not None:
                        handoffs[case,stage.stage_id]=upstream
                        terminal_decisions[case]=terminal
                        break
                    required_outputs = (invocation.failure_outputs if receipt['status'] == 'candidate_failed'
                        and invocation.failure_outputs is not None else invocation.expected_outputs)
                    if any(not any(path == expected or path.startswith(expected + '/')
                                   for path in receipt['outputs']) for expected in required_outputs):
                        raise ContractError('Backend omitted a declared invocation output')
                    handoffs[case, stage.stage_id] = upstream
                    if not cumulative:
                        scopes.setdefault(scope, Deadline(receipt['deadline_monotonic']))
                retained_bytes = sum((upstream.directory/'outputs'/path).lstat().st_size
                                     for path in receipt['outputs'])
                if retained_bytes > admission.data['retained_output_bytes']:
                    raise ContractError('Terminal judge output exceeds operational retention protection')
                case_handoffs = {key: value for key, value in handoffs.items() if key[0] == case}
                reports, lifecycle = read_reports(binding=binding, profile=profile, accepted=accepted,
                    development=development, handoffs=case_handoffs, report_outputs=r.report_outputs,
                    selected_case_ids=(case,),
                    resource_groups={case:resource_groups[case]} if case in resource_groups else None,
                    terminal_policy=r.terminal_policy,
                    terminal_decisions={case:terminal_decisions[case]} if case in terminal_decisions else None)
                try:
                    collected_decoded.update(_decode_reports(r.adapter, binding, reports, lifecycle))
                except Exception as exc:
                    raise ArtifactDecodeError(str(exc)) from exc
                collected_reports[case] = reports[case]
                collected_lifecycle[case] = lifecycle['cases'][case]
                # Save bounded native JSON with full trusted receipt provenance
                # before releasing this slot or removing large capture payloads.
                (destination/case/'trusted_reports.json').write_bytes(canonical_bytes(dict(
                    reports=reports, lifecycle=lifecycle)) + b'\n')
                if not retain_intermediate_outputs:
                    terminal_stage=receipt['stage_id']
                    await _prune_case(destination/case, case_handoffs, terminal_stage,
                        binding=binding, accepted=accepted, seconds=controls.cleanup_seconds,
                        resource_group=resource_groups.get(case),
                        _d55_factory=r.backend_factory if type(r.backend_factory) is D55Factory else None)
                    for key in case_handoffs:
                        if key[1] != terminal_stage:
                            del handoffs[key]
            except BaseException:
                stopped.set()
                raise

    tasks = [asyncio.create_task(chain(case)) for case in admission.selected_case_ids]
    try:
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        stopped.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        (destination/'incomplete.json').write_bytes(canonical_bytes(dict(
            status='cancelled', primary_score=None, admission_sha256=admission.sha256)) + b'\n')
        raise
    errors = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    if errors:
        decode_errors = [error for error in errors if isinstance(error, ArtifactDecodeError)]
        (destination/'incomplete.json').write_bytes(canonical_bytes(dict(
            status='trusted_result_error' if decode_errors else 'infrastructure_error',
            primary_score=None, admission_sha256=admission.sha256,
            error_types=[type(error).__name__ for error in errors])) + b'\n')
        if decode_errors:
            raise decode_errors[0]
        raise ContractError('Artifact evaluation incomplete; no candidate zero is inferred') from errors[0]
    try:
        if set(collected_reports) != set(admission.selected_case_ids):
            raise ContractError('Incomplete authenticated report snapshots')
        # Verify retained handoffs once more; retired inputs were authenticated
        # and snapshotted before per-case pruning and are no longer reusable.
        for handoff in handoffs.values():
            handoff.verify()
        reports = collected_reports
        lifecycle = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
            binding_sha256=binding.sha256, profile_sha256=profile.sha256,
            accepted_receipt_sha256=accepted.receipt_sha256, development_cleanup=development.cleanup,
            selected_case_ids=list(admission.selected_case_ids), cleanup_confirmed=True,
            cases=collected_lifecycle)
        if r.execution_resume is not None: lifecycle['execution_resume']=r.execution_resume.identity
        if set(collected_decoded) != set(admission.selected_case_ids):
            raise ContractError('Incomplete decoded case snapshots')
        converted = list(collected_decoded.values())
        result = gate_cases(task_id=binding.task_id, expected_case_ids=binding.case_ids, reports=converted)
        (destination/'report.json').write_bytes(canonical_bytes(dict(
            schema='harbor-artifact-evaluation-v1', admission_sha256=admission.sha256,
            diagnostic_only=True, qualification_passed=False, primary_score=None,
            model_calls=0, backend_id=r.backend_id, scope=r.scope,
            result=result.data, lifecycle=lifecycle)) + b'\n')
        return ArtifactEvaluation(result, MappingProxyType(handoffs), reports, lifecycle, destination)
    except BaseException as exc:
        (destination/'incomplete.json').write_bytes(canonical_bytes(dict(
            status='trusted_result_error', primary_score=None, admission_sha256=admission.sha256,
            error_types=[type(exc).__name__])) + b'\n')
        raise
