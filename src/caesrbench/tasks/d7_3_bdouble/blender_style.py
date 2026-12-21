"""Original procedural truck/yard assets, fixed PBR/soft daylight. Blender 4.5.3.

No physics or task truth is read here. Objects are rigidly bound to physics bodies.
The only external asset is the receipt-bound CC0 industrial_sunset_02 HDRI.
"""
import math
import importlib.util
import os
from pathlib import Path

import bpy
from mathutils import Vector

_layout_spec=importlib.util.spec_from_file_location("d73_yard_layout",Path(__file__).with_name("yard.py"))
_layout=importlib.util.module_from_spec(_layout_spec)
_layout_spec.loader.exec_module(_layout)


def material(name,color,metal=0.,rough=.45,noise=0.,scale=70.):
    m=bpy.data.materials.new(name);m.use_nodes=True
    p=m.node_tree.nodes.get('Principled BSDF')
    p.inputs['Base Color'].default_value=(*color,1)
    p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    if noise:
        n=m.node_tree.nodes.new('ShaderNodeTexNoise');n.inputs['Scale'].default_value=scale
        n.inputs['Detail'].default_value=3
        b=m.node_tree.nodes.new('ShaderNodeBump');b.inputs['Strength'].default_value=.35
        b.inputs['Distance'].default_value=noise
        m.node_tree.links.new(n.outputs['Fac'],b.inputs['Height'])
        m.node_tree.links.new(b.outputs['Normal'],p.inputs['Normal'])
    return m


def attach(obj,name,pos,mat,parent):
    obj.name=name;obj.location=pos
    obj.data.materials.clear();obj.data.materials.append(mat)
    obj.parent=parent
    return obj


def cube(name,pos,size,mat,parent=None,bevel=0.):
    sx,sy,sz=[v/2 for v in size]
    vs=[(-sx,-sy,-sz),(sx,-sy,-sz),(sx,sy,-sz),(-sx,sy,-sz),
        (-sx,-sy,sz),(sx,-sy,sz),(sx,sy,sz),(-sx,sy,sz)]
    fs=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    o=mesh(name,vs,fs,mat,parent);o.location=pos
    if bevel:
        mod=o.modifiers.new('manufactured edges','BEVEL');mod.width=bevel;mod.segments=3
        mod=o.modifiers.new('weighted normals','WEIGHTED_NORMAL')
    return o


def cylinder(name,pos,radius,length,mat,parent=None,axis='Y',vertices=40):
    vs=[(radius*math.cos(i*2*math.pi/vertices),radius*math.sin(i*2*math.pi/vertices),z)
        for z in (-length/2,length/2) for i in range(vertices)]
    fs=[tuple(range(vertices-1,-1,-1)),tuple(range(vertices,2*vertices))]
    fs += [(i,(i+1)%vertices,(i+1)%vertices+vertices,i+vertices) for i in range(vertices)]
    o=mesh(name,vs,fs,mat,parent);o.location=pos
    if axis=='Y':o.rotation_euler[0]=math.pi/2
    elif axis=='X':o.rotation_euler[1]=math.pi/2
    for p in o.data.polygons:p.use_smooth=len(p.vertices)==4
    return o


def mesh(name,verts,faces,mat,parent=None):
    d=bpy.data.meshes.new(name);d.from_pydata(verts,[],faces);d.update()
    o=bpy.data.objects.new(name,d);bpy.context.scene.collection.objects.link(o)
    return attach(o,name,(0,0,0),mat,parent)


def rod(name,a,b,r,mat,parent=None):
    a,b=Vector(a),Vector(b)
    o=cylinder(name,(a+b)/2,r,(b-a).length,mat,parent,axis='Z',vertices=12)
    o.rotation_euler=(b-a).to_track_quat('Z','Y').to_euler()
    return o


def label(name,body,text,pos,size,mat,rotation):
    d=bpy.data.curves.new(name,'FONT');d.body=text;d.size=size;d.align_x='CENTER';d.extrude=.0005
    o=bpy.data.objects.new(name,d);bpy.context.scene.collection.objects.link(o)
    o.parent=body;o.location=pos;o.rotation_euler=rotation;d.materials.append(mat)
    return o


