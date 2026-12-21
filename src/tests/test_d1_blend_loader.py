"""Real Blender boundary regression tests using only trusted tiny fixtures.

Set CAESRBENCH_TEST_BLENDER to run elsewhere; these do not launch cloud workers.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


def blender_binary():
    candidates = [os.environ.get('CAESRBENCH_TEST_BLENDER'), shutil.which('blender'),
                  '/tmp/caesrbench-blender/blender-4.5.3-linux-x64/blender',
                  str(ROOT/'.cache/c05v-blender-final/rootfs/opt/blender/blender')]
    return next((p for p in candidates if p and Path(p).is_file()), None)


def run_blender(binary, expression):
    return subprocess.run([binary, '--background', '--factory-startup', '--disable-autoexec',
                           '--python-exit-code', '2', '--python-expr', expression],
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})


@pytest.fixture(scope='module')
def scenes(tmp_path_factory):
    binary = blender_binary()
    if not binary:
        pytest.skip('Blender executable unavailable')
    folder = tmp_path_factory.mktemp('direct-blend')
    expression = '''import bpy,sys,json
from pathlib import Path
sys.path.insert(0,SOURCE)
from caesrbench.domains import scene_sdk
root=Path(DESTINATION)
for kind in ('good','autoexec','driver','missing_texture','outside_texture'):
 bpy.ops.wm.read_factory_settings(use_empty=True)
 scene_sdk._cameras.clear()
 bpy.ops.mesh.primitive_cube_add()
 body=bpy.context.object;body.name='Body'
 data=bpy.data.cameras.new('Camera');camera=bpy.data.objects.new('Camera',data)
 bpy.context.scene.collection.objects.link(camera)
 camera.location=(0,-5,3)
 scene_sdk.register_camera('image_00',camera)
 scene_sdk.register_person('person_0',[body])
 scene_sdk.save_submission(root/kind)
 if kind=='autoexec':
  text=bpy.data.texts.new('startup.py');text.use_module=True
  text.write('from pathlib import Path\\nPath('+repr(str(root/'AUTOEXEC_FIRED'))+').write_text("BAD")')
 elif kind=='driver':
  body.driver_add('location',0).driver.expression='1'
 elif kind in ('missing_texture','outside_texture'):
  image=bpy.data.images.new('External',1,1)
  image.filepath='//missing.png' if kind=='missing_texture' else '/etc/passwd'
  image.source='FILE';image.use_fake_user=True
 bpy.ops.wm.save_as_mainfile(filepath=str(root/kind/'scene.blend'),compress=True)
'''.replace('SOURCE', repr(str(ROOT/'src'))).replace('DESTINATION', repr(str(folder)))
    result = run_blender(binary, expression)
    assert result.returncode == 0, result.stdout + result.stderr
    return binary, folder


def load(scenes, kind, *, task='D1.2', image_ids=('image_00',)):
    binary, folder = scenes
    expression = '''import sys
sys.path.insert(0,SOURCE)
from caesrbench.domains import scene_sdk
from caesrbench.domains.blend_submission import load_blend_submission
load_blend_submission(PACKAGE,scene_sdk,task_id=TASK,image_sizes=SIZES)
print('DIRECT_SCENE_LOADED')
'''.replace('SOURCE', repr(str(ROOT/'src'))).replace('PACKAGE', repr(str(folder/kind))).replace('TASK', repr(task)).replace('SIZES', repr({i: [64, 64] for i in image_ids}))
    return run_blender(binary, expression)


def test_valid_saved_scene_loads(scenes):
    result = load(scenes, 'good')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'DIRECT_SCENE_LOADED' in result.stdout


@pytest.mark.parametrize('kind,error', (
    ('autoexec', 'Auto-register text scripts'),
    ('driver', 'Bake animation and drivers'),
    ('missing_texture', 'Missing package dependency'),
    ('outside_texture', 'Resource must be packed'),
))
def test_unsafe_native_scene_is_rejected(scenes, kind, error):
    result = load(scenes, kind)
    assert result.returncode != 0
    assert error in result.stdout + result.stderr
    assert not (scenes[1]/'AUTOEXEC_FIRED').exists()


def test_missing_required_input_camera_is_rejected(scenes):
    result = load(scenes, 'good', image_ids=('image_00', 'image_01'))
    assert result.returncode != 0
    assert 'input image IDs' in result.stdout + result.stderr


@pytest.mark.parametrize('change,error', (
    (lambda d: d.update(scene='Absent'), 'Declared Blender scene does not exist'),
    (lambda d: d['cameras']['image_00'].update(object='Absent'), 'Camera object is missing'),
    (lambda d: d['cameras']['image_00'].update(object='Body'), 'camera'),
    (lambda d: d.update(people={'person_0': ['Absent']}), 'missing scene object'),
))
def test_declared_scene_objects_must_exist_with_correct_types(scenes, tmp_path, change, error):
    binary, folder = scenes
    package = tmp_path/'submission'
    shutil.copytree(folder/'good', package)
    metadata = json.loads((package/'scene.json').read_text())
    change(metadata)
    (package/'scene.json').write_text(json.dumps(metadata))
    result = load((binary, tmp_path), 'submission')
    assert result.returncode != 0
    assert error.lower() in (result.stdout + result.stderr).lower()


def test_human_mesh_cannot_be_unbound(scenes, tmp_path):
    binary, folder = scenes
    package = tmp_path/'submission'
    shutil.copytree(folder/'good', package)
    expression = (
        'import bpy;bpy.ops.wm.open_mainfile(filepath='+repr(str(package/'scene.blend'))+',use_scripts=False);'
        'bpy.ops.mesh.primitive_cube_add();bpy.context.object.name="UnboundContext";'
        'bpy.ops.wm.save_as_mainfile(filepath='+repr(str(package/'scene.blend'))+',compress=True)'
    )
    prepared = run_blender(binary, expression)
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    result = load((binary, tmp_path), 'submission', task='D1.4')
    assert result.returncode != 0
    assert 'explicit person or context binding' in result.stdout + result.stderr


def test_save_helper_preserves_unsaved_generated_image_pixels(scenes, tmp_path):
    binary, _ = scenes
    expression = '''import bpy,sys
from pathlib import Path
sys.path.insert(0,SOURCE)
from caesrbench.domains import scene_sdk
from caesrbench.domains.blend_submission import load_blend_submission
bpy.ops.wm.read_factory_settings(use_empty=True)
camera_data=bpy.data.cameras.new('Camera');camera=bpy.data.objects.new('Camera',camera_data)
bpy.context.scene.collection.objects.link(camera)
scene_sdk.register_camera('image_00',camera)
image=bpy.data.images.new('UnsavedPixels',1,1);image.use_fake_user=True
image.pixels=[.2,.4,.6,1]
assert image.source=='GENERATED'
scene_sdk.save_submission(DESTINATION)
load_blend_submission(DESTINATION,scene_sdk,image_sizes={'image_00':[64,64]})
pixels=list(bpy.data.images['UnsavedPixels'].pixels)
assert all(abs(a-b)<.005 for a,b in zip(pixels,[.2,.4,.6,1])),pixels
print('GENERATED_PIXELS_PRESERVED')
'''.replace('SOURCE', repr(str(ROOT/'src'))).replace('DESTINATION', repr(str(tmp_path/'submission')))
    result = run_blender(binary, expression)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'GENERATED_PIXELS_PRESERVED' in result.stdout


def test_local_ies_dependency_is_embedded_before_native_capture(scenes, tmp_path):
    binary, _ = scenes
    expression = '''import bpy,sys
from pathlib import Path
sys.path.insert(0,SOURCE)
from caesrbench.domains import scene_sdk
from caesrbench.domains.blend_submission import load_blend_submission
root=Path(DESTINATION);(root/'assets').mkdir(parents=True)
(root/'assets/light.ies').write_text('IESNA:LM-63-1995\\nTILT=NONE\\n1 1000 1 2 1 1 1 0 0 0\\n1 1 1\\n0 180\\n0\\n100 100\\n')
bpy.ops.wm.read_factory_settings(use_empty=True)
camera_data=bpy.data.cameras.new('Camera');camera=bpy.data.objects.new('Camera',camera_data)
bpy.context.scene.collection.objects.link(camera)
scene_sdk.register_camera('image_00',camera)
light=bpy.data.lights.new('Light','POINT');light.use_nodes=True
node=light.node_tree.nodes.new('ShaderNodeTexIES');node.mode='EXTERNAL';node.filepath='//assets/light.ies'
light.use_fake_user=True
# Authored package: no save helper, so the preparation loader must embed IES.
bpy.ops.wm.save_as_mainfile(filepath=str(root/'scene.blend'),compress=True)
(root/'scene.json').write_text('{"version":"d1-blend-scene-v1","scene":"Scene","cameras":{"image_00":{"object":"Camera"}}}')
load_blend_submission(root,scene_sdk,image_sizes={'image_00':[64,64]})
node=next(n for n in bpy.data.lights['Light'].node_tree.nodes if n.type=='TEX_IES')
assert node.mode=='INTERNAL' and node.ies.as_string().startswith('IESNA:')
assert not node.ies.use_module
print('IES_EMBEDDED')
'''.replace('SOURCE', repr(str(ROOT/'src'))).replace('DESTINATION', repr(str(tmp_path/'submission')))
    result = run_blender(binary, expression)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'IES_EMBEDDED' in result.stdout
