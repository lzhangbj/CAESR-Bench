"""Task visual finish; all moving geometry follows the recorded physics bodies."""

import math

# Static active optical targets: body-fixed geometry, never an image overlay.
# Plate coordinates: +Y right, +Z up; dimensions in metres.
FIDUCIALS = [
    dict(id="F0", yz=[-0.26, 0.06], side=0.09, rgb=[1.0, 0.005, 0.005]),
    dict(id="F1", yz=[0.26, 0.06], side=0.09, rgb=[0.005, 1.0, 0.005]),
    dict(id="F2", yz=[-0.10, -0.08], side=0.09, rgb=[0.005, 0.005, 1.0]),
    dict(id="F3", yz=[0.10, -0.08], side=0.09, rgb=[1.0, 1.0, 0.005]),
    dict(id="N0", yz=[-0.015, -0.023], side=0.018, rgb=[1.0, 0.005, 1.0]),
    dict(id="N1", yz=[0.015, -0.023], side=0.018, rgb=[0.005, 1.0, 1.0]),
    dict(id="N2", yz=[-0.015, 0.023], side=0.018, rgb=[1.0, 0.18, 0.005]),
    dict(id="N3", yz=[0.015, 0.023], side=0.018, rgb=[0.18, 0.005, 1.0]),
]


