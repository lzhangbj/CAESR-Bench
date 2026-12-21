"""Accepted silver lab visual profile, EEVEE 32 samples.
Room envelopes are shared with physics; no observation overlays.
"""
from pathlib import Path
import runpy
import math
VISUAL_PROFILE = 'd72-flat-fast32-v2'
def _silver_style(bpy, scene, bodies, cams):
    import math
    from mathutils import Vector
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.view_settings.exposure = 0.
    background = scene.world.node_tree.nodes['Background']
    background.inputs['Color'].default_value = (.72, .77, .82, 1.)
    background.inputs['Strength'].default_value = .8
    # Keep the original one-light, one-shadow-pass budget.
    for obj in list(scene.objects):
        if obj.type == 'LIGHT':
            bpy.data.objects.remove(obj, do_unlink=True)
    for name, position, energy, size, color, shadows in (
        ('studio_key', (1., -2., 4.), 600., 4., (1., .94, .85), True),
    ):
        light = bpy.data.lights.new(name, 'AREA')
        light.energy = energy; light.shape = 'DISK'; light.size = size
        light.color = color; light.use_shadow = shadows
        obj = bpy.data.objects.new(name, light); scene.collection.objects.link(obj)
        obj.location = position
        obj.rotation_euler = (Vector((0., 0., .5)) - obj.location).to_track_quat('-Z', 'Y').to_euler()
    # Assign finishes by source mesh/body without changing geometry or physics.
    # Separate materials are needed: the source shares one silver material.
    finishes = {}
    def finish(name, color, metallic, roughness):
        if name not in finishes:
            mat = bpy.data.materials.new(name)
            mat.use_nodes = True
            bsdf = mat.node_tree.nodes.get('Principled BSDF')
            bsdf.inputs['Base Color'].default_value = (*color, 1.)
            bsdf.inputs['Metallic'].default_value = metallic
            bsdf.inputs['Roughness'].default_value = roughness
            finishes[name] = mat
        return finishes[name]
    silver = finish('shell_satin_silver', (.42, .46, .51), .65, .36)
    titanium = finish('joint_titanium_gray', (.20, .24, .29), .6, .40)
    graphite = finish('hand_graphite_metal', (.10, .13, .17), .55, .42)
    polymer = finish('source_black_polymer', (.022, .028, .035), 0., .52)
    for obj in scene.objects:
        if obj.type != 'MESH' or obj.name == 'ground': continue
        source = obj.data.materials[0] if obj.data.materials else None
        source_bsdf = source.node_tree.nodes.get('Principled BSDF') if source and source.use_nodes else None
        brightness = sum(source_bsdf.inputs['Base Color'].default_value[:3]) / 3. if source_bsdf else .7
        body = obj.parent.name if obj.parent else ''
        if brightness < .3:
            mat = polymer
        elif 'hand_' in body or 'wrist_' in body:
            mat = graphite
        elif any(part in body for part in ('shoulder_', 'elbow_', 'hip_roll', 'ankle_pitch', 'waist_')):
            mat = titanium
        else:
            mat = silver
        obj.data.materials.clear()
        obj.data.materials.append(mat)
    for obj in scene.objects:
        if obj.type == 'MESH' and obj.name != 'ground':
            for polygon in obj.data.polygons: polygon.use_smooth = True
            obj.data.set_sharp_from_angle(angle=math.radians(35.))
    floor = bpy.data.objects['ground']
    material = bpy.data.materials.new('metric_matte_grid')
    material.use_nodes = True
    nodes = material.node_tree.nodes; links = material.node_tree.links
    shader = nodes.get('Principled BSDF')
    shader.inputs['Roughness'].default_value = .78
    geometry = nodes.new('ShaderNodeNewGeometry')
    separate = nodes.new('ShaderNodeSeparateXYZ'); links.new(geometry.outputs['Position'], separate.inputs[0])
    def math_node(op, a, b):
        node = nodes.new('ShaderNodeMath'); node.operation = op
        if hasattr(a, 'is_output'): links.new(a, node.inputs[0])
        else: node.inputs[0].default_value = a
        if hasattr(b, 'is_output'): links.new(b, node.inputs[1])
        else: node.inputs[1].default_value = b
        return node.outputs[0]
    lines = []
    for axis in ('X','Y'):
        for spacing, width in ((.25,.005),(1.,.01)):
            x = separate.outputs[axis]
            phase = math_node('PINGPONG', x, spacing/2)
            lines.append(math_node('LESS_THAN', phase, width/2))
    mask = lines[0]
    for line in lines[1:]: mask = math_node('MAXIMUM', mask, line)
    mix = nodes.new('ShaderNodeMixRGB'); mix.inputs[1].default_value = (.055,.14,.13,1); mix.inputs[2].default_value = (.025,.065,.06,1)
    links.new(mask,mix.inputs[0])
    # Fixed material-only arrows every 2 m, pointing +world-X. No evaluator inputs.
    x=math_node('SUBTRACT',math_node('FLOORED_MODULO',separate.outputs['X'],2.),1.)
    y=math_node('SUBTRACT',math_node('FLOORED_MODULO',math_node('ADD',separate.outputs['Y'],1.),2.),1.)
    ay=math_node('ABSOLUTE',y,0.)
    tail=math_node('MULTIPLY',math_node('GREATER_THAN',x,-.3),math_node('LESS_THAN',x,.05))
    tail=math_node('MULTIPLY',tail,math_node('LESS_THAN',ay,.04))
    width=math_node('MULTIPLY',math_node('SUBTRACT',1.,math_node('DIVIDE',x,.3)),.16)
    head=math_node('MULTIPLY',math_node('GREATER_THAN',x,0.),math_node('LESS_THAN',x,.3))
    head=math_node('MULTIPLY',head,math_node('LESS_THAN',ay,width))
    arrow=math_node('MAXIMUM',tail,head)
    paint=nodes.new('ShaderNodeMixRGB');links.new(arrow,paint.inputs[0]);links.new(mix.outputs[0],paint.inputs[1])
    paint.inputs[2].default_value=(.035,.16,.42,1.)
    links.new(paint.outputs[0], shader.inputs['Base Color'])
    floor.data.materials.clear();floor.data.materials.append(material)
    for camera, *_ in cams.values(): camera.data.clip_start = .002

