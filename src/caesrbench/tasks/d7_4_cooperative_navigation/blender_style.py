"""Industrial warehouse finish. Geometry remains the compiled physical envelope.

Panel seams, vents and surface wear are shaders, not traversable openings.
Text and paint carry only fixed physical labels, never private state.
"""
import math

def style(bpy,scene,bodies,cams):
    scene.view_settings.view_transform='AgX'
    def material(name,color,metal=0,rough=.65,noise=False):
        mat=bpy.data.materials.new(name);mat.use_nodes=True;nodes=mat.node_tree.nodes;links=mat.node_tree.links;p=nodes.get('Principled BSDF')
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        if noise:
            tex=nodes.new('ShaderNodeTexNoise');tex.inputs['Scale'].default_value=65;tex.inputs['Detail'].default_value=2
            bump=nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.05;bump.inputs['Distance'].default_value=.0005
            links.new(tex.outputs['Fac'],bump.inputs['Height']);links.new(bump.outputs['Normal'],p.inputs['Normal'])
        return mat
    def panel_finish(mat,kind):
        nodes=mat.node_tree.nodes;links=mat.node_tree.links;shader=nodes.get('Principled BSDF');color=tuple(shader.inputs['Base Color'].default_value)
        coord=nodes.new('ShaderNodeTexCoord');split=nodes.new('ShaderNodeSeparateXYZ');links.new(coord.outputs['Generated'],split.inputs[0])
        def op(operation,a,b=0):
            node=nodes.new('ShaderNodeMath');node.operation=operation
            for i,v in enumerate((a,b)):
                if hasattr(v,'is_output'):links.new(v,node.inputs[i])
                else:node.inputs[i].default_value=v
            return node.outputs[0]
        z=split.outputs['Z'];x=split.outputs['X'];y=split.outputs['Y']
        geometry=nodes.new('ShaderNodeNewGeometry');transform=nodes.new('ShaderNodeVectorTransform');transform.vector_type='NORMAL';transform.convert_from='WORLD';transform.convert_to='OBJECT';links.new(geometry.outputs['Normal'],transform.inputs[0]);normal=nodes.new('ShaderNodeSeparateXYZ');links.new(transform.outputs[0],normal.inputs[0]);face_x=op('GREATER_THAN',op('ABSOLUTE',normal.outputs['X']),.5)
        across=op('ADD',op('MULTIPLY',x,op('SUBTRACT',1,face_x)),op('MULTIPLY',y,face_x))
        if kind=='cabinet':
            line=op('LESS_THAN',op('PINGPONG',z,.25),.006)
            # Painted frame and recessed panel divisions, no visual openings.
            edge=op('PINGPONG',across,.5)
            mask=op('MAXIMUM',line,op('LESS_THAN',edge,.025))
        else:
            band=op('MULTIPLY',op('GREATER_THAN',z,.12),op('LESS_THAN',z,.20))
            edge=op('PINGPONG',across,.5)
            mask=op('MAXIMUM',band,op('LESS_THAN',edge,.025))
        mix=nodes.new('ShaderNodeMixRGB');mix.inputs[1].default_value=color;mix.inputs[2].default_value=(.055,.065,.07,1);links.new(mask,mix.inputs[0]);links.new(mix.outputs[0],shader.inputs['Base Color'])
    concrete=material('warm mineral wall',(.62,.65,.63),noise=True)
    rubber=material('matte dark polymer',(.025,.035,.04),rough=.85)
    metal=material('satin stainless handles',(.32,.38,.40),.72,.28)
    white=material('robot enamel',(.72,.76,.75),.15,.35)
    ink=material('lettering',(.025,.04,.05),rough=.8)
    def assign(o,mat):o.data.materials.clear();o.data.materials.append(mat)
    def text(body,words,position,size=.18,rotation=(0,0,0),mat=ink):
        curve=bpy.data.curves.new('physical_label_'+words,'FONT');curve.body=words;curve.align_x='CENTER';curve.align_y='CENTER';curve.size=size
        obj=bpy.data.objects.new('physical_label_'+words,curve);scene.collection.objects.link(obj);obj.parent=body;obj.location=position;obj.rotation_euler=rotation;obj.data.materials.append(mat)
    for o in list(bpy.data.objects):
        if o.type!='MESH':continue
        name=o.name
        if name.startswith('wall_'):assign(o,concrete)
        elif name.startswith('shelf_'):
            mat=material('sealed storage cabinet '+name,(.20,.26,.28),.35,.48,True);panel_finish(mat,'cabinet');assign(o,mat)
            # Shallow bevel is strictly inside the collision box.
            bpy.context.view_layer.objects.active=o;o.select_set(True);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.select_set(False)
            mod=o.modifiers.new('manufactured edge radius','BEVEL');mod.width=.008;mod.segments=3
        elif 'handle' in name or 'upright' in name:
            assign(o,metal)
            if 'upright' in name:
                bpy.context.view_layer.objects.active=o;o.select_set(True);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.select_set(False)
                mod=o.modifiers.new('post edge radius','BEVEL');mod.width=.004;mod.segments=3
        elif name.startswith(('r0/','r1/')):
            assign(o,rubber if any(s in name for s in ('wheel','bellows','finger')) else white)
        elif name.startswith('floor_zone_') or name in ('floor','alcove_floor'):
            rgba=o.data.materials[0].node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value
            assign(o,material('epoxy '+name,tuple(float(v)*.8 for v in rgba[:3]),rough=.75,noise=True))
        elif 'device_box' in name:
            rgba=o.data.materials[0].node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value
            mat=material('powder coat '+name,tuple(rgba[:3]),.2,.5,True);panel_finish(mat,'case');assign(o,mat)
            bpy.context.view_layer.objects.active=o;o.select_set(True);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.select_set(False)
            mod=o.modifiers.new('case edge radius','BEVEL');mod.width=.006;mod.segments=3
        if name.startswith('label_'):
            words=name.rsplit('_',1)[-1];pos=list(o.location);pos[2]+=.0025;text(o.parent,words,pos,.17)
    if bpy.data.objects.get('loading_extension_floor'):
        # Static floor paint only. Derive the valid inner edges from the compiled
        # goal marks; do not read object poses, predicates or evaluation results.
        dark_paint=material('dock boundary dark backing',(.012,.018,.022),rough=.9)
        light_paint=material('dock boundary light paint',(.95,.95,.88),rough=.9)
        def paint_polygon(name,points,z,mat):
            mesh=bpy.data.meshes.new(name)
            mesh.from_pydata([(x,y,z) for x,y in points],[],[list(range(len(points)))])
            mesh.update();obj=bpy.data.objects.new(name,mesh)
            scene.collection.objects.link(obj);assign(obj,mat)
        def paint_strip(name,x0,y0,x1,y1,z,mat):
            paint_polygon(name,[(x0,y0),(x1,y0),(x1,y1),(x0,y1)],z,mat)
        for ident in ('T1','T2','T3'):
            marks=[bpy.data.objects.get('goal_'+ident+str(i)) for i in range(4)]
            if not all(marks):continue
            bottom,top,left,right=marks
            x0=left.location.x+left.dimensions.x/2
            x1=right.location.x-right.dimensions.x/2
            y0=bottom.location.y+bottom.dimensions.y/2
            y1=top.location.y-top.dimensions.y/2
            for mark in marks:mark.hide_render=True
            # Both layers extend OUTSIDE the valid region. The light inner edge
            # is exactly the judge boundary, including at corners.
            for label,width,z,mat in [('back',.05,.014,dark_paint),('line',.035,.015,light_paint)]:
                for side,rect in enumerate([(x0-width,y0-width,x1+width,y0),(x0-width,y1,x1+width,y1+width),(x0-width,y0,x0,y1),(x1,y0,x1+width,y1)]):
                    paint_strip('dock_paint_'+ident+'_'+label+str(side),*rect,z,mat)
            # Small fixed arrows explicitly indicate the inside of each region.
            for side,(origin,tangent,normal,length) in enumerate([
                ((x0,y0),(1,0),(0,1),x1-x0),((x0,y1),(1,0),(0,-1),x1-x0),
                ((x0,y0),(0,1),(1,0),y1-y0),((x1,y0),(0,1),(-1,0),y1-y0)]):
                count=max(2,round(length/.7))
                for k in range(count):
                    along=(k+.5)*length/count
                    def point(u,v):return (origin[0]+tangent[0]*(along+u)+normal[0]*v,origin[1]+tangent[1]*(along+u)+normal[1]*v)
                    for label,coords,z,mat in [('back',[(-.055,.055),(.055,.055),(0,.21)],.014,dark_paint),('light',[(-.034,.075),(.034,.075),(0,.175)],.015,light_paint)]:
                        paint_polygon('dock_arrow_'+ident+'_'+str(side)+'_'+str(k)+label,[point(u,v) for u,v in coords],z,mat)
        # Keep the visible zone fills consistent with the enlarged loading room.
        zone=bpy.data.objects.get('floor_zone_D')
        zone.location.x=12.55;zone.location.y=2.15;zone.dimensions.x=4.9;zone.dimensions.y=6.7
        zone=bpy.data.objects.get('floor_zone_B')
        zone.location.y=7.8;zone.dimensions.y=4.2
        bpy.data.objects['loading_extension_floor'].hide_render=True

    # Physical wall paint: identity and dock names, never coordinates or route advice.
    if bpy.data.objects.get('loading_extension_floor'):
        room_names=[('A','WEST BAY',0,0),('S','SOUTH HALL',1,0),('D','LOADING',2,0),('C','COMPACT STORE',0,1),('J','JUNCTION',1,1),('B','EAST HALL',2,1),('L','LONG STORE',0,2),('N','NORTH HALL',1,2),('W','WIDE STORE',2,2)]
        paint=material('high contrast sign letters',(.98,.95,.8),rough=.8)
        for ident,title,c,r in room_names:
            label_y=r*5+.45+(.6 if ident=='B' else 0.)
            # The east wall is solid at this position, including partition openings.
            text(None,ident+'\n'+title.replace(' ','\n'),(c*5+(4.995 if c==2 else 4.895),label_y,1.55),.16,(math.pi/2,0,-math.pi/2),ink)
            # Repeated on the floor for close approach, beyond equipment occlusion.
            text(None,ident+' / '+title,(c*5+2.5,label_y,.016),.22,mat=paint)
        text(None,'D\nLOADING',(9.895,.4,1.55),.16,(math.pi/2,0,-math.pi/2),ink)
        text(None,'LOADING',(14.995,2.5,2.20),.38,(math.pi/2,0,-math.pi/2),ink)
        for ident,y in [('T1',.5),('T2',2.5),('T3',4.5)]:
            text(None,ident+' DOCK',(14.995,y,1.2),.24,(math.pi/2,0,-math.pi/2),ink)
            text(None,ident+' DOCK',(11.25,y,.016),.20,mat=paint)

    # Front and rear physical equipment identity plates, visible at head height.
    for key,body in bodies.items():
        if key.endswith('/cart'):
            ident=key.split('/')[0];case=bpy.data.objects.get(ident+'/device_box')
            if case:
                hx=case.dimensions.x/2
                text(body,ident,(-hx-.0005,0,.29),.16,(math.pi/2,0,-math.pi/2))
                text(body,ident,(hx+.0005,0,.29),.16,(math.pi/2,0,math.pi/2))
    # Supplier artwork follows the same link frames. Collision proxies stay private physics geometry.
    import os,json
    from pathlib import Path
    folder=Path(os.environ['D74_VISUAL_DIRECTORY'])
    if os.environ.get('D74_REVIEW')=='1':
        for name in ('ceiling','alcove_ceiling','loading_extension_ceiling'):
            if bpy.data.objects.get(name):bpy.data.objects[name].hide_render=True
    for record in json.loads((folder/'visuals.json').read_text())['records']:
        before=set(bpy.data.objects);bpy.ops.wm.obj_import(filepath=str(folder/record['file']),forward_axis='Y',up_axis='Z')
        imported=[o for o in bpy.data.objects if o not in before and o.type=='MESH']
        for i in range(2):
            parent=bodies.get(f'r{i}/'+record['link'])
            if parent is None:continue
            for child in list(parent.children):
                if child.type=='MESH':child.hide_render=True
            for original in imported:
                obj=original.copy();obj.data=original.data;scene.collection.objects.link(obj);obj.name=f'r{i}/official_'+record['link'];obj.parent=parent;obj.location=record['xyz'];obj.rotation_euler=record['rpy']
        for original in imported:bpy.data.objects.remove(original,do_unlink=True)
    for obj in list(bpy.data.objects):
        if obj.type=='LIGHT':bpy.data.objects.remove(obj,do_unlink=True)
    for x in (2.5,7.5,12.5):
        for y in (2.5,7.5,12.5):
            data=bpy.data.lights.new('ceiling softbox','AREA');data.energy=160;data.shape='RECTANGLE';data.size=2.5;data.size_y=1.2
            obj=bpy.data.objects.new('ceiling softbox',data);scene.collection.objects.link(obj);obj.location=(x,y,2.95)
    data=bpy.data.lights.new('alcove light','AREA');data.energy=90;data.size=1.5;obj=bpy.data.objects.new('alcove light',data);scene.collection.objects.link(obj);obj.location=(7.5,16,2.95)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.12
    for cam,*_ in cams.values():cam.data.clip_start=.005
    warehouse_finish(bpy,scene,bodies)
    cargo_finish(bpy,scene,bodies)
    manufactured_finish(bpy,scene,bodies)
    realism_finish(bpy,scene,bodies)
    # Flush the added static paint and font geometry before the bridge captures
    # the scene. Without this update some floor labels disappear on first render.
    bpy.context.view_layer.update()

