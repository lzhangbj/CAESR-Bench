"""Frozen observable-scene appearance obligations with balanced aggregation.

Reference inventory is independent of predictions. Pending reference regions
make the component unavailable; omitted predicted geometry earns zero. Static
support is explicitly reviewed in-region evidence, never a mask complement.
"""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.domains.reconstruction_render import render_states
from caesrbench.tasks.d2_common.evaluation import instance_masks
from .supported_visual import supported_pixel_score
from .supported_context_rgb import INTERNAL_CONTEXT

VERSION = 'd2.5-scene-appearance-reference-v1'
SURFACE_VERSION = 'd2.5-scene-appearance-reference-v2'
CONTRAST_VERSION = 'd2.5-scene-appearance-reference-v3'
GROUND_SUPPORT_VERSION = 'reviewed-local-ground-surface-v1'
TRIANGULATED_SUPPORT_VERSION = 'reviewed-static-triangulation-v1'
MIN_STATIC_PIXELS_FOR_ADMISSION = 8


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def inventory_digest(reference):
    return digest({k: v for k, v in reference.items() if k != 'inventory_sha256'})


def checked_file(root, record):
    root = Path(root).resolve(); rel = Path(record['path'])
    path = root/rel
    if (rel.is_absolute() or '..' in rel.parts or not path.is_file()
            or any(p.is_symlink() for p in (path, *path.parents) if p != root and p.is_relative_to(root))):
        raise ValueError('Missing or unsafe scene appearance evidence')
    if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('Scene appearance evidence hash mismatch')
    return path


def reviewed_road_neighborhood(reference, cell, root, *, polygon=None):
    """Select only already-reviewed road foreground in the same photograph."""
    from scipy.ndimage import distance_transform_edt
    foreground = np.asarray(Image.open(checked_file(root, cell['foreground'])).convert('L')) > 0
    road = np.zeros_like(foreground)
    for other in reference['cells']:
        if (other.get('category') == '18' and other['camera_id'] == cell['camera_id']
                and other['review']['status'] == 'accepted'):
            road |= np.asarray(Image.open(checked_file(root, other['foreground'])).convert('L')) > 0
    distance = distance_transform_edt(~foreground)
    result = road & (distance >= 3) & (distance <= 40)
    if polygon is not None:
        from .supported_context_rgb import polygon_mask
        result &= polygon_mask(polygon, foreground.shape[1], foreground.shape[0], 3)
    return result


def lane_contrast_score(truth, prediction, foreground, road, ownership):
    """Relative photographic contrast, with explicit companion-road coverage.

    Inputs are RGB bytes and fixed reviewed masks. Uniform predictions receive
    1/16 contrast credit regardless of their brightness. No unreviewed pixels
    enter either mean; this does not claim a complete lane segmentation.
    """
    if foreground.sum() < 8 or road.sum() < 8 or (foreground & road).any():
        raise ValueError('Lane contrast needs disjoint reviewed lane and road support')
    target = np.asarray(truth, dtype=float)/255.
    predicted = np.asarray(prediction, dtype=float)/255.
    contrast = target[foreground].mean(0)-target[road].mean(0)
    magnitude = float(np.linalg.norm(contrast))
    if not np.isfinite(magnitude) or magnitude < .1:
        raise ValueError('Insufficient photographed lane-road contrast')
    delta = predicted[foreground].mean(0)-predicted[road].mean(0)
    error = float(np.linalg.norm(delta-contrast)/magnitude)
    credit = float(2.**(-(error/.5)**2))
    coverage = float(np.asarray(ownership, bool)[road].mean())
    return dict(contrast_credit=credit, road_coverage=coverage,
                contrast_multiplier=credit*coverage, relative_contrast_error=error,
                reference_contrast=contrast.tolist(), predicted_contrast=delta.tolist(),
                road_pixels=int(road.sum()))


