"""Manufactured slung-load test yard; visual-only, Blender 4.5.3 / EEVEE.
All aperture faces and camera transforms remain owned by the simulation.
Details are built once, modifiers baked once and batched per rigid body/material.
"""
from pathlib import Path
import math

ASSETS = Path(__file__).with_name('assets') / 'visual'


def style(bpy, scene, bodies, cams):
    from mathutils import Vector, Matrix
    assert bpy.app.version == (4, 5, 3)
    def mat(name, color, metal=0, rough=.5):
        m=bpy.data.materials.new(name);m.use_nodes=True
        p=m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value=(*color,1)
        p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        return m
    def tex(m,file,socket,noncolor=False,world_scale=None):
        nt=m.node_tree;t=nt.nodes.new('ShaderNodeTexImage')
        t.image=bpy.data.images.load(str(ASSETS/file),check_existing=True)
        if noncolor:t.image.colorspace_settings.name='Non-Color'
        if world_scale:
            g=nt.nodes.new('ShaderNodeNewGeometry');v=nt.nodes.new('ShaderNodeVectorMath')
            v.operation='SCALE';v.inputs[3].default_value=world_scale
            nt.links.new(g.outputs['Position'],v.inputs[0]);nt.links.new(v.outputs[0],t.inputs['Vector'])
        if socket=='Normal':
            norm=nt.nodes.new('ShaderNodeNormalMap');norm.inputs['Strength'].default_value=.12
            nt.links.new(t.outputs['Color'],norm.inputs['Color']);nt.links.new(norm.outputs[0],nt.nodes['Principled BSDF'].inputs[socket])
        else:nt.links.new(t.outputs['Color'],nt.nodes['Principled BSDF'].inputs[socket])
    ivory=mat('Ceramic grey polymer shell',(.44,.48,.48),0,.32)
    dark=mat('Black glass filled nylon',(.022,.029,.033),0,.48)
    carbon=mat('Satin composite arms',(.028,.036,.04),0,.37)
    alloy=mat('Brushed aluminium',(.42,.46,.48),.85,.31)
    steel=mat('Zinc plated fasteners',(.35,.39,.42),.88,.27)
    rubber=mat('Rubber feet and cargo webbing',(.024,.029,.025),0,.85)
    teal=mat('Teal powder coating',(.027,.22,.225),0,.42)
    amber=mat('Reflective safety amber',(.92,.48,.045),0,.46)
    white=mat('Off white stencil paint',(.77,.77,.67),0,.68)
    ink=mat('Shipping label ink',(.052,.049,.038),0,.9)
    paper=mat('Corrugated kraft carton',(.52,.35,.18),0,.88)
    tex(paper,'paper_color.png','Base Color');tex(paper,'paper_rough.png','Roughness',True)
    tape=mat('Packing tape',(.43,.28,.12),0,.29)
    concrete=mat('Cast concrete',(.4,.4,.37),0,.82)
    tex(concrete,'concrete_color.png','Base Color',world_scale=.5)
    tex(concrete,'concrete_rough.png','Roughness',True,.5)
    tex(concrete,'concrete_normal.png','Normal',True,.5)
    precast=mat('Precast concrete sides',(.35,.36,.33),0,.86)
    asphalt=mat('Service lane asphalt',(.075,.083,.086),0,.9)
    wall=mat('Warm grey insulated cladding',(.36,.37,.34),0,.64)
    shadow=mat('Recessed joints',(.10,.11,.105),0,.95)
    roof=mat('Painted roof flashing',(.13,.17,.18),0,.47)
    def finish(o,name,m,parent=None,smooth=False):
        o.name=name;o.parent=parent or bodies['world']
        o.data.materials.clear();o.data.materials.append(m)
        if smooth:
            for p in o.data.polygons:p.use_smooth=True
        return o
    def bevel(o,r=.002,segments=3):
        o.data.transform(Matrix.Diagonal((*o.scale,1)));o.scale=(1,1,1)
        b=o.modifiers.new('Manufactured radius','BEVEL');b.width=r;b.segments=segments
        b.limit_method='ANGLE';b.use_clamp_overlap=True
        n=o.modifiers.new('Weighted face normals','WEIGHTED_NORMAL');n.keep_sharp=True
        bpy.context.view_layer.objects.active=o
        for mod in list(o.modifiers):bpy.ops.object.modifier_apply(modifier=mod.name)
        return o
    def box(name,loc,half,m,parent=None,r=0):
        bpy.ops.mesh.primitive_cube_add(size=2,location=loc);o=bpy.context.object;o.scale=half
        finish(o,name,m,parent)
        if r:bevel(o,r)
        return o
    def cylinder(name,loc,radius,depth,m,parent=None,axis='Z',vertices=20):
        bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=radius,depth=depth,location=loc)
        o=bpy.context.object
        if axis=='X':o.rotation_euler.y=math.pi/2
        if axis=='Y':o.rotation_euler.x=math.pi/2
        return finish(o,name,m,parent,True)
    def rod(name,a,b,r,m,parent=None):
        a,b=Vector(a),Vector(b);o=cylinder(name,(a+b)*.5,r,(b-a).length,m,parent)
        o.rotation_euler=(b-a).to_track_quat('Z','Y').to_euler();return o
    def label(body,loc,size,m=white,rotation=(0,0,0),parent=None):
        cv=bpy.data.curves.new('Screen printed label','FONT');cv.body=body;cv.size=size;cv.align_x='CENTER'
        o=bpy.data.objects.new('Marking / '+body,cv);scene.collection.objects.link(o)
        o.location=loc;o.rotation_euler=rotation;o.parent=parent or bodies['world'];cv.materials.append(m)
        return o
    # Capture the physical dimensions before replacing visual primitives.
    gates=[]
    for i in range(3):
        top=bpy.data.objects[f'gate{i}_top'];bottom=bpy.data.objects[f'gate{i}_bottom']
        gates.append(dict(x=top.location.x,y=top.location.y,top=top.location.z,
                          bottom=bottom.location.z,half=top.scale.y))
    platform=bpy.data.objects['platform'];px,py=platform.location.x,platform.location.y
    for o in list(bpy.data.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
        elif o.type=='MESH':
            if o.name.startswith('gate'):
                finish(o,o.name,precast if 'foot' in o.name else teal,o.parent)
                bevel(o,.004 if 'foot' in o.name else .002)
            elif o.name=='cargo':finish(o,o.name,paper,o.parent);bevel(o,.002)
            elif o.name=='platform':finish(o,o.name,roof,o.parent);bevel(o,.006)
            else:o.hide_render=True
    # Ground: broad asphalt surround and a correctly scaled concrete test apron.
    box('Asphalt service yard',(10,0,-.025),(95,95,.025),asphalt)
    box('Concrete flight apron',(11,0,-.009),(15,7,.01),concrete)
    for x in range(-4,27,3):box('Expansion joint',(x,0,.0012),(.0045,7,.0002),shadow)
    for y in [-7,-3.5,0,3.5,7]:box('Expansion joint',(11,y,.0012),(15,.0045,.0002),shadow)
    for y in [-5.5,5.5]:box('Safety perimeter',(10,y,.002),(10,.028,.0005),white)
    for x in [0,20]:box('Safety perimeter',(x,0,.002),(.028,5.5,.0005),white)
    # Irregular patches are baked in the texture; broad asphalt marks give scale.
    for y in [-8.6,-10.6]:
        for x in range(-2,25,4):box('Service lane dash',(x,y,.001),(1,.045,.001),white)
    label('FLIGHT TEST  /  KEEP CLEAR',(10,-5.0,.003),.24,white)
    # Gate collars stay on outside faces and never intrude into the scored aperture.
    for i,g in enumerate(gates):
        x,y,zt,zb,h=g['x'],g['y'],g['top'],g['bottom'],g['half']
        for yy in [y-h+.06,y+h-.06]:
            for z in [zt,zb]:
                box('Crossbeam clamp plate',(x-.062,yy,z),(.002,.052,.053),alloy,r=.003)
                for dz in [-.032,.032]:
                    cylinder('Hex clamp bolt',(x-.066,yy,z+dz),.009,.006,steel,axis='X',vertices=6)
            # Adjustment rail runs on front face of upright, not the opening.
            box('Upright adjustment rail',(x-.061,yy,(zt+.3)/2),(.001,.010,(zt-.3)/2),alloy)
            for z in [.5,.8,1.1,1.4,1.7,2.0,2.3,2.6,2.9,3.2,3.5,3.8,4.1]:
                if z<zt-.12:cylinder('Recessed rail hole',(x-.063,yy,z),.005,.001,ink,axis='X',vertices=8)
            box('Foot base plate',(x,yy,.301),(.28,.13,.002),alloy,r=.006)
            for xx in [x-.23,x+.23]:
                for dy in [-.09,.09]:cylinder('Base anchor',(xx,yy+dy,.307),.014,.008,steel,vertices=6)
            for z in [zb+.20,zt-.20]:box('Upright visibility stripe',(x-.062,yy,z),(.001,.052,.035),amber)
        box('Gate identification plate',(x-.065,y,zt+.015),(.003,.12,.042),dark,r=.006)
        label(f'{i+1:02d}',(x-.069,y,zt-.016),.079,white,(math.pi/2,0,-math.pi/2))
    # Cargo remains exactly the existing 0.3 m cube; its load path uses webbing.
    load=bodies['load'];drone=bodies['drone']
    box('Packing tape top',(0,0,.15015),(.149,.022,.00015),tape,load)
    for xx in [-.1501,.1501]:box('Packing tape end',(xx,0,0),(.00015,.022,.148),tape,load)
    for yy in [-.09,.09]:
        box('Cargo strap top',(0,yy,.1503),(.149,.009,.0003),rubber,load)
        box('Cargo strap bottom',(0,yy,-.1501),(.149,.009,.0001),rubber,load)
        for xx in [-.1502,.1502]:box('Cargo strap side',(xx,yy,0),(.0002,.009,.149),rubber,load)
        box('Recessed strap buckle',(.06,yy,.1505),(.014,.011,.0002),steel,load,r=.0002)
        # Flush sewn reinforcement leads to the single physical attachment point.
        for sign in [-1,1]:
            a=Vector((sign*.10,yy,.1505));b=Vector((0,0,.1505));mid=(a+b)/2
            o=box('Top reinforcement web',mid,((b-a).length/2,.008,.0002),rubber,load)
            o.rotation_euler.z=math.atan2((b-a).y,(b-a).x)
    box('Cargo shipping label',(.1504,0,.02),(.0001,.053,.055),white,load)
    label('CARGO',(.1506,0,.041),.018,ink,(math.pi/2,0,math.pi/2),load)
    for j in range(15):box('Barcode',(.1506,-.038+j*.005,-.013),(.0001,.0007 if j%3 else .0014,.014),ink,load)
    cylinder('Cargo attachment plate',(0,0,.1505),.018,.001,steel,load)
    # Continuous elliptical shell rings stay inside the original ellipsoid.
    vs=[];fs=[];rings=19;n=32
    for j in range(rings):
        x=-.196+.392*j/(rings-1);s=math.sqrt(max(.001,1-(x/.2)**2))
        for k in range(n):
            a=2*math.pi*k/n;vs.append((x,.137*s*math.cos(a),.087*s*math.sin(a)))
    for j in range(rings-1):
        for k in range(n):a=j*n+k;b=j*n+(k+1)%n;fs.append((a,b,b+n,a+n))
    fs.extend([tuple(range(n-1,-1,-1)),tuple((rings-1)*n+k for k in range(n))])
    me=bpy.data.meshes.new('Formed aerodynamic shell');me.from_pydata(vs,[],fs);me.update()
    o=bpy.data.objects.new('Upper and lower polymer fairing',me);scene.collection.objects.link(o);finish(o,o.name,ivory,drone,True)
    # Subtle split seam follows the body's contour.
    for side in [-1,1]:
        for j in range(16):
            x=-.17+j*.02125;x2=x+.02125
            rod('Mould split seam',(x,side*.137*math.sqrt(1-(x/.2)**2),-.004),
                (x2,side*.137*math.sqrt(1-(x2/.2)**2),-.004),.0009,dark,drone)
    box('Battery access hatch',(-.025,0,.080),(.078,.047,.006),dark,drone,r=.006)
    box('Battery latch',(-.105,0,.079),(.009,.021,.005),alloy,drone,r=.002)
    for x in [-.075,.035]:
        for y in [-.035,.035]:cylinder('Shell captive screw',(x,y,.087),.003,.0015,steel,drone,vertices=6)
    for x,y in [(.27,.27),(-.27,.27),(-.27,-.27),(.27,-.27)]:
        rod('Composite arm',(0,0,0),(x,y,0),.025,carbon,drone)
        for t in [.35,.78]:
            rod('Arm clamp',(x*t-.012*x/.382,y*t-.012*y/.382,0),
                (x*t+.012*x/.382,y*t+.012*y/.382,0),.033,dark,drone)
        cylinder('Brushless motor',(x,y,.035),.043,.083,dark,drone)
        cylinder('Motor end cap',(x,y,.077),.041,.003,alloy,drone)
        cylinder('Propeller hub',(x,y,.09),.019,.014,steel,drone)
        for a in range(8):
            ang=a*math.pi/4
            box('Motor ventilation slot',(x+.043*math.cos(ang),y+.043*math.sin(ang),.045),(.002,.002,.013),ink,drone)
        # Curved, tapered two-blade silhouette within the physical 0.15 m disk.
        vertices=[];faces=[]
        for sign in [-1,1]:
            offset=len(vertices)
            for r,w,sweep,z in [(0,.009,0,0),(.035,.017,.004,.002),(.10,.014,.012,0),(.145,.004,.018,-.002)]:
                vertices.extend([(x+sign*r,y+sign*sweep-w,.09+z),(x+sign*r,y+sign*sweep+w,.09+z)])
            faces.extend([(offset+j,offset+j+1,offset+j+3,offset+j+2) for j in [0,2,4]])
        mesh=bpy.data.meshes.new('Propeller blade');mesh.from_pydata(vertices,[],faces)
        obj=bpy.data.objects.new('Shaped propeller',mesh);scene.collection.objects.link(obj);finish(obj,obj.name,carbon,drone,True)
    # Landing rails and connecting struts read as a single manufactured assembly.
    for y in [-.15,.15]:
        rod('Landing skid',(-.18,y,-.16),(.18,y,-.16),.016,carbon,drone)
        for x in [-.12,.12]:
            rod('Skid strut',(x,y*.6,-.045),(x,y,-.16),.009,dark,drone)
            cylinder('Skid rubber pad',(x,y,-.17),.012,.010,rubber,drone)
    box('Forward camera module',(.178,0,-.02),(.018,.025,.019),dark,drone,r=.005)
    cylinder('Forward lens',(.199,0,-.02),.012,.003,ink,drone,'X')
    box('Downward camera module',(.12,0,-.174),(.021,.023,.012),dark,drone,r=.004)
    cylinder('Downward lens',(.12,0,-.188),.011,.002,ink,drone)
    cylinder('Fixed sling release body',(0,0,-.13),.022,.10,dark,drone)
    cylinder('Release collar',(0,0,-.18),.025,.009,steel,drone)
    # Actual cable endpoints come from MuJoCo, including release behavior.
    rope=mat('Braided load line',(.12,.115,.092),0,.8)
    o=cylinder('Cable visual',(0,0,0),.0035,1,rope,bodies['rope_top'],vertices=8)
    for v in o.data.vertices:v.co.z+=.5
    con=o.constraints.new('DAMPED_TRACK');con.target=bodies['rope_end'];con.track_axis='TRACK_Z'
    driver=o.driver_add('scale',2).driver;driver.type='SCRIPTED';v=driver.variables.new();v.name='span';v.type='LOC_DIFF'
    v.targets[0].id=bodies['rope_top'];v.targets[1].id=bodies['rope_end'];driver.expression='span'
    # Receiving platform preserves the full physical box and target boundary.
    box('Receiving rubber mat',(px,py,.5003),(.50,.50,.0003),teal)
    for yy in [py-.50,py+.50]:box('Target paint',(px,yy,.501),( .50,.014,.0003),white)
    for xx in [px-.50,px+.50]:box('Target paint',(xx,py,.501),(.014,.50,.0003),white)
    for xx in [px-.69,px+.69]:
        box('Platform safety stripe',(xx,py,.501),(.025,.70,.0003),amber)
        for yy in [py-.64,py+.64]:cylinder('Panel bolt',(xx,yy,.501),.009,.002,steel,vertices=6)
    for yy in [py-.7501,py+.7501]:
        box('Platform folded lip',(px,yy,.43),(.72,.0003,.025),alloy)
        for xx in [px-.60,px+.60]:box('Platform recessed foot',(xx,yy,.06),(.09,.0003,.045),rubber)
    label('DELIVERY',(px,py-.34,.502),.095,white)
    # Warehouse behind the route; cladding details are opaque and batched.
    box('Warehouse structure',(34,1,3.3),(7,13,3.3),wall,r=.025)
    box('Warehouse roof',(34,1,6.63),(7.2,13.2,.06),roof,r=.02)
    for yy in range(-12,15):box('Wall panel seam',(26.995,yy,3.3),(.005,.012,3.25),roof)
    for yy in [-7,1,9]:
        box('Loading door',(26.98,yy,2.15),(.015,2.2,2.15),roof,r=.015)
        for z in [.4,.8,1.2,1.6,2,2.4,2.8,3.2,3.6,4]:box('Roller door slat',(26.96,yy,z),(.006,2.17,.012),alloy)
        for dy in [-2.3,2.3]:box('Door jamb',(26.9,yy+dy,2.2),(.07,.06,2.2),alloy,r=.012)
        label('SERVICE',(26.88,yy,4.7),.22,white,(math.pi/2,0,-math.pi/2))
    for yy in [-11,13]:rod('Downpipe',(26.83,yy,.12),(26.83,yy,6.65),.065,alloy)
    # Perimeter has posts/caps and a credible scale; it remains outside flight bounds.
    for yy in [-16,16]:
        box('Boundary wall',(11,yy,.8),(24,.13,.8),precast)
        box('Wall coping',(11,yy,1.62),(24,.16,.025),wall,r=.012)
        for x in range(-13,36,4):box('Boundary pier',(x,yy,.85),(.19,.19,.85),wall,r=.008)
    # Sky reflections give non-flat surfaces without per-frame ray tracing.
    nt=scene.world.node_tree;nt.nodes.clear()
    out=nt.nodes.new('ShaderNodeOutputWorld');bg=nt.nodes.new('ShaderNodeBackground')
    env=nt.nodes.new('ShaderNodeTexEnvironment');env.image=bpy.data.images.load(str(ASSETS/'daylight.hdr'),check_existing=True)
    bg.inputs['Strength'].default_value=.70
    nt.links.new(env.outputs['Color'],bg.inputs['Color']);nt.links.new(bg.outputs[0],out.inputs[0])
    # EEVEE extracts the HDR's bright sun; a second sun would double shadows.
    scene.world.probe_resolution="256"
    scene.world.sun_shadow_maximum_resolution=.01
    scene.world.sun_threshold=10.0
    scene.world.sun_angle=math.radians(.8)
    scene.world.use_sun_shadow=True
    # Broad unshadowed sky bounce approximates diffuse indirect daylight cheaply.
    fill=bpy.data.lights.new('Diffuse sky bounce','AREA');fill.energy=1800;fill.shape='DISK';fill.size=25;fill.use_shadow=False
    lamp=bpy.data.objects.new('Diffuse sky bounce',fill);scene.collection.objects.link(lamp);lamp.location=(4,-3,13)
    lamp.rotation_euler=(Vector((10,0,0))-lamp.location).to_track_quat('-Z','Y').to_euler()
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=.15
    for camera,*_ in cams.values():camera.data.clip_start=.02;camera.data.clip_end=220
    # Bounds of the actual finished opening surfaces, before batching destroys names.
    import json
    bpy.context.view_layer.update()
    aperture_audit=[]
    for i in range(3):
        def bounds(name):
            obj=bpy.data.objects[name]
            points=[obj.matrix_local @ Vector(corner) for corner in obj.bound_box]
            return [[min(v[k] for v in points) for k in range(3)], [max(v[k] for v in points) for k in range(3)]]
        left,right=bounds(f'gate{i}_left'),bounds(f'gate{i}_right')
        bottom,top=bounds(f'gate{i}_bottom'),bounds(f'gate{i}_top')
        aperture_audit.append(dict(ymin=left[1][1],ymax=right[0][1],zmin=bottom[1][2],zmax=top[0][2]))
    scene['d94_apertures']=json.dumps(aperture_audit)
    # Convert labels once, join rigid objects by parent/material; animated cable stays separate.
    for o in list(scene.objects):
        if o.type=='FONT':
            bpy.ops.object.select_all(action='DESELECT');o.select_set(True);bpy.context.view_layer.objects.active=o;bpy.ops.object.convert(target='MESH')
    groups={}
    for o in list(scene.objects):
        if o.type=='MESH' and not o.hide_render and not o.constraints and not o.animation_data:
            groups.setdefault((o.parent.name if o.parent else '',o.data.materials[0].name),[]).append(o)
    for (parent,material),objects in groups.items():
        if len(objects)<2:continue
        bpy.ops.object.select_all(action='DESELECT')
        for o in objects:o.select_set(True)
        bpy.context.view_layer.objects.active=objects[0];bpy.ops.object.join();bpy.context.object.name=f'{parent} / {material}'
    bpy.ops.object.select_all(action='DESELECT')
