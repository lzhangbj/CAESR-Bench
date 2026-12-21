"""Input-camera gauge for D1.5; geometry registration retained for experiments."""
import numpy as np
from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import weighted_similarity

VERSION = 'd1.5-balanced-geometry-sim3-v1'


def align_geometry(source, reference, labels, normalization_scale, *, maximum=4096):
    """One proper Sim(3) fitted to independent input-supported surface samples.

    Reference semantic strata receive equal mass regardless of terrain area.
    No camera, RGB, hidden reference or final score is accepted by this API.
    Native primary geometry uses separately rendered input rays, not these samples.
    """
    from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import fit_geometry
    source = np.asarray(source, float)
    target = np.asarray(reference, float)
    labels = np.asarray(labels)
    if target.ndim != 2 or target.shape[1:] != (3,) or labels.shape != (len(target),):
        raise ValueError('Invalid registration reference inventory')
    if not np.isfinite(target).all() or len(target) < 3:
        raise ValueError('Invalid registration reference geometry')
    if source.ndim != 2 or source.shape[1:] != (3,) or len(source) < 3 or not np.isfinite(source).all():
        raise ValueError('Invalid submission registration geometry')
    groups = np.unique(labels)
    if not len(groups) or len(groups) > maximum // 3:
        raise ValueError('Invalid registration reference strata')
    rng = np.random.default_rng(5320)
    selected, weights = [], []
    for group in groups:
        indices = np.flatnonzero(labels == group)
        chosen = rng.choice(indices, min(len(indices), maximum // len(groups)), replace=False)
        selected.extend(chosen)
        weights.extend([1 / len(groups) / len(chosen)] * len(chosen))
    if len(source) > maximum:
        source = source[np.random.default_rng(5319).choice(len(source), maximum, replace=False)]
    alignment = fit_geometry(source, target[selected], weights, normalization_scale)
    # fit_geometry has primitive-specific defaults; these strata replace them.
    alignment.pop("support_weight", None)
    alignment.pop("object_weight", None)
    alignment.update(method=VERSION, uses_estimated_cameras=False,
                     uses_hidden_images=False, uses_hidden_cameras=False,
                     reference_weighting='equal_input_supported_strata',
                     source_fit_points=len(source), reference_fit_points=len(selected),
                     reference_groups=[int(g) for g in groups],
                     sampling_seeds=dict(source=5319, reference=5320),
                     qualification='engineering_candidate')
    return alignment


def align_input_cameras_least_squares(estimates, references):
    by_id = {camera['id']: camera for camera in estimates}
    if len(by_id) != len(estimates) or set(by_id) != {camera['id'] for camera in references}:
        raise ValueError('Input camera registration inventory mismatch')
    source = np.asarray([by_id[c['id']]['world_from_camera'] for c in references], float)
    target = np.asarray([c['world_from_camera'] for c in references], float)
    if source.shape != target.shape or source.shape[1:] != (4, 4) or not np.isfinite(source).all():
        raise ValueError('Invalid input camera registration poses')
    x, y = source[:, :3, 3], target[:, :3, 3]
    source_extent = float(np.sqrt(np.mean(np.sum((x-x.mean(0))**2, axis=1))))
    target_extent = float(np.sqrt(np.mean(np.sum((y-y.mean(0))**2, axis=1))))
    if min(source_extent, target_extent) <= 1e-10:
        raise ValueError('Coincident input cameras cannot establish reconstruction scale')
    # Orientation anchors resolve planar/collinear center configurations. Each
    # axis is scaled by that rig's extent, so the construction is Sim(3) equivariant.
    source_anchors = [x]
    target_anchors = [y]
    for axis in range(3):
        source_anchors.append(x+source_extent*source[:, :3, axis])
        target_anchors.append(y+target_extent*target[:, :3, axis])
        source_anchors.append(x-source_extent*source[:, :3, axis])
        target_anchors.append(y-target_extent*target[:, :3, axis])
    weights = np.r_[np.full(len(x), .5/len(x)), np.full(6*len(x), .5/(6*len(x)))]
    result = weighted_similarity(np.concatenate(source_anchors), np.concatenate(target_anchors), weights)
    result.update(method='input-camera-gauge-sim3-v1', uses_hidden_images=False,
                  uses_hidden_cameras=False, uses_estimated_cameras=True,
                  camera_count=len(x), qualification='engineering_candidate')
    return result


CAMERA_VERSION = 'd1.5-input-camera-consensus-sim3-v2'


def align_input_cameras(estimates, references):
    """One proper similarity using input IDs only, with camera-level consensus.

    Deterministic triples initialize the fit; residuals combine center error
    normalized by the reference rig extent and orientation chord distance.
    Consensus removes gross cameras from fitting, never from error reporting.
    No geometry, hidden camera, RGB, intrinsic, or downstream score is used.
    """
    from itertools import combinations
    ids = [c['id'] for c in references]
    by_id = {c['id']: c for c in estimates}
    if len(set(ids)) != len(ids) or len(by_id) != len(estimates) or set(ids) != set(by_id):
        raise ValueError('Input camera registration inventory mismatch')
    if len(ids) < 3:
        raise ValueError('Input camera registration requires at least three views')
    estimates = [by_id[key] for key in ids]
    x, y = [np.asarray([c['world_from_camera'] for c in rows], float)
            for rows in (estimates, references)]
    for poses in (x, y):
        if (poses.shape != (len(ids), 4, 4) or not np.isfinite(poses).all()
                or not np.allclose(poses[:, 3], [0, 0, 0, 1], atol=1e-7)
                or not np.allclose(poses[:, :3, :3].transpose(0, 2, 1) @ poses[:, :3, :3], np.eye(3), atol=1e-6)
                or not np.allclose(np.linalg.det(poses[:, :3, :3]), 1, atol=1e-6)):
            raise ValueError('Input camera registration requires proper finite poses')
    extent = float(np.sqrt(np.mean(np.sum((y[:, :3, 3]-y[:, :3, 3].mean(0))**2, axis=1))))
    if extent <= 1e-10:
        raise ValueError('Coincident reference cameras cannot establish scale')

    def residuals(transform):
        rotation = np.asarray(transform['rotation'])
        centers = transform['scale']*(x[:, :3, 3] @ rotation.T)+transform['translation']
        center = np.linalg.norm(centers-y[:, :3, 3], axis=1)/extent
        orientation = np.linalg.norm(rotation @ x[:, :3, :3]-y[:, :3, :3], axis=(1, 2))/np.sqrt(6)
        return np.sqrt(.5*center**2+.5*orientation**2)

    def fit(indices):
        return align_input_cameras_least_squares([estimates[i] for i in indices], [references[i] for i in indices])

    n = len(ids)
    if n <= 16:
        triples = list(combinations(range(n), 3))
    else:
        rng = np.random.default_rng(5317)
        triples = sorted({tuple(sorted(rng.choice(n, 3, replace=False))) for _ in range(560)})
    best, objective, attempted = None, float('inf'), 0
    count = max(3, int(np.ceil(.75*n)))
    for indices in [tuple(range(n)), *triples]:
        try:
            candidate = fit(indices)
        except ValueError:
            continue
        errors = residuals(candidate)
        loss = float(np.mean(np.sort(errors**2)[:count]))
        attempted += 1
        if loss < objective:
            best, objective = candidate, loss
    if best is None:
        raise ValueError('Coincident input cameras cannot establish reconstruction scale')
    previous = None
    for _ in range(8):
        errors = residuals(best)
        median = float(np.median(errors))
        mad = float(np.median(np.abs(errors-median)))
        threshold = max(.02, median+3*1.4826*mad)
        indices = tuple(np.flatnonzero(errors <= threshold).tolist())
        if len(indices) < max(3, n//2+1):
            raise ValueError('Input cameras have insufficient registration consensus')
        if indices == previous:
            break
        best = fit(indices)
        previous = indices
    else:
        raise ValueError('Input camera registration consensus did not converge')
    best.update(method=CAMERA_VERSION, qualification='engineering_candidate',
                uses_estimated_cameras=True, uses_hidden_cameras=False, uses_hidden_images=False,
                alignment_basis='input_camera_poses', camera_count=n,
                fit_camera_ids=[ids[i] for i in indices],
                excluded_camera_ids=[key for i, key in enumerate(ids) if i not in indices],
                all_camera_residuals={key:float(value) for key,value in zip(ids,residuals(best))},
                reference_rig_extent=extent, consensus_threshold=threshold,
                candidate_count=attempted, seed=5317,
                policy=dict(center_weight=.5, orientation_weight=.5, trimmed_fraction=.75,
                            minimum_threshold=.02, mad_multiplier=3., max_refits=8))
    return best