def warehouse_finish(bpy,scene,bodies):
    """V5: shared baked surfaces and low-poly trim; collision model is untouched."""
    import os
    from pathlib import Path
    from mathutils import Vector
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.update()
    folder=Path(os.environ['D74_SURFACE_DIRECTORY'])
    def mat(name,color,metal=0,rough=.65,texture=None):
        m=bpy.data.materials.new('warehouse_v5_'+name);m.use_nodes=True;p=m.node_tree.nodes.get('Principled BSDF')
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        if texture:
            t=m.node_tree.nodes.new('ShaderNodeTexImage');t.image=bpy.data.images.load(str(folder/(texture+'.png')),check_existing=True)
            m.node_tree.links.new(t.outputs['Color'],p.inputs['Base Color'])
        return m
    wall=mat('wall',(.65,.67,.62),texture='wall')
    floor=mat('floor',(.4,.42,.4),rough=.86,texture='floor')
    cabinet=mat('closed steel stores',(.3,.4,.4),.25,.48,'cabinet')
    trim=mat('painted steel frames',(.13,.18,.18),.45,.42)
    aluminum=mat('brushed hardware',(.36,.4,.4),.75,.32)
    stanchion=mat('legacy fixture steel',(.2,.25,.22),.5,.42)
    grip=mat('grip rubber',(.028,.038,.038),rough=.8)
    lens=mat('luminaire diffuser',(.85,.85,.73),rough=.5)
    lens.node_tree.nodes['Principled BSDF'].inputs['Emission Color'].default_value=(.8,.82,.72,1)
    lens.node_tree.nodes['Principled BSDF'].inputs['Emission Strength'].default_value=.6
    # Cargo finish replaces these materials before the first frame; do not load
    # the eight retired equipment-panel images into Blender.
    placeholder=mat('cargo base',(.3,.3,.3),.1,.6)
    equipment={key:(placeholder,placeholder) for key in ('compact','long','wide','blocker')}
    def assign(o,materials):o.data.materials.clear();[o.data.materials.append(m) for m in materials]
    def uv(o,mode='box'):
        layer=o.data.uv_layers.active or o.data.uv_layers.new(name='Manufactured surfaces')
        xyz=[v.co for v in o.data.vertices];mins=[min(v[i] for v in xyz) for i in range(3)];maxs=[max(v[i] for v in xyz) for i in range(3)]
        for p in o.data.polygons:
            axis=max(range(3),key=lambda i:abs(p.normal[i]));u,v=((0,1) if axis==2 else ((1,2) if axis==0 else (0,2)))
            if mode=='equipment':p.material_index=1 if axis==2 else 0
            for li in p.loop_indices:
                co=o.data.vertices[o.data.loops[li].vertex_index].co
                if mode=='floor':
                    point=o.matrix_world@co;value=(point.x/4,point.y/4)
                elif mode=='wall' and axis!=2:
                    value=(co[u]*o.scale[u]/2,(co.z*o.scale.z+o.location.z)/2.7)
                else:value=((co[u]-mins[u])/max(1e-6,maxs[u]-mins[u]),(co[v]-mins[v])/max(1e-6,maxs[v]-mins[v]))
                if mode not in ('floor','wall') and ((axis==0 and p.normal.x<0) or (axis==1 and p.normal.y>0)):
                    value=(1-value[0],value[1])
                layer.data[li].uv=value
    # Batch all purely architectural trim by material: only three new draw objects.
    buckets={}
    def box(center,half,material):
        verts,faces=buckets.setdefault(material,([],[]));n=len(verts)
        verts.extend([(center[0]+i*half[0],center[1]+j*half[1],center[2]+k*half[2]) for i,j,k in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]])
        faces.extend([tuple(n+i for i in f) for f in [(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)]])
    for o in list(bpy.data.objects):
        if o.type!='MESH' or o.name.startswith(('r0/','r1/')):continue
        name=o.name
        if name.startswith('label_room_'):
            o.hide_render=True
        if name.startswith('wall_'):
            assign(o,[wall]);uv(o,'wall')
            # V11: architectural_shell_finish partitions this surface into wall,
            # folded reveal and paint. Do not layer closed trim boxes over it.
        elif name.startswith('floor_zone_') or name in ('floor','alcove_floor'):
            assign(o,[floor]);uv(o,'floor')
        elif name.startswith('shelf_'):
            assign(o,[cabinet]);uv(o)
        elif name.endswith('/device_box'):
            ident=name.split('/')[0];kind={'T1':'compact','T2':'long','T3':'wide'}.get(ident,'blocker')
            assign(o,equipment[kind]);uv(o,'equipment')
        elif '/handle_' in name or '/upright_' in name:
            if '/upright_' in name:
                assign(o,[stanchion]);uv(o)
            else:assign(o,[grip if '/handle_' in name and not any(s in name for s in ('mount','cap')) else aluminum])
            if len(o.data.vertices)==8:
                bpy.context.view_layer.objects.active=o;o.select_set(True);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.select_set(False)
                if not o.modifiers:
                    mod=o.modifiers.new('machined edge chamfer','BEVEL');mod.width=.002 if 'cap' in name else .001;mod.segments=2
        # Apply bevels once at initialization, not every dynamic frame.
        for mod in list(o.modifiers):
            if mod.type=='BEVEL':
                bpy.context.view_layer.objects.active=o
                bpy.ops.object.modifier_apply(modifier=mod.name)
    # Luminaire housings and electrical runs occupy the existing ceiling solid.
    # They are intentionally hidden with the roof in maintainer overhead reviews.
    if os.environ.get('D74_REVIEW')!='1':
        for x in (2.5,7.5,12.5):
            for y in (2.5,7.5,12.5):
                box((x,y,3.015),(1.05,.17,.015),trim)
                box((x,y,2.9995),(.98,.135,.0005),lens)
            box((x,7.5,3.01),(.035,7.4,.01),aluminum)
    for material,(verts,faces) in buckets.items():
        mesh=bpy.data.meshes.new(material.name);mesh.from_pydata(verts,[],faces);mesh.update()
        obj=bpy.data.objects.new(material.name,mesh);scene.collection.objects.link(obj);mesh.materials.append(material)
    # Standard industrial stencil labels remain legible; no state-dependent effects.
    for o in bpy.data.objects:
        if o.type=='FONT' and (' / ' in o.data.body):o.data.size*=.8
        if o.type=='FONT' and o.name in ['physical_label_'+v for v in 'ASDCJBLNW']:o.hide_render=True
        # Legacy entrance D/LOADING duplicated SOUTH HALL at the same wall point.
        if o.type=='FONT' and o.data.body=='D\nLOADING' and o.location.x<10:o.hide_render=True
    bpy.context.view_layer.update()


