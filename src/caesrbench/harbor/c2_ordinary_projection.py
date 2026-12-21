"""Exact ordinary C2 projections and measured fixed-input capacity checks."""
from pathlib import Path, PurePosixPath
import shutil

from .artifact_backend import _plain, _sha
from .artifact_data import ResolvedData, guest_path
from .schema import ContractError

ALIASES={'/stage/submission','/submission','/work/submission','/tmp/submission'}


def project(data,destination):
    if not isinstance(data,ResolvedData):raise ContractError('Resolved ordinary C2 data required')
    data.verify();root=_plain(destination);root.mkdir(parents=True,exist_ok=False)
    mounts={};files={};accepted=None
    def copy(target,source=None,raw=None,expected=None):
        guest_path('/'+target);out=root/target
        if target in files:raise ContractError('Ordinary C2 input collision')
        out.parent.mkdir(parents=True,exist_ok=True)
        if source is None:out.write_bytes(raw)
        else:shutil.copyfile(source,out)
        out.chmod(0o444|((source.stat().st_mode&0o111) if source is not None else 0))
        actual=_sha(out)
        if expected is not None and actual!=expected:raise ContractError('Ordinary C2 projection drift')
        files[target]=actual
    for item in data.inputs.values():
        target=guest_path(item.guest_path)
        if item.source=='accepted':
            if target not in ALIASES or item.path:raise ContractError('Exact accepted root alias required')
            identity=(str(item.root),tuple(sorted((n,f.sha256) for n,f in item.files.items())))
            if accepted is not None and accepted!=identity:raise ContractError('Accepted aliases differ')
            mounts[target]='_accepted'
            if accepted is not None:continue
            accepted=identity;target='/_accepted'
        else:
            parts=PurePosixPath(target).parts
            if len(parts)<2 or parts[1] not in ('public','stage','package','upstream'):
                raise ContractError('Unsupported ordinary C2 static namespace')
            mounts['/'+parts[1]]=parts[1]
        if not item.files:(root/target.lstrip('/')).mkdir(parents=True,exist_ok=True)
        for name,f in item.files.items():
            f.verify(item.root)
            if item.path and name==item.path:guest=target
            else:
                prefix=item.path+'/' if item.path else ''
                if not name.startswith(prefix):raise ContractError('Input path escaped original mapping')
                guest=target+'/'+name[len(prefix):]
            copy(guest.lstrip('/'),source=item.root/name,expected=f.sha256)
    for target,raw in data.configs.items():
        if not target.startswith('/stage/'):raise ContractError('Generated C2 input outside private stage namespace')
        copy(target.lstrip('/'),raw=raw);mounts['/stage']='stage'
    # Nested mounts need empty placeholders inside their readonly parent tree.
    if '/stage/submission' in mounts:(root/'stage/submission').mkdir(parents=True,exist_ok=True)
    data.verify();return root,mounts,files


def capacity(runtime,data,profile,task,stage,*,overhead=512*1024**2):
    m=runtime.verify(full=False)
    from .c2_ordinary_runtime import VERSION
    from .c2_ordinary_resources import runtime_revision
    revised=runtime_revision(runtime.kind, VERSION) is not None
    runtime_inputs=stage=='execution' and not revised
    runtime_bytes=sum(((r['bytes']+4095)//4096)*4096 for r in m['files'].values())
    # Charge accepted aliases once, as project() does. Charge all other inputs
    # independently: equal bytes at distinct destinations still consume storage.
    inputs=0;accepted=False
    for item in data.inputs.values():
        if item.source=='accepted':
            if accepted:continue
            accepted=True
        for name in item.files:
            row=(item.root/name).stat();inputs+=max(row.st_blocks*512,((row.st_size+4095)//4096)*4096)
    inputs+=sum(((len(raw)+4095)//4096)*4096 for raw in data.configs.values())
    # Original rootfs is installed sequentially before input transfer. No full
    # installer/input duplicate shares workspace at the same time. 1 GiB covers
    # base OS/runsc/driver bookkeeping; final sampled audit checks actual bytes.
    base_allowance=1024**3
    setup_workspace=max(runtime_bytes,inputs)+overhead+base_allowance
    # Judge captures retain the original large workspace allowance. They move
    # outside writable work on the same volume and are readonly mounted; they
    # must not acquire an accidental 24 GiB runtime-volume capture ceiling.
    active_runtime=runtime_bytes+(inputs if runtime_inputs else 0)+base_allowance
    if revised:setup_workspace=max(setup_workspace,2*inputs+overhead+base_allowance)
    scratch=8*1024**3 if task=='D6.3' and stage=='execution' and not revised else 0
    if setup_workspace>profile.workspace_mib*1024**2 or active_runtime>profile.runtime_storage_mib*1024**2:
        raise ContractError('Measured fixed runtime/input setup overlap exceeds diagnostic capacity')
    if scratch+overhead>profile.workspace_mib*1024**2:raise ContractError('Original scratch plus overhead exceeds workspace')
    return dict(runtime_input_allocation_upper_bytes=runtime_bytes,immutable_input_allocation_upper_bytes=inputs,
        setup_workspace_required_bytes=setup_workspace,active_runtime_required_bytes=active_runtime,
        immutable_input_volume='runtime' if runtime_inputs else 'workspace',
        active_workspace_scratch_bytes=scratch,workspace_overhead_bytes=overhead,base_runtime_allowance_bytes=base_allowance,
        workspace_bytes=profile.workspace_mib*1024**2,runtime_bytes=profile.runtime_storage_mib*1024**2,
        fixed_candidate_only=True,maximum_legal_candidate_capacity_proven=False,hard_disk_quota=False)
