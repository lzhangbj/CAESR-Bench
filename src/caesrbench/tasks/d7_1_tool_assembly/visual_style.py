"""Blender 4.5.3 workshop presentation; no mechanism or collision edits.

Only sub-0.15 mm inward edge rounding is applied to fixture primitives. Tool
names and storage markings are fixed physical labels, never private answers.
"""

def style(bpy, scene, bodies, cams):
    from mathutils import Matrix
    scene.view_settings.view_transform = 'AgX'
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.10,.13,.16,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .25
    scene.view_settings.exposure = -.8
    for obj in list(scene.objects):
        if obj.type != 'MESH' or obj.name.startswith(('robot_geom_', 'left_', 'right_')):
            continue
        name = obj.name
        for i, material in enumerate(obj.data.materials):
            mat = material.copy(); obj.data.materials[i] = mat
            shader = mat.node_tree.nodes.get('Principled BSDF')
            if not shader: continue
            steel = any(k in name for k in ('shaft', 'ear_', 'eye_', 'guide_', 'rail', 'fulcrum'))
            rubber = 'grip' in name or name == 'support_foot'
            shader.inputs['Metallic'].default_value = .72 if steel else .08
            shader.inputs['Roughness'].default_value = .32 if steel else (.74 if rubber else .43)
            if rubber:shader.inputs['Base Color'].default_value=(.025,.03,.035,1)
            if name == 'workbench':
                shader.inputs['Base Color'].default_value = (.12,.17,.20,1)
                shader.inputs['Roughness'].default_value = .78
        if any(k in name for k in ('arrow','shaft','saddle','lip_')) or obj.children:
            continue
        # Apply local scale to ensure the bevel is specified in metres.
        obj.data.transform(Matrix.Diagonal((*obj.scale, 1)))
        obj.scale = (1,1,1)
        bevel = obj.modifiers.new('Manufactured edge, 0.15 mm maximum', 'BEVEL')
        bevel.width = .00015
        bevel.segments = 3
        bevel.limit_method = 'ANGLE'
    def label(name, text, location, size=.012):
        data=bpy.data.curves.new(name, 'FONT'); data.body=text; data.size=size
        data.extrude=0; data.align_x='CENTER'
        obj=bpy.data.objects.new(name,data);scene.collection.objects.link(obj)
        obj.parent=bodies['world'];obj.location=location
        mat=bpy.data.materials.new(name+'_ink');mat.diffuse_color=(.83,.87,.87,1)
        data.materials.append(mat)
    label('bench_title','SERVICE / 07.1',(0,.435,.0002),.022)
    label('lever_label','LEVER',(-.10,-.315,.0002))
    label('rod_label','PUSHER',(-.32,.055,.0002))
    label('replacement_label','REPLACEMENT',(-.20,.32,.0002))
    label('return_label','REMOVED PART',(.18,.405,.0002))
    label('pin_label','PIN',(.33,.265,.0002))
    # Broad lights reveal clearances without adding objects to the work area.
    for obj in list(scene.objects):
        if obj.type=='LIGHT':bpy.data.objects.remove(obj,do_unlink=True)
    for name,pos,power,size in [('key',(.3,-.8,1.7),130,1.2),('fill',(-1,.2,1.1),85,1.),('rim',(.5,1,1.4),110,.8)]:
        data=bpy.data.lights.new(name,'AREA');data.energy=power;data.shape='DISK';data.size=size
        obj=bpy.data.objects.new(name,data);scene.collection.objects.link(obj);obj.location=pos
        from mathutils import Vector
        obj.rotation_euler=(Vector((0,0,.10))-obj.location).to_track_quat('-Z','Y').to_euler()
