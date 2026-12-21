"""D5.2's released global gate and twelve-case recording executor.

This is an explicit model-free entry, not production admission. The public demo
is never an official case or an ordinary per-case StageHandoff. Scientific gate
validity and report conversion remain the original task adapter's functions.
"""
from __future__ import annotations
from .d5_time_policy import EXECUTION_SECONDS

from dataclasses import dataclass, replace
import json
from functools import cached_property, wraps
import inspect
from pathlib import Path
import shutil
import time
from types import MappingProxyType

from .artifact import BackendRequest, static_mounts
from .artifact_admission import ArtifactAdmission
from .artifact_groups import (GATE_CASE, GlobalGateMember, GlobalGateOnce, GroupResult,
                              _trusted, _write, invocation_data)
from .pipeline import StageExecution, StageHandoff, run_stage
from .schema import ContractError, FileIdentity, canonical_bytes, digest
from .tasks.d5_artifact import D5Artifact
from .verification import installation_verification, current_verification

POLICY = dict(schema='d52-global-gate-policy-20261109-v2', gate_case=GATE_CASE,
    official_cases=12, compile_cap_seconds=EXECUTION_SECONDS, compiler_subprocess_seconds=600, shared_gate_seconds=EXECUTION_SECONDS,
    execution_seconds=EXECUTION_SECONDS, judge_seconds=600, rebuild_allowed=False,
    gate_evaluator='D5Artifact._gate_outcome', production_wired=False)


class _GlobalConsumer(D5Artifact):
    """Typed boundary only; inherit the original scientific gate/decoder code."""
    def __init__(self, original):
        self.__dict__.update(original.__dict__)

    def _handoff(self, binding, accepted, handoff, *, stage, case, parent=None):
        if not isinstance(handoff, GlobalGateMember):
            return super()._handoff(binding, accepted, handoff, stage=stage, case=case, parent=parent)
        row = handoff.verify()
        if stage not in ('gate_compile', 'gate_rollout') or case != GATE_CASE:
            raise ContractError('Global member cannot substitute an official stage')
        expected = dict(task_id=binding.task_id, profile_sha256=binding.profile_sha256,
            binding_sha256=binding.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
            stage_id=stage, case_id=GATE_CASE,
            upstream_receipt_sha256=parent.receipt_sha256 if parent else None)
        if binding.task_id != 'D5.2' or any(row.get(k) != v for k,v in expected.items()):
            raise ContractError('Global task consumer identity mismatch')
        files = {f.path:f.sha256 for f in (*binding.public_files, *binding.private_files,
            *binding.runtime_files, binding.selector, binding.release_manifest)}
        if row.get('static_inputs') != {p:files[p] for p in binding.stage_inputs[stage]}:
            raise ContractError('Global task consumer static input mismatch')
        return row


def _compact_invocations(plans):
    """Lossless v2 encoding; ordered indices preserve every input identity."""
    identities = sorted({f for i in plans for f in i.inputs}, key=lambda f: (f.path, f.sha256))
    indices = {f:n for n,f in enumerate(identities)}
    sets, tuples = {}, {}
    def row(i):
        key = tuples.get(i.inputs)
        if key is None:
            selected = [indices[f] for f in i.inputs]
            key = digest(selected)
            if key in sets and sets[key] != selected:
                raise ContractError('Input-set digest collision')
            sets[key] = selected
            tuples[i.inputs] = key
        data = invocation_data(replace(i, inputs=()))
        del data['inputs']
        return dict(case_id=i.case_key, stage_id=i.stage_id, input_set_sha256=key, **data)
    rows = [row(i) for i in plans]
    branches = [row(replace(i, argv=(*i.argv, '--candidate-failed'))) for i in plans if i.stage_id=='judge']
    return dict(input_files=[dict(path=f.path, sha256=f.sha256) for f in identities],
        input_sets=sets, rows=rows, candidate_failure_invocations=branches)


def _installation_operation(function):
    """A new top-level call gets new byte verification; nested reader reuses it."""
    if inspect.iscoroutinefunction(function):
        @wraps(function)
        async def asynchronous(*args, **kwargs):
            with installation_verification(kwargs['binding'], kwargs['adapter'].root):
                return await function(*args, **kwargs)
        return asynchronous
    @wraps(function)
    def synchronous(*args, **kwargs):
        context = current_verification()
        if context is not None and context.root == kwargs['adapter'].root.absolute():
            return function(*args, **kwargs)
        with installation_verification(kwargs['binding'], kwargs['adapter'].root):
            return function(*args, **kwargs)
    return synchronous


