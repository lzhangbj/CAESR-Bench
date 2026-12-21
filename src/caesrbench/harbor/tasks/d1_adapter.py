"""D1 bridge to the shared artifact registry and C1 public generator.

Task code supplies pure commands/interpretation and explicit guest requirements.
It never allocates a backend, forges a handoff, or reads pruned capture directories.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import re
from typing import Mapping

from caesrbench.harbor.c1_public import prepare_public, verify_public, replace_public_binding
from caesrbench.harbor.results import CaseReport
from caesrbench.harbor.artifact_data import DataInput, ConfigFile, InputPath, ReceiptValue, StageDataPlan
from caesrbench.harbor.schema import ContractError, FileIdentity
from . import d1, d1_artifact as task

# Controller code is bound but is never mounted into agent or native workers.
CONTROLLER_FILES = ('d1.py', 'd1_artifact.py', 'd1_adapter.py')
STAGE_WORKER = 'artifact/d1_stage.py'
STAGE_GUEST = '/stage/runtime/d1_stage.py'
CONTEXT_GUEST = '/stage/runtime/d1-context.json'


def guest_requirements(task_id):
    """Task data requirements, not a new shared receipt or dispatch protocol.

    source names identify typed AcceptedArtifact or stage outputs. The shared
    backend must authenticate and retain each source before creating these aliases.
    """
    task.profile(task_id)
    result = {'build': {'/stage/submission': {'source': 'accepted', 'subpath': ''}}}
    if task_id in ('D1.3', 'D1.5'):
        result.update({
            'judge_inspect': {'/stage/capture': {'source': 'build', 'subpath': ''}},
            'judge_align': {'/stage/capture': {'source': 'judge_inspect', 'subpath': ''}},
            'judge_render': {'/stage/capture': {'source': 'build', 'subpath': ''},
                             '/stage/query': {'source': 'judge_align', 'subpath': 'query'}},
            'judge_score': {'/stage/capture': {'source': 'judge_render', 'subpath': ''},
                            '/stage/plan': {'source': 'judge_align', 'subpath': ''}}})
    else:
        result['judge_score'] = {'/stage/capture': {'source': 'build', 'subpath': ''}}
    return result


def bind_stage_worker(binding):
    """Upgrade current task entry identity; retain historical worker as its delegate."""
    worker=FileIdentity(STAGE_WORKER,d1.sha256(Path(__file__).with_name('d1_stage.py')))
    p=task.profile(binding.task_id)
    runtime=tuple(f for f in binding.runtime_files if f.path != worker.path)+(worker,)
    inputs=dict(binding.stage_inputs)
    for stage in task.stage_ids(p):
        inputs[stage]=tuple(dict.fromkeys((*inputs[stage],worker.path)))
    return replace(binding,runtime_files=runtime,stage_inputs=inputs,
                   entrypoints={stage:worker.path for stage in task.stage_ids(p)})


def stage_mounts(binding, stage):
    return task.static_mounts(binding,stage)


def with_data_plan(binding, invocation):
    """Exact immutable static aliases, named typed predecessors and trusted JSON."""
    stage=invocation.stage_id
    static=stage_mounts(binding,stage)
    inputs=[DataInput('static_'+str(i),'static',file.path,guest)
            for i,(guest,file) in enumerate(sorted(static.items()))]
    requirements=guest_requirements(binding.task_id)[stage]
    dynamic={}
    for i,(guest,row) in enumerate(requirements.items()):
        name='payload_'+str(i)
        source=row['source']
        is_stage=source!='accepted'
        # Only a final trusted simple judge may accept absent candidate capture.
        optional=(binding.task_id in ('D1.1','D1.2','D1.4') and stage=='judge_score')
        inputs.append(DataInput(name,'stage' if is_stage else 'accepted',row['subpath'],guest,
                                source if is_stage else None,optional))
        dynamic[name]=InputPath(name)
    predecessors={row['source'] for row in requirements.values() if row['source']!='accepted'}
    config=ConfigFile(CONTEXT_GUEST,dict(schema='d1-stage-context-v1',
        task_id=ReceiptValue('accepted',('task_id',)),stage_id=stage,inputs=dynamic,
        predecessor_statuses={name:ReceiptValue('stage',('status',),name) for name in sorted(predecessors)}))
    return replace(invocation,argv=tuple(STAGE_GUEST if arg=='/stage/runtime/d1_entry.py' else arg
                                         for arg in invocation.argv),
        expected_outputs=('capture.json','scene.blend') if stage=='build' and binding.task_id in ('D1.3','D1.5') else invocation.expected_outputs,
        data_plan=StageDataPlan(tuple(inputs),(config,),'/work/results'),
        failure_outputs=() if stage=='build' else None)


def rebuild_public_binding(binding, package):
    """Consume a trusted canonical C1 package; retain source/runtime roles."""
    p = task.profile(binding.task_id)
    prefix = f'release/cases/{binding.task_id}/public'
    # Shared verification checks the signed source identity and generator hashes.
    updated = replace_public_binding(binding, p, package,
        source_public_prefix=prefix, target_public_prefix=prefix)
    current = tuple(FileIdentity('artifact/'+name, d1.sha256(Path(__file__).with_name(name)))
                    for name in CONTROLLER_FILES)
    existing = tuple(f for f in updated.runtime_files if f.path not in {f.path for f in current})
    publication = FileIdentity(f'artifact/{binding.task_id}-public_binding.json', package.receipt_sha256)
    updated = replace(updated, runtime_files=(*existing, *current, publication))
    updated = bind_stage_worker(updated)
    task.validate_boundaries(updated, p)
    return updated


def generate_public_binding(binding, selected_release, destination):
    """Explicit source/provider path for new publications, using shared code only."""
    p = task.profile(binding.task_id)
    package = prepare_public(selected_release, destination, p)
    verify_public(package, p)
    return rebuild_public_binding(binding, package), package


class D1Adapter:
    """Actual D1 adapter for ArtifactRegistration; no default backend or admission."""
    report_outputs = {'judge_score': ('report.json',)}

    def __init__(self, bindings, *, source_evidence):
        self._bindings = {b.sha256: b for b in bindings}
        if not self._bindings:
            raise ContractError('D1 adapter requires explicit bindings')
        for b in self._bindings.values():
            task.validate_boundaries(b, task.profile(b.task_id))
        self._evidence = deepcopy(source_evidence)

    def _profile(self, binding):
        known = self._bindings.get(binding.sha256)
        if known is None or known.to_dict() != binding.to_dict():
            raise ContractError('Binding is not registered with this D1 adapter')
        return task.profile(binding.task_id)

    def bindings(self):
        return tuple(self._bindings.values())

    def terminal_policy(self, binding):
        """Caller explicitly registers this policy; admission binds its identity."""
        self._profile(binding)
        if binding.task_id not in ('D1.3','D1.5'):return None
        from caesrbench.harbor.artifact_terminal import D1TerminalPolicy
        return D1TerminalPolicy.for_binding(binding)

    def validate_submission(self, binding, artifact):
        self._profile(binding)
        return task.validate_submission(binding, artifact, evidence=self._evidence)

    def planned_stages(self, binding, accepted_receipt):
        """Inspectable plans for all five tasks, including currently blocked data access."""
        p = self._profile(binding)
        return tuple(task.stage_invocation(binding, p, accepted_receipt, stage)
                     for stage in task.stage_ids(p))

    def post_submit_stages(self, binding, accepted_receipt):
        plans = self.planned_stages(binding, accepted_receipt)
        if any(binding.entrypoints[plan.stage_id] != STAGE_WORKER for plan in plans):
            raise ContractError('D1 requires the bound context-aware stage worker')
        return tuple(with_data_plan(binding, plan) for plan in plans)

    def guest_layout(self, binding, stage):
        """Exact static aliases plus named dynamic requirements for shared factory review."""
        self._profile(binding)
        if stage not in guest_requirements(binding.task_id):
            raise ContractError('Unknown D1 execution stage')
        return {'static': stage_mounts(binding, stage),
                'dynamic': guest_requirements(binding.task_id)[stage],
                'collect': '/work/results', 'readonly_inputs': True}

    def decode_result(self, binding, reports, lifecycle_receipt):
        p = self._profile(binding)
        lifecycle = lifecycle_receipt
        identity = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
                        binding_sha256=binding.sha256, profile_sha256=p.sha256)
        if not isinstance(lifecycle, Mapping) or any(lifecycle.get(k) != v for k, v in identity.items()):
            raise ContractError('D1 lifecycle identity mismatch')
        accepted_sha = lifecycle.get('accepted_receipt_sha256')
        if not isinstance(accepted_sha, str) or not re.fullmatch('[a-f0-9]{64}', accepted_sha):
            raise ContractError('D1 lifecycle requires accepted identity')
        if (lifecycle.get('selected_case_ids') != list(binding.case_ids)
                or not isinstance(reports, Mapping) or set(reports) != set(binding.case_ids)
                or set(lifecycle.get('cases', {})) != set(binding.case_ids)):
            raise ContractError('D1 exact case coverage required')
        ordered = task.stage_ids(p)
        converted = {}
        for case in binding.case_ids:
            row = lifecycle['cases'][case]
            stages = row.get('stages', {})
            terminal=row.get('terminal')
            executed=ordered
            if terminal is not None:
                from caesrbench.harbor.schema import canonical_bytes
                import hashlib
                policy=self.terminal_policy(binding)
                if policy is None or not isinstance(terminal,dict):raise ContractError('D1 terminal policy missing')
                trigger=terminal.get('stage_id')
                if trigger not in ordered:raise ContractError('D1 terminal stage unknown')
                index=ordered.index(trigger);executed=ordered[:index+1]
                expected=dict(schema='harbor-artifact-terminal-v1',task_id=binding.task_id,
                    profile_sha256=p.sha256,binding_sha256=binding.sha256,case_id=case,
                    accepted_receipt_sha256=accepted_sha,policy_sha256=policy.sha256,
                    executed_stages=list(executed),skipped_stages=list(ordered[index+1:]),
                    status='invalid_submission',cleanup_confirmed=True)
                if (any(terminal.get(k)!=v for k,v in expected.items())
                        or row.get('skipped_stages')!=expected['skipped_stages']
                        or trigger not in stages
                        or hashlib.sha256(canonical_bytes(stages[trigger])+b'\n').hexdigest()!=terminal.get('trigger_receipt_sha256')):
                    raise ContractError('D1 terminal lifecycle identity or exact prefix mismatch')
            if set(stages) != set(executed):
                raise ContractError('D1 lifecycle stage coverage mismatch')
            for stage in executed:
                r = stages[stage]
                expected = dict(task_id=binding.task_id, profile_sha256=p.sha256,
                    binding_sha256=binding.sha256, accepted_receipt_sha256=accepted_sha,
                    stage_id=stage, case_id=case)
                if any(r.get(k) != v for k, v in expected.items()):
                    raise ContractError('D1 stage identity mismatch')
            clean = (lifecycle.get('cleanup_confirmed') is True
                     and lifecycle.get('development_cleanup', {}).get('cleanup_confirmed') is True
                     and row.get('cleanup_confirmed') is True
                     and all(r.get('cleanup_confirmed') is True for r in stages.values()))
            selected = reports[case]
            if terminal is not None:
                if terminal['reason']=='build_candidate_failed':
                    if (trigger!='build' or stages[trigger]['status']!='candidate_failed' or selected
                            or terminal.get('report_outputs')!=[]):
                        raise ContractError('D1 build terminal lacks its authenticated candidate failure')
                    # No native report exists; retain controller facts as such.
                    raw=dict(controller_terminal=terminal,execution_evidence=stages[trigger].get('execution_evidence',{}))
                elif terminal['reason']=='native_numeric_exit_3':
                    if (trigger not in ('judge_align','judge_score') or stages[trigger]['status']!='completed'
                            or set(selected)!={trigger} or set(selected[trigger])!={'report.json','d1-outcome.json'}
                            or terminal.get('report_outputs')!=['report.json','d1-outcome.json']):
                        raise ContractError('D1 numeric terminal requires its actual original stage reports')
                    proof=selected[trigger]['d1-outcome.json'];raw=selected[trigger]['report.json']
                    if (proof!=dict(task_id=binding.task_id,stage_id=trigger,original_exit_code=3,status='invalid_submission')
                            or type(proof.get('original_exit_code')) is not int or not isinstance(raw,dict)
                            or raw.get('task_id')!=binding.task_id or raw.get('status')!='invalid_submission'
                            or not isinstance(raw.get('error'),str)):
                        raise ContractError('D1 numeric terminal proof mismatch')
                else:raise ContractError('Unknown D1 terminal reason')
            else:
                if set(selected) != {'judge_score'} or set(selected['judge_score']) != {'report.json'}:
                    raise ContractError('D1 requires exactly the final trusted judge report')
                raw = selected['judge_score']['report.json']
            if not isinstance(raw, dict):
                raise ContractError('D1 native report must be an object')
            if raw.get('task_id', binding.task_id) != binding.task_id:
                raise ContractError('D1 native task mismatch')
            projected = deepcopy(raw)
            # Shared lifecycle, not a native JSON field, supplies cleanup facts.
            projected.pop('cleanup_confirmed', None)
            if binding.task_id == 'D1.1' and projected.get('status') == 'scored':
                projected['status'] = 'evaluated'
            statuses = [stages[s].get('status') for s in executed]
            if not clean or any(s not in ('completed', 'candidate_failed') for s in statuses):
                status, score = 'infrastructure_error', None
            elif any(stages[s].get('status') != 'completed' for s in executed if s.startswith('judge')):
                status, score = 'infrastructure_error', None
            elif terminal is not None or 'candidate_failed' in statuses or raw.get('status') == 'invalid_submission':
                status, score = 'invalid_submission', None
            else:
                result = d1.decode_score_report(binding.task_id, projected, cleanup_confirmed=True)
                status, score = result['status'], result['reward']
            converted[case] = CaseReport.from_dict(dict(task_id=binding.task_id, case_id=case,
                status=status, cleanup_confirmed=clean,
                scores={task.METRIC: {'value': score, 'unit': 'points [0,100]'}}, raw_report=raw,
                evidence=[dict(binding_sha256=binding.sha256, accepted_receipt_sha256=accepted_sha,
                    source_qualification_scope=task.QUALIFICATION_SCOPES.get(binding.task_id),
                    qualification_inherited=False)]))
        return converted
