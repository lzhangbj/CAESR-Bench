"""Trusted single-sample native geometry preparation; RGB files stay unchanged."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
if __name__ == '__main__' and '--' in sys.argv:
    _job = json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text())
    sys.path[:0] = [str(Path(__file__).resolve().parents[3]), _job['packages']]
import numpy as np
from caesrbench.tasks.d1_5_street.data import sha256, write_json


def worker(job):
    import bpy
    from caesrbench.domains.native_worker import render_views
    bpy.ops.wm.open_mainfile(filepath=job['source'], use_scripts=False)
    scene = bpy.data.scenes.get('main_scene') or bpy.data.scenes['caesrbench_scene']
    bpy.context.window.scene = scene
    scene.frame_set(1)
    if scene.cycles.dicing_camera is None:
        scene.cycles.dicing_camera = scene.camera
    for material in bpy.data.materials:
        name = material.name.lower()
        material.pass_index = (4 if any(k in name for k in ('water', 'river', 'fog')) else
                              1 if name == 'main_terrain' else
                              2 if any(k in name for k in ('pine', 'fir', 'bark', 'trunk', 'tree', 'twig', 'dead_branch')) else 3)
    receipts = render_views(scene, job['cameras'], job['output'], device=job.get('device', 'CPU'), geometry_only=True)
    write_json(Path(job['output'])/'receipt.json', dict(views=receipts, frame=1, source_sha256=sha256(job['source'])))


def surface_pass(raw, camera):
    depth = raw['depth']
    position, normal = raw['position'], raw['normal']
    pose = np.asarray(camera['world_from_camera'])
    local = (position-pose[:3, 3])@pose[:3, :3]
    y, x = np.indices(depth.shape)
    z = np.maximum(local[:, :, 2], 1e-10)
    u = camera['fx']*local[:, :, 0]/z+camera['cx']
    v = camera['fy']*local[:, :, 1]/z+camera['cy']
    valid = (depth > 0) & (local[:, :, 2] > 0) & np.isfinite(position).all(2)
    valid &= (np.abs(u-(x+.5)) < 1.5) & (np.abs(v-(y+.5)) < 1.5)
    valid &= np.abs(local[:, :, 2]-depth) < .01+.001*depth
    valid &= (np.linalg.norm(normal, axis=2) > .9) & np.isin(raw['labels'], [0, 1, 2])
    return dict(raw, surface_valid=valid, silhouette=depth > 0)


def finalize(case, render_root):
    case, render_root = Path(case), Path(render_root)
    reference = json.loads((case/'private/reference.json').read_text())
    destination = case/'private/native_geometry'
    destination.mkdir(exist_ok=True)
    rows = []
    for camera in reference['cameras']['inputs'] + reference['cameras']['hidden']:
        matches = list(render_root.glob('worker_*/'+camera['id']+'.npz'))
        if len(matches) != 1:
            raise ValueError('Missing or duplicate native geometry render')
        with np.load(matches[0], allow_pickle=False) as archive:
            data = surface_pass({key: archive[key] for key in archive.files}, camera)
        path = destination/(camera['id']+'.npz')
        np.savez_compressed(path, **data)
        camera['geometry_auxiliary'] = 'private/native_geometry/'+path.name
        camera['geometry_auxiliary_sha256'] = sha256(path)
        rows.append(dict(id=camera['id'], surface_fraction=float(data['surface_valid'].mean()),
                         valid_pixels=int(data['surface_valid'].sum())))
    reference['geometry_pipeline'] = 'native-single-sample-v1'
    from .scoring import VERSION
    from ..d1_common.metrics import VERSION as METRIC_VERSION
    reference.update(score_version=VERSION, scoring_version=VERSION, scoring_profile=METRIC_VERSION)
    write_json(case/'private/reference.json', reference)
    write_json(destination/'audit.json', dict(version='native-single-sample-v1', snapshot=reference['snapshot'],
        views=rows, policy='unfiltered Z and single-sample Position/Normal/material from one ray; no RGB change', scientific_admission=False))
    from .prepare_scoring import prepare
    return prepare(case)


def prepare(case, source, output, *, blender, packages, workers=4, threads=8):
    from caesrbench.tasks.d1_common.oracle_scene import blender_executable
    blender = blender_executable(blender)
    case, source, output = Path(case).resolve(), Path(source).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    reference = json.loads((case/'private/reference.json').read_text())
    cameras = reference['cameras']['inputs'] + reference['cameras']['hidden']
    def run(index):
        folder = output/f'worker_{index:02}'
        folder.mkdir()
        job = dict(source=str(source), output=str(folder), cameras=cameras[index::workers], packages=str(Path(packages).resolve()))
        config = output/f'job_{index:02}.json'
        write_json(config, job)
        with (output/f'worker_{index:02}.log').open('w') as log:
            subprocess.run([str(blender), '--background', '--factory-startup', '--disable-autoexec', '-t', str(threads),
                            '--python-exit-code', '2', '--python', str(Path(__file__).resolve()), '--', str(config)],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=7200)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(run, range(workers)))
    return finalize(case, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case')
    parser.add_argument('source')
    parser.add_argument('output')
    parser.add_argument('--blender', required=True)
    parser.add_argument('--packages', required=True)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--threads', type=int, default=8)
    args = vars(parser.parse_args())
    print(json.dumps(prepare(**args), indent=2))


if __name__ == '__main__':
    if '--' in sys.argv:
        job = json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text())
        sys.path[:0] = [str(Path(__file__).resolve().parents[3]), job['packages']]
        from caesrbench.tasks.d1_5_street.geometry_reference import worker
        worker(job)
    else:
        main()