def _lab_style(bpy, scene, bodies, cams):
    from mathutils import Vector
    _silver_style(bpy, scene, bodies, cams)
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .18
    for obj in list(scene.objects):
        if obj.type == 'LIGHT': bpy.data.objects.remove(obj, do_unlink=True)
    def mat(name, color, roughness=.6, metallic=0):
        m=bpy.data.materials.new(name);m.use_nodes=True
        b=m.node_tree.nodes.get('Principled BSDF')
        b.inputs['Base Color'].default_value=(*color,1)
        b.inputs['Roughness'].default_value=roughness;b.inputs['Metallic'].default_value=metallic
        return m
    wall=mat('warm_offwhite_wall',(.55,.53,.48),.85)
    trim=mat('brushed_aluminum_trim',(.16,.18,.20),.32,.7)
    panel=mat('cool_wall_panel',(.25,.29,.31),.7)
    def box(name, loc, scale, material):
        bpy.ops.mesh.primitive_cube_add(size=1,location=loc)
        o=bpy.context.object;o.name=name;o.scale=scale;o.data.materials.append(material)
        bevel=o.modifiers.new('small_edge_bevel','BEVEL');bevel.width=.015;bevel.segments=2
        o.modifiers.new('weighted_normals','WEIGHTED_NORMAL')
        return o
    layout = runpy.run_path(str(Path(__file__).with_name('room_layout.py')))['ROOM_BOXES']
    for name, loc, dimensions, finish in layout:
        box(name, loc, dimensions, {'wall':wall, 'trim':trim, 'panel':panel}[finish])
    for name,loc,power,size,sy,color in [
        ('large_softbox',(-2,-1,4),950,3,2,(1,.94,.86)),
        ('cool_fill',(3,1,3.5),700,2,3,(.82,.9,1)),
        ('rim_strip',(-1,3,3),800,3,.6,(1,1,1))]:
        l=bpy.data.lights.new(name,'AREA');l.energy=power;l.shape='RECTANGLE';l.size=size;l.size_y=sy;l.color=color
        o=bpy.data.objects.new(name,l);scene.collection.objects.link(o);o.location=loc
        o.rotation_euler=(Vector((0,0,.7))-o.location).to_track_quat('-Z','Y').to_euler()
    # Realistic variation is subtle, at physical world scale, without displacement.
    for m in list(bpy.data.materials):
        if not m.use_nodes: continue
        b=m.node_tree.nodes.get('Principled BSDF')
        if not b:continue
        if m.name=='metric_matte_grid':
            b.inputs['Roughness'].default_value=.48
            noise=m.node_tree.nodes.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=220
            bump=m.node_tree.nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.12;bump.inputs['Distance'].default_value=.0007
            m.node_tree.links.new(noise.outputs['Fac'],bump.inputs['Height']);m.node_tree.links.new(bump.outputs['Normal'],b.inputs['Normal'])
            for n in m.node_tree.nodes:
                if n.bl_idname=='ShaderNodeMixRGB' and not n.inputs[1].is_linked:
                    n.inputs[1].default_value=(.065,.12,.105,1);n.inputs[2].default_value=(.045,.085,.075,1)
        elif m.name.startswith(('shell_satin','joint_titanium','hand_graphite')):
            b.inputs['Metallic'].default_value=.85
            b.inputs['Roughness'].default_value=.28 if m.name.startswith('shell') else .36
    scene.eevee.taa_render_samples=128
    scene.eevee.use_raytracing=True

