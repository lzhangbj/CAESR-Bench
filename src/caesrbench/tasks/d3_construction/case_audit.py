"""Audit candidate public evidence and source isolation before any agent run."""
from pathlib import Path
import hashlib
from .contract import read_json,validate_contract

PRIVATE_EXTENSIONS={'.npz','.npy','.obj','.stl','.ply','.urdf','.mjcf','.xml','.fbx','.abc','.mdd','.blend',
                    '.glb','.gltf','.usd','.usda','.usdc','.usdz','.dae','.3ds','.off',
                    '.step','.stp','.iges','.igs','.3mf','.las','.laz','.e57',
                    '.zip','.tar','.gz','.7z','.rar'}
PRIVATE_KEYS={'witness','private_reference','reference_capture','ground_truth_mesh','skin_weights','inverse_bind_matrices','vertices','triangles'}


def audit_public(public):
    public=Path(public);spec=validate_contract(read_json(public/'scene_contract.json'))
    problems=[];files={};allowed=set()
    if spec.get('profile')=='d3.5-horse-images-v1-candidate' and spec['supplied_assets']:
        problems.append('image_horse_must_not_supply_assets')
    for asset in spec['supplied_assets']:
        if not isinstance(asset,dict) or not {'path','sha256','purpose'}<=set(asset):
            problems.append('supplied_asset_inventory_incomplete');continue
        path=Path(asset['path'])
        if path.is_absolute() or '..' in path.parts:problems.append('unsafe_supplied_asset');continue
        if spec['task_id']!='D3.5' and path.suffix.lower() in PRIVATE_EXTENSIONS:
            problems.append('geometry_not_allowed_for_construction_task:'+path.as_posix())
        allowed.add(path.as_posix())
        actual=public/path
        linked=any(public.joinpath(*path.parts[:i+1]).is_symlink() for i in range(len(path.parts)))
        if linked or not actual.is_file() or hashlib.sha256(actual.read_bytes()).hexdigest()!=asset['sha256']:
            problems.append('supplied_asset_hash_mismatch:'+path.as_posix())
    for path in sorted(public.rglob('*')):
        relative=path.relative_to(public).as_posix()
        if path.is_symlink():problems.append('symlink:'+relative);continue
        if not path.is_file():continue
        files[relative]=hashlib.sha256(path.read_bytes()).hexdigest()
        if path.suffix.lower() in PRIVATE_EXTENSIONS and relative not in allowed:
            problems.append('undeclared_geometry_asset:'+relative)
        if path.suffix.lower()=='.json' and relative not in allowed:
            try:value=read_json(path)
            except (ValueError,UnicodeError):problems.append('invalid_json:'+relative);continue
            def visit(v):
                if isinstance(v,dict):
                    for k,x in v.items():
                        if k in PRIVATE_KEYS and (k not in {'vertices','triangles'} or isinstance(x,(list,dict))):
                            problems.append('private_field:'+relative+':'+k)
                        visit(x)
                elif isinstance(v,list):
                    for x in v:visit(x)
            visit(value)
    for entry in spec['evidence']:
        if not isinstance(entry,dict) or not {'path','role'}<=set(entry):problems.append('evidence_inventory_incomplete');continue
        relative=Path(entry['path'])
        if relative.is_absolute() or '..' in relative.parts or relative.as_posix() not in files:
            problems.append('missing_or_unsafe_evidence:'+relative.as_posix())
    if not spec['evidence']:problems.append('no_evidence')
    if not (public/'TASK.md').is_file():problems.append('missing_task_brief')
    if spec['task_id']=='D3.5' and spec.get('profile')!='d3.5-horse-images-v1-candidate' and not spec['supplied_assets']:problems.append('missing_unrigged_model')
    return dict(task_id=spec['task_id'],status='mechanical_public_audit',passed=not problems,
        problems=problems,files=files,benchmark_eligible=False,
        limitation='Mechanical checks do not prove reference sufficiency, correct asset stripping or absence of all leaks.')