@dataclass(frozen=True)
class D52GlobalPlan:
    """All 26 original invocations, both judge branches, and fixed gate policy."""
    _json: str
    invocations: tuple

    def __post_init__(self):
        from .adapters import StageInvocation
        if not isinstance(self._json, str) or not isinstance(self.invocations, tuple):
            raise ContractError('Global plan requires immutable JSON and invocations')
        for i in self.invocations:
            if (not isinstance(i, StageInvocation) or i.data_plan is not None
                    or any(not isinstance(value, tuple) for value in (i.argv, i.inputs, i.expected_outputs))
                    or (i.failure_outputs is not None and not isinstance(i.failure_outputs, tuple))
                    or any(not isinstance(f, FileIdentity) for f in i.inputs)
                    or any(not isinstance(v, str) for v in (*i.argv, *i.expected_outputs, *(i.failure_outputs or ())))):
                raise ContractError('Global invocation must be deeply immutable')

    @property
    def data(self): return json.loads(self._json)
    @cached_property
    def sha256(self): return digest(self.data)

    @cached_property
    def backend_id(self): return self.data['backend_id']

    @cached_property
    def schema(self): return self.data['schema']

    def matches_group(self, *, binding, profile, accepted, backend_id, invocations, admission):
        data = self._identity
        return (self._representation_valid and self.sha256 == admission.data['invocation_sha256']
            and self.backend_id == backend_id
            and data == (binding.sha256, profile.sha256, accepted.receipt_sha256)
            and tuple(invocations) == self.invocations[:2])

    @cached_property
    def _representation_valid(self):
        data = self.data
        if self.schema == 'harbor-d52-global-invocations-v2':
            encoded = _compact_invocations(self.invocations)
        elif self.schema == 'harbor-artifact-invocations-v1':
            encoded = dict(rows=[dict(case_id=i.case_key, stage_id=i.stage_id, **invocation_data(i))
                for i in self.invocations], candidate_failure_invocations=[
                dict(case_id=i.case_key, stage_id=i.stage_id,
                    **invocation_data(replace(i, argv=(*i.argv, '--candidate-failed'))))
                for i in self.invocations if i.stage_id=='judge'])
        else:
            raise ContractError('Unsupported global plan schema')
        if any(data.get(key) != value for key, value in encoded.items()):
            raise ContractError('Global admitted invocation representation changed')
        return True

    @cached_property
    def _identity(self):
        data = self.data
        return tuple(data[k] for k in ('binding_sha256', 'profile_sha256', 'accepted_receipt_sha256'))

    @classmethod
    def create(cls, *, adapter, binding, profile, accepted, development, backend_id, schema='harbor-d52-global-invocations-v2'):
        if schema not in ('harbor-artifact-invocations-v1', 'harbor-d52-global-invocations-v2'):
            raise ContractError('Unsupported global plan schema')
        if not isinstance(adapter, D5Artifact) or binding.task_id != 'D5.2':
            raise ContractError('D5.2 original task adapter required')
        binding.verify(adapter.root, profile)
        development.verify(binding, accepted)
        if len(binding.case_ids) != 12 or GATE_CASE in binding.case_ids:
            raise ContractError('Exactly twelve official cases, excluding the gate, required')
        plans = tuple(adapter.post_submit_stages(binding, accepted, development=development))
        expected = [(GATE_CASE, 'gate_compile'), (GATE_CASE, 'gate_rollout')]
        expected += [(c,s) for c in binding.case_ids for s in ('execution','judge')]
        if [(i.case_key,i.stage_id) for i in plans] != expected:
            raise ContractError('Original D5.2 gate and official case plan ordering changed')
        stages = {s.stage_id:s for s in profile.stages}
        if any(stages[s].data['active_seconds'] != limit for s,limit in
               [('gate_compile',EXECUTION_SECONDS),('gate_rollout',EXECUTION_SECONDS),('execution',EXECUTION_SECONDS),('judge',600)]):
            raise ContractError('D5.2 original activity budgets changed')
        for name in ('gate_compile','gate_rollout'):
            if stages[name].data.get('shared_scope_limit_seconds') != EXECUTION_SECONDS:
                raise ContractError('D5.2 gate requires its original shared deadline')
        # Candidate failures may legitimately produce no capture; no file is fabricated.
        plans = tuple(replace(i, failure_outputs=()) if i.stage_id != 'judge' else i for i in plans)
        if schema == 'harbor-artifact-invocations-v1':
            encoded = dict(rows=[dict(case_id=i.case_key,stage_id=i.stage_id,**invocation_data(i)) for i in plans],
                candidate_failure_invocations=[dict(case_id=i.case_key,stage_id='judge',**invocation_data(
                    replace(i,argv=(*i.argv,'--candidate-failed')))) for i in plans if i.stage_id=='judge'])
        else:
            encoded = _compact_invocations(plans)
        data = dict(schema=schema, task_id=binding.task_id,
            binding_sha256=binding.sha256,profile_sha256=profile.sha256,
            accepted_receipt_sha256=accepted.receipt_sha256,backend_id=backend_id,
            official_case_ids=list(binding.case_ids),policy=POLICY,**encoded)
        return cls(canonical_bytes(data).decode(),plans)

    def verify(self, *, adapter, binding, profile, accepted, development):
        other = type(self).create(adapter=adapter,binding=binding,profile=profile,
            accepted=accepted,development=development,backend_id=self.backend_id, schema=self.schema)
        if other.data != self.data or other.invocations != self.invocations:
            raise ContractError('Global admitted task plan changed')

    def verify_inputs(self, *, adapter, binding, profile, accepted, development):
        """Revalidate bytes and original calls after a full plan verification.

        The frozen plan's canonical string and immutable invocation values do
        not need repeated serialization. Mutable task metadata is still used
        to reconstruct and compare the original calls at every boundary.
        """
        binding.verify(adapter.root, profile)
        development.verify(binding, accepted)
        original = tuple(replace(i, failure_outputs=()) if i.stage_id != 'judge' else i
            for i in adapter.post_submit_stages(binding, accepted, development=development))
        if original != self.invocations:
            raise ContractError('Global admitted task plan changed')

    def invocation(self, case, stage, *, candidate_failed=False):
        selected = next((i for i in self.invocations if (i.case_key,i.stage_id)==(case,stage)),None)
        if selected is None: raise ContractError('Invocation outside the global plan')
        if candidate_failed:
            if stage != 'judge': raise ContractError('Failure branch only selects the original judge')
            return replace(selected,argv=(*selected.argv,'--candidate-failed'))
        return selected


