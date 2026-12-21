"""Bounded, score-consistent D1.2 registration from input-supported geometry."""
import numpy as np
from scipy.optimize import minimize
from scipy.spatial.transform import Rotation

from caesrbench.tasks.d1_common.geometry import Surface, sample
from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import apply, fit_geometry
from .observed_region import soft_f

VERSION = 'd1.2-observed-surface-sim3-v2'


def planar_frames(points, normals, diagonal):
    """Find bounded dominant plane patches without mesh/component identities."""
    patches = []
    for index in np.linspace(0, len(points)-1, min(128, len(points)), dtype=int):
        normal = normals[index]
        mask = (np.abs(normals @ normal) > .995) & (np.abs((points-points[index]) @ normal) < .001*diagonal)
        if mask.sum() >= 32:
            patches.append((int(mask.sum()), index, mask, normal))
    patches.sort(key=lambda item: (-item[0], item[1]))
    frames = []
    masks = []
    for count, index, mask, normal in patches:
        if any(np.count_nonzero(mask & old) > .8*min(count, old.sum()) for old in masks):
            continue
        patch = points[mask]
        center = patch.mean(0)
        _, values, axes = np.linalg.svd(patch-center, full_matrices=False)
        if values[1] < .01*diagonal:
            continue
        first = axes[0]-normal*(axes[0]@normal)
        first /= np.linalg.norm(first)
        second = np.cross(normal, first)
        frame = np.column_stack((first, second, normal))
        radius = float(np.sqrt(np.mean(np.sum((patch-center)**2, axis=1))))
        frames.append((center, frame, radius)); masks.append(mask)
        if len(frames) == 6:
            break
    return frames


