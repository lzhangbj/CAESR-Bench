"""Blender-side render server for C3 scenes (runs inside Blender 4.5.3, background mode).

Started by `blender_bridge.BlenderRenderer`. Builds one Blender object per MuJoCo
body from a model description, keeps cameras in sync with MuJoCo camera frames,
and renders declared cameras with EEVEE to RGB PNG + float32 depth (.npy, axial
metres, Blender Z pass) under a tmpfs directory. Protocol: Unix socket, 4-byte
big-endian length prefix + JSON.

Usage (by the client): blender --background --factory-startup --python-exit-code 2
    --python blender_bridge_server.py -- <socket_path> <model_json> [<style_module.py>]
"""
import json
import math
import os
import socket
import struct
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

VERSION = (4, 5, 3)
if tuple(bpy.app.version) != VERSION:
    raise SystemExit('CaesrBench requires Blender %s; found %s' % (VERSION, tuple(bpy.app.version)))


def recv_exact(conn, n):
    buf = b''
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError('socket closed')
        buf += chunk
    return buf


def recv_msg(conn):
    (n,) = struct.unpack('>I', recv_exact(conn, 4))
    return json.loads(recv_exact(conn, n).decode('utf-8'))


def send_msg(conn, obj):
    payload = json.dumps(obj).encode('utf-8')
    conn.sendall(struct.pack('>I', len(payload)) + payload)


def _principled(name, rgba, metallic=0.0, roughness=0.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = (rgba[0], rgba[1], rgba[2], 1.0)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = roughness
    if rgba[3] < 1.0:
        bsdf.inputs['Alpha'].default_value = rgba[3]
        mat.blend_method = 'BLEND'
    return mat


def _geom_object(geom):
    """Create a Blender mesh for one MuJoCo geom in its body-local frame."""
    t, size, name = geom['type'], geom['size'], geom['name']
    if t == 'box':
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        obj = bpy.context.object
        obj.scale = (size[0], size[1], size[2])
    elif t == 'sphere':
        bpy.ops.mesh.primitive_uv_sphere_add(radius=size[0], segments=64, ring_count=32)
        obj = bpy.context.object
        bpy.ops.object.shade_smooth()
    elif t == 'cylinder':
        bpy.ops.mesh.primitive_cylinder_add(radius=size[0], depth=2.0 * size[1], vertices=64)
        obj = bpy.context.object
    elif t == 'capsule':
        bpy.ops.mesh.primitive_cylinder_add(radius=size[0], depth=2.0 * size[1], vertices=48)
        obj = bpy.context.object
        for sign in (1.0, -1.0):
            bpy.ops.mesh.primitive_uv_sphere_add(radius=size[0], segments=48, ring_count=24, location=(0, 0, sign * size[1]))
            cap = bpy.context.object
            cap.parent = obj
            cap.name = name + '_cap'
    elif t == 'plane':
        # MuJoCo renders a plane as a finite rectangle of the given half-sizes; zero means infinite
        sx = size[0] if size[0] > 0 else 200.0
        sy = size[1] if size[1] > 0 else 200.0
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        obj = bpy.context.object
        obj.scale = (sx, sy, 1.0)
    elif t == 'ellipsoid':
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, segments=64, ring_count=32)
        obj = bpy.context.object
        obj.scale = (size[0], size[1], size[2])
        bpy.ops.object.shade_smooth()
    elif t == 'mesh' and geom.get('mesh_file'):
        before = set(bpy.data.objects)
        path = geom['mesh_file']
        ext = os.path.splitext(path)[1].lower()
        if ext == '.obj':
            bpy.ops.wm.obj_import(filepath=path, forward_axis='Y', up_axis='Z')
        elif ext == '.stl':
            bpy.ops.wm.stl_import(filepath=path)
        else:
            raise ValueError('unsupported mesh ' + path)
        new = [o for o in bpy.data.objects if o not in before]
        obj = new[0]
        for extra in new[1:]:
            extra.parent = obj
        if geom.get('mesh_scale'):
            obj.scale = tuple(geom['mesh_scale'])
    else:
        return None
    obj.name = name
    obj.location = Vector(geom['pos'])
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = Quaternion(geom['quat'])  # (w, x, y, z)
    return obj


