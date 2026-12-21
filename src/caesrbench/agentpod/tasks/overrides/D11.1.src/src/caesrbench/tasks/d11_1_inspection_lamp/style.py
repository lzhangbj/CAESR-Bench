"""D11.1 gripper-interaction-v7: fixed material palette and persistent Cycles CUDA RGB.

The same style is used by local and trusted Worlds. No CPU fallback. Object
poses and camera calibration come from the physical model, never presentation
animation. All new visual meshes use the existing component license or are
repository-authored.
"""
import json
import math
import os


def style(bpy, scene, bodies, cams):
    from mathutils import Vector
    if bpy.app.version != (4, 5, 3):
        raise RuntimeError('D11.1 requires Blender 4.5.3 LTS')
    selected = os.environ.get('CUDA_VISIBLE_DEVICES', '')
    if not selected or ',' in selected:
        raise RuntimeError('D11.1 requires exactly one explicitly allocated CUDA GPU')
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'CUDA'
    prefs.get_devices()
    devices = [d for d in prefs.devices if d.type == 'CUDA']
    if len(devices) != 1:
        raise RuntimeError('Expected exactly one visible CUDA device; no CPU fallback')
    for d in prefs.devices:
        d.use = d.type == 'CUDA'
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'GPU'
    scene.cycles.samples = 8
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.denoising_use_gpu = True
    scene.cycles.seed = 111
    scene.cycles.use_animated_seed = False
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.transmission_bounces = 2
    scene.cycles.transparent_max_bounces = 2
    scene.cycles.caustics_reflective = False
    scene.cycles.caustics_refractive = False
    scene.render.use_persistent_data = True
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.view_settings.exposure = -0.7
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes['Background']
    bg.inputs['Color'].default_value = (0.55, 0.68, 0.82, 1)
    bg.inputs['Strength'].default_value = 0.35
    for obj in list(bpy.data.objects):
        if obj.type == 'LIGHT':
            bpy.data.objects.remove(obj, do_unlink=True)
    for name, pos, power, size, color in (
        ('key', (0.3, -0.5, 1.9), 70, 1.25, (1, 0.91, 0.8)),
        ('fill', (-0.5, 0.5, 1.2), 30, 1.0, (0.75, 0.86, 1)),
        ('rim', (1.0, 0.8, 1.5), 45, 0.8, (1, 0.97, 0.9)),
    ):
        data = bpy.data.lights.new(name, type='AREA')
        data.energy = power; data.shape = 'DISK'; data.size = size; data.color = color
        obj = bpy.data.objects.new(name, data); scene.collection.objects.link(obj)
        obj.location = pos
        obj.rotation_euler = (Vector((0.45, 0, 0.25))-obj.location).to_track_quat('-Z', 'Y').to_euler()

    # Mild manufacturing edge radii and distinct finish, not changes to contact
    # geometry. The annular support surface is the same mesh used for collision.
    for obj in list(bpy.data.objects):
        if obj.type != 'MESH':
            continue
        name = obj.name
        if obj.data.materials:
            mat = obj.data.materials[0].copy()
            obj.data.materials.clear(); obj.data.materials.append(mat)
            bs = mat.node_tree.nodes.get('Principled BSDF')
            if bs:
                bs.inputs['Roughness'].default_value = 0.32
                if name == 'shaft':
                    bs.inputs['Metallic'].default_value = 0.65
                    bs.inputs['Roughness'].default_value = 0.28
                elif name.startswith(('cup_', 'axial_stripe_')):
                    bs.inputs['Roughness'].default_value = 0.58
                elif name in ('floor', 'tray_insert'):
                    bs.inputs['Roughness'].default_value = 0.82
        if name.startswith(('rack_', 'end_stop_', 'tray')):
            # Bake primitive scale before a metric bevel; body transforms stay intact.
            for v in obj.data.vertices:
                v.co.x *= obj.scale.x; v.co.y *= obj.scale.y; v.co.z *= obj.scale.z
            obj.scale = (1, 1, 1)
            bevel = obj.modifiers.new('machined edge radius', 'BEVEL')
            bevel.width = 0.001; bevel.segments = 3
            obj.modifiers.new('weighted face normals', 'WEIGHTED_NORMAL')
        elif name.startswith('cup_visual_'):
            obj.modifiers.new('weighted face normals', 'WEIGHTED_NORMAL')
        elif name in ('rear_cap', 'shaft', 'nose'):
            for polygon in obj.data.polygons:
                polygon.use_smooth = len(polygon.vertices) == 4
    receipt = dict(version='d11.1-gripper-interaction-v7', blender=bpy.app.version_string,
                   engine=scene.render.engine, device='CUDA', samples=scene.cycles.samples,
                   denoiser=scene.cycles.denoiser, gpu_denoising=scene.cycles.denoising_use_gpu,
                   gpu=devices[0].name, selected_gpu=selected, cpu_rendering=False,
                   persistent_data=scene.render.use_persistent_data,
                   cameras={k: [v[1], v[2]] for k,v in cams.items()},
                   threads=scene.render.threads)
    print('D111_RENDER_CONFIG ' + json.dumps(receipt), flush=True)
