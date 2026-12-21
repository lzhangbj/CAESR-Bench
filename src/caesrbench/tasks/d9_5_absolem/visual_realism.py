"""Manufactured robot finish and scanned indoor testing hall, visual only.

Metric collision contours and sensor transforms are owned by MuJoCo. Offline
edge finishing and merged static details avoid per-frame construction/modifiers.
"""
import math
import os
from pathlib import Path
from mathutils import Vector
ASSETS=Path(__file__).with_name('assets')/'realism'

def style(bpy,scene,bodies,cams):
    def mat(name,color,rough=.5,metal=0):
        m=bpy.data.materials.new('realism_'+name);m.use_nodes=True
        p=m.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*color,1);p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
        return m
    def assign(o,m):o.data.materials.clear();o.data.materials.append(m)
    def finish(o,width=.0006):
        bpy.context.view_layer.objects.active=o
        b=o.modifiers.new('Manufactured edge','BEVEL');b.width=width;b.segments=2;b.limit_method='ANGLE'
        bpy.ops.object.modifier_apply(modifier=b.name)
        for p in o.data.polygons:p.use_smooth=True
        o.data.set_sharp_from_angle(angle=math.radians(35))
        n=o.modifiers.new('Weighted manufacturing normals','WEIGHTED_NORMAL');n.keep_sharp=True
        bpy.ops.object.modifier_apply(modifier=n.name)
        return o
    def box(name,loc,half,m,parent=None,edge=.0007):
        bpy.ops.mesh.primitive_cube_add(size=2);o=bpy.context.object;o.name='realism_'+name;o.parent=parent;o.location=loc
        for v in o.data.vertices:
            for j in range(3):v.co[j]*=half[j]
        assign(o,m)
        if edge:finish(o,edge)
        return o
    def cylinder(name,loc,r,depth,m,parent,vertices=24):
        bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=r,depth=depth);o=bpy.context.object;o.name='realism_'+name;o.parent=parent;o.location=loc;o.rotation_euler=(math.pi/2,0,0);assign(o,m);return finish(o,min(.0007,r/12))
    def ring(name,x,y,z,r,inner,depth,m,parent):
        n=32;vs=[(x+rr*math.cos(i*2*math.pi/n),y+yy,z+rr*math.sin(i*2*math.pi/n)) for yy in (-depth/2,depth/2) for rr in (r,inner) for i in range(n)]
        fs=[]
        for i in range(n):
            j=(i+1)%n
            fs.extend([(i,j,2*n+j,2*n+i),(n+i,3*n+i,3*n+j,n+j),(i,n+i,n+j,j),(2*n+i,2*n+j,3*n+j,3*n+i)])
        mesh=bpy.data.meshes.new(name);mesh.from_pydata(vs,[],fs);mesh.update();o=bpy.data.objects.new('realism_'+name,mesh);scene.collection.objects.link(o);o.parent=parent;assign(o,m);return o
    def pbr(prefix,name,scale=1,normal=.3):
        m=mat(name,(.4,.4,.4),.8);n=m.node_tree.nodes;l=m.node_tree.links;p=n['Principled BSDF']
        coord=n.new('ShaderNodeTexCoord');mapping=n.new('ShaderNodeVectorMath');mapping.operation='SCALE';mapping.inputs[3].default_value=scale;l.new(coord.outputs['UV'],mapping.inputs[0])
        for suffix,target in [('color','Base Color'),('rough','Roughness'),('normal','Normal')]:
            t=n.new('ShaderNodeTexImage');t.image=bpy.data.images.load(str(ASSETS/f'{prefix}_{suffix}.jpg'),check_existing=True)
            if suffix!='color':t.image.colorspace_settings.name='Non-Color'
            l.new(mapping.outputs[0],t.inputs['Vector'])
            if suffix=='normal':
                bump=n.new('ShaderNodeNormalMap');bump.inputs['Strength'].default_value=normal;l.new(t.outputs['Color'],bump.inputs['Color']);l.new(bump.outputs[0],p.inputs[target])
            elif suffix=='color':
                mix=n.new('ShaderNodeMixRGB');mix.blend_type='MIX';mix.inputs[0].default_value=.68 if prefix=='floor' else .28;mix.inputs[2].default_value=(.28,.29,.28,1) if prefix=='floor' else (.36,.36,.33,1);l.new(t.outputs['Color'],mix.inputs[1]);l.new(mix.outputs[0],p.inputs[target])
            else:l.new(t.outputs['Color'],p.inputs[target])
        return m
    def metric_uv(o,span=2):
        uv=o.data.uv_layers.active or o.data.uv_layers.new(name='Metric UV')
        for p in o.data.polygons:
            axis=max(range(3),key=lambda k:abs(p.normal[k]));axes=[i for i in range(3) if i!=axis]
            for li in p.loop_indices:
                v=o.data.vertices[o.data.loops[li].vertex_index].co
                uv.data[li].uv=((v[axes[0]]+o.location[axes[0]])/span,(v[axes[1]]+o.location[axes[1]])/span)
    def micro(m,scale,strength,distance):
        n=m.node_tree.nodes;l=m.node_tree.links;t=n.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=scale;t.inputs['Detail'].default_value=1
        c=n.new('ShaderNodeTexCoord');l.new(c.outputs['Object'],t.inputs['Vector']);b=n.new('ShaderNodeBump');b.inputs['Strength'].default_value=strength;b.inputs['Distance'].default_value=distance;l.new(t.outputs['Fac'],b.inputs['Height']);l.new(b.outputs[0],n['Principled BSDF'].inputs['Normal'])
    alloy=mat('satin_machined_alloy',(.32,.36,.39),.30,.88)
    dark=mat('anodized_graphite',(.045,.055,.063),.34,.72)
    recess=mat('recess_and_gasket',(.012,.017,.02),.72)
    steel=mat('fastener_steel',(.38,.41,.44),.25,.95)
    rubber=mat('moulded_rubber',(.022,.026,.029),.82)
    paint=mat('powder_coated_panels',(.46,.34,.12),.39)
    micro(rubber,190,.12,.00012);micro(paint,300,.10,.000035)
    floor=pbr('floor','trowelled_floor',normal=.12);wall=pbr('wall','cast_wall',normal=.32)
    # Materials are assigned by physical construction, not obstacle/checkpoint type.
    original=list(scene.objects)
    for o in original:
        if o.type!='MESH':continue
        if o.name.startswith('wall_'):assign(o,wall);metric_uv(o,2.2)
        elif not o.name.startswith(('visual_','v3_','rc2_detail_')) and o.name!='goal_mark':assign(o,floor);metric_uv(o,2.5)
        if o.name=='rc2_detail_yard':
            # Already a 60 m slab: bake its scale for metric texture density.
            for v in o.data.vertices:
                for j in range(3):v.co[j]*=o.scale[j]
            o.scale=(1,1,1);assign(o,floor);metric_uv(o,3)
        if o.name.startswith('v3_treads_'):assign(o,rubber)
        if o.name.startswith('visual_') and not o.hide_render:
            if any(k in o.name for k in ('holder','battery','mobilicom','jetson','antenna')):assign(o,dark)
            if len(o.data.polygons)==6:
                for v in o.data.vertices:
                    for j in range(3):v.co[j]*=o.scale[j]
                o.scale=(1,1,1);finish(o,.0012)
    cache=ASSETS/'robot_detail.blend'
    if cache.exists() and os.environ.get('D95_BUILD_ROBOT')!='1':
        for o in list(scene.objects):
            if o.type in ('MESH','CURVE') and o.parent and o.parent.name in bodies and o.parent.name!='world' and not o.name.startswith('v3_treads_'):
                o.hide_render=True
        with bpy.data.libraries.load(str(cache),link=False) as (src,dst):dst.objects=list(src.objects)
        for o in dst.objects:
            scene.collection.objects.link(o)
            from mathutils import Matrix
            o.parent=bodies[o['d95_body']]
            values=list(o['d95_local']);o.matrix_local=Matrix([values[i:i+4] for i in range(0,16,4)])
            o.hide_render=False
    else:
        # Imported casing color remains registered to source UVs; coating is dielectric.
        for m in list(bpy.data.materials):
            if m.name.startswith(('d95_rc2_powder','v3_body','v3_top_box')) and m.use_nodes:
                p=m.node_tree.nodes.get('Principled BSDF')
                for link in list(p.inputs['Metallic'].links):m.node_tree.links.remove(link)
                p.inputs['Metallic'].default_value=0;p.inputs['Roughness'].default_value=.36
                p.inputs['Coat Weight'].default_value=.18;p.inputs['Coat Roughness'].default_value=.3
        # Replace flat merged side covers with thick inset plates and recessed hubs.
        geom={};exec(Path(__file__).with_name('visual_belts.py').read_text(),geom)
        for name in geom['BELTS']:
            old=bpy.data.objects.get('v3_static_'+name)
            if old:bpy.data.objects.remove(old,do_unlink=True)
            parent=bodies[name];path,tangent,arc,width=geom['profile'](name);normal=__import__('numpy').column_stack((tangent[:,1],-tangent[:,0]));N=len(path)
            inner=path-.009*normal
            vs=[(x,s*width/2,z) for s in (-1,1) for x,z in inner];fs=[(i,(i+1)%N,(i+1)%N+N,i+N) for i in range(N)]
            me=bpy.data.meshes.new('rubber_band');me.from_pydata(vs,[],fs);o=bpy.data.objects.new('realism_band_'+name,me);scene.collection.objects.link(o);o.parent=parent;assign(o,rubber)
            inset=path-.019*normal
            for side in (-1,1):
                y=side*(width/2-.004);vs=[(x,y+d,z) for d in (-.002,.002) for x,z in inset]
                fs=[tuple(range(N-1,-1,-1)),tuple(range(N,2*N))]+[(i,(i+1)%N,(i+1)%N+N,i+N) for i in range(N)]
                me=bpy.data.meshes.new('plate');me.from_pydata(vs,[],fs);me.update();o=bpy.data.objects.new('realism_sideplate_'+name,me);scene.collection.objects.link(o);o.parent=parent;assign(o,dark);finish(o,.0008)
                centers=[(-.25,.01855,.057),(.25,.01855,.057),(0,.01855,.032)] if name.endswith('track') else [(0,0,.057),(.33 if 'left' in name else -.33,0,.018)]
                for x,z,r in centers:
                    cylinder('bearing_recess',(x,y+side*.0021,z),r,.0004,recess,parent)
                    ring('machined_bearing_rim',x,y+side*.0028,z,r*.88,r*.67,.0012,alloy,parent)
                    cylinder('axle_cap',(x,y+side*.003,z),r*.43,.0015,steel,parent)
                    cylinder('hex_socket',(x,y+side*.00385,z),r*.16,.00015,recess,parent,6)
                    if r>.035:
                        for i in range(5):
                            a=i*2*math.pi/5;cylinder('bearing_bolt',(x+r*.55*math.cos(a),y+side*.003,z+r*.55*math.sin(a)),.0023,.001,steel,parent,6)
                # Small real recess strips add a layered assembly without protrusion.
                sign=1 if 'left' in name or name.endswith('track') else -1
                box('side_service_inset',(sign*.12,y+side*.0024,.018 if name.endswith('track') else 0),(.055,.00035,.014),recess,parent,edge=.001)
                box('side_service_cover',(sign*.12,y+side*.0029,.018 if name.endswith('track') else 0),(.049,.0003,.010),alloy,parent,edge=.0005)
        import runpy
        runpy.run_path(str(Path(__file__).with_name('visual_compact.py')))['build'](bpy,scene,bodies,dict(mat=mat,box=box,cylinder=cylinder,finish=finish,assign=assign))
        # Merge static additions per rigid body. Moving belt meshes remain separate.
        for parent in set(o.parent for o in scene.objects if o.name.startswith('realism_') and o.type=='MESH'):
            parts=[o for o in scene.objects if o.type=='MESH' and o.name.startswith('realism_') and o.parent==parent]
            if len(parts)<2:continue
            bpy.ops.object.select_all(action='DESELECT')
            for o in parts:o.select_set(True)
            bpy.context.view_layer.objects.active=parts[0];bpy.ops.object.join();bpy.context.object.name='realism_assembly_'+(parent.name if parent else 'static')
        bpy.ops.object.select_all(action='DESELECT')
    # Test hall is well beyond task walls; nothing bridges the gap or narrows lanes.
    wall_objects=[o for o in scene.objects if o.name.startswith('wall_')]
    bpy.context.view_layer.update()
    coords=[o.matrix_world@Vector(c) for o in wall_objects for c in o.bound_box]
    xmin=min(v.x for v in coords)-4;xmax=max(v.x for v in coords)+4;ymin=min(v.y for v in coords)-4;ymax=max(v.y for v in coords)+4
    plaster=mat('hall_painted_wall',(.43,.46,.46),.85);column=mat('hall_structure',(.11,.14,.15),.52,.15)
    for name,loc,half in [('back_wall',((xmin+xmax)/2,ymax,2),( (xmax-xmin)/2,.08,2.8)),('end_wall',(xmax,(ymin+ymax)/2,2),(.08,(ymax-ymin)/2,2.8))]:box(name,loc,half,plaster,edge=0)
    for x in range(math.ceil(xmin),math.floor(xmax),3):
        box('hall_column',(x,ymax-.12,2),(.065,.10,2.8),column,edge=0)
        box('wall_base_joint',(x,ymax-.091,-.18),(1.48,.006,.003),column,edge=0)
    # Environment reflections and broad, fixed light sources. No per-case lighting.
    for o in list(scene.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
    world=scene.world;world.use_nodes=True;n=world.node_tree.nodes;l=world.node_tree.links
    env=n.new('ShaderNodeTexEnvironment');env.image=bpy.data.images.load(str(ASSETS/'hall_environment.hdr'),check_existing=True);l.new(env.outputs['Color'],n['Background'].inputs['Color']);n['Background'].inputs['Strength'].default_value=.45
    def area(name,loc,target,energy,size,color,shape='DISK',size_y=None):
        d=bpy.data.lights.new(name,'AREA');d.energy=energy;d.shape=shape;d.size=size;d.color=color;d.use_shadow=(name=='High window')
        if size_y is not None:d.size_y=size_y
        o=bpy.data.objects.new(name,d);scene.collection.objects.link(o);o.location=loc;o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()
    area('High window',(0,-4,6),(3,2,0),2300,3,(.86,.92,1),'RECTANGLE',3)
    area('Ceiling softbox',(5,3,7),(4,2,0),1800,5,(1,.95,.88),'RECTANGLE',3)
    area('Hall bounce',(0,5,4),(2,0,0),800,4,(1,.98,.93))
    scene.eevee.shadow_ray_count=2
    scene.eevee.gtao_quality=1.0
    scene.eevee.gtao_distance=.15
    scene.view_settings.view_transform='AgX';scene.view_settings.exposure=-.2
    scene['d95_visual_revision']='compact-inspection-20261030'
    scene['d95_visual_scope']='custom compact upper body, shared collision outlines, cached details, 1k scanned PBR; EEVEE16'
