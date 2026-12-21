"""Maintainer evidence gate; score availability is separate from admission."""
import hashlib
import json
from pathlib import Path


def fingerprint(case):
    from caesrbench.domains import native_geometry, native_worker, native_scene, blend_submission, d1_build, scene_sdk, scene_limits, mesh_scene
    from caesrbench.runtime import d1_submission
    from caesrbench.runtime.d1_profiles import profile_id, stage_allocation
    from caesrbench.tasks.d1_1_primitive_scene import blender_submission
    from . import scoring, native_judge, registration
    files = [Path(__file__), Path(native_worker.__file__), Path(native_geometry.__file__), Path(native_scene.__file__), Path(scoring.__file__),
             Path(native_judge.__file__), Path(registration.__file__), Path(native_worker.__file__).with_name('native_render_policy.json'),
             Path(case)/'private/reference.json', Path(case)/'private/reference.npz']
    files += sorted((Path(scoring.__file__).parent.parent/'d1_common').glob('*.py'))
    # Admission belongs to the exact submission/preparation protocol as well as
    # the scorer. Old program-built scene receipts cannot qualify direct assets.
    files += [Path(module.__file__) for module in
              (blend_submission, d1_build, scene_sdk, scene_limits, mesh_scene, d1_submission, blender_submission)]
    files += [Path(native_worker.__file__).with_name(name) for name in
              ('BLEND_SUBMISSION.md', 'NATIVE_SCENE_INTERFACE.md', 'CAMERA_INTERFACE.md')]
    reference = json.loads((Path(case)/'private/reference.json').read_text())
    for camera in reference['cameras']['inputs'] + reference['cameras']['hidden']:
        files.append(Path(case)/camera['image'])
        files.append(Path(case)/(camera.get('geometry_auxiliary') or camera['auxiliary']))
    files += sorted((Path(case)/'private/scoring_masks').glob('*.npz'))
    digest = hashlib.sha256()
    digest.update(json.dumps(dict(profile=profile_id('D1.5'),
        submission_format=blend_submission.VERSION,
        stages={role:stage_allocation('D1.5',role).disclosure()
                for role in ('development','build','judge')}),
        sort_keys=True,separators=(',', ':')).encode())
    for path in files:
        digest.update(path.name.encode())
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024**2), b''):
                digest.update(chunk)
    return digest.hexdigest()


def readiness(case):
    path = Path(case)/'private/native_qualification.json'
    correctness = ('renderer_parity', 'registration_controls', 'geometry_audit', 'score_controls')
    required = correctness + ('resource_measurement',)
    if not path.is_file():
        return dict(ready=False, score_ready=False, blockers=list(required), scientific_admission=False)
    receipt = json.loads(path.read_text())
    blockers = [key for key in required if receipt.get(key, {}).get('passed') is not True]
    if receipt.get('fingerprint') != fingerprint(case):
        blockers.append('stale_qualification')
    # Receipts are private maintainer inputs, never copied out of a submission.
    score_ready = not any(key in blockers for key in correctness+('stale_qualification',))
    return dict(ready=not blockers, score_ready=score_ready, blockers=blockers, scientific_admission=False,
                fingerprint=receipt.get('fingerprint'))