@dataclass(frozen=True)
class GlobalGateReceipt:
    directory: Path
    receipt_sha256: str
    group: GroupResult

    def verify(self):
        FileIdentity('global_gate.json',self.receipt_sha256).verify(self.directory)
        row = json.loads((self.directory/'global_gate.json').read_text())
        group = self.group.verify()
        if (row.get('schema') != 'harbor-d52-global-gate-v1' or row.get('policy') != POLICY
                or row.get('group_receipt_sha256') != self.group.receipt_sha256
                or type(row.get('gate_valid')) is not bool):
            raise ContractError('Invalid global gate decision identity')
        for key in ('binding_sha256','profile_sha256','accepted_receipt_sha256',
                    'admission_sha256','invocation_sha256','official_case_ids'):
            if row.get(key) != group.get(key): raise ContractError('Global gate/group identity mismatch: '+key)
        if (len(row['official_case_ids']) != 12 or len(set(row['official_case_ids'])) != 12
                or GATE_CASE in row['official_case_ids'] or group['case_id'] != GATE_CASE
                or group.get('mode') not in ('model_free_fixture','cluster_diagnostic')):
            raise ContractError('Global gate scope mismatch')
        names = [h.verify()['stage_id'] for h in self.group.handoffs]
        if names not in (['gate_compile'],['gate_compile','gate_rollout']):
            raise ContractError('Global gate member sequence mismatch')
        if any(not isinstance(h,GlobalGateMember) for h in self.group.handoffs):
            raise ContractError('Global member type required')
        if row['gate_valid']:
            if (group['status'] != 'completed' or names != ['gate_compile','gate_rollout']
                    or self.group.handoffs[-1].verify()['status'] != 'completed'):
                raise ContractError('Invalid gate cannot permit official fanout')
            compiled, rolled = (h.verify() for h in self.group.handoffs)
            if (not row.get('plugin_sha256') or row['plugin_sha256'] != compiled['outputs'].get('candidate.so')
                    or row['plugin_sha256'] != rolled['outputs'].get('candidate.so')):
                raise ContractError('Global compiled plugin identity changed')
        elif row.get('plugin_sha256') is not None:
            raise ContractError('Invalid gate cannot expose a fanout plugin')
        return row


