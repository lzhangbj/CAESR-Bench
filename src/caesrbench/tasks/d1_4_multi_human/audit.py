"""Private reference diagnostics; measurements never grant scientific admission.

Run with a prepared case root. The report contains private camera/person metadata
and must stay outside the public evidence package.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from .data import numeric_npz, _sha
from caesrbench.domains.human_schema import COMMON_JOINTS, MODEL_HASHES


def forward_original_smpl(model, betas, global_orient, body_pose, translation):
    """Trusted original SMPL numeric-model reference regeneration, in metres."""
    from scipy.spatial.transform import Rotation
    shaped = model['v_template'] + np.einsum('vck,k->vc', model['shapedirs'][:, :, :len(betas)], betas)
    joints = model['J_regressor'] @ shaped
    pose = np.concatenate([np.asarray(global_orient).reshape(1, 3), np.asarray(body_pose).reshape(23, 3)])
    rotations = Rotation.from_rotvec(pose).as_matrix()
    directions = model['posedirs']
    if directions.shape == (6890, 3, 207):
        directions = directions.reshape(-1, 207).T
    if directions.shape != (207, 20670):
        raise ValueError('Unsupported original SMPL pose basis')
    posed = shaped + ((rotations[1:] - np.eye(3)).ravel() @ directions).reshape(6890, 3)
    transforms = np.zeros((24, 4, 4))
    for index in range(24):
        parent = int(model['kintree_table'][0, index])
        if index and not 0 <= parent < index:
            raise ValueError('Invalid original SMPL joint tree')
        local = np.eye(4); local[:3, :3] = rotations[index]
        local[:3, 3] = joints[index] if index == 0 else joints[index]-joints[parent]
        transforms[index] = local if index == 0 else transforms[parent] @ local
    output_joints = transforms[:, :3, 3].copy() + translation
    transforms[:, :3, 3] -= np.einsum('nij,nj->ni', transforms[:, :3, :3], joints)
    skinning = (model['weights'] @ transforms.reshape(24, 16)).reshape(-1, 4, 4)
    vertices = np.einsum('vij,vj->vi', skinning[:, :3, :3], posed) + skinning[:, :3, 3] + translation
    if not np.isfinite(vertices).all() or not np.isfinite(output_joints).all():
        raise ValueError('Nonfinite original SMPL regeneration')
    return vertices, output_joints


def canonical_smpl_height(model_path, betas, *, expected_sha256):
    """Original SMPL standing T-pose height, never SMPL-X coefficient transfer.

    Accept only a pinned, privately provisioned numeric original-SMPL NPZ. At
    zero root/body axis angles, pose blend shapes vanish and skinning is the
    identity, so the shaped template is exactly the canonical posed surface.
    Source model units must be metres, with Y vertical, as recorded by its
    trusted provisioning manifest. This function does not unpickle model files.
    """
    path = Path(model_path)
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64 or _sha(path) != expected_sha256:
        raise ValueError('Original SMPL model hash mismatch')
    model = numeric_npz(path)
    template, basis, coefficients = (np.asarray(x, float) for x in
        (model['v_template'], model['shapedirs'], betas))
    if (template.shape != (6890, 3) or basis.ndim != 3 or basis.shape[:2] != (6890, 3)
            or coefficients.ndim != 2 or not len(coefficients) or not 1 <= coefficients.shape[1] <= basis.shape[2]
            or not np.isfinite(coefficients).all()):
        raise ValueError('Invalid original SMPL shape arrays')
    vertices = template[None] + np.einsum('vck,pk->pvc', basis[:, :, :coefficients.shape[1]], coefficients)
    heights = np.ptp(vertices[:, :, 1], axis=1)
    if not np.isfinite(heights).all() or np.any(heights <= 0):
        raise ValueError('Invalid canonical SMPL height')
    return dict(heights_m=heights.tolist(), mean_height_m=float(heights.mean()),
                canonical_pose='original_SMPL_zero_axis_angles_standing_T_pose',
                model_sha256=expected_sha256, vertical_axis='Y', units='meters',
                qualification='requires_model_family_units_and_source_shape_convention_validation')


def qualify_canonical_scale(case_root, model_path, *, expected_sha256, model_gender):
    """Verify the original model against every posed vertex before using height.

    This qualifies only the shape/units convention and canonical scale. It does
    not admit the scene, visibility labels or SMPL-X mapping. Mixed-gender cases
    require separate per-person provisioned models and are rejected here.
    """
    private = Path(case_root)/'private'
    reference_path = private/'reference.json'
    reference = json.loads(reference_path.read_text())
    metadata = numeric_npz(private/'source/meta.npz')
    if set(metadata['genders'].tolist()) != {model_gender}:
        raise ValueError('Original SMPL model gender does not match every source person')
    frames = {c['source_frame'] for rows in reference['cameras'].values() for c in rows}
    if len(frames) != 1:
        raise ValueError('Source cameras span multiple timestamps')
    source_path = private/f'source/smpl/{next(iter(frames)):06d}.npz'
    fitted = numeric_npz(source_path)
    report = canonical_smpl_height(model_path, fitted['betas'], expected_sha256=expected_sha256)
    model = numeric_npz(model_path)
    errors = []
    for person in range(len(fitted['betas'])):
        vertices, joints = forward_original_smpl(model, fitted['betas'][person],
            fitted['global_orient'][person], fitted['body_pose'][person], fitted['transl'][person])
        dv = np.linalg.norm(vertices-fitted['verts'][person], axis=1)
        dj = np.linalg.norm(joints-fitted['joints_3d'][person], axis=1)
        if max(dv.max(), dj.max()) > 1e-5:
            raise ValueError('Original SMPL model does not reproduce source fits within 0.01 mm')
        errors.append(dict(person=person, vertex_mean_error_mm=float(dv.mean()*1000),
                           vertex_max_error_mm=float(dv.max()*1000),
                           joint_mean_error_mm=float(dj.mean()*1000), joint_max_error_mm=float(dj.max()*1000)))
    report.update(qualification='original_model_source_fit_parity_validated', source_regeneration=errors,
                  source_fit_sha256=_sha(source_path), model_gender=model_gender,
                  validation_tolerance_mm=.01, scientific_admission=False)
    reference.update(normalization_scale=report['mean_height_m'],
        distance_bands=[report['mean_height_m']*x for x in (.0025, .005, .01)],
        normalization_policy='Mean original SMPL standing T-pose height; source pose regeneration validated',
        canonical_scale=report)
    reference['blockers'] = [b for b in reference['blockers'] if b != 'canonical_body_height_not_available']
    (private/'canonical_smpl_audit.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    reference_path.write_text(json.dumps(reference, indent=2, allow_nan=False)+'\n')
    return report


def controlled_surface_mapping_audit(smpl_model, smplx_model, source_betas, *, iterations=20):
    """Fit canonical BODY SURFACES, then inspect unused joint locations.

    No source joint or SMPL-X target joint enters the objective. This measures a
    controlled model discrepancy, not anatomical accuracy or posed-scene bias.
    Correspondences are nearest vertices, so tessellation contributes residual.
    A small fixed shape prior and bounded coefficients avoid unbounded fits.
    """
    from scipy.optimize import lsq_linear
    if type(iterations) is not int or not 1 <= iterations <= 100:
        raise ValueError('Invalid controlled-fit iteration count')
    common = [index for index, _ in COMMON_JOINTS]
    source_ids = np.flatnonzero(np.isin(smpl_model['weights'].argmax(axis=1), common))
    target_ids = np.flatnonzero(np.isin(smplx_model['weights'].argmax(axis=1), common))
    if len(source_ids) < 10 or len(target_ids) < 10:
        raise ValueError('Insufficient anatomical body surface support')
    template = smplx_model['v_template'][target_ids]
    basis = smplx_model['shapedirs'][target_ids, :, :10]
    design = np.concatenate([basis, np.broadcast_to(np.eye(3), (len(target_ids),3,3))], axis=2)
    results = []
    for betas in np.asarray(source_betas):
        original = smpl_model['v_template'] + np.einsum('vck,k->vc', smpl_model['shapedirs'][:, :, :len(betas)], betas)
        original_joints = smpl_model['J_regressor'] @ original
        source = original[source_ids]; tree = cKDTree(source)
        coefficients = np.zeros(13)
        history = []
        for _ in range(iterations):
            generated = template + np.einsum('vck,k->vc', design, coefficients)
            forward_indices = tree.query(generated, workers=1)[1]
            backward_indices = cKDTree(generated).query(source, workers=1)[1]
            matrix = np.concatenate([design.reshape(-1,13), design[backward_indices].reshape(-1,13),
                                     np.column_stack([np.eye(10)*.01,np.zeros((10,3))])])
            objective = np.concatenate([(source[forward_indices]-template).ravel(),
                                        (source-template[backward_indices]).ravel(), np.zeros(10)])
            solved = lsq_linear(matrix, objective, bounds=(np.r_[np.full(10,-5.),[-np.inf]*3],
                                                          np.r_[np.full(10,5.),[np.inf]*3]), tol=1e-9)
            if not solved.success:
                raise ValueError('Controlled surface fit did not converge')
            coefficients = solved.x
            history.append(float(np.linalg.norm((matrix@coefficients-objective)[:-10].reshape(-1,3),axis=1).mean()*1000))
        generated_all = smplx_model['v_template'] + np.einsum('vck,k->vc', smplx_model['shapedirs'][:, :, :10], coefficients[:10])
        generated_joints = smplx_model['J_regressor'] @ generated_all + coefficients[10:]
        errors = np.linalg.norm(generated_joints[common]-original_joints[common],axis=1)*1000
        results.append(dict(surface_fit_mean_vertex_distance_mm=history[-1], surface_objective_history_mm=history,
            common_joint_mean_discrepancy_mm=float(errors.mean()), common_joint_max_discrepancy_mm=float(errors.max()),
            per_joint=[dict(name=name, discrepancy_mm=float(e)) for (_,name),e in zip(COMMON_JOINTS,errors)],
            fitted_smplx_betas=coefficients[:10].tolist(), fitted_translation_m=coefficients[10:].tolist()))
    return dict(status='controlled_canonical_surface_fit_diagnostic', mapping_qualified=False,
        objective='bidirectional_nearest_body_vertex_least_squares; shape_prior0.01; betas_bound5',
        evaluation_joints_used_in_fit=False, pose='standing_zero_axis_angles', iterations=iterations,
        limitations=['small_shape_set', 'nearest_vertex_discretization', 'canonical_pose_only',
                     'fitted_model_joint_discrepancy_not_independent_anatomical_truth'], people=results)


def contact_seam_audit(vertices, triangles, labels, *, radii=(.005, .01, .02)):
    """Area near cross-label vertices; neither contact truth nor visibility.

    A triangle is flagged when ANY corner is within the specified distance of a
    shared label-boundary vertex. Disconnected/interpenetrating contact is not
    detected by this topology diagnostic and must be independently inspected.
    """
    v, f, ids = np.asarray(vertices, float), np.asarray(triangles), np.asarray(labels)
    if (v.ndim != 2 or v.shape[1:] != (3,) or not np.isfinite(v).all()
            or f.ndim != 2 or f.shape[1:] != (3,) or f.dtype.kind not in 'iu'
            or not len(f) or f.min() < 0 or f.max() >= len(v)
            or ids.shape != (len(f),) or set(np.unique(ids)) != {0, 1}
            or any(not np.isfinite(r) or r <= 0 for r in radii)):
        raise ValueError('Invalid labeled surface or seam radii')
    area = np.linalg.norm(np.cross(v[f[:, 1]]-v[f[:, 0]], v[f[:, 2]]-v[f[:, 0]]), axis=1)/2
    if any(area[ids == i].sum() <= 0 for i in (0, 1)):
        raise ValueError('Each person requires positive surface area')
    shared = np.intersect1d(np.unique(f[ids == 0]), np.unique(f[ids == 1]))
    distance = cKDTree(v[shared]).query(v, workers=1)[0] if len(shared) else np.full(len(v), np.inf)
    nearest = distance[f].min(axis=1)
    people = []
    for person in (0, 1):
        own = ids == person
        total = float(area[own].sum())
        people.append(dict(reference_person=person, surface_area_m2=total,
            boundary_incident_area_fraction=float(area[own & (nearest == 0)].sum()/total),
            sensitivity=[dict(radius_m=float(r), excluded_area_fraction=float(area[own & (nearest <= r)].sum()/total),
                             retained_area_m2=float(area[own & (nearest > r)].sum())) for r in radii]))
    return dict(status='diagnostic_not_a_reliable_contact_mask', shared_boundary_vertices=len(shared),
                method='triangle_any_corner_distance_to_cross_label_vertex', people=people,
                qualification=False, limitations=['disconnected_contact_not_detected',
                    'source_instance_labels_are_algorithmic', 'surface_visibility_not_inferred'])


def mask_consistency(first, second, union):
    masks = [np.asarray(x) > 0 for x in (first, second, union)]
    if any(m.ndim != 2 or m.shape != masks[0].shape for m in masks):
        raise ValueError('Inconsistent mask dimensions')
    a, b, u = masks
    denominator = max(1, int(u.sum()))
    return dict(union_pixels=int(u.sum()), person_pixels=[int(a.sum()), int(b.sum())],
                overlap_pixels=int((a & b).sum()),
                overlap_per_union=float((a & b).sum()/denominator),
                union_disagreement_pixels=int(((a | b) ^ u).sum()),
                union_disagreement_per_union=float(((a | b) ^ u).sum()/denominator))


def audit_case(case_root):
    root = Path(case_root)
    private = root/'private'
    metadata = json.loads((private/'reference.json').read_text())
    arrays = numeric_npz(private/'reference.npz')
    cameras = metadata['cameras']['inputs'] + metadata['cameras']['hidden']
    frames = {c['source_frame'] for c in cameras}
    if len(frames) != 1:
        raise ValueError('Source cameras span multiple timestamps')
    source_fit = private/f'source/smpl/{next(iter(frames)):06d}.npz'
    fitted = numeric_npz(source_fit)
    masks = []
    for camera in cameras:
        images = []
        for person in ('0', '1', 'all'):
            with Image.open(private/f"masks/{camera['id']}_{person}.png") as im:
                images.append(np.asarray(im).copy())
        masks.append(dict(id=camera['id'], **mask_consistency(*images)))
    contact = fitted.get('contact')
    contact_report = dict(available=contact is not None, status='source_smpl_contact_correspondences_not_scan_contact_truth',
                          documentation='https://github.com/yifeiyin04/Hi4D/blob/main/dataset.md',
                          sentinel_semantics_verified=False)
    if contact is not None:
        if contact.shape != (2, 6890) or not np.isfinite(contact).all():
            raise ValueError('Invalid fitted SMPL contact labels')
        contact_report.update(value_range=[float(contact.min()), float(contact.max())],
                              nonzero_entries_per_person=np.count_nonzero(contact, axis=1).tolist(),
                              directly_transferable_to_scan=False)
    result = dict(schema_version='d1.4-reference-audit-v1', task_id='D1.4', scientific_admission=False,
        source_hashes={str(p.relative_to(private)): _sha(p) for p in
                       (private/'reference.json', private/'reference.npz', source_fit)},
        same_timestamp=True, cameras=len(cameras), source_instance_method=metadata['instance_source'],
        contact_seams=contact_seam_audit(arrays['vertices'], arrays['triangles'], arrays['face_person_ids']),
        source_contact=contact_report, mask_consistency=masks,
        mask_policy='Internal label consistency only; overlapping or incomplete masks are not visibility qualification',
        canonical_scale=dict(status='blocked', posed_extent_m=np.ptp(arrays['smpl_vertices'], axis=1)[:, 1].tolist(),
            engineering_scale_m=metadata['normalization_scale'], canonical_height_m=None,
            required_dependency='Licensed matching generic SMPL model and shape/pose convention; regenerate source betas in pinned standing pose',
            reason='Posed vertices and fitted joints do not supply canonical surface height; SMPL betas cannot be copied into SMPL-X'),
        body_mapping=dict(status='blocked_independent_correspondence_validation', bias_mm=None,
            mapping=[dict(name=n, smpl=i, smplx=i) for i, n in COMMON_JOINTS], smplx_model_sha256=MODEL_HASHES,
            native_smplx_ground_truth=False,
            required_evidence='Controlled cross-model surface fits with independent held-out anatomical landmarks and bias tolerance',
            reason='Fitting SMPL-X to the same joints used for evaluation is circular and does not measure mapping bias'),
        diagnostic_limitations=['independent_cross_model_bias'],
        remaining_qualification=['canonical_smpl_model_and_pose',
            'contact_and_visibility_manual_reference_review', 'registration_robustness', 'photo_render_baseline'])
    if 'canonical_scale' in metadata:
        result['canonical_scale'] = metadata['canonical_scale']
        result['remaining_qualification'].remove('canonical_smpl_model_and_pose')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case_root')
    parser.add_argument('--smpl-model')
    parser.add_argument('--smpl-sha256')
    parser.add_argument('--smpl-gender', choices=('male','female','neutral'))
    args = parser.parse_args()
    supplied = [args.smpl_model, args.smpl_sha256, args.smpl_gender]
    if any(supplied) and not all(supplied):
        parser.error('Canonical qualification requires --smpl-model, --smpl-sha256 and --smpl-gender')
    if all(supplied):
        qualify_canonical_scale(args.case_root, args.smpl_model,
                                expected_sha256=args.smpl_sha256, model_gender=args.smpl_gender)
    report = audit_case(args.case_root)
    # Fixed private destination prevents accidental publication alongside inputs.
    path = Path(args.case_root)/'private/reference_audit.json'
    path.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    print(json.dumps(dict(report=str(path), scientific_admission=False)))


if __name__ == '__main__':
    main()