def local_ground_support(pool, records, anchors, camera, bounds, spatial_cell, actor_count):
    """Interpolate a small measured ground patch; never extrapolate or infer visibility.

Photographic polygon review is required separately. Triangles span at most
0.5 m, remain in one 5 m region, and fit a locally planar measured surface.
The resulting image pixels are photographic evidence, not independent LiDAR
returns. Fixed limits cannot be relaxed by a reference author.
"""
    from scipy.spatial import Delaunay, QhullError
    from scipy.ndimage import binary_erosion
    from caesrbench.tasks.d2_common.evaluation import project
    indices = np.asarray(records)
    if (indices.ndim != 1 or indices.dtype.kind not in 'iu' or len(indices) < 12
            or len(np.unique(indices)) != len(indices) or indices.min() < 0
            or indices.max() >= len(pool['points_world_m'])):
        raise ValueError('Invalid local ground surface records')
    points = pool['points_world_m'][indices]
    lo, hi = (np.asarray(bounds[k]) for k in ('min', 'max'))
    if (not np.isfinite(points).all() or not np.all((points >= lo) & (points <= hi))
            or not np.all(np.isin(pool['semantic_class'][indices], [18, 19, 20]))
            or not np.all(pool['target_index'][indices] == actor_count)
            or not np.all(np.floor((points[:, :2]-lo[:2])/5) == spatial_cell)
            or not np.all(points[:, :2] >= anchors[:, :2].min(0)-.3)
            or not np.all(points[:, :2] <= anchors[:, :2].max(0)+.3)):
        raise ValueError('Local ground support differs from measured in-region neighborhood')
    design = np.column_stack([points[:, :2], np.ones(len(points))])
    plane, _, rank, _ = np.linalg.lstsq(design, points[:, 2], rcond=None)
    residual = points[:, 2]-design@plane
    if (rank != 3 or np.linalg.norm(plane[:2]) > .1
            or np.sqrt(np.mean(residual**2)) > .015 or np.max(np.abs(residual)) > .04):
        raise ValueError('Local ground support is not a corroborated planar surface')
    try:
        triangles = Delaunay(points[:, :2]).simplices
    except QhullError as error:
        raise ValueError('Degenerate local ground support') from error
    xy, depth = project(points, camera)
    mask = Image.new('L', (camera['width'], camera['height']))
    draw = ImageDraw.Draw(mask)
    used = 0
    for triangle in triangles:
        vertices = points[triangle]
        edges = np.linalg.norm(vertices-np.roll(vertices, 1, axis=0), axis=1)
        if np.max(edges) <= .5 and np.all(depth[triangle] > 0):
            draw.polygon([tuple(p) for p in xy[triangle]], fill=255)
            used += 1
    # Exclude the interpolation boundary as well as the reviewed photo boundary.
    support = binary_erosion(np.asarray(mask) > 0, iterations=3)
    if not support.any():
        raise ValueError('Local ground support has no interior pixels')
    return support, dict(source_points=len(points), triangles=used,
        plane=plane.tolist(), residual_rms_m=float(np.sqrt(np.mean(residual**2))),
        residual_max_m=float(np.max(np.abs(residual))))


