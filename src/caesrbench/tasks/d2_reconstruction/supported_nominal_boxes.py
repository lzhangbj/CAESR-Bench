"""D2.5 nominal native-box agreement from evaluated triangle geometry.

The box adapter is invariant to SDK root/origin conventions. Native annotations
are nominal recorded boxes, not certified physical poses or surface truth.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from caesrbench.domains.animation_capture import canonical_bytes
from caesrbench.domains.animated_scene import evaluate_animation
from .evaluation import credit
from .supported_motion_diagnostics import _bindings, _file
from .supported_nominal_lidar import validate_nominal_lidar_reference

VERSION = 'd2-nominal-native-box-reference-v1'
REPLAY_VERSION = 'd2-nominal-native-box-reference-v2'
REPLAY_POLICY = dict(absolute_tolerance=1e-10, relative_tolerance=0.,
                    fields=['region_from_ego', 'center_region_m'],
                    meaning='floating-point replay only; no physical measurement deadband')


def replay_rows_match(recorded, replayed):
    """Allow only BLAS roundoff in derived transforms/centers, never annotations."""
    if type(recorded) is not list or len(recorded) != len(replayed):
        return False
    derived = {'region_from_ego': (4, 4), 'center_region_m': (3,)}
    for first, second in zip(recorded, replayed):
        if type(first) is not dict or set(first) != set(second):
            return False
        for key in second:
            if key not in derived:
                if first[key] != second[key]:
                    return False
                continue
            try:
                a, b = np.asarray(first[key], float), np.asarray(second[key], float)
            except (TypeError, ValueError):
                return False
            if (a.shape != derived[key] or b.shape != derived[key]
                    or not np.isfinite(a).all() or not np.isfinite(b).all()
                    or np.max(np.abs(a-b)) > 1e-10):
                return False
    return True
RESULT_VERSION = 'd2-nominal-native-box-score-v1'
ADAPTER = {
    'version': 'native-ego-minimum-area-upright-box-v1',
    'vertices': 'unique evaluated vertices referenced by target triangles; unused vertices excluded',
    'xy': 'convex hull; enclosing rectangles aligned with hull edges',
    'z': 'referenced vertex minimum and maximum',
    'tie_break': 'smallest angle modulo pi/2 in recorded ego axes',
    'area_relative_tolerance': 1e-12,
    'area_absolute_tolerance_m2': 1e-12,
    'angle_wrap_tolerance_rad': 1e-12,
    'minimum_extent_m': 1e-9,
    'minimum_volume_m3': 1e-12,
    'near_square_relative_tolerance': 1e-6,
    'velocity_scale_m_s': .2,
    'nominal_deadband_m_s': 0.,
}
K = 'key.frame_timestamp_micros'
TRACK = 'key.laser_object_id'
BOX = '[LiDARBoxComponent].box.'
POSE = '[VehiclePoseComponent].world_from_vehicle.transform'


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _matrix(value):
    a = np.asarray(value, dtype=float)
    if (a.shape != (4, 4) or not np.isfinite(a).all() or
            not np.allclose(a[3], [0, 0, 0, 1], atol=1e-10, rtol=0) or
            not np.allclose(a[:3, :3].T @ a[:3, :3], np.eye(3), atol=1e-8, rtol=0) or
            not math.isclose(float(np.linalg.det(a[:3, :3])), 1., abs_tol=1e-8)):
        raise ValueError('Finite rigid coordinate transform required')
    return a


def transform_points(points, matrix):
    matrix = _matrix(matrix)
    return np.asarray(points, float) @ matrix[:3, :3].T + matrix[:3, 3]


def _hull(points):
    """Monotone convex hull; duplicate/interior samples cannot change extents."""
    points = sorted(set(map(tuple, np.asarray(points, float))))
    if len(points) < 3:
        raise ValueError('Degenerate XY footprint')
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    sides = []
    for sequence in (points, reversed(points)):
        side = []
        for p in sequence:
            while len(side) >= 2 and cross(side[-2], side[-1], p) <= 0:
                side.pop()
            side.append(p)
        sides.append(side[:-1])
    hull = np.asarray(sides[0]+sides[1], float)
    if len(hull) < 3:
        raise ValueError('Degenerate XY footprint')
    return hull


def upright_box(points):
    """Minimum enclosing ego-upright box with frozen equal-area tie handling."""
    points = np.asarray(points, float)
    if points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.isfinite(points).all():
        raise ValueError('Finite nonempty 3D vertices required')
    # Centering improves precision without aligning to any reference actor box.
    origin = (points.min(axis=0)+points.max(axis=0))/2
    local = np.unique(points-origin, axis=0)
    hull = _hull(local[:, :2])
    candidates = []
    for edge in np.roll(hull, -1, axis=0)-hull:
        angle = float(np.arctan2(edge[1], edge[0]) % (np.pi/2))
        if min(angle, np.pi/2-angle) <= ADAPTER['angle_wrap_tolerance_rad']:
            angle = 0.
        c, s = np.cos(angle), np.sin(angle)
        basis = np.asarray([[c, -s], [s, c]])
        projected = hull @ basis
        lo, hi = projected.min(axis=0), projected.max(axis=0)
        candidates.append((float(np.prod(hi-lo)), angle, lo, hi, basis))
    smallest = min(c[0] for c in candidates)
    tol = max(ADAPTER['area_absolute_tolerance_m2'], ADAPTER['area_relative_tolerance']*smallest)
    tied = [r for r in candidates if r[0] <= smallest+tol]
    area, angle, lo, hi, basis = min(tied, key=lambda r: (r[1], r[0]))
    zlo, zhi = float(local[:, 2].min()), float(local[:, 2].max())
    dimensions = np.r_[hi-lo, zhi-zlo]
    if (dimensions <= ADAPTER['minimum_extent_m']).any() or np.prod(dimensions) <= ADAPTER['minimum_volume_m3']:
        raise ValueError('Zero-volume or degenerate target geometry')
    center = np.r_[((lo+hi)/2) @ basis.T, (zlo+zhi)/2]+origin
    return dict(center=center.tolist(), size=dimensions.tolist(), heading=angle,
                diagnostics=dict(near_square=bool(abs(dimensions[0]-dimensions[1])/max(dimensions[:2]) <= ADAPTER['near_square_relative_tolerance']),
                    distinct_tied_angles=len(set(round(r[1], 12) for r in tied)), minimum_xy_area_m2=smallest,
                    chosen_xy_area_m2=area, referenced_unique_vertices=len(local)))


def box_from_scene(scene, ego_from_region):
    if not scene or not scene.get('meshes'):
        raise ValueError('Missing target geometry')
    points = []
    for mesh in scene['meshes']:
        vertices = np.asarray(mesh['vertices'], float)
        triangles = np.asarray(mesh['triangles'])
        if triangles.size == 0:
            continue
        if triangles.ndim != 2 or triangles.shape[1] != 3 or triangles.dtype.kind not in 'iu':
            raise ValueError('Triangle index matrix required')
        indices = np.unique(triangles)
        if len(indices) and (indices.min() < 0 or indices.max() >= len(vertices)):
            raise ValueError('Invalid referenced vertex index')
        points.append(vertices[indices])
    if not points:
        raise ValueError('No referenced triangles')
    return upright_box(transform_points(np.concatenate(points), ego_from_region))


def _corners(box):
    center = np.asarray(box['center'], float)
    size = np.asarray(box['size'], float)
    angle = float(box['heading'])
    if center.shape != (3,) or size.shape != (3,) or not np.isfinite(np.r_[center, size, angle]).all() or (size <= 0).any():
        raise ValueError('Finite positive native box required')
    c, s = np.cos(angle), np.sin(angle)
    return np.asarray([[-1,-1],[1,-1],[1,1],[-1,1]])*size[:2]/2 @ np.asarray([[c,s],[-s,c]])+center[:2]


def box_iou(a, b):
    """Analytic upright 3D IoU; no fitted prediction/reference alignment."""
    polygon = list(_corners(a))
    clip = _corners(b)
    cross = lambda u, v: float(u[0]*v[1]-u[1]*v[0])
    for p, q in zip(clip, np.roll(clip, -1, axis=0)):
        if not polygon:
            return 0.
        output = []
        previous = polygon[-1]
        dprev = cross(q-p, previous-p)
        for current in polygon:
            dcurrent = cross(q-p, current-p)
            prev_in, current_in = dprev >= 0, dcurrent >= 0
            if current_in != prev_in:
                output.append(previous+(current-previous)*(dprev/(dprev-dcurrent)))
            if current_in:
                output.append(current)
            previous, dprev = current, dcurrent
        polygon = output
    if len(polygon) < 3:
        return 0.
    polygon = np.asarray(polygon)
    polygon -= polygon[0].copy()
    area = abs(float(np.sum(polygon[:,0]*np.roll(polygon[:,1],-1)-polygon[:,1]*np.roll(polygon[:,0],-1))))/2
    z_overlap = max(0., min(a['center'][2]+a['size'][2]/2,b['center'][2]+b['size'][2]/2)-max(a['center'][2]-a['size'][2]/2,b['center'][2]-b['size'][2]/2))
    intersection = area*z_overlap
    union = float(np.prod(a['size'])+np.prod(b['size'])-intersection)
    return float(np.clip(intersection/union, 0, 1)) if union > 0 else 0.


def native_records(lidar, source_case, preprocessing, native):
    """Replay only corroborated actor/scan cells, never all native track boxes."""
    tracks = {f'v{i}': r['track_id'] for i, r in enumerate(source_case['provenance']['actor_census'])}
    if set(tracks) != set(lidar['target_weights']):
        raise ValueError('Native track census differs from target inventory')
    boxes = {(r[K], r[TRACK]): r for r in native['boxes']}
    poses = {r[K]: r for r in native['poses']}
    if len(boxes) != len(native['boxes']) or len(poses) != len(native['poses']):
        raise ValueError('Duplicate native records')
    world_from_region = _matrix(preprocessing['world_from_region'])
    origin = preprocessing['time_origin_epoch_seconds']
    if origin != lidar['time_origin_epoch_seconds']:
        raise ValueError('Nominal origin differs from retained LiDAR')
    cells = sorted({(r['target_id'], r['timestamp_micros']) for r in lidar['records'] if r['target_id'] != '__context__'})
    rows = []
    for target, timestamp in cells:
        native_box = boxes[timestamp, tracks[target]]
        world_from_ego = _matrix(np.asarray(poses[timestamp][POSE]).reshape(4,4))
        region_from_ego = np.linalg.inv(world_from_region) @ world_from_ego
        box = dict(center=[native_box[BOX+'center.'+a] for a in 'xyz'],
                   size=[native_box[BOX+'size.'+a] for a in 'xyz'],heading=native_box[BOX+'heading'])
        _corners(box)
        rows.append(dict(id=f'{target}:{timestamp}',target_id=target,native_track_id=tracks[target],
                         timestamp_micros=timestamp,time=timestamp/1e6-origin,box=box,
                         region_from_ego=region_from_ego.tolist(),
                         center_region_m=transform_points([box['center']],region_from_ego)[0].tolist()))
    pairs = []
    for target in sorted(tracks):
        own = [r for r in rows if r['target_id'] == target]
        for a, b in zip(own, own[1:]):
            pairs.append(dict(id=f'{a["id"]}->{b["id"]}',target_id=target,start=a['id'],end=b['id'],dt_s=b['time']-a['time']))
    return rows, pairs


def validate_nominal_box_reference(reference, evidence_root, *, case_sha256):
    root = Path(evidence_root)
    if reference.get('version') not in (VERSION, REPLAY_VERSION) or reference.get('task_id') != 'D2.5' or reference.get('case_sha256') != case_sha256:
        raise ValueError('Nominal box task/version/case mismatch')
    if reference.get('adapter') != ADAPTER:
        raise ValueError('Nominal box adapter policy mismatch')
    if reference['version'] == REPLAY_VERSION and reference.get('arithmetic_replay') != REPLAY_POLICY:
        raise ValueError('Nominal box arithmetic replay policy mismatch')
    files = {k: _file(root, r) for k, r in reference['provenance'].items()}
    required = {'lidar_reference','source_case','preprocessing','native_rows','native_box_parquet','native_pose_parquet','extraction_receipt','producer','adapter'}
    if set(files) != required:
        raise ValueError('Incomplete native box provenance')
    read = lambda name: json.loads(files[name].read_text())
    lidar, source, preprocessing, native, receipt = (read(k) for k in ['lidar_reference','source_case','preprocessing','native_rows','extraction_receipt'])
    if reference['provenance']['source_case']['sha256'] != case_sha256:
        raise ValueError('Native source case identity mismatch')
    validate_nominal_lidar_reference(lidar, files['lidar_reference'].parent, case_sha256=case_sha256)
    # Native extraction is producer-verified against these original parquet bytes;
    # runtime replays the frozen JSON without introducing pyarrow into judging.
    source_rays = json.loads(_file(files['lidar_reference'].parent, lidar['provenance']['source_rays']).read_text())
    source_hashes = {Path(r['path']).parent.name: r['sha256'] for r in source_rays['native_sources']}
    for native_name, evidence in [('lidar_box','native_box_parquet'),('vehicle_pose','native_pose_parquet')]:
        if source_hashes[native_name] != reference['provenance'][evidence]['sha256']:
            raise ValueError('Native parquet not in retained source inventory')
    if (receipt.get('version') != 'd2-waymo-native-box-extraction-v1' or receipt.get('parquet_replay_verified') is not True or
            receipt.get('native_rows_sha256') != reference['provenance']['native_rows']['sha256'] or
            receipt.get('native_box_sha256') != source_hashes['lidar_box'] or
            receipt.get('native_pose_sha256') != source_hashes['vehicle_pose']):
        raise ValueError('Native extraction receipt differs from frozen sources')
    if (reference['provenance']['preprocessing']['sha256'] != lidar['provenance']['preprocessing']['sha256'] or
            reference.get('target_weights') != lidar['target_weights'] or reference.get('interval') != lidar['interval']):
        raise ValueError('Box reference coordinate/target/interval binding mismatch')
    rows, pairs = native_records(lidar, source, preprocessing, native)
    matches = (replay_rows_match(reference.get('rows'), rows) if reference['version'] == REPLAY_VERSION
               else reference.get('rows') == rows)
    if not matches or reference.get('pairs') != pairs:
        raise ValueError('Box rows/pairs do not replay from native retained inventory')
    for target in reference['target_weights']:
        if not any(r['target_id'] == target for r in rows) or not any(r['target_id'] == target for r in pairs):
            raise ValueError('Missing mandatory target box or temporal reference')
    if reference.get('split') != lidar['split']:
        raise ValueError('Box split differs from retained LiDAR')
    return dict(rows=reference['rows'] if reference['version'] == REPLAY_VERSION else rows,
                pairs=pairs,native_parquet_replay_at_production=True)


def evaluate_nominal_boxes(capture, assets, reference, *, evidence_root, case_sha256, velocity_scale_m_s=.2):
    if velocity_scale_m_s != ADAPTER['velocity_scale_m_s']:
        raise ValueError('Fixed nominal box velocity scale is 0.2 m/s')
    validated = validate_nominal_box_reference(reference,evidence_root,case_sha256=case_sha256)
    _bindings(capture,assets)
    states = {}; observations = []; centers = {}
    # Box measurements depend only on their named actor, never other actors.
    targets_by_time={}
    for row in validated['rows']:
        targets_by_time.setdefault(row['time'],set()).add(row['target_id'])
    for row in validated['rows']:
        time = row['time']; target = row['target_id']
        if time not in states:
            measured={**capture,'bindings':[b for b in capture['bindings'] if b['target_id'] in targets_by_time[time]]}
            states[time] = evaluate_animation(measured,assets,time) if capture['interval'][0] <= time <= capture['interval'][1] else {'targets':{}}
        predicted = None; error = None
        try:
            predicted = box_from_scene(states[time]['targets'].get(target),np.linalg.inv(np.asarray(row['region_from_ego'])))
            center = transform_points([predicted['center']],row['region_from_ego'])[0]
            centers[row['id']] = center
        except (ValueError,TypeError,KeyError,IndexError,OverflowError,np.linalg.LinAlgError) as exception:
            error = str(exception)
        observations.append(dict(id=row['id'],target_id=target,time=time,available=predicted is not None,
            score=box_iou(predicted,row['box']) if predicted is not None else 0.,prediction=predicted,
            reference_box=row['box'],predicted_center_region_m=centers[row['id']].tolist() if predicted is not None else None,
            missing_reason=error))
    lookup = {r['id']:r for r in validated['rows']}; temporal = []
    for pair in validated['pairs']:
        start,end = pair['start'],pair['end']; available = start in centers and end in centers
        delta = ((centers[end]-centers[start])-(np.asarray(lookup[end]['center_region_m'])-lookup[start]['center_region_m']))/pair['dt_s'] if available else None
        error = float(np.linalg.norm(delta)) if available else None
        temporal.append(dict(**pair,available=available,error_m_s=error,score=credit(error,velocity_scale_m_s) if available else 0.))
    result = {}
    for name, records in [('motion',observations),('temporal',temporal)]:
        targets = {}
        for target in reference['target_weights']:
            own = [r for r in records if r['target_id'] == target]
            targets[target] = dict(score=float(np.mean([r['score'] for r in own])),required_observations=len(own),
                                   predicted_observations=sum(r['available'] for r in own))
        result[name] = dict(version=RESULT_VERSION,available=True,
            score=sum(reference['target_weights'][t]*r['score'] for t,r in targets.items()),targets=targets,records=records,
            method='native-ego-derived-upright-box-3d-iou' if name=='motion' else 'region-box-center-secant-agreement',
            units='unitless IoU' if name=='motion' else 'metres/second',scale_m_s=None if name=='motion' else velocity_scale_m_s,
            reference_sha256=digest(reference),case_sha256=case_sha256,physical_accuracy_claim=False,
            continuous_time_truth_claim=False,root_pose_scored=False,nominal_deadband=0.,
            claim='Agreement with released native box annotations at retained nominal scan times; not certified physical pose')
    return result
