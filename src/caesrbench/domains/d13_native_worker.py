"""Untrusted D1.3 native inspection/render worker. Never mount reference answers.

Native files are opened only in fresh offline sandboxes with autoexec disabled.
Only bounded numeric geometry, PNG renders, and receipts leave those sandboxes.
"""
import argparse
import json
from pathlib import Path
import sys
import time


def audit_scene(scene, *, require_packed=True, geometry_check=True):
    import bpy
    if bpy.app.version != (4, 5, 3):
        raise ValueError('D1.3 requires pinned Blender 4.5.3')
    if bpy.data.libraries or bpy.data.cache_files or bpy.data.movieclips or bpy.data.volumes:
        raise ValueError('Native artifact must contain local static resources')
    trees = []
    for obj in scene.objects:
        if obj.type not in {'MESH', 'LIGHT', 'CAMERA', 'EMPTY'} or obj.constraints or obj.modifiers or obj.particle_systems:
            raise ValueError('Freeze all visible geometry before native evaluation')
        if obj.hide_render or (obj.type=='MESH' and (obj.is_holdout or obj.is_shadow_catcher or any(not getattr(obj, key, True) for key in ('visible_camera', 'visible_shadow', 'visible_diffuse', 'visible_glossy', 'visible_transmission')))):
            raise ValueError('Evaluation surfaces must share visibility for all ray types')
        for block in (obj, obj.data):
            animation = getattr(block, 'animation_data', None)
            if animation and (animation.action or animation.drivers or animation.nla_tracks):
                raise ValueError('Frozen native artifact cannot contain animation/drivers')
        if obj.type == 'LIGHT' and obj.data.use_nodes:
            trees.append(obj.data.node_tree)
        if obj.type == 'MESH':
            if not obj.data.polygons:
                raise ValueError('Empty mesh')
            if not obj.data.materials or any(p.material_index >= len(obj.data.materials) for p in obj.data.polygons):
                raise ValueError('Every surface needs an explicit node material')
            for material in obj.data.materials:
                if material is None or not material.use_nodes:
                    raise ValueError('Explicit node material required')
                trees.append(material.node_tree)
    if scene.world is None or not scene.world.use_nodes:
        raise ValueError('Explicit world shader required')
    for block in list(bpy.data.materials)+list(bpy.data.worlds)+list(bpy.data.images):
        animation=getattr(block,'animation_data',None)
        if animation and (animation.action or animation.drivers or animation.nla_tracks):
            raise ValueError('Frozen resources cannot contain animation/drivers')
    trees.append(scene.world.node_tree)
    visited = set()
    for tree in trees:
        if tree.as_pointer() in visited:
            continue
        visited.add(tree.as_pointer())
        animation = tree.animation_data
        if animation and (animation.action or animation.drivers or animation.nla_tracks):
            raise ValueError('Animated shader tree')
        for node in tree.nodes:
            if node.type == 'GROUP' and node.node_tree:
                trees.append(node.node_tree)
            if node.bl_idname in {'ShaderNodeScript', 'ShaderNodeCameraData', 'ShaderNodeLightPath', 'ShaderNodeBsdfTransparent', 'ShaderNodeHoldout'}:
                raise ValueError('Scripted/camera-query shaders are unsupported')
            if node.type=='TEX_POINTDENSITY' or (node.type=='TEX_IES' and node.mode=='EXTERNAL'):
                raise ValueError('Bake point-density textures and pack IES profiles as internal text resources')
            if node.bl_idname=='ShaderNodeVectorTransform' and 'CAMERA' in (node.convert_from,node.convert_to):
                raise ValueError('Camera-space vector transforms are unsupported')
            if node.type == 'OBJECT_INFO' and node.outputs['Random'].is_linked:
                raise ValueError('Bake per-instance random material values before freezing')
            if node.type == 'TEX_COORD' and any(node.outputs[name].is_linked for name in ('Camera', 'Window')):
                raise ValueError('Camera/window-projected textures are unsupported')
            if node.type == 'OUTPUT_MATERIAL' and (node.inputs['Displacement'].is_linked or node.inputs['Volume'].is_linked):
                raise ValueError('Bake displacement into surfaces; atmospheric volumes are outside the lounge profile')
            if node.type == 'OUTPUT_WORLD' and node.inputs['Volume'].is_linked:
                raise ValueError('Atmospheric volumes are outside the lounge profile')
            if node.type == 'BSDF_PRINCIPLED' and (node.inputs['Alpha'].is_linked or abs(node.inputs['Alpha'].default_value-1) > 1e-6):
                raise ValueError('Use physical transmission for glass; surface alpha cutouts are unsupported')
    for image in bpy.data.images:
        if image.type in {'RENDER_RESULT', 'COMPOSITING'}:
            continue
        if image.source not in {'FILE', 'GENERATED'}:
            raise ValueError('Only static image textures and environments are supported')
        if require_packed and image.source in {'FILE','GENERATED'} and not image.packed_file:
            raise ValueError('Pack all texture/environment resources')
    if geometry_check:
        return geometry(scene)


