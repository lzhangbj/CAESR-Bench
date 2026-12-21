"""D4 bridge for the shared artifact registry and authenticated report reader.

No backend, admission, public exporter or lifecycle is implemented here. The
controller supplies the two documented Mapping inputs; native JSON is retained
verbatim as data. Static guest destinations and judge_job remain task helpers
for the shared backend to consume, never guest-issued lifecycle facts.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import hashlib

from caesrbench.harbor.artifact_data import ConfigFile, DataInput, ReceiptValue, StageDataPlan
from caesrbench.harbor.results import CaseReport
from caesrbench.harbor.schema import ContractError, canonical_bytes
from caesrbench.harbor.tasks.d4 import _native_rows, gate_native_report
from caesrbench.tasks.c2_common.reporting import TAILS


class D4ArtifactAdapter:
    def __init__(self, plan):
        self.plan = plan

    @classmethod
    def for_provider(cls, plan, accepted, development):
        """Shared provider delegates task behavior here after trusted import.

        Keep provider/backend setup and the exact launch gate in the shared
        module. These checks never create resources or rescan runtime payloads.
        """
        if plan.binding.task_id not in ('D4.1', 'D4.2'):
            raise ContractError('Native provider supports D4.1/D4.2 per-case task plans only')
        plan._accepted(accepted)
        development.verify(plan.binding, accepted)
        return cls(plan)

    def _binding(self, binding):
        binding.validate_identity(self.plan.profile)
        if binding.to_dict() != self.plan.binding.to_dict():
            raise ContractError('D4 adapter binding identity mismatch')
        if (self.plan.corpus['task_id'] != binding.task_id or
                tuple(self.plan.corpus['cases']) != binding.case_ids):
            raise ContractError('D4 adapter corpus identity mismatch')

    def bindings(self):
        return (self.plan.binding,)

    def validate_submission(self, binding, artifact):
        self._binding(binding)
        return self.plan.validate_submission(artifact)

    def post_submit_stages(self, binding, accepted_receipt):
        """Pure full-case plan from accepted.verify(), with no stage execution."""
        self._binding(binding)
        expected = dict(schema_version='harbor-artifact-acceptance-v0.1',
                        task_id=binding.task_id, binding_sha256=binding.sha256,
                        profile_sha256=self.plan.profile.sha256)
        if not isinstance(accepted_receipt, Mapping) or any(accepted_receipt.get(k) != v for k,v in expected.items()):
            raise ContractError('D4 adapter requires the verified acceptance Mapping')
        if binding.task_id == 'D4.3' and not self.plan.per_case_cloth:
            # In the shared API None BROADCASTS; it cannot mean one batch Pod.
            raise ContractError('D4.3 requires one 12-case execution batch and one batch judge; shared per-case dispatch unsupported')
        seconds = next(s.data['active_seconds'] for s in self.plan.profile.stages if s.stage_id == 'execution')
        return tuple(self._data(call) for case in binding.case_ids for call in (
            self.plan.execution_invocation(case, seconds=seconds),
            self.plan.judge_invocation((case,))))

    def batch_plan(self, binding, accepted_receipt):
        """Explicit original D4.3 batch; never overload the broadcast SPI."""
        from caesrbench.harbor.artifact_batch import BatchPlan
        self._binding(binding)
        if (binding.task_id != 'D4.3' or self.plan.per_case_cloth or not isinstance(accepted_receipt,Mapping)
                or any(accepted_receipt.get(k) != v for k,v in dict(
                    schema_version='harbor-artifact-acceptance-v0.1',task_id=binding.task_id,
                    binding_sha256=binding.sha256,profile_sha256=self.plan.profile.sha256).items())):
            raise ContractError('D4.3 batch requires its verified accepted identity')
        def data(call):
            inputs = tuple(DataInput('static_'+str(i),'static',path,guest)
                for i,(path,guest) in enumerate(self.plan.static_destinations(call).items()))
            if call.stage_id == 'execution':
                inputs += (DataInput('submission','accepted','','/stage/submission'),
                           DataInput('submission_alias','accepted','','/submission'))
            return replace(call,failure_outputs=(),data_plan=StageDataPlan(inputs,
                output_root='/work' if call.stage_id=='execution' else '/work/results'))
        result = BatchPlan(tuple(data(self.plan.execution_invocation(case,seconds=180)) for case in binding.case_ids),
            data(self.plan.judge_invocation(binding.case_ids)),dict(names=list(binding.case_ids),
                expected_cases=list(binding.case_ids),case_groups=self.plan.corpus['case_groups'],
                tail_fraction=self.plan.config['tail_fraction']))
        result.validate(binding,self.plan.profile)
        return result

    def decode_batch_result(self, binding, reports, lifecycle, *, admission=None):
        """Consume the shared released batch reader, preserving original scorer units."""
        self._binding(binding)
        scope=lifecycle.get('scope') if isinstance(lifecycle,Mapping) else None
        if scope=='cluster_diagnostic':
            from caesrbench.harbor.artifact_admission import ArtifactAdmission
            from caesrbench.harbor.d43_native_owner import validate_release
            from caesrbench.harbor.schema import FileIdentity
            if not isinstance(admission,ArtifactAdmission):
                raise ContractError('Native batch decoding requires its exact admission')
            admission.validate(binding,self.plan.profile)
            if (admission.data['scope']!=scope or admission.sha256!=lifecycle.get('admission_sha256')
                    or admission.selected_case_ids!=binding.case_ids):
                raise ContractError('Native batch lifecycle/admission scope differs')
            owner_scope=lifecycle.get('native_owner_scope_sha256')
            FileIdentity('owner-scope.json',owner_scope)
            for stage in ('execution','judge'):
                record=lifecycle[stage]
                if (record.get('scope')!=scope or record.get('admission_sha256')!=admission.sha256
                        or record.get('native_owner_scope_sha256')!=owner_scope):
                    raise ContractError('Native batch receipt scope differs')
                validate_release(record.get('release',{}).get('evidence',{}).get('independent_owner'),
                    stage=stage,lease_id=record['lease']['lease_id'],
                    scope_sha256=owner_scope,
                    admission_sha256=admission.sha256,require_success=True)
        elif scope!='model_free_fixture':
            raise ContractError('Unsupported D4.3 batch lifecycle scope')
        expected = dict(schema='harbor-d43-batch-lifecycle-v1',task_id='D4.3',
            binding_sha256=binding.sha256,profile_sha256=self.plan.profile.sha256,
            case_ids=list(binding.case_ids),cleanup_confirmed=True,scope=scope,production_wired=False)
        if (binding.task_id != 'D4.3' or self.plan.per_case_cloth or not isinstance(lifecycle,Mapping)
                or any(lifecycle.get(k) != v for k,v in expected.items())
                or lifecycle.get('development_cleanup',{}).get('cleanup_confirmed') is not True
                or set(reports) != {'report.json'}):
            raise ContractError('D4.3 requires the authenticated complete batch lifecycle')
        execution,judge = lifecycle['execution'],lifecycle['judge']
        previous = lifecycle['execution_receipt_sha256']
        for record in (execution,judge):
            if (any(record.get(k) != lifecycle[k] for k in ('task_id','binding_sha256','profile_sha256',
                    'accepted_receipt_sha256','case_ids')) or record.get('cleanup_confirmed') is not True
                    or record.get('release',{}).get('resource_released') is not True
                    or record.get('release',{}).get('processes_stopped') is not True):
                raise ContractError('D4.3 batch identity/release differs from its lifecycle')
        if (execution['stage_id'] != 'execution' or judge['stage_id'] != 'judge' or judge['status'] != 'completed'
                or judge['upstream_receipt_sha256'] != previous
                or [m['case_id'] for m in execution['members']] != list(binding.case_ids)):
            raise ContractError('D4.3 requires one complete execution lease before one batch judge')
        report = reports['report.json']
        rows = _native_rows(report)
        if (len(rows) != 12 or [r.get('case',r.get('case_id')) for r in rows] != list(binding.case_ids)
                or any(type(r.get('valid')) is not bool for r in rows)):
            raise ContractError('D4.3 report must retain the original ordered twelve-case corpus')
        failures = execution['capture_failures']
        if (not isinstance(failures,dict) or not set(failures) <= set(binding.case_ids)
                or any(not isinstance(v,str) or not v for v in failures.values())):
            raise ContractError('Batch capture failure evidence is malformed')
        for member,row in zip(execution['members'],rows):
            if (member['status']=='candidate_failed' or member['case_id'] in failures) and row['valid']:
                raise ContractError('Confirmed execution failure must remain invalid in batch judge')
        evidence = [dict(execution_batch_receipt_sha256=previous,
                         judge_batch_receipt_sha256=lifecycle['judge_receipt_sha256'])]
        projection = gate_native_report(binding.task_id,report,self.plan.corpus,case_lifecycle={case:
            dict(status='evaluated',cleanup_confirmed=True,evidence=evidence) for case in binding.case_ids})
        converted = {r['case_id']:r for r in projection['result_gate']['cases']}
        result = {}
        for row in rows:
            case = row.get('case',row.get('case_id'));value = converted[case]
            value.update(scores={} if value['status']=='infrastructure_error' else {
                f'tail_{tail}':dict(value=row[f'score_tail_{tail}'] if row['valid'] else 0.,unit='percent') for tail in TAILS},
                raw_report={'cases':[row]})
            result[case] = CaseReport.from_dict(value)
        return result

    def _data(self, call):
        """Admission-bound namespace/config using the published shared types."""
        inputs = [DataInput('static_'+str(i), 'static', path, guest)
                  for i,(path,guest) in enumerate(self.plan.static_destinations(call).items())]
        if call.stage_id == 'execution':
            aliases = [('submission','/stage/submission')]
            # D4.1/.2 native rollout rewrites /submission paths. Match the
            # reviewed production projection exactly; it rejects extra aliases.
            if self.plan.binding.task_id not in ('D4.1','D4.2'):
                aliases += [('submission_alias','/submission'), ('work_submission_alias','/work/submission')]
            inputs.extend(DataInput(name, 'accepted', '', path) for name,path in aliases)
            liquid = self.plan.binding.task_id == 'D4.4'
            outputs = tuple(p.removeprefix('output/') for p in call.expected_outputs) if liquid else call.expected_outputs
            return replace(call, expected_outputs=outputs, failure_outputs=(),
                data_plan=StageDataPlan(tuple(inputs), output_root='/work/output' if liquid else '/work/capture'))
        capture_root = '/stage/score_inputs/' if self.plan.per_case_cloth else '/stage/captures/'
        inputs.append(DataInput('capture', 'stage', 'prediction.npz' if self.plan.per_case_cloth else '',
                                capture_root+call.case_key+('/prediction.npz' if self.plan.per_case_cloth else ''),
                                'execution', allow_missing_on_candidate_failure=True))
        failures = ReceiptValue('stage', ('execution_evidence','capture_failures'), 'execution')
        if self.plan.binding.task_id == 'D4.4' or self.plan.per_case_cloth:
            job_path = '/stage/score_inputs/job.json' if self.plan.per_case_cloth else '/stage/job.json'
            config = ConfigFile(job_path, dict(names=[call.case_key], failures=failures,
                expected_cases=list(self.plan.binding.case_ids), case_groups=self.plan.corpus['case_groups'],
                tail_fraction=self.plan.config['tail_fraction']))
        else:
            config = ConfigFile('/stage/failures.json', failures)
        return replace(call, data_plan=StageDataPlan(tuple(inputs), (config,), '/work/results'))

    def decode_result(self, binding, reports, lifecycle_receipt):
        """Consume shared reader snapshots without reopening pruned captures.

        Receipt status/cleanup comes exclusively from lifecycle_receipt. The
        shared reader has authenticated the JSON bytes; this decoder checks the
        task/case shape and applies existing native classification and metrics.
        """
        self._binding(binding)
        if binding.task_id == 'D4.3' and not self.plan.per_case_cloth:
            raise ContractError('D4.3 batch lifecycle is not supported by the per-case shared reader')
        lifecycle = lifecycle_receipt
        expected = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
                        binding_sha256=binding.sha256, profile_sha256=self.plan.profile.sha256)
        if not isinstance(lifecycle, Mapping) or any(lifecycle.get(k) != v for k,v in expected.items()):
            raise ContractError('D4 shared lifecycle identity mismatch')
        selected = lifecycle.get('selected_case_ids')
        if (not isinstance(selected, list) or not selected or len(set(selected)) != len(selected)
                or not set(selected) <= set(binding.case_ids) or not isinstance(reports, Mapping)
                or set(reports) != set(selected) or set(lifecycle.get('cases', {})) != set(selected)):
            raise ContractError('D4 shared report case coverage mismatch')
        if (lifecycle.get('cleanup_confirmed') is not True or
                lifecycle.get('development_cleanup', {}).get('cleanup_confirmed') is not True):
            raise ContractError('D4 shared cleanup not confirmed')
        acceptance = lifecycle.get('accepted_receipt_sha256')
        if not isinstance(acceptance, str) or len(acceptance) != 64 or any(c not in '0123456789abcdef' for c in acceptance):
            raise ContractError('D4 shared acceptance receipt identity missing')
        result = {}
        for case in selected:
            facts = lifecycle['cases'][case]
            stages = facts.get('stages', {})
            if facts.get('cleanup_confirmed') is not True or set(stages) != {'execution','judge'}:
                raise ContractError('D4 requires the complete execution/judge lifecycle')
            previous = None
            evidence = []
            for stage in ('execution','judge'):
                receipt = stages[stage]
                identity = dict(task_id=binding.task_id, binding_sha256=binding.sha256,
                                profile_sha256=self.plan.profile.sha256, accepted_receipt_sha256=acceptance,
                                case_id=case, stage_id=stage, upstream_receipt_sha256=previous)
                if (any(receipt.get(k) != v for k,v in identity.items()) or
                        receipt.get('cleanup_confirmed') is not True or
                        receipt.get('status') not in (('completed',) if stage=='judge' else ('completed','candidate_failed'))):
                    raise ContractError('D4 stage identity, status or cleanup mismatch')
                previous = hashlib.sha256(canonical_bytes(receipt) + b'\n').hexdigest()
                evidence.append(dict(stage_id=stage, receipt_sha256=previous))
            if set(reports[case]) != {'judge'} or set(reports[case]['judge']) != {'report.json'}:
                raise ContractError('D4 expects the original judge report.json')
            report = reports[case]['judge']['report.json']
            if self.plan.per_case_cloth and report.get('dispatch_schema') != 'd43-per-case-v1':
                raise ContractError('Expected versioned single-case cloth report')
            rows = _native_rows(report)
            if (len(rows) != 1 or rows[0].get('case', rows[0].get('case_id')) != case
                    or type(rows[0].get('valid')) is not bool):
                raise ContractError('D4 original report must contain exactly its authenticated case and validity')
            row = rows[0]
            failures = stages['execution'].get('execution_evidence', {}).get('capture_failures')
            if (not isinstance(failures, dict) or not set(failures) <= {case} or
                    any(not isinstance(v,str) or not v for v in failures.values())):
                raise ContractError('D4 requires explicit trusted capture failure evidence')
            if (stages['execution']['status'] == 'candidate_failed' or case in failures) and row['valid']:
                raise ContractError('Confirmed execution failure must remain invalid in native judge')
            projection = gate_native_report(binding.task_id, report, self.plan.corpus,
                case_lifecycle={case:dict(status='evaluated', cleanup_confirmed=True, evidence=evidence)})
            converted = projection['result_gate']['cases'][0]
            # Existing reporting.aggregate validated native tails/units. Invalid
            # candidates keep zero in every original tail, never leave the denominator.
            invalid = case in projection['coverage']['invalid_cases']
            scores = {} if converted['status']=='infrastructure_error' else {
                f'tail_{tail}':dict(value=0. if invalid else row[f'score_tail_{tail}'], unit='percent')
                for tail in TAILS}
            converted.update(scores=scores, raw_report=report)
            result[case] = CaseReport.from_dict(converted)
        return result

    def summarize_result(self, binding, reports):
        """Explicit native task aggregation; shared evaluation remains diagnostic.

        Called on this adapter's CaseReports, retaining 12-case/6+6 denominators
        and original D4.2 family / D4.5 success verdicts. Never grants qualification.
        """
        self._binding(binding)
        rows, facts = [], {}
        for case, report in reports.items():
            data = CaseReport.from_dict(report.data).data
            if data['task_id'] != binding.task_id or data['case_id'] != case:
                raise ContractError('D4 aggregation report identity mismatch')
            native = _native_rows(data['raw_report'])
            if len(native) != 1 or native[0].get('case', native[0].get('case_id')) != case:
                raise ContractError('D4 aggregation native case mismatch')
            rows.extend(native)
            facts[case] = dict(status=data['status'], cleanup_confirmed=data['cleanup_confirmed'], evidence=data['evidence'])
        return gate_native_report(binding.task_id, {'cases':rows}, self.plan.corpus, case_lifecycle=facts)