def verify_d52_global(gate, *, binding, profile, accepted, case_id, admission=None, upstream=None):
    """Narrow pipeline permission for one released global→official edge."""
    if not isinstance(gate,GlobalGateReceipt) or not isinstance(admission,ArtifactAdmission):
        raise ContractError('Typed global gate and finite exact admission required')
    row = gate.verify()
    admission.validate(binding,profile,case_id=case_id)
    expected = dict(binding_sha256=binding.sha256, profile_sha256=profile.sha256,
        accepted_receipt_sha256=accepted.receipt_sha256, admission_sha256=admission.sha256,
        invocation_sha256=admission.data['invocation_sha256'], official_case_ids=list(binding.case_ids))
    if (binding.task_id != 'D5.2' or case_id not in binding.case_ids or not row['gate_valid']
            or admission.data['scope'] not in ('model_free_fixture','cluster_diagnostic')
            or gate.group.verify()['mode']!=admission.data['scope'] or admission.selected_case_ids != binding.case_ids
            or admission.data['case_chain_slots'] != 1 or any(row.get(k)!=v for k,v in expected.items())):
        raise ContractError('Global gate does not authorize this exact official case')
    if upstream is not gate.group.handoffs[-1]:
        raise ContractError('Official execution must consume the exact released global tail')
    _verify_gate_members(gate, binding, profile, admission)
    acceptance=accepted.verify()
    if acceptance.get('binding_sha256') != binding.sha256:
        raise ContractError('Global acceptance changed')
    return row


def _verify_gate_members(gate, binding, profile, admission):
    group=gate.group.verify()
    stages={s.stage_id:s for s in profile.stages}
    for handoff in gate.group.handoffs:
        row=handoff.verify();stage=stages[row['stage_id']]
        files={f.path:f.sha256 for role in binding.stage_files(stage.stage_id).values() for f in role}
        if (row['static_inputs']!=files or row['resource_request']!=stage.resource_request()
                or row['admission_sha256']!=admission.sha256
                or row['active_seconds']!=stage.data['active_seconds']
                or row['budget_scope']!=stage.data['budget_scope']
                or row['deadline_monotonic']!=group['deadline_monotonic']
                or not row['started_monotonic']<=row['finished_monotonic']<row['effective_deadline_monotonic']
                or row['effective_deadline_monotonic']!=min(group['deadline_monotonic'],
                    row['started_monotonic']+stage.data['active_seconds'])):
            raise ContractError('Global original resource/time/static identity mismatch')
    first=gate.group.handoffs[0].verify()
    if (not first['started_monotonic']<group['deadline_monotonic']<=first['started_monotonic']+EXECUTION_SECONDS
            or group['lease']['resource_request_sha256']!=digest(stages['gate_compile'].resource_request())):
        raise ContractError('Global original shared deadline or lease identity mismatch')


@dataclass(frozen=True)
class D52CaseRequest:
    stage: BackendRequest
    global_gate: GlobalGateReceipt
    plugin_root: Path
    """Only candidate.so is projected to /upstream for execution; judge gets capture."""

    def verify_plugin(self):
        row=self.global_gate.verify()
        from .tasks.d5 import verify_d52_plugin_copy
        verify_d52_plugin_copy(FileIdentity('candidate.so',row['plugin_sha256']),self.plugin_root)
        if (self.plugin_root/'candidate.so').stat().st_mode & 0o222:
            raise ContractError('Global plugin copy must remain read-only')


