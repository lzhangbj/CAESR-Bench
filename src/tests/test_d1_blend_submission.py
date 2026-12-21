"""Acceptance invariants for final, data-only D1 scene submissions."""
import json
from pathlib import Path

import pytest

from d1_blend_fixtures import write_scene_package
from caesrbench.runtime import d1_submission
from caesrbench.tasks.d1_1_primitive_scene import blender_submission


def seal_package(root, task):
    return blender_submission.seal_package(root) if task == "D1.1" else d1_submission.seal_package(root, task)


def inspect_package(root, task):
    return blender_submission.inspect_package(root) if task == "D1.1" else d1_submission.inspect_package(root, task)

TASKS = ('D1.1', 'D1.2', 'D1.3', 'D1.4', 'D1.5')


def package(tmp_path, task):
    root = write_scene_package(tmp_path)
    if task == 'D1.4':
        metadata = json.loads((root/'scene.json').read_text())
        metadata.update(people={'person_0': ['Body']}, context=[])
        (root/'scene.json').write_text(json.dumps(metadata))
        (root/'bodies.json').write_text('{}')
    return root


@pytest.mark.parametrize('task', TASKS)
def test_direct_scene_is_accepted_and_manifest_binds_all_assets(tmp_path, task):
    root = package(tmp_path, task)
    (root/'assets').mkdir()
    texture = root/'assets/albedo.png'
    texture.write_bytes(b'opaque texture bytes')
    result = seal_package(root, task)
    manifest = json.loads((root/'submission.json').read_text())
    assert manifest['entrypoint'] == 'scene.blend'
    assert 'scene.blend' in result['files'] and 'scene.json' in result['files']
    assert inspect_package(root, task) == result
    texture.write_bytes(b'changed after acceptance')
    with pytest.raises(ValueError):
        inspect_package(root, task)


@pytest.mark.parametrize('task', TASKS)
def test_legacy_program_without_finished_scene_is_rejected(tmp_path, task):
    (tmp_path/'build_scene.py').write_text('raise RuntimeError("must never execute")\n')
    (tmp_path/'summary.md').write_text('Legacy program')
    with pytest.raises(ValueError):
        seal_package(tmp_path, task)


@pytest.mark.parametrize('name', ('build_scene.py', 'setup_build.py'))
def test_legacy_entry_scripts_cannot_be_added_to_direct_package(tmp_path, name):
    root = package(tmp_path, 'D1.2')
    (root/name).write_text('raise RuntimeError("must never execute")\n')
    with pytest.raises(ValueError):
        seal_package(root, 'D1.2')


@pytest.mark.parametrize('change', (
    lambda d: d.update(version='unknown'),
    lambda d: d.update(scene=''),
    lambda d: d.update(cameras={}),
    lambda d: d.update(cameras={'image_00': {'object': ''}}),
    lambda d: d.update(cameras={'image_00': {'object': 'Camera', 'execute': 'bad'}}),
    lambda d: d.update(unexpected='field'),
))
def test_malformed_scene_metadata_is_rejected_before_blender(tmp_path, change):
    root = package(tmp_path, 'D1.2')
    metadata = json.loads((root/'scene.json').read_text())
    change(metadata)
    (root/'scene.json').write_text(json.dumps(metadata))
    with pytest.raises(ValueError):
        seal_package(root, 'D1.2')


def test_duplicate_metadata_keys_are_rejected(tmp_path):
    root = package(tmp_path, 'D1.2')
    raw = (root/'scene.json').read_text()
    (root/'scene.json').write_text(raw.replace('"scene": "Scene"', '"scene": "Scene", "scene": "Other"'))
    with pytest.raises(ValueError):
        seal_package(root, 'D1.2')


def test_package_dependency_symlink_cannot_escape(tmp_path):
    root = package(tmp_path/'submission', 'D1.2')
    outside = tmp_path/'outside.png'
    outside.write_bytes(b'private')
    (root/'texture.png').symlink_to(outside)
    with pytest.raises(ValueError):
        seal_package(root, 'D1.2')


@pytest.mark.parametrize('cameras', (
    {'other_input': {'object': 'Camera'}},
    {'image_00': {'object': 'Camera'}, 'hidden_00': {'object': 'Hidden'}},
))
def test_metadata_must_bind_exact_public_image_ids(tmp_path, cameras):
    from caesrbench.domains.blend_submission import read_scene_metadata
    root = package(tmp_path, 'D1.2')
    metadata = json.loads((root/'scene.json').read_text())
    metadata['cameras'] = cameras
    (root/'scene.json').write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match='input image IDs'):
        read_scene_metadata(root, task_id='D1.2', image_sizes={'image_00': [64, 64]})


@pytest.mark.parametrize('people,context', (
    ({}, []),
    ({'person_0': []}, []),
    ({'person_0': ['Body'], 'person_1': ['Body']}, []),
    ({'person_0': ['Body']}, ['Body']),
    ({'invalid/person': ['Body']}, []),
))
def test_human_bindings_are_nonempty_and_unambiguous(tmp_path, people, context):
    root = package(tmp_path, 'D1.4')
    metadata = json.loads((root/'scene.json').read_text())
    metadata.update(people=people, context=context)
    (root/'scene.json').write_text(json.dumps(metadata))
    with pytest.raises(ValueError):
        seal_package(root, 'D1.4')


def test_human_body_sidecar_is_required(tmp_path):
    root = package(tmp_path, 'D1.4')
    (root/'bodies.json').unlink()
    with pytest.raises(ValueError):
        seal_package(root, 'D1.4')


@pytest.mark.parametrize('value', (True, float('nan'), float('inf'), -1))
def test_invalid_camera_calibration_is_rejected(tmp_path, value):
    root = package(tmp_path, 'D1.2')
    metadata = json.loads((root/'scene.json').read_text())
    metadata['cameras']['image_00']['calibration'] = dict(
        fx=value, fy=100, cx=32, cy=32, skew=0, distortion=[0]*5)
    (root/'scene.json').write_text(json.dumps(metadata))
    with pytest.raises(ValueError):
        seal_package(root, 'D1.2')


@pytest.mark.parametrize('task', ('D1.2', 'D1.3', 'D1.4', 'D1.5'))
def test_public_worker_accepts_direct_package_with_existing_namespace(tmp_path, task):
    import subprocess
    import sys
    from caesrbench.runtime.d1_stages import install_interface
    root = package(tmp_path/'submission', task)
    seal_package(root, task)
    public = tmp_path/'public'
    install_interface(public, task)
    script = (
        "import sys,types,runpy;"
        "module=types.ModuleType('caesrbench');module.__path__=[];sys.modules['caesrbench']=module;"
        "validator=runpy.run_path(sys.argv[1]);validator['inspect_package'](sys.argv[2])"
    )
    result = subprocess.run([sys.executable, '-I', '-c', script,
                             str(public/'interface/blender_submission.py'), str(root)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