def cargo_finish(bpy,scene,bodies):
    """V7: direct-mounted natural case hardware; shallow fittings follow the case collision box.

    Reference construction: Faisst Cargo Air and JV CASE cable cases. No brand
    mesh/photo assets, no new lights, texture nodes or subdivision per frame.
    Physical pulling hardware comes directly from the updated MuJoCo geoms.
    """
    import os
    from pathlib import Path
    from mathutils import Vector
    folder=Path(os.environ['D74_SURFACE_DIRECTORY'])
    def material(name,color,metal=0,rough=.55,texture=None):
        m=bpy.data.materials.new('cargo_v6_'+name);m.use_nodes=True;p=m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        if texture:
            t=m.node_tree.nodes.new('ShaderNodeTexImage');t.image=bpy.data.images.load(str(folder/(texture+'.png')),check_existing=True);m.node_tree.links.new(t.outputs['Color'],p.inputs['Base Color'])
        return m
    silver=material('extruded aluminum',(.52,.56,.57),.8,.30)
    steel=material('galvanized hardware',(.36,.40,.42),.8,.32)
    dark=material('lid gasket and grip',(.014,.018,.02),0,.85)
    birch=material('birch plywood',(.5,.35,.18),texture='cargo_birch')
    black=material('black phenolic plywood',(.03,.04,.04),rough=.57,texture='cargo_black')
    blue=material('blue laminated plywood',(.04,.12,.22),rough=.5,texture='cargo_blue')
    paper=material('shipping label',(.8,.8,.7),texture='cargo_label')
    # Reuse existing image samples for subtle grain roughness and micro relief.
    # No extra image assets, displacement, subdivision or animated modifiers.
    for mat,lo,hi in ((birch,.38,.56),(black,.56,.64),(blue,.44,.54)):
        nodes=mat.node_tree.nodes;links=mat.node_tree.links
        tex=next(n for n in nodes if n.type=='TEX_IMAGE')
        ramp=nodes.new('ShaderNodeMapRange');ramp.inputs['To Min'].default_value=lo;ramp.inputs['To Max'].default_value=hi
        links.new(tex.outputs['Color'],ramp.inputs['Value']);links.new(ramp.outputs['Result'],nodes['Principled BSDF'].inputs['Roughness'])
        if mat==birch:
            bump=nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.06;bump.inputs['Distance'].default_value=.00010
            links.new(tex.outputs['Color'],bump.inputs['Height']);links.new(bump.outputs['Normal'],nodes['Principled BSDF'].inputs['Normal'])
    # V10: brushed aluminum has broader, less sparkling subpixel highlights.
    silver.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.36
    base_edge=silver.copy();base_edge.name='exact base perimeter'
    for key,body in bodies.items():
        if not key.endswith('/cart'):continue
        ident=key.split('/')[0];case=bpy.data.objects.get(ident+'/device_box')
        if case is None:continue
        hx,hy,hz=[float(v)/2 for v in case.dimensions];height=2*hz
        surface={'T1':birch,'T2':black,'T3':blue}.get(ident,birch)
        case.data.materials.clear();case.data.materials.append(surface)
        for poly in case.data.polygons:poly.material_index=0
        # Batch fittings by material per moving body; all follow its rigid transform.
        buckets={};smooth_polys={}
        def box(c,h,mat):
            vs,fs=buckets.setdefault(mat,([],[]));n=len(vs)
            vs.extend([(c[0]+i*h[0],c[1]+j*h[1],c[2]+k*h[2]) for i,j,k in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]])
            fs.extend([tuple(n+i for i in f) for f in [(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)]])
        def plate(center,u,v,outline,thickness,mat):
            # Pressed sheet metal: one outline, not a stack of cuboids.
            center=Vector(center);u=Vector(u);v=Vector(v);normal=u.cross(v).normalized()
            vs,fs=buckets.setdefault(mat,([],[]));n=len(vs);count=len(outline)
            for sign in (-1,1):
                vs.extend([tuple(center+a*u+b*v+sign*thickness/2*normal) for a,b in outline])
            fs.append(tuple(n+k for k in reversed(range(count))))
            fs.append(tuple(n+count+k for k in range(count)))
            fs.extend([(n+k,n+(k+1)%count,n+count+(k+1)%count,n+count+k) for k in range(count)])
        def round_rect(a,b,r):
            return [(cx+r*math.cos(t),cy+r*math.sin(t))
                    for cx,cy,start in [(a-r,b-r,0),(-a+r,b-r,90),(-a+r,-b+r,180),(a-r,-b+r,270)]
                    for t in [math.radians(start+q*30) for q in range(4)]]
        def oval(a,b):return [(a*math.cos(k*math.pi/6),b*math.sin(k*math.pi/6)) for k in range(12)]
        def tube(points,radius=.009):
            # Continuous visual sweep along the same bent contact centerline.
            vs,fs=buckets.setdefault(steel,([],[]));n=len(vs);points=list(map(Vector,points));rings=12
            for k,p in enumerate(points):
                tangent=(points[min(k+1,len(points)-1)]-points[max(k-1,0)]).normalized()
                a=Vector((0,0,1));b=tangent.cross(a).normalized()
                vs.extend([tuple(p+radius*(math.cos(j*2*math.pi/rings)*a+math.sin(j*2*math.pi/rings)*b)) for j in range(rings)])
            first_face=len(fs)
            for k in range(len(points)-1):
                fs.extend([(n+k*rings+j,n+k*rings+(j+1)%rings,n+(k+1)*rings+(j+1)%rings,n+(k+1)*rings+j) for j in range(rings)])
            smooth_polys.setdefault(steel,set()).update(range(first_face,len(fs)))
            fs.append(tuple(n+j for j in reversed(range(rings))))
            fs.append(tuple(n+(len(points)-1)*rings+j for j in range(rings)))
        def dot(x,y,z,axis):
            # Eight-sided rivet heads, <= 1.2 mm above the collision surface.
            vs,fs=buckets.setdefault(steel,([],[]));n=len(vs);r=.0032
            for k in range(8):
                a=2*math.pi*k/8;v=[x,y,z];v[(axis+1)%3]+=r*math.cos(a);v[(axis+2)%3]+=r*math.sin(a);vs.append(tuple(v))
            fs.append(tuple(n+k for k in range(8)))
        def corner_angle(sx,sy,z,halfheight,width,mat,offset=.001):
            # One folded L profile, with a continuous outside corner.
            vs,fs=buckets.setdefault(mat,([],[]));n=len(vs)
            outline=[(0,0),(-width,0),(-width,-.002),(-.002,-.002),(-.002,-width),(0,-width)]
            for dz in (-halfheight,halfheight):
                vs.extend([(sx*(hx+offset+x),sy*(hy+offset+y),z+dz) for x,y in outline])
            faces=[tuple(reversed(range(6))),tuple(range(6,12))]+[(k,(k+1)%6,(k+1)%6+6,k+6) for k in range(6)]
            if sx*sy<0:faces=[tuple(reversed(f)) for f in faces]
            fs.extend([tuple(n+k for k in f) for f in faces])
        # Real lid split at 80% height; metal channels above and below its gasket.
        split=height-.11
        for z,w,mat in [(height-.016,.016,silver),(split,.002,dark),(split-.012,.009,silver),(split+.012,.009,silver)]:
            for sy in (-1,1):box((0,sy*(hy-.001),z),(hx-.028,.002,w),mat)
            for sx in (-1,1):box((sx*(hx-.001),0,z),(.002,hy-.028,w),mat)
        # V12 base: a continuous exact rectangular rim at the scoring footprint.
        # It stays within the existing collision box and replaces the overhanging
        # bottom trim. Upper ornaments/handles are not the base boundary.
        for sy in (-1,1):box((0,sy*(hy-.002),.018),(hx,.002,.014),base_edge)
        for sx in (-1,1):box((sx*(hx-.002),0,.018),(.002,hy-.004,.014),base_edge)
        for sx in (-1,1):
            for sy in (-1,1):
                # Lid and body have separate extrusions, preserving the lid seam.
                for z0,z1 in ((.002,split-.003),(split+.003,height-.002)):
                    corner_angle(sx,sy,(z0+z1)/2,(z1-z0)/2,.028,silver,offset=-.002 if z0<.1 else .001)
                # Thin stamped guards; rounded outlines replace blocky corner pads.
                for z in (.029,height-.029):
                    corner_angle(sx,sy,z,.027,.054,silver,offset=-.002 if z<.1 else .0018)
                    # V10: outer faces must not coincide with the plywood lid/base.
                    plate((sx*(hx-.027),sy*(hy-.027),-.0006 if z<.1 else height+.0006),(1,0,0),(0,1,0),round_rect(.027,.027,.009),.0012,steel)
                    dot(sx*(hx+(-.001 if z<.1 else .0012)),sy*(hy-.043),z,0);dot(sx*(hx-.043),sy*(hy+(-.001 if z<.1 else .0012)),z,1)
        # Riveted edge extrusions with physically scaled fastener spacing.
        for sy in (-1,1):
            for x in [float(v) for v in __import__('numpy').linspace(-hx+.075,hx-.075,max(2,round(hx*2/.18)))]:
                for z in (.017,height-.017,split-.012):dot(x,sy*(hy+(-.001 if z<.1 else .0012)),z,1)
        for sx in (-1,1):
            for y in [float(v) for v in __import__('numpy').linspace(-hy+.075,hy-.075,max(2,round(hy*2/.18)))]:
                for z in (.017,height-.017,split-.012):dot(sx*(hx+(-.001 if z<.1 else .0012)),y,z,0)
        # A shallow rounded dish and butterfly-shaped stamped lever.
        for sx in (-1,1):
            for y in ((-.5*hy,.5*hy) if hy>.5 else (0.,)):
                plate((sx*(hx+.0005),y,split),(0,1,0),(0,0,1),round_rect(.032,.038,.010),.0015,steel)
                plate((sx*(hx+.0014),y,split),(0,1,0),(0,0,1),round_rect(.023,.029,.007),.0003,dark)
                wing=[(-.022,-.005),(-.022,.005),(-.012,.011),(0,.004),(.012,.011),(.022,.005),(.022,-.005),(.012,-.011),(0,-.004),(-.012,-.011)]
                plate((sx*(hx+.0022),y,split),(0,1,0),(0,0,1),list(reversed(wing)),.0014,silver)
                for dy in (-.023,.023):
                    for dz in (-.029,.029):dot(sx*(hx+.0015),y+dy,split+dz,0)
        # All cases use direct-mounted horizontal pulls. The only mounting
        # furniture is a 1.5 mm oval ferrule at each tube end, flush to the wall.
        for obj in list(body.children):
            if obj.type!='MESH' or not obj.name.startswith(ident+'/handle_'):continue
            if '/handle_mount_' in obj.name:
                obj.hide_render=True
                # Capsule end caps are separate child meshes in the bridge.
                # Hide those too; only the continuous authored tube is visible.
                for child in obj.children_recursive:child.hide_render=True
                continue
            if not obj.name.rsplit('/',1)[-1].removeprefix('handle_').isdigit():continue
            # Rebuild the sleeve before rounding; a second bevel on the already
            # chamfered collision export would clamp to its old tiny chamfer.
            mesh=bpy.data.meshes.new(ident+' rounded polymer grip')
            mesh.from_pydata([(x*.012,y*.05,z*.02) for x,y,z in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]],[],[(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)])
            mesh.update();obj.data=mesh;obj.data.materials.append(dark)
            bpy.context.view_layer.objects.active=obj
            mod=obj.modifiers.new('moulded grip edge radius','BEVEL');mod.width=.01;mod.segments=5
            bpy.ops.object.modifier_apply(modifier=mod.name)
            gx,gy,z=obj.location
            if abs(gx)>hx:
                sign=1 if gx>0 else -1;depth=hx;lateral=gy;axis=0
                def place(x,y,z):return (sign*(-x),y,z)
            else:
                sign=1 if gy>0 else -1;depth=hy;lateral=gx;axis=1
                def place(x,y,z):return (y,sign*(-x),z)
            for side in (-1,1):
                path=[(-depth+.006,lateral+side*.065,z),(-depth-.085,lateral+side*.065,z)]
                for k in range(1,5):
                    angle=math.pi/2+math.pi/2*k/4
                    path.append((-depth-.085+.015*math.cos(angle),lateral+side*(.05+.015*math.sin(angle)),z))
                tube([place(*point) for point in path])
                center=place(-depth-.0005,lateral+side*.065,z)
                plate(center,(0,1,0) if axis==0 else (1,0,0),(0,0,1),oval(.017,.014),.0015,silver)
        for mat,(vs,fs) in buckets.items():
            mesh=bpy.data.meshes.new(ident+' '+mat.name);mesh.from_pydata(vs,[],fs);mesh.materials.append(mat);mesh.update()
            obj=bpy.data.objects.new(mesh.name,mesh);scene.collection.objects.link(obj);obj.parent=body
            for index in smooth_polys.get(mat,()):mesh.polygons[index].use_smooth=True
            if mat==silver:
                bpy.context.view_layer.objects.active=obj
                mod=obj.modifiers.new('Folded sheet edge radius','BEVEL');mod.width=.0005;mod.segments=2
                bpy.ops.object.modifier_apply(modifier=mod.name)
                mod=obj.modifiers.new('Extrusion face normals','WEIGHTED_NORMAL');mod.keep_sharp=True
                bpy.ops.object.modifier_apply(modifier=mod.name)
            # Rounded profiles are authored directly; no per-frame subdivision.
        # One small paper waybill; no giant text covering the box lid.
        mesh=bpy.data.meshes.new(ident+' waybill');x=-hx*.32;y=hy*.30;z=height+.0015
        mesh.from_pydata([(x-.09,y-.045,z),(x+.09,y-.045,z),(x+.09,y+.045,z),(x-.09,y+.045,z)],[],[(0,1,2,3)]);mesh.materials.append(paper);mesh.update();uv=mesh.uv_layers.new()
        for item,value in zip(uv.data,[(0,0),(1,0),(1,1),(0,1)]):item.uv=value
        obj=bpy.data.objects.new(ident+' waybill',mesh);scene.collection.objects.link(obj);obj.parent=body
        for obj in list(body.children):
            if obj.name.startswith('label_') or (obj.type=='FONT' and obj.location.z>.5):obj.hide_render=True
            elif obj.type=='FONT':
                obj.data.size=.075
                if ident in ('T2','T3'):obj.data.materials.clear();obj.data.materials.append(paper)
    bpy.context.view_layer.update()