def style(bpy, scene, bodies, cams):
    _lab_style(bpy,scene,bodies,cams)
    scene.eevee.use_raytracing=False
    scene.eevee.taa_render_samples=32
    # One dynamic shadow light; the fill/rim supply inexpensive direct highlights.
    for light in bpy.data.lights:
        light.use_shadow = light.name == 'large_softbox'
    # Fixed low-resolution studio reflection environment, built once at startup.
    # This approximates softboxes; it is not a baked physical room solution.
    w,h=256,128;pixels=[]
    for y in range(h):
        v=(y+.5)/h
        for x in range(w):
            u=(x+.5)/w
            key=math.exp(-((u-.20)/.055)**8-((v-.32)/.14)**8)
            fill=math.exp(-((u-.72)/.10)**8-((v-.35)/.09)**8)
            base=.12 if v<.5 else .045
            pixels.extend((base+key*2.8+fill*.8,base+key*2.65+fill*.9,base+key*2.45+fill,1))
    im=bpy.data.images.new('fixed_studio_reflection',width=w,height=h,float_buffer=True)
    im.pixels.foreach_set(pixels);im.update();im.pack()
    nodes=scene.world.node_tree.nodes;links=scene.world.node_tree.links
    env=nodes.new('ShaderNodeTexEnvironment');env.image=im
    bg=nodes.get('Background');links.new(env.outputs['Color'],bg.inputs['Color']);bg.inputs['Strength'].default_value=.35
    floor=bpy.data.materials['metric_matte_grid'];b=floor.node_tree.nodes.get('Principled BSDF')
    for link in list(b.inputs['Normal'].links):floor.node_tree.links.remove(link)
    for node in list(floor.node_tree.nodes):
        if node.bl_idname in ('ShaderNodeBump','ShaderNodeTexNoise'):floor.node_tree.nodes.remove(node)
    b.inputs['Roughness'].default_value=.55
