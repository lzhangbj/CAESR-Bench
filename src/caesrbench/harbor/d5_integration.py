"""D5.5 fixture integration over original task plans and native report codec.

Production native resources and D5.2's global gate remain separate capabilities.
No compiler, simulation, scoring algorithm or dimension source is replaced.
"""
from copy import deepcopy
from dataclasses import replace

from .results import CaseReport
from .schema import ContractError
from .tasks.d5_artifact import D5Artifact


class D55ArtifactBridge:
    def __init__(self, task, binding, accepted, development):
        if not isinstance(task,D5Artifact) or binding.task_id!='D5.5':
            raise ContractError('Original D5.5 typed task adapter required')
        task._accepted(binding,accepted,development)
        self.task,self.binding,self.accepted,self.development=task,binding,accepted,development

    def post_submit_stages(self,binding,accepted_receipt):
        if binding.sha256!=self.binding.sha256 or accepted_receipt!=self.accepted.verify():
            raise ContractError('D5.5 bridge acceptance changed')
        plans=self.task.post_submit_stages(binding,self.accepted,development=self.development)
        return tuple(replace(i,failure_outputs=()) if i.stage_id in ('compile','execution') else i for i in plans)

    def candidate_failure_invocations(self):
        return {(i.case_key,i.stage_id):replace(i,argv=(*i.argv,'--candidate-failed'))
                for i in self.post_submit_stages(self.binding,self.accepted.verify()) if i.stage_id=='judge'}

    def decode_result(self,binding,reports,lifecycle):
        self.task._accepted(binding,self.accepted,self.development)
        expected=dict(task_id=binding.task_id,binding_sha256=binding.sha256,
            profile_sha256=binding.profile_sha256,accepted_receipt_sha256=self.accepted.receipt_sha256,
            development_cleanup=self.development.cleanup,cleanup_confirmed=True)
        if (binding.sha256!=self.binding.sha256 or any(lifecycle.get(k)!=v for k,v in expected.items())
                or set(lifecycle.get('selected_case_ids',()))!=set(reports)
                or set(lifecycle.get('cases',{}))!=set(reports) or not set(reports)<=set(binding.case_ids)):
            raise ContractError('D5.5 bridge lifecycle identity changed')
        rows=[];originals={}
        for case,by_stage in reports.items():
            chain=lifecycle['cases'][case];stages=chain['stages'];group=chain.get('resource_group',{})
            skipped=chain.get('skipped_stages')
            names={'compile','judge'} if skipped==['execution'] else {'compile','execution','judge'} if skipped==[] else None
            if (chain.get('cleanup_confirmed') is not True or set(stages)!=names
                    or group.get('case_id')!=case or group.get('accepted_receipt_sha256')!=self.accepted.receipt_sha256
                    or group.get('binding_sha256')!=binding.sha256 or group.get('profile_sha256')!=binding.profile_sha256
                    or group.get('release',{}).get('resource_released') is not True
                    or group.get('release',{}).get('processes_stopped') is not True
                    or stages['judge'].get('resource_group_receipt_sha256')!=chain.get('resource_group_receipt_sha256')):
                raise ContractError('D5.5 needs authenticated same-lease release and exact skip route')
            for name,row in stages.items():
                static={f.path:f.sha256 for role in binding.stage_files(name).values() for f in role}
                if (row.get('stage_id')!=name or row.get('case_id')!=case
                        or row.get('accepted_receipt_sha256')!=self.accepted.receipt_sha256
                        or row.get('static_inputs')!=static or row.get('cleanup_confirmed') is not True
                        or row.get('status') not in (('completed',) if name=='judge' else ('completed','candidate_failed'))):
                    raise ContractError('D5.5 stage identity, static inputs or cleanup differ')
            if skipped and stages['compile']['status']!='candidate_failed':
                raise ContractError('Only failed compile may skip execution')
            if set(by_stage)!={'judge'} or set(by_stage['judge'])!={'report.json'}:
                raise ContractError('Original D5.5 report output required')
            native=deepcopy(by_stage['judge']['report.json'])
            if (native.get('case'),native.get('metric_version'))!=(case,'c2-observable-v1:D5.5'):
                raise ContractError('D5.5 native case/metric identity changed')
            originals[case]=deepcopy(native)
            helper=self.task._helper(binding,'caesrbench.tasks.c2_common.reporting')
            infra=(native.get('status') in helper.INFRA or native.get('failure_category',native.get('error_category')) in helper.INFRA)
            candidate_failed=any(stages[name]['status']=='candidate_failed' for name in ('compile','execution') if name in stages)
            if candidate_failed and not infra: native.update(valid=False,failure_category='candidate')
            rows.append(native)
        converted=self.task.convert_report(binding,dict(task_id='D5.5',corpus_version='c2-core12-v1',
            metric_version='c2-observable-v1:D5.5',cases=rows),cleanup_confirmed=True)
        result={}
        for row in converted['shared_result_gate']['cases']:
            if row['status'] not in ('evaluated','task_failed'):
                raise ContractError('Original D5.5 judge reports an unscorable infrastructure state')
            case=row['case_id'];row=dict(row,raw_report=originals[case],evidence=[dict(
                resource_group_receipt_sha256=lifecycle['cases'][case]['resource_group_receipt_sha256'],
                judge_output_sha256=lifecycle['cases'][case]['stages']['judge']['outputs']['report.json'])])
            result[case]=CaseReport.from_dict(row)
        return result
