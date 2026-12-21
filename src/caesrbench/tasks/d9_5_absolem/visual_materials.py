"""RC2 industrial materials and surface detail; no collision or sensor extrinsics changes.

Procedural PBR only: deterministic, no downloaded textures, no terrain labels.
Bevels are <= 1 mm visual edge finishing; body overlays sit on existing casing.
"""

import math
from mathutils import Vector


def material(
    bpy,
    name,
    color,
    roughness=0.7,
    metallic=0.0,
    texture=False,
    scale=45.0,
    bump=0.0005,
):
    mat = bpy.data.materials.new("d95_rc2_" + name)
    mat.use_nodes = True
    nt = mat.node_tree
    bs = nt.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*color, 1)
    bs.inputs["Roughness"].default_value = roughness
    bs.inputs["Metallic"].default_value = metallic
    if texture:
        coords = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = scale
        noise.inputs["Detail"].default_value = 2.0
        noise.inputs["Roughness"].default_value = 0.7
        nt.links.new(coords.outputs["Object"], noise.inputs["Vector"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.15
        ramp.color_ramp.elements[0].color = (*(c * 0.86 for c in color), 1)
        ramp.color_ramp.elements[1].position = 0.85
        ramp.color_ramp.elements[1].color = (*(min(1, c * 1.1) for c in color), 1)
        nt.links.new(noise.outputs["Fac"], ramp.inputs[0])
        nt.links.new(ramp.outputs["Color"], bs.inputs["Base Color"])
        fine = nt.nodes.new("ShaderNodeTexNoise")
        fine.inputs["Scale"].default_value = scale * 9
        fine.inputs["Detail"].default_value = 1.0
        nt.links.new(coords.outputs["Object"], fine.inputs["Vector"])
        normal = nt.nodes.new("ShaderNodeBump")
        normal.inputs["Strength"].default_value = 0.25
        normal.inputs["Distance"].default_value = bump
        nt.links.new(fine.outputs["Fac"], normal.inputs["Height"])
        nt.links.new(normal.outputs["Normal"], bs.inputs["Normal"])
    return mat


def assign(obj, mat):
    obj.data.materials.clear()
    obj.data.materials.append(mat)


def cube(bpy, name, location, scale, mat, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=2, location=location)
    o = bpy.context.object
    o.name = "rc2_detail_" + name
    o.scale = scale
    assign(o, mat)
    if parent is not None:
        o.parent = parent
    return o


def style(bpy, scene, bodies, cams):
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.25
    bg = scene.world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.63, 0.72, 0.85, 1)
    bg.inputs["Strength"].default_value = 0.18
    for o in list(bpy.data.objects):
        if o.type == "LIGHT":
            bpy.data.objects.remove(o, do_unlink=True)
    # Daylight is invariant across courses, not an obstacle-specific cue.
    sun = bpy.data.lights.new("rc2_daylight", "SUN")
    sun.energy = 2.7
    sun.angle = math.radians(5)
    so = bpy.data.objects.new("rc2_daylight", sun)
    scene.collection.objects.link(so)
    so.rotation_euler = (math.radians(24), math.radians(-32), math.radians(-28))
    fill = bpy.data.lights.new("rc2_sky_softbox", "AREA")
    fill.energy = 400
    fill.shape = "DISK"
    fill.size = 12
    fo = bpy.data.objects.new("rc2_sky_softbox", fill)
    scene.collection.objects.link(fo)
    fo.location = (4, 1, 10)
    concrete = material(
        bpy, "concrete", (0.34, 0.325, 0.29), 0.88, texture=True, scale=38, bump=0.00065
    )
    wall = material(
        bpy, "cast_wall", (0.47, 0.45, 0.40), 0.91, texture=True, scale=24, bump=0.0008
    )
    rubber = material(
        bpy, "rubber", (0.028, 0.033, 0.035), 0.91, texture=True, scale=95, bump=0.00025
    )
    paint = material(
        bpy, "powder_coat", (0.42, 0.28, 0.065), 0.45, 0.35, True, 150, 0.00008
    )
    darkmetal = material(bpy, "anodized", (0.045, 0.055, 0.063), 0.36, 0.72)
    steel = material(bpy, "steel", (0.32, 0.36, 0.39), 0.3, 0.85)
    glass = material(bpy, "sensor_glass", (0.009, 0.024, 0.034), 0.12, 0.35)
    joint = material(bpy, "joint", (0.12, 0.12, 0.105), 0.95)
    goal = material(
        bpy, "goal_paint", (0.10, 0.36, 0.21), 0.8, texture=True, scale=65, bump=0.00015
    )
    originals = [o for o in bpy.data.objects if o.type == "MESH"]
    static = []
    for o in originals:
        name = o.name
        if name.startswith("visual_"):
            if "track_visual" in name or "flipper_visual" in name:
                assign(o, rubber)
                # Side covers are existing mesh faces; treads retain rubber.
                o.data.materials.append(darkmetal)
                extents = [
                    max(v.co[i] for v in o.data.vertices)
                    - min(v.co[i] for v in o.data.vertices)
                    for i in range(3)
                ]
                axis = min(range(3), key=lambda i: extents[i])
                for p in o.data.polygons:
                    if abs(p.normal[axis]) > 0.94:
                        p.material_index = 1
            elif any(
                k in name
                for k in [
                    "antenna",
                    "mobilicom",
                    "battery",
                    "jetson",
                    "holder",
                    "rear_sensor",
                ]
            ):
                assign(o, darkmetal)
            elif any(k in name for k in ["camera_link", "laser", "omnicam"]):
                assign(o, darkmetal)
            else:
                assign(o, paint)
            continue
        if name == "goal_mark":
            assign(o, goal)
        elif name.startswith("wall_"):
            assign(o, wall)
            static.append(o)
        elif name.startswith("pit_catch"):
            assign(o, concrete)
        else:
            assign(o, concrete)
        # Bake object scale before the tiny bevel so the radius stays metric.
        if len(o.data.polygons) == 6 and name != "goal_mark":
            for v in o.data.vertices:
                v.co.x *= o.scale.x
                v.co.y *= o.scale.y
                v.co.z *= o.scale.z
            o.scale = (1, 1, 1)
            bevel = o.modifiers.new("metric_edge_finish", "BEVEL")
            bevel.width = 0.0008
            bevel.segments = 2
    # Formwork tie marks: shallow surface discs, regularly spaced on EVERY wall.
    # No signs, arrows or per-terrain color coding; nothing projects into the course.
    for o in static:
        xs = [v.co.x for v in o.data.vertices]
        ys = [v.co.y for v in o.data.vertices]
        zs = [v.co.z for v in o.data.vertices]
        half = max(abs(x) for x in xs)
        side = max(abs(y) for y in ys)
        if half < 0.22:
            continue
        n = max(1, int(half * 2 / 0.9))
        for i in range(n):
            x = -half + (i + 0.5) * 2 * half / n
            for z in [-0.10, 0.30]:
                if not min(zs) < z < max(zs):
                    continue
                for sign in [-1, 1]:
                    bpy.ops.mesh.primitive_cylinder_add(
                        vertices=12, radius=0.009, depth=0.0002
                    )
                    mark = bpy.context.object
                    mark.name = "rc2_detail_form_tie"
                    mark.parent = o
                    mark.location = (x, sign * (side + 0.00015), z)
                    mark.rotation_euler = (math.pi / 2, 0, 0)
                    assign(mark, joint)
    # Ray-cast the actual source casing so fasteners cannot float above it.
    base = bodies.get("base_link")
    casing = bpy.data.objects.get("visual_base_link_visual")
    if base and casing:
        transform = casing.matrix_local
        inv = transform.inverted()
        for x in [-0.30, 0.10]:
            for y in [-0.12, 0.12]:
                origin = inv @ Vector((x, y, 0.6))
                direction = inv.to_3x3() @ Vector((0, 0, -1))
                hit, point, normal, _ = casing.ray_cast(origin, direction)
                if not hit:
                    continue
                point = transform @ point
                normal = (transform.to_3x3() @ normal).normalized()
                if normal.z < 0.8:
                    continue
                bpy.ops.mesh.primitive_cylinder_add(
                    vertices=6, radius=0.004, depth=0.0008
                )
                bolt = bpy.context.object
                bolt.name = "rc2_detail_fastener"
                bolt.parent = base
                bolt.location = point + normal * 0.0004
                bolt.rotation_mode = "QUATERNION"
                bolt.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(normal)
                assign(bolt, steel)
    # Ground outside the elevated test course, below the physical pit bottom.
    # Does not bridge any gap; same neutral slab for every case.
    ground = material(
        bpy, "yard", (0.095, 0.11, 0.115), 0.94, texture=True, scale=18, bump=0.0008
    )
    cube(bpy, "yard", (4, 0, -0.78), (30, 30, 0.025), ground)
    # Sensor housings remain source meshes; polished lens-like material is limited
    # to source camera front-facing polygons (no extra non-source cameras).
    for o in originals:
        if "camera_link_visual" in o.name:
            o.data.materials.append(glass)
            for p in o.data.polygons:
                if p.normal.z < -0.9:
                    p.material_index = 1
    scene["d95_visual_revision"] = "rc2-procedural-industrial-v1"
    scene["d95_visual_scope"] = (
        "surface materials and sub-millimetre finishing; physical model unchanged"
    )
