"""Export public own-robot kinematics and camera calibration from the effective MuJoCo model.

Only the named bodies (the agent's own machine and fixed public fixtures) are exported:
body tree, joints (type, axis, range), geoms (type, size, local pose, colour) and
cameras (mount body, local pose, intrinsics). Movable external objects are never
included; their poses are private current state (C3 Section 3.2).
"""
import math

import numpy as np

_GEOM_TYPES = {0: 'plane', 1: 'hfield', 2: 'sphere', 3: 'capsule', 4: 'ellipsoid', 5: 'cylinder', 6: 'box', 7: 'mesh', 8: 'sdf'}
_JOINT_TYPES = {0: 'free', 1: 'ball', 2: 'slide', 3: 'hinge'}


def _name(mj, model, kind, i):
    return mj.mj_id2name(model, kind, i) or f'{kind}_{i}'


def export_model(model, public_bodies, public_world_geoms=()):
    import mujoco as mj
    names = {b: mj.mj_name2id(model, mj.mjtObj.mjOBJ_BODY, b) for b in public_bodies}
    missing = [b for b, i in names.items() if i < 0]
    if missing:
        raise KeyError('public bodies not in model: %s' % missing)
    ids = set(names.values())
    bodies = {}
    for b, bid in names.items():
        parent = model.body_parentid[bid]
        entry = {'parent': _name(mj, model, mj.mjtObj.mjOBJ_BODY, parent) if parent != 0 else 'world',
                 'pos_in_parent_m': [float(v) for v in model.body_pos[bid]],
                 'quat_in_parent_wxyz': [float(v) for v in model.body_quat[bid]],
                 'mass_kg': float(model.body_mass[bid]),
                 'inertia_com_m': [float(v) for v in model.body_ipos[bid]],
                 'joints': [], 'geoms': []}
        for j in range(model.body_jntadr[bid], model.body_jntadr[bid] + model.body_jntnum[bid]):
            jt = _JOINT_TYPES[int(model.jnt_type[j])]
            joint = {'name': _name(mj, model, mj.mjtObj.mjOBJ_JOINT, j), 'type': jt,
                     'pos_in_body_m': [float(v) for v in model.jnt_pos[j]]}
            if jt in ('hinge', 'slide'):
                joint['axis'] = [float(v) for v in model.jnt_axis[j]]
                if model.jnt_limited[j]:
                    joint['range'] = [float(v) for v in model.jnt_range[j]]
            bodies[b] = entry
            entry['joints'].append(joint)
        for g in range(model.body_geomadr[bid], model.body_geomadr[bid] + model.body_geomnum[bid]):
            entry['geoms'].append(_geom(mj, model, g))
        bodies[b] = entry
    world_geoms = []
    for gname in public_world_geoms:
        g = mj.mj_name2id(model, mj.mjtObj.mjOBJ_GEOM, gname)
        if g >= 0:
            world_geoms.append(_geom(mj, model, g))
    return {'schema_version': 'c3-public-model-v1', 'units': 'SI, metres, radians, quaternions wxyz',
            'bodies': bodies, 'world_geoms': world_geoms,
            'note': 'own-robot and fixed-fixture geometry only; external movable objects are sensed, not listed'}


def _geom(mj, model, g):
    t = _GEOM_TYPES[int(model.geom_type[g])]
    out = {'name': _name(mj, model, mj.mjtObj.mjOBJ_GEOM, g), 'type': t,
           'size': [float(v) for v in model.geom_size[g]],
           'pos_in_body_m': [float(v) for v in model.geom_pos[g]],
           'quat_in_body_wxyz': [float(v) for v in model.geom_quat[g]],
           'rgba': [float(v) for v in model.geom_rgba[g]],
           'collides': bool(model.geom_contype[g] or model.geom_conaffinity[g])}
    if t == 'hfield':
        h = int(model.geom_dataid[g])
        out['hfield'] = {'nrow': int(model.hfield_nrow[h]), 'ncol': int(model.hfield_ncol[h]),
                         'size': [float(v) for v in model.hfield_size[h]],
                         'note': 'height field describing the published recess shape; elevation data is derivable from the public CAD constants'}
    return out


def export_cameras(model, data, spec, *, include_world_pose=True):
    """Calibration per declared camera: intrinsics from fovy, extrinsics in the mount body frame and, at reset, in the world."""
    import mujoco as mj
    out = {'schema_version': 'c3-camera-calibration-v2', 'convention': 'MuJoCo camera frame: x right, y up, looking along -z; '
           'pixel (u,v) origin top-left, v grows downward' + ('; depth_m is positive camera-axis distance for cameras declaring depth' if any(c.depth for c in spec.cameras) else '; RGB only, no depth channel'),
           'cameras': {}}
    for cam in spec.cameras:
        cid = mj.mj_name2id(model, mj.mjtObj.mjOBJ_CAMERA, cam.name)
        if cid < 0:
            raise KeyError('camera %s not in model' % cam.name)
        body = model.cam_bodyid[cid]
        mount = mj.mj_id2name(model, mj.mjtObj.mjOBJ_BODY, body) if body != 0 else 'world'
        quat = np.empty(4)
        mj.mju_mat2Quat(quat, data.cam_xmat[cid])
        out['cameras'][cam.name] = {
            'width': cam.width, 'height': cam.height, 'fovy_deg': float(model.cam_fovy[cid]),
            'intrinsics': cam.intrinsics(), 'every_ticks': cam.every_ticks,
            'mount_body': mount, 'declared_mount_body': cam.mount_body,
            'pos_in_mount_m': [float(v) for v in model.cam_pos[cid]],
            'quat_in_mount_wxyz': [float(v) for v in model.cam_quat[cid]],
            'world_pose_at_reset': {'pos_m': [float(v) for v in data.cam_xpos[cid]], 'quat_wxyz': [float(v) for v in quat],
                                    'rotation_rows': [[float(v) for v in row] for row in data.cam_xmat[cid].reshape(3, 3)]},
            'description': cam.description,
        }
        if not include_world_pose:
            out['cameras'][cam.name].pop('world_pose_at_reset')
    return out


def project(point_cam, intrinsics):
    """Pixel of a camera-frame point (MuJoCo camera convention) — helper for the public SDK docs."""
    x, y, z = point_cam
    if z >= 0:
        raise ValueError('point behind the camera')
    d = -z
    return intrinsics['cx'] + intrinsics['fx'] * x / d, intrinsics['cy'] - intrinsics['fy'] * y / d, d