def tire(body,name,mats):
    rubber,metal,dark=mats['rubber'],mats['aluminium'],mats['dark']
    profile=[(.29,-.16),(.40,-.16),(.47,-.145),(.495,-.12),(.5,-.10),
             (.5,.10),(.495,.12),(.47,.145),(.40,.16),(.29,.16)]
    vertices=[];faces=[];n=64
    for r,y in profile:
        vertices.extend([(r*math.cos(a*2*math.pi/n),y,r*math.sin(a*2*math.pi/n)) for a in range(n)])
    for j in range(len(profile)):
        for a in range(n):
            faces.append((j*n+a,j*n+(a+1)%n,((j+1)%len(profile))*n+(a+1)%n,((j+1)%len(profile))*n+a))
    o=mesh(name+'_tire',vertices,faces,rubber,body)
    for f in o.data.polygons:f.use_smooth=True
    # Grooves are physically small geometry, not a roughness-only cylinder.
    for y in (-.07,0,.07):
        bpy.ops.mesh.primitive_torus_add(major_radius=.499,minor_radius=.0025,major_segments=64,minor_segments=8)
        o=attach(bpy.context.object,name+'_groove',(0,y,0),dark,body);o.rotation_euler[0]=math.pi/2
    side=1 if '_l_' in name else -1
    cylinder(name+'_rim',(0,0,0),.29,.30,metal,body)
    cylinder(name+'_rim_dish',(0,side*.16,0),.245,.02,dark,body)
    cylinder(name+'_hub',(0,side*.19,0),.12,.09,metal,body)
    for i in range(10):
        a=i*2*math.pi/10
        cylinder(name+'_bolt',(math.cos(a)*.16,side*.185,math.sin(a)*.16),.018,.025,metal,body,vertices=6)
    for i in range(8):
        a=(i+.5)*2*math.pi/8
        cylinder(name+'_vent',(math.cos(a)*.21,side*.173,math.sin(a)*.21),.035,.007,rubber,body,vertices=12)


def fifth_wheel(body,x,z,m):
    cube('fifth_mount',(x,0,z-.12),(.85,.85,.20),m['dark'],body,.035)
    cylinder('fifth_plate',(x,0,z),.48,.07,m['steel'],body,axis='Z')
    cube('fifth_throat',(x+.25,0,z+.04),(.55,.12,.015),m['rubber'],body)
    rod('release_handle',(x,.3,z-.08),(x,.9,z-.08),.018,m['aluminium'],body)


def wheel_arch(body,x,side,m):
    """Rolled front fender around the actual steering tire, within cab width."""
    verts=[]
    for y in (side*.82,side*1.245):
        for radius in (.55,.61):
            verts.extend((x+radius*math.cos(a),y,radius*math.sin(a))
                         for a in [i*math.pi/24 for i in range(25)])
    faces=[]
    for start,end in ((0,25),(25,75),(75,50),(50,0)):
        faces.extend((start+i,start+i+1,end+i+1,end+i) for i in range(24))
    o=mesh('formed_front_fender',verts,faces,m['dark'],body)
    for f in o.data.polygons:f.use_smooth=True
    cube('front_wheel_spray_flap',(x-.59,side*1.05,-.10),(.035,.38,.38),m['rubber'],body)


