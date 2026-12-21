"""Shared, data-only CUDA renderer for D2 preparation, previews and judging.

Only the constant worker executes in Blender. Submitted meshes enter as checked
JSON, never Python. A missing GPU or failed render is an error, not a CPU fallback.
"""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import numpy as np

PROFILE = 'blender-cycles-v1'
DEFAULT_SETTINGS = dict(device='CUDA', samples=64, cpu_threads=2,
                        denoise=False, view_transform='Standard')


def validate_settings(settings=None):
    if settings is not None and type(settings) is not dict:
        raise ValueError('Render settings must be an object')
    value = {**DEFAULT_SETTINGS, **(settings or {})}
    if set(value) != set(DEFAULT_SETTINGS):
        raise ValueError('Unsupported reconstruction render settings')
    if value['device'] != 'CUDA':
        raise ValueError('D2 rendering requires CUDA; CPU fallback is prohibited')
    for key, maximum in [('samples', 4096), ('cpu_threads', 32)]:
        if type(value[key]) is not int or not 1 <= value[key] <= maximum:
            raise ValueError('Invalid reconstruction render setting: ' + key)
    if type(value['denoise']) is not bool or value['view_transform'] != 'Standard':
        raise ValueError('D2 rendering requires a boolean denoise and Standard view transform')
    return value


def scene_with_context(state, context=None):
    scene = deepcopy(state['scene'])
    from .procedural_materials import VERSION, promote
    if scene['version'] == VERSION or (context is not None and context['version'] == VERSION):
        scene = promote(scene)
        if context is not None:
            context = promote(context)
    if context is not None:
        offset = len(scene['materials'])
        scene['materials'].extend(deepcopy(context['materials']))
        scene['lights'] = deepcopy(context['lights'])
        scene['environment'] = deepcopy(context['environment'])
        for mesh in deepcopy(context['meshes']):
            mesh['materials'] = [i + offset for i in mesh['materials']]
            scene['meshes'].append(mesh)
    # Valid unit normals rotated in float64 can exceed +/-1 by a few ulps.
    # Snap only representational roundoff in this derived world scene; malformed
    # normals still fail the strict mesh validator below.
    for mesh in scene['meshes']:
        normals = np.asarray(mesh['normals'], dtype=float)
        if np.isfinite(normals).all() and np.all(np.abs(normals) <= 1 + 1e-12):
            mesh['normals'] = np.clip(normals, -1., 1.).tolist()
    return scene


WORKER = '''import json, sys
sys.dont_write_bytecode=True
from pathlib import Path
import bpy
if bpy.app.version != (4, 5, 3):
    raise RuntimeError('D2 requires Blender 4.5.3 LTS')
args=sys.argv[sys.argv.index('--')+1:]
sys.path.insert(0,args[1])
from caesrbench.domains.mesh_renderer import load_scene, _render_pinhole
from caesrbench.domains.mesh_scene import validate_capture, validate_camera
from caesrbench.domains.reconstruction_render import validate_settings
job=json.loads(Path(args[0]).read_text())
settings=validate_settings(job['settings'])
for record in job['jobs']:
    validate_capture(record['scene'], [])
    validate_camera(record['camera'],width=record['width'],height=record['height'])
    scene=load_scene(record['scene'])
    scene.render.use_motion_blur=False
    bpy.ops.outliner.orphans_purge(do_recursive=True)
    _render_pinhole(scene,record['camera'],Path(record['output']),
                    width=record['width'],height=record['height'],**settings)
    devices=bpy.context.preferences.addons['cycles'].preferences.devices
    enabled=[d for d in devices if d.use]
    if scene.cycles.device!='GPU' or len(enabled)!=1 or enabled[0].type!='CUDA':
        raise RuntimeError('D2 render did not use exactly one CUDA GPU')
Path(args[2]).write_text(json.dumps({'device':'CUDA','jobs':len(job['jobs']),
    'blender_version':bpy.app.version_string,'settings':settings}))
'''


