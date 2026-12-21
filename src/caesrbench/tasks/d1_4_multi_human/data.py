"""Prepare an authorized Hi4D instant; keep calibration and fitted bodies private.

The exported case is an engineering fixture, not scientifically admitted data.
Reference instance labels may originate from SNARF; completed instance meshes
are retained privately but never substituted for the measured union scan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import zipfile

import numpy as np
from PIL import Image, ImageDraw


def generic_body_profile():
    """Public representation priors; no fitted target parameters or model bytes."""
    from caesrbench.domains.human_schema import SCHEMA_VERSION, MODEL_RELEASE, IMPLEMENTATION, MODEL_HASHES
    from caesrbench.domains.smplx_numpy import NUMPY_EVALUATOR
    return dict(schema_version=SCHEMA_VERSION, model_release=MODEL_RELEASE,
                implementation=IMPLEMENTATION, evaluator=NUMPY_EVALUATOR,
                model_hashes=dict(MODEL_HASHES), model_directory='/stage/models',
                provisioning='separate_generic_runtime_dependency',
                hand_pose='full_axis_angle_flat_hand_mean',
                vertices='scene_scale * SMPLX(parameters, transl=0).vertices + translation')


def _json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def _sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def numeric_npz(path):
    """Never enable NumPy pickle, even for an authorized source archive."""
    with zipfile.ZipFile(path) as archive:
        if sum(m.file_size for m in archive.infolist()) > 256 * 1024**2:
            raise ValueError('Source NPZ decoded allocation exceeds limit')
    with np.load(path, allow_pickle=False) as source:
        result = {key: source[key] for key in source.files}
    for array in result.values():
        if array.dtype.kind in 'fc' and not np.isfinite(array).all():
            raise ValueError('Nonfinite source array')
    return result


def extract_instant(archive_path, output_dir, *, sequence='pair21/hug21', frame=60):
    """Stream one instant from tar.gz, with no symlinks or executable pickle."""
    seq = PurePosixPath(sequence)
    if seq.is_absolute() or '..' in seq.parts or len(seq.parts) != 2 or frame < 0:
        raise ValueError('Invalid source sequence/frame')
    output = Path(output_dir).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Extraction output must be empty')
    output.mkdir(parents=True, exist_ok=True)
    selected = 0
    total = 0
    with tarfile.open(archive_path, 'r|gz') as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if name.parts[:2] != seq.parts:
                continue
            relative = PurePosixPath(*name.parts[2:])
            if (relative.name not in ('meta.npz', 'rgb_cameras.npz')
                    and relative.stem not in (f'{frame:06d}', f'mesh-f{frame:05d}',
                                              f'Atlas-F{frame:05d}', f'MatLib-F{frame:05d}')):
                continue
            if 'frames_vis' in relative.parts or member.isdir():
                continue
            if (name.is_absolute() or '..' in name.parts or not member.isfile()
                    or member.size > 128 * 1024**2):
                raise ValueError('Unsafe selected archive member')
            total += member.size
            if total > 512 * 1024**2:
                raise ValueError('Selected instant exceeds extraction allowance')
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError('Duplicate archive member')
            with archive.extractfile(member) as source, target.open('xb') as dest:
                shutil.copyfileobj(source, dest)
            selected += 1
    if selected == 0:
        raise ValueError('Requested instant absent from archive')
    return output / seq


def load_obj(path):
    """Read only triangle positions/indices; never follow OBJ material paths."""
    vertices, faces = [], []
    if path.stat().st_size > 128 * 1024**2:
        raise ValueError('Source OBJ exceeds limit')
    for line in path.read_text().splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == 'v':
            if len(fields) != 4:
                raise ValueError('Expected XYZ source vertices')
            vertices.append([float(x) for x in fields[1:]])
        elif fields[0] == 'f':
            if len(fields) != 4:
                raise ValueError('Expected triangulated source mesh')
            faces.append([int(x.split('/')[0]) - 1 for x in fields[1:]])
    vertices, faces = np.asarray(vertices, float), np.asarray(faces, np.int64)
    if (vertices.ndim != 2 or vertices.shape[1:] != (3,) or not np.isfinite(vertices).all()
            or faces.ndim != 2 or faces.shape[1:] != (3,) or not len(faces)
            or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError('Invalid source surface')
    return vertices, faces


def camera_record(intrinsics, extrinsics, distortion, native_size, image_size):
    k, e, d = np.asarray(intrinsics, float), np.asarray(extrinsics, float), np.asarray(distortion, float)
    if k.shape != (3, 3) or e.shape != (3, 4) or d.shape != (5,):
        raise ValueError('Invalid camera shape')
    if (not all(np.isfinite(a).all() for a in (k, e, d)) or min(k[0, 0], k[1, 1]) <= 0
            or not np.allclose(k[2], [0, 0, 1], atol=1e-6)
            or not np.allclose(e[:, :3].T @ e[:, :3], np.eye(3), atol=1e-5)
            or not np.isclose(np.linalg.det(e[:, :3]), 1, atol=1e-5)):
        raise ValueError('Invalid source calibration')
    pose = np.eye(4)
    pose[:3, :3] = e[:, :3].T
    pose[:3, 3] = -e[:, :3].T @ e[:, 3]
    sx, sy = np.asarray(image_size) / np.asarray(native_size)
    return dict(width=int(image_size[0]), height=int(image_size[1]),
                fx=float(k[0, 0]*sx), fy=float(k[1, 1]*sy),
                cx=float((k[0, 2]+.5)*sx-.5), cy=float((k[1, 2]+.5)*sy-.5),
                skew=float(k[0, 1]*sx), distortion=d[[0, 1, 4, 2, 3]].tolist(),
                world_from_camera=pose.tolist())


def _project(vertices, camera):
    pose = np.asarray(camera['world_from_camera'])
    p = (vertices-pose[:3, 3]) @ pose[:3, :3]
    x, y = (p[:, :2]/np.maximum(p[:, 2:3], 1e-12)).T
    k1, k2, k3, p1, p2 = camera['distortion']
    r2 = x*x+y*y
    rad = 1+k1*r2+k2*r2*r2+k3*r2*r2*r2
    xx = x*rad+2*p1*x*y+p2*(r2+2*x*x)
    yy = y*rad+p1*(r2+2*y*y)+2*p2*x*y
    return np.column_stack([camera['fx']*xx+camera['skew']*yy+camera['cx'],
                            camera['fy']*yy+camera['cy']]), p[:, 2]


def prepare_case(source_path, output_dir, *, frame=60, hidden_camera_ids=(28, 76),
                 max_edge=1024, per_person=5000):
    source, output = Path(source_path).resolve(), Path(output_dir).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output must be empty: refusing stale public data')
    if frame < 0 or max_edge < 16 or per_person < 3:
        raise ValueError('Invalid preparation profile')
    metadata = numeric_npz(source/'meta.npz')
    calibration = numeric_npz(source/'cameras/rgb_cameras.npz')
    fitted = numeric_npz(source/f'smpl/{frame:06d}.npz')
    segmentation = numeric_npz(source/f'seg/mesh_seg_mask/mesh-f{frame:05d}.npz')
    if int(metadata['num_persons']) != 2 or not int(metadata['start']) <= frame <= int(metadata['end']):
        raise ValueError('Require a valid two-person timestamp')
    camera_ids = calibration['ids'].tolist()
    if (len(camera_ids) != 8 or len(set(camera_ids)) != 8 or len(set(hidden_camera_ids)) != 2
            or not set(hidden_camera_ids) <= set(camera_ids)):
        raise ValueError('Require eight distinct cameras and two hidden views')
    if fitted['joints_3d'].shape != (2, 24, 3) or fitted['verts'].shape != (2, 6890, 3):
        raise ValueError('Invalid fitted SMPL references')
    vertices, triangles = load_obj(source/f'frames/mesh-f{frame:05d}.obj')
    face_ids = segmentation['faces_mask']
    if face_ids.shape != (len(triangles),) or set(np.unique(face_ids)) != {0, 1}:
        raise ValueError('Raw scan instance labels do not match faces')
    from caesrbench.tasks.d1_3_rigid_objects.scan_surface import sample_objects
    sampled = sample_objects(vertices, triangles, face_ids, face_ids, [0, 1],
                             per_object=per_person, seed=1401)
    (output/'private/source').mkdir(parents=True)
    (output/'public/observations').mkdir(parents=True)
    (output/'private/hidden').mkdir(parents=True)
    (output/'private/masks').mkdir(parents=True)
    # Retain only this timestamp; do not copy adjacent temporal observations.
    source_files = [source/'meta.npz', source/'cameras/rgb_cameras.npz']
    source_files += [p for p in source.rglob('*') if p.is_file() and p.stem in
                    (f'{frame:06d}', f'mesh-f{frame:05d}', f'Atlas-F{frame:05d}', f'MatLib-F{frame:05d}')
                    and 'frames_vis' not in p.parts]
    for path in source_files:
        target = output/'private/source'/path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    cameras = dict(inputs=[], hidden=[])
    observations, transforms, projections, tiles = [], [], [], []
    for index, camera_id in enumerate(camera_ids):
        path = source/f'images/{camera_id}/{frame:06d}.jpg'
        with Image.open(path) as image:
            native_size = image.size
            factor = min(1., max_edge/max(native_size))
            size = tuple(max(1, round(n*factor)) for n in native_size)
            clean = Image.fromarray(np.asarray(image.convert('RGB'))).resize(size, Image.Resampling.LANCZOS)
        group = 'hidden' if camera_id in hidden_camera_ids else 'inputs'
        image_id = ('hidden_' if group == 'hidden' else 'image_') + f'{len(cameras[group]):02d}'
        relative = f'private/hidden/{image_id}.png' if group == 'hidden' else f'public/observations/{image_id}.png'
        clean.save(output/relative)
        camera = camera_record(calibration['intrinsics'][index], calibration['extrinsics'][index],
                               calibration['dist_coeffs'][index], native_size, size)
        camera.update(id=image_id, image=relative, source_camera_id=int(camera_id), source_frame=frame)
        if group == 'hidden':
            camera['mask'] = f'private/masks/{image_id}_all.png'
            camera['silhouette_mask'] = camera['mask']
            camera['person_silhouette_masks'] = {str(person):f'private/masks/{image_id}_{person}.png' for person in (0,1)}
            camera['silhouette_qualification'] = 'source_instance_segmentation_diagnostic_contact_seams_not_audited'
        cameras[group].append(camera)
        if group == 'inputs':
            observations.append(dict(id=image_id, file=f'observations/{image_id}.png',
                                     width=size[0], height=size[1], sha256=_sha(output/relative)))
        for person in ('0', '1', 'all'):
            with Image.open(source/f'seg/img_seg_mask/{camera_id}/{person}/{frame:06d}.png') as mask:
                if mask.size != native_size:
                    raise ValueError('Mask/image size mismatch')
                mask.convert('L').resize(size, Image.Resampling.NEAREST).save(output/f'private/masks/{image_id}_{person}.png')
        uv, depth = _project(vertices, camera)
        inside = ((depth > 0) & (uv[:, 0] >= 0) & (uv[:, 0] < size[0])
                  & (uv[:, 1] >= 0) & (uv[:, 1] < size[1]))
        overlay = clean.copy()
        draw = ImageDraw.Draw(overlay)
        for x, y in uv[np.flatnonzero(inside)[::20]]:
            draw.ellipse((x-1, y-1, x+1, y+1), fill=(255, 0, 0))
        overlay.save(output/f'private/{image_id}_projection.png')
        mask = np.asarray(Image.open(output/f'private/masks/{image_id}_all.png')) > 0
        rounded = np.rint(uv[inside]).astype(int)
        rounded[:, 0] = np.clip(rounded[:, 0], 0, size[0]-1)
        rounded[:, 1] = np.clip(rounded[:, 1], 0, size[1]-1)
        projections.append(dict(id=image_id, in_frustum_fraction=float(inside.mean()),
            projected_vertex_foreground_fraction=float(mask[rounded[:, 1], rounded[:, 0]].mean())))
        tile = clean.copy(); tile.thumbnail((256, 348)); tiles.append((image_id, tile))
        transforms.append(dict(id=image_id, native_size=native_size, output_size=size,
                               pixel_centers='(p+0.5)*scale-0.5', source_camera_id=int(camera_id)))
    grid = Image.new('RGB', (4*256, 2*374), 'white')
    for index, (image_id, tile) in enumerate(tiles):
        grid.paste(tile, ((index % 4)*256, (index//4)*374+20))
        ImageDraw.Draw(grid).text(((index % 4)*256, (index//4)*374), image_id, fill='black')
    grid.save(output/'private/contact_sheet.png')
    np.savez_compressed(output/'private/reference.npz', **sampled, vertices=vertices, triangles=triangles,
                        face_person_ids=face_ids, smpl_joints=fitted['joints_3d'], smpl_vertices=fitted['verts'])
    # Posed extent is ONLY an engineering scale; never claim canonical body height.
    scale = float(np.mean(np.ptp(fitted['verts'], axis=1)[:, 1]))
    blockers = ['instance_labels_and_contact_seams_not_audited', 'supported_visibility_masks_not_audited',
                'canonical_body_height_not_available', 'smpl_smplx_mapping_bias_not_qualified',
                'real_photo_render_baseline_not_qualified', 'person_balanced_registration_not_qualified']
    reference = dict(task_id='D1.4', reference_kind='mesh', qualification='engineering_only',
        scientific_admission=False, benchmark_eligible=False, blockers=blockers,
        cameras=cameras, person_ids=[0, 1], normalization_scale=scale,
        distance_bands=[scale*x for x in (.0025, .005, .01)],
        normalization_policy='Mean posed SMPL vertical extent; engineering diagnostic, not canonical body height',
        instance_source=str(segmentation['source'].item()),
        support_policy='Raw union scan only; source instance labels unqualified; no completed instance surfaces scored',
        sampling=dict(per_person=per_person, seed=1401, method='equal_person_area_uniform_raw_surface'),
        body_reference=dict(kind='Hi4D fitted SMPL', joint_array='smpl_joints', units='meters',
                            correspondence_status='common_joint_mapping_requires_bias_qualification',
                            native_smplx_ground_truth=False),
        image_transforms=transforms, projection_diagnostics=projections,
        projection_diagnostic_policy='Fraction of all projected raw-scan vertices inside source union masks; includes occluded/back-facing vertices, not silhouette IoU or visibility qualification',
        camera_convention='OpenCV camera_from_world extrinsics inverted; distortion reordered k1,k2,k3,p1,p2')
    _json(output/'private/reference.json', reference)
    _json(output/'private/provenance.json', dict(source='Hi4D', source_id=source.name, frame=frame,
        same_timestamp=True, hidden_camera_ids=list(hidden_camera_ids),
        files={str(p.relative_to(source)): dict(bytes=p.stat().st_size, sha256=_sha(p)) for p in source_files},
        documentation='https://github.com/yifeiyin04/Hi4D/blob/main/dataset.md',
        publication_authorized=False, license_scope='Authorized local academic research; source remains private'))
    _json(output/'public/observations.json', observations)
    _json(output/'public/task_profile.json', dict(task_id='D1.4',
        image_sizes={o['id']: [o['width'], o['height']] for o in observations}, shared_intrinsics=False,
        smplx=generic_body_profile()))
    (output/'public/TASK.md').write_text(
        'Reconstruct the people at the single instant shown in these synchronized RGB photographs.\n'
        'Recover clothed surfaces, appearance and relative arrangement. Supply a SMPL-X body fit per person.\n'
        'Submit scene.blend, scene.json, assets, bodies.json, summary.md and the package manifest, with one estimated camera per image and person/context bindings in scene.json.\n'
        'Use one arbitrary common coordinate frame and scale. The scene is aligned once; people are not realigned independently.\n'
        'Controlled internet permits generic tools and models. Retrieving target geometry, masks, body fits or calibration is prohibited.\n'
        'This is an engineering package, not a qualified benchmark case.\n')
    return reference


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_path'); parser.add_argument('output_dir')
    parser.add_argument('--frame', type=int, default=60)
    args = parser.parse_args()
    reference = prepare_case(args.source_path, args.output_dir, frame=args.frame)
    print(json.dumps({key: reference[key] for key in ('task_id', 'qualification', 'blockers')}, indent=2))


if __name__ == '__main__':
    main()
