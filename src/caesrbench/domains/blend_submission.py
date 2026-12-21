"""Direct D1 scene packages and their trusted, script-free Blender loader.

Reading metadata is pure Python. Opening .blend files is untrusted work and must
still happen in an isolated, offline Blender worker with autoexec disabled.
"""
import copy
import json
import math
from pathlib import Path
import re

VERSION = 'd1-blend-scene-v1'
METADATA_BYTES = 512 * 1024 * 1024  # Default task total; native tasks use 4 GiB.


def _name(value, label):
    if not isinstance(value, str) or not value or len(value.encode('utf-8')) > 1024 or '\x00' in value:
        raise ValueError(label + ' must be a nonempty Blender name or image ID')
    return value


def validate_scene_metadata(metadata, *, task_id=None, image_sizes=None):
    """Validate the versioned scene/camera/person selection without importing bpy."""
    if type(metadata) is not dict or not {'version', 'scene', 'cameras'} <= metadata.keys():
        raise ValueError('scene.json requires version, scene and cameras')
    if set(metadata) - {'version', 'scene', 'cameras', 'people', 'context'}:
        raise ValueError('Unknown scene.json field')
    if metadata['version'] != VERSION:
        raise ValueError('Unsupported scene.json version')
    _name(metadata['scene'], 'Scene')
    cameras = metadata['cameras']
    if type(cameras) is not dict or not cameras:
        raise ValueError('cameras must be a nonempty image ID to camera mapping')
    if image_sizes is not None and set(cameras) != set(image_sizes):
        raise ValueError('Camera IDs must exactly match the input image IDs')
    for image_id, record in cameras.items():
        _name(image_id, 'Image ID')
        if type(record) is not dict or 'object' not in record or set(record) - {'object', 'calibration'}:
            raise ValueError('Camera record requires object and optional calibration')
        _name(record['object'], 'Camera object')
        if 'calibration' in record:
            calibration = record['calibration']
            if type(calibration) is not dict or set(calibration) != set('fx fy cx cy skew distortion'.split()):
                raise ValueError('Calibration requires fx, fy, cx, cy, skew, distortion')
            distortion = calibration['distortion']
            if type(distortion) is not list or len(distortion) != 5:
                raise ValueError('Distortion must be [k1,k2,k3,p1,p2]')
            values = [calibration[key] for key in ('fx', 'fy', 'cx', 'cy', 'skew')] + distortion
            try:
                finite = all(type(v) in (float, int) and math.isfinite(v) for v in values)
            except OverflowError:
                finite = False
            if not finite:
                raise ValueError('Camera calibration must be finite numeric values')
            if calibration['fx'] <= 0 or calibration['fy'] <= 0:
                raise ValueError('Camera focal lengths must be positive')
    if task_id == 'D1.4' and not {'people', 'context'} <= metadata.keys():
        raise ValueError('D1.4 requires people and context bindings in scene.json')
    people = metadata.get('people', {})
    context = metadata.get('context', [])
    if type(people) is not dict or (task_id == 'D1.4' and not people) or type(context) is not list:
        raise ValueError('people must map person IDs to mesh names; context must list mesh names')
    used = set()
    for person, names in people.items():
        if not isinstance(person, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', person):
            raise ValueError('Invalid person ID')
        if type(names) is not list or not names:
            raise ValueError('Each person needs at least one mesh object')
        for name in names:
            _name(name, 'Person mesh')
            if name in used:
                raise ValueError('Duplicate or overlapping person/context mesh binding')
            used.add(name)
    for name in context:
        _name(name, 'Context mesh')
        if name in used:
            raise ValueError('Duplicate or overlapping person/context mesh binding')
        used.add(name)
    return copy.deepcopy(metadata)


def read_scene_metadata(root, *, task_id=None, image_sizes=None, package_bytes=None):
    root = Path(root)
    limit = package_bytes if package_bytes is not None else (4 * 1024**3 if task_id in ('D1.3', 'D1.5') else METADATA_BYTES)
    path = root / 'scene.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError('scene.json must be a regular file within the total submission byte allowance')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate scene.json key')
            result[key] = value
        return result
    try:
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('scene.json exceeds total submission byte allowance')
        metadata = json.loads(raw, object_pairs_hook=pairs)
    except (RecursionError, OverflowError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid scene.json') from exc
    return validate_scene_metadata(metadata, task_id=task_id, image_sizes=image_sizes)


def _local_resource(filepath, root, *, label):
    """Resolve Blender-relative resources, rejecting links and package escapes."""
    if not filepath or '\x00' in filepath:
        raise ValueError('Missing resource path: ' + label)
    path = Path(filepath[2:] if filepath.startswith('//') else filepath)
    if not path.is_absolute():
        path = root / path
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError('Resource must be packed or included inside the package: ' + label) from exc
    current = root
    for component in relative.parts:
        if component in {'.', '..'}:
            raise ValueError('Unsafe dependency path: ' + label)
        current = current / component
        if current.is_symlink():
            raise ValueError('Dependency symlinks are not allowed: ' + label)
    if not current.is_file():
        raise ValueError('Missing package dependency: ' + label)
    return current


def audit_submission_scene(scene, root, *, embed_resources=False):
    """Reject dynamic/code-bearing resources before evaluating the selected frame.

    This common gate supplements, rather than replaces, each task's material and
    geometry audit. Packed images and fonts may retain their original path names.
    """
    import bpy
    root = Path(root).resolve()
    for name in ('libraries', 'cache_files', 'movieclips', 'volumes', 'sounds'):
        if getattr(bpy.data, name, ()):
            raise ValueError('Static D1 scenes cannot use external libraries, caches, movies, volumes or sounds')
    trees = []
    external_ies = []
    # Discover all ID collections so animation in less common datablocks is not
    # missed. Include embedded node trees, which are not in bpy.data.node_groups.
    for prop in bpy.data.bl_rna.properties:
        if prop.type != 'COLLECTION':
            continue
        for block in getattr(bpy.data, prop.identifier):
            animation = getattr(block, 'animation_data', None)
            if animation and (animation.action or animation.drivers or animation.nla_tracks):
                raise ValueError('Bake animation and drivers before submission: ' + block.name)
            tree = getattr(block, 'node_tree', None)
            if tree:
                trees.append(tree)
    trees.extend(bpy.data.node_groups)
    for text in bpy.data.texts:
        if text.use_module:
            raise ValueError('Auto-register text scripts are forbidden')
    visited = set()
    for tree in trees:
        if tree.as_pointer() in visited:
            continue
        visited.add(tree.as_pointer())
        animation = tree.animation_data
        if animation and (animation.action or animation.drivers or animation.nla_tracks):
            raise ValueError('Animated node trees are unsupported')
        for node in tree.nodes:
            if node.type == 'GROUP' and node.node_tree:
                trees.append(node.node_tree)
            if node.bl_idname.startswith('GeometryNodeImport') or node.bl_idname in {'ShaderNodeScript', 'GeometryNodeInputSceneTime',
                                 'GeometryNodeInputActiveCamera', 'GeometryNodeSimulationInput',
                                 'GeometryNodeSimulationOutput', 'GeometryNodeBake', 'CompositorNodeOutputFile'}:
                raise ValueError('Scripted, dynamic or file-writing nodes are unsupported: ' + node.bl_idname)
            if node.type == 'TEX_IES' and node.mode == 'EXTERNAL':
                external_ies.append((node, _local_resource(node.filepath, root, label='IES profile')))
            if tree.bl_idname == 'GeometryNodeTree' and 'Camera' in node.bl_idname:
                raise ValueError('Bake camera-dependent geometry before submission')
    for obj in bpy.data.objects:
        if obj.constraints or obj.particle_systems:
            raise ValueError('Bake constraints and particle systems before submission')
        if any(mod.type in {'CLOTH', 'FLUID', 'SOFT_BODY', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE', 'OCEAN', 'DYNAMIC_PAINT'} for mod in obj.modifiers):
            raise ValueError('Bake simulation and external-cache modifiers before submission')
    for other_scene in bpy.data.scenes:
        if (other_scene.sequence_editor and other_scene.sequence_editor.strips) or other_scene.rigidbody_world:
            raise ValueError('Remove sequencer strips and rigid-body simulations before submission')
    for image in bpy.data.images:
        if image.type in {'RENDER_RESULT', 'COMPOSITING'}:
            continue
        if image.source not in {'FILE', 'GENERATED'}:
            raise ValueError('Only static images are supported')
        if image.source == 'FILE' and not image.packed_file:
            _local_resource(image.filepath, root, label=image.name)
    for font in bpy.data.fonts:
        if font.filepath != '<builtin>' and not font.packed_file:
            _local_resource(font.filepath, root, label=font.name)
    if embed_resources:
        # Blender's pack_all does not embed external IES shader profiles. Copy
        # only validated package-local text into inert internal text datablocks
        # so native captures no longer depend on the submission mount.
        embedded = {}
        for node, path in external_ies:
            if path not in embedded:
                try:
                    contents = path.read_text(encoding='utf-8')
                except UnicodeError as exc:
                    raise ValueError('IES profile must be UTF-8/ASCII text') from exc
                text = bpy.data.texts.new('_caesrbench_ies_' + path.name)
                text.write(contents)
                text.use_module = False
                embedded[path] = text
            node.mode = 'INTERNAL'
            node.ies = embedded[path]
            node.filepath = ''


def load_blend_submission(root, sdk, *, task_id=None, image_sizes=None):
    """Load a completed scene; never import or execute submitted Python code."""
    import bpy
    root = Path(root).resolve()
    if any((root / name).exists() for name in ('build_scene.py', 'setup_build.py')):
        raise ValueError('D1 requires scene.blend; Python build entry points are obsolete')
    metadata = read_scene_metadata(root, task_id=task_id, image_sizes=image_sizes)
    blend = root / 'scene.blend'
    if blend.is_symlink() or not blend.is_file():
        raise ValueError('scene.blend must be a regular file')
    bpy.context.preferences.filepaths.use_scripts_auto_execute = False
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    scene = bpy.data.scenes.get(metadata['scene'])
    if scene is None:
        raise ValueError('Declared Blender scene does not exist')
    bpy.context.window.scene = scene
    audit_submission_scene(scene, root, embed_resources=True)
    scene.frame_set(1)
    sdk._cameras.clear()
    for obj in bpy.data.objects:
        for key in ('caesrbench_person_id', 'caesrbench_context'):
            if key in obj:
                del obj[key]
    for image_id, record in metadata['cameras'].items():
        obj = scene.objects.get(record['object'])
        if obj is None:
            raise ValueError('Camera object is missing from the selected scene: ' + record['object'])
        sdk.register_camera(image_id, obj, record.get('calibration'))
    for person, names in metadata.get('people', {}).items():
        objects = [scene.objects.get(name) for name in names]
        if any(obj is None for obj in objects):
            raise ValueError('Person binding references a missing scene object')
        sdk.register_person(person, objects)
    objects = [scene.objects.get(name) for name in metadata.get('context', [])]
    if any(obj is None for obj in objects):
        raise ValueError('Context binding references a missing scene object')
    sdk.register_context(objects)
    if task_id == 'D1.4':
        if any(obj.type == 'MESH' and 'caesrbench_person_id' not in obj and not obj.get('caesrbench_context', False)
               for obj in scene.objects):
            raise ValueError('D1.4 requires an explicit person or context binding for every mesh')
    bpy.context.view_layer.update()
    return metadata


def save_submission(directory, sdk):
    """Save a completed static scene and registration metadata during development.

    The package command creates submission.json after summary.md and any task
    sidecars (for example bodies.json) have been written.
    """
    import bpy
    root = Path(directory)
    if root.is_symlink():
        raise ValueError('Submission directory must not be a symlink')
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    for name in ('scene.blend', 'scene.json'):
        if (root / name).is_symlink():
            raise ValueError('Submission output must not be a symlink')
    scene = bpy.context.scene
    cameras = {}
    for image_id, (obj, calibration) in sdk._cameras.items():
        if scene.objects.get(obj.name) != obj:
            raise ValueError('Registered cameras must belong to the selected scene')
        cameras[image_id] = {'object': obj.name}
        if calibration is not None:
            cameras[image_id]['calibration'] = copy.deepcopy(calibration)
    people, context = {}, []
    for obj in scene.objects:
        person = obj.get('caesrbench_person_id')
        if person is not None:
            people.setdefault(person, []).append(obj.name)
        elif obj.get('caesrbench_context', False):
            context.append(obj.name)
    metadata = dict(version=VERSION, scene=scene.name, cameras=cameras)
    if people or context:
        metadata.update(people=people, context=context)
    validate_scene_metadata(metadata)
    bpy.ops.file.pack_all()
    # pack_all excludes GENERATED images; without explicit packing, painted or
    # programmatically assigned pixels revert to generator defaults on reload.
    for image in bpy.data.images:
        if (image.source in {'FILE', 'GENERATED'} and image.type not in {'RENDER_RESULT', 'COMPOSITING'}
                and (not image.packed_file or image.is_dirty)):
            image.pack()
    audit_submission_scene(scene, root, embed_resources=True)
    scene.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(root / 'scene.blend'), compress=True)
    (root / 'scene.json').write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + '\n')
    return metadata