def manufactured_finish(bpy,scene,bodies):
    """V8 fixed cabinet panels and inset hardware; cosmetic depth <= 6 mm.

    Closed, non-interactive stores remain solid collision boxes. All details
    stay inside the original envelope. Shared meshes/materials bound draw cost.
    """
    def material(name,color,metal,rough):
        mat=bpy.data.materials.new('finish_v8_'+name);mat.use_nodes=True
        p=mat.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(*color,1)
        p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        return mat
    colors=[(.22,.29,.29),(.27,.31,.30),(.24,.28,.30)]
    panels=[material('powder coat '+str(i),c,.28,.42) for i,c in enumerate(colors)]
    frame=material('folded cabinet shell',(.13,.18,.18),.35,.48)
    gasket=material('recess shadow',(.025,.033,.034),.05,.82)
    metal=material('flush steel hardware',(.38,.42,.43),.78,.28)
    label=material('cabinet inventory label',(.62,.65,.61),0,.75)
    buckets={}
    def box(center,half,mat):
        vs,fs=buckets.setdefault(mat,([],[]));n=len(vs)
        vs.extend([(center[0]+i*half[0],center[1]+j*half[1],center[2]+k*half[2]) for i,j,k in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]])
        fs.extend([tuple(n+i for i in f) for f in [(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)]])
    for o in list(bpy.data.objects):
        if o.type!='MESH' or not o.name.startswith('shelf_'):continue
        index=int(o.name.split('_')[-1]);center=list(o.location);half=[v/2 for v in o.dimensions]
        axis=0 if half[0]<half[1] else 1;across=1-axis
        sign=1 if center[axis]%5<2.5 else -1
        # Recess the front of the existing shell, leaving the original back.
        front=center[axis]+sign*half[axis]
        for v in o.data.vertices:
            if v.co[axis]*sign>0:v.co[axis]-=sign*.006/o.scale[axis]
        o.data.materials.clear();o.data.materials.append(frame)
        width=half[across]*2;height=half[2]*2;bottom=center[2]-half[2]
        def face(u,z,w,h,depth,thickness,mat):
            c=list(center);c[axis]=front-sign*depth;c[across]+=u;c[2]=bottom+z
            size=[0.,0.,0.];size[axis]=thickness/2;size[across]=w/2;size[2]=h/2
            box(c,size,mat)
        # Rolled frame lies on the same outer surface as the collision proxy.
        for u in (-width/2+.012,width/2-.012):face(u,height/2,.024,height,.002,.004,frame)
        for z in (.012,height-.012,height/2):face(0,z,width-.048,.024,.002,.004,frame)
        panel=panels[index%len(panels)]
        for z in (height*.25,height*.75):
            face(0,z,width-.058,height/2-.036,.004,.004,panel)
            # Recessed pull pocket: no fictitious protruding collision handle.
            u=width*.30
            face(u,z,.045,.14,.0013,.0002,gasket)
            face(u+.012,z,.009,.095,.0008,.0014,metal)
            for dz in (-.050,.050):face(u+.006,z+dz,.021,.007,.001,.0016,metal)
            for dz in (-.23,.23):face(-width/2+.035,z+dz,.012,.035,.001,.0016,metal)
            # V10 overlays sit >= 0.6 mm ahead of the door, inside its envelope.
            # Narrow pressed louvers and a small inventory plaque; side panels
            # remain plain instead of repeating door graphics on every face.
            for k in range(5):face(-width*.09,z-.20+k*.016,width*.45,.0035,.0013,.0002,gasket)
            face(-width*.20,z+.24,width*.24,.032,.0012,.0003,label)
    for mat,(vs,fs) in buckets.items():
        mesh=bpy.data.meshes.new(mat.name);mesh.from_pydata(vs,[],fs);mesh.materials.append(mat);mesh.update()
        obj=bpy.data.objects.new(mat.name,mesh);scene.collection.objects.link(obj)
        if mat not in (gasket,label):
            bpy.context.view_layer.objects.active=obj
            mod=obj.modifiers.new('Pressed sheet edges','BEVEL');mod.width=.0006;mod.segments=2
            bpy.ops.object.modifier_apply(modifier=mod.name)
            mod=obj.modifiers.new('Cabinet face normals','WEIGHTED_NORMAL');mod.keep_sharp=True
            bpy.ops.object.modifier_apply(modifier=mod.name)
    # Keep ten fixtures; the renderer selects the observation sample budget.
    scene.eevee.gtao_quality=.25
    scene.eevee.gtao_distance=.12
    for obj in bpy.data.objects:
        if obj.type=='LIGHT':
            if hasattr(obj.data,'use_shadow_jitter'):obj.data.use_shadow_jitter=False
            obj.data.shadow_filter_radius=1.5
            if obj.name.startswith('ceiling softbox'):
                obj.data.energy=155;obj.data.size=2.0;obj.data.size_y=.9
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.16
    scene.view_settings.exposure=.12


