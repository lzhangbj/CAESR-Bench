"""Private D1.1 judge: static data only, one frozen global similarity.

Run the CLI in pinned Blender inside the fresh judge sandbox. Importable numeric
helpers need NumPy (geometry registration also needs SciPy). No submitted code runs.
The reference labels/depth/visibility files are never public feedback.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import stat
import sys
import time

import numpy as np


METRIC_ID = 'd1.1-shared-metrics-v1'
EVALUATION_ID = 'd1.1-r4096-shared-v1'


def render_fixed_quality(renderer, scene, camera, output, *, device):
    """Enforce the sole judge rendering policy independently of preview defaults.

    The trusted render_pre hook runs after that wrapper sets its defaults. It
    never comes from a submission, and is removed even on rendering failure.
    """
    import bpy
    samples=4096
    applied=[]
    def configure(sc, *unused):
        sc.cycles.samples=samples
        sc.cycles.use_adaptive_sampling=False
        sc.cycles.use_denoising=False
        sc.cycles.seed=0
        applied.append(dict(samples=sc.cycles.samples,adaptive_sampling=sc.cycles.use_adaptive_sampling,
                            denoising=sc.cycles.use_denoising,seed=sc.cycles.seed))
    bpy.app.handlers.render_pre.append(configure)
    try:
        renderer(scene,camera,output,device=device,persistent=True)
    finally:
        bpy.app.handlers.render_pre.remove(configure)
    if not applied or any(p!={'samples':samples,'adaptive_sampling':False,'denoising':False,'seed':0} for p in applied):
        raise RuntimeError('Judge render-quality policy was not applied')
    return applied[-1]


class InvalidSubmission(ValueError):
    """Agent-caused static-capture/interface failure, not an infrastructure score."""


def validate_capture_inventory(capture_path, capture):
    """Only the canonical JSON and declared RGB PNGs may enter the judge."""
    capture_path = Path(capture_path)
    if capture_path.name != 'capture.json':
        raise InvalidSubmission('Frozen capture must be named capture.json')
    allowed = {'capture.json'} | {t['file'] for t in capture.get('textures', [])}
    paths = list(capture_path.parent.iterdir())
    if {p.name for p in paths} != allowed:
        raise InvalidSubmission('Capture directory contains missing or undeclared files')
    for path in paths:
        item = path.lstat()
        if not stat.S_ISREG(item.st_mode) or item.st_nlink != 1:
            raise InvalidSubmission('Capture inventory requires single-link regular files')


def fit_similarity(estimated, reference):
    """Equal-weight Umeyama fit, positive scale and proper rotation only.

    Planar camera arrangements are valid; collinear/collapsed ones are not.
    Arrays are row-major points. Returned transform is y=s R x+t.
    """
    x, y = np.asarray(estimated, dtype=float), np.asarray(reference, dtype=float)
    if x.shape != y.shape or x.ndim != 2 or x.shape[1] != 3 or len(x) < 3:
        raise ValueError('Camera centers must be matched N by 3 arrays')
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('Nonfinite camera centers')
    xc, yc = x - x.mean(0), y - y.mean(0)
    for centered in (xc, yc):
        singular = np.linalg.svd(centered, compute_uv=False)
        if singular[0] <= 1e-12 or singular[1] <= singular[0] * 1e-6:
            raise ValueError('Collapsed or collinear camera arrangement')
    u, d, vt = np.linalg.svd(yc.T @ xc / len(x))
    correction = np.ones(3)
    correction[-1] = np.linalg.det(u @ vt)
    rotation = (u * correction) @ vt
    scale = float((d * correction).sum() / np.mean(np.sum(xc * xc, axis=1)))
    if not np.isfinite(scale) or scale <= 1e-12:
        raise ValueError('Camera alignment has no positive scale')
    translation = y.mean(0) - scale * rotation @ x.mean(0)
    residuals = np.linalg.norm(scale * (x @ rotation.T) + translation - y, axis=1)
    return dict(scale=scale, rotation=rotation.tolist(), translation=translation.tolist(),
                center_residuals=residuals.tolist(), rms_center_residual=float(np.sqrt(np.mean(residuals**2))))


def transform_points(points, alignment):
    return alignment['scale'] * (np.asarray(points) @ np.asarray(alignment['rotation']).T) + alignment['translation']


def camera_in_submission(camera, alignment):
    """Move a reference camera into submitted units, leaving lighting untouched."""
    result = copy.deepcopy(camera)
    pose = np.asarray(camera['world_from_camera'], dtype=float)
    rotation = np.asarray(alignment['rotation'])
    output = np.eye(4)
    output[:3, :3] = rotation.T @ pose[:3, :3]
    output[:3, 3] = rotation.T @ (pose[:3, 3] - alignment['translation']) / alignment['scale']
    result['world_from_camera'] = output.tolist()
    return result


def camera_diagnostics(submitted, reference, alignment, normalization_scale):
    from caesrbench.tasks.d1_common.camera_metrics import measure_cameras
    return measure_cameras(submitted, reference, alignment, normalization_scale)


def sample_surface(vertices, triangles, count=50000, seed=1729):
    """Area-weighted triangle choice and uniform square-root barycentric samples."""
    vertices, triangles = np.asarray(vertices, dtype=float), np.asarray(triangles, dtype=int)
    faces = vertices[triangles]
    crosses = np.cross(faces[:, 1]-faces[:, 0], faces[:, 2]-faces[:, 0])
    twice_area = np.linalg.norm(crosses, axis=1)
    total = twice_area.sum()
    if not np.isfinite(total) or total <= 0:
        raise ValueError('Scene has no finite nonzero surface area')
    rng = np.random.default_rng(seed)
    indices = rng.choice(len(faces), count, p=twice_area/total)
    uv = rng.random((count, 2))
    root = np.sqrt(uv[:, 0])
    weights = np.column_stack((1-root, root*(1-uv[:, 1]), root*uv[:, 1]))
    points = np.einsum('ni,nij->nj', weights, faces[indices])
    normals = crosses[indices] / twice_area[indices, None]
    return points, normals, indices


def surface_scores(reference_distances, submitted_distances, diagonal):
    if not np.isfinite(diagonal) or diagonal <= 0:
        raise ValueError('Invalid private object bounds')
    from caesrbench.tasks.d1_common.metrics import GEOMETRY_FRACTIONS
    ref, sub = np.asarray(reference_distances)/diagonal, np.asarray(submitted_distances)/diagonal
    result = {}
    soft = []
    for threshold in GEOMETRY_FRACTIONS:
        recall = float(np.mean(ref <= threshold)) if len(ref) else 0.
        precision = float(np.mean(sub <= threshold)) if len(sub) else 0.
        result[str(threshold)] = dict(recall=recall, precision=precision,
            f_score=2*recall*precision/(recall+precision) if recall+precision else 0.)
        sr = float(np.exp(-ref/threshold).mean()) if len(ref) else 0.
        sp = float(np.exp(-sub/threshold).mean()) if len(sub) else 0.
        sf = 2*sr*sp/(sr+sp) if sr+sp else 0.
        result[str(threshold)].update(soft_recall=sr, soft_precision=sp, soft_f_score=sf)
        soft.append(sf)
    result.update(reference_points=len(ref), submitted_points=len(sub),
                  multiscale_soft_f_score=float(np.mean(soft)),
                  reference_mean_normalized_distance=float(ref.mean()) if len(ref) else None,
                  submitted_mean_normalized_distance=float(sub.mean()) if len(sub) else None)
    return result


def erode_mask(mask, iterations=2):
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(iterations):
        old = result.copy()
        result[1:, :] &= old[:-1, :]
        result[:-1, :] &= old[1:, :]
        result[:, 1:] &= old[:, :-1]
        result[:, :-1] &= old[:, 1:]
        result[[0, -1], :] = False
        result[:, [0, -1]] = False
    return result


def _appearance_diagnostics(reference_rgb, submitted_rgb, reference_depth, submitted_depth,
                            labels, supported, support_depth, diagonal):
    """Appearance score and depth-dependent occupancy diagnostics.

    The private support-only ray depth separates table from object hits. Reference
    unsupported surfaces and a two-pixel uncertain boundary are ignored. Eroded
    empty background remains eligible, so excess geometry cannot hide there.
    RGB includes missing surfaces; missing depth is reported separately.
    """
    labels = np.asarray(labels)
    rd, sd = np.asarray(reference_depth), np.asarray(submitted_depth)
    eligible = np.asarray(supported, dtype=bool) | erode_mask(labels == 0)
    truth = (labels >= 2) & eligible
    tolerance = .005 * diagonal
    prediction = (sd > 0) & ((support_depth <= 0) | (sd < support_depth - tolerance)) & eligible
    intersection = int((truth & prediction).sum())
    union = int((truth | prediction).sum())
    iou = intersection/union if union else 1.
    error = float(np.abs(np.asarray(reference_rgb, dtype=float)-submitted_rgb)[truth].mean()) if truth.any() else 1.
    color = float(np.exp(-error/.25))
    both = truth & (sd > 0)
    return dict(support_depth_occupancy_iou=iou, color_score=color, foreground_rgb_mae=error,
                foreground_pixels=int(truth.sum()), extra_pixels=int((prediction & ~truth).sum()),
                missing_depth_fraction=float((truth & (sd <= 0)).sum()/max(1, truth.sum())),
                depth_mae_normalized=float(np.abs(rd[both]-sd[both]).mean()/diagonal) if both.any() else None)


def flatten_meshes(capture):
    vertices, faces, offset = [], [], 0
    for mesh in capture['meshes']:
        v = np.asarray(mesh['vertices'], dtype=float)
        vertices.append(v)
        faces.append(np.asarray(mesh['triangles'], dtype=int)+offset)
        offset += len(v)
    return np.concatenate(vertices), np.concatenate(faces)


def visual_scores(reference_rgb, submitted_rgb, reference_depth, submitted_depth,
                  labels, supported, support_depth, diagonal, *, lpips_weights=None):
    """Continuous appearance and depth consistency; no claimed object silhouette.

    Support-plane occupancy is diagnostic only: it is sensitive to depth,
    not a segmentation-independent silhouette. Missing foreground gets zero depth
    credit; extra background hits lose background credit. Unsupported regions do
    not contribute. RGB always includes missing surfaces.
    """
    from caesrbench.tasks.d1_common.metrics import measure_appearance
    result = _appearance_diagnostics(reference_rgb, submitted_rgb, reference_depth, submitted_depth,
                                     labels, supported, support_depth, diagonal)
    rd, sd = np.asarray(reference_depth), np.asarray(submitted_depth)
    labels, supported = np.asarray(labels), np.asarray(supported, bool)
    appearance = {}
    for name, mask in (('objects', supported & (labels >= 2)), ('table', supported & (labels == 1))):
        if mask.any():
            appearance[name] = measure_appearance(reference_rgb, submitted_rgb, mask, weights_path=lpips_weights)
    result['appearance'] = appearance
    regions = {}
    for name, mask, weight in (
        ('objects', supported & (labels >= 2), .75),
        ('support', supported & (labels == 1), .125),
        ('background', erode_mask(labels == 0), .125),
    ):
        if not mask.any():
            continue
        if name == 'background':
            credit = (sd[mask] <= 0).astype(float)
        else:
            credit = np.exp(-np.abs(rd[mask]-sd[mask])/(.05*diagonal)) * (sd[mask] > 0)
        regions[name] = dict(score=float(credit.mean()), weight=weight, pixels=int(mask.sum()))
    total = sum(r['weight'] for r in regions.values())
    result.update(depth_regions=regions,
                  depth_consistency=sum(r['weight']*r['score'] for r in regions.values())/total if total else 0.)
    return result


def reconstruction_score(geometry, views):
    """Candidate macro score, not an acceptance gate or calibrated ranking."""
    from caesrbench.tasks.d1_common.metrics import aggregate_appearance
    g = geometry['objects']['multiscale_soft_f_score']
    d = float(np.mean([v['depth_consistency'] for v in views]))
    pixels = sum(v['foreground_pixels'] for v in views)
    error = sum(v['foreground_rgb_mae']*v['foreground_pixels'] for v in views)/max(1, pixels)
    if not views or any(set(v.get('appearance', {})) != {'objects','table'} for v in views):
        raise ValueError('Both fixed reference object and table appearance regions are required')
    regions = {name: aggregate_appearance([v['appearance'][name] for v in views]) for name in ('objects','table')}
    a = .75*regions['objects']['score'] + .25*regions['table']['score']
    return 100*(.5*g+.25*d+.25*a), dict(geometry=g, depth_consistency=d, appearance=a,
        appearance_regions=regions, foreground_rgb_mae=error)


def make_bvh(vertices, triangles):
    from mathutils.bvhtree import BVHTree
    return BVHTree.FromPolygons(vertices.tolist(), triangles.tolist(), all_triangles=True)


def _project(points, camera):
    # Private acquisition cameras are verified pinhole. Submitted cameras do not
    # determine support masks or geometry alignment.
    if camera['skew'] != 0 or any(camera['distortion']):
        raise ValueError('Private support projection requires pinhole reference cameras')
    pose = np.asarray(camera['world_from_camera'])
    local = (np.asarray(points)-pose[:3, 3]) @ pose[:3, :3]
    z = local[:, 2]
    safe = np.where(z > 0, z, 1.)
    x = np.floor(camera['fx']*local[:, 0]/safe+camera['cx']).astype(int)
    y = np.floor(camera['fy']*local[:, 1]/safe+camera['cy']).astype(int)
    return x, y, z


def reference_classes(points, normals, cameras, depth_maps, label_maps, bvh, diagonal):
    """Supported sample classes from private ray visibility and private labels."""
    from mathutils import Vector
    counts = np.zeros(len(points), dtype=int)
    classes = np.zeros(len(points), dtype=int)
    eps = max(1e-6, diagonal*1e-5)
    for camera, depth, labels in zip(cameras, depth_maps, label_maps):
        x, y, z = _project(points, camera)
        origin = np.asarray(camera['world_from_camera'])[:3, 3]
        directions = points-origin
        distances = np.linalg.norm(directions, axis=1)
        directions /= np.maximum(distances[:, None], 1e-30)
        valid = (z > 0) & (x >= 0) & (x < 512) & (y >= 0) & (y < 512)
        valid &= np.sum(normals * -directions, axis=1) >= np.cos(np.radians(75))
        # Private exact ray tests avoid pixel-centre depth quantization at slopes.
        for index in np.flatnonzero(valid):
            location, _, _, _ = bvh.ray_cast(Vector(origin), Vector(directions[index]), float(distances[index]+eps))
            if location is not None and np.linalg.norm(np.asarray(location)-points[index]) <= eps:
                label = int(labels[y[index], x[index]])
                if label:
                    counts[index] += 1
                    classes[index] = max(classes[index], 1 if label == 1 else 2)
    classes[counts < 2] = 0
    return classes


def ray_depth(bvh, camera):
    """Private pinhole camera-forward depth, zero for no surface."""
    from mathutils import Vector
    pose = np.asarray(camera['world_from_camera'])
    origin = Vector(pose[:3, 3])
    forward = Vector(pose[:3, 2])
    result = np.zeros((512, 512), dtype=float)
    for y in range(512):
        for x in range(512):
            direction = Vector(pose[:3, :3] @ np.array([(x+.5-camera['cx'])/camera['fx'], (y+.5-camera['cy'])/camera['fy'], 1.]))
            location, _, _, _ = bvh.ray_cast(origin, direction.normalized())
            if location is not None:
                result[y, x] = max(0., (location-origin).dot(forward))
    return result


def visible_scored_samples(points, bvh, cameras, label_maps, supported_maps, diagonal):
    """Classify submitted samples visible in eligible hidden regions.

    Background false positives are object candidates, support pixels are support
    candidates. Occluded submitted backsides never contribute precision errors.
    """
    from mathutils import Vector
    result = np.zeros(len(points), dtype=int)
    eps = max(1e-6, diagonal*1e-5)
    for camera, labels, supported in zip(cameras, label_maps, supported_maps):
        x, y, z = _project(points, camera)
        origin = np.asarray(camera['world_from_camera'])[:3, 3]
        valid = (z > 0) & (x >= 0) & (x < 512) & (y >= 0) & (y < 512)
        eligible = np.asarray(supported, dtype=bool) | erode_mask(labels == 0)
        for i in np.flatnonzero(valid):
            if not eligible[y[i], x[i]]:
                continue
            delta = points[i]-origin
            length = np.linalg.norm(delta)
            location, _, _, _ = bvh.ray_cast(Vector(origin), Vector(delta/length), float(length+eps))
            if location is not None and np.linalg.norm(np.asarray(location)-points[i]) <= eps:
                label = labels[y[i], x[i]]
                result[i] = max(result[i], 1 if label == 1 else 2)
    return result


def _rgb(path):
    try:
        from caesrbench.perception.png import decode_rgb_png
    except ModuleNotFoundError:
        from image_png import decode_rgb_png
    image = decode_rgb_png(path.read_bytes())
    return np.frombuffer(image.pixels, dtype=np.uint8).reshape(512, 512, 3).astype(float)/255


def evaluate(capture_path, reference_root, output, *, device='CPU', sample_count=50000, lpips_weights=None):
    """Grade one frozen capture. The caller supplies the protected stage deadline."""
    from caesrbench.tasks.d1_common.metrics import GEOMETRY_FRACTIONS
    try:
        from caesrbench.domains.mesh_scene import MAX_BYTES, parse_capture
        from caesrbench.domains.mesh_renderer import load_scene, render_camera
    except ModuleNotFoundError:
        from mesh_scene import MAX_BYTES, parse_capture
        from mesh_renderer import load_scene, render_camera
    started = time.monotonic()
    capture_path, reference_root, output = Path(capture_path), Path(reference_root), Path(output)
    ids = ['image_%02d'%i for i in range(6)]
    try:
        descriptor = os.open(capture_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise InvalidSubmission('Capture JSON must be a single-link regular file')
            capture = parse_capture(stream.read(MAX_BYTES+1), ids)
        validate_capture_inventory(capture_path, capture)
        try:
            from caesrbench.domains.texture_assets import read_texture
        except ModuleNotFoundError:
            from texture_assets import read_texture
        for record in capture.get('textures', []):
            read_texture(capture_path.parent, record)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        raise InvalidSubmission('Invalid frozen capture: '+str(exc)) from exc
    output.mkdir(parents=True, exist_ok=True)
    with (reference_root/'capture.json').open('rb') as stream:
        reference = parse_capture(stream.read(MAX_BYTES+1), ids)
    cameras = json.loads((reference_root/'cameras.json').read_text())
    inputs = [next(c for c in cameras if c['id'] == name) for name in ids]
    hidden = [next(c for c in cameras if c['id'] == 'hidden_%02d'%i) for i in range(6)]
    estimates = [next(c for c in capture['cameras'] if c['id'] == name) for name in ids]
    reference_centers = [np.asarray(c['world_from_camera'])[:3, 3] for c in inputs]
    fit_similarity(reference_centers, reference_centers)  # Broken references invalidate runs.
    rv, rf = flatten_meshes(reference)
    sv, sf = flatten_meshes(capture)
    rbvh = make_bvh(rv, rf)
    # First classify reference triangle centers using private visibility. The
    # object's complete mesh is not required to retain a private instance label.
    rough_diagonal = float(np.linalg.norm(np.ptp(rv, axis=0)))
    def arrays(records, suffix, dtype):
        return [np.frombuffer((reference_root/(c['id']+suffix)).read_bytes(), dtype=dtype).reshape(512, 512) for c in records]
    input_depth = arrays(inputs, '.depth.f32', '<f4')
    input_labels = arrays(inputs, '.labels.u16', '<u2')
    centers = rv[rf].mean(axis=1)
    normals = np.cross(rv[rf[:, 1]]-rv[rf[:, 0]], rv[rf[:, 2]]-rv[rf[:, 0]])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    triangle_classes = reference_classes(centers, normals, inputs, input_depth, input_labels, rbvh, rough_diagonal)
    # Reference mesh membership is private generator ground truth, not a required
    # segmentation of submissions. Assign whole reference meshes by observed
    # private label votes, so an occluded table triangle still occludes correctly
    # in the support-only depth pass and complete object bounds normalize scale.
    full_classes = np.zeros(len(rf), dtype=int)
    offset = 0
    for mesh in reference['meshes']:
        count = len(mesh['triangles'])
        votes = triangle_classes[offset:offset+count]
        observed = votes[votes > 0]
        if not len(observed):
            raise ValueError('Invalid reference: a mesh has no privately labeled visible surface')
        if len(np.unique(observed)) != 1:
            raise ValueError('Invalid reference: mixed object/support labels in one reference mesh')
        full_classes[offset:offset+count] = observed[0]
        offset += count
    object_vertices = rv[np.unique(rf[full_classes == 2])]
    if not len(object_vertices):
        raise ValueError('Invalid reference: no supported object geometry')
    diagonal = float(np.linalg.norm(np.ptp(object_vertices, axis=0)))
    support_faces = rf[full_classes == 1]
    if not len(support_faces):
        raise ValueError('Invalid reference: no support geometry classified')
    support_bvh = make_bvh(rv, support_faces)
    try:
        from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import balanced_reference, fit_geometry
    except ModuleNotFoundError:
        from geometry_alignment import balanced_reference, fit_geometry
    # Independent fit samples: scoring samples and hidden views cannot select
    # a registration, and estimated camera poses never enter the solver.
    fit_points, fit_normals, _ = sample_surface(rv, rf, sample_count, seed=1740)
    fit_classes = reference_classes(fit_points, fit_normals, inputs, input_depth, input_labels, rbvh, diagonal)
    target, weights = balanced_reference(fit_points, fit_classes)
    source, _, _ = sample_surface(sv, sf, 8192, seed=1741)
    original_bvh = make_bvh(sv, sf)
    from mathutils import Vector
    def project_source(points):
        return [original_bvh.find_nearest(Vector(p))[0] for p in points]
    alignment = fit_geometry(source, target, weights, diagonal, project_source=project_source)
    sv = transform_points(sv, alignment)
    sbvh = make_bvh(sv, sf)
    rp, rn, _ = sample_surface(rv, rf, sample_count)
    sp, _, _ = sample_surface(sv, sf, sample_count, seed=1730)
    rc = reference_classes(rp, rn, inputs, input_depth, input_labels, rbvh, diagonal)
    hidden_labels = arrays(hidden, '.labels.u16', '<u2')
    hidden_supported = arrays(hidden, '.supported.u8', 'u1')
    sc = visible_scored_samples(sp, sbvh, hidden, hidden_labels, hidden_supported, diagonal)
    from mathutils import Vector
    def distances(points, tree):
        return np.asarray([tree.find_nearest(Vector(p))[3] for p in points], dtype=float)
    geometry = {}
    for label, name in ((2, 'objects'), (1, 'support')):
        geometry[name] = surface_scores(distances(rp[rc == label], sbvh), distances(sp[sc == label], rbvh), diagonal)
    # Render both sides under the same fixed policy. Rebuild only safe data,
    # and retain these exact reference PNGs with the run.
    reference_rgb_root=output/'reference-r4096'
    reference_rgb_root.mkdir(parents=True,exist_ok=True)
    scene=load_scene(reference,reference_root)
    render_receipts=[]
    for camera in hidden:
        path=reference_rgb_root/(camera['id']+'.png')
        receipt=render_fixed_quality(render_camera,scene,camera,path,device=device)
        render_receipts.append(dict(role='reference',view=camera['id'],**receipt))
    scene = load_scene(capture, capture_path.parent)
    views = []
    for camera, labels, supported in zip(hidden, hidden_labels, hidden_supported):
        path = output/(camera['id']+'.png')
        receipt=render_fixed_quality(render_camera,scene,camera_in_submission(camera,alignment),path,device=device)
        render_receipts.append(dict(role='submission_hidden',view=camera['id'],**receipt))
        submitted_depth = ray_depth(sbvh, camera)
        submitted_depth.astype('<f4').tofile(output/(camera['id']+'.depth.f32'))
        reference_depth = np.frombuffer((reference_root/(camera['id']+'.depth.f32')).read_bytes(), dtype='<f4').reshape(512, 512)
        views.append(dict(id=camera['id'], **visual_scores(_rgb(reference_rgb_root/(camera['id']+'.png')), _rgb(path),
            reference_depth, submitted_depth, labels, supported, ray_depth(support_bvh, camera), diagonal, lpips_weights=lpips_weights)))
    input_diagnostics = []
    for camera in estimates:
        path = output/(camera['id']+'.png')
        receipt=render_fixed_quality(render_camera,scene,camera,path,device=device)
        render_receipts.append(dict(role='submission_input_diagnostic',view=camera['id'],**receipt))
        # Original observations live outside private/reference; captured copies
        # are diagnostic reference parity images, not an alternative scorer.
        truth = reference_root.parent.parent/'public/observations'/(camera['id']+'.png')
        if not truth.is_file():
            truth = reference_root/('captured_'+camera['id']+'.png')
        input_diagnostics.append(dict(id=camera['id'], rgb_mae=float(np.abs(_rgb(truth)-_rgb(path)).mean())))
    summary, components = reconstruction_score(geometry, views)
    report = dict(metric_version=METRIC_ID, evaluation_version=EVALUATION_ID,
                  render_policy=dict(samples=4096,adaptive_sampling=False,denoising=False,seed=0,
                      reference_source='fresh static-capture renders',reference_directory='reference-r4096',
                      render_receipts=render_receipts), status='scored', summary=summary,
                  components=components,
                  geometry=geometry, views=views, alignment=alignment,
                  camera_diagnostics=camera_diagnostics(estimates, inputs, alignment, diagonal),
                  input_diagnostics=input_diagnostics,
                  private_normalization_diagonal=diagonal, sample_count=sample_count,
                  reference_triangle_class_counts={str(k): int((triangle_classes == k).sum()) for k in (0,1,2)},
                  elapsed_seconds=time.monotonic()-started,
                  strict_capture_inventory=True,
                  qualification='candidate; not release-qualified; component calibration and shortcut controls required')
    report['metric_parameters'] = dict(
        geometry_bands=list(GEOMETRY_FRACTIONS), appearance_error_band=.25,
        depth_error_band=.05, summary_weights=dict(geometry=.5, depth=.25, appearance=.25), appearance_region_weights=dict(objects=.75,table=.25),
        reference_fit_seed=1740, submitted_fit_seed=1741,
        reference_score_seed=1729, submitted_score_seed=1730,
        score_is_acceptance_flag=False)
    from caesrbench.tasks.c1_scoring_adapters import apply_d1
    apply_d1(report, reference_root.parent.parent, 'D1.1', packed_reference=reference_root)
    (output/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', required=True)
    parser.add_argument('--reference', '--case', dest='reference', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--source-root')
    parser.add_argument('--lpips-weights')
    parser.add_argument('--device', choices=('CPU','CUDA'), default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # private judge helpers, never public
    if args.source_root:
        sys.path.insert(0, args.source_root)
    root = Path(args.reference)
    if (root/'reference').is_dir():
        root = root/'reference'
    elif (root/'private/reference').is_dir():
        root = root/'private/reference'
    try:
        report = evaluate(args.capture, root, args.output, device=args.device, lpips_weights=args.lpips_weights)
    except InvalidSubmission as exc:
        report = dict(metric_version=METRIC_ID, evaluation_version=EVALUATION_ID, status='invalid_submission', summary=0,
                      reason=str(exc)[:2000])
        from caesrbench.tasks.c1_scoring_adapters import apply_d1
        apply_d1(report, root.parent.parent, 'D1.1', packed_reference=root)
        Path(args.output).mkdir(parents=True, exist_ok=True)
        (Path(args.output)/'report.json').write_text(json.dumps(report, indent=2)+'\n')
    # Other failures deliberately propagate: the supervisor records an invalid
    # infrastructure/reference run, never an agent's zero-quality reconstruction.
    print(json.dumps(report))


if __name__ == '__main__':
    main()
