"""D54 judge sees the exact original static inputs and one released capture."""
from pathlib import Path
from .d52_native_projection import copy_file
from .schema import ContractError,FileIdentity


def project(binding,invocation,package_root,accepted,upstream,destination):
    if binding.task_id!='D5.4' or invocation.stage_id!='judge' or invocation.data_plan is not None:
        raise ContractError('Exact original D54 static judge required')
    bound={f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
    selected=tuple(bound[name] for name in sorted(binding.stage_inputs['judge']))
    if invocation.inputs!=selected or invocation.case_key not in binding.case_ids:
        raise ContractError('D54 judge lost an original static input')
    if upstream is None:raise ContractError('D54 judge requires an independently released execution')
    receipt=upstream.verify()
    expected=dict(task_id='D5.4',binding_sha256=binding.sha256,profile_sha256=binding.profile_sha256,
        case_id=invocation.case_key,stage_id='execution',accepted_receipt_sha256=accepted.receipt_sha256)
    if (any(receipt.get(k)!=v for k,v in expected.items()) or receipt.get('cleanup_confirmed') is not True
            or receipt.get('status') not in ('completed','candidate_failed')):
        raise ContractError('D54 judge capture identity or release differs')
    destination=Path(destination)
    if (not destination.is_absolute() or destination.exists() or destination.resolve()!=destination
            or any(destination.is_relative_to(root) or root.is_relative_to(destination)
                   for root in (Path(package_root),accepted.directory,upstream.directory))):
        raise ContractError('D54 judge projection must have a fresh independent destination')
    (destination/'package').mkdir(parents=True);(destination/'upstream').mkdir()
    runtime={f.path for f in binding.runtime_files}
    for f in selected:
        if f.path not in runtime:copy_file(package_root,f,destination/'package'/f.path)
    if receipt['status']=='completed':
        if set(receipt['outputs'])!={'prediction.npz'}:raise ContractError('D54 successful capture must contain only original prediction')
        for name,sha in receipt['outputs'].items():
            copy_file(upstream.directory/'outputs',FileIdentity(name,sha),destination/'upstream'/name)
    elif receipt['outputs']:
        raise ContractError('D54 failed candidate must not supply a mutable or unrelated capture')
    upstream.verify()
    from .c2_cpu_install import inventory
    return destination,{'/package':'package','/upstream':'upstream'},inventory(destination)
