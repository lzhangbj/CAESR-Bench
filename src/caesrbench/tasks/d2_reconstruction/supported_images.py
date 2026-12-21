"""Versioned photographic evidence, limited to explicit human-reviewed support.

Packages preserve native image coordinates and never promote source-fitted meshes
or projected masks to observed truth. Preparing a package does not qualify it.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile

import numpy as np
from PIL import Image

VERSION = 'd2-supported-images-v1'
REVIEWED_REGION_VERSION = 'd2-supported-images-v2'
REVIEWS = Path('artifacts/d2_joint_reconstruction/reference_review/returned-20261005-v1')


def observation_digest(observations):
    """Canonical public exposure binding; identical to reviewed_diagnostics."""
    rows = sorted([{k: row[k] for k in ('camera_id', 'time', 'sha256')} for row in observations],
                  key=lambda row: (row['camera_id'], row['time'], row['sha256']))
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _boundary_support(mask, *, seam=None, uncertainty=3):
    """Dependency-light equivalent of the reviewed four-neighbour boundary rule."""
    require(type(uncertainty) is int and 1 <= uncertainty <= 30, 'Invalid boundary uncertainty')
    expanded, eroded = mask.copy(), mask.copy()
    for _ in range(uncertainty):
        dilate, erode = np.pad(expanded, 1), np.pad(eroded, 1)
        expanded = (dilate[1:-1, 1:-1] | dilate[:-2, 1:-1] | dilate[2:, 1:-1]
                    | dilate[1:-1, :-2] | dilate[1:-1, 2:])
        eroded = (erode[1:-1, 1:-1] & erode[:-2, 1:-1] & erode[2:, 1:-1]
                  & erode[1:-1, :-2] & erode[1:-1, 2:])
    support = ~(expanded ^ eroded)
    if seam:
        x0, y0, x1, y1 = seam
        support[max(0, y0):y1, max(0, x0):x1] = False
    require((mask & support).any() and ((~mask) & support).any(),
            'Correction requires supported foreground and background')
    return support


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    with Path(path).open('rb') as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024*1024), b''):
            checksum.update(block)
        return checksum.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def binary_mask(path, size=None):
    with Image.open(path) as image:
        pixels = np.asarray(image.convert('RGBA'))
        require(size is None or image.size == tuple(size), 'Mask dimensions differ from camera')
    require(np.all(pixels[..., 3] == 255) and np.all(pixels[..., :3] == pixels[..., :1])
            and np.isin(pixels[..., 0], [0, 255]).all(), 'Mask must contain opaque binary pixels')
    return pixels[..., 0] > 0


def conservative_support(mask, original_support, uncertainty):
    """Remove an uncertainty band without expanding the previously reviewed domain."""
    from caesrbench.tasks.d2_3_hand_motion.mask_corrections import support_for
    require(type(uncertainty) is int and 1 <= uncertainty <= 30, 'Invalid boundary uncertainty')
    require(mask.shape == original_support.shape, 'Support dimensions differ from mask')
    return original_support & support_for(mask, uncertainty=uncertainty)


def classify_split(camera_id, time, cameras, public_observations):
    stream = cameras[camera_id].get('stream_id', camera_id)
    public_streams = {cameras[r['camera_id']].get('stream_id', r['camera_id']) for r in public_observations}
    novel_view = stream not in public_streams
    novel_time = time not in {r['time'] for r in public_observations}
    require(novel_view or novel_time, 'Photograph is not a novel view or time')
    return 'novel_view_time' if novel_view and novel_time else 'novel_view' if novel_view else 'novel_time'


def validate_camera(camera):
    require(all(type(camera[k]) is int and camera[k] > 0 for k in ('width', 'height')),
            'Camera dimensions must be positive integers')
    calibrated = [camera[k] for k in ('fx', 'fy', 'cx', 'cy')] + [camera.get('skew', 0)]
    require(all(type(v) in (int, float) and np.isfinite(v) for v in calibrated),
            'Camera intrinsics must be finite numeric values')
    distortion = np.asarray(camera.get('distortion', []), dtype=float)
    require(distortion.ndim == 1 and np.isfinite(distortion).all(), 'Invalid camera distortion')
    require(camera.get('skew', 0) == 0 and not np.any(distortion),
            'Photographic rendering requires rectified zero-skew cameras')
    require(camera['fx'] > 0 and camera['fy'] > 0, 'Invalid camera focal length')
    pose = np.asarray(camera['world_from_camera'], dtype=float)
    require(pose.shape == (4,4) and np.isfinite(pose).all(), 'Invalid camera transform')
    require(np.allclose(pose[3], [0, 0, 0, 1], rtol=0, atol=1e-9),
            'Camera transform must have a homogeneous bottom row')
    rotation = pose[:3, :3]
    # ARCTIC source calibration rounds rotation entries to about seven decimals.
    require(np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-6)
            and abs(np.linalg.det(rotation)-1) <= 1e-6,
            'Camera transform must be rigid with a proper rotation')


def _safe(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    require(path.is_relative_to(root), 'Package path escapes root')
    return path


def reviewed_disk_support(foreground, support, center, radius, uncertainty):
    """Keep the reviewed disk interior only where prior foreground is supported."""
    require(foreground.dtype == bool and support.dtype == bool and
            foreground.ndim == 2 and foreground.shape == support.shape, 'Invalid disk support masks')
    require(isinstance(center, list) and len(center) == 2 and
            all(type(x) in (int, float) and np.isfinite(x) for x in center), 'Invalid disk center')
    require(all(type(x) in (int, float) and np.isfinite(x) for x in (radius, uncertainty))
            and 0 <= uncertainty < radius <= 40, 'Invalid disk radius or uncertainty')
    x, y = center
    require(0 <= x < foreground.shape[1] and 0 <= y < foreground.shape[0], 'Disk center outside image')
    require(bool((foreground & support)[int(y), int(x)]), 'Disk center outside supported foreground')
    yy, xx = np.ogrid[:foreground.shape[0], :foreground.shape[1]]
    result = ((xx-x)**2 + (yy-y)**2 <= (radius-uncertainty)**2) & foreground & support
    require(result.any(), 'Empty reviewed disk support')
    return result


def load_supported_images(path, case_dir=None):
    """Verify a self-contained package and optionally its exact public episode binding."""
    path = Path(path)
    manifest_path = path / 'manifest.json' if path.is_dir() else path
    root = manifest_path.parent
    require(sha(manifest_path) == (root / 'manifest.sha256').read_text().strip(), 'Manifest checksum mismatch')
    manifest = read(manifest_path)
    require(manifest['version'] in (VERSION, REVIEWED_REGION_VERSION), 'Unsupported photographic package version')
    for relative, checksum in manifest['files'].items():
        require(sha(_safe(root, relative)) == checksum, 'Photographic evidence checksum mismatch: ' + relative)
    contract = None
    if case_dir is not None:
        case_dir = Path(case_dir)
        binding = manifest['case_binding']
        require(observation_digest(read(case_dir/'public/observations.json')) == binding['observations_digest'],
                'Photographic package belongs to a different episode')
        require(sha(case_dir/'public/cameras.json') == binding['public_cameras_sha256'], 'Camera binding mismatch')
        require(sha(case_dir/'public/assets.json') == binding['public_assets_sha256'], 'Asset binding mismatch')
        contract = read(case_dir/'public/scene_contract.json')
        if 'task_id' in contract:
            require(contract['task_id'] == manifest['task_id'], 'Task identity mismatch')
        if 'source_public_contract_sha256' in binding:
            source_contract_paths = [p for p, digest in manifest['files'].items()
                                     if digest == binding['source_public_contract_sha256']]
            require(len(source_contract_paths) == 1, 'Source contract evidence is unbound')
            source_contract = read(_safe(root, source_contract_paths[0]))
            require(all(contract[k] == source_contract[k] for k in ['task_id', 'targets', 'interval']),
                    'Task targets or interval differ from reviewed source contract')
    target_ids = {t['target_id'] for t in contract['targets']} if contract and 'targets' in contract else None
    seen = set()
    for view in manifest['views']:
        require(np.isfinite(view['time']), 'Invalid photographic time')
        require(view['camera'].get('id', view['camera_id']) == view['camera_id'], 'Camera identity mismatch')
        require(view['camera'].get('time', view['time']) == view['time'], 'Camera exposure time mismatch')
        if contract and 'interval' in contract:
            require(contract['interval'][0] <= view['time'] <= contract['interval'][1], 'Photographic time outside task interval')
        if target_ids is not None:
            observed_targets = {r['target_id'] for r in view['masks'] + view['landmarks']}
            observed_targets.update(t for r in view['occlusions'] for t in r['actors'])
            require(observed_targets <= target_ids, 'Image annotation target outside task inventory')
        key = (view['camera_id'], view['time'])
        require(key not in seen, 'Duplicate photographic view')
        seen.add(key)
        validate_camera(view['camera'])
        size = (view['camera']['width'], view['camera']['height'])
        for item in [view['image']] + [m[k] for m in view['masks'] for k in ['foreground', 'support']] + [o['support'] for o in view['occlusions']]:
            require(manifest['files'].get(item['path']) == item['sha256'], 'Evidence not bound by file inventory')
            with Image.open(_safe(root, item['path'])) as image:
                require(image.size == size, 'Image/calibration dimensions mismatch')
        mask_targets = [mask['target_id'] for mask in view['masks']]
        require(all(isinstance(target, str) and target for target in mask_targets), 'Invalid mask target ID')
        require(len(mask_targets) == len(set(mask_targets)), 'Duplicate mask target in photographic view')
        for mask in view['masks']:
            foreground = binary_mask(_safe(root, mask['foreground']['path']), size)
            support = binary_mask(_safe(root, mask['support']['path']), size)
            require(np.any(foreground & support), 'Mask has no supported foreground')
            radius = mask['boundary_uncertainty_px']
            require(type(radius) is int and 1 <= radius <= 30, 'Invalid boundary uncertainty')
            expected = _boundary_support(foreground, seam=mask.get('wrist_exclusion'), uncertainty=radius)
            if 'source_support' in mask:
                item = mask['source_support']
                require(manifest['files'].get(item['path']) == item['sha256'], 'Source support not bound')
                expected &= binary_mask(_safe(root, item['path']), size)
            require(np.array_equal(support, expected), 'Support differs from declared boundary uncertainty')
        for occlusion in view['occlusions']:
            require(isinstance(occlusion['actors'], list)
                    and all(isinstance(actor, str) and actor for actor in occlusion['actors']),
                    'Invalid occlusion actor IDs')
            require(len(occlusion['actors']) == len(set(occlusion['actors'])) == 2
                    and occlusion['front_actor'] in occlusion['actors'], 'Invalid occlusion actor ordering')
            require(occlusion['depth_margin_m'] is None, 'Image review does not establish metric depth margin')
            source = occlusion['source_support']
            require(manifest['files'].get(source['path']) == source['sha256'], 'Occlusion source support not bound')
            original = binary_mask(_safe(root, source['path']), size)
            actual = binary_mask(_safe(root, occlusion['support']['path']), size)
            if 'region_definition' in occlusion:
                require(manifest['version'] == REVIEWED_REGION_VERSION, 'Reviewed disks require image package v2')
                region = occlusion['region_definition']
                require(set(region) == {'version', 'center_xy', 'radius_px'} and
                        region['version'] == 'human-disk-intersect-reviewed-foreground-v1', 'Unknown occlusion region definition')
                mask = next((m for m in view['masks'] if m['target_id'] == occlusion['front_actor']), None)
                require(mask is not None, 'Reviewed front mask required for local disk')
                foreground = binary_mask(_safe(root, mask['foreground']['path']), size)
                prior_support = binary_mask(_safe(root, mask['support']['path']), size)
                require(np.array_equal(original, foreground & prior_support), 'Local disk source support differs from reviewed front mask')
                expected = reviewed_disk_support(foreground, prior_support, region['center_xy'],
                                                 region['radius_px'], occlusion['boundary_uncertainty_px'])
            else:
                expected = original & _boundary_support(original, uncertainty=occlusion['boundary_uncertainty_px'])
            require(np.array_equal(actual, expected) and actual.any(), 'Occlusion support differs from declared uncertainty')
        for point in view['landmarks']:
            require(np.isfinite(point['xy']).all() and np.isfinite(point['uncertainty_px'])
                    and point['uncertainty_px'] > 0, 'Invalid landmark coordinates or uncertainty')
            require(0 <= point['xy'][0] < size[0] and 0 <= point['xy'][1] < size[1], 'Landmark outside image')
    return manifest


class _Builder:
    def __init__(self, repo, task, case, output):
        self.repo, self.task, self.case, self.output = Path(repo), task, Path(case), Path(output)
        qualification = read(self.case/'private/qualification.json')
        self.source = self.repo/qualification['source_case']
        require(sha(self.source/'private/case.json') == qualification['source_case_sha256'], 'Source episode changed')
        self.data = read(self.source/'private/case.json')
        require(self.data['task_id'] == task, 'Source task mismatch')
        self.public = read(self.case/'public/observations.json')
        self.public_hashes = {row['sha256'] for row in self.public}
        self.public_pairs = {(row['camera_id'], row['time']) for row in self.public}
        self.views, self.files, self.evidence, self.excluded = {}, {}, {}, []
        self.output.mkdir(parents=True)
        self.bind(self.case/'private/qualification.json')
        self.bind(self.source/'private/case.json', copy=False)
        self.bind(self.case/'public/observations.json')
        self.bind(self.case/'public/cameras.json')
        self.bind(self.case/'public/assets.json')
        self.bind(self.case/'public/scene_contract.json')

    def bind(self, path, copy=True):
        path = Path(path)
        checksum = sha(path)
        source = str(path.resolve().relative_to(self.repo.resolve()))
        item = dict(source_path=source, sha256=checksum)
        if copy:
            item['evidence'] = self.copy(path, checksum, 'evidence')
        self.evidence[source] = item
        return checksum

    def copy(self, path, checksum, directory='images'):
        require(sha(path) == checksum, 'Reviewed source checksum mismatch: ' + str(path))
        suffix = Path(path).suffix
        relative = f'{directory}/{checksum}{suffix}'
        dst = self.output/relative
        dst.parent.mkdir(exist_ok=True)
        if not dst.exists():
            shutil.copyfile(path, dst)
        self.files[relative] = checksum
        return dict(path=relative, sha256=checksum)

    def png(self, pixels):
        buffer = io.BytesIO()
        Image.fromarray(pixels.astype(np.uint8)*255).save(buffer, format='PNG')
        content = buffer.getvalue()
        checksum = hashlib.sha256(content).hexdigest()
        relative = f'masks/{checksum}.png'
        path = self.output/relative
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        self.files[relative] = checksum
        return dict(path=relative, sha256=checksum)

    def view(self, camera_id, time, image, checksum):
        require(checksum not in self.public_hashes and (camera_id, time) not in self.public_pairs,
                'Reviewed held-out photograph overlaps public input')
        camera = dict(self.data['cameras'][camera_id], id=camera_id)
        validate_camera(camera)
        require('time' not in camera or camera['time'] == time, 'Camera exposure time mismatch')
        with Image.open(image) as im:
            require(im.size == (camera['width'], camera['height']), 'Photograph/calibration dimensions mismatch')
        key = (camera_id, time)
        if key not in self.views:
            self.views[key] = dict(camera_id=camera_id, time=time, camera=camera,
                image=self.copy(image, checksum), masks=[], landmarks=[], occlusions=[],
                split=classify_split(camera_id,time,self.data['cameras'],self.public))
        require(self.views[key]['image']['sha256'] == checksum, 'Conflicting photographic exposure')
        return self.views[key]

    def finish(self, gaps, audit=None):
        views = sorted(self.views.values(), key=lambda x: (x['camera_id'], x['time']))
        masks = [m for v in views for m in v['masks']]
        points = [p for v in views for p in v['landmarks']]
        coverage = dict(views=len(views), masks=len(masks), masks_by_target=dict(Counter(m['target_id'] for m in masks)),
            landmarks=len(points), eligible_landmarks=sum(p['eligible'] for p in points),
            diagnostic_landmarks=sum(not p['eligible'] for p in points),
            landmarks_by_target=dict(Counter(p['target_id'] for p in points if p['eligible'])),
            occlusions=sum(len(v['occlusions']) for v in views), excluded_records=self.excluded,
            splits=dict(Counter(v['split'] for v in views)),
            reviewed_times=sorted({v['time'] for v in views}), camera_ids=sorted({v['camera_id'] for v in views}),
            gaps=gaps)
        manifest = dict(version=VERSION, task_id=self.task, reference_kind='human_reviewed_photographic_support',
            qualified=False, full_surface_truth=False, official_admission_changed=False,
            case_binding=dict(source_case=str(self.source.relative_to(self.repo)), source_case_sha256=sha(self.source/'private/case.json'),
                observations_digest=observation_digest(self.public), public_cameras_sha256=sha(self.case/'public/cameras.json'),
                public_assets_sha256=sha(self.case/'public/assets.json'),
                source_public_contract_sha256=sha(self.case/'public/scene_contract.json')),
            views=views, temporal_pairs=[], coverage=coverage, audit=audit or {},
            evidence=list(self.evidence.values()), files=self.files,
            limits=['Images support visible observations only; complete hidden surfaces have no independent ground truth.',
                    'No source-fitted geometry, rendered source mask, or unreviewed contact/depth value is promoted to truth.',
                    'Image package preparation does not qualify rendering, scales, aggregation, or an agent profile.'])
        path = self.output/'manifest.json'
        path.write_text(json.dumps(manifest, indent=2, allow_nan=False)+'\n')
        (self.output/'manifest.sha256').write_text(sha(path)+'\n')
        load_supported_images(path, self.case)
        return manifest


def _traffic(builder):
    from caesrbench.tasks.d2_3_hand_motion.mask_corrections import support_for
    review_root = builder.repo/REVIEWS/'traffic'
    accepted = read(review_root/'accepted-records.json')
    receipt = read(review_root/'receipt.json')
    decisions = read(review_root/'human-decisions.json')
    packet_path = builder.repo/'artifacts/d2_joint_reconstruction/reference_review/gpu_v2-consolidated/manifest.json'
    require(sha(packet_path) == accepted['packet_sha256'], 'Traffic original review packet changed')
    packet = read(packet_path)['tasks']['D2.5']
    source_lookup = {r['id']: r for r in packet['pending_decisions']}
    builder.bind(packet_path)
    require(receipt['human_decisions_sha256'] == sha(review_root/'human-decisions.json'), 'Traffic decision binding changed')
    require(accepted['packet_sha256'] == receipt['packet_sha256'] == decisions['packet_sha256'], 'Traffic packet mismatch')
    for path in [review_root/'accepted-records.json', review_root/'receipt.json', review_root/'human-decisions.json']:
        builder.bind(path)
    lookup = {r['id']: r for r in decisions['records']}
    require(len(lookup) == len(accepted['records']) == len(receipt['accepted_ids']) == 21, 'Traffic inventory mismatch')
    for item in accepted['records']:
        decision = lookup[item['id']]
        original = source_lookup[item['id']]
        immutable = ['kind', 'camera_id', 'time', 'rgb', 'support'] + (['target_id','mask'] if item['kind'] == 'actor_mask' else ['actors','proposed_front_actor'])
        require(all(item[k] == original[k] for k in immutable), 'Traffic reviewed identity/exposure changed')
        require(item['decision'] == decision['decision'] == 'accept' and item['identity_decision'] == decision['identity_decision'] == 'accept', 'Traffic lacks acceptance')
        require(item['boundary_uncertainty_px'] == decision['boundary_uncertainty_px'] == receipt['boundary_uncertainty_px'], 'Traffic uncertainty changed')
        for key, dk in [('rgb','rgb_sha256'), ('support','support_sha256')] + ([('mask','mask_sha256')] if item['kind'] == 'actor_mask' else []):
            require(item[key]['sha256'] == decision[dk], 'Traffic evidence differs from review')
        view = builder.view(item['camera_id'], item['time'], builder.repo/item['rgb']['path'], item['rgb']['sha256'])
        size = (view['camera']['width'], view['camera']['height'])
        original_support = binary_mask(builder.repo/item['support']['path'], size)
        require(sha(builder.repo/item['support']['path']) == item['support']['sha256'], 'Traffic support changed')
        if item['kind'] == 'actor_mask':
            foreground = binary_mask(builder.repo/item['mask']['path'], size)
            support = conservative_support(foreground, original_support, item['boundary_uncertainty_px'])
            view['masks'].append(dict(target_id=item['target_id'], review_record_id=item['id'], reviewer=receipt['reviewer'],
                foreground=builder.copy(builder.repo/item['mask']['path'], item['mask']['sha256'], 'masks'),
                support=builder.png(support), boundary_uncertainty_px=item['boundary_uncertainty_px'],
                source_support=builder.copy(builder.repo/item['support']['path'], item['support']['sha256'], 'masks'),
                support_method='original_support_intersect_four_neighbour_boundary_band_exclusion',
                source_supported_foreground_pixels=int((foreground & original_support).sum()), supported_foreground_pixels=int((foreground & support).sum())))
        else:
            require(item['kind'] == 'occlusion', 'Unknown traffic annotation kind')
            # Accepted image ordering supplies no metric depth separation.
            support = original_support & support_for(original_support, uncertainty=item['boundary_uncertainty_px'])
            view['occlusions'].append(dict(actors=item['actors'], front_actor=item['proposed_front_actor'],
                support=builder.png(support), source_support=builder.copy(builder.repo/item['support']['path'], item['support']['sha256'], 'masks'),
                boundary_uncertainty_px=item['boundary_uncertainty_px'], depth_margin_m=None,
                review_record_id=item['id'], reviewer=receipt['reviewer'], reference_kind='reviewed_visible_order_only'))
    return builder.finish(['Nineteen actor masks and two image-local occlusion orders only; no metric occlusion-depth margins.',
        'No approved crossing-event timing or static-background appearance masks.',
        'Image evidence does not establish complete vehicle surfaces; LiDAR support must be independently bound.'])


def prepare_supported_images(repo_root, output, *, case_root='artifacts/d2_joint_reconstruction/gpu_v2', tasks=('D2.5',)):
    """Atomically build new packages without modifying any source case or receipt."""
    repo_root, output = Path(repo_root).resolve(), Path(output).resolve()
    require(not output.exists(), 'Use a new versioned output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix='.'+output.name+'-', dir=output.parent) as temporary:
        stage = Path(temporary)/'payload'
        stage.mkdir()
        for task in tasks:
            require(task in ('D2.5',), 'D2.3 and D2.4 use curated current cases; raw review migration is retired')
            builder = _Builder(repo_root, task, repo_root/case_root/task, stage/task)
            results[task] = {'D2.5':_traffic}[task](builder)['coverage']
        (stage/'summary.json').write_text(json.dumps(dict(version=VERSION, tasks=results, source_cases_modified=False), indent=2)+'\n')
        require(not output.exists(), 'Output appeared during preparation')
        stage.rename(output)
    return results
