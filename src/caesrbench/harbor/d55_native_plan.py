"""Lossless D5.5 runtime factoring, including each original failed-judge branch."""
from dataclasses import dataclass
from functools import cached_property
import json
from .d5_native_plan import factor as ordinary_factor,expand_rows as ordinary_expand,SCHEMA as ORDINARY_SCHEMA
from .artifact_groups import invocation_data
from .schema import ContractError,FileIdentity,canonical_bytes,digest,TaskBinding
from .adapters import StageInvocation

SCHEMA='harbor-d55-native-invocations-v1'


def _template_bytes(template):
    from .artifact_data import InputPath,ReceiptValue,_template
    def inspect(value):
        if type(value) in (str,int,float,bool,type(None)):return
        if type(value) in (list,tuple):
            for item in value:inspect(item)
        elif type(value) is dict:
            if any(type(key) is not str for key in value):raise ContractError('D5.5 template keys must be plain strings')
            for item in value.values():inspect(item)
        elif type(value) is InputPath:
            if type(value.name) is not str:raise ContractError('D5.5 mutable input-path reference')
        elif type(value) is ReceiptValue:
            if (type(value.source) is not str or type(value.key) is not tuple
                    or any(type(item) not in (str,int) for item in value.key)
                    or type(value.stage_id) not in (str,type(None))):
                raise ContractError('D5.5 mutable receipt reference')
        else:raise ContractError('D5.5 template contains an unrecognized mutable object')
    inspect(template)
    return canonical_bytes(_template(template))


def _immutable_invocation(invocation):
    """Audit every field before treating a frozen shell as an immutable value."""
    from .artifact_data import StageDataPlan,DataInput,ConfigFile
    i=invocation
    if (type(i) is not StageInvocation or type(i.stage_id) is not str or type(i.case_key) is not str
            or type(i.argv) is not tuple or any(type(x) is not str for x in i.argv)
            or type(i.inputs) is not tuple or any(type(f) is not FileIdentity or type(f.path) is not str
                or type(f.sha256) is not str for f in i.inputs)
            or type(i.expected_outputs) is not tuple or any(type(x) is not str for x in i.expected_outputs)
            or i.failure_outputs is not None and (type(i.failure_outputs) is not tuple or any(type(x) is not str for x in i.failure_outputs))):
        raise ContractError('D5.5 plan witness requires deeply immutable invocation fields')
    p=i.data_plan
    if p is None:return ()
    if type(p) is not StageDataPlan or type(p.inputs) is not tuple or type(p.configs) is not tuple or type(p.output_root) is not str:
        raise ContractError('D5.5 plan witness requires immutable data declarations')
    for data in p.inputs:
        if (type(data) is not DataInput or any(type(getattr(data,n)) is not str for n in ('name','source','path','guest_path'))
                or type(data.stage_id) not in (str,type(None)) or type(data.allow_missing_on_candidate_failure) is not bool):
            raise ContractError('D5.5 data input has mutable or unrecognized fields')
    snapshots=[]
    for config in p.configs:
        if type(config) is not ConfigFile or type(config.guest_path) is not str:
            raise ContractError('D5.5 config declaration changed')
        snapshots.append((config,_template_bytes(config.template)))
    return tuple(snapshots)


