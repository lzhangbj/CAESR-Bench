"""D2.4 optional-template policy and representation-independent wrist bindings."""
from .animation_capture import number

VERSION = 'd2-reconstruction-v2'
MODE = 'free_human'
LANDMARKS = {'left_wrist', 'right_wrist'}
REFERENCE_NAMES = {'joint_020': 'left_wrist', 'joint_021': 'right_wrist'}


def enabled(contract):
    return contract.get('reconstruction', {}).get('submission_version') == VERSION


def validate_landmarks(bindings, contract, assets):
    targets = {t['target_id']: t['asset_id'] for t in contract['targets']}
    if type(bindings) is not dict or set(bindings) != set(targets):
        raise ValueError('Every person requires anatomical landmark bindings')
    for tid, aid in targets.items():
        points = bindings[tid]
        if type(points) is not dict or set(points) != LANDMARKS:
            raise ValueError('Bind left_wrist and right_wrist for each person')
        asset = assets[aid]
        policy = contract['reconstruction'].get('landmark_policy')
        if policy is not None:
            from .reconstruction_surface_anchors import validate_anchor
            for anchor in points.values():
                validate_anchor(anchor, asset, policy)
            continue
        for anchor in points.values():
            if type(anchor) is not dict:
                raise ValueError('Invalid anatomical anchor')
            if set(anchor) == {'joint'}:
                names = {j['name'] for j in (asset.get('rig') or {}).get('joints', [])}
                if type(anchor['joint']) is not str or anchor['joint'] not in names:
                    raise ValueError('Anatomical anchor requires an existing rig joint')
            elif set(anchor) == {'mesh', 'triangle', 'barycentric'}:
                meshes = asset['scene']['meshes']
                m, t = anchor['mesh'], anchor['triangle']
                if type(m) is not int or not 0 <= m < len(meshes):
                    raise ValueError('Anatomical anchor mesh index')
                if type(t) is not int or not 0 <= t < len(meshes[m]['triangles']):
                    raise ValueError('Anatomical anchor triangle index')
                w = anchor['barycentric']
                if type(w) is not list or len(w) != 3 or any(not 0 <= number(x) <= 1 for x in w) or abs(sum(w)-1) > 1e-6:
                    raise ValueError('Anatomical anchor barycentric weights')
            else:
                raise ValueError('Anatomical anchors require a joint or a surface triangle')


def anchor_point(anchor, binding, asset, time):
    """Evaluate the submitted anatomical point using the rendered mesh's animation."""
    import numpy as np
    from .animated_scene import interpolate, _deform, rotation
    p, q, channels = interpolate(binding, time)
    vertices, joints = _deform(asset, channels)
    if 'joint' in anchor:
        local = joints[anchor['joint']]
    elif 'vertices' in anchor:
        meshes = asset['scene']['meshes']
        offset = sum(len(m['vertices']) for m in meshes[:anchor['mesh']])
        points = vertices[np.asarray(anchor['vertices']) + offset]
        if np.linalg.matrix_rank(points-points[0], tol=1e-10) < 2:
            raise ValueError('Animation produces degenerate wrist surface support')
        local = np.asarray(anchor['weights']) @ points
    else:
        meshes = asset['scene']['meshes']
        offset = sum(len(m['vertices']) for m in meshes[:anchor['mesh']])
        tri = meshes[anchor['mesh']]['triangles'][anchor['triangle']]
        local = np.asarray(anchor['barycentric']) @ vertices[[offset+i for i in tri]]
    result = local @ rotation(q).T + np.asarray(p)
    if not np.isfinite(result).all():
        raise ValueError('Nonfinite anatomical landmark')
    return result


def revise_contract(contract):
    """Create a successor contract; the input and its frozen evidence stay unchanged."""
    from copy import deepcopy
    from .embedded_textures import VERSION as IMAGE_VERSION, MAX_IMAGES, MAX_SIDE, MAX_PIXELS, MAX_BYTES
    if contract['task_id'] != 'D2.4':
        raise ValueError('Expected D2.4')
    result = deepcopy(contract)
    policy = result['reconstruction']
    policy.update(submission_version=VERSION, template_role='optional_reference',
                  material_scene_versions=['mesh-capture-v1-dev', IMAGE_VERSION],
                  max_total_vertices=200000, max_total_triangles=400000,
                  texture_limits=dict(max_images=MAX_IMAGES, max_side=MAX_SIDE,
                                      max_pixels=MAX_PIXELS, max_bytes=MAX_BYTES),
                  landmark_names=sorted(LANDMARKS))
    for rule in policy['assets'].values():
        rule.update(mode=MODE, preserve_topology=False, max_vertex_displacement_m=None,
                    max_joint_displacement_m=None, center_tolerance_m=None,
                    extent_min=[0.01, 0.01, 0.01], extent_max=[4., 4., 4.],
                    max_vertices=100000, max_triangles=200000, max_joints=128,
                    max_materials=1024, max_skin_weights=2000000,
                    max_pose_corrective_values=8000000)
    result['representation_revision'] = 'd24-optional-smpl-image-textures-v1'
    return result
