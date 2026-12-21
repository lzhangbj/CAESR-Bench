"""D5.5 same-lease member projections with authenticated readonly compiler output."""
from pathlib import Path
from .artifact_backend import _plain
from .c2_ordinary_projection import project as ordinary_project
from .d52_native_projection import copy_file,capacity,RUNTIME
from .schema import ContractError,FileIdentity,canonical_bytes,digest

PUBLIC='tasks/D5.5/public'


def group_projection(binding,invocation,package_root,accepted,destination,*,upstream=None):
    if binding.task_id!='D5.5' or invocation.stage_id not in ('compile','execution') or invocation.data_plan is not None:
        raise ContractError('Exact original D5.5 group invocation required')
    root=_plain(destination);root.mkdir(parents=True,exist_ok=False)
    identities={f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
    runtime={f.path for f in binding.runtime_files};allowed=set(binding.stage_inputs[invocation.stage_id])
    for f in invocation.inputs:
        if f.path not in allowed or identities.get(f.path)!=f:raise ContractError('D5.5 original static input identity differs')
        if f.path not in runtime:copy_file(package_root,f,root/'package'/f.path)
    if not (root/'package'/PUBLIC).is_dir():raise ContractError('D5.5 original public projection missing')
    record=accepted.verify();source=accepted.directory/'artifact'
    for row in record['files']:copy_file(source,FileIdentity(**row),root/'stage/submission'/row['path'])
    accepted.verify();plugin=None
    if invocation.stage_id=='execution':
        if upstream is None or upstream.stage_id!='compile':raise ContractError('D5.5 execution requires the stopped compile snapshot')
        upstream.verify();files={f.path:f.sha256 for f in upstream.files}
        if 'contact.so' not in files or not any(n.startswith('sdk/') for n in files):
            raise ContractError('Original D5.5 compiled library and SDK required')
        for f in upstream.files:copy_file(upstream.directory,f,root/'stage/upstream'/f.path)
        # Only original compiler outputs enter /upstream. The manifest is a
        # separate readonly trusted stage file, never a command-line inventory.
        raw=canonical_bytes(files);(root/'stage/plugin-identity.json').write_bytes(raw)
        (root/'stage/plugin-identity.json').chmod(0o444);plugin=digest(files);upstream.verify()
    elif upstream is not None:raise ContractError('D5.5 compile cannot inherit a previous member')
    return root,plugin


def judge_projection(data,destination):
    if any(item.source=='accepted' for item in data.inputs.values()):raise ContractError('D5.5 judge cannot receive candidate source')
    root,mounts,files=ordinary_project(data,destination)
    if set(p.name for p in root.iterdir())-{'package','stage','upstream'}:
        raise ContractError('D5.5 judge projection namespace differs')
    (root/'stage').mkdir(exist_ok=True)
    if (root/'upstream').exists():(root/'upstream').rename(root/'stage/upstream')
    if not (root/'package'/PUBLIC).is_dir():raise ContractError('D5.5 judge public input missing')
    data.verify();return root
