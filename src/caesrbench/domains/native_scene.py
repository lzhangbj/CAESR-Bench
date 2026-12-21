"""D1.5 native artifact envelope. This module never opens a Blender file."""
import hashlib
import json
from pathlib import Path

VERSION = 'd1.5-native-artifact-v1'
PACKAGE_BYTES = 4 * 1024**3  # Source submission allowance.
from .scene_limits import CAPTURE_BYTES
METADATA_BYTES = CAPTURE_BYTES


def freeze_time(scene):
    """Freeze evaluated frame-1 animation channels and scene-time node inputs.

    This does not bake simulations or constraints; those still need explicit
    baking and are rejected by the independent native worker if left active.
    """
    import bpy
    scene.frame_set(1)
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    matrices = {obj.name: obj.evaluated_get(graph).matrix_world.copy()
                for obj in scene.objects if obj.animation_data}
    trees = list(bpy.data.node_groups)
    trees += [item.node_tree for item in list(bpy.data.materials)+list(bpy.data.worlds) if item.use_nodes]
    for tree in trees:
        for node in list(tree.nodes):
            if node.bl_idname == 'GeometryNodeInputSceneTime':
                for socket in node.outputs:
                    value = tree.nodes.new('ShaderNodeValue')
                    value.outputs[0].default_value = 1 if socket.name == 'Frame' else scene.render.fps_base/scene.render.fps
                    for link in list(socket.links):
                        tree.links.new(value.outputs[0], link.to_socket)
                tree.nodes.remove(node)
        tree.animation_data_clear()
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.worlds, bpy.data.scenes,
                       bpy.data.meshes, bpy.data.lights, bpy.data.cameras):
        for block in collection:
            if getattr(block, 'animation_data', None):
                block.animation_data_clear()
    for name, matrix in matrices.items():
        bpy.data.objects[name].matrix_world = matrix


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            result.update(chunk)
    return result.hexdigest()


def read_capture(path, image_sizes):
    from .mesh_scene import validate_camera
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > METADATA_BYTES:
        raise ValueError('Invalid native metadata file')
    record = json.loads(path.read_text())
    if set(record) != {'version', 'scene', 'sha256', 'bytes', 'cameras'} or record['version'] != VERSION:
        raise ValueError('Invalid native artifact version/fields')
    if record['scene'] != 'scene.blend' or type(record['bytes']) is not int or not 0 < record['bytes'] <= CAPTURE_BYTES:
        raise ValueError('Invalid native scene bounds')
    scene = path.parent / 'scene.blend'
    if (scene.is_symlink() or not scene.is_file() or scene.stat().st_size != record['bytes']
            or scene.stat().st_size + path.stat().st_size > CAPTURE_BYTES or digest(scene) != record['sha256']):
        raise ValueError('Native scene hash/size mismatch')
    cameras = record['cameras']
    if type(cameras) is not list or len(cameras) != len(image_sizes) or {c['id'] for c in cameras} != set(image_sizes):
        raise ValueError('Native input camera inventory mismatch')
    calibration = None
    for camera in cameras:
        width, height = image_sizes[camera['id']]
        validate_camera(camera, width=width, height=height)
        values = [camera[k] for k in ('fx', 'fy', 'cx', 'cy', 'skew', 'distortion')]
        if calibration is not None and values != calibration:
            raise ValueError('D1.5 requires shared intrinsics')
        if camera['skew'] != 0 or any(camera['distortion']) or abs(camera['fx'] - camera['fy']) > 1e-6:
            raise ValueError('Native v1 supports square-pixel undistorted perspective cameras')
        calibration = values
    return record


def capture_scene(output, image_sizes):
    """Untrusted builder convenience, independently checked in the render worker."""
    import bpy
    from . import scene_sdk
    from .native_worker import audit_scene
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.frame_set(1)
    collision = bpy.data.scenes.get('caesrbench_scene')
    if collision is not None and collision != scene:
        collision.name = '_unselected_caesrbench_scene'
    scene.name = 'caesrbench_scene'
    cameras = [scene_sdk.camera_record(key, obj, *image_sizes[key], calibration=calibration)
               for key, (obj, calibration) in scene_sdk._cameras.items()]
    anchor = scene.camera or next((obj for obj, _ in scene_sdk._cameras.values()), None)
    if anchor is None:
        raise ValueError('Register a camera before capturing the native scene')
    fixed = anchor.copy()
    fixed.data = anchor.data.copy()
    fixed.name = '_caesrbench_dicing_anchor'
    scene.collection.objects.link(fixed)
    scene.cycles.dicing_camera = fixed
    audit_scene(scene, require_packed=False)
    # Pack eligible resources and explicitly reject unsupported external caches.
    bpy.ops.file.pack_all()
    for image in bpy.data.images:
        if image.source in {'FILE', 'GENERATED'} and not image.packed_file:
            image.pack()
    audit_scene(scene, require_packed=True)
    bpy.context.preferences.filepaths.save_version = 0
    target = output.parent / 'scene.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(target.resolve()), compress=True)
    record = dict(version=VERSION, scene='scene.blend', sha256=digest(target),
                  bytes=target.stat().st_size, cameras=cameras)
    output.write_text(json.dumps(record, allow_nan=False) + '\n')
    read_capture(output, image_sizes)
