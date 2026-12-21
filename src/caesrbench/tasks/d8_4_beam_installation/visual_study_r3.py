"""D8.4 independent visual study; opt-in, no simulator/default-profile changes.

Geometry follows the existing functional surfaces. Additional fabrication,
services and distant scenery are visual-only, not newly interactive equipment.
Original procedural artwork inspired by pedestal cranes and forged lifting gear.
"""
import importlib.util
import math
from pathlib import Path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def style(bpy, scene, bodies, cams, stage='full'):
    from mathutils import Vector
    assert bpy.app.version[:3] == (4, 5, 3)
    here = Path(__file__).parent
    load('d84_r3_base', here/'blender_style_v4.py').style(bpy, scene, bodies, cams)
    load('d84_r3_finish',here.parent/'c3_common/d8_manufactured_finish.py').crane(bpy,scene,bodies)
    Builder = load('d84_r3_builder', here.parent/'c3_common/d8_structural_art.py').Builder
    b = Builder(bpy, scene, bodies)
    # Baseline finish for geometry-only comparison, identical old illumination.
    old = bpy.data.materials
    if stage in ('geometry', 'clay'):
        yellow=old['Enamel / ochre crane']; red=old['Forged hook / vermilion enamel']
        blue=old['Beam / marine blue enamel']; steel=old['Machined dark steel']
        zinc=old['Brushed pin steel']; dark=old['Charcoal equipment coating']
        rubber=old['Rubber and hose']; concrete=old['Concrete yard']; wall=old['Cast concrete']
        white=old['Warm safety white']
    else:
        yellow=b.mat('ochre two-part industrial enamel',(.62,.32,.055),0,.37)
        red=b.mat('red oxide hook enamel',(.44,.034,.018),0,.34)
        blue=b.mat('blue grey beam primer',(.055,.13,.16),0,.49)
        steel=b.mat('oiled blackened steel',(.075,.092,.10),.9,.37)
        zinc=b.mat('turned zinc steel',(.46,.50,.52),1,.29)
        dark=b.mat('graphite powder coating',(.035,.043,.046),0,.48)
        rubber=b.mat('moulded elastomer',(.016,.020,.022),0,.68)
        concrete=b.mat('weathered concrete apron',(.24,.26,.25),0,.86)
        wall=b.mat('precast barrier concrete',(.38,.39,.35),0,.81)
        white=b.mat('warm grey sheet metal',(.52,.55,.53),0,.48)
        # Object coordinates use real metres on these scale-applied mesh assets.
        def variation(mat, scale, lo, hi, color=False):
            n=mat.node_tree.nodes; links=mat.node_tree.links; p=n.get('Principled BSDF')
            coord=n.new('ShaderNodeTexCoord'); noise=n.new('ShaderNodeTexNoise')
            noise.inputs['Scale'].default_value=scale; noise.inputs['Detail'].default_value=2
            links.new(coord.outputs['Object'],noise.inputs['Vector'])
            ramp=n.new('ShaderNodeValToRGB')
            if color:
                base=p.inputs['Base Color'].default_value[:3]
                ramp.color_ramp.elements[0].color=(*(x*lo for x in base),1)
                ramp.color_ramp.elements[1].color=(*(x*hi for x in base),1)
            else:
                ramp.color_ramp.elements[0].color=(lo,lo,lo,1)
                ramp.color_ramp.elements[1].color=(hi,hi,hi,1)
            links.new(noise.outputs['Fac'],ramp.inputs[0])
            links.new(ramp.outputs['Color'],p.inputs['Base Color' if color else 'Roughness'])
        variation(concrete,.7,.73,1.2,True)
        variation(wall,1.9,.86,1.1,True)
        variation(blue,9,.40,.55)
        variation(red,18,.29,.41)
        mapping={'Enamel / ochre crane':yellow,'Forged hook / vermilion enamel':red,
                 'Beam / marine blue enamel':blue,'Machined dark steel':steel,
                 'Brushed pin steel':zinc,'Charcoal equipment coating':dark,
                 'Concrete yard':concrete,'Cast concrete':wall,'Rubber and hose':rubber}
        for obj in list(scene.objects):
            if obj.type in ('MESH','CURVE','FONT'):
                for slot in obj.material_slots:
                    if slot.material and slot.material.name in mapping:slot.material=mapping[slot.material.name]

    def hide(prefixes):
        for obj in list(scene.objects):
            if any(obj.name.startswith(p) for p in prefixes):obj.hide_render=True
    def box(name,pos,size,mat,parent=None,r=.002):
        return b.box(name,pos,size,mat,bodies.get(parent) if isinstance(parent,str) else parent,r)
    def rod(name,a,c,r,mat,parent=None,sides=24):
        return b.rod(name,a,c,r,mat,bodies.get(parent) if isinstance(parent,str) else parent,sides)
    def plate(name,points,thickness,mat,parent=None):
        # Extruded XZ plate, points (x,z); thickness (y_min,y_max).
        vertices=[(x,y,z) for y in thickness for x,z in points];n=len(points)
        faces=[tuple(reversed(range(n))),tuple(range(n,2*n))]
        faces += [(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
        return b.mesh(name,vertices,faces,mat,bodies.get(parent) if isinstance(parent,str) else parent,.002)
    def label(name,text,pos,size,mat,parent=None,rot=(math.pi/2,0,0)):
        c=bpy.data.curves.new(name,'FONT');c.body=text;c.size=size;c.align_x='CENTER'
        o=bpy.data.objects.new('r3 '+name,c);scene.collection.objects.link(o)
        o.location=pos;o.rotation_euler=rot;o.parent=bodies.get(parent) if isinstance(parent,str) else parent
        c.materials.append(mat)
        return o
    def bolt(name,point,axis,rad,mat=zinc,parent=None):
        p=Vector(point);v=Vector(axis)
        rod(name+' washer',p,p+v*.003,rad*1.45,steel,parent,24)
        rod(name+' hex',p+v*.003,p+v*.013,rad,mat,parent,6)
    def ring(name,z,outer,inner,height,mat,parent):
        n=48;v=[]
        for zz,rr in [(z-height/2,outer),(z+height/2,outer),(z+height/2,inner),(z-height/2,inner)]:
            v += [(rr*math.cos(i*math.tau/n),rr*math.sin(i*math.tau/n),zz) for i in range(n)]
        f=[(j*n+i,j*n+(i+1)%n,((j+1)%4)*n+(i+1)%n,((j+1)%4)*n+i) for j in range(4) for i in range(n)]
        o=b.mesh(name,v,f,mat,bodies[parent],.001)
        for p in o.data.polygons:p.use_smooth=True
        return o

    # Fixed-length fabricated jib: keep the exact contact box, replace false
    # telescopic bands with closely fitted seams, underside service conduit.
    hide(('Boom wear collar','Boom hydraulic line','Crane service housing','Service vent'))
    for y in (-.1203,.1203):
        box('jib longitudinal seam',(3,y,.076),(5.86,.001,.003),dark,'boom',0)
        box('jib lower rolled seam',(3,y,-.096),(5.86,.001,.004),yellow,'boom',0)
    for x in (1.45,3.35,5.35):
        box('fabrication butt joint',(x,0,.1201),(.003,.234,.0003),dark,'boom',0)
    # Root plates and service housing are around the existing crane, remote
    # from the hook/beam contact zone, and use the real slew/boom frames.
    for y in (-.27,.27):
        plate('jib root cheek',[(-.22,-.16),(.12,-.23),(.85,-.12),(.85,.12),(.1,.23),(-.22,.17)],(y-.022,y+.022),yellow,'boom')
        rod('root hinge boss',(-.02,y-.04,0),(-.02,y+.04,0),.117,steel,'boom',48)
        bolt('root pivot retainer',(-.02,y+math.copysign(.045,y),0),(0,math.copysign(1,y),0),.045,zinc,'boom')
    for y in (-.166,.166):
        plate('tapered root reinforcement',[(.12,-.19),(.75,-.19),(1.6,-.12),(1.6,.12),(.75,.19),(.12,.19)],(y-.016,y+.016),yellow,'boom')
        for x in (.35,.65):bolt('jib root cover bolt',(x,y+math.copysign(.018,y),.02),(0,math.copysign(1,y),0),.018,zinc,'boom')
    box('folded hydraulic cabinet',(-.30,.05,.31),(1,.72,.48),yellow,'slew',.045)
    box('removable cabinet cover',(-.30,-.315,.31),(.84,.012,.34),yellow,'slew',.015)
    for x in (-.64,.04):
        for z in (.18,.44):bolt('cabinet screw',(x,-.325,z),(0,-1,0),.009,zinc,'slew')
    for x in (-.55,-.45,-.35,-.25,-.15):box('vent recess',(x,.414,.34),(.044,.003,.15),dark,'slew',.003)
    for z in (.14,.48):box('cabinet folded rim',(-.30,.418,z),(.86,.012,.016),yellow,'slew',.002)
    label('crane inventory','WB   /   04',(-.29,-.325,.30),.065,dark,'slew')
    # Cab shell has a door sill, inset glazing, corner pillars and a roof lip.
    hide(('Operator cabin','Cab front glass','Cab side glass','Cab roof','r1 cab glazing perimeter','Equipment mark'))
    glazing=b.mat('cab laminated dark glazing',(.025,.065,.075),.12,.19)
    box('cab lower formed shell',(-.20,-.67,.43),(.74,.58,.40),yellow,'slew',.045)
    box('cab rear shell',(-.54,-.67,.97),(.06,.56,.71),yellow,'slew',.025)
    for x in (-.51,.13):
        for y in (-.92,-.42):box('cab structural pillar',(x,y,.97),(.06,.06,.72),yellow,'slew',.012)
    box('cab roof moulding',(-.20,-.67,1.33),(.80,.64,.07),dark,'slew',.025)
    box('cab windscreen seal',(.162,-.67,.98),(.012,.48,.61),rubber,'slew',.018)
    box('cab windscreen',(.170,-.67,.98),(.007,.444,.575),glazing,'slew',.014)
    box('cab door seal',(-.19,-.962,.91),(.60,.008,.76),rubber,'slew',.018)
    box('cab door glazing',(-.19,-.969,1.03),(.546,.006,.46),glazing,'slew',.012)
    box('cab door lower skin',(-.19,-.97,.67),(.55,.008,.19),yellow,'slew',.008)
    rod('cab door pull',(.02,-.985,.73),(.02,-.985,.82),.009,dark,'slew',12)
    label('cab inventory','WB 04',(-.23,-.978,.49),.07,dark,'slew')
    # Service lines are deliberately short, no fake fixed tube across joints.
    for y in (-.145,.145):
        rod('boom service conduit',(.5,y,-.10),(5.6,y,-.10),.009,steel,'boom',12)
        for x in (.8,2.8,4.8):box('service saddle',(x,y,-.10),(.035,.031,.027),dark,'boom',.003)
    for y in (-.50,.50):
        for dy in (-.058,.058):
            plate('sheave guard',[(5.72,-.09),(6.10,-.09),(6.10,.17),(5.95,.24),(5.74,.16)],(y+dy-.008,y+dy+.008),yellow,'boom')
        bolt('sheave axle',(5.91,y-.074,.085),(0,-1,0),.026,zinc,'boom')

    # Crosshead remains within its old envelope; centre supports the swivel.
    hide(('carrier_block','Hoist socket','Crosshead fastener','Swivel collar','Keeper guide housing'))
    for z in (-.067,.067):box('crosshead flange',(0,0,z),(.48,1.16,.026),dark,'carrier',.004)
    box('crosshead welded body',(0,0,0),(.475,1.155,.108),dark,'carrier',.006)
    for y in (-.50,.50):
        rod('rope socket', (0,y,.05),(0,y,.079),.046,zinc,'carrier',32)
        for x in (-.17,.17):bolt('crosshead cover',(x,y,.080),(0,0,1),.016,zinc,'carrier')
    ring('swivel bearing lower',.514,.078,.055,.03,zinc,'hook')
    ring('swivel seal',.538,.071,.055,.008,rubber,'hook')
    ring('swivel bearing upper',.565,.091,.055,.026,steel,'hook')
    # Existing slide rail and moving keeper are retained, housing is a genuine
    # separate guide on the fixed hook body (not a replacement spring latch).
    box('powered keeper guide',(.22,.47,.4),(.094,.14,.09),dark,'hook',.012)
    for yy in (.405,.535):
        rod('keeper guide end bushing',(.22,yy-.006,.4),(.22,yy+.006,.4),.035,zinc,'hook',32)
    for x in (.189,.251):
        for z in (.374,.426):bolt('keeper cover screw',(x,.541,z),(0,1,0),.005,zinc,'hook')
    for name in ('hook_lock_bridge','hook_keeper_bushing'):
        obj=bpy.data.objects.get(name)
        if obj:obj.data.materials.clear();obj.data.materials.append(steel)
    for y in (-.19,.19):
        rod('lifting pin retaining shoulder',(0,y-.007,.64),(0,y+.007,.64),.046,zinc,'beam',32)
        rod('pin machined centre',(0,y-math.copysign(.009,y),.64),(0,y+math.copysign(.011,y),.64),.017,steel,'beam',24)
    for obj in list(scene.objects):
        if obj.type=='MESH' and obj.name.startswith(('lift_pin','hook_lock_rail','hook_lock_bridge','hook_gate','hook_keeper_bushing')):
            for face in obj.data.polygons:face.use_smooth=True
    # Subtle steel wear on the actual shared forging surface, using local
    # coordinates: no new surface, recess or change to the collision profile.
    hook=bpy.data.objects.get('Forged load hook')
    if hook and stage not in ('geometry','clay'):
        m=red.copy();m.name='r3 hook enamel with saddle contact polish';hook.data.materials[0]=m
        n=m.node_tree.nodes;l=m.node_tree.links;p=n.get('Principled BSDF')
        coord=n.new('ShaderNodeTexCoord');split=n.new('ShaderNodeSeparateXYZ');l.new(coord.outputs['Object'],split.inputs[0])
        band=n.new('ShaderNodeMapRange');band.inputs['From Min'].default_value=.045;band.inputs['From Max'].default_value=.09
        band.inputs['To Min'].default_value=1;band.inputs['To Max'].default_value=0;l.new(split.outputs['Z'],band.inputs[0])
        inner=n.new('ShaderNodeMapRange');inner.inputs['From Min'].default_value=.005;inner.inputs['From Max'].default_value=.045
        l.new(split.outputs['Z'],inner.inputs[0]);mask=n.new('ShaderNodeMath');mask.operation='MULTIPLY'
        l.new(inner.outputs[0],mask.inputs[0]);l.new(band.outputs[0],mask.inputs[1])
        mix=n.new('ShaderNodeMixRGB');mix.inputs[1].default_value=(.44,.034,.018,1);mix.inputs[2].default_value=(.29,.31,.30,1)
        l.new(mask.outputs[0],mix.inputs[0]);l.new(mix.outputs[0],p.inputs['Base Color']);l.new(mask.outputs[0],p.inputs['Metallic'])

    # Welded beam, with narrowly fitted fillet toes and local reinforcing
    # plates. Keep old lug/pin geometry and its capsule end silhouette visible.
    hide(('Beam web stiffener','Longitudinal flange weld','Beam identity'))
    for x in (-1.65,-.65,.65,1.65):
        for sign in (-1,1):
            box('welded web doubler',(x,sign*.094,0),(.048,.008,.172),blue,'beam',.002)
            rod('doubler weld toe',(x-.027,sign*.099,-.085),(x-.027,sign*.099,.085),.0025,blue,'beam',8)
    for sign in (-1,1):
        for z in (-.087,.087):rod('beam flange fillet',(-1.99,sign*.093,z),(1.99,sign*.093,z),.003,blue,'beam',8)
        for yy in (-.175,.175):
            rod('lug foot weld',(-.078,yy,.141),(.078,yy,.141),.004,steel,'beam',12)
    label('beam inventory','WB   B-04   /   FABRICATED STEEL',(0,-.095,.005),.039,white,'beam')
    # Identification on a visible physical face; no route/solution labels.
    label('hook identification','04',(-.17,-.091,.21),.035,white,'hook')

    # Support side panels and stiffeners below existing top faces: same contact
    # height/area. Anchor plates and bolts stay at the ground.
    for station,y,top in [('initial',-.2,.55),('middle',-2.2,.9),('final',1.7,1.05)]:
        for x in (-1.55,1.55):
            for yy in (y-.202,y+.202):
                box('support column seam',(x,yy,top*.45),(.185,.001,top*.72),dark,None,.001)
            for sign in (-1,1):
                plate('support knee gusset',[(x+sign*.12,.08),(x+sign*.22,.08),(x+sign*.12,min(.29,top-.16))],(y-.15,y+.15),dark)
            for yy in (y-.652,y+.652):
                box('machined support side',(x,yy,top-.05),(.72,.001,.071),dark,None,.002)
                for xx in (x-.25,x+.25):bolt('pad fastener',(xx,yy,top-.05),(0,math.copysign(1,yy-y),0),.012,zinc)
    # Bay steelwork fabrication and precast panel mounting (not another opening).
    for x in (-2.65,2.65):
        for y in (2.526,2.774):
            box('bay flange seam',(x,y,1.8),(.16,.001,3.45),dark,None,.001)
        for z in (.16,3.30):box('column splice cover',(x,2.524,z),(.21,.006,.19),dark,None,.003)
    for y in (1.18,2.42):
        box('barrier restraint plate',(-.552,y,3.30),(.004,.12,.20),steel,None,.002)
        for z in (3.24,3.36):bolt('barrier fastener',(-.555,y,z),(-1,0,0),.014,zinc)

    # Low-poly industrial context outside the reachable work area. The task
    # camera sees real scale, building seams and a ground horizon, not a void.
    box('workshop plinth',(1,10,.35),(22,.35,.70),wall,None,.02)
    box('workshop insulated wall',(1,10,3.8),(22,.18,6.2),white,None,.01)
    box('workshop roof fascia',(1,9.88,6.95),(22.3,.25,.20),dark,None,.015)
    for x in range(-10,13):box('vertical cladding seam',(x,9.899,3.8),(.018,.01,6.1),steel,None,0)
    for x in (-7,-1,5,11):
        box('warehouse structural column',(x,9.79,3.4),(.17,.18,6.8),dark,None,.005)
    box('roller door',(4,9.78,2.25),(4.5,.06,4.5),dark,None,.01)
    for z in range(1,23):box('roller door fold',(4,9.743,z*.19),(4.42,.008,.017),steel,None,0)
    box('door lintel',(4,9.67,4.55),(4.8,.25,.23),white,None,.01)
    for x in (-7,-4,8):
        box('workshop window',(x,9.78,4.7),(1.75,.04,.8),steel,None,.01)
        box('window mullion',(x,9.75,4.7),(.055,.04,.82),white,None,.002)
    for x in range(-10,13,3):
        rod('yard fence post',(x,7.5,0),(x,7.5,1.45),.028,zinc,None,12)
    for z in (.25,.85,1.42):rod('yard fence rail',(-10,7.5,z),(12,7.5,z),.018,zinc,None,12)
    for x in (-7,-6.3):
        for z in (.12,.36,.60):box('stored steel stock',(x,6,z),(.22,3.3,.20),steel,None,.008)
    # Eastern return is in the initial operator's actual field of view (+X).
    box('east workshop plinth',(12,0,.30),(.3,20,.6),wall,None,.01)
    box('east workshop wall',(12,0,3.4),(.16,20,5.6),white,None,.008)
    box('east workshop roof edge',(11.90,0,6.25),(.22,20.2,.18),dark,None,.008)
    for y in range(-10,11):box('east cladding seam',(11.914,y,3.4),(.01,.018,5.55),steel,None,0)
    for y in (-7,-3,1,5):
        box('east clerestory',(11.905,y,4.7),(.02,2.7,.9),steel,None,.005)
        for dy in (-.85,0,.85):box('east window frame',(11.89,y+dy,4.7),(.025,.04,.92),white,None,.001)
    for y in (-8,-4,0,4,8):box('east wall column',(11.82,y,3.1),(.17,.18,6.2),dark,None,.003)
    for y in (-6,-2,2,6):
        box('equipment storage pallet',(8.5,y,.12),(1.2,1.6,.24),dark,None,.005)
        box('stored fabricated module',(8.5,y,.65),(.9,1.2,.82),blue,None,.018)
    # Ground joints are restrained and site-wide; no task-route markings.
    hide(('Concrete expansion joint',))
    for x in range(-12,16,4):box('apron saw joint',(x,2,.0006),(.006,22,.0005),dark,None,0)
    for y in range(-8,13,4):box('apron saw joint',(1,y,.0006),(30,.006,.0005),dark,None,0)
    label('workshop sign','FABRICATION   /   04',(-3.8,9.70,3.0),.28,dark)
    # One mesh per rigid body (scenery in world) avoids per-bolt draw objects.
    b.finish('d84')
    for o in list(scene.objects):
        if o.name.startswith('r2 assembled'):o.name=o.name.replace('r2 assembled','r3 assembled')
    scene['d84_r3_stage']=stage
    scene['d8_visual_revision']='d84-industrial-study-r3'
    scene.eevee.taa_render_samples=8
    scene.render.threads_mode='FIXED';scene.render.threads=8
    scene.render.image_settings.compression=0
    # Same exposure/look for geometry/material comparisons as r2.
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=-.25
    if stage=='full':
        for o in list(scene.objects):
            if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
        bg=scene.world.node_tree.nodes.get('Background')
        bg.inputs['Color'].default_value=(.45,.55,.70,1);bg.inputs['Strength'].default_value=.55
        light=bpy.data.lights.new('Cloud softened daylight','SUN');light.energy=2.0;light.angle=math.radians(2)
        light.color=(1,.93,.82);light.use_shadow_jitter=False
        obj=bpy.data.objects.new(light.name,light);scene.collection.objects.link(obj)
        obj.rotation_euler=(math.radians(27),math.radians(-32),math.radians(-30))
        for name,pos,power,size,color in [('Sky fill',(-1,-3,9),1700,9,(.77,.86,1)),('Workshop bounce',(1,7,5),450,7,(1,.94,.84))]:
            light=bpy.data.lights.new(name,'AREA');light.energy=power;light.shape='DISK';light.size=size
            light.color=color;light.use_shadow_jitter=False;light.use_shadow=False
            o=bpy.data.objects.new(name,light);scene.collection.objects.link(o);o.location=pos
            o.rotation_euler=(Vector((0,0,1.3))-o.location).to_track_quat('-Z','Y').to_euler()
        scene.view_settings.exposure=-.45
    if stage=='clay':
        mat=b.mat('neutral review clay',(.35,.35,.35),0,.6)
        for obj in scene.objects:
            if obj.type in ('MESH','CURVE','FONT'):
                obj.data.materials.clear();obj.data.materials.append(mat)
