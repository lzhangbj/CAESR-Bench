"""Pinned generic SMPL-X forward evaluation; no target information."""
import hashlib
from pathlib import Path
import numpy as np
from caesrbench.domains.human_schema import MODEL_HASHES, validate_artifact

NUMPY_EVALUATOR = 'caesrbench-smplx-lbs-v1'


def _load_model(path, gender):
    with path.open('rb') as handle:
        # Python 3.10 is used by the standalone development runtime.
        hasher = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            hasher.update(chunk)
        digest = hasher.hexdigest()
    if digest != MODEL_HASHES[gender]:
        raise ValueError('Generic model hash mismatch')
    with np.load(path, allow_pickle=False) as source:
        model = {key: source[key].copy() for key in ('v_template', 'posedirs', 'J_regressor', 'kintree_table', 'weights')}
        # SMPL-X v1.1: 300 identity components followed by 100 expressions.
        model['shapedirs'] = source['shapedirs'][:, :, list(range(10)) + list(range(300, 310))].copy()
    return model


def _forward_numpy(record, model):
    """Standard linear blend skinning, float64 and full flat-hand axis angles.

    Returns 55 kinematic joints only; extra face/vertex landmarks are unscored.
    Numerical agreement is tested against the pinned official smplx package.
    """
    coefficients = np.concatenate([np.asarray(record[key], dtype=np.float64) for key in ('betas', 'expression')])
    shaped = model['v_template'] + np.einsum('vck,k->vc', model['shapedirs'], coefficients)
    joints = model['J_regressor'] @ shaped
    pose = np.concatenate([np.asarray(record[key], dtype=np.float64).reshape(-1, 3) for key in
                           ('global_orient', 'body_pose', 'jaw_pose', 'leye_pose', 'reye_pose', 'left_hand_pose', 'right_hand_pose')])
    angles = np.linalg.norm(pose, axis=1)
    axes = pose / np.where(angles == 0, 1, angles)[:, None]
    angles = np.remainder(angles, 2 * np.pi)
    cross = np.zeros((55, 3, 3))
    cross[:, 0, 1] = -axes[:, 2]; cross[:, 0, 2] = axes[:, 1]
    cross[:, 1, 0] = axes[:, 2]; cross[:, 1, 2] = -axes[:, 0]
    cross[:, 2, 0] = -axes[:, 1]; cross[:, 2, 1] = axes[:, 0]
    rotations = np.eye(3)[None] + np.sin(angles)[:, None, None] * cross + (1-np.cos(angles))[:, None, None] * (cross @ cross)
    offsets = model['posedirs'].reshape(-1, 486) @ (rotations[1:] - np.eye(3)).ravel()
    posed = shaped + offsets.reshape(-1, 3)
    parents = model['kintree_table'][0]
    transforms = np.zeros((55, 4, 4))
    for index in range(55):
        local = np.eye(4)
        local[:3, :3] = rotations[index]
        local[:3, 3] = joints[index] if index == 0 else joints[index] - joints[parents[index]]
        transforms[index] = local if index == 0 else transforms[parents[index]] @ local
    output_joints = transforms[:, :3, 3].copy()
    transforms[:, :3, 3] -= np.einsum('nij,nj->ni', transforms[:, :3, :3], joints)
    skinning = (model['weights'] @ transforms.reshape(55, 16)).reshape(-1, 4, 4)
    vertices = np.einsum('vij,vj->vi', skinning[:, :3, :3], posed) + skinning[:, :3, 3]
    return vertices, output_joints


def regenerate_bodies(payload, model_dir):
    """Regenerate using pinned numeric models, without Torch or submitted code."""
    validate_artifact(payload)
    models = {}
    result = []
    for record in payload['bodies']:
        gender = record['model_id']
        if gender not in models:
            path = Path(model_dir) / ('SMPLX_' + gender.upper() + '.npz')
            models[gender] = _load_model(path, gender)
        vertices, joints = _forward_numpy(record, models[gender])
        row = {'person_id': record['person_id']}
        for key, values in [('vertices', vertices), ('joints', joints)]:
            values = float(record['scene_scale']) * values + np.asarray(record['translation'], dtype=np.float64)
            if not np.isfinite(values).all():
                raise ValueError('Nonfinite generated body')
            row[key] = values
        result.append(row)
    return result