class _CaseBackend:
    def __init__(self, backend, request, check):
        self.backend,self.request,self.check=backend,request,check
        self.outcome=None
        setter=getattr(backend,'set_allocation_check',None)
        if callable(setter): setter(self._check)
    async def _check(self): self.check();self.request.verify_plugin()
    @property
    def setup_deadline(self): return getattr(self.backend,'setup_deadline',None)
    def bind_activity_deadline(self,started,deadline):
        hook=getattr(self.backend,'bind_activity_deadline',None)
        if callable(hook):hook(started,deadline)
    async def allocate(self):
        await self._check()
        return await self.backend.allocate()
    async def setup(self): return await self.backend.setup()
    async def execute(self, seconds):
        await self._check()
        outcome=await self.backend.execute(seconds)
        self.request.verify_plugin()
        invocation=self.request.stage.invocation
        if not isinstance(outcome,StageExecution): raise ContractError('Typed backend outcome required')
        if invocation.stage_id=='execution' and (
                outcome.evidence.get('fixed_plugin_sha256')!=self.request.global_gate.verify()['plugin_sha256']
                or outcome.evidence.get('plugin_readonly') is not True):
            raise ContractError('Execution did not attest the exact immutable global plugin')
        self.outcome=outcome
        return replace(outcome,evidence={**outcome.evidence,
            'invocation_sha256':digest(invocation_data(invocation)),
            'global_gate_receipt_sha256':self.request.global_gate.receipt_sha256})
    async def collect(self,destination):
        await self.backend.collect(destination)
        self.request.verify_plugin()
        i=self.request.stage.invocation
        paths=i.failure_outputs if self.outcome.status=='candidate_failed' and i.failure_outputs is not None else i.expected_outputs
        for name in paths:
            target=destination/name
            if not target.exists() or target.is_symlink(): raise ContractError('Missing original stage output: '+name)
    async def close(self): return await self.backend.close()


@dataclass(frozen=True)
class D52GlobalResult:
    directory: Path
    receipt_sha256: str
    gate: GlobalGateReceipt
    chains: tuple[tuple[StageHandoff,StageHandoff],...]

    def verify(self):
        FileIdentity('result.json',self.receipt_sha256).verify(self.directory)
        row=json.loads((self.directory/'result.json').read_text())
        gate=self.gate.verify()
        if (row.get('schema')!='harbor-d52-global-result-v1'
                or row.get('global_gate_receipt_sha256')!=self.gate.receipt_sha256
                or row.get('chain_receipts')!=[[h.receipt_sha256 for h in c] for c in self.chains]
                or row.get('primary_score') is not None or row.get('qualification_passed') is not False):
            raise ContractError('Global result identity changed')
        expected=gate['official_case_ids'] if gate['gate_valid'] else []
        if row.get('official_case_ids')!=gate['official_case_ids'] or len(self.chains)!=len(expected):
            raise ContractError('Global result official coverage mismatch')
        for case,chain in zip(expected,self.chains):
            if len(chain)!=2: raise ContractError('Global result has an incomplete chain')
            previous=self.gate.group.handoffs[-1]
            for stage,h in zip(('execution','judge'),chain):
                r=h.verify()
                if (r.get('case_id')!=case or r.get('stage_id')!=stage
                        or r.get('upstream_receipt_sha256')!=previous.receipt_sha256
                        or r.get('diagnostic_plan_sha256')!=gate['admission_sha256']):
                    raise ContractError('Global result chain identity mismatch')
                previous=h
        return row