class OperationPlanWitness:
    """One factory's exact mappings, with a fresh full digest per operation.

    No byte verification is skipped here. The installation context itself must
    verify original bytes; this witness only avoids encoding the same immutable
    invocation fields repeatedly. Mutable config templates are checked each time.
    """
    def __init__(self,binding,root,rows,branches,sha256):
        from pathlib import Path
        if (type(binding) is not TaskBinding or any(type(f) is not FileIdentity or type(f.path) is not str or type(f.sha256) is not str
                for f in (binding.selector,binding.release_manifest,*binding.public_files,*binding.private_files,*(binding.runtime_files or ())))):
            raise ContractError('D5.5 witness requires exact immutable binding file identities')
        self.binding,self.root,self.sha256=binding,Path(root),sha256
        self.rows=tuple(sorted(rows.items()));self.branches=tuple(sorted(branches.items()))
        self.templates=tuple(snapshot for _,i in (*self.rows,*self.branches) for snapshot in _immutable_invocation(i))
        self.admission=None;self.operation=None;self.operation_token=None;self.full_checks=0;self.reuse_checks=0

    def bind(self,admission):
        from .artifact_admission import ArtifactAdmission
        if self.admission is not None or type(admission) is not ArtifactAdmission:
            raise ContractError('D5.5 witness admission binds once')
        self.admission=admission;self.admission_sha256=admission.sha256

    def verify(self,binding,root,rows,branches,admission):
        from pathlib import Path
        from .verification import current_verification
        if (binding is not self.binding or Path(root)!=self.root or admission is not self.admission
                or admission is None or admission.sha256!=self.admission_sha256):
            raise ContractError('D5.5 plan witness binding/admission/installation changed')
        for current,snapshot in ((rows,self.rows),(branches,self.branches)):
            if set(current)!={key for key,_ in snapshot} or any(current[key] is not value for key,value in snapshot):
                raise ContractError('D5.5 plan witness invocation mapping changed')
        for config,expected in self.templates:
            if _template_bytes(config.template)!=expected:raise ContractError('D5.5 mutable config template changed')
        operation=current_verification()
        expected=frozenset((binding.selector,binding.release_manifest,*binding.public_files,*binding.private_files,*(binding.runtime_files or ())))
        reusable=(operation is not None and operation._active and operation.root==self.root and operation.identities==expected)
        if not reusable:self.operation=None;self.operation_token=None
        if reusable and self.operation is operation and self.operation_token is operation._token:
            self.reuse_checks+=1;return
        if digest(factor(binding,rows,branches))!=self.sha256:raise ContractError('D5.5 complete original invocation digest changed')
        self.full_checks+=1
        self.operation=operation if reusable else None
        self.operation_token=operation._token if reusable else None


class D55EvaluationPlan:
    """One evaluation's authenticated immutable plan and live mapping witness.

    Constructed before any lease. Only the immutable canonical representation
    is retained; the caller's mutable plan dictionary is never reused.
    """
    def __init__(self,*,factory,registration,accepted,rows,plan,admission):
        from .verification import current_verification
        self.operation=current_verification()
        b=factory.binding
        self.expected_identities=frozenset((b.selector,b.release_manifest,*b.public_files,*b.private_files,*(b.runtime_files or ())))
        if (self.operation is None or not self.operation._active or self.operation.root!=factory.package_root
                or self.operation.identities!=self.expected_identities):
            raise ContractError('D5.5 evaluation witness requires a live installation operation')
        self.operation_token=self.operation._token
        self.factory=factory;self.registration=registration;self.accepted=accepted
        self.rows=rows;self.branches=registration.candidate_failure_invocations
        raw=canonical_bytes(plan)
        import hashlib
        self.sha256=hashlib.sha256(raw).hexdigest()
        if (self.sha256!=admission.data['invocation_sha256']
                or raw!=canonical_bytes(factory.plan())):
            raise ContractError('D5.5 evaluation plan differs from complete admitted rows')
        self.witness=OperationPlanWitness(factory.binding,factory.package_root,rows,self.branches,factory.invocations_sha)
        self.witness.bind(admission)
        self.admission=admission
        self.identity=(factory.binding.sha256,factory.profile.sha256,accepted.receipt_sha256,factory.backend_id)
        self.verify()

    def verify(self):
        from .verification import current_verification
        r=self.registration;f=self.factory
        if (current_verification() is not self.operation or not self.operation._active
                or self.operation._token is not self.operation_token
                or self.operation.root!=f.package_root or self.operation.identities!=self.expected_identities
                or r.backend_factory is not f or r.binding is not f.binding
                or r.candidate_failure_invocations is not self.branches
                or r.execution_resume is not None or r.terminal_policy is not None
                or (r.binding.sha256,r.profile.sha256,self.accepted.receipt_sha256,r.backend_id)!=self.identity
                or f.admission is not self.admission):
            raise ContractError('D5.5 evaluation registration or admission changed')
        self.witness.verify(f.binding,f.package_root,self.rows,self.branches,self.admission)

    def group(self,members):
        self.verify();members=tuple(members)
        if (len(members)!=2 or tuple(i.stage_id for i in members)!=('compile','execution')
                or members[0].case_key!=members[1].case_key
                or any(i is not self.rows.get((i.case_key,i.stage_id)) for i in members)):
            raise ContractError('D5.5 group is not the exact original evaluation pair')
        return D55OperationGroupPlan(self,members)