def triangulated_static_support(evidence, root, camera, bounds):
    """Bind a photographed static patch to reviewed multi-view correspondences.

The small projected convex hull is eroded by three pixels. All triangulated
landmarks, including a fixed +/-3 pixel sensitivity grid, must stay in bounds.
This checks the supplied observations; photographic correspondence/visibility
review remains necessary and is never inferred from triangulation alone.
"""
    from itertools import product
    from scipy.spatial import ConvexHull, QhullError
    from scipy.ndimage import binary_erosion
    from caesrbench.domains.camera_projection import unproject
    from caesrbench.tasks.d2_common.evaluation import project
    views = json.loads(checked_file(root, evidence['source_views']).read_text())
    for view in views.values():
        with Image.open(checked_file(root, view['image'])) as photo:
            if photo.size != (view['camera']['width'], view['camera']['height']):
                raise ValueError('Triangulation photo and camera dimensions differ')
    lo, hi = (np.asarray(bounds[k]) for k in ('min', 'max'))
    points = []; diagnostics = []
    landmarks = evidence['landmarks']
    if not 3 <= len(landmarks) <= 32:
        raise ValueError('Static patch needs 3 to 32 reviewed landmarks')
    for landmark in landmarks:
        observations = landmark['observations']
        if len(observations) != 2 or observations[0]['camera_id'] == observations[1]['camera_id']:
            raise ValueError('Static triangulation requires two distinct recorded views')
        cameras = [views[o['camera_id']]['camera'] for o in observations]
        transforms = [np.asarray(c['world_from_camera']) for c in cameras]
        origins = np.array([t[:3, 3] for t in transforms])
        pixels = np.asarray([o['xy'] for o in observations], dtype=float)
        if pixels.shape != (2, 2) or not np.isfinite(pixels).all() or np.linalg.norm(origins[0]-origins[1]) < 1.:
            raise ValueError('Insufficient static triangulation baseline or invalid observations')
        if any(not (0 <= xy[0] < c['width'] and 0 <= xy[1] < c['height']) for c, xy in zip(cameras, pixels)):
            raise ValueError('Static correspondence lies outside its photograph')
        def triangulate(offset):
            directions = []
            for c, t, xy in zip(cameras, transforms, pixels+offset):
                x, y = unproject(c, *xy)
                direction = t[:3, :3]@np.array([x, y, 1.])
                directions.append(direction/np.linalg.norm(direction))
            matrices = np.array([np.eye(3)-np.outer(d, d) for d in directions])
            if np.linalg.cond(matrices.sum(0)) > 1e5:
                raise ValueError('Ill-conditioned static triangulation')
            return np.linalg.solve(matrices.sum(0), np.einsum('nij,nj->i', matrices, origins))
        point = triangulate(np.zeros((2, 2)))
        errors = []
        for c, xy in zip(cameras, pixels):
            projected, depth = project(point[None], c)
            errors.append(float(np.linalg.norm(projected[0]-xy)))
            if depth[0] <= 0 or errors[-1] > 3.:
                raise ValueError('Static correspondence reprojection mismatch')
        samples = np.array([triangulate(np.array(delta).reshape(2, 2))
                            for delta in product([-3., 0., 3.], repeat=4)])
        if not np.isfinite(samples).all() or not np.all((samples >= lo) & (samples <= hi)):
            raise ValueError('Static triangulation uncertainty crosses the region bounds')
        points.append(point)
        diagnostics.append(dict(world_m=point.tolist(), sensitivity_min_m=samples.min(0).tolist(),
                                sensitivity_max_m=samples.max(0).tolist(), reprojection_errors_px=errors))
    xy, depth = project(np.asarray(points), camera)
    if not np.all(depth > 0):
        raise ValueError('Static patch is behind its scoring camera')
    try:
        hull = ConvexHull(xy).vertices
    except QhullError as error:
        raise ValueError('Static patch has degenerate projected support') from error
    mask = Image.new('L', (camera['width'], camera['height']))
    ImageDraw.Draw(mask).polygon([tuple(p) for p in xy[hull]], fill=255)
    support = binary_erosion(np.asarray(mask) > 0, iterations=3)
    if not support.any():
        raise ValueError('Static patch has no supported interior')
    return support, diagnostics