def style(bpy, scene, bodies, cams):
    from mathutils import Vector, Matrix

    for o in list(bpy.data.objects):
        if o.type == "LIGHT":
            bpy.data.objects.remove(o, do_unlink=True)
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (0.008, 0.014, 0.027, 1)
    bg.inputs["Strength"].default_value = 0.35
    scene.view_settings.view_transform = "AgX"
    for name, pos, power, size in [
        ("Sun", (8, -10, 15), 3200, 8),
        ("Earth bounce", (4, 9, 7), 2200, 10),
        ("Rim", (-7, 0, 4), 1800, 6),
    ]:
        l = bpy.data.lights.new(name, "AREA")
        l.energy = power
        l.shape = "DISK"
        l.size = size
        o = bpy.data.objects.new(name, l)
        scene.collection.objects.link(o)
        o.location = pos
        o.rotation_euler = (
            (Vector((2, 0, 0)) - o.location).to_track_quat("-Z", "Y").to_euler()
        )

    def mat(name, c, metal=0.3, rough=0.35):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (*c, 1)
        b.inputs["Metallic"].default_value = metal
        b.inputs["Roughness"].default_value = rough
        return m

    white = mat("Ceramic white", (0.72, 0.78, 0.8), 0.28, 0.45)
    metal = mat("Brushed titanium", (0.39, 0.47, 0.52), 0.85, 0.3)
    gold = mat("MLI gold", (0.5, 0.27, 0.055), 0.8, 0.33)
    solar = mat("Photovoltaic blue", (0.008, 0.035, 0.13), 0.65, 0.26)
    dark = mat("Graphite", (0.025, 0.04, 0.055), 0.3, 0.4)
    orange = mat("Capture locks", (0.9, 0.25, 0.035), 0.35, 0.3)
    ink = mat("Black markings", (0.005, 0.008, 0.012), 0, 0.65)
    light = mat("White markings", (0.86, 0.91, 0.9), 0, 0.55)
    for o in list(scene.objects):
        if o.type != "MESH":
            continue
        material = metal
        if o.name.startswith(("habitat", "node")):
            material = white
        elif o.name.startswith("solar_"):
            material = solar
        elif o.name.startswith("vehicle_bus"):
            material = gold
        elif o.name.startswith("jaw_"):
            material = orange
        elif o.name.startswith("thruster"):
            material = dark
        o.data.materials.clear()
        o.data.materials.append(material)

    def box(name, pos, scale, m, parent):
        bpy.ops.mesh.primitive_cube_add(size=2)
        o = bpy.context.object
        o.name = name
        o.location = pos
        o.scale = scale
        o.data.materials.append(m)
        o.parent = bodies[parent]
        return o

    def text(name, value, pos, size, m, parent):
        c = bpy.data.curves.new(name, "FONT")
        c.body = value
        c.align_x = "CENTER"
        c.align_y = "CENTER"
        c.size = size
        c.extrude = 0.0002
        o = bpy.data.objects.new(name, c)
        scene.collection.objects.link(o)
        o.location = pos
        o.parent = bodies[parent]
        o.data.materials.append(m)
        # Text right = +Y, text up = +Z, outward normal = +X.
        o.rotation_euler = Matrix(((0, 0, 1), (1, 0, 0), (0, 1, 0))).to_euler()
        return o

    for side in (-1, 1):
        for ix in range(13):
            box(
                "PV bus bar",
                (-2.8 + ix * 2.8 / 12, side * 3.6, 0.037),
                (0.005, 1.7, 0.002),
                metal,
                "station",
            )
        for iy in range(17):
            box(
                "PV cell separation",
                (-1.4, side * 3.6 - 1.7 + iy * 3.4 / 16, 0.037),
                (1.4, 0.006, 0.002),
                metal,
                "station",
            )
    for i in range(5):
        # Narrow external seams within the existing habitat silhouette.
        x = -1.4 + i * 0.65
        for theta in range(0, 360, 30):
            a = math.radians(theta)
            box(
                "Habitat panel seam",
                (x, 0.998 * math.cos(a), 0.998 * math.sin(a)),
                (0.005, 0.008, 0.008),
                metal,
                "station",
            )
    for port, y in [("A", 1.45), ("B", -1.45)]:
        text("Port " + port, "PORT " + port, (2.306, y, 0.92), 0.065, light, "station")
        for f in FIDUCIALS:
            m = bpy.data.materials.new("Beacon " + f["id"])
            m.use_nodes = True
            nodes = m.node_tree.nodes
            nodes.clear()
            emit = nodes.new("ShaderNodeEmission")
            emit.inputs["Color"].default_value = (*f["rgb"], 1)
            emit.inputs["Strength"].default_value = 1.0
            output = nodes.new("ShaderNodeOutputMaterial")
            m.node_tree.links.new(emit.outputs[0], output.inputs["Surface"])
            box(
                "Optical target " + port + " " + f["id"],
                (2.308, y + f["yz"][0], 0.80 + f["yz"][1]),
                (0.001, f["side"] / 2, f["side"] / 2),
                m,
                "station",
            )
    # Flush panels on service spacecraft; no new unmodelled protruding structures.
    for y in [-0.551, 0.551]:
        box("Service radiator", (0.05, y, 0.05), (0.42, 0.001, 0.34), white, "vehicle")
        for z in [-0.2, -0.1, 0, 0.1, 0.2, 0.3]:
            box(
                "Radiator fin",
                (0.05, y * 1.001, z),
                (0.39, 0.001, 0.004),
                metal,
                "vehicle",
            )
    for y in [-0.22, 0.22]:
        box(
            "Navigation camera surround",
            (-0.742, y, 0.68),
            (0.003, 0.055, 0.055),
            dark,
            "vehicle",
        )
    text("Bus lettering", "WB / SERVICE 03", (0.651, 0, 0.1), 0.09, light, "vehicle")
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        cam.data.clip_start = 0.03
        cam.data.clip_end = 150
    refine_surfaces(
        bpy, scene, bodies, mat, box, text, white, metal, gold, dark, ink, light
    )