@dataclass(frozen=True)
class D55OperationGroupPlan:
    evaluation: D55EvaluationPlan
    members: tuple

    def matches_group(self,*,binding,profile,accepted,backend_id,invocations,admission):
        p=self.evaluation;p.verify()
        return (binding is p.factory.binding and admission is p.admission
            and tuple(invocations)==self.members
            and p.identity==(binding.sha256,profile.sha256,accepted.receipt_sha256,backend_id)
            and p.sha256==admission.data['invocation_sha256'])


def _keys(binding):
    if binding.task_id!='D5.5' or len(binding.case_ids)!=12 or len(set(binding.case_ids))!=12:
        raise ContractError('Exact original D5.5 twelve-case plan required')
    return {(c,s) for c in binding.case_ids for s in ('compile','execution','judge')}


def factor(binding,rows,branches):
    expected=_keys(binding)
    if set(rows)!=expected or set(branches)!={(c,'judge') for c in binding.case_ids}:
        raise ContractError('Complete D5.5 normal and candidate-failure mappings required')
    for (case,stage),invocation in (*rows.items(),*branches.items()):
        if (invocation.case_key,invocation.stage_id)!=(case,stage):raise ContractError('D5.5 plan row identity differs')
    value=ordinary_factor(binding,rows);failed=ordinary_factor(binding,branches)
    if value['runtime_inputs']!=failed['runtime_inputs']:raise ContractError('D5.5 branches have different runtime inventories')
    by_case={row['case_id']:{k:v for k,v in row.items() if k not in ('case_id','stage_id')} for row in failed['rows']}
    for row in value['rows']:
        if row['stage_id']=='judge':row['candidate_failure_invocation']=by_case[row['case_id']]
    value['schema']=SCHEMA
    return value


def validate_plan(plan,binding):
    """Validate structure/identities; original completeness needs admission digest.

    Required case/stage/branch coverage is checked here. Omitted nonruntime
    inputs or altered argv are rejected by the authenticated expected mapping
    in the factory and D55GroupPlan.matches_group, never inferred here.
    """
    if not isinstance(plan,dict) or plan.get('schema')!=SCHEMA:raise ContractError('Exact compact D5.5 plan schema required')
    expected=_keys(binding);rows=plan.get('rows')
    if (not isinstance(rows,list) or len(rows)!=len(expected)
            or any(not isinstance(row,dict) for row in rows)
            or {(row.get('case_id'),row.get('stage_id')) for row in rows}!=expected):
        raise ContractError('Missing, extra or duplicate D5.5 plan row')
    required={'case_id','stage_id','argv','inputs','expected_outputs','runtime_inputs_sha256'}
    optional={'data_plan','failure_outputs'}
    for row in rows:
        fields=required|({'candidate_failure_invocation'} if row['stage_id']=='judge' else set())
        if not fields<=row.keys() or set(row)-fields-optional:raise ContractError('D5.5 compact row fields differ')
        if row['stage_id']=='judge':
            branch=row['candidate_failure_invocation'];branch_required=required-{'case_id','stage_id'}
            if not isinstance(branch,dict) or not branch_required<=branch.keys() or set(branch)-branch_required-optional:
                raise ContractError('D5.5 candidate-failure row fields differ')
    table=[dict(path=f.path,sha256=f.sha256) for f in sorted(binding.runtime_files,key=lambda f:f.path)]
    if (plan.get('runtime_inputs')!=table or plan.get('runtime_inputs_sha256')!=digest(table)
            or plan.get('input_order')!='lexicographic_path'):
        raise ContractError('D5.5 runtime table differs from complete original inventory')
    runtime={f['path'] for f in table};static={f.path:f.sha256 for f in (*binding.public_files,*binding.private_files)}
    for row in rows:
        for entry in (row,row['candidate_failure_invocation']) if row['stage_id']=='judge' else (row,):
            if entry['runtime_inputs_sha256']!=plan['runtime_inputs_sha256']:
                raise ContractError('D5.5 invocation references another runtime inventory')
            inputs=entry['inputs'];seen=set()
            if not isinstance(inputs,list):raise ContractError('D5.5 explicit nonruntime inputs required')
            for f in inputs:
                if (not isinstance(f,dict) or set(f)!={'path','sha256'} or f['path'] in runtime or f['path'] in seen
                        or static.get(f['path'])!=f['sha256']):raise ContractError('D5.5 nonruntime identity changed')
                FileIdentity(**f);seen.add(f['path'])
    return plan


