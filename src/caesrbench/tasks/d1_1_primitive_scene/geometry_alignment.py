"""Private, bounded geometry registration for the uncalibrated D1.1 scorer.

Only static surfaces and input-visible reference geometry enter this module.
It never receives cameras, colors, hidden views, or submitted mesh identities.
This is a deterministic local-registration candidate, not a global optimum proof.
"""
from itertools import permutations, product

import numpy as np


def apply(points, transform):
    return transform['scale'] * (np.asarray(points) @ np.asarray(transform['rotation']).T) + transform['translation']


def weighted_similarity(source, target, weights):
    x, y, w = np.asarray(source, float), np.asarray(target, float), np.asarray(weights, float)
    w = w / w.sum()
    mx, my = w @ x, w @ y
    xc, yc = x - mx, y - my
    u, values, vt = np.linalg.svd((yc * w[:, None]).T @ xc)
    sign = np.ones(3)
    sign[-1] = np.linalg.det(u @ vt)
    rotation = (u * sign) @ vt
    variance = float(w @ np.sum(xc * xc, axis=1))
    if variance <= 1e-30:
        raise ValueError('Degenerate geometry registration correspondences')
    scale = float(values @ sign / variance)
    if not np.isfinite(scale) or scale <= 1e-12:
        raise ValueError('Geometry registration has no positive scale')
    return dict(scale=scale, rotation=rotation.tolist(), translation=(my - scale * rotation @ mx).tolist())


