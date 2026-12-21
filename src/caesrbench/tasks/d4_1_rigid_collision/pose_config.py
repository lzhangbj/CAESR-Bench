"""Build the public rigid-pose metric contract and finite mesh symmetry audit.

A shape name only proposes symmetries; numerical mesh checks decide admission.
No approximate continuous rotational symmetry is inferred from an object's name.
"""
from hashlib import sha256
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from caesrbench.tasks.d1_common.geometry import Surface

METRIC_VERSION = 'temporal_pose_v1'


def _candidates(shape):
    if shape in ('cylinder', 'gear'):
        n = 64 if shape == 'cylinder' else 12
        axial = Rotation.from_rotvec([[0, 0, 2*np.pi*k/n] for k in range(n)])
        matrices = list(axial.as_matrix()) + list((axial * Rotation.from_rotvec([np.pi, 0, 0])).as_matrix())
    elif shape == 'sponge':
        matrices = list(Rotation.create_group('O').as_matrix())
    else:
        matrices = [np.eye(3)]
    # Identity first, then stable canonical quaternion order; deterministic tie break.
    quaternions = []
    for matrix in matrices:
        q = Rotation.from_matrix(matrix).as_quat(canonical=True)
        q[np.abs(q) < 1e-14] = 0
        quaternions.append(q)
    return sorted(quaternions, key=lambda q: (not np.allclose(q, [0,0,0,1], atol=1e-12), tuple(q)))


def audit_symmetries(mesh, shape):
    """Numerically verify finite rotations against the actual exported triangles.

Vertex correspondences must be bijective. Triangles whose mapped connectivity
exists have their distance bounded by the vertex discrepancy. For differing
triangulation, verify all edge midpoints and centroids on both surfaces. This is
an explicit finite numerical audit, not a claim of exact algebraic symmetry.
"""
    vertices, inverse = np.unique(np.asarray(mesh.vertices), axis=0, return_inverse=True)
    faces = inverse[np.asarray(mesh.faces)]
    tree = cKDTree(vertices)
    surface = Surface(vertices, faces)
    triangles = {tuple(t) for t in np.sort(faces, axis=1)}
    tolerance = 5e-6 * float(np.linalg.norm(np.ptp(vertices, axis=0)))
    accepted, audits = [], []
    for q in _candidates(shape):
        matrix = Rotation.from_quat(q).as_matrix()
        maximum = 0.
        valid = True
        for transform in (matrix, matrix.T):
            transformed = vertices @ transform.T
            distances, correspondence = tree.query(transformed)
            maximum = max(maximum, float(distances.max()))
            if maximum > tolerance or len(np.unique(correspondence)) != len(vertices):
                valid = False
                break
            unmatched = np.asarray([i for i, t in enumerate(np.sort(correspondence[faces], axis=1))
                                    if tuple(t) not in triangles], dtype=int)
            if len(unmatched):
                tri = transformed[faces[unmatched]]
                probes = np.concatenate([tri.mean(axis=1), (tri[:,0]+tri[:,1])/2,
                                         (tri[:,1]+tri[:,2])/2, (tri[:,2]+tri[:,0])/2])
                maximum = max(maximum, float(surface.distance(probes).max()))
                if maximum > tolerance:
                    valid = False
                    break
        audits.append(dict(quaternion_xyzw=q.tolist(), accepted=valid, max_error_local_m=maximum))
        if valid:
            accepted.append(q.tolist())
    if not accepted or not np.allclose(accepted[0], [0,0,0,1]):
        raise ValueError('Identity failed mesh symmetry audit')
    return accepted, dict(method='bijective_vertices_and_bidirectional_triangle_edge_midpoint_centroid_audit',
                          tolerance_local_m=tolerance, candidates=audits,
                          interpretation='finite numerical symmetries within exported mesh precision; no continuous symmetries')


def build_pose_config(scene, public_root):
    root = Path(public_root).resolve()
    cache, objects = {}, {}
    for body in scene['bodies']:
        path = (root/body['visual_mesh']).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Mesh outside public root')
        digest = sha256(path.read_bytes()).hexdigest()
        key = (digest, body['shape'])
        if key not in cache:
            mesh = trimesh.load_mesh(path, process=False)
            symmetries, audit = audit_symmetries(mesh, body['shape'])
            cache[key] = (float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))), symmetries, audit)
        diagonal, symmetries, audit = cache[key]
        objects[body['object_id']] = dict(
            center_of_mass_local_m=body['com_local_m'], facing_local=[1.,0.,0.], up_local=[0.,0.,1.],
            bounding_box_diagonal_m=diagonal*body['scale'], visual_mesh_sha256=digest,
            symmetry_quaternions_xyzw=symmetries, symmetry_audit=audit)
    return dict(metric_version=METRIC_VERSION, weights=dict(position=.50, facing=.25, up=.25),
                position_half_credit_fraction=.05, orientation_half_credit_degrees=15.,
                objects=objects, score_range=[0,100], symmetry_selection='maximum_joint_facing_up_score_first_on_tie',
                aggregation='equal_objects_times_cases_fixed_denominator',
                invalid_state='zero_all_components', initial_state_scored=False)