def build_scene(model, style):
    global _style_update
    _style_update = None
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    scn.render.engine = 'BLENDER_EEVEE_NEXT'
    scn.render.resolution_percentage = 100
    rgb_format = model.get('rgb_format', 'PNG')
    if rgb_format not in ('PNG', 'TARGA_RAW'):
        raise ValueError('Unsupported RGB intermediate format')
    scn.render.image_settings.file_format = rgb_format
    scn.render.image_settings.compression = int(model.get('png_compression', 15))
    if model.get('render_threads') is not None:
        scn.render.threads_mode = 'FIXED'
        scn.render.threads = int(model['render_threads'])
    scn.render.image_settings.color_depth = '8'
    scn.render.image_settings.color_mode = 'RGB'
    scn.view_settings.view_transform = 'Standard'
    scn.render.film_transparent = False
    ee = scn.eevee
    ee.taa_render_samples = int(model.get('eevee_samples', 8))
    ee.use_shadows = True
    ee.use_raytracing = bool(model.get('eevee_raytracing', False))
    if hasattr(ee, 'use_gtao'):
        ee.use_gtao = True
    scn.frame_set(1)

    bodies = {}
    for body in model['bodies']:
        empty = bpy.data.objects.new(body['name'], None)
        scn.collection.objects.link(empty)
        empty.rotation_mode = 'QUATERNION'
        bodies[body['name']] = empty
    materials = {}
    for geom in model['geoms']:
        obj = _geom_object(geom)
        if obj is None:
            continue
        key = tuple(round(c, 4) for c in geom['rgba'])
        if key not in materials:
            materials[key] = _principled('mat_%d' % len(materials), geom['rgba'])
        obj.data.materials.append(materials[key])
        for child in obj.children:
            if child.type == 'MESH':
                child.data.materials.append(materials[key])
        obj.parent = bodies[geom['body']]
    cams = {}
    for cam in model['cameras']:
        data = bpy.data.cameras.new(cam['name'])
        data.sensor_fit = 'VERTICAL'
        data.sensor_height = 24.0
        data.lens = 24.0 / (2.0 * math.tan(math.radians(cam['fovy']) / 2.0))
        data.clip_start = 0.01
        data.clip_end = float(model.get('clip_end', 100.0))
        obj = bpy.data.objects.new(cam['name'], data)
        scn.collection.objects.link(obj)
        obj.rotation_mode = 'QUATERNION'
        cams[cam['name']] = (obj, cam['width'], cam['height'])
    scn.camera = next(iter(cams.values()))[0] if cams else None

    # default lighting: neutral world + one area light; a style module may replace it
    world = bpy.data.worlds.new('world')
    scn.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes['Background']
    bg.inputs['Color'].default_value = (0.55, 0.58, 0.62, 1.0)
    bg.inputs['Strength'].default_value = 0.35
    bpy.ops.object.light_add(type='AREA', location=(0.3, -0.3, 2.0))
    light = bpy.context.object
    light.data.energy = 60.0
    light.data.size = 1.0

    # depth output through the compositor (float32 EXR, frame 1)
    scn.view_layers[0].use_pass_z = True
    scn.use_nodes = True
    tree = scn.node_tree
    for n in list(tree.nodes):
        tree.nodes.remove(n)
    rl = tree.nodes.new('CompositorNodeRLayers')
    comp = tree.nodes.new('CompositorNodeComposite')
    tree.links.new(rl.outputs['Image'], comp.inputs['Image'])
    fo = tree.nodes.new('CompositorNodeOutputFile')
    fo.format.file_format = 'OPEN_EXR'
    fo.format.color_depth = '32'
    fo.format.exr_codec = 'NONE'
    fo.file_slots[0].path = 'depth_'
    viewer = tree.nodes.new('CompositorNodeViewer')
    viewer.use_alpha = False
    # 'viewer' is kept for experiments only: in background mode the Viewer Node image stays empty (Blender 4.5.3)
    if model.get('depth_mode', 'exr') == 'viewer':
        tree.links.new(rl.outputs['Depth'], viewer.inputs['Image'])
        fo.mute = True
    else:
        tree.links.new(rl.outputs['Depth'], fo.inputs[0])

    if style is not None:
        namespace = {'__file__': str(style), '__name__': '__task_style__'}
        with open(style) as fh:
            code = compile(fh.read(), style, 'exec')
        exec(code, namespace)
        if 'style' in namespace:
            namespace['style'](bpy, scn, bodies, cams)
        _style_update = namespace.get('update')
    if model.get('depth_mode') == 'none':
        fo.mute = True
        scn.view_layers[0].use_pass_z = False
        scn.use_nodes = False
    return scn, bodies, cams, fo


def _depth_from_viewer(width, height):
    img = bpy.data.images.get('Viewer Node')
    if img is None or img.size[0] != width or img.size[1] != height:
        raise RuntimeError('Viewer Node image unavailable in this mode (size %r)' % (None if img is None else tuple(img.size),))
    buf = np.empty(img.size[0] * img.size[1] * img.channels, dtype=np.float32)
    img.pixels.foreach_get(buf)
    depth = buf.reshape(img.size[1], img.size[0], img.channels)[:, :, 0]
    return np.ascontiguousarray(depth[::-1])