def register(vertices, faces, target, reference_surface, region, diagonal, bands, *, target_normals):
    # Normalize submitted coordinates before float32 BVH queries and finite
    # differences; arbitrary origin/units must not change optimizer precision.
    raw = sample(vertices, faces, 2048, seed=1701)
    center = raw.mean(0)
    unit = float(np.sqrt(np.mean(np.sum((raw-center)**2, axis=1))))
    if not np.isfinite(unit) or unit <= 0:
        raise ValueError('Collapsed submitted surface')
    vertices = (vertices-center)/unit
    source = (raw-center)/unit
    surface = Surface(vertices, faces)
    tri = vertices[faces]
    cross = np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])
    areas = np.linalg.norm(cross, axis=1)
    # Match the sampler's triangle stream, deriving normals from triangle data.
    ids = np.random.default_rng(1701).choice(len(tri), len(source), p=areas/areas.sum())
    source_normals = cross[ids]/areas[ids, None]
    candidates = []
    for cap in (.01, .10):
        fit_geometry(source, target, np.ones(len(target))/len(target), diagonal,
                     project_source=surface.query, residual_band_fraction=cap,
                     candidate_sink=candidates.append)

    calls = 0
    def quality(transform):
        nonlocal calls
        calls += 1
        aligned = apply(source, transform)
        eligible, outside = region.classify(aligned)
        pd = reference_surface.distance(aligned)
        local = ((target-transform['translation']) @ np.asarray(transform['rotation']))/transform['scale']
        rd = surface.distance(local)*transform['scale']
        return float(np.mean([row[2] for row in soft_f(pd, rd, eligible, outside, bands)]))

    ranked = sorted(((quality(t), i, t) for i, t in enumerate(candidates)), key=lambda x: (-x[0], x[1]))
    plane_candidates = 0
    if ranked[0][0] < .9995:
        source_frames = planar_frames(source, source_normals, np.linalg.norm(np.ptp(source, axis=0)))
        target_frames = planar_frames(target, target_normals, diagonal)
        for source_center, source_frame, source_radius in source_frames:
            for target_center, target_frame, target_radius in target_frames:
                for swap in (False, True):
                    axes = np.eye(3)[:, [1,0,2] if swap else [0,1,2]]
                    for a, b in ((-1,-1),(-1,1),(1,-1),(1,1)):
                        basis = axes @ np.diag([a,b,a*b*(-1 if swap else 1)])
                        rotation = target_frame @ basis @ source_frame.T
                        size = target_radius/source_radius
                        transform = dict(scale=size, rotation=rotation.tolist(),
                                         translation=(target_center-size*rotation@source_center).tolist())
                        index = len(candidates); candidates.append(transform)
                        ranked.append((quality(transform), index, transform)); plane_candidates += 1
        ranked.sort(key=lambda x: (-x[0], x[1]))
    best_score, _, best = ranked[0]
    finalists = []
    # Distinct local basins, with deterministic order and a strict work bound.
    selected = []
    for score, index, transform in ranked:
        if all(np.sqrt(np.mean((apply(source, transform)-apply(source, old))**2)) > .005*diagonal for old in selected):
            selected.append(transform)
        if len(selected) == 4:
            break
    for transform in selected:
        initial = np.r_[Rotation.from_matrix(transform['rotation']).as_rotvec(),
                        np.asarray(transform['translation'])/diagonal,
                        np.log(transform['scale']/diagonal)]
        def decode(p):
            return dict(rotation=Rotation.from_rotvec(p[:3]).as_matrix().tolist(),
                        translation=(p[3:6]*diagonal).tolist(), scale=float(np.exp(p[6])*diagonal))
        start_score = quality(transform)
        if best_score > .9995:
            break
        # A thin component can slide along a broad surface with little local
        # signal. Deterministic coarse-to-fine coordinate moves cross those
        # plateaus before local refinement; every move uses the same F objective.
        current = initial.copy()
        current_score = start_score
        for step in (.08, .04, .02, .01, .005, .002, .001, .0005):
            for _ in range(4):
                trials = []
                for axis in range(7):
                    for sign in (-1, 1):
                        trial = current.copy(); trial[axis] += sign*step
                        if abs(trial[6]-initial[6]) <= np.log(2):
                            trials.append((quality(decode(trial)), trial))
                score, candidate = max(trials, key=lambda item: item[0])
                if score <= current_score + 1e-9:
                    break
                current_score, current = score, candidate
        if current_score > best_score:
            best_score, best = current_score, decode(current)
        # The objective includes missing supported reference surface and extra
        # observed submitted surface. No one-direction least-squares step follows.
        initial = current
        simplex = np.tile(initial, (8, 1))
        simplex[1:] += np.diag([.003]*6 + [.01])
        result = minimize(lambda p: -quality(decode(p)), initial, method='Nelder-Mead',
                          bounds=[(x-.5, x+.5) for x in initial[:3]] +
                                 [(x-.25, x+.25) for x in initial[3:6]] +
                                 [(initial[6]-np.log(2), initial[6]+np.log(2))],
                          options=dict(maxfev=1200, xatol=1e-6, fatol=1e-7, initial_simplex=simplex))
        candidate = decode(result.x)
        score = quality(candidate)
        finalists.append(dict(initial_score=start_score, final_score=score,
                              evaluations=result.nfev, converged=bool(result.success)))
        if score > best_score:
            best_score, best = score, candidate
    rotation = np.asarray(best['rotation'])
    size = best['scale']/unit
    return dict(scale=size, rotation=rotation.tolist(),
                translation=(np.asarray(best['translation'])-size*rotation@center).tolist(),
                method=VERSION, objective=1-best_score, objective_kind='one-minus-mean-observed-soft-F',
                uses_hidden_images=False, uses_estimated_cameras=False,
                reference_fit_points=len(target), source_fit_points=len(source),
                initial_candidates=len(candidates), initial_scores=[x[0] for x in ranked],
                planar_patch_candidates=plane_candidates,
                refinement=finalists, objective_evaluations=calls,
                qualification='engineering_candidate')
