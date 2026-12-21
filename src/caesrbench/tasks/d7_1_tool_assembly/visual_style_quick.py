"""Manufactured mixer finish; low-cost EEVEE, no dynamic scene modifiers."""
def style(bpy,scene,bodies,cams):
    from mathutils import Vector
    scene.view_settings.view_transform='AgX'
    scene.view_settings.exposure=-.65
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.23,.25,.28,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.45
    for obj in list(scene.objects):
        if obj.type=='MESH' and obj.name.endswith('_target'):obj.hide_render=True
        if obj.type!='MESH':continue
        index=int(obj.name.split('_')[1]) if obj.name.startswith('appliance_') and obj.name.split('_')[1].isdigit() else None
        for slot in obj.material_slots:
            if slot.material is None:continue
            mat=slot.material.copy();slot.material=mat
            shader=mat.node_tree.nodes.get('Principled BSDF')
            if shader is None:continue
            if index is not None:
                paint=index in (0,6,8,9,20);rubber=index in (1,2,3,4,24,25,27)
                shader.inputs['Metallic'].default_value=.32 if paint else .05 if rubber else .9
                shader.inputs['Roughness'].default_value=.25 if paint else .43 if rubber else .23
            if obj.name in ('workbench','table'):
                shader.inputs['Base Color'].default_value=(.12,.17,.20,1)
                shader.inputs['Roughness'].default_value=.78
    # The original study's "belt" is a flattened closed shell. Replacing that
    # visual slab with an open trim tube prevents a false floor sweeping through
    # the cassette. Physics already uses the actual hollow hood wall sectors.
    belt=bpy.data.objects.get('appliance_21')
    if belt:
        belt.hide_render=True
        sections=[(-.167,.014),(-.164,.039),(-.150,.053),(-.12,.058),(.08,.057),(.128,.050),(.151,.034),(.155,.010)]
        points=[(.113-.7*x,1.1*w,.00556) for x,w in sections]+[(.113-.7*x,-1.1*w,.00556) for x,w in reversed(sections)]
        curve=bpy.data.curves.new('Hollow stainless hood trim','CURVE');curve.dimensions='3D';curve.bevel_depth=.0012;curve.bevel_resolution=1
        spline=curve.splines.new('POLY');spline.points.add(len(points)-1);spline.use_cyclic_u=True
        for point,value in zip(spline.points,points):point.co=(*value,1)
        trim=bpy.data.objects.new('Hollow stainless hood trim',curve);scene.collection.objects.link(trim);trim.parent=bodies['service_lid']
        curve.materials.append(belt.data.materials[0])
    for obj in list(scene.objects):
        if obj.type=='LIGHT' :bpy.data.objects.remove(obj,do_unlink=True)
    for name,pos,power,size in [('key',(.3,-.8,1.7),130,1.2),('fill',(-1,.2,1.1),85,1.),('rim',(.5,1,1.4),110,.8)]:
        data=bpy.data.lights.new(name,'AREA');data.energy=power;data.shape='DISK';data.size=size;data.use_shadow=(name=='key')
        obj=bpy.data.objects.new(name,data);scene.collection.objects.link(obj);obj.location=pos
        obj.rotation_euler=(Vector((0,0,.10))-obj.location).to_track_quat('-Z','Y').to_euler()
    _transmission_details(bpy,scene,bodies)


