"""Bounded data-only SMPL-X exports and explicitly gated SMPL joint diagnostics.

The model files are trusted runtime dependencies, never submission paths. The
common anatomical table describes semantics, not validated cross-model accuracy.
"""
from __future__ import annotations


import numpy as np

from caesrbench.domains.human_schema import (
    SCHEMA_VERSION, MODEL_RELEASE, IMPLEMENTATION, MAX_ARTIFACT_BYTES,
    MODEL_HASHES, SHAPES, COMMON_JOINTS, load_artifact, validate_artifact, default_record,
)


from caesrbench.domains.smplx_numpy import regenerate_bodies, NUMPY_EVALUATOR


def evaluate_bodies(predicted, reference_joints, alignment, *, mapping_qualified=False, normalization_scale=None):
    """One frozen scene transform, pelvis assignment, no per-person alignment.

    A frozen reference height enables the versioned engineering body-fit score.
    Scientific mapping qualification remains separate from this arithmetic.
    """
    from scipy.optimize import linear_sum_assignment
    reference = np.asarray(reference_joints, dtype=float)
    if reference.ndim != 3 or reference.shape[1:] != (24, 3) or not len(reference) or not np.isfinite(reference).all():
        raise ValueError('Invalid private SMPL joints')
    rotation = np.asarray(alignment['rotation'], dtype=float)
    translation = np.asarray(alignment['translation'], dtype=float)
    scale = float(alignment['scale'])
    if rotation.shape != (3, 3) or translation.shape != (3,) or not np.isfinite(rotation).all() or not np.isfinite(translation).all() or not np.isfinite(scale) or scale <= 0 or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6) or not np.isclose(np.linalg.det(rotation), 1, atol=1e-6):
        raise ValueError('Invalid frozen scene similarity')
    rows = sorted(predicted, key=lambda row: row['person_id'])
    if len({r['person_id'] for r in rows}) != len(rows):
        raise ValueError('Invalid predicted people')
    transformed = []
    for row in rows:
        joints = np.asarray(row['joints'], dtype=float)
        if joints.ndim != 2 or joints.shape[1] != 3 or len(joints) < 22 or not np.isfinite(joints).all():
            raise ValueError('Invalid regenerated joints')
        transformed.append(scale * (joints @ rotation.T) + translation)
    costs = np.asarray([[np.linalg.norm(j[0] - r[0]) for r in reference] for j in transformed]).reshape(len(rows), len(reference))
    pids, rids = linear_sum_assignment(costs)
    indices = [index for index, _ in COMMON_JOINTS]
    matched = []
    for p, r in zip(pids, rids):
        error = float(np.linalg.norm(transformed[p][indices] - reference[r, indices], axis=1).mean() * 1000)
        matched.append(dict(person_id=rows[p]['person_id'], reference_index=int(r), common_joint_error_mm=error))
    pair_errors = []
    for a in range(len(pids)):
        for b in range(a):
            predicted_delta = transformed[pids[a]][0] - transformed[pids[b]][0]
            reference_delta = reference[rids[a], 0] - reference[rids[b], 0]
            pair_errors.append(float(np.linalg.norm(predicted_delta - reference_delta) * 1000))
    body_score = None
    band = None
    if normalization_scale is not None:
        if not np.isfinite(normalization_scale) or normalization_scale <= 0:
            raise ValueError('Invalid frozen canonical standing height')
        band = .05 * normalization_scale * 1000
        body_score = float(2 * sum(np.exp(-m['common_joint_error_mm']/band) for m in matched) / (len(rows)+len(reference)))
    return dict(body_score_version='d1.4-common-joints-v1', body_error_band_mm=band,
                body_score_interpretation='engineering cross-model reference-fit agreement; no bias subtraction',
                mapping_qualified=bool(mapping_qualified), status='qualified_reference_fit_agreement' if mapping_qualified else 'diagnostic_unqualified_mapping',
                common_joint_mapping=[dict(name=name, smpl=index, smplx=index) for index, name in COMMON_JOINTS],
                matches=matched, matched_reference_coverage=len(matched)/len(reference),
                person_count_precision=len(matched)/len(rows) if rows else 0.0,
                person_count_recall=len(matched)/len(reference), missing_people=len(reference)-len(matched),
                extra_people=len(rows)-len(matched),
                mean_common_joint_error_mm=float(np.mean([m['common_joint_error_mm'] for m in matched])) if matched and mapping_qualified else None,
                diagnostic_mean_common_joint_error_mm=float(np.mean([m['common_joint_error_mm'] for m in matched])) if matched else None,
                pairwise_pelvis_displacement_error_mm=float(np.mean(pair_errors)) if pair_errors else None,
                body_surface_error=None, hand_face_error=None, aggregate_body_score=body_score)


def scene_body_consistency(predicted, capture, mesh_person_ids, *, alignment_scale=1.0, sample_count=2000):
    """Diagnostic clothing/body separation in the fixed scene frame.

    Sampled mesh-to-body vertex distances are not naked-body truth or a penalty:
    loose clothing has legitimate offsets. No skin/contact labels are inferred.
    """
    from scipy.spatial import cKDTree
    from caesrbench.tasks.d1_common.geometry import arrays, sample
    if len(mesh_person_ids) != len(capture['meshes']):
        raise ValueError('Mesh person list length mismatch')
    if not isinstance(sample_count, int) or not 1 <= sample_count <= 200000:
        raise ValueError('Invalid consistency sample count')
    if not np.isfinite(alignment_scale) or alignment_scale <= 0:
        raise ValueError('Invalid consistency scale')
    diagnostics = []
    for body in sorted(predicted, key=lambda row: row['person_id']):
        meshes = [mesh for mesh, person in zip(capture['meshes'], mesh_person_ids) if person == body['person_id']]
        if not meshes:
            raise ValueError('Body has no person geometry')
        vertices, triangles = arrays({'meshes': meshes})
        points = sample(vertices, triangles, count=sample_count, seed=419)
        generated = np.asarray(body['vertices'], dtype=float)
        if generated.ndim != 2 or generated.shape[1] != 3 or not len(generated) or not np.isfinite(generated).all():
            raise ValueError('Invalid generated body vertices')
        distances = cKDTree(generated).query(points, workers=1)[0] * alignment_scale * 1000
        diagnostics.append(dict(person_id=body['person_id'], mesh_to_body_vertex_mean_mm=float(distances.mean()),
                                mesh_to_body_vertex_p95_mm=float(np.percentile(distances, 95))))
    return dict(status='diagnostic_clothing_offsets_not_penalized', distance_method='sampled_person_mesh_to_generated_body_vertices',
                samples_per_person=sample_count, people=diagnostics, exposed_skin_agreement=None)
