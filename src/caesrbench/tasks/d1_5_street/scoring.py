"""Versioned D1.5 native score; no Blender or executable submission imports."""
import math
import numpy as np
from scipy.spatial import cKDTree

from ..d1_common.metrics import GEOMETRY_FRACTIONS, aggregate_appearance, relative_depth

VERSION = 'd1.5-reconstruction-v4-camera-gauge-candidate'
WEIGHTS = {'G': .5, 'A': .25, 'D': .25}
DEPTH_RELATIVE_TOLERANCE = .05
GEOMETRY_BANDS = GEOMETRY_FRACTIONS
NEAREST_EPSILON = .01


def aggregate(components):
    if set(components) != set(WEIGHTS):
        raise ValueError('All G, A and D components are required')
    for value in components.values():
        if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('Score component outside [0,1]')
    return float(100 * sum(WEIGHTS[k] * components[k] for k in WEIGHTS))


def appearance(reference, prediction, observed=None):
    reference, prediction = np.asarray(reference, float), np.asarray(prediction, float)
    if reference.shape != prediction.shape or reference.ndim != 3 or reference.shape[2] != 3:
        raise ValueError('RGB dimensions differ')
    if not all(np.isfinite(x).all() and (x >= 0).all() and (x <= 1).all() for x in (reference, prediction)):
        raise ValueError('RGB must be finite display RGB in [0,1]')
    error = np.abs(reference - prediction).mean(2)
    result = dict(rgb_mae=float(error.mean()), pixels=int(error.size), color_space='display-sRGB-after-fixed-Filmic')
    if observed is not None:
        observed = np.asarray(observed)
        if observed.dtype != np.bool_ or observed.shape != error.shape:
            raise ValueError('Invalid appearance observability mask')
        result.update(observed_fraction=float(observed.mean()),
                      observed_rgb_mae=float(error[observed].mean()) if observed.any() else None,
                      unobserved_rgb_mae=float(error[~observed].mean()) if (~observed).any() else None)
    return result


def depth(reference, prediction, valid):
    return relative_depth(reference, prediction, valid, tolerance=DEPTH_RELATIVE_TOLERANCE)


def backproject(depth_image, camera):
    y, x = np.indices(depth_image.shape)
    local = np.stack(((x+.5-camera['cx'])/camera['fx']*depth_image,
                      (y+.5-camera['cy'])/camera['fy']*depth_image, depth_image), axis=-1)
    pose = np.asarray(camera['world_from_camera'])
    return local @ pose[:3, :3].T + pose[:3, 3]


def observable(points, cameras, passes, tolerance):
    """Classify known surface/free space; space behind observed surfaces is unknown."""
    known = np.zeros(len(points), bool)
    for camera, reference in zip(cameras, passes):
        pose = np.asarray(camera['world_from_camera'])
        local = (points-pose[:3, 3]) @ pose[:3, :3]
        z = local[:, 2]
        u = np.floor(camera['fx']*local[:, 0]/np.maximum(z, 1e-10)+camera['cx']).astype(np.int64)
        v = np.floor(camera['fy']*local[:, 1]/np.maximum(z, 1e-10)+camera['cy']).astype(np.int64)
        h, w = reference['depth'].shape
        inside = (z > 0) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        ids = np.flatnonzero(inside)
        pixels = (v[ids], u[ids])
        supported = reference['surface_valid'][pixels]
        supported &= z[ids] <= reference['depth'][pixels] + tolerance
        known[ids[supported]] = True
    return known


