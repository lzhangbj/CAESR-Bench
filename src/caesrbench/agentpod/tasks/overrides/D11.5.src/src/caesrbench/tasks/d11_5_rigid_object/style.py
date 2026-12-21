"""Manufactured lab appearance; poses are owned exclusively by MuJoCo."""
import json
import math
import os

def style(bpy,scene,bodies,cams):
    from mathutils import Vector
    if bpy.app.version!=(4,5,3):raise RuntimeError('Blender 4.5.3 required')
    prefs=bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type='CUDA';prefs.get_devices()
    devices=[d for d in prefs.devices if d.type=='CUDA']
    if len(devices)!=1 or not os.environ.get('CUDA_VISIBLE_DEVICES'):raise RuntimeError('One explicitly leased CUDA GPU required')
    for d in prefs.devices:d.use=d.type=='CUDA'
    scene.render.engine='CYCLES';scene.cycles.device='GPU';scene.cycles.samples=8
    scene.cycles.use_adaptive_sampling=False;scene.cycles.use_denoising=True
    scene.cycles.denoiser='OPENIMAGEDENOISE';scene.cycles.denoising_use_gpu=True
    scene.cycles.max_bounces=3;scene.cycles.diffuse_bounces=2;scene.cycles.glossy_bounces=2
    scene.cycles.transmission_bounces=0;scene.cycles.transparent_max_bounces=0
    scene.cycles.caustics_reflective=False;scene.cycles.caustics_refractive=False
    scene.cycles.seed=115;scene.cycles.use_animated_seed=False
    scene.render.use_persistent_data=True;scene.render.film_transparent=False
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast'
    scene.view_settings.exposure=-1.7
    bg=scene.world.node_tree.nodes['Background'];bg.inputs['Color'].default_value=(0.6,0.69,0.8,1);bg.inputs['Strength'].default_value=0.25
    for o in list(bpy.data.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
    for name,pos,power,size,color in [('ceiling',(0.4,-0.1,2.7),180,1.8,(1,0.96,0.9)),('window',(-0.2,-1.3,1.8),95,1.5,(0.82,0.91,1)),('rim',(0.5,0.9,2),90,1.2,(1,0.96,0.91))]:
        d=bpy.data.lights.new(name,'AREA');d.energy=power;d.size=size;d.color=color
        o=bpy.data.objects.new(name,d);scene.collection.objects.link(o);o.location=pos
        o.rotation_euler=(Vector((0.4,0,0.75))-o.location).to_track_quat('-Z','Y').to_euler()
    def mat(name,color,metal=0,rough=0.4,noise=False):
        m=bpy.data.materials.new(name);m.use_nodes=True;n=m.node_tree.nodes;b=n.get('Principled BSDF')
        b.inputs['Base Color'].default_value=(*color,1);b.inputs['Metallic'].default_value=metal;b.inputs['Roughness'].default_value=rough
        if noise:
            t=n.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=650;t.inputs['Detail'].default_value=2
            bump=n.new('ShaderNodeBump');bump.inputs['Strength'].default_value=0.12;bump.inputs['Distance'].default_value=5e-05
            m.node_tree.links.new(t.outputs['Fac'],bump.inputs['Height']);m.node_tree.links.new(bump.outputs['Normal'],b.inputs['Normal'])
        return m
    aluminum=mat('satin anodized aluminium',(0.47,0.51,0.54),0.75,0.32)
    dark=mat('black polymer',(0.025,0.035,0.04),0,0.55)
    screw=mat('stainless fasteners',(0.36,0.4,0.42),0.8,0.25)
    blue=mat('blue grey powder coat',(0.06,0.19,0.25),0.22,0.42,True)
    panel=mat('uniform ABS work surface',(0.27,0.32,0.33),0,0.65,True)
    ink=mat('off white printed label',(0.78,0.8,0.73),0,0.65)
    orange=mat('emergency stop collar',(0.93,0.61,0.04),0,0.45)
    red=mat('emergency stop button',(0.65,0.025,0.015),0,0.35)
    def bevel(o,r=0.001,segments=2):
        if o.type!='MESH':return
        for v in o.data.vertices:
            v.co.x*=o.scale.x;v.co.y*=o.scale.y;v.co.z*=o.scale.z
        o.scale=(1,1,1)
        b=o.modifiers.new('manufactured edge radius','BEVEL');b.width=r;b.segments=segments
        o.modifiers.new('weighted normals','WEIGHTED_NORMAL')
    def assign(o,m):o.data.materials.clear();o.data.materials.append(m)
    for o in list(bpy.data.objects):
        if o.type!='MESH':continue
        name=o.name
        if o.data.materials:
            m=o.data.materials[0];p=m.node_tree.nodes.get('Principled BSDF')
            if p:p.inputs['Roughness'].default_value=0.35
        if name.startswith(('leg_','beam_','specimen_base')):assign(o,aluminum);bevel(o,0.0006)
        elif name=='work_surface':assign(o,panel)
        elif name.startswith('specimen_screw'):assign(o,screw)
        elif name.startswith('specimen_'):assign(o,blue);bevel(o,0.0005)
        elif name in ('robot_mount','control_cabinet','table_top'):bevel(o,0.002)
    def box(name,pos,size,m,parent=None,r=0.001):
        bpy.ops.mesh.primitive_cube_add(size=1);o=bpy.context.object;o.name=name;o.location=pos;o.scale=size
        assign(o,m)
        if parent:o.parent=parent
        if r:bevel(o,r)
        return o
    def cylinder(name,pos,radius,depth,m,parent=None):
        bpy.ops.mesh.primitive_cylinder_add(vertices=20,radius=radius,depth=depth)
        o=bpy.context.object;o.name=name;o.location=pos;assign(o,m)
        if parent:o.parent=parent
        return o
    def text(name,content,pos,size,m,parent=None,rotation=(0,0,0)):
        d=bpy.data.curves.new(name,'FONT');d.body=content;d.size=size;d.extrude=0;d.align_x='LEFT'
        o=bpy.data.objects.new(name,d);scene.collection.objects.link(o);o.location=pos;o.rotation_euler=rotation
        if parent:o.parent=parent
        d.materials.append(m);return o
    def cable(name,points,radius=0.004):
        c=bpy.data.curves.new(name,'CURVE');c.dimensions='3D';c.bevel_depth=radius;c.bevel_resolution=2
        p=c.splines.new('BEZIER');p.bezier_points.add(len(points)-1)
        for b,v in zip(p.bezier_points,points):b.co=v;b.handle_left_type='AUTO';b.handle_right_type='AUTO'
        o=bpy.data.objects.new(name,c);scene.collection.objects.link(o);c.materials.append(dark)
    # Extrusion channels, end caps, corner brackets, real mounting fasteners.
    for k,(x,y) in enumerate([(-0.2,-0.35),(-0.2,0.35),(0.9,-0.35),(0.9,0.35)]):
        for off in (-0.012,0.012):
            box(f'leg slot x {k} {off}',(x+off,y-0.0253,0.36),(0.004,0.0007,0.65),dark,r=0)
            box(f'leg slot y {k} {off}',(x+0.0253,y+off,0.36),(0.0007,0.004,0.65),dark,r=0)
        box(f'leg cap {k}',(x,y,0.703),(0.052,0.052,0.006),dark)
        box(f'corner bracket {k}',(x+0.028,y,0.64),(0.006,0.045,0.07),aluminum)
    for x in (-0.195,-0.045):
        for y in (0.105,0.255):cylinder('base bolt',(x,y,0.787),0.005,0.004,screw)
    for x in (0.115,0.785):
        for y in (-0.265,0.205):
            cylinder('panel flush screw',(x,y,0.7505),0.0025,0.0005,screw)
            box('screw slot',(x,y,0.75082),(0.003,0.00045,0.0001),dark,r=0)
    for y in (-0.378,0.378):box('apron groove',(0.35,y,0.674),(1.08,0.001,0.004),dark,r=0)
    # Cabinet door, hinges, recessed handle and ventilation slots.
    box('cabinet door',(-0.02,-0.062,0.27),(0.282,0.006,0.412),aluminum)
    box('cabinet handle',(0.07,-0.07,0.3),(0.008,0.015,0.075),dark)
    for z in (0.1,0.44):box('cabinet hinge',(-0.16,-0.065,z),(0.012,0.015,0.04),screw)
    for z in [ 0.13+i*0.012 for i in range(8) ]:box('vent slot',(-0.055,-0.066,z),(0.13,0.001,0.003),dark,r=0)
    # E-stop clear of reachable working rectangle.
    box('estop mount',(-0.1,-0.29,0.764),(0.07,0.07,0.028),dark)
    cylinder('estop yellow collar',(-0.1,-0.29,0.783),0.026,0.01,orange)
    cylinder('estop red cap',(-0.1,-0.29,0.797),0.019,0.021,red)
    cable('robot power cable',[(-0.18,0.23,0.79),(-0.25,0.28,0.74),(-0.28,0.3,0.51),(-0.13,0.3,0.29)])
    cable('estop cable',[(-0.1,-0.26,0.76),(-0.16,-0.24,0.74),(-0.23,-0.22,0.62),(-0.12,-0.05,0.47)],0.003)
    box('rear cable tray',(0.34,0.37,0.59),(0.95,0.07,0.045),dark)
    # Camera stands are physical set dressing outside the work area.
    for x,y,height in [(0.84,0.3,1.84),(0.84,-0.35,1.28)]:
        box('camera stand foot',(x,y,0.762),(0.075,0.065,0.024),dark)
        cylinder('camera stand post',(x,y,(height+0.75)/2),0.009,height-0.75,aluminum)
    box('overhead camera rail',(0.64,0.3,1.84),(0.43,0.018,0.018),aluminum)
    box('camera extension',(0.45,0.14,1.84),(0.018,0.32,0.018),aluminum)
    box('top camera bracket',(0.45,-0.03,1.821),(0.022,0.018,0.035),aluminum)
    box('overhead camera housing',(0.45,-0.03,1.797),(0.055,0.04,0.04),dark)
    cylinder('overhead lens',(0.45,-0.03,1.77),0.012,0.018,dark)
    camera_pos=Vector((0.98,-0.91,1.28));back=(camera_pos-Vector((0.42,-0.03,0.78))).normalized()
    a=Vector((0.84,-0.35,1.28));b=camera_pos+back*0.075
    arm=box('oblique camera boom',(a+b)/2,(0.018,0.018,(b-a).length),aluminum)
    arm.rotation_euler=(b-a).to_track_quat('Z','Y').to_euler()
    camera=box('oblique camera housing',camera_pos+back*0.05,(0.055,0.04,0.04),dark)
    camera.rotation_euler=(-back).to_track_quat('-Z','Y').to_euler()
    lens=cylinder('oblique lens',camera_pos+back*0.018,0.011,0.02,dark)
    lens.rotation_euler=back.to_track_quat('Z','Y').to_euler()
    # Specimen details stay rigidly attached to its actual simulated body.
    parent=bodies['specimen']
    for sign in (-1,1):
        cylinder('internal_part_'+str(sign),(sign*0.035,0,0),round(math.sqrt(0.24/(7850*math.pi*0.027)),11),0.027,screw,parent)
    for i,(x,y) in enumerate([(-0.05,-0.021),(-0.05,0.021),(0.05,-0.021),(0.05,0.021)]):
        box('lid screw drive',(x,y,0.01855),(0.0027,0.0005,0.0001),dark,parent,r=0)
    # Fixed subtle wear features.
    for i in range(7):
        box('fixed machining mark',(0.033+i*0.0018,0.01-i*0.0007,0.01796),(0.007,0.00015,3e-05),aluminum,parent,r=0)
    text('bench front label','D11.5   /   RIGID BODY LAB',(0.0,-0.401,0.711),0.015,ink,rotation=(math.pi/2,0,0))
    # Quiet architectural context, no extra interactable apparatus.
    box('wall skirting',(0.25,1.46,0.06),(3.1,0.025,0.12),aluminum)
    box('wall cable conduit',(-1.35,0.38,0.55),(0.025,0.05,1.1),ink)
    print('D115_RENDER_CONFIG '+json.dumps(dict(blender=bpy.app.version_string,engine='CYCLES',samples=8,
        gpu=devices[0].name,gpu_oidn=scene.cycles.denoising_use_gpu,persistent=True,
        cameras={k:[v[1],v[2]] for k,v in cams.items()})),flush=True)