def refine_surfaces(
    bpy, scene, bodies, mat, box, text, white, metal, gold, dark, ink, light
):
    """Procedural visual v3: surface finish only, on the actual rigid bodies.

    No changed lighting, targets, camera calibration or collision mesh. Flush
    trim is at most 6 mm thick; contact faces and camera apertures stay clear.
    """
    from mathutils import Vector

    # Real-scale foil wrinkles and brushed metal microstructure, not displaced
    # collision surfaces. Generated coordinates move with the object.
    for material, scale, strength, distance in [
        (gold, 38, 0.32, 0.008),
        (metal, 120, 0.12, 0.001),
        (white, 85, 0.08, 0.001),
    ]:
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = scale
        noise.inputs["Detail"].default_value = 3.0
        noise.inputs["Roughness"].default_value = 0.7
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = strength
        bump.inputs["Distance"].default_value = distance
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], nodes["Principled BSDF"].inputs["Normal"])
    # Small inward bevels remove blocky razor edges without expanding envelopes.
    for o in list(scene.objects):
        if o.type == "MESH" and o.name.startswith(
            ("vehicle_bus", "node", "jaw_", "Service radiator")
        ):
            bevel = o.modifiers.new("Machined edge radius", "BEVEL")
            bevel.width = (
                0.006 if o.name.startswith(("vehicle_bus", "node")) else 0.0015
            )
            bevel.segments = 3
            o.modifiers.new("Weighted surface normals", "WEIGHTED_NORMAL")

    def hoop(name, x, y, z, r, t, parent, material):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=r,
            minor_radius=t,
            major_segments=64,
            minor_segments=8,
            location=(x, y, z),
            rotation=(0, math.pi / 2, 0),
        )
        o = bpy.context.object
        o.name = name
        o.parent = bodies[parent]
        o.data.materials.append(material)
        for poly in o.data.polygons:
            poly.use_smooth = True
        return o

    # Pressure-vessel circumferential seams and small flush blanket fasteners.
    for x in [-1.52, -1.04, -0.52, 0, 0.52, 1.04, 1.52]:
        hoop("Pressure vessel seam", x, 0, 0, 1.001, 0.002, "station", metal)
    for x in [-1.3, -0.78, -0.26, 0.26, 0.78, 1.3]:
        for i in range(16):
            a = 2 * math.pi * i / 16
            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=8,
                ring_count=4,
                radius=0.009,
                location=(x, 0.995 * math.cos(a), 0.995 * math.sin(a)),
            )
            o = bpy.context.object
            o.name = "Thermal blanket fastener"
            o.parent = bodies["station"]
            o.data.materials.append(metal)
    # PV cells use one mesh per wing and eight subtle fixed blue variations.
    cellm = [
        mat(
            "Silicon cell %02d" % i,
            (0.009 + i * 0.0008, 0.026 + i * 0.0014, 0.075 + i * 0.003),
            0.68,
            0.24 + i * 0.009,
        )
        for i in range(8)
    ]
    for side in [-1, 1]:
        vertices = []
        faces = []
        for ix in range(12):
            for iy in range(16):
                x = -2.8 + (ix + 0.5) * 2.8 / 12
                y = side * 3.6 - 1.7 + (iy + 0.5) * 3.4 / 16
                dx = 2.8 / 24 - 0.009
                dy = 3.4 / 32 - 0.009
                j = len(vertices)
                vertices.extend(
                    [
                        (x - dx, y - dy, 0.039),
                        (x + dx, y - dy, 0.039),
                        (x + dx, y + dy, 0.039),
                        (x - dx, y + dy, 0.039),
                    ]
                )
                faces.append((j, j + 1, j + 2, j + 3))
        mesh = bpy.data.meshes.new("Photovoltaic cell faces")
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        o = bpy.data.objects.new("Solar array cell laminate", mesh)
        scene.collection.objects.link(o)
        o.parent = bodies["station"]
        for m in cellm:
            mesh.materials.append(m)
        for i, p in enumerate(mesh.polygons):
            p.material_index = (i * 17 + i // 16) % 8
        for y in [side * 3.6 - 1.69, side * 3.6 + 1.69]:
            box(
                "Array perimeter rail",
                (-1.4, y, 0.038),
                (1.395, 0.009, 0.003),
                metal,
                "station",
            )
        for x in [-2.79, -0.01]:
            box(
                "Array perimeter rail",
                (x, side * 3.6, 0.038),
                (0.009, 1.69, 0.003),
                metal,
                "station",
            )
    # Closed rear pressure-vessel end cap has visual concentric machining only.
    for radius in [0.25, 0.72, 0.94]:
        hoop("End cap machining", -1.603, 0, 0, radius, 0.002, "station", metal)
    # Mount-side trim and bolts follow the compliant capture bodies, not the
    # station root. Never bridge the jaw slides with decorative geometry.
    for port, y in [("A", 1.45), ("B", -1.45)]:
        hoop(
            "Capture outer machining",
            0.022,
            0,
            0,
            0.497,
            0.001,
            "capture_" + port,
            metal,
        )
        for i in range(12):
            a = 2 * math.pi * i / 12
            box(
                "Capture face fastener",
                (0.023, 0.478 * math.cos(a), 0.478 * math.sin(a)),
                (0.001, 0.006, 0.006),
                dark,
                "capture_" + port,
            )
        # Numbering is engraved alongside the existing board, outside all targets.
        text(
            "Interface serial " + port,
            "WB  /  " + port + "-03",
            (2.306, y, 0.675),
            0.022,
            light,
            "station",
        )
        for i in range(3):
            box(
                "Jaw wear insert",
                (0, 0.069, 0),
                (0.022, 0.001, 0.045),
                metal,
                "jaw_" + port + "_" + str(i),
            )
    # Service-craft thermal blankets, access panels and hardware stay flush.
    for side in [-1, 1]:
        for x in [-0.56, -0.44, 0.44, 0.56]:
            box(
                "Blanket retaining tape",
                (x, side * 0.552, 0),
                (0.006, 0.001, 0.49),
                metal,
                "vehicle",
            )
        for z in [-0.48, 0.48]:
            box(
                "Blanket perimeter tape",
                (0, side * 0.552, z),
                (0.60, 0.001, 0.006),
                metal,
                "vehicle",
            )
        for x in [-0.35, 0.35]:
            for z in [-0.25, 0.25]:
                box(
                    "Radiator captive screw",
                    (x, side * 0.554, z),
                    (0.009, 0.001, 0.009),
                    dark,
                    "vehicle",
                )
    box("Top service hatch", (0, 0, 0.551), (0.38, 0.32, 0.001), white, "vehicle")
    for x in [-0.37, 0.37]:
        box("Hatch seam", (x, 0, 0.552), (0.003, 0.32, 0.001), dark, "vehicle")
    for y in [-0.31, 0.31]:
        box("Hatch seam", (0, y, 0.552), (0.38, 0.003, 0.001), dark, "vehicle")
    for x in [-0.32, 0.32]:
        for y in [-0.26, 0.26]:
            box(
                "Hatch captive screw",
                (x, y, 0.553),
                (0.009, 0.009, 0.001),
                metal,
                "vehicle",
            )
    # Solid thruster envelopes remain unchanged. Visual lip/cap details describe
    # the twelve existing exits, with no plume geometry or extra actuator.
    for axis in range(3):
        arm_axis = (axis + 1) % 3
        for arm_sign in [-1, 1]:
            for direction in [-1, 1]:
                r = Vector((0, 0, 0))
                r[arm_axis] = arm_sign * 0.65
                f = Vector((0, 0, 0))
                f[axis] = direction
                tip = r - f * 0.185
                bpy.ops.mesh.primitive_torus_add(
                    major_radius=0.025,
                    minor_radius=0.004,
                    major_segments=24,
                    minor_segments=8,
                    location=tip,
                )
                o = bpy.context.object
                o.name = "Thruster exit lip"
                o.rotation_euler = f.to_track_quat("Z", "Y").to_euler()
                o.parent = bodies["vehicle"]
                o.data.materials.append(metal)
    # Batch static decoration by rigid parent and material to bound scene setup
    # and GLB draw calls; dynamic bodies remain separate.
    groups = {}
    for o in list(scene.objects):
        if o.type == "MESH" and o.name.startswith(
            (
                "Thermal blanket fastener",
                "PV bus bar",
                "PV cell separation",
                "Capture face fastener",
                "Blanket ",
                "Radiator captive",
                "Hatch ",
                "Thruster exit",
                "Array perimeter",
            )
        ):
            groups.setdefault((o.parent.name, o.active_material.name), []).append(o)
    for objects in groups.values():
        bpy.ops.object.select_all(action="DESELECT")
        for o in objects:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.join()


_original_style = style


def style(bpy, scene, bodies, cams):
    """V4 assembly finish. Contact geometry/optical targets are not modified.
    Main-shell bevels are inward (<=40 mm); overlays <=8 mm. Collision envelopes
    remain conservative and decorative details are not extra contact surfaces.
    """
    _original_style(bpy, scene, bodies, cams)
    from mathutils import Vector

    def material(name, color, metal, rough):
        m = bpy.data.materials.new(name)
        m.diffuse_color = (*color, 1)
        m.use_nodes = True
        p = m.node_tree.nodes.get("Principled BSDF")
        p.inputs["Base Color"].default_value = (*color, 1)
        p.inputs["Metallic"].default_value = metal
        p.inputs["Roughness"].default_value = rough
        return m

    silver = material("V4 satin aluminium", (0.38, 0.43, 0.48), 0.72, 0.38)
    cream = material("V4 thermal fabric", (0.71, 0.72, 0.68), 0.08, 0.71)
    black = material("V4 joint gasket", (0.018, 0.024, 0.028), 0.12, 0.62)
    foil = material("V4 amber insulation", (0.32, 0.16, 0.025), 0.72, 0.39)
    nodes = foil.node_tree.nodes
    links = foil.node_tree.links
    n = nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 24
    n.inputs["Detail"].default_value = 2.5
    n.inputs["Roughness"].default_value = 0.8
    b = nodes.new("ShaderNodeBump")
    b.inputs["Distance"].default_value = 0.012
    b.inputs["Strength"].default_value = 0.55
    links.new(n.outputs["Fac"], b.inputs["Height"])
    links.new(b.outputs[0], nodes["Principled BSDF"].inputs["Normal"])

    def mesh(name, verts, faces, mat, parent):
        m = bpy.data.meshes.new(name)
        m.from_pydata(verts, [], faces)
        m.update()
        o = bpy.data.objects.new(name, m)
        scene.collection.objects.link(o)
        o.parent = bodies[parent]
        o.data.materials.append(mat)
        return o

    def box(name, pos, half, mat, parent, bevel=0.004):
        bpy.ops.mesh.primitive_cube_add(size=2)
        o = bpy.context.object
        o.name = name
        o.location = pos
        o.scale = half
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        o.parent = bodies[parent]
        o.data.materials.append(mat)
        mod = o.modifiers.new("Rounded manufactured edge", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        o.modifiers.new("Surface normals", "WEIGHTED_NORMAL")
        return o

    for o in list(scene.objects):
        if o.type != "MESH":
            continue
        if o.name in ("vehicle_bus", "node", "habitat"):
            for mod in list(o.modifiers):
                o.modifiers.remove(mod)
            mod = o.modifiers.new("Shell edge transition", "BEVEL")
            mod.width = 0.04
            mod.segments = 6
            o.modifiers.new("Shell normals", "WEIGHTED_NORMAL")
        if o.name == "vehicle_bus":
            o.data.materials.clear()
            o.data.materials.append(black)
        if o.name.startswith("solar_"):
            o.data.materials.clear()
            o.data.materials.append(
                material("V4 solar backing", (0.014, 0.028, 0.06), 0.35, 0.47)
            )
    for m in bpy.data.materials:
        if m.name.startswith("Silicon cell"):
            bs = m.node_tree.nodes.get("Principled BSDF")
            bs.inputs["Metallic"].default_value = 0.16
            bs.inputs["Roughness"].default_value = 0.48
    # Distinct curved fabric blanket panels around the real cylindrical habitat.
    for ix in range(6):
        x0 = -1.55 + ix * 0.515
        x1 = x0 + 0.497
        for j in range(12):
            a0 = 2 * math.pi * j / 12 + 0.012
            a1 = 2 * math.pi * (j + 1) / 12 - 0.012
            verts = []
            for x in (x0, x1):
                for k in range(9):
                    a = a0 + (a1 - a0) * k / 8
                    r = 1.003 + 0.002 * math.sin(k * math.pi / 8)
                    verts.append((x, r * math.cos(a), r * math.sin(a)))
            o = mesh(
                "V4 pressure-shell quilt",
                verts,
                [(k, k + 1, k + 10, k + 9) for k in range(8)],
                cream,
                "station",
            )
            for p in o.data.polygons:
                p.use_smooth = True
    # Foil panels form subtly uneven cloth geometry, rather than a plain gold cube.
    for axis in (0, 1, 2):
        others = [a for a in range(3) if a != axis]
        half = [0.65, 0.55, 0.55]
        for sign in (-1, 1):
            # Front docking face stays clear of the neck and optical hardware.
            if axis == 0 and sign == -1:
                continue
            verts = []
            faces = []
            nu = 16
            nv = 14
            for i in range(nu + 1):
                for j in range(nv + 1):
                    p = [0.0, 0.0, 0.0]
                    u = i / nu
                    v = j / nv
                    p[others[0]] = (2 * u - 1) * (half[others[0]] - 0.045)
                    p[others[1]] = (2 * v - 1) * (half[others[1]] - 0.045)
                    wrinkle = (
                        0.004
                        * math.sin(18 * u + 5 * math.sin(7 * v))
                        * math.sin(math.pi * u)
                        * math.sin(math.pi * v)
                    )
                    p[axis] = sign * (half[axis] + 0.0005 + wrinkle * 0.08)
                    verts.append(p)
            for i in range(nu):
                for j in range(nv):
                    q = i * (nv + 1) + j
                    faces.append((q, q + 1, q + nv + 2, q + nv + 1))
            o = mesh("V4 fitted thermal blanket", verts, faces, foil, "vehicle")
            for p in o.data.polygons:
                p.use_smooth = True
    # Flush structural edging and inlaid panels articulate the existing node.
    for y in (-1.65, -0.85, 0, 0.85, 1.65):
        box("V4 node frame", (1.25, y, 0.654), (0.405, 0.012, 0.003), silver, "station")
    for y in (-1.25, -0.4, 0.4, 1.25):
        box("V4 node inset", (1.25, y, 0.653), (0.35, 0.32, 0.002), cream, "station")
    # Collar machining, mounting faces and physical actuator bodies remain visible.
    for port in ("A", "B"):
        for i in range(3):
            box(
                "V4 actuator cover",
                (-0.002, 0, 0),
                (0.024, 0.061, 0.075),
                silver,
                "jaw_" + port + "_" + str(i),
                0.003,
            )
            box(
                "V4 actuator stripe",
                (0.024, 0, 0),
                (0.0005, 0.046, 0.008),
                black,
                "jaw_" + port + "_" + str(i),
                0.0002,
            )
    for o in list(scene.objects):
        if o.type == "LIGHT":
            if o.name == "Sun":
                o.data.energy = 4200
                o.data.size = 4
                o.data.color = (1.0, 0.93, 0.82)
            elif o.name == "Earth bounce":
                o.data.energy = 1400
                o.data.size = 10
                o.data.color = (0.7, 0.82, 1.0)
            elif o.name == "Rim":
                o.data.energy = 2100
                o.data.size = 5
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.22
    # Limit object overhead; retain a separate mesh for each rigid parent/material.
    groups = {}
    for o in list(scene.objects):
        if o.type == "MESH" and o.name.startswith("V4") and not o.modifiers:
            groups.setdefault((o.parent.name, o.active_material.name), []).append(o)
    for objects in groups.values():
        bpy.ops.object.select_all(action="DESELECT")
        for o in objects:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.join()