def expand_rows(plan,binding):
    validate_plan(plan,binding)
    base={**plan,'schema':ORDINARY_SCHEMA};result=ordinary_expand(base,binding)
    for row in result:
        if row['stage_id']!='judge':continue
        branch=dict(case_id=row['case_id'],stage_id='judge',**row['candidate_failure_invocation'])
        expanded=ordinary_expand({**base,'rows':[branch]},binding)[0]
        row['candidate_failure_invocation']={k:v for k,v in expanded.items() if k not in ('case_id','stage_id')}
    return result


@dataclass(frozen=True)
class D55GroupPlan:
    """One immutable admitted plan and deeply immutable group invocations.

    Mutable judge data templates remain represented only by canonical JSON here;
    the shared dispatcher separately rechecks their original adapter invocations.
    """
    _json: str
    members: tuple
    binding: TaskBinding

    def __post_init__(self):
        if not isinstance(self._json,str) or not isinstance(self.members,tuple) or type(self.binding) is not TaskBinding:
            raise ContractError('Immutable D5.5 group plan and exact binding required')
        for i in self.members:
            if (type(i) is not StageInvocation or i.data_plan is not None
                    or any(type(v) is not tuple for v in (i.argv,i.inputs,i.expected_outputs))
                    or i.failure_outputs is not None and type(i.failure_outputs) is not tuple
                    or any(type(f) is not FileIdentity for f in i.inputs)
                    or any(type(v) is not str for v in (*i.argv,*i.expected_outputs,*(i.failure_outputs or ())))):
                raise ContractError('D5.5 group invocations must be deeply immutable')

    @cached_property
    def sha256(self):return digest(json.loads(self._json))

    @classmethod
    def create(cls,plan,binding,invocations):
        value=cls(canonical_bytes(plan).decode(),tuple(invocations),binding)
        value._representation_valid
        return value

    @cached_property
    def _representation_valid(self):
        plan=json.loads(self._json);validate_plan(plan,self.binding);members=self.members
        if len(members)!=2 or tuple(i.stage_id for i in members)!=('compile','execution') or members[0].case_key!=members[1].case_key:
            raise ContractError('Original D5.5 compile/execution pair required')
        wanted=[dict(case_id=i.case_key,stage_id=i.stage_id,**invocation_data(i)) for i in members]
        selected=[row for row in plan['rows'] if row['case_id']==members[0].case_key and row['stage_id'] in ('compile','execution')]
        actual=ordinary_expand({**plan,'schema':ORDINARY_SCHEMA,'rows':selected},self.binding)
        if actual!=wanted:raise ContractError('D5.5 compact group differs from original invocations')
        return True

    @cached_property
    def _identity(self):
        data=json.loads(self._json)
        return tuple(data.get(k) for k in ('binding_sha256','profile_sha256','accepted_receipt_sha256','backend_id'))

    def matches_group(self,*,binding,profile,accepted,backend_id,invocations,admission):
        return (self._representation_valid and binding==self.binding
            and self.sha256==admission.data['invocation_sha256'] and tuple(invocations)==self.members
            and self._identity==(binding.sha256,profile.sha256,accepted.receipt_sha256,backend_id))