def validate_reference(reference, root, *, contract, observations):
    if reference.get('version') not in (VERSION, SURFACE_VERSION, CONTRAST_VERSION) or reference.get('inventory_sha256') != inventory_digest(reference):
        raise ValueError('Scene appearance inventory is not frozen or has changed')
    if (reference.get('task_id') != 'D2.5' or contract['task_id'] != 'D2.5'
            or reference['region_bounds'] != contract['reconstruction']['context_bounds']
            or reference['public_observations_sha256'] != digest(observations)):
        raise ValueError('Scene reference differs from public scope or observation schedule')
    expected = {t['target_id'] for t in contract['targets']}
    if set(reference['actors']) != expected or len(reference['actors']) != len(expected):
        raise ValueError('Appearance inventory must cover every declared actor')
    if not reference['static_regions'] or any(not regions or len(set(regions)) != len(regions)
                                               for regions in reference['static_regions'].values()):
        raise ValueError('Static categories require distinct fixed spatial regions')
    source = json.loads(checked_file(root, reference['recorded_views']).read_text())
    streams = {o['stream_id'] for o in observations}
    public_keys = {(o['stream_id'], o['time']) for o in observations}
    public_hashes = {o['sha256'] for o in observations}
    ids, supported_actors, supported_static = set(), set(), set()
    pending = []; views = {}; identities = set()
    negative_static = {}; static_foreground_pixels = {}
    for cell in reference['cells']:
        if cell['kind'] == 'dynamic' and cell['review']['status'] == 'accepted':
            fg, support = [np.asarray(Image.open(checked_file(root, cell[k])).convert('L')) > 0
                           for k in ('foreground', 'support')]
            if fg.shape != support.shape:
                raise ValueError('Dynamic foreground/support dimensions differ')
            cid = cell['camera_id']
            negative_static[cid] = negative_static.get(cid, np.zeros_like(fg)) | (fg & support)
    for cell in reference['cells']:
        if not cell['id'] or cell['id'] in ids:
            raise ValueError('Duplicate scene appearance obligation')
        ids.add(cell['id'])
        cid = cell['camera_id']; view = source[cid]; camera = view['camera']
        if camera.get('id', cid) != cid:
            raise ValueError('Recorded camera identity mismatch')
        if (camera['stream_id'] not in streams or (camera['stream_id'], camera['time']) in public_keys
                or view['image']['sha256'] in public_hashes
                or not contract['interval'][0] <= camera['time'] <= contract['interval'][1]):
            raise ValueError('Scene appearance must use withheld times of existing camera streams')
        if cell['kind'] == 'dynamic':
            if cell['actor_id'] not in expected:
                raise ValueError('Unknown scene appearance actor')
            group = cell['actor_id']; supported_actors.add(group)
        elif cell['kind'] == 'static':
            group = (cell['category'], cell['region_id'])
            if group[1] not in reference['static_regions'].get(group[0], []):
                raise ValueError('Unknown static category or region')
            supported_static.add(group)
            # Bind static provenance (nominal sensor sample IDs, reviewed bounds
            # and visibility decisions) separately from its RGB/support masks.
            evidence = json.loads(checked_file(root, cell['in_region_evidence']).read_text())
            if evidence.get('kind') == TRIANGULATED_SUPPORT_VERSION:
                if (reference['version'] not in (SURFACE_VERSION, CONTRAST_VERSION)
                        or evidence.get('region_bounds') != reference['region_bounds']):
                    raise ValueError('Triangulated static evidence requires its explicit version and scope')
                candidate, _ = triangulated_static_support(evidence, root, camera, reference['region_bounds'])
            else:
                if evidence.get('region_bounds') != reference['region_bounds'] or not evidence.get('source_records'):
                    raise ValueError('Static region lacks in-bounds source evidence')
                with np.load(checked_file(root, evidence['source_pool']), allow_pickle=False) as pool:
                    indices = np.asarray(evidence['source_records'])
                    if (indices.dtype.kind not in 'iu' or indices.ndim != 1 or len(np.unique(indices)) != len(indices)
                            or indices.min() < 0 or indices.max() >= len(pool['points_world_m'])):
                        raise ValueError('Invalid static nominal source indices')
                    points = pool['points_world_m'][indices]
                    lo, hi = (np.asarray(reference['region_bounds'][k]) for k in ('min', 'max'))
                    if (not np.isfinite(points).all() or not np.all((points >= lo) & (points <= hi))
                            or not np.all(pool['semantic_class'][indices] == int(cell['category']))
                            or not np.all(pool['target_index'][indices] == len(reference['actors']))):
                        raise ValueError('Static source points differ from category or in-region scope')
                from caesrbench.tasks.d2_common.evaluation import project
                xy, depth = project(points, camera)
                pixels = np.floor(xy+.5).astype(int)
                keep = (depth > 0) & (pixels[:, 0] >= 0) & (pixels[:, 0] < camera['width']) & (pixels[:, 1] >= 0) & (pixels[:, 1] < camera['height'])
                candidate = np.zeros((camera['height'], camera['width']), bool)
                candidate[pixels[keep, 1], pixels[keep, 0]] = True
                if 'surface_support' in evidence:
                    surface = evidence['surface_support']
                    if (reference['version'] not in (SURFACE_VERSION, CONTRAST_VERSION)
                            or surface.get('version') != GROUND_SUPPORT_VERSION):
                        raise ValueError('Local ground evidence requires its explicit reference version')
                    with np.load(checked_file(root, evidence['source_pool']), allow_pickle=False) as pool:
                        candidate, _ = local_ground_support(pool, surface['source_records'], points, camera,
                            reference['region_bounds'], evidence['spatial_cell_5m'], len(reference['actors']))
        else:
            raise ValueError('Unknown appearance obligation kind')
        identity = cell['kind'], group, cid
        if identity in identities:
            raise ValueError('Duplicate object/region camera-time observation')
        identities.add(identity)
        image = checked_file(root, view['image'])
        with Image.open(image) as photo:
            size = photo.size
        if size != (camera['width'], camera['height']):
            raise ValueError('Recorded camera and photograph dimensions differ')
        if cell['review']['status'] not in ('accepted', 'pending', 'rejected'):
            raise ValueError('Unknown scene region review status')
        if cell['review']['status'] != 'accepted':
            if cell.get('foreground') is not None or cell.get('support') is not None:
                raise ValueError('Unverified regions cannot carry scoring masks')
            pending.append(cell['id']); continue
        if not cell['review'].get('reviewer') or not cell['review'].get('evidence'):
            raise ValueError('Accepted regions require traceable verification')
        checked_file(root, cell['review']['evidence'])
        masks = []
        for key in ('foreground', 'support'):
            with Image.open(checked_file(root, cell[key])) as mask:
                if mask.size != size:
                    raise ValueError('Scene reference mask dimensions differ')
                masks.append(np.asarray(mask.convert('L')) > 0)
        if not (masks[0] & masks[1]).any():
            raise ValueError('Accepted region has no supported foreground')
        needs_contrast = reference['version'] == CONTRAST_VERSION and cell.get('category') == '19'
        if bool(cell.get('contrast')) != needs_contrast:
            raise ValueError('Lane contrast support must match its explicit reference version and category')
        if needs_contrast:
            road = np.asarray(Image.open(checked_file(root, cell['contrast']['road'])).convert('L')) > 0
            review = json.loads(checked_file(root, cell['contrast']['review']).read_text())
            if (review.get('status') != 'accepted' or not review.get('reviewer')
                    or not review.get('reviewed_at') or not review.get('road_polygon')
                    or review.get('uncertainty_px') != 3
                    or review.get('lane_road_contrast_confirmed') is not True):
                raise ValueError('Lane-road contrast requires explicit photographic review')
            if road.shape != masks[0].shape or not np.array_equal(road,
                    reviewed_road_neighborhood(reference, cell, root, polygon=review['road_polygon'])):
                raise ValueError('Lane contrast companion differs from reviewed local road evidence')
            truth = np.asarray(Image.open(image).convert('RGB'))
            lane_contrast_score(truth, truth, masks[0], road, np.ones_like(road))
        if cell['kind'] == 'static':
            static_foreground_pixels[cell['id']] = int((masks[0] & masks[1]).sum())
            review = json.loads(checked_file(root, cell['review']['evidence']).read_text())
            if 'surface_support' in evidence and review.get('dense_surface_visibility_confirmed') is not True:
                raise ValueError('Dense ground pixels require explicit photographic surface review')
            if (evidence.get('kind') == TRIANGULATED_SUPPORT_VERSION
                    and (review.get('static_correspondences_confirmed') is not True
                         or review.get('dense_surface_visibility_confirmed') is not True)):
                raise ValueError('Triangulated static pixels require correspondence and visibility review')
            from .supported_context_rgb import polygon_mask
            polygon = polygon_mask(review['polygon'], camera['width'], camera['height'], review['uncertainty_px'])
            negative = negative_static.get(cid, np.zeros_like(candidate))
            if review.get('negative_polygons'):
                if (evidence.get('kind') != TRIANGULATED_SUPPORT_VERSION
                        or review.get('visible_empty_region_confirmed') is not True):
                    raise ValueError('Static negative polygons require explicit empty-region review')
                negative = negative.copy()
                for vertices in review['negative_polygons']:
                    negative |= polygon_mask(vertices, camera['width'], camera['height'], review['uncertainty_px'])
            if (review.get('visible_static_confirmed') is not True
                    or not np.array_equal(masks[0], candidate & polygon & ~negative)
                    or not np.array_equal(masks[1], masks[0] | negative)):
                raise ValueError('Static foreground/support differs from verified nominal pixels and reviewed negative support')
        views[cid] = view
    required_static = {(category, region) for category, regions in reference['static_regions'].items() for region in regions}
    missing = sorted(expected-supported_actors) + [f'{c}/{r}' for c, r in sorted(required_static-supported_static)]
    if not ids:
        raise ValueError('Empty scene appearance inventory')
    occlusion_pixels = 0
    for occlusion in reference.get('occlusions', []):
        if (len(occlusion['actors']) != 2 or len(set(occlusion['actors'])) != 2
                or not set(occlusion['actors']) <= expected or occlusion['front_actor'] not in occlusion['actors']):
            raise ValueError('Invalid frozen scene occlusion identities')
        mask = np.asarray(Image.open(checked_file(root, occlusion['support'])).convert('L')) > 0
        if not mask.any():
            raise ValueError('Empty frozen occlusion region')
        for actor in occlusion['actors']:
            cell = next((c for c in reference['cells'] if c['kind'] == 'dynamic'
                         and c['actor_id'] == actor and c['camera_id'] == occlusion['camera_id']), None)
            if cell is None or cell['review']['status'] != 'accepted':
                raise ValueError('Occlusion region lacks accepted actor appearance support')
            support = np.asarray(Image.open(checked_file(root, cell['support'])).convert('L')) > 0
            if support.shape != mask.shape or np.any(mask & ~support):
                raise ValueError('Appearance support must include reviewed occlusion regions')
        occlusion_pixels += int(mask.sum())
    return dict(complete=not pending and not missing, pending_cells=pending, missing_groups=missing,
                required_cells=len(ids), views=views, inventory_sha256=reference['inventory_sha256'],
                static_foreground_pixels=static_foreground_pixels,
                occlusion_regions=len(reference.get('occlusions', [])), occlusion_supported_pixels=occlusion_pixels)


