"""D8.2 visual-only warehouse finish. No physics, no animated shader state."""
def style(bpy,scene,bodies,cams):
    import math
    from mathutils import Vector
    for ob in list(bpy.data.objects):
        if ob.type=='LIGHT':bpy.data.objects.remove(ob,do_unlink=True)
    scene.view_settings.view_transform='AgX'
    scene.view_settings.look='AgX - Medium High Contrast'
    scene.eevee.shadow_ray_count=2
    scene.world.use_nodes=True
    bg=scene.world.node_tree.nodes.get('Background');bg.inputs['Color'].default_value=(.38,.43,.52,1);bg.inputs['Strength'].default_value=.28
    for name,pos,power,size in [('key',(.5,-3,4),500,1.25),('fill',(-2,1,3),110,3),('rim',(2,3,4),180,2)]:
        light=bpy.data.lights.new(name,'AREA');light.energy=power;light.shape='DISK';light.size=size
        light.use_shadow=name=='key'
        ob=bpy.data.objects.new(name,light);scene.collection.objects.link(ob);ob.location=pos
        ob.rotation_euler=(Vector((.3,0,.9))-ob.location).to_track_quat('-Z','Y').to_euler()
    def material(name,color,rough=.5,metal=0):
        mat=bpy.data.materials.new(name);mat.use_nodes=True;p=mat.node_tree.nodes.get('Principled BSDF')
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
        return mat
    paint=material('Rack powder coat',(.075,.145,.155),.45)
    lip=material('Lip worn paint',(.32,.22,.085),.55)
    steel=material('Brushed steel fasteners',(.32,.35,.38),.32,.8)
    shell=material('Robot shell satin',(.54,.56,.57),.32)
    joint=material('Joint dark elastomer',(.023,.029,.035),.74)
    floor=material('Sealed concrete',(.18,.20,.21),.86)
    wall=material('Painted warehouse wall',(.34,.37,.36),.92)
    cardboard=material('Packed corrugated carton',(.40,.235,.105),.88)
    # Tiny deterministic bitmap creates paper/tape/seam detail without shader noise
    # evaluation, external dependencies, displacement, labels or added colliders.
    n=256;img=bpy.data.images.new('Carton packed finish',width=n,height=n,alpha=False)
    img.colorspace_settings.name='Non-Color'
    pixels=[]
    for y in range(n):
        for x in range(n):
            grain=(((x*73+y*151+(x*y)%101)%31)/30-.5)*.018
            tape=abs(x-n//2)<14
            seam=abs(x-n//2)<1
            fold=(x<2 or x>n-3 or y<2 or y>n-3)
            color=(.47,.31,.16) if tape else (.40,.235,.105)
            dark=.70 if seam else (.87 if fold else 1.)
            pixels.extend([max(0,c*dark+grain) for c in color]+[1.])
    img.pixels.foreach_set(pixels);img.update();img.pack()
    nt=cardboard.node_tree;tex=nt.nodes.new('ShaderNodeTexImage');tex.image=img;tex.projection='BOX';tex.projection_blend=.02
    coord=nt.nodes.new('ShaderNodeTexCoord');nt.links.new(coord.outputs['Generated'],tex.inputs['Vector']);nt.links.new(tex.outputs['Color'],nt.nodes['Principled BSDF'].inputs['Base Color'])
    for ob in list(bpy.data.objects):
        if ob.type!='MESH':continue
        if ob.name=='load_surface':mat=cardboard
        elif ob.name=='ground':mat=floor
        elif ob.name=='shelf_front_lip':mat=lip
        elif ob.name.startswith(('shelf_','platform')):mat=paint
        else:
            parent=ob.parent.name if ob.parent else ''
            mat=joint if any(k in parent for k in ('hand_','wrist_','ankle_','elbow')) else shell
            # Preserve hard manufactured corners; smooth only shallow mesh edges.
            if hasattr(ob.data,'set_sharp_from_angle'):ob.data.set_sharp_from_angle(angle=math.radians(35))
            for face in ob.data.polygons:face.use_smooth=True
        ob.data.materials.clear();ob.data.materials.append(mat)
    def box(name,pos,size,mat):
        bpy.ops.mesh.primitive_cube_add(size=1,location=pos);o=bpy.context.object;o.name=name;o.dimensions=size;o.data.materials.append(mat);return o
    # Outside manipulation/reach region; no invisible interactive objects.
    box('Warehouse rear wall',(2.4,0,1.8),(.06,8,3.6),wall)
    box('Warehouse side wall',(0,3,1.8),(4.8,.06,3.6),wall)
    box('Rear skirting',(2.36,0,.065),(.025,8,.13),paint)
    # Flush visual screw heads on the outside of rack posts, away from grasp surfaces.
    for y in (-.39,.39):
        for z in (.36,.94):
            bpy.ops.mesh.primitive_cylinder_add(vertices=8,radius=.006,depth=.001,location=(.765,y,z),rotation=(0,math.pi/2,0))
            bpy.context.object.name='Rack flush fastener';bpy.context.object.data.materials.append(steel)
    for camera,*_ in cams.values():camera.data.clip_start=.002