@_installation_operation
def read_d52_global(*, adapter, binding, profile, accepted, development, plan,
                    admission, gate, chains, max_report_bytes):
    """Complete typed reader; no missing probe becomes a score, except native gate-invalid semantics."""
    plan.verify(adapter=adapter,binding=binding,profile=profile,accepted=accepted,development=development)
    admission.validate(binding,profile)
    row=gate.verify()
    if (row['invocation_sha256']!=plan.sha256 or row['admission_sha256']!=admission.sha256
            or admission.data['invocation_sha256']!=plan.sha256
            or admission.data['scope'] not in ('model_free_fixture','cluster_diagnostic')
            or gate.group.verify()['mode']!=admission.data['scope']):
        raise ContractError('Reader gate/admission/plan identity mismatch')
    _verify_gate_members(gate,binding,profile,admission)
    consumer=_GlobalConsumer(adapter)
    valid,_=consumer._gate_outcome(binding,accepted,development,gate.group.handoffs)
    if valid != row['gate_valid']: raise ContractError('Recorded gate differs from original task validity')
    expected=binding.case_ids if valid else ()
    if len(chains)!=len(expected): raise ContractError('Incomplete or extra official case chains')
    for case,chain in zip(expected,chains):
        if len(chain)!=2: raise ContractError('Each official case needs execution and judge')
        verify_d52_global(gate,binding=binding,profile=profile,accepted=accepted,case_id=case,
            admission=admission,upstream=gate.group.handoffs[-1])
        for stage,handoff in zip(('execution','judge'),chain):
            if not isinstance(handoff,StageHandoff): raise ContractError('Official case handoff type required')
            receipt=handoff.verify()
            original_stage=next(s for s in profile.stages if s.stage_id==stage)
            if (receipt.get('resource_request')!=original_stage.resource_request()
                    or receipt.get('active_seconds')!=original_stage.data['active_seconds']
                    or not receipt['started_monotonic']<=receipt['finished_monotonic']<receipt['effective_deadline_monotonic']
                    or receipt['deadline_monotonic']!=receipt['started_monotonic']+original_stage.data['active_seconds']):
                raise ContractError('Official stage original resource/time contract changed')
            failed=stage=='judge' and chain[0].verify()['status']=='candidate_failed'
            invocation=plan.invocation(case,stage,candidate_failed=failed)
            if (receipt.get('case_id')!=case or receipt.get('diagnostic_plan_sha256')!=admission.sha256
                    or receipt.get('execution_evidence',{}).get('invocation_sha256')!=digest(invocation_data(invocation))
                    or receipt.get('execution_evidence',{}).get('global_gate_receipt_sha256')!=gate.receipt_sha256):
                raise ContractError('Official stage invocation or gate identity mismatch')
            if admission.data['scope']=='cluster_diagnostic':
                from .d52_native_owner import validate_release
                evidence=receipt.get('cleanup',{})
                scope=gate.group.verify()['release']['evidence']['native_owner_scope_sha256']
                if evidence.get('recording_only') is not False or evidence.get('native_owner_scope_sha256')!=scope:
                    raise ContractError('D5.2 official native owner scope changed')
                unit=f'case_{binding.case_ids.index(case):02d}_{stage}'
                validate_release(evidence.get('independent_owner'),unit_id=unit,
                    lease_id=receipt['allocation']['allocation']['pod_uid'],scope_sha256=scope,
                    admission_sha256=admission.sha256,require_success=True)
            if stage=='execution' and (receipt.get('global_gate_receipt_sha256')!=gate.receipt_sha256
                    or receipt['execution_evidence'].get('fixed_plugin_sha256')!=row['plugin_sha256']
                    or receipt['execution_evidence'].get('plugin_readonly') is not True):
                raise ContractError('Official execution plugin identity mismatch')
        report=chain[-1].directory/'outputs/report.json'
        if type(max_report_bytes) is not int or max_report_bytes<=0 or report.stat().st_size>max_report_bytes:
            raise ContractError('Native report exceeds explicit read protection')
    converted=consumer.decode_handoffs(binding,accepted,development,chains,gate=gate.group.handoffs)
    canonical_bytes(converted)
    return converted