def aggregate_records(records, reference, *, dynamic_weight=.5):
    """Equal observations/actor; equal observations/region/category for statics."""
    if not math.isfinite(dynamic_weight) or not 0 < dynamic_weight < 1:
        raise ValueError('Both dynamic and static appearance require positive weight')
    rows = {r['id']: r for r in records}
    if len(rows) != len(records) or set(rows) != {c['id'] for c in reference['cells']}:
        raise ValueError('Every frozen obligation requires exactly one prediction result')
    dynamic = defaultdict(list); static = defaultdict(lambda: defaultdict(list))
    for cell in reference['cells']:
        value = rows[cell['id']]['score']
        if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('Invalid scene appearance score')
        if cell['kind'] == 'dynamic':
            dynamic[cell['actor_id']].append(value)
        else:
            static[cell['category']][cell['region_id']].append(value)
    if set(dynamic) != set(reference['actors']) or set(static) != set(reference['static_regions']):
        raise ValueError('Missing fixed appearance group')
    mean = lambda values: math.fsum(values)/len(values)
    actor_scores = {actor: mean(values) for actor, values in dynamic.items()}
    region_scores = {}
    for category, regions in reference['static_regions'].items():
        if set(static[category]) != set(regions):
            raise ValueError('Missing fixed static region')
        region_scores[category] = {region: mean(static[category][region]) for region in regions}
    category_scores = {category: mean(list(regions.values())) for category, regions in region_scores.items()}
    dynamic_score, static_score = mean(list(actor_scores.values())), mean(list(category_scores.values()))
    return dict(available=True, score=dynamic_weight*dynamic_score+(1-dynamic_weight)*static_score,
        dynamic_score=dynamic_score, static_score=static_score, dynamic_weight=dynamic_weight,
        actor_scores=actor_scores, region_scores=region_scores, category_scores=category_scores,
        records=records, required_cells=len(reference['cells']))