def cab(body,m):
    # Shaped cab-over shell with sloped windshield and clipped roof corners.
    section=[(1.95,.58),(4.25,.58),(4.25,1.88),(4.06,2.93),(3.88,3.08),(2.02,3.08),(1.95,2.90)]
    verts=[(x,y,z) for y in (-1.23,1.23) for x,z in section];n=len(section)
    faces=[tuple(range(n-1,-1,-1)),tuple(range(n,2*n))]
    faces += [(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
    o=mesh('formed_cab_shell',verts,faces,m['paint'],body)
    mod=o.modifiers.new('cab soft edges','BEVEL');mod.width=.055;mod.segments=3
    o.modifiers.new('cab normals','WEIGHTED_NORMAL')
    # Windshield follows the sloped nose; black seals frame dark coated glass.
    for side in (-1,1):
        y0,y1=(-1.10,-.045) if side<0 else (.045,1.10)
        vs=[(4.224,y0,2.01),(4.224,y1,2.01),(4.073,y1,2.84),(4.073,y0,2.84)]
        mesh('front_windshield',vs,[(0,1,2,3)],m['glass'],body)
        for j in range(4):rod('windshield_seal',vs[j],vs[(j+1)%4],.022,m['rubber'],body)
        rod('wiper',(4.231,side*.15,2.02),(4.14,side*.78,2.45),.014,m['dark'],body)
        # Side door/window, grab handle and entry steps.
        vs=[(2.18,side*1.239,1.99),(3.96,side*1.239,1.99),(3.81,side*1.239,2.81),(2.18,side*1.239,2.81)]
        mesh('side_glass',vs,[(0,1,2,3)],m['glass'],body)
        for j in range(4):rod('side_window_seal',vs[j],vs[(j+1)%4],.018,m['rubber'],body)
        for a,b in [((2.08,side*1.24,.72),(2.08,side*1.24,2.86)),((2.08,side*1.24,.72),(3.34,side*1.24,.72))]:
            rod('door_seam',a,b,.008,m['dark'],body)
        cube('door_handle',(2.30,side*1.255,1.8),(.25,.035,.06),m['dark'],body,.012)
        rod('quarter_window_divider',(3.50,side*1.255,2.0),(3.50,side*1.255,2.81),.018,m['rubber'],body)
        wheel_arch(body,3.7,side,m)
        cube('lower_cab_trim',(2.65,side*1.245,.75),(1.05,.025,.08),m['dark'],body,.01)
        cube('cab_side_indicator',(3.95,side*1.248,1.35),(.13,.02,.05),m['amber'],body,.01)
        rod('entry_grab_rail',(2.04,side*1.25,1.05),(2.04,side*1.25,1.65),.022,m['aluminium'],body)
        for x,z in ((2.32,.23),(2.32,.43)):
            cube('entry_step',(x,side*1.1,z),(.75,.32,.075),m['aluminium'],body,.015)
            for d in range(8):cube('step_grip',(x-.28+d*.08,side*1.1,z+.042),(.018,.29,.01),m['dark'],body)
        rod('mirror_upper_arm',(3.7,side*1.24,2.7),(4.,side*1.65,2.6),.025,m['dark'],body)
        rod('mirror_lower_arm',(3.7,side*1.24,1.9),(4.,side*1.65,1.9),.025,m['dark'],body)
        # Camera sits just behind this housing looking aft; neither face blocks it.
        cube('mirror_housing',(4.07,side*1.65,2.25),(.11,.20,.64),m['dark'],body,.045)
        cube('mirror_face',(4.008,side*1.65,2.25),(.005,.16,.55),m['mirror'],body,.012)
        cube('headlamp',(4.273,side*.86,1.02),(.035,.44,.22),m['lens'],body,.035)
        cube('indicator',(4.282,side*1.05,1.03),(.04,.08,.17),m['amber'],body,.02)
    cube('front_grille_recess',(4.265,0,1.5),(.035,1.6,.63),m['rubber'],body,.035)
    for z in (1.25,1.36,1.47,1.58,1.69,1.80):
        cube('grille_slat',(4.29,0,z),(.025,1.55,.035),m['steel'],body,.008)
    cube('front_bumper',(4.25,0,.72),(.18,2.42,.22),m['dark'],body,.045)
    cube('number_plate',(4.35,0,.76),(.01,.44,.12),m['white'],body,.01)
    label('plate_text',body,'WB 073',(4.36,0,.72),.07,m['dark'],(math.pi/2,0,math.pi/2))
    # Shallow aerodynamic fairing, separate manufactured shell with fixing feet.
    v=[(2.00,-1.08,3.10),(3.85,-1.08,3.10),(2.00,-1.08,3.35),
       (2.00,1.08,3.10),(3.85,1.08,3.10),(2.00,1.08,3.35)]
    mesh('roof_air_deflector',v,[(0,2,1),(3,4,5),(0,1,4,3),(1,2,5,4),(2,0,3,5)],m['paint'],body)
    for y in (-.75,0,.75):cube('cab_clearance_lamp',(4.04,y,2.98),(.055,.10,.045),m['amber'],body,.012)


def trailer(body,name,lo,hi,axles,m):
    mid=(lo+hi)/2;length=hi-lo
    cube(name+'_cargo',(mid,0,1.5),(length,2.47,2.5),m['white'],body,.025)
    for y in (-1.247,1.247):
        for i in range(int(length/.35)):
            cube('pressed_panel_rib',(lo+.18+i*.35,y,1.5),(.025,.006,2.40),m['white'],body)
        cube('side_lower_rail',(mid,y,.26),(length,.035,.085),m['aluminium'],body,.008)
        cube('side_upper_rail',(mid,y,2.74),(length,.035,.04),m['aluminium'],body,.008)
        for i in range(int(length/.5)):
            cube('reflective_tape',(lo+.25+i*.5,y*1.004,.35),(.30,.008,.045),m['red'] if i%2 else m['white'],body)
    # Doors, seals, hinges and locking bars at the rear of each cargo box.
    for y in (-.62,.62):
        cube('rear_door',(lo-.008,y,1.5),(.025,1.21,2.42),m['door'],body,.015)
        rod('locking_bar',(lo-.06,y,.4),(lo-.06,y,2.60),.022,m['steel'],body)
        rod('locking_handle',(lo-.10,y,1.05),(lo-.10,y+.25,1.05),.025,m['steel'],body)
        for z in (.5,1.15,1.85,2.5):cube('door_hinge',(lo-.055,math.copysign(1.15,y),z),(.055,.14,.055),m['steel'],body,.008)
    rod('door_center_seal',(lo-.04,0,.28),(lo-.04,0,2.72),.012,m['rubber'],body)
    label(name+'_rear_id',body,('LEAD 01' if name=='lead' else 'REAR 02'),(lo-.045,0,2.25),.14,m['dark'],(math.pi/2,0,-math.pi/2))
    for side in (-1,1):
        label(name+'_side_logo',body,('WB / LEAD 01' if name=='lead' else 'WB / REAR 02'),(mid,side*1.255,1.90),.25,m['logo'],
              (math.pi/2,0,0 if side<0 else math.pi))
    end=-8.8 if name=='lead' else -11.2
    if name=='lead':
        cube('flatbed_deck',(-2.75,0,.05),(7.5,2.5,.24),m['steel'],body,.015)
        cube('dropped_coupling_platform',(-7.65,0,-.20),(2.3,1.5,.24),m['steel'],body,.015)
    else:
        cube('flatbed_deck',((end+1)/2,0,.05),(1-end,2.5,.24),m['steel'],body,.015)
    for y in (-.43,.43):
        if name=='lead':
            cube('chassis_rail',(-2.75,y,-.14),(7.5,.13,.26),m['dark'],body)
            cube('dropped_chassis_rail',(-7.65,y,-.39),(2.3,.13,.26),m['dark'],body)
        else:cube('chassis_rail',((end+1)/2,y,-.14),(1-end,.13,.26),m['dark'],body)
    for axle in axles:
        cylinder('axle_beam',(axle,0,-.78),.10,2.0,m['dark'],body)
        for side in (-1,1):
            cube('suspension_leaf',(axle,side*.65,-.5),(1.2,.10,.06),m['steel'],body,.01)
            cube('wheel_mudguard',(axle,side*1.02,-.20),(1.08,.42,.05),m['dark'],body,.035)
    for side in (-1,1):
        for z in (-.42,-.62):cube('side_guard',(-3.0,side*1.18,z),(3.4,.06,.06),m['aluminium'],body,.015)
        cube('rear_mudflap',(min(axles)-.57,side*1.04,-.87),(.035,.40,.61),m['rubber'],body)
        cube('rear_tail_light',(end-.035,side*.95,-.08),(.06,.30,.12),m['red'],body,.025)
    if name=='lead':fifth_wheel(body,-8.8,-.105,m)


def style(bpy,scene,bodies,cams):
    for o in list(bpy.data.objects):
        if o.type in ('MESH','LIGHT'):bpy.data.objects.remove(o,do_unlink=True)
    m={
      'paint':material('Deep teal fleet paint',(.035,.17,.20),.65,.26),
      'white':material('Coated off-white aluminium',(.70,.72,.69),.42,.38),
      'door':material('Door enamel',(.62,.65,.63),.35,.44),
      'logo':material('Slate fleet lettering',(.07,.13,.15),.1,.55),
      'rubber':material('Tire rubber',(.022,.025,.028),0,.77,.001),
      'dark':material('Black powdercoat',(.035,.043,.05),.3,.48),
      'aluminium':material('Brushed aluminium',(.46,.49,.51),.85,.28),
      'steel':material('Galvanized steel',(.23,.27,.29),.8,.42,.0003),
      'glass':material('Dark coated glass',(.025,.065,.09),.55,.13),
      'mirror':material('Mirror silver',(.5,.53,.56),1,.10),
      'lens':material('Headlight lens',(.78,.83,.80),.4,.15),
      'amber':material('Amber marker lens',(.9,.27,.025),.15,.23),
      'red':material('Red reflective lens',(.5,.022,.018),.15,.26),
      'concrete':material('Concrete aggregate',(.18,.19,.18),0,.9,.0015,180),
      'wall':material('Warehouse cladding',(.57,.60,.58),.35,.56),
      'yellow':material('Safety yellow paint',(.76,.48,.055),0,.67),
    }
    # World-space mineral variation, fixed across all observations.
    tree=m['concrete'].node_tree
    coord=tree.nodes.new('ShaderNodeNewGeometry');n=tree.nodes.new('ShaderNodeTexNoise')
    n.inputs['Scale'].default_value=.7;n.inputs['Detail'].default_value=4
    ramp=tree.nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.elements[0].color=(.10,.115,.11,1)
    ramp.color_ramp.elements[1].color=(.25,.26,.24,1)
    for texture in tree.nodes:
        if texture.type=='TEX_NOISE':tree.links.new(coord.outputs['Position'],texture.inputs['Vector'])
    tree.links.new(n.outputs['Fac'],ramp.inputs['Fac'])
    tree.links.new(ramp.outputs['Color'],tree.nodes.get('Principled BSDF').inputs['Base Color'])
    t=bodies['tractor'];cab(t,m)
    for y in (-.36,.36):cube('tractor_frame_rail',(1.2,y,.43),(5.6,.15,.3),m['dark'],t)
    for x in (-1.1,0,1.0,1.7):cube('frame_crossmember',(x,0,.43),(.10,.86,.17),m['dark'],t)
    for x in (-.65,.65,3.7):cylinder('tractor_axle',(x,0,0),.11,2.0,m['dark'],t)
    for x in (-.65,.65):
        cylinder('differential_housing',(x,0,0),.21,.35,m['dark'],t)
        for side in (-1,1):
            cylinder('air_spring',(x,side*.52,.24),.12,.28,m['rubber'],t,axis='Z')
            rod('damper',(x-.25,side*.65,.05),(x+.12,side*.65,.48),.035,m['steel'],t)
    rod('propeller_shaft',(-.65,0,.10),(1.8,0,.32),.065,m['steel'],t)
    for side in (-1,1):
        cylinder('fuel_tank',(1.2,side*.78,.26),.29,1.1,m['aluminium'],t,axis='X')
        for x in (.78,1.55):cube('tank_strap',(x,side*.78,.27),(.04,.61,.61),m['dark'],t,.035)
        for x in (-.65,.65):cube('drive_fender',(x,side*1.04,.56),(1.1,.42,.07),m['dark'],t,.035)
    fifth_wheel(t,.3,.76,m)
    for name,b in bodies.items():
        if name.endswith('_wheel'):tire(b,name,m)
    trailer(bodies['lead'],'lead',-6.5,1.,(-6.6,-7.8),m)
    trailer(bodies['rear'],'rear',-11.2,1.,(-8.5,-9.7,-10.9),m)
    # Open apron: paint is shared with public geometry; only dock wall/columns collide.
    # A camera-centred large ground patch covers the visible horizon. Its material
    # reads world Position, so moving the patch cannot move texture features.
    cube('yard_ground',(21,0,-.08),(20000,20000,.16),m['concrete'])
    cube('dock_facade',(-2,0,2.5),(.5,32,5),m['wall'],bevel=.015)
    for y in range(-15,16):cube('warehouse_rib',(-1.745,y,2.5),(.015,.025,5),m['steel'])
    cube('loading_door',(-1.73,0,2.5),(.035,4.5,4.8),m['dark'])
    for z in range(1,20):cube('door_shutter_slat',(-1.70,0,z*.24),(.025,4.45,.025),m['steel'])
    for side in (-1,1):
        cube('dock_bumper',(-1.66,side*1.8,.9),(.15,.25,.9),m['rubber'],bevel=.035)
        cube('dock_column',(10.5,side*2.8,2.2),(.7,.7,4.4),m['concrete'],bevel=.018)
        for z in (.25,.65,1.05):cube('column_safety_band',(10.5,side*2.8,z),(.706,.706,.18),m['yellow'])
        x0,x1,y0,y1=_layout.LANE_BOUNDS
        cube('lane_mark',((x0+x1)/2,y0 if side<0 else y1,.005),(x1-x0,.08,.008),m['yellow'])
    for name,(x,y),(sx,sy) in _layout.PAINT:
        cube(name,(x,y,.005),(sx,sy,.008),m['yellow'] if name.startswith(('boundary','parking')) else m['white'])
    for mark in _layout.LANDMARKS:
        x,y=mark['label_center_xy_m']
        label('yard_id_'+mark['id'],None,mark['id'],(x,y,.012),mark['label_size_m'],m['white'],(0,0,0))
    for x in range(0,44,6):cube('slab_joint',(x,0,.001),(.008,31,.002),m['dark'])
    for y in range(-15,16,5):cube('slab_joint',(21,y,.001),(45,.008,.002),m['dark'])
    for side in (-1,1):
        cube('drainage_channel',(20,side*14,.003),(38,.23,.006),m['dark'])
        for x in range(2,40):cube('drain_grate',(x,side*14,.008),(.045,.25,.01),m['steel'])
    root=Path(__file__).resolve().parent
    asset_root=Path(os.environ.get('D73_ASSET_ROOT',root/'assets'))
    if not asset_root.is_dir():asset_root=root.parents[3]/'data/c3/assets/bdouble'
    hdri=asset_root/'industrial_sunset_02_2k.hdr'
    if not hdri.is_file():raise FileNotFoundError('D7.3 receipt-bound HDRI missing: '+str(hdri))
    tree=scene.world.node_tree;tree.nodes.clear()
    env=tree.nodes.new('ShaderNodeTexEnvironment');env.image=bpy.data.images.load(str(hdri),check_existing=True)
    bg=tree.nodes.new('ShaderNodeBackground');bg.inputs['Strength'].default_value=.65
    end=tree.nodes.new('ShaderNodeOutputWorld');tree.links.new(env.outputs['Color'],bg.inputs['Color']);tree.links.new(bg.outputs[0],end.inputs[0])
    light=bpy.data.lights.new('Large soft daylight','AREA');light.energy=18000;light.shape='DISK';light.size=18
    o=bpy.data.objects.new('Large soft daylight',light);scene.collection.objects.link(o);o.location=(25,-10,22)
    o.rotation_euler=(Vector((20,0,0))-o.location).to_track_quat('-Z','Y').to_euler()
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=.4
    scene.render.film_transparent=False
    # Use the same sample count for actual observations and review images.
    # Thread count comes from the renderer's total CPU budget.
    scene.eevee.taa_render_samples=8
    scene.eevee.shadow_ray_count=1
    scene.eevee.use_raytracing=False


def update(bpy,scene,bodies,visual_state):
    ground=bpy.data.objects.get('yard_ground')
    if ground is not None:
        ground.location.x=bodies['tractor'].location.x
        ground.location.y=bodies['tractor'].location.y