def geometry(scene, output=None):
    import numpy as np
    from .d13_native_scene import surface_triangle_mask
    vertices, faces = [], []
    offset = 0
    for obj in scene.objects:
        if obj.type != 'MESH':
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        vv = np.empty(len(mesh.vertices)*3, np.float64)
        mesh.vertices.foreach_get('co', vv)
        matrix = np.asarray(obj.matrix_world, np.float64)
        vv = vv.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        ff = np.empty(len(mesh.loop_triangles)*3, np.int32)
        mesh.loop_triangles.foreach_get('vertices', ff)
        vertices.append(vv); faces.append(ff.reshape(-1, 3)+offset); offset += len(vv)
    if not vertices:
        raise ValueError('No submitted surfaces')
    vertices, faces = np.concatenate(vertices), np.concatenate(faces)
    _, diagnostics = surface_triangle_mask(vertices, faces)
    if output is not None:
        # Preserve the native inspection artifact, including degenerate faces.
        # The trusted numeric judge applies the shared surface mask separately.
        np.savez_compressed(output, vertices=vertices, triangles=faces.astype(np.int32))
    return dict(vertices=len(vertices), triangles=len(faces), **diagnostics)


def configure(scene, *, device, samples, gpu_count=1):
    import bpy
    if type(samples) is not int or not 1 <= samples <= 4096 or device not in {'CPU', 'CUDA'}:
        raise ValueError('Invalid render policy')
    scene.frame_set(1)
    scene.render.engine = 'CYCLES'
    scene.render.use_motion_blur = scene.render.use_sequencer = False
    scene.render.film_transparent = False
    scene.render.filter_size = 1.5
    scene.use_nodes = False
    scene.render.use_simplify = False
    scene.cycles.use_camera_cull = scene.cycles.use_distance_cull = False
    scene.cycles.use_animated_seed = False
    scene.cycles.max_bounces = 12
    scene.cycles.diffuse_bounces = scene.cycles.glossy_bounces = 6
    scene.cycles.transmission_bounces = 12
    scene.cycles.transparent_max_bounces = 8
    scene.cycles.sample_clamp_direct = scene.cycles.sample_clamp_indirect = 0
    scene.cycles.film_exposure = 1
    scene.cycles.use_fast_gi = False
    scene.cycles.use_light_tree = True
    scene.cycles.blur_glossy = 0
    for layer in scene.view_layers:
        layer.use = layer == scene.view_layers[0]
        layer.material_override = None
        layer.samples = 0
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    if device == 'CUDA':
        from .mesh_renderer import configure_cuda_devices
        configure_cuda_devices(gpu_count)


def main():
    import bpy
    from .d13_native_scene import read_capture, digest, PACKAGE_BYTES
    from .mesh_scene import validate_camera
    from .mesh_renderer import render_camera
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--capture', required=True); p.add_argument('--job', required=True); p.add_argument('--output', required=True)
    args = p.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    job = json.loads(Path(args.job).read_text())
    artifact = read_capture(args.capture, job['image_sizes'])
    if job.get('scene_sha256', artifact['sha256']) != artifact['sha256']:
        raise ValueError('Inspection/render scene mismatch')
    bpy.ops.wm.open_mainfile(filepath=str(Path(args.capture).parent/'scene.blend'), use_scripts=False)
    if len(bpy.data.scenes) != 1 or bpy.context.scene.name != 'caesrbench_frozen_scene':
        raise ValueError('Expected one frozen scene')
    scene = bpy.context.scene
    geometry_receipt = audit_scene(scene, geometry_check=job['mode'] != 'inspect')
    output = Path(args.output); output.mkdir(parents=True, exist_ok=True)
    receipt = dict(scene_sha256=artifact['sha256'], cameras=artifact['cameras'], blender=bpy.app.version_string)
    if job['mode'] == 'inspect':
        receipt['geometry'] = geometry(scene, output/'geometry.npz')
        if (output/'geometry.npz').stat().st_size > PACKAGE_BYTES:
            raise ValueError('Numeric geometry exceeds capture byte budget')
        receipt['geometry_sha256'] = digest(output/'geometry.npz')
    elif job['mode'] == 'render':
        receipt['geometry'] = geometry_receipt
        configure(scene, device=job['device'], samples=job['samples'], gpu_count=job.get('gpu_count',1))
        receipt['views'] = []
        if len({c['id'] for c in job['cameras']}) != len(job['cameras']):
            raise ValueError('Duplicate render camera')
        for camera in job['cameras']:
            if not camera['id'].replace('_', '').isalnum():
                raise ValueError('Unsafe render ID')
            c = {k: camera[k] for k in ('id', 'fx', 'fy', 'cx', 'cy', 'skew', 'distortion', 'world_from_camera')}
            validate_camera(c, width=camera['width'], height=camera['height'])
            c['clip_start'] = camera.get('clip_start', .01)
            c['clip_end'] = camera.get('clip_end', 100000.)
            started = time.monotonic()
            target = output/(camera['id']+'.png')
            render_camera(scene, c, target, device=job['device'], persistent=True, width=camera['width'], height=camera['height'],
                          samples=job['samples'], gpu_count=job.get('gpu_count',1), cpu_threads=job.get('cpu_threads',4))
            dc = camera['depth_camera']
            depth_target = output/(camera['id']+'.depth.npz')
            depth_rgb = output/(camera['id']+'.depth.png')
            render_camera(scene, dc, depth_rgb, device=job['device'], persistent=True,
                          width=dc['width'], height=dc['height'], samples=1, auxiliary_output=depth_target, gpu_count=job.get('gpu_count',1), cpu_threads=job.get('cpu_threads',4))
            depth_rgb.unlink()
            receipt['views'].append(dict(id=camera['id'], seconds=time.monotonic()-started,
                rgb_sha256=digest(target), depth_sha256=digest(depth_target),
                depth_width=dc['width'], depth_height=dc['height']))
            print('D13_RENDER', camera['id'], receipt['views'][-1]['seconds'], flush=True)
    else:
        raise ValueError('Unknown native worker mode')
    (output/'receipt.json').write_text(json.dumps(receipt, indent=2, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
