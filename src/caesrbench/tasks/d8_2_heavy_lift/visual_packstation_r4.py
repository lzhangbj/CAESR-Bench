"""R4 rack finish: mapped panel paint, brushed decks, restrained edge wear.
Static deterministic packed textures; no collision/lighting/camera changes.
"""
from pathlib import Path
import runpy

def style(bpy,scene,bodies,cams):
    import numpy as np
    from mathutils import Vector
    runpy.run_path(str(Path(__file__).with_name('visual_packstation_r3.py')))['style'](bpy,scene,bodies,cams)
    n=512;rng=np.random.default_rng(8240);yy,xx=np.mgrid[0:n,0:n]/(n-1)
    grain=rng.normal(0,1,(n,n));edge=np.minimum.reduce([xx,1-xx,yy,1-yy])
    def finish(name,base,metal,rough,kind):
        m=bpy.data.materials.new(name);m.use_nodes=True;nt=m.node_tree;p=nt.nodes['Principled BSDF']
        p.inputs['Metallic'].default_value=metal
        a=np.ones((n,n,4),np.float32)
        slow=.012*np.sin(xx*11+yy*3)*np.sin(yy*8-.4)+.006*np.cos(xx*27-yy*9)
        fine=grain*.002
        color=np.array(base)[None,None,:]*(1+slow[:,:,None])+fine[:,:,None]
        roughness=np.full((n,n),rough)+grain*.008
        if kind=='deck':
            # Fine rolling direction, broad handling marks and a worn perimeter.
            brushed=rng.normal(0,.004,(n,1));color+=brushed[:,:,None]
            for _ in range(24):
                u,v=rng.uniform(.05,.95,2);length=rng.uniform(.02,.22);width=rng.uniform(.001,.003)
                mask=(abs(yy-v)<width)&(xx>u)&(xx<u+length)
                color[mask]=color[mask]*.80+np.array([.42,.43,.43])*.20;roughness[mask]=.29
            rim=(edge<.012)*(0.6+0.4*np.sin(xx*53+yy*41)**2)
            color=color*(1-rim[:,:,None]*.18)+np.array([.42,.43,.43])*rim[:,:,None]*.18
            roughness-=rim*.06
        else:
            # Cleaning/fade is broad and weak; chips occur only at exposed edges.
            fade=np.exp(-((yy-.8)/.22)**2)*.05;color*=1+fade[:,:,None]
            chips=(edge<.008)&(grain>.55)&(np.sin(xx*87+yy*61)>.1)
            color[chips]=[.27,.29,.30];roughness[chips]=.32
            seam=np.exp(-edge*160);color*=1-seam[:,:,None]*.13
            if kind=='fascia':
                stripe=(yy>.74)&(yy<.86)
                color[stripe]=np.array([.40,.255,.075])+grain[stripe,None]*.004
                rubbed=stripe&(grain>1.4)&(np.sin(xx*71)>.35)
                color[rubbed]=[.17,.19,.18];roughness[stripe]=.49
        a[:,:,:3]=np.clip(color,0,1);a[:,:,3]=np.clip(roughness,.2,.85)
        im=bpy.data.images.new(name+' colour and roughness',width=n,height=n,alpha=True)
        im.colorspace_settings.name='Non-Color';im.alpha_mode='CHANNEL_PACKED';im.pixels.foreach_set(a.ravel());im.pack()
        tex=nt.nodes.new('ShaderNodeTexImage');tex.image=im;tex.extension='EXTEND';tex.interpolation='Linear'
        uv=nt.nodes.new('ShaderNodeUVMap');uv.uv_map='R4 rack panel UV'
        nt.links.new(uv.outputs['UV'],tex.inputs['Vector']);nt.links.new(tex.outputs['Color'],p.inputs['Base Color']);nt.links.new(tex.outputs['Alpha'],p.inputs['Roughness'])
        return m
    frame=finish('R4 blue-grey enamel frame',(.042,.080,.105),0,.43,'frame')
    deck=finish('R4 satin zinc shelf surface',(.26,.285,.29),.72,.43,'deck')
    fascia=finish('R4 painted fascia with worn ochre trim',(.032,.065,.083),0,.43,'fascia')
    bpy.context.view_layer.update()
    sources={}
    for name in ['platform','shelf_deck','shelf_back','shelf_front_lip','shelf_post_left','shelf_post_right','platform_rear_crossmember','shelf_anchor_left','shelf_anchor_right']:
        o=bpy.data.objects.get(name)
        if o:
            pts=[o.matrix_world@Vector(v) for v in o.bound_box]
            sources[name]=(np.array([min(v[i] for v in pts) for i in range(3)]),np.array([max(v[i] for v in pts) for i in range(3)]))
    counts={}
    for o in list(scene.objects):
        if o.type!='MESH' or o.hide_render:continue
        eligible={i for i,m in enumerate(o.data.materials) if m and m.name.startswith('Rack powder coat')}
        if not eligible:continue
        uv=o.data.uv_layers.new(name='R4 rack panel UV')
        new={}
        for key,m in [('frame',frame),('deck',deck),('fascia',fascia)]:new[key]=len(o.data.materials);o.data.materials.append(m)
        for face in o.data.polygons:
            if face.material_index not in eligible:continue
            world=[o.matrix_world@o.data.vertices[o.data.loops[i].vertex_index].co for i in face.loop_indices]
            center=np.mean([list(v) for v in world],axis=0)
            matches=[(k,lo,hi) for k,(lo,hi) in sources.items() if np.all(center>=lo-.003) and np.all(center<=hi+.003)]
            if not matches:continue
            k,lo,hi=min(matches,key=lambda t:np.prod(t[2]-t[1]))
            normal=o.matrix_world.to_3x3()@face.normal;axis=int(np.argmax(np.abs(normal)))
            kind='deck' if k in ('platform','shelf_deck') and axis==2 else 'frame'
            if 'single folded fascia' in o.name or k=='shelf_front_lip':kind='fascia'
            face.material_index=new[kind];counts[kind]=counts.get(kind,0)+1
            axes=(1,2) if axis==0 else ((0,2) if axis==1 else (1,0))
            for li,v in zip(face.loop_indices,world):uv.data[li].uv=tuple((v[j]-lo[j])/max(hi[j]-lo[j],.001) for j in axes)
    scene['d82_visual_revision']='packing-station-r4-rack-finish'
    import json
    scene['d82_rack_material_face_counts']=json.dumps(counts)
    assert counts.get('deck',0)>0 and counts.get('fascia',0)>0 and counts.get('frame',0)>0
