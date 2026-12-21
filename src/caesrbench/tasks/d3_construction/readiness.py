"""Fail-closed evidence ledger for D3 construction release candidates.

A completed implementation or a self-comparison is not release qualification.
Gate evidence binds exact case bytes AND implementation bytes. Revisions stale
all approvals rather than accidentally inheriting historical D3 smoke results.
"""
import hashlib
import json
from pathlib import Path
from .contract import TASKS, read_json, validate_contract
from caesrbench.domains.construction_artifact import digest

GATES=('source_rights','reference_quality','public_evidence','public_only_reconstruction',
       'capture_parity','metric_controls','rig_behavior','resource_isolation',
       'full_workload','agent_pilot','release_review')


def tree_manifest(root):
    root=Path(root)
    result={}
    for path in sorted(root.rglob('*')):
        if path.is_symlink(): raise ValueError('Symlink in frozen input')
        if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc':
            result[path.relative_to(root).as_posix()]=digest(path)
    return result


def fingerprint(manifest):
    return hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def check(case_dir, source_dir):
    case=Path(case_dir);spec=validate_contract(read_json(case/'public/scene_contract.json'))
    binding=dict(case_sha256=fingerprint(tree_manifest(case/'public')),
                 private_sha256=fingerprint(tree_manifest(case/'private')),
                 source_sha256=fingerprint(tree_manifest(source_dir)))
    path=case/'qualification.json'
    ledger=read_json(path) if path.is_file() else {}
    failures=[]
    if ledger.get('version')!='d3-construction-qualification-v2': failures.append('missing_qualification_ledger')
    if ledger.get('task_id')!=spec['task_id']: failures.append('qualification_task_mismatch')
    if ledger.get('binding')!=binding: failures.append('stale_or_missing_binding')
    gates=ledger.get('gates',{})
    for name in GATES:
        record=gates.get(name,{})
        if record.get('status')!='passed': failures.append(name+':not_passed');continue
        evidence=record.get('evidence',[])
        if not evidence: failures.append(name+':missing_evidence')
        for item in evidence:
            relative=Path(item.get('path',''))
            if not relative.parts or relative.is_absolute() or '..' in relative.parts:
                failures.append(name+':unsafe_evidence');continue
            target=case/relative
            if any((case.joinpath(*relative.parts[:i+1])).is_symlink() for i in range(len(relative.parts))) or not target.is_file() or digest(target)!=item.get('sha256'):
                failures.append(name+':evidence_mismatch')
    return dict(task_id=spec['task_id'],benchmark_eligible=not failures,binding=binding,blockers=failures)
