"""Prepare current curated D2 cases without inheriting frozen admission.

Image selection, reviewed real references and representation revisions belong to
curation. The small procedural fixtures are explicit test inputs, not defaults.
"""
import hashlib
import json
from pathlib import Path
import shutil
from caesrbench.runtime.c1_release import registry

CURRENT_SOURCES = {
    row['task_id']: row['case_root'] for row in registry()['tasks']
    if row['task_id'].startswith('D2.')
}


def prepare_case(task_id, output, *, source=None, surface_wrists=False):
    from caesrbench.domains.animation_capture import parse_json
    from .metric_policy import soft_geometry_policy, SOFT_METRIC_VERSION
    from .supported_policy import HYBRID_VERSION, IMAGE_VERSION, TRAFFIC_SCENE_CONTRAST_VERSION
    if type(surface_wrists) is not bool or (surface_wrists and task_id != 'D2.4'):
        raise ValueError('Surface wrist revision is a D2.4-only boolean option')
    if source is None:
        from caesrbench.runtime.c1_release import case_path
        source = case_path(task_id)
    source=Path(source).resolve()
    output=Path(output)
    if output.exists():raise ValueError('Current case destination must not exist')
    def read(path):return parse_json(path.read_bytes())
    contract=read(source/'public/scene_contract.json')
    scoring=read(source/'private/scoring.json')
    if contract['task_id']!=task_id or scoring['task_id']!=task_id:
        raise ValueError('Curated source task mismatch')
    expected={'D2.3':HYBRID_VERSION,'D2.4':IMAGE_VERSION,'D2.5':TRAFFIC_SCENE_CONTRAST_VERSION}
    if task_id in expected and scoring['version']!=expected[task_id]:
        raise ValueError('Current reviewed real-reference metric required')
    if task_id=='D2.4' and contract.get('reconstruction',{}).get('submission_version')!='d2-reconstruction-v2':
        raise ValueError('Current optional-SMPL/image-texture representation required')
    # Copy only the case, never its sealed controller/admission or campaign.
    for part in ('public','private'):
        root=source/part
        if root.is_symlink() or any(p.is_symlink() for p in root.rglob('*')):
            raise ValueError('Curated cases must be self-contained without symlinks')
    def write(path,value):path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
    geometry=None
    if task_id in ('D2.1','D2.2'):
        geometry=soft_geometry_policy(read(source/'private/reference_assets.json'))
    shutil.copytree(source,output,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    if geometry is not None:
        for path in (output/'public/scoring_policy.json',output/'private/scoring.json'):
            value=read(path);value['geometry_metric']=geometry;write(path,value)
    if surface_wrists:
        from caesrbench.domains.reconstruction_surface_anchors import revise_contract
        contract = revise_contract(contract)
        write(output/'public/scene_contract.json', contract)
    from caesrbench.runtime.d2_reconstruction_stages import install_interface, public_interface
    # Refresh only the new copy. Frozen SDK bytes must not collide with the
    # current SDK or leave obsolete modules in an otherwise current bundle.
    shutil.rmtree(output/'public/interface',ignore_errors=True)
    for name in public_interface(task_id):
        path=output/'public'/name
        if path.is_file():path.unlink()
    install_interface(output/'public',task_id)
    manifest=output/'public/public_manifest.json'
    if manifest.exists():
        write(manifest,{p.relative_to(output/'public').as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((output/'public').rglob('*')) if p.is_file() and p!=manifest})
    # Refresh the complete inventory consumed by the pilot/stage verifier after
    # changing SDK, prompt, budget and scoring bytes in this new case.
    write(output/'private/public_integrity.json', {
        p.relative_to(output/'public').as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((output/'public').rglob('*')) if p.is_file()})
    # New source/policy needs its own qualification; original records stay intact.
    write(output/'private/current_preparation.json',dict(task_id=task_id,source=str(source),
        source_contract_sha256=hashlib.sha256((source/'public/scene_contract.json').read_bytes()).hexdigest(),
        metric_version=SOFT_METRIC_VERSION if geometry else scoring['version'],
        qualified=False,official_run_qualified=False,model_calls=0))
    return output
