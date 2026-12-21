"""Optional architectural detail pass, layered over v1; no MuJoCo changes."""
import importlib.util
from pathlib import Path
from mathutils import Matrix


def style(bpy, scene, bodies, cams):
    spec = importlib.util.spec_from_file_location('visual_v1', Path(__file__).with_name('tiago_visual_v1.py'))
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    base.style(bpy, scene, bodies, cams)
    trim, _ = base.material(bpy, 'v2_frame_powdercoat', (.16, .20, .21), .36, .35)
    steel = bpy.data.materials['v1_satin_stainless']
    dark = bpy.data.materials['v1_robot_graphite']

    def bevel(obj, width):
        # Bake scale into mesh only; retain body-local pose and unchanged outer bounds.
        obj.data = obj.data.copy()
        obj.data.transform(Matrix.Diagonal((*obj.scale, 1)))
        obj.scale = (1, 1, 1)
        mod = obj.modifiers.new('small manufactured edge', 'BEVEL')
        mod.width = width
        mod.segments = 2
        mod.affect = 'EDGES'
        mod = obj.modifiers.new('face normals', 'WEIGHTED_NORMAL')
        mod.keep_sharp = True

    def box(name, parent, pos, size, mat, edge=.001):
        bpy.ops.mesh.primitive_cube_add(size=1)
        obj = bpy.context.object
        obj.name = name
        obj.parent = parent
        obj.location = pos
        obj.scale = size
        obj.data.materials.append(mat)
        bevel(obj, edge)
        return obj

    # Thin frame facings live OUTSIDE the existing one-metre opening.
    # Children follow the reviewer cutaway as well as the intact sensor geometry.
    for i in (1, 2):
        for side, sign in [('left', -1), ('right', 1)]:
            wall = bpy.data.objects[f'wall{i}_{side}']
            # Wall objects use scaled unit cubes. Add in parent-normalized coordinates.
            for face in (-1, 1):
                obj = box(f'v2_frame_{i}_{side}_{face}', wall,
                          (face*1.015, sign*.9466667, -.0916667), (.03, .1066667, 1.8166667), trim, .001)
                # Parent scale maps this to a 1.5 mm skin, 80 mm wide, 2.18 m tall.
        lintel = bpy.data.objects[f'wall{i}_lintel']
        for face in (-1, 1):
            box(f'v2_header_{i}_{face}', lintel, (face*1.015, 0, -.733333),
                (.03, 2, .533333), trim, .001)
        # Enclosed closer housing above the clear opening: fixed, not an extra control.
        box(f'v2_closer_case_{i}', lintel, (-1.18, .45, .40), (.36, .50, .28), steel, .008)
        box(f'v2_closer_seam_{i}', lintel, (-1.365, .45, .40), (.01, .39, .025), dark, .001)

    for i, direction in [(1, -1), (2, 1)]:
        panel = bpy.data.objects[f'door{i}_panel']
        bevel(panel, .002)
        # Hinge sleeves sit on the existing panel edge and follow the door body.
        # At most 3 mm cosmetic relief, away from the handle and push-bar contacts.
        for z in (.26, 1.03, 1.81):
            bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=.011, depth=.095)
            obj = bpy.context.object
            obj.name = f'v2_hinge_{i}_{z}'
            obj.parent = panel.parent
            obj.location = (-.012, direction*.017, z)
            obj.data.materials.append(steel)
            for p in obj.data.polygons:p.use_smooth = True
        # Flush fastener marks on the existing metal kickplate, no new affordance.
        for y in (direction*.08, direction*.92):
            for z in (.055, .235):
                box(f'v2_kickplate_fastener_{i}_{y}_{z}', panel.parent,
                    (-.0202, y, z), (.0004, .005, .005), dark, .0005)

    # Slightly tighter existing ceiling sources strengthen real contact shadows.
    # No extra lights, ray tracing, AO shader tricks, or sampling increases.
    for obj in bpy.data.objects:
        if obj.type == 'LIGHT':obj.data.size = .95
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .28
    scene.view_settings.exposure = .42
