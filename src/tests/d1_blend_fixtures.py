"""Opaque scene bytes for controller tests; Blender integration uses real files."""
import json


def write_scene_package(root, *, cameras=('image_00',)):
    root.mkdir(parents=True, exist_ok=True)
    (root/'scene.blend').write_bytes(b'BLENDER-v405opaque-test-fixture')
    (root/'scene.json').write_text(json.dumps({
        'version': 'd1-blend-scene-v1', 'scene': 'Scene',
        'cameras': {name: {'object': 'Camera_'+name} for name in cameras},
    }))
    (root/'summary.md').write_text('Opaque package fixture; never opened by Blender.\n')
    return root


def current_case_view(source, destination, task_id):
    """Refresh only a temporary public copy; keep private historical bytes intact."""
    import shutil
    from caesrbench.runtime.d1_stages import install_interface
    destination.mkdir(parents=True)
    shutil.copytree(source/'public', destination/'public')
    (destination/'private').symlink_to((source/'private').resolve(), target_is_directory=True)
    install_interface(destination/'public', task_id)
    return destination
