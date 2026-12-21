"""Representation-invariant frames for rigid reconstruction metrics.

A case declares an anchor time independently of every submission. Geometry is
centred on its area-weighted surface centroid and rotated into world orientation
at that time. Motion uses the world centroid and R(t) R(anchor)^T. These are
invariant to a fixed local-frame reparameterization of an equivalently evaluated
world scene; no reference fitting, ICP, scale adjustment or per-frame alignment
occurs here. Anchor-oriented geometry deliberately includes anchor orientation.

Changing a rotating asset's local origin and compensating translation only at
keyframes does not generally preserve its world scene between those keyframes:
linear root translations are not closed under that transformation. These helpers
measure the actual interpolated scene, rather than declaring such edits equivalent.
"""
from copy import deepcopy
import math

import numpy as np
from scipy.spatial.transform import Rotation

from caesrbench.domains.animated_scene import interpolate, rotation


def _unit_quaternion(quaternion):
    q = np.asarray(quaternion, dtype=float)
    if q.shape != (4,) or not np.isfinite(q).all():
        raise ValueError('Expected finite wxyz quaternion')
    norm = float(np.linalg.norm(q))
    if norm == 0 or abs(norm-1.) > 1e-6:
        raise ValueError('Rigid metric quaternion must have unit norm')
    return q/norm


def _canonical_quaternion(quaternion):
    q = _unit_quaternion(quaternion)
    # Resolve q/-q consistently, including exactly 180-degree rotations.
    for value in q:
        if abs(value) > 1e-15:
            if value < 0:
                q = -q
            break
    return q.tolist()


def quaternion_matrix(quaternion):
    """Return a proper 3x3 rotation for a validated wxyz quaternion."""
    return rotation(_unit_quaternion(quaternion))


def matrix_quaternion(matrix):
    """Convert a proper rotation to canonical wxyz; never fit a nonrotation."""
    matrix = np.asarray(matrix, dtype=float)
    if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
            or not np.allclose(matrix.T@matrix, np.eye(3), atol=1e-8, rtol=0)
            or not math.isclose(float(np.linalg.det(matrix)), 1., abs_tol=1e-8)):
        raise ValueError('Expected a proper orthogonal 3x3 rotation')
    xyzw = Rotation.from_matrix(matrix).as_quat()
    return _canonical_quaternion(xyzw[[3, 0, 1, 2]])


def quaternion_multiply(first, second):
    """Compose R(first) R(second), with wxyz input/output."""
    a, b = _unit_quaternion(first), _unit_quaternion(second)
    scalar = a[0]*b[0]-float(a[1:]@b[1:])
    vector = a[0]*b[1:]+b[0]*a[1:]+np.cross(a[1:], b[1:])
    return _canonical_quaternion(np.r_[scalar, vector])


def quaternion_inverse(quaternion):
    q = _unit_quaternion(quaternion)
    return _canonical_quaternion(np.r_[q[0], -q[1:]])


def surface_centroid(scene):
    """Integrate position over triangle area; vertex density carries no weight.

    This is a surface centroid, not a volume/mass centroid. Coplanar subdivision
    leaves it unchanged. Disconnected surfaces are weighted by actual area.
    """
    surfaces = []
    for mesh in scene['meshes']:
        vertices = np.asarray(mesh['vertices'], dtype=float)
        indices = np.asarray(mesh['triangles'])
        if (vertices.ndim != 2 or vertices.shape[1] != 3
                or not np.isfinite(vertices).all() or indices.ndim != 2
                or indices.shape[1] != 3 or not np.issubdtype(indices.dtype, np.integer)
                or np.any(indices < 0) or np.any(indices >= len(vertices))):
            raise ValueError('Invalid triangle surface')
        surfaces.append(vertices[indices])
    if not surfaces or not any(len(triangles) for triangles in surfaces):
        raise ValueError('Surface centroid requires nonempty triangles')
    triangles = np.concatenate(surfaces)
    # Work relative to one vertex to avoid translation-dependent cancellation.
    origin = triangles[0, 0]
    local = triangles-origin
    with np.errstate(over='raise', invalid='raise'):
        try:
            twice_area = np.linalg.norm(np.cross(local[:, 1]-local[:, 0],
                                                  local[:, 2]-local[:, 0]), axis=1)
            if not np.isfinite(twice_area).all() or np.any(twice_area <= 0):
                raise ValueError('Surface centroid requires nondegenerate triangles')
            total = float(twice_area.sum())
            center = origin+np.sum(local.mean(axis=1)*(twice_area/total)[:, None], axis=0)
        except FloatingPointError as error:
            raise ValueError('Nonrepresentable triangle surface centroid') from error
    if not math.isfinite(total) or total <= 0 or not np.isfinite(center).all():
        raise ValueError('Nonrepresentable triangle surface centroid')
    return center


