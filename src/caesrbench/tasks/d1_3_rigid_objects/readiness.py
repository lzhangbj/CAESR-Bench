"""Fail-closed launch gate for the full-scene D1.3 candidate."""
import hashlib
import json
from pathlib import Path

REQUIRED = ('full_scene_coverage','reference_staticness','reference_uncertainty',
            'geometry_controls','appearance_controls','depth_controls','native_render_parity',
            'production_resource_run','images_only_baseline','isolation_and_cleanup','score_calibration',
            'direct_blend_submission')


def case_digest(case):
    root=Path(case);h=hashlib.sha256()
    for folder in ('public','private'):
        paths=sorted(p for p in (root/folder).rglob('*') if p.is_file()
                     and (folder=='public' or p.name in {'reference.json','reference.npz','fit_support.npz'}
                          or p.parent.name in {'hidden','validity','appearance_validity','ray_maps'}))
        for path in paths:
            if path.is_symlink():raise ValueError('Qualification cannot seal symlinked case files')
            h.update(path.relative_to(root).as_posix().encode());h.update(b'\0')
            with path.open('rb') as f:
                for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
    return h.hexdigest()


def code_digest():
    package=Path(__file__).resolve().parents[2]
    paths=list((package/'tasks/d1_3_rigid_objects').glob('*.py'))
    paths+=list((package/'tasks/d1_common').glob('*.py'))
    paths+=[package/relative for relative in (
        'domains/d13_native_scene.py','domains/d13_native_worker.py','domains/d1_build.py',
        'domains/blend_submission.py','domains/scene_sdk.py','domains/scene_limits.py',
        'runtime/d1_submission.py','tasks/d1_1_primitive_scene/blender_submission.py',
        'domains/mesh_renderer.py','domains/mesh_scene.py','domains/camera_projection.py',
        'runtime/d1_3_evaluation.py','runtime/d1_3_official.py','runtime/d1_3_campaign.py',
        'runtime/d1_profiles.py','runtime/d1_1_profiles.py','runtime/execution_profiles.py',
        'runtime/public_stream.py','runtime/d1_stages.py',
        'runtime/d1_cli.py','runtime/d1_smoke.py','runtime/d1_1_stages.py',
        'runtime/kubernetes_backend.py','runtime/artifact_transport.py','runtime/probes/session_worker.py',
        'runtime/gpu_compatibility.py','runtime/probes/gpu_compatibility.c',
        'runtime/probes/development_runtime.py',
        'runtime/probes/blender_runtime.py','runtime/probes/scientific_runtime.py',
        'tasks/d1_1_primitive_scene/geometry_alignment.py')]
    from caesrbench.tasks.d1_1_primitive_scene.readiness import SUPERVISOR_SOURCES
    paths.extend(package/Path(name).relative_to('src/caesrbench') for name in SUPERVISOR_SOURCES)
    paths.append(package/'tasks/d1_1_primitive_scene/readiness.py')
    h=hashlib.sha256()
    for path in sorted(set(paths)):
        h.update(path.relative_to(package).as_posix().encode());h.update(b'\0');h.update(path.read_bytes())
    return h.hexdigest()


def status(case, *, verify_digest=False):
    root=Path(case);path=root/'private/launch_qualification.json'
    if not path.is_file():
        return dict(ready=False,blockers=list(REQUIRED),official_run=False)
    record=json.loads(path.read_text());checks=record.get('checks',{})
    blockers=[name for name in REQUIRED if checks.get(name,{}).get('passed') is not True]
    mode=record.get('admission_mode')
    if mode not in {'released_reference_agreement','strict_physical_accuracy'}:
        blockers.append('undeclared_admission_mode')
    if mode=='strict_physical_accuracy' and record.get('uniform_physical_accuracy_qualified') is not True:
        blockers.append('uniform_physical_accuracy_not_qualified')
    # Presence of a declaration is not enough: each passing check must point to
    # a local immutable receipt whose hash was bound by the qualification run.
    for name in REQUIRED:
        row=checks.get(name,{})
        if row.get('passed') is not True:continue
        relative=Path(row.get('receipt',''))
        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0]!='private':
            blockers.append(name+':invalid_receipt');continue
        receipt=root/relative
        if (receipt.is_symlink() or not receipt.resolve().is_relative_to((root/'private').resolve()) or not receipt.is_file()
                or hashlib.sha256(receipt.read_bytes()).hexdigest()!=row.get('sha256')):
            blockers.append(name+':missing_or_changed_receipt')
    if not record.get('case_digest'):blockers.append('unfrozen_case')
    elif verify_digest and record['case_digest']!=case_digest(root):blockers.append('case_changed_since_qualification')
    if verify_digest and record.get('code_digest')!=code_digest():blockers.append('code_changed_since_qualification')
    return dict(ready=not blockers,blockers=blockers,case_digest=record.get('case_digest'),
                digest_verified=verify_digest,official_run=False,
                admission_mode=record.get('admission_mode','strict_physical_accuracy'),
                uniform_physical_accuracy_qualified=record.get('uniform_physical_accuracy_qualified',False))


def require_ready(case):
    result=status(case,verify_digest=True)
    if not result['ready']:raise ValueError('D1.3 official launch blocked: '+', '.join(result['blockers']))
    return result
