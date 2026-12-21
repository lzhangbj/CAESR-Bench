"""Full-scene, camera-independent registration and observable-surface scoring."""
from pathlib import Path
import numpy as np
from ..d1_common.geometry import Surface, sample
from ..d1_1_primitive_scene.geometry_alignment import apply, fit_geometry
from .observability import InputRegion


def register(vertices, triangles, root, metadata):
    # Area-uniform fit data must not reuse object-balanced scoring samples.
    with np.load(Path(root)/'private/support_audit/fit_support.npz', allow_pickle=False) as archive:
        target = archive['points'][archive['supported']]
    if len(target) > 4096:
        target = target[np.random.default_rng(31819).choice(len(target), 4096, replace=False)]
    source = sample(vertices, triangles, 4096, seed=91721)
    surface = Surface(vertices, triangles)
    result = fit_geometry(source, target, np.ones(len(target)), metadata['normalization_scale'],
                          project_source=surface.query, residual_band_fraction=.025)
    result.pop('support_weight', None); result.pop('object_weight', None)
    result.update(reference_fit_distribution='area-uniform input-supported full scene',
                  fit_stream='independent of region-balanced scoring samples')
    return result


def score(vertices, triangles, reference, metadata, root, alignment):
    aligned = apply(vertices, alignment)
    submitted = Surface(aligned, triangles)
    distances = submitted.distance(reference['points'])
    from ..d1_common.metrics import geometry_bands
    bands = geometry_bands(metadata['normalization_scale'])
    groups = []
    for obj in metadata['objects']:
        object_id = obj['object_id']
        d = distances[reference['labels'] == object_id]
        if not len(d):
            raise ValueError('Reference group has no eligible recall samples')
        groups.append(dict(object_id=object_id, label=obj['label'], stratum=obj['stratum'],
                           weight=metadata['group_weights'][str(object_id)], samples=len(d),
                           recall=[float(np.mean(np.exp(-d/b))) for b in bands],
                           hard_recall=[float(np.mean(d <= b)) for b in bands],
                           mean_distance_m=float(d.mean()), p95_distance_m=float(np.quantile(d, .95))))
    recall = np.sum([np.asarray(g['recall'])*g['weight'] for g in groups], axis=0)
    from .precision_sampling import sample_bounded
    region=InputRegion(root,metadata)
    camera_centers=np.asarray([np.asarray(c['world_from_camera'])[:3,3] for c,_,_ in region.views])
    # Bound both raster-cell offsets and the axial tolerance in world distance.
    padding=.01
    for camera,depth,_ in region.views:
        focal=min(camera['fx'],camera['fy']);zmax=float(depth.max())
        ray_factor=np.sqrt(1+(max(camera['cx'],camera['width']-camera['cx'])/camera['fx'])**2
                            +(max(camera['cy'],camera['height']-camera['cy'])/camera['fy'])**2)
        padding=max(padding,.01+max(.005,zmax*1.5/focal)*ray_factor+zmax/focal)
    lower=np.minimum(reference['vertices'].min(0),camera_centers.min(0))-padding
    upper=np.maximum(reference['vertices'].max(0),camera_centers.max(0))+padding
    predicted = sample_bounded(aligned, triangles, lower, upper, 60000, seed=41417)
    eligible = region.classify(predicted)
    if eligible.any():
        target = Surface(reference['vertices'], reference['triangles'])
        d = target.distance(predicted[eligible])
        precision = np.asarray([float(np.mean(np.exp(-d/b))) for b in bands])
        hard_precision = np.asarray([float(np.mean(d <= b)) for b in bands])
    else:
        precision = np.zeros(len(bands))
        hard_precision = precision.copy()
    fscore = 2*precision*recall/np.maximum(precision+recall, 1e-30)
    return dict(scope='full_observable_scene', distance_bands_m=bands.tolist(),
                precision=precision.tolist(), balanced_recall=recall.tolist(), fscore=fscore.tolist(),
                mean_fscore=float(fscore.mean()), metric='mean_soft_surface_f_score',
                hard_precision=hard_precision.tolist(),
                hard_balanced_recall=np.sum([np.asarray(g['hard_recall'])*g['weight'] for g in groups],axis=0).tolist(), groups=groups,
                precision_sampling_domain='analytic triangle clipping to scan/input-camera bounds plus derived raster-band margin',
                precision_bounds_margin_m=padding,
                precision_samples=len(predicted), eligible_precision_samples=int(eligible.sum()),
                unknown_precision_samples=int((~eligible).sum()),
                precision_policy='area-uniform prediction in measured input surface/free-space rays',
                recall_policy='equal stratum mass, equal region mass within stratum; independent surface samples',
                uses_estimated_cameras=False)
