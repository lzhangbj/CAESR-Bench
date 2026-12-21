"""Prepared UV assets, shared baked concrete, and encoder-driven display-only belts."""

import math
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ASSETS = HERE / "assets/visual"
base = {"__file__": str(HERE / "visual_materials.py")}
exec((HERE / "visual_materials.py").read_text(), base)
geom = {}
exec((HERE / "visual_belts.py").read_text(), geom)
BELTS = geom["BELTS"]
TREADS = {}
LAST = {}


def mesh_object(bpy, name, vertices, faces, parent, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    base["assign"](obj, mat)
    return obj


def textured(bpy, name, image):
    mat = base["material"](bpy, "v3_" + name, (0.4, 0.4, 0.4), 0.43, 0.35)
    n = mat.node_tree.nodes
    l = mat.node_tree.links
    bs = n.get("Principled BSDF")
    tex = n.new("ShaderNodeTexImage")
    tex.image = image
    if name in ("body", "top_box"):
        sep = n.new("ShaderNodeSeparateColor")
        l.new(tex.outputs["Color"], sep.inputs[0])
        sub = n.new("ShaderNodeMath")
        sub.operation = "SUBTRACT"
        l.new(sep.outputs["Blue"], sub.inputs[0])
        l.new(sep.outputs["Red"], sub.inputs[1])
        mask = n.new("ShaderNodeMath")
        mask.operation = "GREATER_THAN"
        mask.inputs[1].default_value = 0.25
        l.new(sub.outputs[0], mask.inputs[0])
        mix = n.new("ShaderNodeMixRGB")
        mix.inputs[2].default_value = (0.42, 0.28, 0.065, 1)
        l.new(mask.outputs[0], mix.inputs[0])
        l.new(tex.outputs["Color"], mix.inputs[1])
        l.new(mix.outputs[0], bs.inputs["Base Color"])
        metal = n.new("ShaderNodeMapRange")
        metal.inputs["To Min"].default_value = 0.65
        metal.inputs["To Max"].default_value = 0.16
        l.new(mask.outputs[0], metal.inputs[0])
        l.new(metal.outputs[0], bs.inputs["Metallic"])
    else:
        l.new(tex.outputs["Color"], bs.inputs["Base Color"])
    return mat


def style(bpy, scene, bodies, cams):
    TREADS.clear()
    LAST.clear()
    # Record source datablock names before the RC2 finishing pass.
    original = {
        o.name: o.data.name.split(".")[0]
        for o in bpy.data.objects
        if o.type == "MESH" and o.name.startswith("visual_")
    }
    base["style"](bpy, scene, bodies, cams)
    with bpy.data.libraries.load(str(ASSETS / "robot.blend"), link=False) as (src, dst):
        dst.meshes = list(src.meshes)
        dst.images = list(src.images)
    loaded = {m.name: m for m in dst.meshes}
    images = {i.name: i for i in dst.images}
    for name, source in original.items():
        obj = bpy.data.objects[name]
        if name.endswith("track_visual") or name.endswith("flipper_visual"):
            obj.hide_render = True
            continue
        mesh = loaded.get("d95_v3_mesh_" + source)
        if mesh is not None:
            mat = obj.data.materials[0]
            obj.data = mesh.copy()
            base["assign"](obj, mat)
            img = images.get("d95_v3_" + source + "_color.png")
            if img:
                base["assign"](obj, textured(bpy, source, img))
        else:
            for p in obj.data.polygons:
                p.use_smooth = True
            obj.data.set_sharp_from_angle(angle=math.radians(35))
    rubber = base["material"](bpy, "v3_belt", (0.025, 0.032, 0.035), 0.84)
    treadmat = base["material"](bpy, "v3_tread", (0.055, 0.061, 0.062), 0.8)
    metal = base["material"](bpy, "v3_sideplate", (0.12, 0.14, 0.15), 0.38, 0.7)
    hubmat = base["material"](bpy, "v3_hub", (0.32, 0.34, 0.35), 0.32, 0.8)
    for name in BELTS:
        parent = bodies[name]
        path, tangent, arc, width = geom["profile"](name)
        normals = np.column_stack((tangent[:, 1], -tangent[:, 0]))
        inner = path - 0.008 * normals
        verts = [(x, side * width / 2, z) for side in (-1, 1) for x, z in inner]
        N = len(path)
        faces = [(i, (i + 1) % N, (i + 1) % N + N, i + N) for i in range(N)]
        mesh_object(bpy, "v3_band_" + name, verts, faces, parent, rubber)
        # Inset side cover, leaving a readable rubber edge around it.
        inset = path - 0.018 * normals
        cover = [
            (x, side * (width / 2 - 0.002), z) for side in (-1, 1) for x, z in inset
        ]
        mesh_object(
            bpy,
            "v3_cover_" + name,
            cover,
            [tuple(range(N - 1, -1, -1)), tuple(range(N, 2 * N))],
            parent,
            metal,
        )
        vertices = geom["tread_vertices"](name, 0)
        TREADS[name] = mesh_object(
            bpy,
            "v3_treads_" + name,
            vertices.tolist(),
            geom["tread_faces"](len(vertices) // 8),
            parent,
            treadmat,
        )
        main = name.endswith("track")
        centers = (
            [(-0.25, 0.01855, 0.05), (0.25, 0.01855, 0.05), (0, 0.01855, 0.038)]
            if main
            else [(0, 0, 0.05), (0.33 if "left" in name else -0.33, 0, 0.017)]
        )
        for x, z, r in centers:
            for side in (-1, 1):
                bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=r, depth=0.002)
                hub = bpy.context.object
                hub.name = "v3_hub_" + name
                hub.parent = parent
                hub.location = (x, side * (width / 2 - 0.0005), z)
                hub.rotation_euler = (math.pi / 2, 0, 0)
                base["assign"](hub, hubmat)
    # Merge static belt components per body: no per-hub runtime draw/update objects.
    for name in BELTS:
        parts = [
            o
            for o in bpy.data.objects
            if o.type == "MESH"
            and o.parent == bodies[name]
            and o.name.startswith(("v3_band_", "v3_cover_", "v3_hub_"))
        ]
        bpy.ops.object.select_all(action="DESELECT")
        for obj in parts:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = parts[0]
        bpy.ops.object.join()
        bpy.context.object.name = "v3_static_" + name
    bpy.ops.object.select_all(action="DESELECT")
    concrete = base["material"](bpy, "v3_baked_concrete", (0.38, 0.36, 0.33), 0.85)
    n = concrete.node_tree.nodes
    l = concrete.node_tree.links
    bs = n.get("Principled BSDF")
    for suffix, target in [
        ("color", "Base Color"),
        ("roughness", "Roughness"),
        ("normal", "Normal"),
    ]:
        image = bpy.data.images.load(
            str(ASSETS / ("concrete_" + suffix + ".png")), check_existing=True
        )
        if suffix != "color":
            image.colorspace_settings.name = "Non-Color"
        tex = n.new("ShaderNodeTexImage")
        tex.image = image
        tex.extension = "REPEAT"
        if suffix == "normal":
            norm = n.new("ShaderNodeNormalMap")
            norm.inputs["Strength"].default_value = 0.5
            l.new(tex.outputs["Color"], norm.inputs["Color"])
            l.new(norm.outputs[0], bs.inputs[target])
        else:
            l.new(tex.outputs["Color"], bs.inputs[target])
    for obj in list(bpy.data.objects):
        if (
            obj.type != "MESH"
            or obj.name.startswith(("visual_", "v3_", "rc2_detail_"))
            or obj.name == "goal_mark"
        ):
            continue
        base["assign"](obj, concrete)
        uv = obj.data.uv_layers.active or obj.data.uv_layers.new(
            name="Metric concrete UV"
        )
        for p in obj.data.polygons:
            axis = max(range(3), key=lambda k: abs(p.normal[k]))
            axes = [i for i in range(3) if i != axis]
            for li in p.loop_indices:
                v = obj.data.vertices[obj.data.loops[li].vertex_index].co
                uv.data[li].uv = (v[axes[0]] / 1.5, v[axes[1]] / 1.5)
    scene.view_settings.exposure = 0
    bpy.data.lights["rc2_daylight"].energy = 2.5
    scene["d95_visual_revision"] = "v3-source-uv-baked-surfaces-encoder-belts"
    import runpy
    runpy.run_path(str(HERE / "visual_realism.py"))["style"](bpy, scene, bodies, cams)


def update(bpy, scene, bodies, state):
    for name, phase in state.get("belt_displacement_m", {}).items():
        if name not in TREADS or LAST.get(name) == phase:
            continue
        obj = TREADS[name]
        vertices = geom["tread_vertices"](name, phase)
        obj.data.vertices.foreach_set("co", vertices.ravel())
        obj.data.update()
        LAST[name] = phase
