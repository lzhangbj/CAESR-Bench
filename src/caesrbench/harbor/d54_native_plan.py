"""D54 original24-stage plan and explicit failed-judge branches, without byte loss."""
from dataclasses import replace
from .adapters import StageInvocation
from .artifact_groups import invocation_data
from .d5_native_plan import factor as runtime_factor,expand_rows as runtime_expand,SCHEMA as RUNTIME_SCHEMA
from .schema import ContractError,FileIdentity,TaskBinding,canonical_bytes,digest

SCHEMA='harbor-d54-native-invocations-v1'


def keys(binding):
    if binding.task_id!='D5.4' or len(binding.case_ids)!=12 or len(set(binding.case_ids))!=12:
        raise ContractError('Exact original D54 twelve-case corpus required')
    return {(case,stage) for case in binding.case_ids for stage in ('execution','judge')}


def factor(binding,rows,branches):
    if set(rows)!=keys(binding) or set(branches)!={(case,'judge') for case in binding.case_ids}:
        raise ContractError('D54 requires all24 original rows and12 failed-judge branches')
    bound={f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
    for (case,stage),value in (*rows.items(),*branches.items()):
        if (type(value) is not StageInvocation or (value.case_key,value.stage_id)!=(case,stage)
                or value.data_plan is not None or type(value.inputs) is not tuple
                or value.inputs!=tuple(bound[name] for name in sorted(binding.stage_inputs[stage]))):
            raise ContractError('D54 row differs from its complete original static mapping')
    for key,branch in branches.items():
        if branch!=replace(rows[key],argv=rows[key].argv+('--candidate-failed',)):
            raise ContractError('D54 failed judge must retain the original command and every input')
    normal=runtime_factor(binding,rows);failed=runtime_factor(binding,branches)
    if normal['runtime_inputs']!=failed['runtime_inputs']:raise ContractError('D54 branch runtime inventory differs')
    by_case={row['case_id']:{k:v for k,v in row.items() if k not in ('case_id','stage_id')} for row in failed['rows']}
    for row in normal['rows']:
        if row['stage_id']=='judge':row['candidate_failure_invocation']=by_case[row['case_id']]
    normal['schema']=SCHEMA
    return normal


def expand_authenticated(plan,binding,expected_rows,expected_branches):
    """Reader requires the trusted original mapping, never infers completeness."""
    expected=factor(binding,expected_rows,expected_branches)
    fields=set(expected)
    if {k:v for k,v in plan.items() if k in fields}!=expected:
        raise ContractError('D54 compact plan differs from authenticated complete original rows')
    base={**plan,'schema':RUNTIME_SCHEMA};result=runtime_expand(base,binding)
    for row in result:
        if row['stage_id']=='judge':
            branch=dict(case_id=row['case_id'],stage_id='judge',**row['candidate_failure_invocation'])
            expanded=runtime_expand({**base,'rows':[branch]},binding)[0]
            row['candidate_failure_invocation']={k:v for k,v in expanded.items() if k not in ('case_id','stage_id')}
    return result


class OperationPlan:
    """One live installation operation; all plan fields are audited immutable.

    Only D54's original data_plan=None rows are accepted. Admission and the
    exact mapping/object identities are checked on every reuse. Outside the
    matching installation operation, a fresh complete digest is mandatory.
    """
    def __init__(self,binding,root,rows,branches,sha256):
        from pathlib import Path
        from .d55_native_plan import _immutable_invocation
        if (type(binding) is not TaskBinding or any(type(f) is not FileIdentity or type(f.path) is not str or type(f.sha256) is not str
                for f in (binding.selector,binding.release_manifest,*binding.public_files,*binding.private_files,*binding.runtime_files))):
            raise ContractError('D54 witness requires exact immutable binding identities')
        self.binding=binding;self.root=Path(root);self.rows=tuple(sorted(rows.items()));self.branches=tuple(sorted(branches.items()))
        for _,value in (*self.rows,*self.branches):
            if _immutable_invocation(value) or value.data_plan is not None:
                raise ContractError('D54 witness accepts only original immutable static rows')
        self.sha256=sha256;self.admission=None;self.operation=None;self.token=None
        self.full_checks=0;self.reuse_checks=0

    def bind(self,admission):
        from .artifact_admission import ArtifactAdmission
        if self.admission is not None or type(admission) is not ArtifactAdmission:raise ContractError('D54 plan admission binds exactly once')
        self.admission=admission;self.admission_sha=admission.sha256

    def verify(self,binding,root,rows,branches,admission):
        from pathlib import Path
        from .verification import current_verification
        if (binding is not self.binding or Path(root)!=self.root or admission is not self.admission
                or admission is None or admission.sha256!=self.admission_sha):
            raise ContractError('D54 witness installation or admission changed')
        for current,snapshot in ((rows,self.rows),(branches,self.branches)):
            if set(current)!={key for key,_ in snapshot} or any(current[key] is not value for key,value in snapshot):
                raise ContractError('D54 witness original invocation mapping changed')
        operation=current_verification();identities=frozenset((binding.selector,binding.release_manifest,
            *binding.public_files,*binding.private_files,*binding.runtime_files))
        reusable=(operation is not None and operation._active and operation.root==self.root and operation.identities==identities)
        if reusable and operation is self.operation and operation._token is self.token:
            self.reuse_checks+=1;return
        if digest(factor(binding,rows,branches))!=self.sha256:raise ContractError('D54 complete original plan digest changed')
        self.full_checks+=1;self.operation=operation if reusable else None;self.token=operation._token if reusable else None


class EvaluationPlan:
    """Authenticated complete rows before the first lease, one operation only."""
    def __init__(self,*,factory,registration,accepted,rows,plan,admission):
        from .verification import current_verification
        self.factory=factory;self.registration=registration;self.accepted=accepted;self.rows=rows
        self.branches=registration.candidate_failure_invocations;self.admission=admission
        self.operation=current_verification();b=factory.binding
        self.identities=frozenset((b.selector,b.release_manifest,*b.public_files,*b.private_files,*b.runtime_files))
        if (self.operation is None or not self.operation._active or self.operation.root!=factory.package_root
                or self.operation.identities!=self.identities):
            raise ContractError('D54 evaluation witness requires its live complete installation operation')
        self.token=self.operation._token
        raw=canonical_bytes(plan)
        if digest(plan)!=admission.data['invocation_sha256'] or raw!=canonical_bytes(factory.plan()):
            raise ContractError('D54 evaluation plan differs from complete admitted original rows')
        self.witness=OperationPlan(b,factory.package_root,rows,self.branches,factory.invocations_sha)
        self.witness.bind(admission)
        self.identity=(b.sha256,factory.profile.sha256,accepted.receipt_sha256,factory.backend_id)
        self.verify()

    def verify(self):
        from .verification import current_verification
        from .d54_native_backend import supports_inner_isolation
        f=self.factory;r=self.registration
        if (current_verification() is not self.operation or not self.operation._active or self.operation._token is not self.token
                or self.operation.root!=f.package_root or self.operation.identities!=self.identities
                or r.backend_factory is not f or r.binding is not f.binding or f.admission is not self.admission
                or r.candidate_failure_invocations is not self.branches or not supports_inner_isolation(r)
                or (r.binding.sha256,r.profile.sha256,self.accepted.receipt_sha256,r.backend_id)!=self.identity):
            raise ContractError('D54 evaluation registration/operation identity changed')
        self.witness.verify(f.binding,f.package_root,self.rows,self.branches,self.admission)