def _pose_at(binding, time, *, clamp=False):
    if isinstance(time, (bool, np.bool_)) or not isinstance(time, (float, int, np.floating, np.integer)) or not math.isfinite(float(time)):
        raise ValueError('Rigid metric query time must be finite')
    times = binding['times']
    if (len(times) < 2 or not all(math.isfinite(t) for t in times)
            or any(a >= b for a, b in zip(times, times[1:]))):
        raise ValueError('Rigid metric binding requires ordered sample times')
    if binding.get('joints'):
        raise ValueError('Rigid metric frames do not replace articulated rig semantics')
    time = float(time)
    if clamp:
        time = min(float(times[-1]), max(float(times[0]), time))
    elif not times[0] <= time <= times[-1]:
        raise ValueError('Rigid state query lies outside binding sample domain')
    position, quaternion, _ = interpolate(binding, time)
    position = np.asarray(position, dtype=float)
    if position.shape != (3,) or not np.isfinite(position).all():
        raise ValueError('Nonfinite rigid position')
    return position, _unit_quaternion(quaternion)


def anchor_quaternion(binding, anchor_time):
    """Anchor orientation only: clamp to an endpoint if the curve starts later.

    Presence is intentionally not checked or credited. The evaluator separately
    scores presence at supported times; an absent anchor cannot erase geometry.
    """
    _, quaternion = _pose_at(binding, anchor_time, clamp=True)
    return _canonical_quaternion(quaternion)


def anchor_geometry(scene, quaternion):
    """Return centred geometry in anchor world orientation, with rotated normals.

    Mesh topology, materials and unrelated scene metadata are preserved. Input
    dictionaries/arrays are never mutated. No world-space translation is applied.
    """
    center = surface_centroid(scene)
    matrix = quaternion_matrix(quaternion)
    result = deepcopy(scene)
    for mesh in result['meshes']:
        mesh['vertices'] = ((np.asarray(mesh['vertices'], dtype=float)-center)@matrix.T).tolist()
        if 'normals' in mesh:
            normals = np.asarray(mesh['normals'], dtype=float)
            if normals.ndim < 2 or normals.shape[-1] != 3 or not np.isfinite(normals).all():
                raise ValueError('Invalid rigid surface normals')
            mesh['normals'] = (normals@matrix.T).tolist()
    return result


def centroid_position(binding, centroid, time):
    """World surface-centroid position p(t)+R(t)c at an actual curve time."""
    position, quaternion = _pose_at(binding, time)
    centroid = np.asarray(centroid, dtype=float)
    if centroid.shape != (3,) or not np.isfinite(centroid).all():
        raise ValueError('Expected finite local surface centroid')
    return (position+quaternion_matrix(quaternion)@centroid).tolist()


def relative_quaternion(binding, time, anchor_time):
    """World-relative rigid rotation R(t) R(anchor)^T as a wxyz quaternion."""
    _, quaternion = _pose_at(binding, time)
    anchor = anchor_quaternion(binding, anchor_time)
    return quaternion_multiply(quaternion, quaternion_inverse(anchor))


def rigid_frame(asset, binding, anchor_time):
    """Prepare invariant geometry/frame metadata for a rigid reconstructed asset."""
    if asset.get('rig') is not None or binding.get('joints'):
        raise ValueError('Anchor metric frames apply only to rigid assets')
    center = surface_centroid(asset['scene'])
    quaternion = anchor_quaternion(binding, anchor_time)
    return dict(centroid_local=center.tolist(), anchor_quaternion=quaternion,
                anchor_time=float(anchor_time), scene=anchor_geometry(asset['scene'], quaternion))


def rigid_state(binding, centroid, time, anchor_time):
    """Return world-centroid translation and relative world rotation.

    The caller owns presence checks. This function never awards presence credit
    and rejects motion queries outside the actual binding sample domain.
    """
    return dict(translation=centroid_position(binding, centroid, time),
                quaternion=relative_quaternion(binding, time, anchor_time))
