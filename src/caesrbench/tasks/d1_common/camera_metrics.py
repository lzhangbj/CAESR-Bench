"""Private input-camera measurements after the task's single global registration."""
import numpy as np

VERSION = 'd1-geometry-aligned-camera-errors-v1'


def measure_cameras(estimates, references, alignment, normalization_scale, *, default_size=(512, 512)):
    by_id = {c['id']: c for c in estimates}
    reference_ids = {c['id'] for c in references}
    if len(by_id) != len(estimates) or len(reference_ids) != len(references) or set(by_id) != reference_ids:
        raise ValueError('Input camera measurement inventory mismatch')
    if not np.isfinite(normalization_scale) or normalization_scale <= 0:
        raise ValueError('A fixed positive reference normalization scale is required')
    rotation = np.asarray(alignment['rotation'], float)
    translation = np.asarray(alignment['translation'], float)
    scale = float(alignment['scale'])
    if (rotation.shape != (3, 3) or translation.shape != (3,) or
            not np.isfinite(rotation).all() or not np.isfinite(translation).all() or
            not np.isfinite(scale) or scale <= 0 or
            not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6) or
            not np.isclose(np.linalg.det(rotation), 1, atol=1e-6)):
        raise ValueError('Camera measurement requires a proper scene similarity')
    basis = 'input_camera_poses' if alignment.get('uses_estimated_cameras', False) else 'geometry'
    version = 'd1-input-camera-gauge-errors-v1' if basis == 'input_camera_poses' else VERSION
    rows = []
    for reference in references:
        actual = by_id[reference['id']]
        a, b = (np.asarray(c['world_from_camera'], float) for c in (actual, reference))
        relative = rotation @ a[:3, :3] @ b[:3, :3].T
        angle = float(np.degrees(np.arccos(np.clip((np.trace(relative)-1)/2, -1, 1))))
        center = float(np.linalg.norm(scale * (rotation @ a[:3, 3]) + translation - b[:3, 3]))
        width, height = reference.get('width', default_size[0]), reference.get('height', default_size[1])
        if min(width, height) <= 0:
            raise ValueError('Invalid reference image dimensions')
        errors = {key: float(actual[key]-reference[key]) for key in ('fx', 'fy', 'cx', 'cy', 'skew')}
        normalized = {key: errors[key]/(height if key in ('fy', 'cy') else width) for key in errors}
        focal = float(np.mean([abs(errors[k])/reference[k] for k in ('fx', 'fy')]))
        distortion = (np.asarray(actual['distortion'], float)-reference['distortion']).tolist()
        values = [center, angle, focal, *errors.values(), *distortion]
        if not np.isfinite(values).all():
            raise ValueError('Nonfinite input camera measurement')
        rows.append(dict(id=reference['id'], version=version, alignment_basis=basis,
                         independent_of_registration=(basis == 'geometry'), center_error=center,
                         center_error_normalized=center/normalization_scale,
                         rotation_degrees=angle, rotation_error_degrees=angle,
                         focal_relative_error=focal, intrinsics_error=errors,
                         intrinsics_error_normalized=normalized, distortion_error=distortion,
                         normalization_scale=float(normalization_scale)))
    return rows
