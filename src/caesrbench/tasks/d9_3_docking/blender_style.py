"""V5 visual-only manufactured finish. Physics and public cameras are unchanged.
Baked material maps, continuous ring display meshes, rigid-parent batching.
"""

import math, importlib.util
from pathlib import Path


def style(bpy, scene, bodies, cams):
    spec = importlib.util.spec_from_file_location(
        "d93_base_v4", Path(__file__).with_name("visual_geometry.py")
    )
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    base.style(bpy, scene, bodies, cams)
    from mathutils import Vector

    def material(name, color, metal, rough):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        m.diffuse_color = (*color, 1)
        p = m.node_tree.nodes.get("Principled BSDF")
        p.inputs["Base Color"].default_value = (*color, 1)
        p.inputs["Metallic"].default_value = metal
        p.inputs["Roughness"].default_value = rough
        return m

    aluminium = material("V5 machined aluminium", (0.43, 0.46, 0.49), 0.78, 0.32)
    gasket = material("V5 graphite seals", (0.017, 0.021, 0.024), 0, 0.76)
    ivory = material("V5 woven thermal cover", (0.64, 0.65, 0.61), 0, 0.78)
    foil = material("V5 folded amber MLI", (0.52, 0.29, 0.068), 0.78, 0.4)
    for filename, kind in [("foil_normal.png", "normal"), ("foil_rough.png", "rough")]:
        image = bpy.data.images.load(str(Path(__file__).with_name("assets") / filename))
        image.colorspace_settings.name = "Non-Color"
        image.pack()
        node = foil.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        if kind == "normal":
            normal = foil.node_tree.nodes.new("ShaderNodeNormalMap")
            normal.inputs["Strength"].default_value = 0.85
            foil.node_tree.links.new(node.outputs["Color"], normal.inputs["Color"])
            foil.node_tree.links.new(
                normal.outputs[0],
                foil.node_tree.nodes.get("Principled BSDF").inputs["Normal"],
            )
        else:
            foil.node_tree.links.new(
                node.outputs["Color"],
                foil.node_tree.nodes.get("Principled BSDF").inputs["Roughness"],
            )
    # Eliminate unstructured procedural noise, preserve optical target emission.
    for m in bpy.data.materials:
        if not m.use_nodes:
            continue
        for node in list(m.node_tree.nodes):
            if node.type in ("TEX_NOISE", "BUMP"):
                m.node_tree.nodes.remove(node)
        p = m.node_tree.nodes.get("Principled BSDF")
        if not p:
            continue
        if m.name.startswith("Silicon cell"):
            i = int(m.name.split()[-1])
            p.inputs["Base Color"].default_value = (
                0.008 + i * 0.0005,
                0.019 + i * 0.0008,
                0.045 + i * 0.0012,
                1,
            )
            p.inputs["Metallic"].default_value = 0.05
            p.inputs["Roughness"].default_value = 0.52
            p.inputs["Specular IOR Level"].default_value = 0.18
        if m.name == "Ceramic white":
            p.inputs["Metallic"].default_value = 0
            p.inputs["Roughness"].default_value = 0.62
        if m.name == "Brushed titanium":
            p.inputs["Base Color"].default_value = (0.30, 0.34, 0.38, 1)
            p.inputs["Roughness"].default_value = 0.38
        if m.name == "Capture locks":
            p.inputs["Base Color"].default_value = (0.32, 0.115, 0.025, 1)
            p.inputs["Metallic"].default_value = 0.15
            p.inputs["Roughness"].default_value = 0.5

    def mesh(name, verts, faces, mat, parent, smooth=False, uvs=None):
        data = bpy.data.meshes.new(name)
        data.from_pydata(verts, [], faces)
        data.update()
        o = bpy.data.objects.new(name, data)
        scene.collection.objects.link(o)
        o.parent = bodies[parent]
        data.materials.append(mat)
        if smooth:
            for p in data.polygons:
                p.use_smooth = True
        if uvs:
            uv = data.uv_layers.new(name="UVMap")
            for p in data.polygons:
                for li in p.loop_indices:
                    uv.data[li].uv = uvs[data.loops[li].vertex_index]
        return o

    def ring(name, x0, x1, ri, ro, mat, parent, n=96):
        verts = [
            (x, r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n))
            for x, r in [(x0, ri), (x0, ro), (x1, ro), (x1, ri)]
            for i in range(n)
        ]
        faces = []
        for j in range(4):
            for i in range(n):
                faces.append(
                    (
                        j * n + i,
                        j * n + (i + 1) % n,
                        ((j + 1) % 4) * n + (i + 1) % n,
                        ((j + 1) % 4) * n + i,
                    )
                )
        o = mesh(name, verts, faces, mat, parent)
        for p in o.data.polygons:
            p.use_smooth = p.index // n in (1, 3)
        return o

    def box(name, pos, scale, mat, parent, bevel=0.003):
        bpy.ops.mesh.primitive_cube_add(size=2)
        o = bpy.context.object
        o.name = name
        o.location = pos
        o.scale = scale
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        o.parent = bodies[parent]
        o.data.materials.append(mat)
        b = o.modifiers.new("Edge radius", "BEVEL")
        b.width = bevel
        b.segments = 2
        o.modifiers.new("Normals", "WEIGHTED_NORMAL")
        return o

    # Replace only the display of the segmented collision rings. Face planes and
    # nominal bore/outer radii unchanged; polygon-to-circle envelope delta <3 mm.
    for o in list(scene.objects):
        if o.type != "MESH":
            continue
        if o.name == "habitat" or o.name.startswith(
            (
                "seat_",
                "tunnel_",
                "flange_",
                "collar_",
                "V4 fitted thermal blanket",
                "V4 pressure-shell quilt",
            )
        ):
            bpy.data.objects.remove(o, do_unlink=True)
    for port in ("A", "B"):
        ring("V5 tunnel " + port, -0.8, 0, 0.36, 0.56, ivory, "mount_" + port)
        ring(
            "V5 capture seat " + port,
            -0.02,
            0.02,
            0.315,
            0.505,
            aluminium,
            "capture_" + port,
        )
        ring(
            "V5 seat gasket " + port,
            0.0202,
            0.0208,
            0.492,
            0.502,
            gasket,
            "capture_" + port,
        )
        ring(
            "V5 mount band " + port,
            -0.61,
            -0.58,
            0.559,
            0.564,
            aluminium,
            "mount_" + port,
        )
        ring(
            "V5 mount band " + port,
            -0.25,
            -0.22,
            0.559,
            0.564,
            aluminium,
            "mount_" + port,
        )
    ring("V5 vehicle flange", -1.075, -1.025, 0.34, 0.43, aluminium, "vehicle")
    ring("V5 vehicle collar", -1.03, -0.85, 0.31, 0.36, aluminium, "vehicle")
    # Separate blanket panels with shallow broad quilting and dark recessed gaps.
    for ix in range(6):
        x0 = -1.55 + ix * 0.515
        x1 = x0 + 0.497
        for j in range(12):
            a0 = 2 * math.pi * j / 12 + 0.014
            a1 = 2 * math.pi * (j + 1) / 12 - 0.014
            verts = []
            faces = []
            for i in range(5):
                x = x0 + (x1 - x0) * i / 4
                for k in range(9):
                    a = a0 + (a1 - a0) * k / 8
                    r = 1.001 + 0.006 * math.sin(math.pi * i / 4) * math.sin(
                        math.pi * k / 8
                    )
                    verts.append((x, r * math.cos(a), r * math.sin(a)))
            for i in range(4):
                for k in range(8):
                    q = i * 9 + k
                    faces.append((q, q + 1, q + 10, q + 9))
            mesh("V5 thermal quilt", verts, faces, ivory, "station", True)
    # Rounded end transitions remain within the original cylinder envelope.
    verts = []
    faces = []
    n = 96
    profile = [
        (-1.6, 0.0),
        (-1.6, 0.95),
        (-1.588, 0.98),
        (-1.56, 1.0),
        (1.56, 1.0),
        (1.588, 0.98),
        (1.6, 0.95),
        (1.6, 0.0),
    ]
    for x, r in profile:
        for i in range(n):
            a = 2 * math.pi * i / n
            verts.append((x, r * math.cos(a), r * math.sin(a)))
    for j in range(len(profile) - 1):
        for i in range(n):
            faces.append(
                (
                    j * n + i,
                    j * n + (i + 1) % n,
                    (j + 1) * n + (i + 1) % n,
                    (j + 1) * n + i,
                )
            )
    mesh("V5 pressure vessel", verts, faces, ivory, "station", True)
    # Foil has broad fold normals baked offline and <=4 mm geometric relief.
    for axis in (0, 1, 2):
        others = [a for a in range(3) if a != axis]
        half = [0.65, 0.55, 0.55]
        for sign in (-1, 1):
            if axis == 0 and sign == -1:
                continue
            verts = []
            faces = []
            uv = []
            nu = 28
            nv = 24
            for i in range(nu + 1):
                for j in range(nv + 1):
                    u = i / nu
                    v = j / nv
                    p = [0.0, 0.0, 0.0]
                    p[others[0]] = (2 * u - 1) * (half[others[0]] - 0.024)
                    p[others[1]] = (2 * v - 1) * (half[others[1]] - 0.024)
                    fold = (
                        0.002
                        * (0.5 + 0.5 * math.sin(2 * math.pi * (5 * u + v)))
                        * math.sin(math.pi * u)
                        * math.sin(math.pi * v)
                    )
                    p[axis] = sign * (half[axis] + 0.001 + fold)
                    verts.append(p)
                    uv.append((u, v))
            for i in range(nu):
                for j in range(nv):
                    q = i * (nv + 1) + j
                    center = [
                        sum(verts[k][a] for k in [q, q + 1, q + nv + 2, q + nv + 1]) / 4
                        for a in range(3)
                    ]
                    if (
                        axis == 1
                        and abs(center[0]) < 0.455
                        and -0.315 < center[2] < 0.415
                    ):
                        continue
                    if (
                        axis == 2
                        and sign == 1
                        and abs(center[0]) < 0.405
                        and abs(center[1]) < 0.345
                    ):
                        continue
                    faces.append((q, q + 1, q + nv + 2, q + nv + 1))
            mesh("V5 MLI panel", verts, faces, foil, "vehicle", True, uv)
    # Low-profile assembly reveals and ribs, inside/close to existing envelopes.
    for y in (-1.79, 1.79):
        box(
            "V5 node edge seal",
            (1.25, y, 0.645),
            (0.405, 0.008, 0.006),
            gasket,
            "station",
        )
    for y in (-1.75, -0.88, 0, 0.88, 1.75):
        box(
            "V5 node strap",
            (1.25, y, 0.657),
            (0.403, 0.016, 0.005),
            aluminium,
            "station",
        )
    for side in (-1, 1):
        for x in (-0.57, 0.57):
            box(
                "V5 blanket edge tape",
                (x, side * 0.554, 0),
                (0.012, 0.002, 0.50),
                aluminium,
                "vehicle",
                0.001,
            )
    # Hollow nozzle exits and inset camera lenses inside existing hardware bounds.
    for o in list(scene.objects):
        if o.type == "MESH" and o.name.startswith("thruster_"):
            bpy.data.objects.remove(o, do_unlink=True)
    for axis in range(3):
        arm_axis = (axis + 1) % 3
        for arm_sign in (-1, 1):
            for direction in (-1, 1):
                r = Vector((0, 0, 0))
                r[arm_axis] = arm_sign * 0.65
                f = Vector((0, 0, 0))
                f[axis] = direction
                o = ring(
                    "V5 nozzle barrel",
                    0.035,
                    0.18,
                    0.018,
                    0.03,
                    aluminium,
                    "vehicle",
                    32,
                )
                o.location = r
                o.rotation_euler = Vector((1, 0, 0)).rotation_difference(-f).to_euler()
                o = ring(
                    "V5 nozzle throat", 0.145, 0.149, 0, 0.018, gasket, "vehicle", 32
                )
                o.location = r
                o.rotation_euler = Vector((1, 0, 0)).rotation_difference(-f).to_euler()
    lens = material("V5 camera lens", (0.008, 0.018, 0.026), 0.35, 0.14)
    for y in (-0.22, 0.22):
        o = ring("V5 camera optic", -0.7458, -0.7455, 0, 0.032, lens, "vehicle", 32)
        o.location = (0, y, 0.68)
    detail_spec = importlib.util.spec_from_file_location('d93_visual_assembly', Path(__file__).with_name('visual_assembly.py'))
    detail = importlib.util.module_from_spec(detail_spec)
    detail_spec.loader.exec_module(detail)
    detail.refine(bpy, scene, bodies)
    # Sun plus one restrained fill. No ray tracing, extra samples or camera effects.
    for o in list(scene.objects):
        if o.type == "LIGHT":
            bpy.data.objects.remove(o, do_unlink=True)
    sun = bpy.data.lights.new("Sun", "SUN")
    sun.energy = 4.2
    sun.angle = math.radians(0.53)
    sun.color = (1.0, 0.96, 0.90)
    o = bpy.data.objects.new("Sun", sun)
    scene.collection.objects.link(o)
    o.rotation_euler = Vector((-6, 5, -7)).to_track_quat("-Z", "Y").to_euler()
    fill = bpy.data.lights.new("Earth fill", "AREA")
    fill.energy = 2100
    fill.shape = "DISK"
    fill.size = 14
    fill.color = (0.72, 0.82, 1.0)
    o = bpy.data.objects.new("Earth fill", fill)
    scene.collection.objects.link(o)
    o.location = (6, 8, 5)
    o.rotation_euler = (
        (Vector((2, 0, 0)) - o.location).to_track_quat("-Z", "Y").to_euler()
    )
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (
        0.008,
        0.012,
        0.02,
        1,
    )
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.16
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = -0.15
    # Apply modifiers once, merge visual meshes by rigid body/material. Physics
    # body empties remain available for pose synchronization and articulation.
    groups = {}
    for o in list(scene.objects):
        if o.type != "MESH" or o.parent is None:
            continue
        if o.modifiers:
            bpy.context.view_layer.objects.active = o
            for mod in list(o.modifiers):
                try:
                    bpy.ops.object.modifier_apply(modifier=mod.name)
                except RuntimeError:
                    pass
        groups.setdefault(
            (o.parent.name, tuple(m.name for m in o.data.materials)), []
        ).append(o)
    for objects in groups.values():
        if len(objects) < 2:
            continue
        bpy.ops.object.select_all(action="DESELECT")
        for o in objects:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.join()