@_installation_operation
async def evaluate_d52_global(*, adapter, binding, profile, accepted, development, plan,
        admission, controls, destination, gate_backend, case_backend_factory,
        mode='unwired', clock=time.monotonic, wall_clock=time.time):
    """One gate lease followed by serial official chains, with a typed native seam."""
    if mode=='cluster_diagnostic':
        from .d52_native import D52NativeGate,D52NativeFactory
        if (type(gate_backend) is not D52NativeGate or gate_backend.recording_only
                or gate_backend.provider.admission is not admission or gate_backend.provider.plan is not plan
                or getattr(case_backend_factory,'__self__',None) is not gate_backend.provider
                or getattr(case_backend_factory,'__func__',None) is not D52NativeFactory.case
                or clock is not time.monotonic or wall_clock is not time.time):
            raise ContractError('Exact independently supervised D5.2 native provider required')
    elif mode!='model_free_fixture': raise ContractError('D5.2 production global executor is not wired')
    if not isinstance(plan,D52GlobalPlan) or not isinstance(admission,ArtifactAdmission):
        raise ContractError('Explicit global plan and admission required')
    if not callable(case_backend_factory): raise ContractError('Explicit case backend factory required')
    if admission.selected_case_ids!=binding.case_ids or admission.data['case_chain_slots']!=1:
        raise ContractError('D5.2 requires the original complete serial twelve-case fanout')
    plan.verify(adapter=adapter,binding=binding,profile=profile,accepted=accepted,development=development)
    def check():
        plan.verify_inputs(adapter=adapter,binding=binding,profile=profile,accepted=accepted,development=development)
        admission.validate(binding,profile,controls)
        if admission.data['invocation_sha256']!=plan.sha256:
            raise ContractError('Admission differs from the complete global plan')
        admission.check_allocation(backend_id=gate_backend.backend_id,scope=mode,now=wall_clock())
        if gate_backend.backend_id!=plan.backend_id:
            raise ContractError('Global backend identity changed')
    check()
    destination=_trusted(destination)
    if destination.exists(): raise ContractError('Global evaluation requires a fresh destination')
    destination.mkdir(parents=True)
    once=GlobalGateOnce(destination/'global',binding=binding,accepted=accepted)
    group=await once.run(profile=profile,development=development,invocations=plan.invocations[:2],
        package_root=adapter.root,controls=controls,backend=gate_backend,admission=admission,
        mode=mode,clock=clock,wall_clock=wall_clock,admitted_plan=plan)
    # Deliberately use the original scientific gate, never process exit status.
    valid,_=_GlobalConsumer(adapter)._gate_outcome(binding,accepted,development,group.handoffs)
    fanout=once.fanout(group,gate_valid=valid)
    g=group.verify()
    decision=dict(schema='harbor-d52-global-gate-v1',policy=POLICY,gate_valid=valid,
        group_receipt_sha256=group.receipt_sha256,plugin_sha256=fanout.plugin.sha256 if valid else None,
        **{k:g[k] for k in ('binding_sha256','profile_sha256','accepted_receipt_sha256',
                           'admission_sha256','invocation_sha256','official_case_ids')})
    gate=GlobalGateReceipt(once.root,_write(once.root/'global_gate.json',decision),group)
    chains=[]
    def check_storage():
        total=sum(p.stat().st_size for p in destination.rglob('*') if p.is_file())
        if total>controls.controller_storage_bytes: raise ContractError('Global controller storage protection exceeded')
    check_storage()
    if valid:
        for case in binding.case_ids:
            check()
            folder=destination/'cases'/case
            plugin_root=folder/'plugin';plugin_root.mkdir(parents=True)
            source=group.handoffs[-1].directory/'outputs/candidate.so'
            if source.stat().st_size>controls.transfer.max_bytes:
                raise ContractError('Plugin exceeds transfer protection')
            with source.open('rb') as incoming, (plugin_root/'candidate.so').open('xb') as outgoing:
                shutil.copyfileobj(incoming,outgoing,length=1024**2)
            (plugin_root/'candidate.so').chmod(0o444)
            fanout.verify_copy(case,plugin_root)
            parent=group.handoffs[-1]
            chain=[]
            for name in ('execution','judge'):
                check()
                invocation=plan.invocation(case,name,candidate_failed=name=='judge' and parent.verify()['status']=='candidate_failed')
                stage=next(s for s in profile.stages if s.stage_id==name)
                request=D52CaseRequest(BackendRequest(binding,profile,invocation,case,adapter.root,accepted,
                    parent,folder/(name+'_backend'),controls,static_mounts(binding,name,invocation.inputs),
                    MappingProxyType(stage.resource_request())),gate,plugin_root)
                def factory(request=request):
                    check();request.verify_plugin()
                    backend=case_backend_factory(request)
                    if getattr(backend,'backend_id',None)!=plan.backend_id:
                        raise ContractError('Case backend differs from admitted global backend')
                    return _CaseBackend(backend,request,check)
                parent=await run_stage(binding=binding,profile=profile,package_root=adapter.root,
                    accepted=accepted,stage_id=name,case_id=case,destination=folder/name,
                    controls=controls,factory=factory,upstream=parent,development=development,
                    clock=clock,diagnostic_plan=admission,released_global=gate if name=='execution' else None)
                chain.append(parent);check_storage()
            chains.append(tuple(chain))
    converted=read_d52_global(adapter=adapter,binding=binding,profile=profile,accepted=accepted,
        development=development,plan=plan,admission=admission,gate=gate,chains=tuple(chains),
        max_report_bytes=admission.data['retained_output_bytes'])
    result=dict(schema='harbor-d52-global-result-v1',global_gate_receipt_sha256=gate.receipt_sha256,
        chain_receipts=[[h.receipt_sha256 for h in c] for c in chains],task_result=converted,
        primary_score=None,qualification_passed=False,mode=mode,actual_model_calls=0,
        production_wired=False,official_case_ids=list(binding.case_ids),gate_counts_as_case=False)
    return D52GlobalResult(destination,_write(destination/'result.json',result),gate,tuple(chains))
