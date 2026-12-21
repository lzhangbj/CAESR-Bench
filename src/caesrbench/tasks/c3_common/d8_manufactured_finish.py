"""Blender-only manufactured surfaces; no simulator imports or physics edits.

Original procedural artwork, borrowing material/assembly principles from the
D7.1 mixer study. Small details stay on existing surfaces; collision silhouettes,
robot transforms, sensor geometry and functional affordances remain unchanged.
"""
import math


def material(bpy,name,color,metal=0,rough=.4):
    m=bpy.data.materials.new(name);m.use_nodes=True
    p=m.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*color,1)
    p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    return m


def assign(o,m):o.data.materials.clear();o.data.materials.append(m)


def edge(bpy,o,radius):
    from mathutils import Matrix
    if o.type!='MESH' or o.children or len(o.data.polygons)>20000:return
    o.data=o.data.copy();o.data.transform(Matrix.Diagonal((*o.scale,1)));o.scale=(1,1,1)
    mod=o.modifiers.new('Manufactured inward edge radius','BEVEL');mod.width=radius;mod.segments=3;mod.limit_method='ANGLE';mod.harden_normals=True
    mod=o.modifiers.new('Manufactured face normals','WEIGHTED_NORMAL');mod.keep_sharp=True


def box(bpy,scene,name,loc,size,mat,parent=None,r=.001):
    bpy.ops.mesh.primitive_cube_add(size=1);o=bpy.context.object;o.name=name;o.location=loc;o.scale=size;o.parent=parent;assign(o,mat)
    edge(bpy,o,r);return o


def finish(bpy,scene,task):
    assert bpy.app.version[:3]==(4,5,3)
    # Balanced native RGB preset: bounded CPU work, lossless fast encoding,
    # with native 8 samples on D8.2/4; 16 on D8.1/5.
    scene.render.threads_mode='FIXED';scene.render.threads=8
    scene.render.image_settings.compression=0
    scene.eevee.taa_render_samples=8 if task in ('d82','d84') else 16
    scene.eevee.shadow_ray_count=4
    # Stable shadow maps remove stochastic sparkle without extra samples/lights.
    for o in scene.objects:
        if o.type=='LIGHT' and hasattr(o.data,'use_shadow_jitter'):o.data.use_shadow_jitter=False
    # Apply static geometry modifiers once. Never join across articulated bodies.
    for o in list(scene.objects):
        if o.type!='MESH':continue
        for mod in list(o.modifiers):
            if mod.type in ('BEVEL','WEIGHTED_NORMAL'):
                bpy.context.view_layer.objects.active=o;bpy.ops.object.modifier_apply(modifier=mod.name)
    scene['d8_visual_revision']='manufactured-realism-r1-'+task
    scene['d8_visual_scope']='Original procedural surface/assembly artwork; physics and cameras unchanged'


def robot_shells(bpy,scene):
    # Use smooth normals only across shallow mesh angles. Unlike indiscriminate
    # smoothing this retains panel joints and finger contact edges.
    for o in scene.objects:
        if o.type!='MESH' or not ('_visual_' in o.name or 'robot_geom' in o.name):continue
        if hasattr(o.data,'set_sharp_from_angle'):o.data.set_sharp_from_angle(angle=math.radians(35))
        for p in o.data.polygons:p.use_smooth=True
        mod=o.modifiers.new('Area weighted moulded shell normals','WEIGHTED_NORMAL');mod.keep_sharp=True


