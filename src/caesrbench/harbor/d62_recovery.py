"""Inert verification of a completed D6.2 execution for a new judge diagnostic.

The failed original run stays unchanged. Recovery uses its exact immutable
capture and requires independently observed Pod and Workload release. A new
finite claim and one new judge Pod are owned by the ordinary D6 supervisor.
"""
import json
from pathlib import Path
import time

from .artifact_backend import _owned_workload_identity
from .d62_diagnostic import _trusted,sha,_write
from .pipeline import StageHandoff
from .schema import ContractError,relative_path

SCHEMA='harbor-d62-judge-recovery-v1'


def released_execution(root,*,binding,profile,accepted,expected=None):
    root=_trusted(root)
    files={}
    def read(name):
        path=_trusted(root/name)
        if not path.is_file() or path.stat().st_size>4*1024**2:
            raise ContractError('Small regular original recovery evidence required')
        files[name]=sha(path)
        return json.loads(path.read_bytes())
    final=read('result.json');controller=read('controller_receipt.json')
    if (final.get('status')!='infrastructure_error' or final.get('cleanup_confirmed') is not True
            or final.get('primary_score') is not None or final.get('qualification_passed') is not False
            or controller.get('local_cleanup_confirmed') is not True
            or controller.get('remote_cleanup_confirmed') is not True):
        raise ContractError('Recovery requires a failed original diagnostic with confirmed complete cleanup')
    row=read('receipts/execution/receipt.json')
    stage=next(s for s in profile.stages if s.stage_id=='execution')
    if (row.get('task_id')!='D6.2' or row.get('case_id')!='test_H1_a' or row.get('stage_id')!='execution'
            or row.get('status')!='completed' or row.get('cleanup_confirmed') is not True
            or row.get('binding_sha256')!=binding.sha256 or row.get('profile_sha256')!=profile.sha256
            or row.get('accepted_receipt_sha256')!=accepted.receipt_sha256
            or row.get('resource_request')!=stage.resource_request()):
        raise ContractError('Recovery execution differs from the exact completed original case')
    handoff=StageHandoff(root/'receipts/execution',files['receipts/execution/receipt.json']);handoff.verify()
    proof_files=sorted(root.glob('harbor_recovery_*.json'))
    if not proof_files:raise ContractError('Independent original resource release evidence required')
    proof_name=proof_files[-1].name;proof=read(proof_name)
    pods=proof.get('pods',[]);workloads=proof.get('workloads',[])
    if (proof.get('schema')!='harbor-artifact-independent-cleanup-v1' or proof.get('cleanup_confirmed') is not True
            or len(pods)!=2 or len(workloads)!=2
            or any(p.get('cleanup_confirmed') is not True for p in (*pods,*workloads))):
        raise ContractError('Both original execution and failed judge resources must be independently released')
    resources=[]
    for name in ('execution','judge'):
        directory=root/'stages'/name/'backend'
        owner=read(f'stages/{name}/backend/ownership.json')
        workload=read(f'stages/{name}/backend/harbor-owned-workload.json')
        work_name,uid=_owned_workload_identity(workload,namespace=owner['namespace'],pod_name=owner['name'],pod_uid=owner['uid'])
        rows=[w for w in workloads if w.get('audit_directory')==str(directory)]
        pod_rows=[p for p in pods if p.get('receipt')==str(directory/'requested.json')]
        if (len(rows)!=1 or len(pod_rows)!=1 or rows[0].get('pod_uid')!=owner['uid']
                or rows[0].get('workload_uid')!=uid or rows[0].get('name')!=work_name
                or rows[0].get('reason')!='observed_404' or pod_rows[0].get('reason')!='absent_known_uid'):
            raise ContractError('Original independent release does not match each exact Pod and Workload UID')
        resources.append(dict(stage=name,**owner,workload_name=work_name,workload_uid=uid))
    descriptor=dict(root=str(root),files=files,execution_receipt_sha256=handoff.receipt_sha256,
        independent_cleanup_receipt=proof_name,resources=resources,previous_status='infrastructure_error',execution_reused=True)
    if expected is not None and descriptor!=expected:raise ContractError('Pinned released execution evidence changed')
    return descriptor,handoff


def verify_released_resources(root,descriptor,*,api_factory=None):
    """Observe old exact resource names as absent using GET only.

    Shared cleanup intentionally accepts only audits inside its own run. Old
    resources already have authenticated release proofs, so recovery needs no
    foreign audit copy and no authority to delete or recreate them.
    """
    from caesrbench.runtime.kubernetes_qualification import Api
    api=(api_factory or Api)();deadline=time.monotonic()+120;rows=[]
    resources=descriptor['resources']
    if len(resources)!=2 or {r['stage'] for r in resources}!={'execution','judge'}:
        raise ContractError('Exact two original resource identities required')
    for resource in resources:
        if resource['namespace']!=api.namespace:raise ContractError('Original namespace changed')
        for name in (resource['name'],resource['workload_name']):
            relative_path(name)
            if '/' in name:raise ContractError('Original resource name is not a single path member')
        for kind,name,uid,route in (
                ('Pod',resource['name'],resource['uid'],api.pods+'/'+resource['name']),
                ('Workload',resource['workload_name'],resource['workload_uid'],
                 '/apis/kueue.x-k8s.io/v1beta1/namespaces/'+api.namespace+'/workloads/'+resource['workload_name'])):
            if time.monotonic()>=deadline:raise TimeoutError('Original resource observation deadline exhausted')
            value=api.call(route)
            if time.monotonic()>=deadline:raise TimeoutError('Original resource observation response arrived too late')
            row=dict(stage=resource['stage'],kind=kind,name=name,original_uid=uid,absent=value.get('api_error')==404)
            rows.append(row)
            if not row['absent']:
                _write(Path(root)/'reused-resource-observations.json',dict(confirmed=False,read_only=True,resources=rows))
                raise ContractError('Original resource name is live, replaced or absence is unconfirmed')
    result=dict(confirmed=True,read_only=True,resources=rows)
    _write(Path(root)/'reused-resource-observations.json',result)
    return result
