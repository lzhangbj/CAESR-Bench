"""D8.5 architectural/product study r3; Blender-only, original physical bodies.

Wood049 maps are CC0 (manifest in realism_assets). No physics/camera changes.
All new geometry is attached to its actual rigid body. Native EEVEE preset.
"""
import importlib.util
import json
import math
from pathlib import Path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def style(bpy, scene, bodies, cams):
    from mathutils import Vector
    assert bpy.app.version[:3] == (4, 5, 3)
    folder = Path(__file__).parent
    load('d85_r3_base', folder / 'visual_v4.py').style(bpy, scene, bodies, cams)
    shared = folder.parent / 'c3_common'
    art = load('d85_r3_builder', shared / 'd8_structural_art.py')
    b = art.Builder(bpy, scene, bodies)
    steel = b.mat('r3 satin stainless', (.48, .51, .53), 1, .28)
    brushed = b.mat('r3 brushed sheet', (.40, .43, .45), 1, .38)
    anodized = b.mat('r3 finger anodized aluminium', (.16, .19, .21), .85, .31)
    shell = b.mat('r3 ivory polymer', (.72, .73, .70), 0, .29)
    graphite = b.mat('r3 graphite joint cover', (.055, .065, .072), 0, .37)
    rubber = b.mat('r3 elastomer contact pad', (.024, .029, .032), 0, .73)
    seal = b.mat('r3 seals and reveals', (.042, .047, .048), 0, .67)
    trim = b.mat('r3 warm grey enamel frame', (.29, .32, .32), 0, .32)
    wall = b.mat('r3 mineral wall paint', (.71, .70, .65), 0, .83)
    skirting = b.mat('r3 charcoal coved skirting', (.10, .125, .13), 0, .49)
    ceiling = b.mat('r3 ceiling paint', (.76, .77, .74), 0, .85)
    lens = b.mat('r3 sensor optical window', (.014, .027, .036), .25, .14)
    # Reuse the existing continuous shell meshes, preserving all joint geometry.
    # Assign functional finger surfaces separately instead of blackening the link.
    for obj in list(scene.objects):
        if obj.type != 'MESH':
            continue
        name = obj.name
        if name.startswith(('v2_frame_', 'v2_header_', 'v2_closer_', 'v2_kickplate_')):
            obj.hide_render = True
        if name.startswith(('wall', 'vest_', 'outer_')):
            obj.data.materials.clear(); obj.data.materials.append(wall)
        if '_visual_' not in name:
            continue
        old = obj.data.materials[0].name if obj.data.materials else ''
        material = shell if 'powdercoat' in old else graphite
        if 'wheel' in name:
            material = rubber
        if 'finger' in name:
            obj.data = obj.data.copy()
            obj.data.materials.clear()
            obj.data.materials.append(anodized)
            obj.data.materials.append(rubber)
            # Classify in the actual finger-body coordinates, independent of
            # the compiled mesh's principal-axis transform.
            for face in obj.data.polygons:
                point = obj.matrix_local @ face.center
                face.material_index = int(point.z < -.185)
            continue
        obj.data.materials.clear(); obj.data.materials.append(material)

    # Product contours: bevel the existing shells inward instead of adding a
    # larger cosmetic body around the collision mesh. Preserve separate links.
    finish_module = load('d85_r3_finish', shared/'d8_manufactured_finish.py')
    for name in ('head_2_link_visual_0','head_1_link_visual_0','torso_lift_link_visual_0'):
        obj=bpy.data.objects.get(name)
        if obj:
            finish_module.edge(bpy,obj,.003)
    # Front optics in the head's native frame (X forward, Y up, Z sideways).
    # The RGB optical centre at (.10,.08,0) stays unobstructed; these are flush
    # finish details, not additional exposed sensors or cameras.
    head=bodies['head_2_link']
    for z in (-.045,.045):
        b.rod('r3 optical bezel',(.106,.08,z),(.1075,.08,z),.017,graphite,head,32)
        b.rod('r3 optical lens',(.1075,.08,z),(.108,.08,z),.012,lens,head,32)
    # Corrugated telescoping-column cover, all relief inside its old envelope.
    column=bpy.data.objects.get('base_link_visual_7')
    if column:
        lo,hi=b.bounds(column);b.hide(column)
        center=[(lo[k]+hi[k])/2 for k in range(3)]
        b.box('r3 lift column core',center,(hi[0]-lo[0]-.004,hi[1]-lo[1]-.004,hi[2]-lo[2]),graphite,column.parent,.004)
        count=18
        for j in range(count):
            z=lo[2]+(j+.5)*(hi[2]-lo[2])/count
            b.box('r3 lift column bellows',(center[0],center[1],z),(hi[0]-lo[0],hi[1]-lo[1],.006),rubber,column.parent,.002)

    assets = folder / 'realism_assets'
    if not assets.exists():
        assets = folder / 'assets' / 'realism_r3'
    images = {}
    for kind in ('Color', 'Roughness'):
        img = bpy.data.images.load(str(assets / f'Wood049_1K-JPG_{kind}.jpg'), check_existing=True)
        img.colorspace_settings.name = 'sRGB' if kind == 'Color' else 'Non-Color'
        images[kind] = img

    def veneer(parent, shift):
        mat = b.mat('r3 oak veneer ' + parent.name, (.35, .24, .15), 0, .43)
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        p = nodes['Principled BSDF']
        coord = nodes.new('ShaderNodeTexCoord'); coord.object = parent
        sep = nodes.new('ShaderNodeSeparateXYZ'); links.new(coord.outputs['Object'], sep.inputs[0])
        combine = nodes.new('ShaderNodeCombineXYZ')
        # Texture grain is horizontal in source. Z -> U rotates it upright.
        # A full-height veneer sheet avoids obvious repeated knots along height.
        for source, dest, scale, offset in [('Z', 'X', 1.25, shift), ('Y', 'Y', 1.25, .07)]:
            node = nodes.new('ShaderNodeMath'); node.operation = 'MULTIPLY_ADD'
            node.inputs[1].default_value = scale; node.inputs[2].default_value = offset
            links.new(sep.outputs[source], node.inputs[0]); links.new(node.outputs[0], combine.inputs[dest])
        textures = {}
        for kind, img in images.items():
            tex = nodes.new('ShaderNodeTexImage'); tex.image = img
            links.new(combine.outputs[0], tex.inputs['Vector']); textures[kind] = tex
        finish = nodes.new('ShaderNodeMixRGB');finish.blend_type='MIX'
        finish.inputs[0].default_value=.30;finish.inputs[2].default_value=(.30,.20,.115,1)
        links.new(textures['Color'].outputs['Color'],finish.inputs[1])
        links.new(finish.outputs[0], p.inputs['Base Color'])
        rough = nodes.new('ShaderNodeMapRange')
        rough.inputs['To Min'].default_value = .34; rough.inputs['To Max'].default_value = .49
        links.new(textures['Roughness'].outputs['Color'], rough.inputs['Value'])
        links.new(rough.outputs[0], p.inputs['Roughness'])
        # Varnished veneer: roughness variation carries the fine surface detail.
        # Omit subpixel bump evaluation from all three online camera renders.
        return mat

    for i, direction in ((1, -1), (2, 1)):
        panel = bpy.data.objects[f'door{i}_panel']; parent = panel.parent
        lo, hi = b.bounds(panel); b.hide(panel)
        mid = (lo[1] + hi[1]) / 2; width = hi[1] - lo[1]
        wood = veneer(parent, (i-1)*.19)
        # Flush commercial leaf: continuous veneer, edge banding, real leaf
        # thickness. Match the original solid, bevel inward only.
        b.box(f'r3 flush door {i}', (0, mid, (lo[2]+hi[2])/2),
              (.04, width, hi[2]-lo[2]), wood, parent, .0015)
        for face in (-1, 1):
            b.box(f'r3 kick plate {i}', (face*.0203, mid, lo[2]+.135),
                  (.0008, width-.035, .24), brushed, parent, .0003)
            for y in (lo[1]+.035, hi[1]-.035):
                for z in (lo[2]+.035, lo[2]+.235):
                    b.rod('r3 flush screw', (face*.0208,y,z), (face*.021,y,z), .0025, steel, parent, 12)
        free = lo[1] if direction < 0 else hi[1]
        b.box('r3 mortise edge plate', (0,free-direction*.0002,1), (.032,.0004,.19), brushed, parent, .0002)
        if i == 1:
            # Concealed rose screws; shallow collar is cosmetic, not a new grip.
            b.rod('r3 lever rose seal',(-.0201,-.91,1),(-.021,-.91,1),.034,seal,parent,48)
            b.rod('r3 lever rose',(-.021,-.91,1),(-.025,-.91,1),.032,steel,parent,48)
            b.rod('r3 spindle collar',(.045,0,0),(.058,0,0),.015,steel,bodies['handle1'],32)
        else:
            for y in (.17,.83):
                b.box('r3 fixed pushbar plinth',(-.022,y,1),(.004,.065,.115),brushed,parent,.005)
            # Existing cylindrical bar and sliding posts remain exactly their
            # original contact shapes. Add only end finish/sleeve articulation.
            for y in (-.33,.33):
                b.rod('r3 guide collar',(.035,y,0),(.049,y,0),.014,steel,bodies['bar2'],32)
        for name in ('handle1_boss','handle1_lever') if i == 1 else ('bar2_rail','bar2_post_l','bar2_post_r'):
            obj = bpy.data.objects.get(name)
            if obj:
                obj.data.materials.clear(); obj.data.materials.append(steel)
        # Folded jamb facing remains outside the exact existing opening.
        for side in ('left','right'):
            obj = bpy.data.objects[f'wall{i}_{side}']; low, high = b.bounds(obj)
            positive = (low[1]+high[1]) > 0; sign = 1 if positive else -1
            inner = low[1] if positive else high[1]
            x = (low[0]+high[0])/2
            for face in (-1,1):
                b.box('r3 folded jamb facing',(x+face*.0505,inner+sign*.04,1.05),(.003,.08,2.1),trim,obj.parent,.001)
                b.box('r3 jamb reveal',(x+face*.052,inner+sign*.008,1.05),(.001,.006,2.1),seal,obj.parent,.0003)
        lintel=bpy.data.objects[f'wall{i}_lintel']; low,high=b.bounds(lintel); x=(low[0]+high[0])/2
        for face in (-1,1):
            b.box('r3 frame head',(x+face*.0505,0,2.14),(.003,1.16,.08),trim,lintel.parent,.001)
        # Concealed closer: service access under the header, no disconnected
        # floating closer box and no fictitious mechanical linkage.
        b.box('r3 recessed closer access',(x,.26,2.1002),(.065,.30,.0004),brushed,lintel.parent,.0002)

    # Architectural base junctions follow existing wall faces, outside walkways.
    for obj in list(scene.objects):
        if obj.type!='MESH' or not obj.name.startswith(('wall','vest_','outer_')):
            continue
        lo,hi=b.bounds(obj)
        if lo[2]>.2:
            continue
        axis=0 if hi[0]-lo[0]<hi[1]-lo[1] else 1
        size=[hi[k]-lo[k] for k in range(3)];size[axis]=.004;size[2]=.10
        for face in (-1,1):
            pos=[(lo[k]+hi[k])/2 for k in range(3)];pos[axis]=(lo[axis] if face<0 else hi[axis])+face*.001;pos[2]=.05
            b.box('r3 skirting',pos,size,skirting,obj.parent,.001)
    floor=b.mat('r3 fine mineral vinyl',(.30,.32,.31),0,.55)
    nodes,links=floor.node_tree.nodes,floor.node_tree.links;p=nodes['Principled BSDF']
    import numpy as np
    rng=np.random.default_rng(853);size=256
    grain=rng.normal(0,.003,(size,size,1))
    pixels=np.ones((size,size,4),dtype=np.float32)
    pixels[:,:,:3]=np.clip(np.array([.305,.32,.31])+grain,0,1)
    img=bpy.data.images.new('r3 original mineral grain 256',width=size,height=size,alpha=False)
    img.colorspace_settings.name='Non-Color';img.pixels.foreach_set(pixels.ravel());img.pack()
    coord=nodes.new('ShaderNodeNewGeometry');tex=nodes.new('ShaderNodeTexImage');tex.image=img
    links.new(coord.outputs['Position'],tex.inputs['Vector']);links.new(tex.outputs['Color'],p.inputs['Base Color'])
    obj=bpy.data.objects['ground'];obj.data.materials.clear();obj.data.materials.append(floor)
    goal=b.mat('r3 goal floor coating',(.065,.25,.28),0,.58)
    obj=bpy.data.objects['goal_mark'];obj.data.materials.clear();obj.data.materials.append(goal)
    # Ceiling is above all task bodies; source cutouts avoid light blockage.
    b.box('r3 suspended ceiling',(.5,0,2.83),(7.5,4.1,.05),ceiling,None,.002)
    light_positions=[(-1.1,-.40,2.77),(.65,.18,2.77),(2.7,-.35,2.77)]
    for i,obj in enumerate(o for o in scene.objects if o.type=='LIGHT'):
        pos=light_positions[i];obj.location=pos
        obj.data.energy=(155,95,150)[i];obj.data.color=(1,.96,.90)
        obj.data.shape='RECTANGLE';obj.data.size=.62;obj.data.size_y=1.15
        obj.rotation_euler=(0,0,0)
        b.box('r3 luminaire rim',(pos[0],pos[1],2.79),(.68,1.21,.035),trim,None,.008)
        diffuser=b.mat('r3 opal diffuser '+str(i),(.82,.83,.80),0,.5)
        bsdf=diffuser.node_tree.nodes['Principled BSDF'];bsdf.inputs['Emission Color'].default_value=(1,.96,.88,1);bsdf.inputs['Emission Strength'].default_value=.7
        b.box('r3 opal ceiling panel',(pos[0],pos[1],2.774),(.61,1.14,.004),diffuser,None,.002)
    bg=scene.world.node_tree.nodes['Background'];bg.inputs['Color'].default_value=(.68,.73,.80,1);bg.inputs['Strength'].default_value=.20
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=.25
    finish_module.finish(bpy,scene,'d85')
    b.finish('d85')
    scene['d8_visual_revision']='architectural-realism-r3'
    scene['d85_r3_audit']=json.dumps(dict(wood_source='ambientCG Wood049 CC0',physics_changes=False,camera_changes=False,raytracing=False))
