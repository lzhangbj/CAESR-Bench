"""D8.5 Blender look: materials by geom name, fixed interior lighting (runs inside Blender via the bridge).

style(bpy, scene, bodies, cams) is called by blender_bridge_server after the generic
scene build. Lighting and materials are fixed for development and the final replay
(C3 Section 3.6). Flat materials are the wave-1 baseline; textures, HDRI and meshes
belong to the visual upgrade.
"""


def _material(bpy, name, color, metallic=0.0, roughness=0.6):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = (*color, 1.0)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = roughness
    return mat


def style(bpy, scene, bodies, cams):
    wall = _material(bpy, 'd85_wall', (0.80, 0.78, 0.74), roughness=0.9)
    door = _material(bpy, 'd85_door', (0.48, 0.30, 0.17), roughness=0.55)
    steel = _material(bpy, 'd85_steel', (0.72, 0.73, 0.75), metallic=0.9, roughness=0.3)
    chassis = _material(bpy, 'd85_chassis', (0.16, 0.18, 0.22), metallic=0.2, roughness=0.6)
    rubber = _material(bpy, 'd85_rubber', (0.06, 0.06, 0.06), roughness=0.95)
    arm = _material(bpy, 'd85_arm', (0.93, 0.93, 0.94), roughness=0.45)
    hand = _material(bpy, 'd85_hand', (0.12, 0.12, 0.13), roughness=0.7)
    floor = _material(bpy, 'd85_floor', (0.42, 0.42, 0.44), roughness=0.85)
    goal = _material(bpy, 'd85_goal', (0.25, 0.60, 0.85), roughness=0.9)
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        n = obj.name
        if n.startswith('wall') or n.startswith('vest_'):
            mat = wall
        elif n.endswith('_panel'):
            mat = door
        elif n.startswith('handle1') or n.startswith('bar2'):
            mat = steel
        elif n in ('chassis', 'column', 'mast'):
            mat = chassis
        elif n.startswith('wheel') or n.startswith('caster'):
            mat = rubber
        elif n.startswith('link'):
            mat = arm
        elif n in ('palm', 'pad_left', 'pad_right'):
            mat = hand
        elif n == 'ground':
            mat = floor
        elif n == 'goal_mark':
            mat = goal
        else:
            continue
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        if n.startswith('link') or n.startswith('handle') or n.startswith('bar2'):
            for poly in obj.data.polygons:
                poly.use_smooth = True
    for obj in list(bpy.data.objects):
        if obj.type == 'LIGHT':
            bpy.data.objects.remove(obj)
    for i, (x, y) in enumerate(((-1.0, 0.0), (0.6, 0.0), (2.4, 0.0))):
        lamp = bpy.data.lights.new('d85_ceiling_%d' % i, 'AREA')
        lamp.energy = 120.0
        lamp.size = 1.2
        obj = bpy.data.objects.new('d85_ceiling_%d' % i, lamp)
        obj.location = (x, y, 3.0)
        scene.collection.objects.link(obj)
    world = scene.world
    bg = world.node_tree.nodes['Background']
    bg.inputs['Color'].default_value = (0.55, 0.57, 0.60, 1.0)
    bg.inputs['Strength'].default_value = 0.35
    scene.view_settings.view_transform = 'Standard'
