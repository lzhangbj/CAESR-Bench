"""Structural checks for private Hi4D engineering cases, never admission."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .data import _sha, generic_body_profile, numeric_npz


def check_case(case_root):
    root = Path(case_root)
    public = root/'public'
    if public.is_symlink() or any(p.is_symlink() for p in public.rglob('*')):
        raise ValueError('Public symlink')
    observations = json.loads((public/'observations.json').read_text())
    profile = json.loads((public/'task_profile.json').read_text())
    reference = json.loads((root/'private/reference.json').read_text())
    if (set(profile) != {'task_id', 'image_sizes', 'shared_intrinsics', 'smplx'}
            or profile['task_id'] != 'D1.4' or profile['shared_intrinsics'] is not False
            or profile['smplx'] != generic_body_profile()):
        raise ValueError('Unpinned or unexpected public profile fields')
    if (reference['task_id'] != 'D1.4' or reference['reference_kind'] != 'mesh'
            or reference['qualification'] != 'engineering_only'
            or reference['scientific_admission'] is not False):
        raise ValueError('This adapter cannot grant scientific qualification')
    ids = [f'image_{i:02d}' for i in range(6)]
    if [row['id'] for row in observations] != ids or set(profile['image_sizes']) != set(ids):
        raise ValueError('Require six opaque observation IDs')
    expected = {'observations.json', 'task_profile.json', 'TASK.md'}
    from caesrbench.runtime.d1_stages import validate_installed_interface
    expected.update(validate_installed_interface(public, 'D1.4'))
    for row in observations:
        if set(row) != {'id', 'file', 'width', 'height', 'sha256'}:
            raise ValueError('Unexpected observation fields')
        relative = f"observations/{row['id']}.png"
        if row['file'] != relative:
            raise ValueError('Unsafe observation path')
        expected.add(relative)
        path = public/relative
        if _sha(path) != row['sha256']:
            raise ValueError('Changed public pixels')
        with Image.open(path) as image:
            if (image.format != 'PNG' or image.mode != 'RGB' or image.info
                    or image.size != (row['width'], row['height']) or max(image.size) > 1024):
                raise ValueError('Public image format, dimensions or metadata mismatch')
        if profile['image_sizes'][row['id']] != [row['width'], row['height']]:
            raise ValueError('Profile dimensions mismatch')
    actual = {p.relative_to(public).as_posix() for p in public.rglob('*') if p.is_file()}
    if actual != expected:
        raise ValueError('Public file allowlist violation')
    inputs, hidden = reference['cameras']['inputs'], reference['cameras']['hidden']
    if [c['id'] for c in inputs] != ids or [c['id'] for c in hidden] != ['hidden_00', 'hidden_01']:
        raise ValueError('Reference camera IDs mismatch')
    for camera in hidden:
        expected_mask=f"private/masks/{camera['id']}_all.png"
        if reference.get('reference_support',{}).get('qualification')=='reviewed_conservative_input_support':
            expected_mask=f"private/masks/{camera['id']}_color_valid.png"
        if camera.get('mask') != expected_mask:
            raise ValueError('Hidden foreground mask must be explicit and private')
        if reference.get('reference_support'):
            if camera.get('silhouette_valid')!=f"private/masks/{camera['id']}_silhouette_valid.png":
                raise ValueError('Reviewed support requires fixed silhouette validity')
            for name in (camera['mask'],camera['silhouette_valid']):
                with Image.open(root/name) as image:
                    if image.mode!='L' or image.size!=(camera['width'],camera['height']):
                        raise ValueError('Invalid reviewed support mask')
    cameras = inputs + hidden
    if len({c['source_frame'] for c in cameras}) != 1 or len({c['source_camera_id'] for c in cameras}) != 8:
        raise ValueError('Expected eight cameras at one instant')
    for camera in cameras:
        pose = np.asarray(camera['world_from_camera'], float)
        if (pose.shape != (4, 4) or not np.isfinite(pose).all()
                or not np.allclose(pose[3], [0, 0, 0, 1])
                or not np.allclose(pose[:3, :3].T@pose[:3, :3], np.eye(3), atol=1e-5)
                or not np.isclose(np.linalg.det(pose[:3, :3]), 1, atol=1e-5)):
            raise ValueError('Invalid camera pose')
        values = [camera[k] for k in ('fx', 'fy', 'cx', 'cy', 'skew')] + camera['distortion']
        if len(camera['distortion']) != 5 or not np.isfinite(values).all() or min(camera['fx'], camera['fy']) <= 0:
            raise ValueError('Invalid reference intrinsics')
        relative = (f"private/hidden/{camera['id']}.png" if camera in hidden
                    else f"public/observations/{camera['id']}.png")
        if camera['image'] != relative:
            raise ValueError('Unexpected reference image location')
        with Image.open(root/relative) as image:
            if image.size != (camera['width'], camera['height']):
                raise ValueError('Reference image dimensions mismatch')
        for person in ('0', '1', 'all'):
            with Image.open(root/f"private/masks/{camera['id']}_{person}.png") as mask:
                if mask.mode != 'L' or mask.size != (camera['width'], camera['height']):
                    raise ValueError('Invalid private mask')
    arrays = numeric_npz(root/'private/reference.npz')
    body_policy = reference.get('body_reference_policy')
    if body_policy is not None:
        from caesrbench.domains.human_schema import load_artifact
        body_path = root/'private/smplx_reference_bodies.json'
        if (body_policy.get('version') != 'd1.4-smplx-surface-reference-v2'
                or _sha(body_path) != body_policy.get('reference_body_sha256')
                or arrays.get('smplx_reference_joints', np.empty(0)).shape != (2, 24, 3)):
            raise ValueError('Invalid same-model body reference binding')
        load_artifact(body_path)
    vertices, faces = arrays['vertices'], arrays['triangles']
    if (vertices.ndim != 2 or vertices.shape[1:] != (3,) or faces.ndim != 2
            or faces.shape[1:] != (3,) or faces.dtype.kind not in 'iu' or not len(faces)
            or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError('Invalid union mesh')
    if (arrays['face_person_ids'].shape != (len(faces),)
            or set(np.unique(arrays['face_person_ids'])) != {0, 1}
            or arrays['smpl_joints'].shape != (2, 24, 3)
            or arrays['smpl_vertices'].shape != (2, 6890, 3)
            or arrays['points'].ndim != 2 or arrays['points'].shape[1:] != (3,)
            or arrays['labels'].shape != (len(arrays['points']),)
            or set(np.unique(arrays['labels'])) != {0, 1}):
        raise ValueError('Invalid instance or body references')
    counts = np.unique(arrays['labels'], return_counts=True)[1]
    if arrays.get('normals',np.empty((0,3))).shape!=arrays['points'].shape or arrays.get('part_labels',np.empty(0)).shape!=arrays['labels'].shape:
        raise ValueError('Reference sample attributes are not aligned')
    if counts[0] != counts[1]:
        raise ValueError('Reference samples are not person-balanced')
    return dict(task_id='D1.4', structural_validation='passed', qualification='engineering_only',
                input_images=6, hidden_images=2, vertices=len(vertices), triangles=len(faces),
                points_per_person=int(counts[0]), scientific_admission=False,
                blockers=[b for b in reference['blockers'] if b!='smpl_smplx_mapping_bias_not_qualified'],
                diagnostic_limitations=(['converted_surface_fit_not_anatomical_truth'] if body_policy
                                        else ['smpl_smplx_mapping_bias_not_qualified']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case_root')
    print(json.dumps(check_case(parser.parse_args().case_root), indent=2))