def render_states(jobs, *, settings=None, blender=None, timeout=1200):
    """Render calibrated rectified views, in bounded batches, on one visible GPU.

Each job contains state, context, camera, width and height. The timeout covers
all Blender batches in this call. CPU geometric masks are computed separately.
"""
    from PIL import Image
    settings = validate_settings(settings)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 7200:
        raise ValueError('Invalid reconstruction render timeout')
    if not jobs:
        return []
    binary = blender or os.environ.get('CAESRBENCH_BLENDER') or shutil.which('blender')
    if not binary and Path('/opt/blender/blender').is_file():
        binary = '/opt/blender/blender'
    if not binary:
        raise RuntimeError('Blender CUDA renderer unavailable; no CPU fallback')
    deadline = time.monotonic() + timeout
    images = []
    from .mesh_scene import validate_capture, validate_camera
    package_root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix='d2-cuda-render-') as directory:
        root = Path(directory)
        worker = root/'worker.py'; worker.write_text(WORKER)
        for start in range(0, len(jobs), 8):
            records = []
            for i, job in enumerate(jobs[start:start+8]):
                camera = {k: job['camera'][k] for k in
                          ('id', 'fx', 'fy', 'cx', 'cy', 'skew', 'distortion', 'world_from_camera')}
                if camera['skew'] or any(camera['distortion']):
                    raise ValueError('D2 CUDA rendering requires rectified zero-skew cameras')
                for key in ('width', 'height'):
                    if type(job[key]) is not int or not 1 <= job[key] <= 4096:
                        raise ValueError('Invalid reconstruction image dimensions')
                validate_camera(camera, width=job['width'], height=job['height'])
                scene = scene_with_context(job['state'], job.get('context'))
                validate_capture(scene, [])
                records.append(dict(scene=scene, camera=camera, width=job['width'], height=job['height'],
                                    output=str(root/f'{i}.png')))
            data = root/'jobs.json'
            data.write_text(json.dumps(dict(settings=settings, jobs=records), allow_nan=False))
            receipt = root/'receipt.json'; receipt.unlink(missing_ok=True)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('D2 CUDA render exceeded its total timeout')
            with (root/'render.log').open('w') as log:
                result = subprocess.run([str(binary), '--background', '--factory-startup', '--disable-autoexec',
                    '--python-exit-code', '1', '--python', str(worker), '--', str(data), str(package_root), str(receipt)],
                    stdout=log, stderr=subprocess.STDOUT, timeout=remaining,
                    env={**os.environ, 'PYTHONNOUSERSITE':'1', 'OMP_NUM_THREADS':str(settings['cpu_threads'])})
            if result.returncode or not receipt.is_file():
                raise RuntimeError('D2 CUDA render failed: ' + (root/'render.log').read_text()[-3000:])
            proof = json.loads(receipt.read_text())
            if (proof.get('device') != 'CUDA' or proof.get('jobs') != len(records)
                    or proof.get('settings') != settings or proof.get('blender_version') != '4.5.3 LTS'):
                raise RuntimeError('D2 CUDA render receipt mismatch')
            for record in records:
                with Image.open(record['output']) as image:
                    if image.size != (record['width'], record['height']):
                        raise RuntimeError('D2 CUDA image dimensions mismatch')
                    images.append(np.array(image.convert('RGB')))
    return images


def camera_at_time(records, camera_id, timestamp):
    """Resolve moving cameras by exposure; never silently use another timestamp."""
    if isinstance(records, dict):
        records = [dict(value, id=value.get('id', key)) if 'camera' not in value else value
                   for key, value in records.items()]
    matches = []
    for record in records:
        camera = record.get('camera', record)
        if camera['id'] == camera_id:
            matches.append((record.get('time', camera.get('time')), camera))
    if not matches:
        raise ValueError('Unknown camera: ' + camera_id)
    for exposure, camera in matches:
        if exposure is not None and math.isclose(exposure, timestamp, rel_tol=0, abs_tol=1e-9):
            return camera
    calibration = lambda c: {k: c.get(k) for k in
        ('fx','fy','cx','cy','skew','distortion','world_from_camera','width','height')}
    if all(calibration(camera) == calibration(matches[0][1]) for _, camera in matches):
        return matches[0][1]
    raise ValueError('Moving camera lacks calibration at requested time: ' + camera_id)
