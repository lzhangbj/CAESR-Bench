"""Geometry-defined nominal object fiducials for an explicitly versioned policy.

Calibrate released object marker centers in each part's convex-hull-centroid /
signed-hinge-axis frame. The same frame is evaluated on reconstructed geometry.
This is an explicit nominal frame convention, not proof that reconstructed
surfaces contain physical marker attachments. It couples shape to motion.

No current case opts into this adapter automatically. Hand marker attachments
are outside its scope. Call only on already validated reconstruction assets and
motion bindings; no submitted code is evaluated.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from caesrbench.domains.animated_scene import interpolate
from caesrbench.tasks.d2_common.real_case import rigid
from .rigid_frames import quaternion_matrix

VERSION = 'arctic-object-hull-axis-marker-frame-v1'


def hull_volume_centroid(vertices, triangles):
    """Centroid of the convex hull of *referenced* surface vertices.

    Ignores vertex multiplicity, duplicate/interior faces and unused vertices;
    coplanar triangle subdivision preserves the hull. This is deliberately a
    convex-envelope frame, not an estimate of center of mass or surface area.
    """
    vertices = np.asarray(vertices, dtype=float); triangles = np.asarray(triangles)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all()
            or triangles.ndim != 2 or triangles.shape[1] != 3 or triangles.dtype.kind not in 'iu'
            or not len(triangles) or triangles.min() < 0 or triangles.max() >= len(vertices)):
        raise ValueError('Finite indexed part surface required')
    points = np.unique(vertices[np.unique(triangles)], axis=0)
    if len(points) < 4:
        raise ValueError('Part convex envelope must have nonzero volume')
    # Normalize coordinates for conditioning; qhull cannot choose a randomized
    # perturbation because that would create an invented geometry convention.
    origin = points.mean(axis=0)
    scale = float(np.max(np.ptp(points, axis=0)))
    if not math.isfinite(scale) or scale <= 1e-9:
        raise ValueError('Degenerate part extent')
    local = (points-origin)/scale
    try:
        hull = ConvexHull(local)
    except QhullError as error:
        raise ValueError('Part convex envelope is coplanar or degenerate') from error
    inside = local[hull.vertices].mean(axis=0)
    facets = local[hull.simplices]
    six_volume = np.abs(np.einsum('ij,ij->i', facets[:, 0]-inside,
                        np.cross(facets[:, 1]-inside, facets[:, 2]-inside)))
    total = float(six_volume.sum())
    if total <= 1e-12:
        raise ValueError('Part convex envelope has insufficient volume')
    center = np.sum((facets.sum(axis=1)+inside)/4 * (six_volume/total)[:, None], axis=0)
    return center*scale+origin


def axis_centroid_frame(centroid, pivot, signed_axis, *, min_radial_m=1e-6):
    """Fix axial origin and rotation using a geometry centroid and hinge line."""
    centroid, pivot, signed_axis = [np.asarray(v, dtype=float) for v in (centroid, pivot, signed_axis)]
    if any(v.shape != (3,) or not np.isfinite(v).all() for v in (centroid, pivot, signed_axis)):
        raise ValueError('Finite centroid, pivot and signed axis required')
    length = float(np.linalg.norm(signed_axis))
    if length < 1e-12 or not math.isfinite(min_radial_m) or min_radial_m <= 0:
        raise ValueError('Nonzero signed hinge axis and positive radial threshold required')
    z = signed_axis/length
    origin = pivot+z*float((centroid-pivot)@z)
    radial = centroid-origin; distance = float(np.linalg.norm(radial))
    if distance <= min_radial_m:
        raise ValueError('Part centroid lies too close to the hinge axis to define orientation')
    x = radial/distance; y = np.cross(z, x)
    frame = np.eye(4); frame[:3, :3] = np.column_stack([x, y, z]); frame[:3, 3] = origin
    return frame


def prepare_object_geometry(asset):
    """Extract the fixed base/hinge semantics and part hulls from valid assets."""
    rig = asset.get('rig') or {}
    joints = rig.get('joints', [])
    if (rig.get('backend') != 'linear-blend-skinning-v1' or len(joints) != 2
            or [(j.get('name'), j.get('parent'), j.get('kind')) for j in joints]
            != [('base', -1, 'fixed'), ('hinge', 0, 'revolute')]):
        raise ValueError('Expected declared two-part ARCTIC object skeleton')
    base_rest = rigid(joints[0]['rest']); hinge_rest = rigid(joints[1]['rest'])
    if not np.allclose(base_rest, np.eye(4), atol=1e-12, rtol=0):
        raise ValueError('The declared base rest frame must remain fixed')
    axis = np.asarray(joints[1]['axis'], dtype=float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or abs(np.linalg.norm(axis)-1.) > 1e-9:
        raise ValueError('Unit declared hinge axis required')
    vertices = []; triangles = []; offset = 0
    for mesh in asset['scene']['meshes']:
        vertices.extend(mesh['vertices']); triangles.extend((np.asarray(mesh['triangles'])+offset).tolist())
        offset += len(mesh['vertices'])
    vertices = np.asarray(vertices, dtype=float); triangles = np.asarray(triangles, dtype=int)
    weights = np.asarray(rig['weights'])
    if weights.shape != (len(vertices), 2) or not np.all((weights == 0) | (weights == 1)) or not np.all(weights.sum(axis=1) == 1):
        raise ValueError('Object parts require exact one-hot skin weights')
    labels = weights.argmax(axis=1)
    if np.any(labels[triangles] != labels[triangles[:, :1]]):
        raise ValueError('Part triangle crosses semantic part labels')
    centers = {}
    for part, index in [('base', 0), ('hinge', 1)]:
        centers[part] = hull_volume_centroid(vertices, triangles[labels[triangles[:, 0]] == index])
    return dict(version=VERSION, centroids=centers, hinge_rest=hinge_rest, axis=axis)


def frames_at(geometry, binding, time):
    if geometry.get('version') != VERSION:
        raise ValueError('Unknown object geometry frame version')
    if not binding['times'][0] <= time <= binding['times'][-1]:
        raise ValueError('Marker query outside motion knots')
    if not any(a <= time <= b for a, b in binding.get('active_intervals', [[binding['times'][0], binding['times'][-1]]])):
        return None
    position, quaternion, channels = interpolate(binding, time)
    rotation = quaternion_matrix(quaternion)
    angle = channels.get('hinge')
    if not isinstance(angle, (float, int, np.floating, np.integer)) or not math.isfinite(angle):
        raise ValueError('Finite hinge angle required')
    axis = geometry['axis']; k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    local = np.eye(4); local[:3, :3] = np.eye(3)+math.sin(angle)*k+(1-math.cos(angle))*(k@k)
    rest = geometry['hinge_rest']; deformation = rest@local@np.linalg.inv(rest)
    pivot = rotation@rest[:3, 3]+position
    world_axis = rotation@rest[:3, :3]@axis
    result = {}
    for part, center in geometry['centroids'].items():
        posed_center = center if part == 'base' else deformation[:3, :3]@center+deformation[:3, 3]
        world_center = rotation@posed_center+position
        result[part] = axis_centroid_frame(world_center, pivot, world_axis)
    return result


def calibrate_released_layout(geometry, canonical_markers):
    """Carry exact released neutral marker coordinates into the declared frames."""
    identity = dict(times=[0., 1.], translations=[[0., 0., 0.]]*2,
                    quaternions=[[1., 0., 0., 0.]]*2, joints={'hinge': [0., 0.]})
    frames = frames_at(geometry, identity, 0.)
    result = {}
    for marker, row in canonical_markers.items():
        part = row['part']; point = np.asarray(row['position_m'], dtype=float)
        if part not in frames or point.shape != (3,) or not np.isfinite(point).all():
            raise ValueError('Released marker layout identity or coordinates invalid')
        frame = frames[part]
        result[marker] = dict(part=part, offset_m=(frame[:3, :3].T@(point-frame[:3, 3])).tolist())
    return dict(version=VERSION, coordinate_semantics='released-layout-in-reconstructed-part-convex-envelope-frame',
                physical_surface_attachment_claim=False, markers=result)


def predict_object_marker_centers(geometry, binding, time, calibration):
    if calibration.get('version') != VERSION or calibration.get('physical_surface_attachment_claim') is not False:
        raise ValueError('Expected explicitly nominal geometry-frame calibration')
    frames = frames_at(geometry, binding, time)
    if frames is None:
        return {}
    return {name: (frames[row['part']][:3, :3]@row['offset_m']+frames[row['part']][:3, 3])
            for name, row in calibration['markers'].items()}
