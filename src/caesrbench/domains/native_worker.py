"""Native Blender inspection/render worker: NEVER mount reference answers here.

Opening native files is untrusted work even with autoexec disabled. Production
calls must use a fresh offline sandbox; only bounded numeric outputs leave it.
"""
import argparse
import json
from pathlib import Path
import sys
import time


def audit_scene(scene, *, require_packed=True):
    import bpy
    if bpy.app.version != (4, 5, 3):
        raise ValueError('D1.5 requires pinned Blender 4.5.3')
    if bpy.data.libraries or bpy.data.cache_files or bpy.data.movieclips or bpy.data.volumes:
        raise ValueError('Native v1 requires local meshes/procedural volumes, no external caches/libraries')
    if scene.cycles.dicing_camera is None:
        raise ValueError('Native artifact requires a fixed dicing camera')
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.worlds, bpy.data.node_groups,
                       bpy.data.scenes, bpy.data.meshes, bpy.data.lights, bpy.data.cameras,
                       bpy.data.shape_keys, bpy.data.curves, bpy.data.armatures,
                       bpy.data.lattices, bpy.data.textures, bpy.data.metaballs):
        for block in collection:
            animation = getattr(block, 'animation_data', None)
            if animation and (animation.drivers or animation.action or animation.nla_tracks):
                raise ValueError('Bake animation and drivers to one static state: '+block.name)
    trees = [m.node_tree for m in list(bpy.data.materials) + list(bpy.data.worlds) if m.use_nodes]
    trees += [light.node_tree for light in bpy.data.lights if light.use_nodes]
    trees += [modifier.node_group for obj in scene.objects for modifier in obj.modifiers
              if modifier.type == 'NODES' and modifier.node_group]
    visited = set()
    for tree in trees:
        if tree.as_pointer() in visited:
            continue
        visited.add(tree.as_pointer())
        trees.extend(node.node_tree for node in tree.nodes if node.type == 'GROUP' and node.node_tree)
    trees = list({tree.as_pointer(): tree for tree in trees}.values())
    for tree in trees:
        if tree.animation_data and (tree.animation_data.action or tree.animation_data.drivers or tree.animation_data.nla_tracks):
            raise ValueError('Animated node trees are unsupported')
        for node in tree.nodes:
            if require_packed and node.type == 'TEX_IES' and node.mode == 'EXTERNAL':
                raise ValueError('Embed IES profiles as internal text before native evaluation')
            if node.bl_idname in {'ShaderNodeScript', 'GeometryNodeInputSceneTime',
                                 'GeometryNodeInputActiveCamera', 'GeometryNodeSimulationInput',
                                 'GeometryNodeSimulationOutput'}:
                raise ValueError('Scripted, time-dependent or camera-dependent geometry is unsupported: '+tree.name+'/'+node.bl_idname)
            if tree.bl_idname == 'GeometryNodeTree':
                if 'Camera' in node.bl_idname:
                    raise ValueError('Bake geometry camera-query nodes to static values')
                for socket in node.inputs:
                    value = getattr(socket, 'default_value', None)
                    if isinstance(value, bpy.types.Object) and value.name == '_caesrbench_render_camera':
                        raise ValueError('Geometry cannot depend on a camera object: '+tree.name+'/'+node.name)
    for obj in scene.objects:
        if obj.parent and obj.parent.name == '_caesrbench_render_camera':
            raise ValueError('Scene geometry cannot move with the render query camera')
        if obj.constraints or obj.particle_systems:
            raise ValueError('Bake object constraints and particle simulations')
        if any(m.type in {'CLOTH', 'FLUID', 'SOFT_BODY', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE'} for m in obj.modifiers):
            raise ValueError('Bake simulation modifiers')
    for image in bpy.data.images:
        if image.type in {'RENDER_RESULT', 'COMPOSITING'}:
            continue
        if image.source not in {'FILE', 'GENERATED'}:
            raise ValueError('Only static image resources are supported')
        if require_packed and image.source in {'FILE', 'GENERATED'} and not image.packed_file:
            raise ValueError('Pack every image resource: ' + image.name)
    if require_packed and any(not f.packed_file and f.filepath != '<builtin>' for f in bpy.data.fonts):
        raise ValueError('Pack external fonts')


def configure(scene, *, device='CPU', samples=128, gpu_count=1, cpu_threads=4):
    import bpy
    policy = json.loads(Path(__file__).with_name('native_render_policy.json').read_text())
    scene.frame_set(1)
    scene.render.engine = 'CYCLES'
    scene.render.use_motion_blur = False
    scene.render.use_stamp = False
    scene.render.filter_size = 1.5
    scene.render.use_persistent_data = True
    scene.render.use_sequencer = False
    scene.render.use_compositing = True
    scene.render.use_freestyle = False
    scene.render.film_transparent = False
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.display_settings.display_device = 'sRGB'
    scene.view_settings.use_curve_mapping = False
    if hasattr(scene.view_settings, 'use_white_balance'):
        scene.view_settings.use_white_balance = False
    scene.render.dither_intensity = 1.
    scene.cycles.use_camera_cull = scene.cycles.use_distance_cull = False
    scene.cycles.shading_system = False
    scene.cycles.use_animated_seed = False
    scene.cycles.seed = 0
    scene.cycles.samples = samples
    for key, value in policy['cycles'].items():
        setattr(scene.cycles, key, value)
    scene.cycles.device = 'GPU' if device == 'CUDA' else 'CPU'
    if device == 'CUDA':
        from .mesh_renderer import configure_cuda_devices
        configure_cuda_devices(gpu_count)
    if type(cpu_threads) is not int or not 1<=cpu_threads<=32:
        raise ValueError('Invalid renderer CPU thread count')
    scene.render.threads_mode='FIXED'
    scene.render.threads=cpu_threads
    for key in ('view_transform', 'look', 'exposure', 'gamma'):
        setattr(scene.view_settings, key, policy[key])
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    if 'main_scene' not in scene.view_layers:
        scene.view_layers[0].name = 'main_scene'
    main = scene.view_layers['main_scene']
    main.use = True
    main.samples = 0
    main.material_override = None
    main.use_pass_z = main.use_pass_position = main.use_pass_normal = True
    main.use_pass_material_index = True
    main.pass_alpha_threshold = .5
    for layer in scene.view_layers:
        layer.use = layer.name in {'main_scene', 'fog'}
    if 'fog' in scene.view_layers:
        fog = scene.view_layers['fog']
        fog.samples = min(samples, policy['fog_samples'])
        fog.material_override = None
        # A second layer may add volume scattering, never alternate surfaces.
        def check(collection, held=False):
            if collection.exclude:
                return
            held = held or collection.holdout
            if not held:
                for obj in collection.collection.objects:
                    if obj.type in {'LIGHT', 'CAMERA', 'EMPTY'}:
                        continue
                    if not obj.data or not hasattr(obj.data, 'materials') or not obj.data.materials:
                        raise ValueError('Fog layer contains non-volume geometry')
                    for mat in obj.data.materials:
                        if not mat or not mat.use_nodes:
                            raise ValueError('Fog needs a volume-only material')
                        for node in mat.node_tree.nodes:
                            if node.type == 'OUTPUT_MATERIAL' and node.is_active_output and node.inputs['Surface'].is_linked:
                                raise ValueError('Fog layer cannot add surface appearance')
            for child in collection.children:
                check(child, held)
        check(fog.layer_collection)
    scene.use_nodes = True
    tree = scene.node_tree
    tree.animation_data_clear()
    tree.nodes.clear()
    nodes = {}
    for spec in policy['nodes']:
        if spec.get('layer') == 'fog' and 'fog' not in scene.view_layers:
            node = tree.nodes.new('CompositorNodeRGB')
            node.outputs[0].default_value = (0, 0, 0, 1)
        else:
            node = tree.nodes.new(spec['type'])
            for key in ('data_type', 'blend_type', 'clamp_factor', 'clamp_result', 'use_alpha',
                        'use_clamp', 'correction_method', 'layer'):
                if key in spec:
                    setattr(node, key, spec[key])
            sockets = [s for s in node.inputs if hasattr(s, 'default_value')]
            for socket, value in zip(sockets, spec['inputs']):
                socket.default_value = value
            for key in ('lift', 'gamma', 'gain'):
                if key in spec:
                    setattr(node, key, spec[key])
            if 'mapping' in spec:
                mapping = node.mapping
                mapping.initialize()
                for key in ('black_level', 'white_level', 'use_clip'):
                    setattr(mapping, key, spec['mapping'][key])
                for curve, points in zip(mapping.curves, spec['mapping']['curves']):
                    curve.points[0].location = points[0]['location']
                    curve.points[-1].location = points[-1]['location']
                    for point in points[1:-1]:
                        curve.points.new(*point['location'])
                    for point, source in zip(curve.points, points):
                        point.handle_type = source['handle_type']
                mapping.update()
            if node.type == 'R_LAYERS':
                node.scene = scene
        nodes[spec['name']] = node
    for source, output, target, slot in policy['links']:
        tree.links.new(nodes[source].outputs[output], nodes[target].inputs[slot])
    return main


def set_camera(scene, record):
    import bpy
    from mathutils import Matrix
    camera = bpy.data.objects.get('_caesrbench_render_camera')
    if camera is not None and scene.cycles.dicing_camera == camera:
        fixed = camera.copy()
        fixed.data = camera.data.copy()
        fixed.name = '_caesrbench_dicing_anchor'
        scene.collection.objects.link(fixed)
        scene.cycles.dicing_camera = fixed
    if camera is None:
        camera = bpy.data.objects.new('_caesrbench_render_camera', bpy.data.cameras.new('_caesrbench_camera'))
        scene.collection.objects.link(camera)
    camera.data.type = 'PERSP'
    camera.data.sensor_fit = 'HORIZONTAL'
    camera.data.sensor_width = 36
    width, height = record['width'], record['height']
    camera.data.lens = record['fx'] * 36 / width
    camera.data.shift_x = (.5 * width - record['cx']) / width
    camera.data.shift_y = (record['cy'] - .5 * height) / width
    camera.data.clip_start = record.get('clip_start', .001)
    camera.data.clip_end = record.get('clip_end', 100000)
    camera.data.dof.use_dof = False
    matrix = Matrix(record['world_from_camera'])
    for row in range(3):
        matrix[row][1] *= -1
        matrix[row][2] *= -1
    camera.matrix_world = matrix
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = width, height
    bpy.context.view_layer.update()
    return camera


def render_views(scene, cameras, output, *, device='CPU', samples=128, geometry_only=False, gpu_count=1, cpu_threads=4):
    import bpy
    import numpy as np
    from .native_scene import digest
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    main = configure(scene, device=device, samples=samples, gpu_count=gpu_count, cpu_threads=cpu_threads)
    tree = scene.node_tree
    layer = tree.nodes.new('CompositorNodeRLayers')
    layer.scene, layer.layer = scene, main.name
    sink = tree.nodes.new('CompositorNodeOutputFile')
    sink.format.file_format, sink.format.color_mode, sink.format.color_depth = 'OPEN_EXR', 'RGB', '32'
    sink.file_slots.clear()
    for name in ('Depth', 'Position', 'Normal', 'IndexMA'):
        sink.file_slots.new(name)
        tree.links.new(layer.outputs[name], sink.inputs[-1])
    receipts = []
    for record in cameras:
        started = time.monotonic()
        only_geometry = geometry_only or not record.get('render_rgb', True)
        camera = set_camera(scene, record)
        folder = output / ('raw_' + record['id'])
        folder.mkdir()
        sink.base_path = str(folder.resolve())
        target = output / (record['id'] + '.png')
        scene.render.filepath = str(target.resolve())
        if not only_geometry:
            bpy.ops.render.render(write_still=True)
        # Z is an unfiltered first-hit pass, while multi-sample Position/Normal
        # blend across foliage edges. Render a separate single-sample geometry
        # pass so all auxiliary quantities describe the same sampled ray.
        enabled = {view.name: view.use for view in scene.view_layers}
        for view in scene.view_layers:
            view.use = view.name == main.name
        settings = {key: getattr(scene.cycles, key) for key in ('samples', 'use_adaptive_sampling', 'use_denoising')}
        scene.cycles.samples = 1
        scene.cycles.use_adaptive_sampling = scene.cycles.use_denoising = False
        bpy.ops.render.render(write_still=False)
        for key, value in settings.items():
            setattr(scene.cycles, key, value)
        for view in scene.view_layers:
            view.use = enabled[view.name]
        passes = {}
        for name in ('Depth', 'Position', 'Normal', 'IndexMA'):
            files = list(folder.glob(name + '*.exr'))
            if len(files) != 1:
                raise ValueError('Missing native pass')
            image = bpy.data.images.load(str(files[0].resolve()), check_existing=False)
            values = np.empty(record['width'] * record['height'] * 4, np.float32)
            image.pixels.foreach_get(values)
            passes[name.lower()] = values.reshape(record['height'], record['width'], 4)[::-1, :, :3].copy()
            bpy.data.images.remove(image)
            files[0].unlink()
        folder.rmdir()
        depth = passes['depth'][:, :, 0]
        depth = np.where(np.isfinite(depth) & (depth > 0) & (depth < camera.data.clip_end), depth, 0)
        np.savez_compressed(output / (record['id'] + '.npz'), depth=depth,
                            position=passes['position'], normal=passes['normal'],
                            labels=np.rint(passes['indexma'][:, :, 0]).astype(np.int16)-1)
        receipts.append(dict(id=record['id'], seconds=time.monotonic() - started,
                             rgb_sha256=digest(target) if not only_geometry else None,
                             pass_sha256=digest(output / (record['id'] + '.npz'))))
        print('NATIVE_VIEW', record['id'], receipts[-1]['seconds'], flush=True)
    return receipts


def inspect_geometry(scene, cameras, *, maximum=12000):
    """Render-evaluated mesh diagnostic, independent of submitted camera records.

    Renderer-owned shader displacement is represented by the native Cycles
    passes, not by this evaluated mesh diagnostic.
    """
    from .native_geometry import render_surface_samples
    configure(scene)
    samples, diagnostics = render_surface_samples(scene, maximum=maximum)
    print('NATIVE_GEOMETRY', json.dumps(diagnostics, sort_keys=True), flush=True)
    return samples['points']


def main():
    import bpy
    import numpy as np
    from .native_scene import read_capture, digest
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    job = json.loads(Path(args.job).read_text())
    record = read_capture(args.capture, job['image_sizes'])
    if job.get('scene_sha256', record['sha256']) != record['sha256']:
        raise ValueError('Renderer query is bound to a different scene')
    bpy.ops.wm.open_mainfile(filepath=str((Path(args.capture).parent/'scene.blend').resolve()), load_ui=False, use_scripts=False)
    scene = bpy.data.scenes['caesrbench_scene']
    bpy.context.window.scene = scene
    audit_scene(scene)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    if job['mode'] == 'inspect':
        points = inspect_geometry(scene, record['cameras'])
        np.savez_compressed(output/'geometry.npz', points=points)
        result = dict(scene_sha256=record['sha256'], cameras=record['cameras'], points=len(points))
    elif job['mode'] == 'render':
        result = dict(scene_sha256=record['sha256'], views=render_views(scene, job['cameras'], output,
                       device=job.get('device', 'CUDA'), samples=job.get('samples', 128), gpu_count=job.get('gpu_count',1), cpu_threads=job.get('cpu_threads',4)))
    else:
        raise ValueError('Unknown native worker mode')
    if digest(Path(args.capture).parent/'scene.blend') != record['sha256']:
        raise ValueError('Native scene changed')
    (output/'receipt.json').write_text(json.dumps(result, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
