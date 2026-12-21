"""Exact D4.3 execution and released batch-judge input projections.

The submission alias is an immutable guest alias, never another writable copy.
Future case trees stay outside the guest work mount until their turn.
"""
from pathlib import Path, PurePosixPath
import hashlib
import shutil

from .artifact_backend import _plain, _sha
from .artifact_data import ResolvedData, guest_path
from .artifact_batch import BatchJudgeInputs
from .schema import ContractError, FileIdentity


def project(data, destination, *, judge=None):
    if not isinstance(data, ResolvedData):
        raise ContractError('D4.3 requires authenticated resolved data')
    data.verify()
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False)
    files={};aliases={}
    accepted=[i for i in data.inputs.values() if i.source=='accepted']
    if judge is None:
        if (data.output_root!='/work' or len(accepted)!=2
                or {i.guest_path for i in accepted}!={'/stage/submission','/submission'}
                or any((i.root,i.path,i.receipt_sha256,i.files)!=(accepted[0].root,accepted[0].path,
                    accepted[0].receipt_sha256,accepted[0].files) for i in accepted)):
            raise ContractError('D4.3 requires the exact two accepted aliases')
        aliases['/submission']='/stage/submission'
    elif (not isinstance(judge,BatchJudgeInputs) or accepted or data.output_root!='/work/results'):
        raise ContractError('D4.3 judge requires released captures and static truth only')
    for item in data.inputs.values():
        target=guest_path(item.guest_path)
        if target=='/submission':continue
        if PurePosixPath(target).parts[1] not in ('public','stage'):
            raise ContractError('Unexpected D4.3 guest input namespace')
        if item.source not in ('static','accepted'):
            raise ContractError('Batch captures must use the released batch projection')
        _plain(item.root)
        for name,identity in item.files.items():
            if name!=identity.path:raise ContractError('D4.3 input identity key changed')
            prefix=item.path+'/' if item.path else ''
            if item.path and name==item.path:guest=target
            else:
                if not name.startswith(prefix):raise ContractError('D4.3 projection prefix escape')
                guest=target+'/'+name[len(prefix):]
            if guest in files:raise ContractError('D4.3 input collision')
            identity.verify(item.root)
            path=root/guest.lstrip('/');path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(item.root/name,path)
            path.chmod(0o444|((item.root/name).stat().st_mode&0o111))
            if _sha(path)!=identity.sha256:raise ContractError('D4.3 projection changed during copy')
            files[guest]=identity.sha256
    if data.configs:raise ContractError('Original D4.3 static plans contain no generated configs')
    if judge is not None:
        judge.verify()
        for capture in judge.captures:
            base=guest_path(capture['guest_path'])
            if base!='/stage/score_inputs/'+capture['case_id']:
                raise ContractError('D4.3 capture case destination changed')
            if not set(capture['files'])<= {'prediction.npz'}:
                raise ContractError('Capture cannot overwrite private truth or judge job')
            source=_plain(capture['root'])
            for name,sha in capture['files'].items():
                target=base+'/'+name
                if target in files:raise ContractError('D4.3 capture collides with static judge input')
                FileIdentity(name,sha).verify(source)
                path=root/target.lstrip('/');path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source/name,path);path.chmod(0o444)
                if _sha(path)!=sha:raise ContractError('Released D4.3 capture changed during copy')
                files[target]=sha
        target='/stage/score_inputs/job.json'
        if target in files:raise ContractError('D4.3 trusted job collides with another input')
        path=root/target.lstrip('/');path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as stream:stream.write(judge.job_json)
        path.chmod(0o444);files[target]=hashlib.sha256(judge.job_json).hexdigest()
        judge.verify()
    data.verify()
    return root,files,aliases


def capacity(projections, *, workspace_mib, judge=False):
    """Fixed projected payload plus original capture bounds; no hard-quota claim."""
    payload=allocated=entries=0
    for root,files,_ in projections:
        for guest in files:
            row=(root/guest.lstrip('/')).stat();payload+=row.st_size
            allocated+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096);entries+=1
    directory_allocation=sum(max(p.stat().st_blocks*512,4096) for root,_,_ in projections
        for p in (root,*root.rglob('*')) if p.is_dir())
    allocated+=directory_allocation
    capture=16*1024**2 if judge else 12*8*1024**2
    overhead=512*1024**2
    required=allocated+capture+overhead
    if judge and payload>256*1024**2:
        raise ContractError('Original D4.3 judge input upload exceeds 256 MiB')
    if required>workspace_mib*1024**2:
        raise ContractError('Fixed D4.3 projection/captures exceed original workspace')
    return dict(projected_bytes=payload,projected_allocation_upper_bytes=allocated,directory_allocation_upper_bytes=directory_allocation,files=entries,
        capture_allowance_bytes=capture,bootstrap_logs_metadata_allowance_bytes=overhead,
        required_bytes=required,workspace_bytes=workspace_mib*1024**2,
        fixed_candidate_only=True,maximum_legal_candidate_capacity_proven=False,hard_filesystem_quota=False)
