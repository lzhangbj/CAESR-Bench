"""D1.3 frozen native scene envelope. Reading metadata never opens a .blend."""
import hashlib
import json
from pathlib import Path

VERSION = 'd1.3-frozen-blend-v1'
PACKAGE_BYTES = 4 * 1024**3  # Source submission allowance.
from .scene_limits import CAPTURE_BYTES


def surface_triangle_mask(vertices, triangles):
    """Select finite nonzero-area world-space triangles, without an epsilon.

    The native scene and inspection arrays retain every authored face. Only
    numeric geometry scoring uses this mask; public validation shares the same
    admissibility rule and diagnostics without modifying the Blender mesh.
    """
    import numpy as np
    vertices, triangles = np.asarray(vertices), np.asarray(triangles)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or len(vertices) == 0
            or vertices.dtype.kind not in 'fi' or not np.isfinite(vertices).all()):
        raise ValueError('Invalid or nonfinite submitted geometry vertices')
    if (triangles.ndim != 2 or triangles.shape[1] != 3 or len(triangles) == 0
            or triangles.dtype.kind not in 'iu'
            or triangles.min() < 0 or triangles.max() >= len(vertices)):
        raise ValueError('Invalid submitted triangle indices or no submitted surfaces')
    vertices = vertices.astype(np.float64, copy=False)
    keep = np.empty(len(triangles), dtype=bool)
    for start in range(0, len(triangles), 65536):
        stop = min(start+65536, len(triangles))
        points = vertices[triangles[start:stop]]
        with np.errstate(over='ignore', invalid='ignore'):
            cross = np.cross(points[:, 1]-points[:, 0], points[:, 2]-points[:, 0])
            magnitude = np.hypot.reduce(cross, axis=1)
        if not np.isfinite(magnitude).all():
            raise ValueError('Nonfinite submitted triangle surface area')
        # A norm based on squared components can underflow for a tiny valid
        # triangle. Exact component comparison preserves those positive areas.
        keep[start:stop] = np.any(cross != 0, axis=1)
    retained = int(np.count_nonzero(keep))
    if not retained:
        raise ValueError('No nonzero-area submitted surfaces remain')
    return keep, dict(input_triangles=len(triangles), retained_triangles=retained,
        removed_zero_area_triangles=len(triangles)-retained,
        policy='omit_exact_zero_area_faces_no_epsilon')


def uses_generated(materials):
    """Generated inputs whose undeformed coordinate field must survive baking."""
    trees=[m.node_tree for m in materials if m is not None and m.use_nodes]
    visited=set()
    for tree in trees:
        if tree.as_pointer() in visited:continue
        visited.add(tree.as_pointer())
        for node in tree.nodes:
            if node.type=='GROUP' and node.node_tree:trees.append(node.node_tree)
            if node.type=='TEX_COORD' and node.outputs['Generated'].is_linked:return True
            vector=node.inputs.get('Vector')
            if (node.type.startswith('TEX_') and node.type not in {'TEX_IMAGE','TEX_COORD','TEX_IES','TEX_POINTDENSITY'}
                    and vector is not None and not vector.is_linked):return True
    return False


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024**2), b''):
            h.update(chunk)
    return h.hexdigest()


def read_capture(path, image_sizes):
    from .mesh_scene import parse_json, validate_camera
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > CAPTURE_BYTES:
        raise ValueError('Invalid native metadata bounds')
    record = parse_json(path.read_bytes())
    if (set(record) != {'version', 'scene', 'sha256', 'bytes', 'cameras'} or record['version'] != VERSION
            or record['scene'] != 'scene.blend' or type(record['bytes']) is not int
            or not 0 < record['bytes'] <= CAPTURE_BYTES):
        raise ValueError('Invalid D1.3 native artifact envelope')
    scene = path.parent / 'scene.blend'
    if (scene.is_symlink() or not scene.is_file() or scene.stat().st_size != record['bytes']
            or scene.stat().st_size + path.stat().st_size > CAPTURE_BYTES or digest(scene) != record['sha256']):
        raise ValueError('Native scene hash/size mismatch')
    cameras = record['cameras']
    if (type(cameras) is not list or len(cameras) != len(image_sizes)
            or {c['id'] for c in cameras} != set(image_sizes)):
        raise ValueError('Native camera inventory mismatch')
    for camera in cameras:
        w, h = image_sizes[camera['id']]
        validate_camera(camera, width=w, height=h)
    return record