def _depth_from_exr(path, width, height):
    img = bpy.data.images.load(path)
    try:
        buf = np.empty(img.size[0] * img.size[1] * img.channels, dtype=np.float32)
        img.pixels.foreach_get(buf)
        depth = buf.reshape(img.size[1], img.size[0], img.channels)[:, :, 0]
        depth = np.ascontiguousarray(depth[::-1])  # Blender rows are bottom-up
    finally:
        bpy.data.images.remove(img)
    if depth.shape != (height, width):
        raise RuntimeError('depth shape %s != %s' % (depth.shape, (height, width)))
    return depth


def main():
    argv = sys.argv[sys.argv.index('--') + 1:]
    sock_path, model_path = argv[0], argv[1]
    style = argv[2] if len(argv) > 2 and argv[2] != '-' else None
    model = json.load(open(model_path))
    out_dir = model['out_dir']
    os.makedirs(out_dir, exist_ok=True)
    scn, bodies, cams, fo = build_scene(model, style)
    fo.base_path = out_dir
    depth_mode = model.get('depth_mode', 'exr')

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    server.bind(sock_path)
    server.listen(1)
    conn, _ = server.accept()
    send_msg(conn, {'ok': True, 'blender': list(bpy.app.version), 'engine': scn.render.engine,
                    'bodies': len(bodies), 'cameras': sorted(cams)})
    while True:
        msg = recv_msg(conn)
        cmd = msg.get('cmd')
        if cmd == 'quit':
            send_msg(conn, {'ok': True})
            break
        if cmd == 'ping':
            send_msg(conn, {'ok': True, 'time': time.time()})
            continue
        if cmd == 'save_scene':
            # This socket is maintainer/simulator-private, never a gateway operation.
            bpy.ops.file.pack_all()
            bpy.ops.wm.save_as_mainfile(filepath=msg['path'])
            send_msg(conn, {'ok': True})
            continue
        if cmd == 'poses':
            for name, (pos, quat) in msg['bodies'].items():
                obj = bodies[name]
                obj.location = Vector(pos)
                obj.rotation_quaternion = Quaternion(quat)
            for name, (pos, quat) in msg.get('cameras', {}).items():
                obj = cams[name][0]
                obj.location = Vector(pos)
                obj.rotation_quaternion = Quaternion(quat)
            if _style_update is not None:
                _style_update(bpy, scn, bodies, msg.get('visual_state', {}))
            send_msg(conn, {'ok': True})
            continue
        if cmd == 'render':
            t0 = time.perf_counter()
            result = {}
            spans = {'render': 0.0, 'depth': 0.0, 'save': 0.0}
            camera_spans = {}
            for name in msg['cameras']:
                obj, width, height = cams[name]
                scn.camera = obj
                scn.render.resolution_x, scn.render.resolution_y = width, height
                suffix = '.tga' if scn.render.image_settings.file_format == 'TARGA_RAW' else '.png'
                rgb_path = os.path.join(out_dir, name + '_rgb' + suffix)
                scn.render.filepath = rgb_path
                fo.file_slots[0].path = name + '_depth_'
                t1 = time.perf_counter()
                bpy.ops.render.render(write_still=True)
                t2 = time.perf_counter()
                if depth_mode == 'none':
                    depth = None
                elif depth_mode == 'viewer':
                    depth = _depth_from_viewer(width, height)
                else:
                    depth = _depth_from_exr(os.path.join(out_dir, name + '_depth_0001.exr'), width, height)
                t3 = time.perf_counter()
                npy = None
                if depth is not None:
                    npy = os.path.join(out_dir, name + '_depth.npy')
                    np.save(npy, depth)
                t4 = time.perf_counter()
                spans['render'] += t2 - t1; spans['depth'] += t3 - t2; spans['save'] += t4 - t3
                result[name] = {'rgb': rgb_path, 'depth': npy}
                camera_spans[name] = {'render_s': t2-t1, 'depth_s': t3-t2, 'save_s': t4-t3}
            send_msg(conn, {'ok': True, 'cameras': result, 'render_s': time.perf_counter() - t0, 'spans': spans,
                            'depth_mode': depth_mode, 'camera_spans': camera_spans,
                            'request_id': msg.get('request_id'), 'pid': os.getpid()})
            continue
        send_msg(conn, {'ok': False, 'error': 'unknown command %r' % cmd})
    conn.close()
    server.close()
    os.unlink(sock_path)


if __name__ == '__main__':
    main()