def realism_finish(bpy,scene,bodies):
    """V9 supplier mesh refinement, shared surface maps and shallow building trim."""
    import os
    from pathlib import Path
    folder=Path(os.environ['D74_SURFACE_DIRECTORY'])
    def material(name,color,metal=0,rough=.5):
        m=bpy.data.materials.new('realism_v9_'+name);m.use_nodes=True;p=m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        return m
    rubber=material('rubber bellows and tyres',(.022,.026,.029),0,.82)
    finger=material('dark gripper fingers',(.075,.085,.09),.55,.43)
    optical=material('sensor cover',(.012,.018,.022),.12,.24)
    # Official mesh data is shared by both robots. Edit once, retain supplier UVs.
    seen=set();cache={}
    for o in list(bpy.data.objects):
        if o.type!='MESH' or '/official_' not in o.name or o.data.name in seen:continue
        seen.add(o.data.name);link=o.name.split('/official_',1)[1]
        if 'bellows' in link or 'wheel' in link:
            o.data.materials.clear();o.data.materials.append(rubber)
            for p in o.data.polygons:p.material_index=0
        elif 'gripper_finger' in link:
            o.data.materials.clear();o.data.materials.append(finger)
            for p in o.data.polygons:p.material_index=0
        elif link=='laser_link':
            o.data.materials.clear();o.data.materials.append(optical)
            for p in o.data.polygons:p.material_index=0
        else:
            if not o.data.materials:o.data.materials.append(material('untextured shell',(.65,.68,.69),.06,.39))
            for slot in o.material_slots:
                original=slot.material
                if original is None:continue
                if original.name not in cache:
                    m=original.copy();m.name='realism_v9_supplier_'+original.name;m.use_nodes=True
                    p=m.node_tree.nodes.get('Principled BSDF')
                    if p:
                        p.inputs['Metallic'].default_value=.06;p.inputs['Roughness'].default_value=.39
                        p.inputs['Specular IOR Level'].default_value=.3
                    cache[original.name]=m
                slot.material=cache[original.name]
        # Smooth manufactured curves, retaining sharp mechanical edges and folds.
        for p in o.data.polygons:p.use_smooth=True
        o.data.set_sharp_from_angle(angle=math.radians(38))
        if o.data.has_custom_normals:o.data.normals_split_custom_set([(0,0,0)]*len(o.data.loops))
    # Swap only surface inputs, preserving UV scale and all functional paint.
    for name,color_file,rough_file in [('warehouse_v5_floor','realism_floor_color','realism_floor_rough'),('warehouse_v5_wall','realism_wall_color','realism_wall_rough')]:
        mat=bpy.data.materials.get(name)
        if mat is None:raise RuntimeError('Missing warehouse material '+name)
        nodes=mat.node_tree.nodes;links=mat.node_tree.links;p=nodes['Principled BSDF']
        texture=next(n for n in nodes if n.type=='TEX_IMAGE')
        texture.image=bpy.data.images.load(str(folder/(color_file+'.png')),check_existing=True)
        rough=nodes.new('ShaderNodeTexImage');rough.image=bpy.data.images.load(str(folder/(rough_file+'.png')),check_existing=True);rough.image.colorspace_settings.name='Non-Color'
        links.new(rough.outputs['Color'],p.inputs['Roughness'])
    # Remove shader-level micro noise from underlying legacy wall materials;
    # the current wall/floor use the shared maps above.
    trim=material('galvanized reveals',(.36,.39,.38),.55,.43)
    skirting=material('wall kick plate',(.16,.19,.18),.2,.60)
    architectural_shell_finish(bpy,scene,trim,skirting)
    # Ceiling fixtures provide broad highlights; a slightly warm neutral ambient
    # fill prevents the white shell and black cargo from clipping at exposure.
    for o in bpy.data.objects:
        if o.type=='LIGHT':
            o.data.color=(1.,.94,.85)
            if o.name.startswith('ceiling softbox'):
                o.data.energy=155;o.data.size=1.6;o.data.size_y=.45
    world=scene.world.node_tree.nodes['Background'];world.inputs['Color'].default_value=(.30,.34,.38,1);world.inputs['Strength'].default_value=.24
    scene.view_settings.view_transform='AgX';scene.view_settings.exposure=.05
    scene.eevee.shadow_ray_count=1
    scene.eevee.shadow_step_count=4
    cache=folder/'realism_irradiance.blend'
    if not cache.is_file() and os.environ.get('D74_BAKE_IRRADIANCE')!='1':
        raise FileNotFoundError('Pinned static irradiance cache is missing: '+str(cache))
    if cache.is_file() and os.environ.get('D74_BAKE_IRRADIANCE')!='1':
        with bpy.data.libraries.load(str(cache),link=False) as (source,target):
            target.objects=[n for n in source.objects if n.startswith('D74 static irradiance')]
        for obj in target.objects:
            if obj is not None:
                obj.data.intensity=1.5
                scene.collection.objects.link(obj)
    # Paint belongs on the floor, not on raised plaques. XY and judge edges stay
    # identical; the two paint layers are 0.1/0.2 mm above the floor-zone surface.
    for o in bpy.data.objects:
        if o.name.startswith(('dock_paint_','dock_arrow_')):
            z=.0031 if 'back' in o.name else .0032
            for v in o.data.vertices:v.co.z=z
        elif o.name.startswith(('label_goal_','label_stage_')):o.hide_render=True
        elif o.type=='FONT' and o.location.z<.03:o.location.z=.0035