def capture_scene(output, image_sizes):
    """Bake evaluated surfaces once, preserving native static materials/lights."""
    import bpy
    from . import scene_sdk
    from .d13_native_worker import audit_scene
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    source = bpy.context.scene
    source.frame_set(1)
    # A viewport dependency graph must not silently substitute different
    # geometry for the authored render. Require callers to apply such modifiers
    # or make the two evaluations agree before freezing.
    def check_collection(layer):
        if layer.exclude or layer.hide_viewport or layer.collection.hide_viewport != layer.collection.hide_render:
            raise ValueError('Unhide/expose scene collections consistently before freezing')
        if layer.holdout or layer.indirect_only:
            raise ValueError('Holdout/indirect-only collections are unsupported')
        for child in layer.children:
            check_collection(child)
    check_collection(bpy.context.view_layer.layer_collection)
    direct_objects=set(source.objects)
    source_objects=set(direct_objects)
    collections=[source.collection];visited_collections=set()
    for collection in collections:
        if collection.as_pointer() in visited_collections:continue
        visited_collections.add(collection.as_pointer())
        if collection.hide_viewport != collection.hide_render:
            raise ValueError('Instanced collections must have matching viewport/render visibility')
        collections.extend(collection.children)
        for obj in collection.objects:
            source_objects.add(obj)
            if obj.instance_collection:collections.append(obj.instance_collection)
    for obj in source_objects:
        if obj.hide_render:
            continue
        if obj.hide_viewport or (obj in direct_objects and obj.hide_get()):
            raise ValueError('Render-visible objects must also be visible during capture')
        if obj.type in {'MESH','CURVE','SURFACE','FONT','META'} and (obj.is_holdout or obj.is_shadow_catcher):
            raise ValueError('Holdout/shadow-catcher objects are unsupported')
        if obj.light_linking.receiver_collection or obj.light_linking.blocker_collection:
            raise ValueError('Bake lighting that depends on light linking before capture')
        constructive={'ARRAY','BEVEL','BOOLEAN','BUILD','DECIMATE','EDGE_SPLIT','MASK','MIRROR',
                      'REMESH','SCREW','SKIN','SOLIDIFY','SUBSURF','TRIANGULATE','WELD',
                      'WIREFRAME','NORMAL_EDIT','WEIGHTED_NORMAL','UV_PROJECT','UV_WARP','DATA_TRANSFER'}
        coordinate_deformation=any(m.show_render and m.type not in constructive for m in obj.modifiers)
        coordinate_deformation|=bool(getattr(obj.data,'shape_keys',None) or getattr(obj.data,'texture_mesh',None))
        if coordinate_deformation and uses_generated(getattr(obj.data,'materials',())):
            raise ValueError('Bake Generated-dependent materials to UVs, or use explicit object coordinates, before freezing deforming modifiers/shape keys')
        for modifier in obj.modifiers:
            if modifier.show_viewport != modifier.show_render:
                raise ValueError('Apply modifiers with different viewport/render visibility before capture')
            if modifier.show_render and modifier.type in {'SUBSURF','MULTIRES'} and modifier.levels != modifier.render_levels:
                raise ValueError('Apply subdivision or match viewport/render subdivision levels before capture')
    for tree in bpy.data.node_groups:
        if any(node.bl_idname == 'GeometryNodeIsViewport' for node in tree.nodes):
            raise ValueError('Bake geometry that depends on Is Viewport before capture')
    cameras = [scene_sdk.camera_record(key, obj, *image_sizes[key], calibration=calibration)
               for key, (obj, calibration) in scene_sdk._cameras.items()]
    frozen = bpy.data.scenes.new('caesrbench_frozen_scene')
    frozen.world = source.world
    graph = bpy.context.evaluated_depsgraph_get()
    anchors = {}
    # Material shaders remain native; all geometry operations finish here.
    for instance in graph.object_instances:
        obj = instance.object
        if obj.hide_render:
            continue
        if obj.type in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}:
            if any(not getattr(obj,k,True) for k in ('visible_camera','visible_shadow','visible_diffuse','visible_glossy','visible_transmission')):
                raise ValueError('Use identical surface visibility for all ray types')
            mesh = bpy.data.meshes.new_from_object(obj, preserve_all_data_layers=True, depsgraph=graph)
            original_data=obj.original.data
            if hasattr(original_data,'texspace_location'):
                # Constructive modifiers can change the evaluated bounding box.
                # Recomputing texture space would silently stretch Generated
                # coordinates even though native shader nodes were preserved.
                mesh.use_auto_texspace=False
                mesh.texspace_location=original_data.texspace_location
                mesh.texspace_size=original_data.texspace_size
            copy = bpy.data.objects.new('surface', mesh)
        elif obj.type == 'LIGHT':
            copy = bpy.data.objects.new('light', obj.data.copy())
        elif obj.type == 'CAMERA':
            copy = bpy.data.objects.new('camera_anchor',obj.data.copy())
        elif obj.type == 'EMPTY':
            copy = bpy.data.objects.new('coordinate_anchor',None)
        else:
            raise ValueError('Convert visible ' + obj.type + ' to static surfaces')
        copy.matrix_world = instance.matrix_world.copy()
        copy.color = obj.color
        copy.pass_index = obj.pass_index
        frozen.collection.objects.link(copy)
        original = obj.original
        if not instance.is_instance or original.as_pointer() not in anchors:
            anchors[original.as_pointer()] = copy
    # Keep fixed Object texture coordinates anchored in the same scene frame.
    trees = [m.node_tree for m in bpy.data.materials if m.use_nodes]
    trees += [w.node_tree for w in bpy.data.worlds if w.use_nodes]
    trees += [light.node_tree for light in bpy.data.lights if light.use_nodes]
    visited=set()
    for tree in trees:
        if tree.as_pointer() in visited:continue
        visited.add(tree.as_pointer())
        for node in tree.nodes:
            if node.type=='GROUP' and node.node_tree:trees.append(node.node_tree)
            if node.type=='TEX_COORD' and node.object is not None:
                anchor=anchors.get(node.object.original.as_pointer())
                if anchor is None:raise ValueError('Texture coordinate anchor is outside the evaluated scene')
                node.object=anchor
    bpy.context.window.scene = frozen
    for scene in list(bpy.data.scenes):
        if scene != frozen:
            bpy.data.scenes.remove(scene)
    # Blender may have suffixed the new scene if the submitted file already used
    # this name. The independent worker requires this exact canonical name.
    frozen.name = 'caesrbench_frozen_scene'
    keep = set(frozen.objects)
    for obj in list(bpy.data.objects):
        if obj not in keep:
            bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    geometry_receipt = audit_scene(frozen, require_packed=False)
    bpy.ops.file.pack_all()
    for image in bpy.data.images:
        if image.source in {'FILE','GENERATED'} and not image.packed_file:
            image.pack()
    audit_scene(frozen, require_packed=True, geometry_check=False)
    print('D13_GEOMETRY', json.dumps(geometry_receipt, allow_nan=False), flush=True)
    bpy.context.preferences.filepaths.save_version = 0
    target = output.parent / 'scene.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(target.resolve()), compress=True)
    record = dict(version=VERSION, scene='scene.blend', sha256=digest(target),
                  bytes=target.stat().st_size, cameras=cameras)
    output.write_text(json.dumps(record, allow_nan=False) + '\n')
    read_capture(output, image_sizes)
    return record
