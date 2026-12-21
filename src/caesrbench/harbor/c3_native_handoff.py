"""Typed native C3 handoffs with exact independent ownership/release evidence."""
from __future__ import annotations
import json
from pathlib import Path

from .c3_modes import C3ModeHandoff,OnlineTerminalReceipt
from .c3_session import _root
from .pipeline import StageHandoff
from .schema import ContractError,FileIdentity


def verify_native_cleanup(resources,local,independent,*,audit_files=None):
    """Refuse recording flags, empty cleanup, or unmatched Pod/Workload evidence."""
    resources=tuple(resources)
    if (not resources or any(not isinstance(r,dict) or not r.get('uid') or r['uid'].startswith('recording-')
            or not r.get('workload_uid') or r['workload_uid'].startswith('recording-') for r in resources)
            or len({r['uid'] for r in resources})!=len(resources)
            or len({r['workload_uid'] for r in resources})!=len(resources)
            or local.get('local_backend_cleanup_confirmed') is not True
            or set(local.get('allocated_roles',[]))!={r['role'] for r in resources}
            or independent.get('schema')!='harbor-artifact-independent-cleanup-v1'
            or independent.get('cleanup_confirmed') is not True):
        raise ContractError('Native C3 requires complete non-recording backend/API release')
    pods=independent.get('pods',[]);workloads=independent.get('workloads',[])
    if (len(pods)!=len(resources) or len(workloads)!=len(resources)
            or any(p.get('cleanup_confirmed') is not True for p in (*pods,*workloads))
            or {p.get('pod_uid') for p in workloads}!={r['uid'] for r in resources}
            or {p.get('workload_uid') for p in workloads}!={r['workload_uid'] for r in resources}):
        raise ContractError('Native C3 cleanup does not cover every actual Pod/Workload UID')
    paths={}
    from .artifact_backend import _owned_workload_identity
    for resource in resources:
        row=next(w for w in workloads if w['pod_uid']==resource['uid'])
        if row['workload_uid']!=resource['workload_uid']:
            raise ContractError('Native C3 cleanup Pod/Workload pairing differs')
        directory=_root(row['audit_directory'])
        if not any(_root(p.get('receipt','')).parent==directory for p in pods):
            raise ContractError('Native C3 Pod and Workload audit locations differ')
        for name in ('ownership.json','harbor-owned-workload.json'):
            path=directory/name
            from .harbor_supervisor import _read,_sha
            paths[str(path)]=_sha(path)
            value=_read(path)
            if name=='ownership.json':
                if value.get('uid')!=resource['uid']:raise ContractError('Native C3 ownership audit UID differs')
                ownership=value
            else:
                _,uid=_owned_workload_identity(value,namespace=ownership['namespace'],pod_name=ownership['name'],pod_uid=resource['uid'])
                if uid!=resource['workload_uid']:raise ContractError('Native C3 Workload audit UID differs')
    if audit_files is not None and paths!=audit_files:raise ContractError('Native C3 owned audit files changed after cleanup')
    return paths


class NativeC3ModeHandoff(C3ModeHandoff):
    def verify(self):
        value=StageHandoff.verify(self)
        if (value.get('schema')!='harbor-c3-native-mode-handoff-v1' or value.get('scope')!='cluster_diagnostic'
                or value.get('production_transport') is not True or value.get('primary_score') is not None
                or value.get('mode') not in ('online','replay','policy') or not value.get('context_sha256')
                or not value.get('session_id') or value.get('pair_cleanup',{}).get('cleanup_confirmed') is not True):
            raise ContractError('Exact native C3 mode handoff identity required')
        native=value.get('native_evidence')
        if not isinstance(native,dict) or set(native)!={'path','sha256'}:raise ContractError('Native C3 owner proof required')
        path=_root(native['path']);FileIdentity(path.name,native['sha256']).verify(path.parent)
        proof=json.loads(path.read_bytes())
        if (proof.get('schema')!='harbor-c3-native-owner-proof-v1' or proof.get('request_sha256')!=value['clock'].get('request_sha256')
                or proof.get('clock')!=value['clock'] or proof.get('context_sha256')!=value['context_sha256']
                or proof.get('accepted_receipt_sha256')!=value.get('accepted_receipt_sha256')
                or proof.get('binding_sha256')!=value['binding_sha256'] or proof.get('mode')!=value['mode']
                or proof.get('case_id')!=value['case_id'] or not proof.get('runtime_manifest_sha256')
                or proof.get('fixture_transport') is not False):
            raise ContractError('Native C3 owner proof differs from session/request/runtime')
        verify_native_cleanup(proof['resources'],proof['native_backend'],proof['independent_api'],audit_files=proof['audit_files'])
        projected=[{k:r[k] for k in ('uid','workspace_id','worker','role')} for r in proof['resources']]
        if value['resources']!=projected:raise ContractError('Native C3 handoff resource ownership differs')
        if value['mode']=='online' and value.get('accepted_receipt_sha256') is not None:
            raise ContractError('Native online handoff cannot fabricate acceptance')
        return value


class NativeOnlineTerminalReceipt(OnlineTerminalReceipt):
    def verify(self):
        value=NativeC3ModeHandoff.verify(self)
        if value['mode']!='online' or value['case_id']!='live_episode':raise ContractError('Original native online episode required')
        return value
