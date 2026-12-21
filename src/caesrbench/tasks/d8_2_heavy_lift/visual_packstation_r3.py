"""Independent packing-station visual candidate. Physics and cameras unchanged.
Blender 4.5.3; static meshes/materials built once. No task-state decorations.
"""
from pathlib import Path
import runpy

def style(bpy, scene, bodies, cams):
    import math
    import numpy as np
    from mathutils import Vector
    runpy.run_path(str(Path(__file__).with_name('visual_rebuild.py')))['style'](bpy,scene,bodies,cams)
    assert bpy.app.version == (4,5,3)
    def shader(mat):return mat.node_tree.nodes.get('Principled BSDF')
    def mat(name,color,rough,metal=0):
        m=bpy.data.materials.new(name);m.use_nodes=True;p=shader(m)
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
        return m
    def texture(m,name,pixels):
        n=pixels.shape[0];im=bpy.data.images.new(name,width=n,height=n,alpha=False)
        im.colorspace_settings.name='Non-Color';im.pixels.foreach_set(pixels.astype('float32').ravel());im.pack()
        nt=m.node_tree
        for node in list(nt.nodes):
            if node.type not in ('BSDF_PRINCIPLED','OUTPUT_MATERIAL'):nt.nodes.remove(node)
        t=nt.nodes.new('ShaderNodeTexImage');t.image=im;t.interpolation='Linear'
        c=nt.nodes.new('ShaderNodeTexCoord');nt.links.new(c.outputs['Generated'],t.inputs['Vector']);nt.links.new(t.outputs['Color'],shader(m).inputs['Base Color'])
        return t
    paper=mat('R3 natural kraft liner',(.37,.225,.115),.82)
    rng=np.random.default_rng(8203);n=512
    rgba=np.ones((n,n,4));grain=rng.normal(0,.0025,(n,n))+rng.normal(0,.001,(n,1))
    rgba[:,:,:3]=np.clip(np.array([.37,.225,.115])+grain[:,:,None],0,1)
    texture(paper,'R3 subtle paper fibres',rgba)
    tape=mat('R3 clear tape over kraft',(.40,.255,.135),.25)
    pixels=rgba.copy();pixels[:,:,:3]=np.array([.40,.255,.135])+grain[:,:,None]*.3
    # The meeting flap edges remain visible through the clear adhesive.
    pixels[:,253:259,:3]=[.115,.065,.028]
    pixels[:,250:253,:3]=[.29,.17,.08];pixels[:,259:262,:3]=[.29,.17,.08]
    pixels[:,:3,:3]*=.91;pixels[:,-3:,:3]*=.91
    texture(tape,'R3 taped centre seam',pixels)
    p=shader(tape);p.inputs['Coat Weight'].default_value=.18;p.inputs['Coat Roughness'].default_value=.22
    edge=mat('R3 compressed fold edge',(.23,.13,.055),.9)
    steel=mat('R3 zinc fixing hardware',(.40,.43,.46),.29,.85)
    paint=bpy.data.materials.get('Rack powder coat');p=shader(paint)
    p.inputs['Base Color'].default_value=(.065,.105,.12,1);p.inputs['Metallic'].default_value=0;p.inputs['Roughness'].default_value=.39
    def assign(o,m):o.data.materials.clear();o.data.materials.append(m)
    for o in list(scene.objects):
        if o.type!='MESH' or o.hide_render:continue
        name=o.name.lower()
        if name.startswith('r2 ') and any(s in name for s in ('carton bottom','carton side','carton folded','outer top flap')):assign(o,paper)
        elif 'sealing tape' in name or 'tape folded over' in name:assign(o,tape)
        elif 'scored end edge' in name or 'inner folded' in name:assign(o,edge)
        elif 'shelf formed fascia' in name:
            # Keep the sealed structural section, remove high-contrast striping.
            assign(o,paint)
        elif 'formed safety lip' in name:assign(o,paint)
        elif 'lip folded end cap' in name:assign(o,paint)
    # The cached R2 library joins meshes per rigid body: replace material
    # slots rather than relying on pre-bake component object names.
    for o in scene.objects:
        if o.type!='MESH' or o.hide_render:continue
        for i,m in enumerate(o.data.materials):
            if m is None:continue
            if m.name.startswith('r2 kraft fibreboard'):o.data.materials[i]=paper
            elif m.name.startswith('r2 packing tape'):o.data.materials[i]=tape
            elif m.name.startswith('r2 compressed cardboard edge'):o.data.materials[i]=edge
            elif m.name.startswith(('Rack powder coat','Lip worn paint')):o.data.materials[i]=paint
        if o.name=='r2 assembled load_box':
            uv=o.data.uv_layers.new(name='R3 physical carton coordinates')
            for face in o.data.polygons:
                is_tape=o.data.materials[face.material_index]==tape
                for li in face.loop_indices:
                    v=o.data.vertices[o.data.loops[li].vertex_index].co
                    uv.data[li].uv=(v.x/(.045 if is_tape else .18)+.5,v.y/.30+.5)
    for m in (paper,tape):
        nt=m.node_tree;c=next(n for n in nt.nodes if n.type=='TEX_COORD');t=next(n for n in nt.nodes if n.type=='TEX_IMAGE')
        nt.links.new(c.outputs['UV'],t.inputs['Vector'])
    # Folded structural sections already occupy their exact physical envelope.
    # Inset joining plates describe the existing rear crossmember connections.
    def box(name,center,size,m,parent=None):
        bpy.ops.mesh.primitive_cube_add(size=1);o=bpy.context.object;o.name=name;o.parent=parent;o.location=center
        o.dimensions=size;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);assign(o,m)
        b=o.modifiers.new('Small manufactured radius','BEVEL');b.width=.00035;b.segments=2
        bpy.context.view_layer.objects.active=o;bpy.ops.object.modifier_apply(modifier=b.name)
        return o
    # Replace striped front skins with one folded fascia, entirely inside
    # each existing deck's solid collision envelope. Keep top contact planes.
    import bmesh
    assembly=bpy.data.objects.get('r2 assembled world')
    for original in ('platform','shelf_deck'):
        src=bpy.data.objects.get(original)
        if src is None or assembly is None:continue
        bpy.context.view_layer.update()
        vs=[src.matrix_local@Vector(p) for p in src.bound_box]
        lo=Vector([min(v[i] for v in vs) for i in range(3)]);hi=Vector([max(v[i] for v in vs) for i in range(3)])
        bm=bmesh.new();bm.from_mesh(assembly.data)
        remove=[]
        for f in bm.faces:
            c=f.calc_center_median()
            if lo.x-.0001<c.x<lo.x+.0031 and lo.y+.001<c.y<hi.y-.001 and lo.z+.001<c.z<hi.z-.001:remove.append(f)
        bmesh.ops.delete(bm,geom=remove,context='FACES');bm.to_mesh(assembly.data);bm.free();assembly.data.update()
        box('R3 '+original+' single folded fascia',(lo.x+.0015,(lo.y+hi.y)/2,(lo.z+hi.z)/2),(.002,hi.y-lo.y-.004,hi.z-lo.z-.002),paint,src.parent)
    cross=bpy.data.objects.get('platform_rear_crossmember')
    if cross:
        bpy.context.view_layer.update();v=[cross.matrix_local@Vector(x) for x in cross.bound_box]
        lo=Vector([min(p[i] for p in v) for i in range(3)]);hi=Vector([max(p[i] for p in v) for i in range(3)])
        for y in (lo.y+.025,hi.y-.025):
            box('R3 recessed crossmember joining plate',(lo.x+.0004,y,(lo.z+hi.z)/2),(.0007,.04,max(.004,hi.z-lo.z-.006)),steel,cross.parent)
    # Hardware on existing floor anchors stays within the anchor envelope.
    for name in ('shelf_anchor_left','shelf_anchor_right'):
        o=bpy.data.objects.get(name)
        if o:assign(o,paint)
    for name,color,rough,metal in [('Robot shell satin',(.48,.50,.52),.37,0),('Joint dark elastomer',(.035,.043,.05),.58,0),('Sealed concrete',(.18,.195,.20),.85,0),('Painted warehouse wall',(.43,.445,.44),.9,0)]:
        m=bpy.data.materials.get(name)
        if m:
            p=shader(m);p.inputs['Base Color'].default_value=(*color,1);p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
    # Actual spatial contact shadows from one key; fill/rim are inexpensive.
    for o in list(scene.objects):
        if o.type=='LIGHT':bpy.data.objects.remove(o,do_unlink=True)
    for name,pos,power,sx,sy,shadow in [('R3 overhead strip',(-.4,-1.7,3.4),230,.9,.45,True),('R3 broad fill',(-1.5,1.4,2.4),65,2.5,2.5,False),('R3 rack edge light',(1.7,.6,3.1),100,1.8,.5,False)]:
        l=bpy.data.lights.new(name,'AREA');l.energy=power;l.shape='RECTANGLE';l.size=sx;l.size_y=sy;l.use_shadow=shadow
        if hasattr(l,'use_shadow_jitter'):l.use_shadow_jitter=False
        o=bpy.data.objects.new(name,l);scene.collection.objects.link(o);o.location=pos;o.rotation_euler=(Vector((.35,0,.8))-o.location).to_track_quat('-Z','Y').to_euler()
    bg=scene.world.node_tree.nodes['Background'];bg.inputs['Color'].default_value=(.36,.38,.41,1);bg.inputs['Strength'].default_value=.32
    scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=0
    scene.eevee.taa_render_samples=8;scene.eevee.shadow_ray_count=1
    scene['d82_visual_revision']='packing-station-r3';scene['d82_visual_scope']='Independent visual candidate; no physics/camera changes; no model runs'