def architectural_shell_finish(bpy,scene,reveal,skirting):
    """V11: one watertight wall shell, shared seams, no stacked door-end faces.

    The folded metal reveal replaces the wall end and the first 12 mm of its
    sides. A painted 38 mm return adjoins it. Everything stays at the original
    wall envelope; collision and navigation geometry are untouched.
    """
    from mathutils import Vector
    wall=bpy.data.materials['warehouse_v5_wall']
    paint=bpy.data.materials['warehouse_v5_painted steel frames']
    for o in list(bpy.data.objects):
        if o.type!='MESH' or not o.name.startswith('wall_'):continue
        center=Vector(o.location);half=[float(d)/2 for d in o.dimensions]
        along=0 if half[0]>half[1] else 1;across=1-along
        length=half[along];width=half[across];height=2*half[2]
        us=[-length,-length+.012,-length+.05,length-.05,length-.012,length]
        zs=sorted(set([0.,.09,height-.115,height-.005,height]))
        verts=[];faces=[];indices=[];lookup={};inverse=o.matrix_world.inverted()
        def point(u,v,z):
            co=center.copy();co[along]+=u;co[across]+=v;co.z=center.z-half[2]+z
            return co
        def face(points,normal,material):
            if (points[1]-points[0]).cross(points[2]-points[0]).dot(normal)<0:points=list(reversed(points))
            ids=[]
            for co in points:
                key=tuple(round(float(v),9) for v in co)
                if key not in lookup:lookup[key]=len(verts);verts.append(tuple(inverse@co))
                ids.append(lookup[key])
            faces.append(tuple(ids));indices.append(material)
        for sign in (-1,1):
            normal=Vector((0,0,0));normal[across]=sign
            for u0,u1 in zip(us,us[1:]):
                for z0,z1 in zip(zs,zs[1:]):
                    margin=length-abs((u0+u1)/2)
                    material=3 if z1<=.09 else (2 if margin<.012 else (1 if margin<.05 or z0>=height-.115 else 0))
                    face([point(u0,sign*width,z0),point(u1,sign*width,z0),point(u1,sign*width,z1),point(u0,sign*width,z1)],normal,material)
            normal=Vector((0,0,0));normal[along]=sign
            for z0,z1 in zip(zs,zs[1:]):
                face([point(sign*length,-width,z0),point(sign*length,width,z0),point(sign*length,width,z1),point(sign*length,-width,z1)],normal,3 if z1<=.09 else 2)
            for u0,u1 in zip(us,us[1:]):
                z=height if sign>0 else 0
                face([point(u0,-width,z),point(u1,-width,z),point(u1,width,z),point(u0,width,z)],Vector((0,0,sign)),1)
        mesh=bpy.data.meshes.new(o.name+' unified architectural skin');mesh.from_pydata(verts,[],faces);mesh.update()
        for mat in (wall,paint,reveal,skirting):mesh.materials.append(mat)
        for poly,index in zip(mesh.polygons,indices):poly.material_index=index
        o.data=mesh
        uv=mesh.uv_layers.new(name='Manufactured surfaces')
        for poly in mesh.polygons:
            axis=max(range(3),key=lambda i:abs(poly.normal[i]));u=1 if axis==0 else 0
            for li in poly.loop_indices:
                co=mesh.vertices[mesh.loops[li].vertex_index].co
                uv.data[li].uv=(co[u]*o.scale[u]/2,(co.z*o.scale.z+o.location.z)/2.7) if axis!=2 else (co.x*o.scale.x/2,co.y*o.scale.y/2)
