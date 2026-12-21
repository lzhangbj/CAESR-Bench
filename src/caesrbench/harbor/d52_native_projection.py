"""D5.2 exact readonly package/submission/plugin projections and capacity."""
from pathlib import Path
import shutil

from .artifact_backend import _plain,_sha
from .schema import ContractError,FileIdentity

PUBLIC='tasks/D5.2/public'
RUNTIME='assets/runtimes/shared-cpu'
GIB=1024**3


def copy_file(source,identity,destination):
    identity.verify(source);target=_plain(destination)
    target.parent.mkdir(parents=True,exist_ok=True)
    with (source/identity.path).open('rb') as incoming,target.open('xb') as outgoing:
        shutil.copyfileobj(incoming,outgoing,length=1024**2)
    target.chmod(0o444|((source/identity.path).stat().st_mode&0o111))
    if _sha(target)!=identity.sha256:raise ContractError('D5.2 projection changed while copying')
    identity.verify(source)
    return target


def project(*,binding,invocation,package_root,accepted,destination,upstream_root=None,upstream_files=None):
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False)
    package_root=_plain(package_root)
    runtime={f.path:f for f in binding.runtime_files}
    selected={f.path:f for f in invocation.inputs}
    allowed=set(binding.stage_inputs[invocation.stage_id])
    if not set(selected)<=allowed or any(selected[p]!=f for p,f in runtime.items() if p in selected):
        raise ContractError('D5.2 projection differs from original static identities')
    for name,identity in selected.items():
        if name in runtime:continue  # Fully bound runtime is installed on its separate volume.
        copy_file(package_root,identity,root/'package'/name)
    public=root/'package'/PUBLIC
    if not public.is_dir():raise ContractError('D5.2 public toolchain projection missing')
    stage=root/'stage';stage.mkdir()
    if invocation.stage_id in ('gate_compile','gate_rollout'):
        receipt=accepted.verify();source=accepted.directory/'artifact'
        for row in receipt['files']:
            copy_file(source,FileIdentity(**row),stage/'submission'/row['path'])
        accepted.verify()
    elif invocation.stage_id=='execution':
        if upstream_files is None or set(upstream_files)!={'candidate.so'}:
            raise ContractError('D5.2 execution needs only its exact independent plugin copy')
    elif invocation.stage_id!='judge':raise ContractError('Unsupported D5.2 native stage')
    if upstream_files is not None:
        source=_plain(upstream_root)
        for name,sha in upstream_files.items():
            copy_file(source,FileIdentity(name,sha),stage/'upstream'/name)
        (stage/'upstream').mkdir(exist_ok=True)
    return root


def capacity(root,*,workspace_mib,capture_bytes,controller_bytes,retained_bytes=0):
    root=_plain(root);files=entries=payload=allocated=0
    for path in (root,*root.rglob('*')):
        if path.is_symlink():raise ContractError('Linked D5.2 projection')
        row=path.stat();entries+=1
        if path.is_dir():allocated+=max(row.st_blocks*512,4096)
        elif path.is_file():
            files+=1;payload+=row.st_size
            allocated+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096)
        else:raise ContractError('Nonregular D5.2 projection')
    if type(capture_bytes) is not int or capture_bytes<=0:
        raise ContractError('Explicit D5.2 engineering capture protection required')
    overhead=GIB;required=allocated+capture_bytes+overhead
    if required>workspace_mib*1024**2 or required+retained_bytes>controller_bytes:
        raise ContractError('D5.2 declared projection/capture/retention capacity exceeded')
    return dict(projected_bytes=payload,projected_allocation_upper_bytes=allocated,files=files,entries=entries,
        capture_protection_bytes=capture_bytes,overhead_allowance_bytes=overhead,required_bytes=required,
        workspace_bytes=workspace_mib*1024**2,controller_bytes=controller_bytes,retained_bytes=retained_bytes,
        fixed_candidate_only=True,hard_filesystem_quota=False,maximum_legal_capacity_proven=False,
        capture_limit_failure='infrastructure_error',historical_build_download_bytes=32*1024**2,
        historical_result_download_bytes=96*1024**2)