def geometry(cameras, references, predictions, diagonal, *, maximum=200000):
    """Balanced sampled-surface F plus observed free-space violations.

    Uses input cameras only. Predictions are native geometry passes from the
    same scene as RGB, not an independently submitted proxy. Unknown backsides
    are not negative truth. Sampling uncertainty is reported, not exact mesh GT.
    """
    if len(cameras) != len(references) or len(cameras) != len(predictions) or not cameras or not np.isfinite(diagonal) or diagonal <= 0:
        raise ValueError('Invalid geometry inputs')
    reference_points, labels, predicted_points = [], [], []
    reference_surfaces, predicted_surfaces = [], []
    free_space = []
    rng = np.random.default_rng(5319)
    limit = max(1, maximum//len(cameras))
    for camera, ref, pred in zip(cameras, references, predictions):
        valid = ref['surface_valid']
        depth_image = np.asarray(pred['depth'])
        if depth_image.shape != valid.shape or not np.isfinite(depth_image).all() or np.any(depth_image < 0):
            raise ValueError('Invalid predicted geometry pass')
        ids = np.flatnonzero(valid)
        reference_surfaces.append(ref['position'].reshape(-1, 3)[ids])
        if len(ids) > limit:
            ids = rng.choice(ids, limit, replace=False)
        reference_points.append(ref['position'].reshape(-1, 3)[ids])
        labels.append(ref['labels'].ravel()[ids])
        # Keep every predicted hit eligible for precision, including foreground
        # surfaces in known empty space. Never mask by prediction agreement.
        all_ids = np.flatnonzero(depth_image > 0)
        positions = pred.get('position')
        if positions is None:
            positions = backproject(depth_image, camera)
        if positions.shape != (*depth_image.shape, 3) or not np.isfinite(positions).all():
            raise ValueError('Invalid native surface positions')
        predicted_surfaces.append(positions.reshape(-1, 3)[all_ids])
        ids = rng.choice(all_ids, limit, replace=False) if len(all_ids) > limit else all_ids
        predicted_points.append(positions.reshape(-1, 3)[ids])
        foreground = (depth_image > 0) & valid
        violation = np.where(foreground, np.maximum(ref['depth']-depth_image-diagonal*GEOMETRY_BANDS[0], 0), 0)
        free_space.append(float(np.exp(-violation[valid]/(diagonal*GEOMETRY_BANDS[1])).mean()))
    target, groups, source = np.concatenate(reference_points), np.concatenate(labels), np.concatenate(predicted_points)
    if len(target) < 3 or not set(np.unique(groups)) <= {0, 1, 2}:
        raise ValueError('Invalid reference geometry support')
    if len(source) == 0:
        return dict(score=0., bands=[], precision_coverage=0., free_space_score=1., reference_points=len(target), prediction_points=0)
    known = observable(source, cameras, references, diagonal*GEOMETRY_BANDS[-1])
    # Only the query sets are sampled. Nearest-surface searches use every valid
    # raster sample. Thinning both search sets caused even the original scene to
    # score poorly, and accidentally rewarded removing trees (denser remaining
    # samples under a fixed quota). Dense search support avoids that bias.
    reference_dense = np.concatenate(reference_surfaces)
    prediction_dense = np.concatenate(predicted_surfaces)
    # Beyond 24 times the largest band every credit is < exp(-24). Pruning
    # those queries bounds pathological poor-scene work with <4e-11 credit loss.
    cutoff = 24*(1+NEAREST_EPSILON)*diagonal*GEOMETRY_BANDS[-1]
    precision = cKDTree(reference_dense).query(source[known], workers=4, eps=NEAREST_EPSILON, distance_upper_bound=cutoff)[0]
    recall = cKDTree(prediction_dense).query(target, workers=4, eps=NEAREST_EPSILON, distance_upper_bound=cutoff)[0]
    rows = []
    for fraction in GEOMETRY_BANDS:
        band = diagonal*fraction
        p = float(np.exp(-precision/band).mean()) if len(precision) else 0.
        per_group = {str(int(label)): float(np.exp(-recall[groups == label]/band).mean()) for label in np.unique(groups)}
        r = float(np.mean(list(per_group.values())))
        rows.append(dict(band=band, precision=p, recall=r, f=2*p*r/(p+r) if p+r else 0., group_recall=per_group))
    free = float(np.mean(free_space))
    return dict(score=float(np.mean([row['f'] for row in rows])), bands=rows,
                free_space_score=free, precision_coverage=float(known.mean()),
                reference_points=len(target), prediction_points=len(source),
                reference_search_points=len(reference_dense), prediction_search_points=len(prediction_dense),
                distance_query_cutoff=cutoff,
                nearest_distance_relative_tolerance=NEAREST_EPSILON,
                policy='input-native-dense-search-soft-surface-v2', free_space_policy='diagnostic; known free-space geometry remains precision-eligible')


def summarize(geometry_result, views, expected_ids, *, qualified=False):
    ids = [view['id'] for view in views]
    if len(ids) != len(set(ids)) or set(ids) != set(expected_ids) or not expected_ids:
        raise ValueError('Every hidden view must be scored exactly once')
    mae = float(np.mean([v['appearance']['rgb_mae'] for v in views]))
    components = dict(G=float(geometry_result['score']), A=aggregate_appearance([v['appearance_metrics'] for v in views])['score'],
                      D=float(np.mean([v['depth']['score'] for v in views])))
    candidate = aggregate(components)
    return dict(score_version=VERSION, primary_score=candidate if qualified else None,
                candidate_primary_score=candidate, primary_score_status='available_engineering' if qualified else 'unqualified',
                primary_score_components=components, primary_score_weights=dict(WEIGHTS),
                normalization=dict(appearance_error_band=.25, depth_relative_tolerance=DEPTH_RELATIVE_TOLERANCE,
                                   geometry_band_fractions=list(GEOMETRY_BANDS)),
                rgb_mae=mae, scientific_admission=False, official_run=False)
