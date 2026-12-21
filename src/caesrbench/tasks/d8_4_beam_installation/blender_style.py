"""Industrial asset finish for D8.4 v3. All task-contact silhouettes are physical.

Small hardware, floor markings and pedestal/cab detail are decorative; no route
or intermediate-support hints. Forging uses the physics profile verbatim.
"""
def style(bpy,scene,bodies,cams,draw_cables=True):
    import math,importlib.util
    from pathlib import Path
    from mathutils import Vector
    assert bpy.app.version[:3]==(4,5,3)
    scene.view_settings.view_transform='AgX'
    def material(name,color,metal=0.,rough=.5,texture=0.):
        m=bpy.data.materials.new(name);m.diffuse_color=(*color,1);m.use_nodes=True
        n=m.node_tree.nodes;p=n.get('Principled BSDF');p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        if texture:
            noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=95;noise.inputs['Detail'].default_value=3
            bump=n.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.18;bump.inputs['Distance'].default_value=texture
            m.node_tree.links.new(noise.outputs['Fac'],bump.inputs['Height']);m.node_tree.links.new(bump.outputs['Normal'],p.inputs['Normal'])
        return m
    yellow=material('Enamel / ochre crane',(.78,.38,.055),.36,.31,.001)
    orange=material('Forged hook / vermilion enamel',(.64,.075,.026),.5,.29,.0005)
    steel=material('Machined dark steel',(.10,.13,.15),.78,.29,.0003)
    bright=material('Brushed pin steel',(.46,.51,.54),.85,.23,.0002)
    blue=material('Beam / marine blue enamel',(.065,.21,.27),.48,.38,.0007)
    concrete=material('Cast concrete',(.32,.34,.32),0,.88,.006)
    groundmat=material('Concrete yard',(.24,.265,.26),0,.91,.008)
    rubber=material('Rubber and hose',(.015,.021,.023),0,.68)
    white=material('Warm safety white',(.77,.79,.73),.05,.6)
    glass=material('Smoked cab glazing',(.055,.13,.16),.45,.14)
    darkpaint=material('Charcoal equipment coating',(.045,.062,.07),.4,.4)
    def finish(o,mat,parent=None,bevel=0):
        o.data.materials.clear();o.data.materials.append(mat)
        if parent:o.parent=bodies[parent] if isinstance(parent,str) else parent
        if bevel:
            mod=o.modifiers.new('Manufactured edge radii','BEVEL');mod.width=bevel;mod.segments=3
        return o
    def box(name,pos,half,mat,parent=None,bevel=.008):
        bpy.ops.mesh.primitive_cube_add(size=2);o=bpy.context.object;o.name=name;o.location=pos
        for v in o.data.vertices:v.co.x*=half[0];v.co.y*=half[1];v.co.z*=half[2]
        return finish(o,mat,parent,bevel)
    def cyl(name,a,b,r,mat,parent=None,verts=32):
        a,b=Vector(a),Vector(b);bpy.ops.mesh.primitive_cylinder_add(vertices=verts,radius=r,depth=(b-a).length);o=bpy.context.object;o.name=name;o.location=(a+b)/2;o.rotation_mode='QUATERNION';o.rotation_quaternion=(b-a).to_track_quat('Z','Y')
        for f in o.data.polygons:f.use_smooth=len(f.vertices)==4
        return finish(o,mat,parent,.002)
    def text(name,value,pos,size,mat,parent=None,rot=(0,0,0)):
        cu=bpy.data.curves.new(name,'FONT');cu.body=value;cu.size=size;cu.extrude=.0004;cu.align_x='CENTER';o=bpy.data.objects.new(name,cu);scene.collection.objects.link(o);o.location=pos;o.rotation_euler=rot
        o.data.materials.append(mat)
        if parent:o.parent=bodies[parent]
        return o
    # Retain task silhouettes and finish each existing collider.
    for o in list(scene.objects):
        if o.type!='MESH':continue
        n=o.name
        if tuple(o.scale)!=(1.,1.,1.):
            for v in o.data.vertices:
                v.co.x*=o.scale.x;v.co.y*=o.scale.y;v.co.z*=o.scale.z
            o.scale=(1,1,1)
        if n=='ground':
            for v in o.data.vertices:v.co.x*=10;v.co.y*=10
        mat=steel
        if n=='ground':mat=groundmat
        elif n.startswith(('beam_','lug_')):mat=blue if n.startswith('beam_') else steel
        elif n.startswith(('boom_','slew_')):mat=yellow
        elif n.startswith('hook_gate'):mat=bright
        elif n.startswith(('hook_lock','hook_keeper','hook_swivel','lift_pin')):mat=bright
        elif n.startswith('carrier'):mat=darkpaint
        elif n=='baffle':mat=concrete
        elif n.startswith(('target_','end_')):continue
        finish(o,mat,bevel=(.012 if n=='carrier_block' else .004) if n!='ground' and o.name!='hook_gate' else 0)
    # Same rings as MuJoCo's convex decomposition, smooth shading only (no subdivision).
    if not bpy.data.objects.get('hook_back'):
        spec=importlib.util.spec_from_file_location('d84_forging',Path(__file__).with_name('hook_geometry.py'));g=importlib.util.module_from_spec(spec);spec.loader.exec_module(g)
        v,f=g.surface();me=bpy.data.meshes.new('Forging shared physical profile');me.from_pydata(v,[],f);me.update();o=bpy.data.objects.new('Forged load hook',me);scene.collection.objects.link(o);finish(o,orange,'hook')
        for face in me.polygons:face.use_smooth=True
    # Swivel collars, pin heads, carrier crosshead construction.
    for z,r in [(.515,.075),(.565,.09)]:cyl('Swivel collar',(0,0,z-.015),(0,0,z+.015),r,bright,'hook')
    box('Keeper guide housing',(.22,.47,.40),(.047,.07,.045),darkpaint,'hook',.009)
    for y in [-.50,.50]:
        cyl('Hoist socket',(0,y,-.012),(0,y,.048),.045,bright,'carrier')
        for x in [-.16,.16]:cyl('Crosshead fastener',(x,y,.075),(x,y,.087),.018,bright,'carrier',6)
    for y in [-.18,.18]:cyl('Lift pin end',(0,y-.005,.64),(0,y+.005,.64),.053,bright,'beam')
    # Weld toes and web stiffeners stay within the I-section's existing envelope.
    for x in [-1.65,-.65,.65,1.65]:
        for y in [-.103,.103]:box('Beam web stiffener',(x,y,0),(.014,.012,.085),blue,'beam',.003)
    for y in [-.094,.094]:
        for z in [-.085,.085]:cyl('Longitudinal flange weld',(-1.98,y,z),(1.98,y,z),.004,blue,'beam',12)
    text('Beam identity','WB / B-04',(0,-.092,.025),.075,white,'beam',(math.pi/2,0,0))
    # Fixed pedestal. Decorative details are outside the load interaction area.
    cyl('Slew bearing',(-4,0,.48),(-4,0,.69),.49,steel)
    for j in range(16):
        a=j*math.tau/16;x=-4+.57*math.cos(a);y=.57*math.sin(a)
        cyl('Foundation bolt',(x,y,.493),(x,y,.529),.027,bright,None,6)
    box('Crane service housing',(-.30,.05,.31),(.50,.36,.24),yellow,'slew',.035)
    box('Operator cabin',(-.20,-.67,.77),(.37,.29,.54),yellow,'slew',.035)
    box('Cab front glass',(.177,-.67,.94),(.004,.24,.31),glass,'slew',.006)
    box('Cab side glass',(-.20,-.967,.94),(.31,.004,.31),glass,'slew',.006)
    box('Cab roof',(-.2,-.67,1.33),(.40,.32,.035),darkpaint,'slew',.015)
    for x in [-.45,-.25,-.05,.15]:box('Service vent',(x,.417,.32),(.05,.004,.11),darkpaint,'slew',.003)
    text('Equipment mark','WB 04',(-.25,-.968,.52),.13,darkpaint,'slew',(math.pi/2,0,0))
    # Telescopic boom seams and hose runs remain tightly fitted to the solid boom.
    for x in [1.7,3.5,5.15]:box('Boom wear collar',(x,0,0),(.055,.128,.128),darkpaint,'boom',.006)
    for y in [-.126,.126]:cyl('Boom hydraulic line',(.25,y,.07),(5.7,y,.07),.009,rubber,'boom',12)
    for y in [-.50,.50]:
        cyl('Boom guide sheave',(5.91,y-.038,.085),(5.91,y+.038,.085),.115,darkpaint,'boom',48)
        cyl('Sheave spindle',(5.91,y-.055,.085),(5.91,y+.055,.085),.028,bright,'boom')
    # Dynamic cylinder connects two real moving frames; no independent animation.
    barrel=cyl('Luff hydraulic barrel',(0,0,0),(1,0,0),.065,darkpaint)
    piston=cyl('Luff hydraulic piston',(0,0,0),(1,0,0),.035,bright)
    def fit(o,a,b,r):
        o.location=(a+b)/2;o.rotation_quaternion=(b-a).to_track_quat('Z','Y');o.scale.z=(b-a).length
    def hydraulic(*_):
        a=bodies['slew'].matrix_world@Vector((-.30,.24,-.10));b=bodies['boom'].matrix_world@Vector((1.7,.24,0));c=a+(b-a)*.60
        fit(barrel,a,c,.065);fit(piston,c,b,.035)
    bpy.app.handlers.render_pre.append(hydraulic)
    # Anchored steel pedestals, bolt plates and surface marking, no route arrows.
    for station,y,top in [('initial',-.2,.55),('middle',-2.2,.9),('final',1.7,1.05)]:
        for x in [-1.55,1.55]:
            box('Pedestal footplate',(x,y,.022),(.25,.31,.022),steel,None,.008)
            for dx in [-.19,.19]:
                for dy in [-.25,.25]:cyl('Anchor nut',(x+dx,y+dy,.044),(x+dx,y+dy,.067),.022,bright,None,6)
            box('Pad edge trim',(x,y-.647,top-.046),(.36,.003,.012),yellow,None,.002)
    for x in [-6,-3,0,3,6]:box('Concrete expansion joint',(x,0,.0003),(.006,8,.0003),darkpaint,None,0)
    for y in [-6,-3,0,3,6]:box('Concrete expansion joint',(0,y,.0003),(8,.006,.0003),darkpaint,None,0)
    for x in [-2.4,2.4]:box('Work area perimeter',(x,.25,.001),(.018,2.65,.001),white,None,0)
    for y in [-2.4,2.9]:box('Work area perimeter',(0,y,.001),(2.4,.018,.001),white,None,0)
    text('Bay label','ASSEMBLY / 04',(0,3.1,.003),.23,white)
    for x in [-2.65,2.65]:
        box('Frame anchor plate',(x,2.65,.03),(.25,.25,.03),steel,None,.005)
        for dx in [-.18,.18]:
            for dy in [-.18,.18]:cyl('Frame anchor',(x+dx,2.65+dy,.06),(x+dx,2.65+dy,.08),.023,bright,None,6)
    # Daylight and large soft reflections keep the mouth/pin readable.
    scene.world.use_nodes=True;bg=scene.world.node_tree.nodes.get('Background');bg.inputs['Color'].default_value=(.40,.49,.60,1);bg.inputs['Strength'].default_value=.45
    for o in list(scene.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
    for name,pos,power,size in [('Large sky key',(-2,-4,9),2600,6),('Cool fill',(4,2,7),1800,5),('Edge reflection',(-5,5,6),2200,4)]:
        light=bpy.data.lights.new(name,'AREA');light.energy=power;light.shape='DISK';light.size=size;o=bpy.data.objects.new(name,light);scene.collection.objects.link(o);o.location=pos;o.rotation_euler=(Vector((0,0,1.4))-o.location).to_track_quat('-Z','Y').to_euler()
    if not draw_cables:return
    curves=[]
    for side,y in [('a',-.5),('b',.5)]:
        nodes=[];i=1
        while 'cable_%s_%d'%(side,i) in bodies:nodes.append(bodies['cable_%s_%d'%(side,i)]);i+=1
        curve=bpy.data.curves.new('cable_'+side,'CURVE');curve.dimensions='3D';curve.bevel_depth=.012;curve.bevel_resolution=3
        spline=curve.splines.new('POLY');spline.points.add(len(nodes)+1);obj=bpy.data.objects.new('cable_visual_'+side,curve);scene.collection.objects.link(obj);obj.data.materials.append(bright);curves.append((spline,nodes,y))
    def update(*args):
        for spline,nodes,y in curves:
            points=[bodies['boom'].matrix_world@Vector((6,y,0))]+[o.matrix_world.translation for o in nodes]+[bodies['carrier'].matrix_world@Vector((0,y,.05))]
            for p,co in zip(spline.points,points):p.co=(*co,1)
    bpy.app.handlers.render_pre.append(update)
