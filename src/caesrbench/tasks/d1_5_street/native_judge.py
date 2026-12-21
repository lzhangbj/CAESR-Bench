"""Trusted alignment/scoring phases. Native .blend files never enter this process."""
import argparse
import json
from pathlib import Path
import zipfile
import numpy as np
from PIL import Image
from . import scoring
from ..d1_common.evaluation import load_reference, safe_path, camera_diagnostics


class InvalidSubmission(ValueError):
    pass


def read_metadata(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > 1024**2:
        raise ValueError('Native metadata exceeds bounds')
    return json.loads(path.read_text())


def read_pass(path, width, height):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > width*height*40 + 65536:
        raise ValueError('Native pass file bounds')
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if {x.filename for x in entries} != {'depth.npy', 'position.npy', 'normal.npy', 'labels.npy'} or len(entries) != 4:
            raise ValueError('Unexpected native pass members')
        if any(x.file_size > width*height*3*4+4096 for x in entries):
            raise ValueError('Native pass expanded size bound')
        for entry in entries:
            key = entry.filename[:-4]
            with archive.open(entry) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError('Unsupported native array encoding')
            expected_shape = (height, width) if key in ('depth', 'labels') else (height, width, 3)
            expected_dtype = np.dtype(np.int16 if key == 'labels' else np.float32)
            if shape != expected_shape or dtype != expected_dtype or fortran:
                raise ValueError('Native array header violates bounds')
    with np.load(path, allow_pickle=False) as archive:
        result = {key: archive[key] for key in archive.files}
    for key, value in result.items():
        shape = (height, width) if key in ('depth', 'labels') else (height, width, 3)
        dtype = np.int16 if key == 'labels' else np.float32
        if value.shape != shape or value.dtype != dtype or not np.isfinite(value).all():
            raise ValueError('Invalid native pass shape/dtype/values')
    if np.any(result['depth'] < 0):
        raise ValueError('Negative native depth')
    return result


def align(case, inspection, output):
    meta, ref = load_reference(case)
    inspection, output = Path(inspection), Path(output)
    receipt = read_metadata(inspection/'receipt.json')
    from caesrbench.domains.mesh_scene import validate_camera
    input_sizes = {c['id']: (c['width'], c['height']) for c in meta['cameras']['inputs']}
    if type(receipt.get('cameras')) is not list or len(receipt['cameras']) != len(input_sizes):
        raise ValueError('Invalid native inspection camera inventory')
    for camera in receipt['cameras']:
        if camera.get('id') not in input_sizes:
            raise ValueError('Unexpected native input camera')
        width, height = input_sizes[camera['id']]
        validate_camera(camera, width=width, height=height)
    if (inspection/'geometry.npz').stat().st_size > 2*1024**2:
        raise ValueError('Registration sample bounds')
    with zipfile.ZipFile(inspection/'geometry.npz') as archive:
        if len(archive.infolist()) != 1 or archive.infolist()[0].filename != 'points.npy' or archive.infolist()[0].file_size > 2*1024**2:
            raise ValueError('Registration expanded bounds')
        with archive.open('points.npy') as stream:
            version = np.lib.format.read_magic(stream)
            if version != (1, 0):
                raise ValueError('Unsupported geometry encoding')
            shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
            if len(shape) != 2 or shape[1] != 3 or not 3 <= shape[0] <= 12000 or dtype not in (np.dtype('float32'), np.dtype('float64')) or fortran:
                raise ValueError('Invalid geometry array header')
    with np.load(inspection/'geometry.npz', allow_pickle=False) as archive:
        source = archive['points']
    if source.ndim != 2 or source.shape[1] != 3 or not 3 <= len(source) <= 12000 or not np.isfinite(source).all():
        raise ValueError('Invalid native registration samples')
    from .registration import align_input_cameras
    # Invalid private calibration is infrastructure failure, never agent blame.
    align_input_cameras(meta['cameras']['inputs'], meta['cameras']['inputs'])
    try:
        alignment = align_input_cameras(receipt['cameras'], meta['cameras']['inputs'])
    except ValueError as error:
        raise InvalidSubmission(str(error)) from error
    rotation = np.asarray(alignment['rotation'])
    cameras = []
    for reference in meta['cameras']['inputs'] + meta['cameras']['hidden']:
        camera = {k: reference[k] for k in ('id', 'fx', 'fy', 'cx', 'cy', 'skew', 'distortion', 'width', 'height')}
        pose = np.array(reference['world_from_camera'])
        pose[:3, :3] = rotation.T @ pose[:3, :3]
        pose[:3, 3] = rotation.T @ (pose[:3, 3]-alignment['translation'])/alignment['scale']
        camera['world_from_camera'] = pose.tolist()
        camera['render_rgb'] = reference in meta['cameras']['hidden']
        camera['clip_start'] = .001/alignment['scale']
        camera['clip_end'] = 100000/alignment['scale']
        cameras.append(camera)
    profile = json.loads((Path(case)/'public/task_profile.json').read_text())
    output.mkdir(parents=True, exist_ok=True)
    # This is the entire renderer query: no RGB, depth, masks, labels or scores.
    job = dict(mode='render', gpu_count=2, cpu_threads=16, image_sizes=profile['image_sizes'], cameras=cameras, samples=128,
               device='CUDA', scene_sha256=receipt['scene_sha256'])
    (output/'query').mkdir(exist_ok=True)
    (output/'query/job.json').write_text(json.dumps(job, allow_nan=False)+'\n')
    (output/'alignment.json').write_text(json.dumps(dict(alignment=alignment, scene_sha256=receipt['scene_sha256'],
        camera_diagnostics=camera_diagnostics(dict(cameras=receipt['cameras']), meta, alignment)), allow_nan=False)+'\n')


def score(case, renders, plan, output, *, lpips_weights=None):
    from caesrbench.domains.native_scene import digest
    from ..d1_common.image_metrics import compare
    meta, _ = load_reference(case)
    case, renders, plan, output = map(Path, (case, renders, plan, output))
    alignment_record = json.loads((plan/'alignment.json').read_text())
    alignment = alignment_record['alignment']
    receipt = read_metadata(renders/'receipt.json')
    cameras = meta['cameras']['inputs'] + meta['cameras']['hidden']
    if receipt.get('scene_sha256') != alignment_record['scene_sha256']:
        raise ValueError('Different native scenes used for alignment and rendering')
    rows = receipt.get('views', [])
    if len(rows) != len(cameras) or {r['id'] for r in rows} != {c['id'] for c in cameras}:
        raise ValueError('Incomplete/duplicate native render inventory')
    rows = {r['id']: r for r in rows}
    refs, predictions, views = [], [], []
    for camera in cameras:
        name = camera['id']
        files = [('.npz', 'pass_sha256')]
        if camera in meta['cameras']['hidden']:
            files.append(('.png', 'rgb_sha256'))
        for suffix, key in files:
            if digest(renders/(name+suffix)) != rows[name][key]:
                raise ValueError('Native render changed after collection')
        pred = read_pass(renders/(name+'.npz'), camera['width'], camera['height'])
        pred['depth'] = pred['depth'] * alignment['scale']
        pred['position'] = (alignment['scale'] * (pred['position'] @ np.asarray(alignment['rotation']).T)
                            + np.asarray(alignment['translation']))
        with np.load(safe_path(case, camera.get('geometry_auxiliary', camera['auxiliary'])), allow_pickle=False) as archive:
            ref = {key: archive[key] for key in archive.files}
        if camera in meta['cameras']['inputs']:
            refs.append(ref)
            predictions.append(pred)
            continue
        with Image.open(renders/(name+'.png')) as image:
            if image.format != 'PNG' or image.mode != 'RGB' or image.size != (camera['width'], camera['height']):
                raise ValueError('Invalid native RGB output')
            predicted = np.asarray(image, float)/255
        with Image.open(safe_path(case, camera['image'])) as image:
            reference = np.asarray(image.convert('RGB'), float)/255
        observed_path = case/'private/scoring_masks'/(name+'.npz')
        if observed_path.exists():
            with np.load(observed_path, allow_pickle=False) as masks:
                observed, valid = masks['appearance_observed'], masks['depth_valid']
        else:
            # Historical conservative masks remain diagnostics, never silently
            # advertised as broad coverage or used to mask full RGB scoring.
            observed = valid = ref['depth_valid']
        view = dict(id=name, appearance=scoring.appearance(reference, predicted, observed),
                    depth=scoring.depth(ref['depth'], pred['depth'], valid),
                    diagnostics=compare(reference, predicted))
        from ..d1_common.metrics import measure_appearance
        view['appearance_metrics'] = measure_appearance(reference, predicted, weights_path=lpips_weights)
        view['lpips'] = view['appearance_metrics']['lpips']
        views.append(view)
    geometry = scoring.geometry(meta['cameras']['inputs'], refs, predictions, meta['normalization_scale'])
    from .qualification import readiness
    qualification = readiness(case)
    report = dict(task_id='D1.5', status='evaluated_engineering', geometry=geometry, views=views,
                  alignment=alignment, camera_diagnostics=alignment_record['camera_diagnostics'], qualification=qualification,
                  **scoring.summarize(geometry, views, [c['id'] for c in meta['cameras']['hidden']], qualified=qualification['score_ready']))
    output.mkdir(parents=True, exist_ok=True)
    from caesrbench.tasks.c1_scoring_adapters import apply_d1
    apply_d1(report, case, 'D1.5')
    (output/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('align', 'score'))
    parser.add_argument('--case', required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--plan')
    parser.add_argument('--output', required=True)
    parser.add_argument('--lpips-weights')
    args = parser.parse_args()
    try:
        if args.mode == 'align':
            align(args.case, args.input, args.output)
        else:
            score(args.case, args.input, args.plan, args.output, lpips_weights=args.lpips_weights)
    except InvalidSubmission as error:
        output = Path(args.output)
        output.mkdir(parents=True, exist_ok=True)
        (output/'report.json').write_text(json.dumps(dict(task_id='D1.5', status='invalid_submission',
            primary_score=0., error=str(error), scientific_admission=False, official_run=False))+'\n')
        raise SystemExit(3)


if __name__ == '__main__':
    main()