def balanced_reference(points, classes, *, maximum=4096):
    """Cap fit cost; objects carry 75% of weight, support 25%, regardless of area.

    The existing private visibility classifier uses 1=support and 2=objects.
    No submitted object partition is required. Selection is deterministic and
    distinct from the scoring sample stream in the caller.
    """
    points, classes = np.asarray(points), np.asarray(classes)
    selected, weights = [], []
    for label, fraction in ((1, .25), (2, .75)):
        indices = np.flatnonzero(classes == label)
        if not len(indices):
            raise ValueError('Reference registration needs visible support and objects')
        count = min(len(indices), maximum // 2)
        indices = indices[np.linspace(0, len(indices)-1, count, dtype=int)]
        selected.extend(indices)
        weights.extend([fraction / count] * count)
    return points[selected], np.asarray(weights)


def fit_geometry(source, reference, weights, diagonal, *, project_source=None,
                 residual_band_fraction=.10, candidate_sink=None):
    """Fit one proper similarity with fixed work, independent of estimated cameras.

    24 PCA-axis starts plus a centered identity start; 32 bidirectional point ICP
    steps per start. The best four get 48 exact-surface projection steps when the
    caller provides a closest-point query on the *original* submitted triangles.
    All selection uses the same input-visible, support-balanced reference points.
    A bounded scale search and robust residuals stop gross outliers dominating.
    """
    from scipy.spatial import cKDTree

    x, y, w = np.asarray(source, float), np.asarray(reference, float), np.asarray(weights, float)
    if (x.ndim != 2 or y.ndim != 2 or x.shape[1:] != (3,) or y.shape[1:] != (3,)
            or len(x) < 3 or len(y) < 3 or w.shape != (len(y),)
            or not np.isfinite(x).all() or not np.isfinite(y).all()
            or not np.isfinite(w).all() or (w <= 0).any()
            or not np.isfinite(diagonal) or diagonal <= 0):
        raise ValueError('Invalid geometry registration arrays')
    w = w / w.sum()
    mx, my = x.mean(0), y.mean(0)
    xc, yc = x-mx, y-my
    _, sx, vx = np.linalg.svd(xc, full_matrices=False)
    _, sy, vy = np.linalg.svd(yc, full_matrices=False)
    # A very thin but valid submitted surface must get a quality score, not be
    # mislabeled an infrastructure failure. Only the reference must constrain
    # two axes; an exactly collapsed source is not a valid sampled surface.
    if sx[0] <= 1e-15 or sy[0] <= 1e-15 or sy[1] <= sy[0]*1e-8:
        raise ValueError('Collapsed or collinear surface geometry')
    initial_scale = float(np.sqrt(np.mean(np.sum(yc*yc, axis=1)) / np.mean(np.sum(xc*xc, axis=1))))
    source_tree, target_tree = cKDTree(x), cKDTree(y)
    if not np.isfinite(residual_band_fraction) or residual_band_fraction <= 0:
        raise ValueError('Invalid registration residual band')
    cap = residual_band_fraction * diagonal

    def nearest(t, exact=False):
        local = ((y - t['translation']) @ np.asarray(t['rotation'])) / t['scale']
        if exact and project_source is not None:
            closest = np.asarray(project_source(local))
        else:
            closest = x[source_tree.query(local, workers=1)[1]]
        distance = np.linalg.norm(apply(closest, t)-y, axis=1)
        return closest, distance

    def objective(t, exact=False):
        _, d = nearest(t, exact)
        # Soft clipping leaves a gradient for large errors; unlike hard trimming,
        # every reference object keeps contributing to candidate selection.
        return float(w @ (d*d / (d*d + cap*cap)))

    rotations = [np.eye(3)]
    for order in permutations(range(3)):
        for signs in product((-1, 1), repeat=3):
            axes = np.eye(3)[:, order] * signs
            rotation = vy.T @ axes @ vx
            if np.linalg.det(rotation) > 0:
                rotations.append(rotation)
    candidates = []
    for rotation in rotations:
        t = dict(scale=initial_scale, rotation=rotation.tolist(),
                 translation=(my-initial_scale*rotation@mx).tolist())
        best, best_error = t, objective(t)
        for _ in range(32):
            close, distance = nearest(t)
            transformed = apply(x, t)
            reverse_distance, indices = target_tree.query(transformed, workers=1)
            # Reverse matches resist scale collapse. Weight them by the matched
            # reference region, not by the submission's triangle/node count.
            reverse_w = w[indices] / (1+(reverse_distance/cap)**2)
            forward_w = w / (1+(distance/cap)**2)
            joined_w = np.concatenate((.75*forward_w/forward_w.sum(), .25*reverse_w/reverse_w.sum()))
            try:
                candidate = weighted_similarity(np.concatenate((close, x)), np.concatenate((y, y[indices])), joined_w)
            except ValueError:
                break
            if not initial_scale/4 <= candidate['scale'] <= initial_scale*4:
                break
            error = objective(candidate)
            if error < best_error:
                best, best_error = candidate, error
            change = np.max(np.abs(apply(x, candidate)-apply(x, t)))
            t = candidate
            if change < diagonal*1e-8:
                break
        candidates.append((best_error, best))
        if candidate_sink is not None:
            candidate_sink(best)
    candidates.sort(key=lambda item: item[0])
    finalists = []
    for _, t in candidates[:4]:
        best, best_error = t, objective(t, True)
        for _ in range(48 if project_source is not None else 0):
            close, distance = nearest(t, True)
            try:
                candidate = weighted_similarity(close, y, w / (1+(distance/cap)**2))
            except ValueError:
                break
            if not initial_scale/4 <= candidate['scale'] <= initial_scale*4:
                break
            error = objective(candidate, True)
            if error < best_error:
                best, best_error = candidate, error
            change = np.max(np.abs(apply(x, candidate)-apply(x, t)))
            t = candidate
            if change < diagonal*1e-8:
                break
        finalists.append((best_error, best))
        if candidate_sink is not None:
            candidate_sink(best)
    finalists.sort(key=lambda item: item[0])
    loss, alignment = finalists[0]
    return dict(**alignment, method='input-supported-geometry-sim3',
                objective=loss, starts=len(rotations), reference_fit_points=len(y),
                source_fit_points=len(x), support_weight=.25, object_weight=.75,
                residual_band_fraction=residual_band_fraction, scale_search_factor=4,
                finalist_objectives=[item[0] for item in finalists],
                uses_hidden_images=False, uses_estimated_cameras=False)