def cable(bpy,scene,bodies):
    steel=material(bpy,'r1 brushed fixture aluminium',(.39,.43,.45),.78,.31)
    dark=material(bpy,'r1 satin tool enamel',(.055,.075,.083),.22,.33)
    for name,col,metal,rough in [('Brushed assembly plate',(.28,.32,.33),.65,.36),('Satin stainless steel',(.46,.50,.52),.88,.26),('Graphite anodized housing',(.04,.062,.071),.55,.32),('Orange cable jacket',(.43,.09,.015),0,.52)]:
        m=bpy.data.materials.get(name)
        if m:
            p=m.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*col,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    # Flush front fascia gives the existing bench slab a constructed edge;
    # backboard/legs are behind/below the workspace, never near cable contacts.
    bench=bpy.data.objects.get('workbench')
    if bench:
        from mathutils import Vector
        bpy.context.view_layer.update();pts=[bench.matrix_world@Vector(v) for v in bench.bound_box]
        lo=[min(v[i] for v in pts) for i in range(3)];hi=[max(v[i] for v in pts) for i in range(3)]
        box(bpy,scene,'r1 bench front folded fascia',((lo[0]+hi[0])/2,lo[1]+.0005,(lo[2]+hi[2])/2),(hi[0]-lo[0]-.01,.001,max(.005,hi[2]-lo[2]-.004)),steel,r=.0003)
        for x in (lo[0]+.06,hi[0]-.06):
            box(bpy,scene,'r1 bench rear support',(x,hi[1]-.06,lo[2]-.30),(.045,.045,.60),dark,r=.003)
    robot_shells(bpy,scene)
    scene.view_settings.exposure=-.35
    finish(bpy,scene,'d81')


def lift(bpy,scene,bodies):
    steel=material(bpy,'r1 rack galvanized folded edge',(.30,.34,.36),.72,.37)
    for o in list(scene.objects):
        if o.type!='MESH':continue
        if o.name=='load_surface':edge(bpy,o,.0015)
        elif o.name.startswith(('shelf_','platform')):edge(bpy,o,.0012)
    # Flat fabricated shelf face, with a narrow recessed centre stripe. All
    # details lie within the existing front-lip solid; no new protruding grip.
    lip=bpy.data.objects.get('shelf_front_lip')
    if lip:
        from mathutils import Vector
        bpy.context.view_layer.update();pts=[lip.matrix_local@Vector(v) for v in lip.bound_box]
        lo=[min(v[i] for v in pts) for i in range(3)];hi=[max(v[i] for v in pts) for i in range(3)]
        box(bpy,scene,'r1 shelf folded channel face',(lo[0]+.0001,(lo[1]+hi[1])/2,(lo[2]+hi[2])/2),(.0002,max(.01,hi[1]-lo[1]-.02),max(.002,(hi[2]-lo[2])*.35)),steel,lip.parent,r=.0001)
    for name,col,metal,rough in [('Robot shell satin',(.63,.66,.65),.18,.31),('Rack powder coat',(.055,.115,.13),.22,.37),('Joint dark elastomer',(.025,.031,.035),.03,.62)]:
        m=bpy.data.materials.get(name)
        if m:
            p=m.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*col,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    robot_shells(bpy,scene);finish(bpy,scene,'d82')


def crane(bpy,scene,bodies):
    for name,col,metal,rough in [('Enamel / ochre crane',(.65,.31,.045),.24,.28),('Forged hook / vermilion enamel',(.48,.055,.018),.28,.26),('Beam / marine blue enamel',(.07,.18,.23),.28,.32),('Brushed pin steel',(.48,.53,.56),.88,.26)]:
        m=bpy.data.materials.get(name)
        if m:
            p=m.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*col,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
    graphite=material(bpy,'r1 glazing rubber seal',(.018,.024,.027),.03,.66)
    # Thin perimeter gasket on the cabin glazing, wholly on the existing pane.
    for name in ('Cab front glass','Cab side glass'):
        o=bpy.data.objects.get(name)
        if not o:continue
        from mathutils import Vector
        bpy.context.view_layer.update();pts=[o.matrix_local@Vector(v) for v in o.bound_box]
        lo=[min(v[i] for v in pts) for i in range(3)];hi=[max(v[i] for v in pts) for i in range(3)]
        normal=min(range(3),key=lambda i:hi[i]-lo[i]);axes=[i for i in range(3) if i!=normal]
        for axis in axes:
            for side in (0,1):
                loc=[(lo[i]+hi[i])/2 for i in range(3)];size=[max(.001,hi[i]-lo[i]-.01) for i in range(3)]
                loc[normal]=hi[normal]-.0001;size[normal]=.0002;loc[axis]=(lo[axis]+.005 if side==0 else hi[axis]-.005);size[axis]=.006
                box(bpy,scene,'r1 cab glazing perimeter',loc,size,graphite,o.parent,r=.001)
    # Existing forging silhouette stays exact; correct normals, not subdivision.
    for o in scene.objects:
        if o.type=='MESH' and o.name.startswith(('Forged load hook','Lift pin end','Swivel collar')):
            mod=o.modifiers.new('Forging weighted normals','WEIGHTED_NORMAL');mod.keep_sharp=True
    scene.view_settings.look='AgX - Medium High Contrast'
    scene.view_settings.exposure=-.25
    finish(bpy,scene,'d84')