def scene_ownership(state, assets, contract, camera):
    """Measure actor and context ownership together, preserving raster order.

    Context is appended after actors, exactly as in both legacy mask passes.
    Keeping its label exposes the already-computed static mask without a second
    full rasterization or a deep copy of the evaluated scene.
    """
    shape = (camera['height'], camera['width'])
    context = contract.get('context')
    if not context:
        return instance_masks(state, assets, contract, camera), np.zeros(shape, bool)
    if INTERNAL_CONTEXT in assets or INTERNAL_CONTEXT in state['targets']:
        raise ValueError('Reserved context ownership identity')
    augmented_assets = {**assets, INTERNAL_CONTEXT: {'scene': context}}
    augmented_state = {'targets': {**state['targets'], INTERNAL_CONTEXT: {
        'vertices': [v for mesh in context['meshes'] for v in mesh['vertices']]}}}
    augmented_contract = {**contract, 'context': None, 'targets': [*contract['targets'],
        {'target_id': INTERNAL_CONTEXT, 'asset_id': INTERNAL_CONTEXT}]}
    masks = instance_masks(augmented_state, augmented_assets, augmented_contract, camera)
    static = masks.pop(INTERNAL_CONTEXT, np.zeros(shape, bool))
    return masks, static


def evaluate_appearance(capture, assets, contract, reference, *, root, observations, scoring,
                        renderer=render_states, reference_contract=None):
    coverage = validate_reference(reference, root, contract=reference_contract or contract, observations=observations)
    if not coverage['complete']:
        return dict(available=False, score=None, coverage={k: v for k, v in coverage.items() if k != 'views'},
                    reason='Incomplete frozen scene appearance support; weights are not redistributed')
    rows = []
    for cid, view in coverage['views'].items():
        # Native recorded camera maps may bind identity only through their key.
        # The renderer requires an explicit id, without altering frozen evidence.
        camera = dict(view['camera'], id=cid)
        state = evaluate_animation(capture, assets, camera['time'])
        rgb = renderer([dict(state=state, context=contract.get('context'), camera=camera,
                             width=camera['width'], height=camera['height'])],
                       settings=scoring['render_settings'], blender=scoring.get('blender'),
                       timeout=scoring.get('render_timeout_s', 1200))[0]
        predictions, static = scene_ownership(state, assets, contract, camera)
        truth = np.asarray(Image.open(checked_file(root, view['image'])).convert('RGB'))
        for cell in (c for c in reference['cells'] if c['camera_id'] == cid):
            foreground, support = [np.asarray(Image.open(checked_file(root, cell[k])).convert('L')) > 0
                                   for k in ('foreground', 'support')]
            prediction = predictions.get(cell['actor_id'], np.zeros_like(support)) if cell['kind'] == 'dynamic' else static
            score = supported_pixel_score(truth, rgb, foreground, support, prediction,
                rgb_scale=scoring['scales']['rgb'], rgb_aggregation='mean-pixel-credit')
            if cell.get('contrast'):
                road = np.asarray(Image.open(checked_file(root, cell['contrast']['road'])).convert('L')) > 0
                contrast = lane_contrast_score(truth, rgb, foreground, road, prediction)
                score.update(appearance_before_contrast=score['score'], **contrast)
                score['score'] *= contrast['contrast_multiplier']
            rows.append(dict(id=cell['id'], camera_id=cid, time=camera['time'], kind=cell['kind'],
                missing_pixels=int((foreground & support & ~prediction).sum()),
                overcoverage_pixels=int((~foreground & support & prediction).sum()),
                predicted_foreground_coverage=float((foreground & support & prediction).sum()/(foreground & support).sum()),
                **score))
    result = aggregate_records(rows, reference)
    result.update(renderer='blender-cycles-v1', render_settings=scoring['render_settings'],
        coverage={k: v for k, v in coverage.items() if k != 'views'},
        claim='Verified visible scene regions only; no complete hidden-surface ground truth')
    return result
