"""Manufactured test-bay display, Blender 4.5.3 / online EEVEE.

Display construction runs once. Physical assets, camera frames and contact envelopes
are simulator-owned. Recesses are shallow; applied bevels stay inside the originals.
"""
from pathlib import Path
import math

ASSETS = Path(__file__).with_name('assets') / 'visual'


def style(bpy, scene, bodies, cams):
    import bmesh
    from mathutils import Vector, Matrix

    def material(name, color, rough=.5, metal=0, color_map=None, rough_map=None):
        m=bpy.data.materials.new('d92_'+name);m.use_nodes=True
        p=m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value=(*color,1)
        p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
        for filename,socket in ((color_map,'Base Color'),(rough_map,'Roughness')):
            if filename:
                t=m.node_tree.nodes.new('ShaderNodeTexImage')
                t.image=bpy.data.images.load(str(ASSETS/filename),check_existing=True)
                if socket=='Roughness':t.image.colorspace_settings.name='Non-Color'
                m.node_tree.links.new(t.outputs['Color'],p.inputs[socket])
        return m

    shell=material('silver_shell',(.48,.52,.55),.29,.48)
    dark=material('graphite_joint_covers',(.025,.031,.035),.35,.08)
    metal=material('machined_alloy',(.38,.42,.45),.24,.82)
    rubber=material('rubber_contact',(.018,.022,.022),.78)
    glass=material('sensor_window',(.008,.016,.022),.16,.16)
    wall=material('powder_coated_panel',(.60,.62,.59),.57,color_map='wall_color.jpg')
    trim=material('folded_steel_trim',(.22,.26,.26),.32,.6)
    seam=material('panel_recess',(.065,.075,.073),.72)
    floor=material('satin_epoxy_floor',(.28,.3,.29),.65,color_map='floor_color.jpg')
    kraft=material('kraft_paper',(.43,.26,.13),.84,color_map='kraft_color.jpg',rough_map='kraft_rough.png')
    tape=material('packing_tape',(.49,.32,.16),.31,rough_map='tape_rough.png')
    # Reuse baked maps for shallow fibre/wrinkle normals, no extra procedural noise.
    for mat,depth in ((kraft,.00012),(tape,.00010)):
        nt=mat.node_tree;tex=next(n for n in nt.nodes if n.type=='TEX_IMAGE' and n.image.colorspace_settings.name=='Non-Color')
        bump=nt.nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.18;bump.inputs['Distance'].default_value=depth
        nt.links.new(tex.outputs['Color'],bump.inputs['Height']);nt.links.new(bump.outputs['Normal'],nt.nodes['Principled BSDF'].inputs['Normal'])
    label=material('shipping_label',(.8,.79,.74),.72,color_map='carton_label.png')
    yellow=material('safety_amber',(.72,.43,.055),.58)
    black=material('safety_charcoal',(.023,.027,.025),.63)
    white=material('paint_white',(.83,.85,.80),.65)
    green=material('goal_paint',(.045,.44,.25),.69)
    red=material('boundary_paint',(.75,.045,.025),.65)

    def assign(o,m):o.data.materials.clear();o.data.materials.append(m)
    def apply_scale(o):
        o.data.transform(Matrix.Diagonal((*o.scale,1)));o.scale=(1,1,1)
    def finish(o,radius=0):
        if radius:
            mod=o.modifiers.new('Manufactured edge radius','BEVEL');mod.width=radius;mod.segments=2
            mod=o.modifiers.new('Weighted planar normals','WEIGHTED_NORMAL');mod.keep_sharp=True
        bpy.context.view_layer.objects.active=o
        for mod in list(o.modifiers):bpy.ops.object.modifier_apply(modifier=mod.name)
    def uv_project(o,scale=1):
        uv=o.data.uv_layers.active or o.data.uv_layers.new()
        for p in o.data.polygons:
            axis=max(range(3),key=lambda a:abs(p.normal[a]));axes=[a for a in range(3) if a!=axis]
            for li in p.loop_indices:
                co=o.data.vertices[o.data.loops[li].vertex_index].co
                uv.data[li].uv=(co[axes[0]]*scale,co[axes[1]]*scale)
    def cube(name,parent,loc,dims,mat,radius=0):
        bpy.ops.mesh.primitive_cube_add(size=1)
        o=bpy.context.object;o.name='d92_'+name;o.parent=parent;o.location=loc;o.scale=dims
        apply_scale(o);assign(o,mat);uv_project(o,2);finish(o,radius);return o
    def quad(name,parent,verts,mat):
        me=bpy.data.meshes.new(name);me.from_pydata(verts,[],[(0,1,2,3)]);me.update()
        o=bpy.data.objects.new('d92_'+name,me);scene.collection.objects.link(o);o.parent=parent;assign(o,mat)
        uv=me.uv_layers.new()
        for li,co in zip(me.polygons[0].loop_indices,((0,0),(1,0),(1,1),(0,1))):uv.data[li].uv=co
        return o

    # Retain the upstream black/silver assignments, including head and foot meshes.
    # STL welding fixes disconnected triangle normals without moving any vertices.
    originals=list(scene.objects)
    for o in originals:
        if o.type!='MESH':continue
        name=o.name;parent=o.parent.name if o.parent else ''
        if name.startswith('robot_geom_'):
            old=o.data.materials[0].node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value
            is_dark=sum(old[:3])/3<.35
            mesh_name=o.data.name.lower()
            mat=dark if is_dark else shell
            if 'head' in mesh_name:mat=glass
            if 'ankle_roll' in parent:mat=rubber
            if 'hand_' in parent:mat=dark if is_dark else metal
            assign(o,mat)
            bm=bmesh.new();bm.from_mesh(o.data)
            bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=1e-7)
            bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces));bm.to_mesh(o.data);bm.free()
            for p in o.data.polygons:p.use_smooth=True
            o.data.set_sharp_from_angle(angle=math.radians(35))
        elif name=='ground':
            apply_scale(o)
            # The MuJoCo ground is an infinite plane; extend only its finite display.
            for v in o.data.vertices:v.co.x*=12.5;v.co.y*=12.5
            assign(o,floor);uv_project(o,.45)
        elif name=='goal_marker':assign(o,green)
        elif name.startswith('boundary_marker_'):assign(o,red)
        elif name.startswith('goal_outline_'):assign(o,white)

    # The upstream head shell has an open facial window. Fill inside its existing
    # convex collision envelope, behind both camera optical centres (x=.065 m).
    if 'torso_link' in bodies:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=1)
        visor=bpy.context.object;visor.name='d92_inset_head_visor';visor.parent=bodies['torso_link']
        visor.location=(.027,0,.387);visor.scale=(.029,.057,.060)
        apply_scale(visor);assign(visor,glass)
        for p in visor.data.polygons:p.use_smooth=True
        for y in (-.032,.032):
            cube('recessed_camera_window',bodies['torso_link'],(.057,y,.39),(.001,.014,.010),glass,.002)

    # Partition structures occupy the original wall envelope. No new ledges extend
    # into the route. Local trim boxes are entirely inside their source wall AABB.
    wall_names=('south_wall','north_wall','east_wall','inner_corner')
    wall_bounds={name:(bpy.data.objects[name].location.copy(),bpy.data.objects[name].dimensions.copy()) for name in wall_names if name in bpy.data.objects}
    for name in wall_names:
        o=bpy.data.objects.get(name)
        if not o:continue
        apply_scale(o);dims=Vector(o.dimensions);assign(o,wall);uv_project(o,1)
        axis=0 if dims.x>dims.y else 1;depth=1-axis
        L=dims[axis];D=dims[depth];H=dims.z
        # Trim perpendicular overlaps at an endpoint. Display boxes then meet
        # without sharing a visible face; the physical collision boxes are unchanged.
        lo,hi=-L/2,L/2
        centre=0.0
        pos,_=wall_bounds[name]
        for other,(other_pos,other_size) in wall_bounds.items():
            if other==name:continue
            other_axis=0 if other_size.x>other_size.y else 1
            # The Y-running wall owns the corner overlap; trim only its X neighbor.
            if other_axis==axis or axis!=0:continue
            cross_lo=max(pos[depth]-D/2,other_pos[depth]-other_size[depth]/2)
            cross_hi=min(pos[depth]+D/2,other_pos[depth]+other_size[depth]/2)
            if cross_hi-cross_lo<1e-5:continue
            a=other_pos[axis]-other_size[axis]/2-pos[axis]
            b=other_pos[axis]+other_size[axis]/2-pos[axis]
            if lo<a<hi and b>=hi-1e-5:hi=a
            elif lo<b<hi and a<=lo+1e-5:lo=b
        L=hi-lo;centre=(lo+hi)/2
        # Main panel, header and plinth occupy disjoint height intervals.
        # No coincident top surfaces; posts stop before both horizontal trims.
        for v in o.data.vertices:
            v.co[depth]*=(D-.002)/D
            # End posts cover the end faces: remove their coplanar panel backing.
            v.co[axis]=(lo+.013) if v.co[axis]<0 else (hi-.013)
            v.co.z=(-H/2+.092) if v.co.z<0 else (H/2-.026)
        finish(o,.0015)
        def part(tag,along,z,width,height,mat):
            loc=[0,0,z];loc[axis]=along+centre
            size=[0,0,height];size[axis]=width;size[depth]=D
            return cube(name+'_'+tag,o,loc,size,mat,.0006)
        part('top_return',0,H/2-.012,L,.024,trim)
        part('kick_plate',0,-H/2+.045,L,.09,trim)
        count=max(1,math.ceil(L/1.05))
        for i in range(count+1):
            x=-L/2+i*L/count
            width=.018 if 0<i<count else .012
            x=max(-L/2+width/2,min(L/2-width/2,x))
            part('joint_'+str(i),x,.033,width,H-.116,trim)

    def face_material(o,mat,axis,positive,dims,offset=(0,0,0)):
        """Paint the existing face; UVs refer to the full source object's bounds."""
        o.data.materials.append(mat);index=len(o.data.materials)-1
        uv=o.data.uv_layers.active or o.data.uv_layers.new()
        axes=[a for a in range(3) if a!=axis]
        for poly in o.data.polygons:
            if poly.normal[axis]*(1 if positive else -1)<.99:continue
            poly.material_index=index
            for li in poly.loop_indices:
                co=o.data.vertices[o.data.loops[li].vertex_index].co
                uv.data[li].uv=tuple((co[a]+offset[a])/dims[a]+.5 for a in axes)

    # Safety bands and face plates are a baked surface, never stacked polygons.
    door_face=material('painted_jamb_face',(.2,.2,.2),.52,.12,color_map='door_face.png')
    for name in ('door_north','door_south'):
        o=bpy.data.objects.get(name)
        if not o:continue
        apply_scale(o);dims=Vector(o.dimensions);assign(o,trim);uv_project(o,2)
        for positive in (False,True):face_material(o,door_face,0,positive,dims)
        finish(o,.002)

    # Tape and label are baked into the carton skin, retaining geometric flaps.
    carton_front=material('carton_front',(.43,.26,.13),.72,color_map='carton_front.png')
    carton_back=material('carton_back',(.43,.26,.13),.72,color_map='carton_back.png')
    carton_top=material('carton_top',(.43,.26,.13),.65,color_map='carton_top.png')
    o=bpy.data.objects.get('load_surface')
    if o:
        apply_scale(o);dims=Vector(o.dimensions);dx,dy,dz=dims
        assign(o,kraft);uv_project(o,3)
        face_material(o,carton_front,0,True,dims)
        face_material(o,carton_back,0,False,dims)
        for v in o.data.vertices:
            if v.co.z>0:v.co.z-=.0015
        finish(o,.0008)
        for sign in (-1,1):
            loc=(0,sign*(dy/4+.0003),dz/2-.0006)
            flap=cube('carton_folded_flap',o,loc,(dx-.001,dy/2-.0012,.0012),kraft)
            uv_project(flap,3);face_material(flap,carton_top,2,True,dims,loc)
            finish(flap,.0003)

    for o in list(scene.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
    # Lighting fixed in the building frame; mirrored only with the physical layout.
    corner=bpy.data.objects.get('inner_corner');sign=1 if not corner or corner.location.y>=0 else -1
    for name,pos,target,power,sx,sy,shadow in [
        ('overhead',(.9,-.1*sign,4.0),(1.3,.4*sign,0),780,3.5,.65,True),
        ('return_bay',(2.5,2.2*sign,3.7),(2.5,2*sign,0),360,2.0,.6,False),
        ('entrance',(-2,-1.6*sign,3),(1,0,.8),220,3.0,2.0,False),
    ]:
        d=bpy.data.lights.new('d92_'+name,'AREA');d.energy=power;d.shape='RECTANGLE';d.size=sx;d.size_y=sy;d.use_shadow=shadow;d.use_shadow_jitter=False
        d.color=(1,.95,.87) if name=='overhead' else (.88,.94,1)
        ob=bpy.data.objects.new(d.name,d);scene.collection.objects.link(ob);ob.location=pos
        ob.rotation_euler=(Vector(target)-ob.location).to_track_quat('-Z','Y').to_euler()
    scene.eevee.shadow_ray_count=1
    scene.world.use_nodes=True;n=scene.world.node_tree.nodes;l=scene.world.node_tree.links
    bg=n.get('Background');bg.inputs['Strength'].default_value=.18
    env=n.new('ShaderNodeTexEnvironment');env.image=bpy.data.images.load(str(ASSETS/'industrial_workshop_foundry_1k.hdr'),check_existing=True)
    l.new(env.outputs['Color'],bg.inputs['Color'])
    # Use the photographed environment for illumination/reflection only: its
    # pictured workshop is not traversable task geometry.
    camera_bg=n.new('ShaderNodeBackground');camera_bg.inputs['Color'].default_value=(.22,.25,.27,1);camera_bg.inputs['Strength'].default_value=.5
    path=n.new('ShaderNodeLightPath');mix=n.new('ShaderNodeMixShader')
    l.new(path.outputs['Is Camera Ray'],mix.inputs[0]);l.new(bg.outputs[0],mix.inputs[1]);l.new(camera_bg.outputs[0],mix.inputs[2]);l.new(mix.outputs[0],n.get('World Output').inputs['Surface'])
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=-.45
    for name,(cam,*_) in cams.items():
        cam.data.clip_start=.05 if name=='review' else .002
        cam.data.clip_end=30