def vestibule(bpy,scene,bodies):
    # A deterministic low-contrast wood image replaces procedural multi-octave
    # grain. Texture is static, 256px, contains no baked moving-object shadows.
    import numpy as np
    m=bpy.data.materials.get('v1_oak_laminate')
    if m:
        n=256;x=np.arange(n)[None,:];y=np.arange(n)[:,None]
        grain=.012*np.sin(x*.31+.6*np.sin(y*.025))+.006*np.sin(x*1.7+y*.011)
        col=np.stack([np.broadcast_to(c+grain,(n,n)) for c in (.33,.235,.145)],axis=-1)
        rgba=np.concatenate([col,np.ones((n,n,1))],axis=2)
        im=bpy.data.images.new('r1 quarter sawn laminate 256',width=n,height=n,alpha=False);im.colorspace_settings.name='Non-Color';im.pixels.foreach_set(rgba.astype(np.float32).ravel());im.pack()
        nodes=m.node_tree.nodes;links=m.node_tree.links
        mix=next(q for q in nodes if q.type=='MIX_RGB');tex=nodes.new('ShaderNodeTexImage');tex.image=im;tex.projection='BOX';tex.projection_blend=.02
        coord=nodes.new('ShaderNodeTexCoord');links.new(coord.outputs['Generated'],tex.inputs['Vector']);links.new(tex.outputs['Color'],mix.inputs[1]);nodes['Principled BSDF'].inputs['Roughness'].default_value=.46
    steel=material(bpy,'r1 door hardware satin steel',(.42,.47,.50),.85,.30)
    dark=material(bpy,'r1 recessed hardware seam',(.028,.035,.036),.05,.61)
    # Escutcheon plate around the existing handle spindle; flush in the panel's
    # existing front face, away from actual lever and push-bar contact envelopes.
    for i,sgn in ((1,-1),(2,1)):
        panel=bpy.data.objects.get(f'door{i}_panel')
        if not panel:continue
        if i==1:
            box(bpy,scene,'r1 lever spindle backing',( -.0201,-.91,1.0),(.0003,.075,.13),steel,panel.parent,r=.004)
            for z in (.95,1.05):box(bpy,scene,'r1 escutcheon flush screw',(-.0203,-.91,z),(.00015,.004,.004),dark,panel.parent,r=.0004)
        else:
            for y in (.17,.83):box(bpy,scene,'r1 pushbar mounting plate',(-.0201,y,1.0),(.0003,.055,.13),steel,panel.parent,r=.003)
    # Clear panel articulation via correct normals, without changing finger
    # thickness, reach or calibrated wrist cameras (r2 mounting retained).
    robot_shells(bpy,scene)
    for name,rough,metal in [('v1_robot_powdercoat',.30,.18),('v1_robot_graphite',.48,.08),('v1_satin_stainless',.29,.85)]:
        mat=bpy.data.materials.get(name)
        if mat:
            p=mat.node_tree.nodes['Principled BSDF'];p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
    finish(bpy,scene,'d85')