def _transmission_details(bpy,scene,bodies):
    """Mixer worm-wheel carrier; rigid assembly inside the qualified envelope.

    Tooth construction follows build_mixer_model.py's original nylon worm wheel.
    Detailed teeth, worm and bearings are visual; the carrier retains its light
    contact envelope. The opposed spindle flats preserve the real grasp faces.
    """
    import math
    def material(name,color,metal,rough):
        m=bpy.data.materials.new(name);m.diffuse_color=(*color,1);m.use_nodes=True
        s=m.node_tree.nodes.get('Principled BSDF');s.inputs['Base Color'].default_value=(*color,1);s.inputs['Metallic'].default_value=metal;s.inputs['Roughness'].default_value=rough
        return m
    cast=material('Cast aluminium bearing carrier',(.32,.36,.39),.78,.32)
    steel=material('Machined steel shafts and races',(.65,.69,.73),.55,.28)
    dark=material('Grease and bearing seals',(.035,.040,.036),.15,.45)
    brass=material('Bronze sleeve bearing',(.46,.29,.10),.8,.26)
    nylon=material('Original ivory nylon worm wheel',(.83,.68,.40),.04,.35)
    worn=material('Used amber nylon worm wheel',(.40,.25,.085),.04,.5)
    def finish(o,name,parent,mat):
        o.name=name;o.parent=parent;o.data.materials.append(mat);return o
    def box(name,parent,loc,half,mat,bevel=.0005):
        bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.dimensions=tuple(2*x for x in half)
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);finish(o,name,parent,mat)
        if bevel:
            mod=o.modifiers.new('Cast edge','BEVEL');mod.width=bevel;mod.segments=2;bpy.context.view_layer.objects.active=o;bpy.ops.object.modifier_apply(modifier=mod.name)
        return o
    def cyl(name,parent,loc,r,depth,mat,axis='Z'):
        bpy.ops.mesh.primitive_cylinder_add(vertices=40,radius=r,depth=depth,location=loc);o=bpy.context.object
        if axis=='X':o.rotation_euler.y=math.pi/2
        if axis=='Y':o.rotation_euler.x=math.pi/2
        finish(o,name,parent,mat)
        for p in o.data.polygons:p.use_smooth=len(p.vertices)==4
        return o
    def mesh(name,parent,verts,faces,mat):
        me=bpy.data.meshes.new(name);me.from_pydata(verts,[],faces);me.update();o=bpy.data.objects.new(name,me);scene.collection.objects.link(o);return finish(o,name,parent,mat)
    def gear(name,parent,z,r,depth,teeth,mat,used=False):
        n=teeth*4;vertices=[]
        for zz in (z-depth/2,z+depth/2):
            for i in range(n):
                angle=2*math.pi*i/n;rr=r if i%4 in (1,2) else r-.002
                if used and i//4 in (3,4):rr=min(rr,r-.0024)
                vertices.append((rr*math.cos(angle),rr*math.sin(angle),zz))
        faces=[tuple(range(n-1,-1,-1)),tuple(range(n,2*n))]+[(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
        return mesh(name,parent,vertices,faces,mat)
    def tube(name,parent,points,r,mat):
        c=bpy.data.curves.new(name,'CURVE');c.dimensions='3D';c.bevel_depth=r;c.bevel_resolution=1
        s=c.splines.new('POLY');s.points.add(len(points)-1)
        for p,v in zip(s.points,points):p.co=(*v,1)
        o=bpy.data.objects.new(name,c);scene.collection.objects.link(o);return finish(o,name,parent,mat)
    for name in ('old_gearbox','new_gearbox'):
        parent=bodies[name];used=name.startswith('old')
        for suffix in ('_case','_handle','_stripe'):
            obj=bpy.data.objects.get(name+suffix)
            if obj:obj.hide_render=True
        # Mounting plate and four bearing posts replace the colored block.
        box(name+'_bearing_plate',parent,(0,0,-.0525),(.025,.030,.0025),cast)
        gear(name+'_steel_reduction_pinion',parent,-.046,.016,.008,18,steel)
        gear(name+'_nylon_worm_wheel',parent,-.035,.0235,.012,26,worn if used else nylon,used)
        cyl(name+'_bronze_hub',parent,(0,0,-.029),.010,.008,brass)
        for x in (-.0205,.0205):
            for y in (-.0255,.0255):
                cyl(name+f'_cast_mount_{x}_{y}',parent,(x,y,-.039),.0044,.027,cast)
                cyl(name+f'_hex_head_{x}_{y}',parent,(x,y,-.026),.0032,.002,steel)
                box(name+f'_screw_slot_{x}_{y}',parent,(x,y,-.02495),(.0022,.0004,.00006),dark,0)
        # Steel worm engages the nylon wheel tangentially inside the carrier.
        cyl(name+'_worm_core',parent,(0,-.024,-.034),.003,.041,steel,'X')
        pts=[(-.020+.040*i/160,-.024+.004*math.cos(i/160*math.pi*16),-.034+.004*math.sin(i/160*math.pi*16)) for i in range(161)]
        tube(name+'_helical_worm',parent,pts,.0007,steel)
        # A double-flat steel drive spindle, not a rectangular lifting tab.
        # Maximum x/y/z match the existing manufactured grip envelope.
        n=64;outline=[(max(-.009,min(.009,.014*math.cos(i*2*math.pi/n))),.014*math.sin(i*2*math.pi/n)) for i in range(n)]
        vertices=[(x,y,z) for z in (-.006,.019) for x,y in outline]
        faces=[tuple(range(n-1,-1,-1)),tuple(range(n,2*n))]+[(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
        mesh(name+'_double_flat_drive_spindle',parent,vertices,faces,steel)
        mesh(name+'_bronze_bearing_sleeve',parent,[(x,y,z) for z in (-.025,-.006) for x,y in outline],faces,brass)
        box(name+'_square_drive_end',parent,(0,0,.022),(.009,.014,.003),steel,.0002)
        for y in (-.006,0,.006):
            for sign in (-1,1):box(name+f'_spline_{y}_{sign}',parent,(sign*.00902,y,.006),(.00004,.00028,.010),dark,0)
        # Recessed end cap and retaining-ring grooves give the shaft readable scale.
        cyl(name+'_shaft_end_center',parent,(0,0,.02505),.0045,.0001,dark)
        for z in (-.023,-.008,.017):
            tube(name+'_retaining_groove_'+str(z),parent,[(x*.997,y*.997,z) for x,y in outline+[outline[0]]],.00025,dark)
    # Lamination stack, copper windings and end bearings on the fixed motor.
    parent=bodies['world']
    motor=bpy.data.objects.get('drive_motor')
    if motor:motor.hide_render=True
    cyl('Motor laminated core',parent,(-.023,-.104,.186),.0198,.042,cast,'X')
    for x in (-.051,.005):cyl('Motor cast end shield '+str(x),parent,(x,-.104,.186),.020,.004,cast,'X')
    copper=material('Original copper motor windings',(.48,.19,.065),.65,.3)
    for x in (-.047,.001):cyl('Motor copper winding '+str(x),parent,(x,-.104,.186),.019,.006,copper,'X')
    for x in (-.039,-.034,-.029,-.024,-.019,-.014,-.009):cyl('Motor lamination '+str(x),parent,(x,-.104,.186),.0201,.001,steel,'X')
    cyl('Motor end bearing',parent,(.007,-.104,.186),.009,.002,steel,'X')
    # The service fixtures are metal with small identification marks, not blocks
    # whose entire surfaces repeat the toy-like green/orange part colors.
    for obj in scene.objects:
        if obj.type!='MESH':continue
        if obj.name.startswith(('spare_tray','return_tray','receiver_')):
            obj.data.materials.clear();obj.data.materials.append(cast if 'stand' not in obj.name else dark)
    def label(text,loc,color):
        c=bpy.data.curves.new(text,'FONT');c.body=text;c.size=.006;c.align_x='CENTER';c.extrude=0
        o=bpy.data.objects.new('Service label '+text,c);scene.collection.objects.link(o);o.parent=bodies['world'];o.location=loc;o.rotation_euler=(math.pi/2,0,0);c.materials.append(material(text+' ink',color,0,.65))
    label('NEW',(.27,-.1901,.168),(.72,.84,.76))
    label('REMOVED',(.27,-.0201,.168),(.86,.72,.57))
