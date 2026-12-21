"""Build a small interface example, NOT a solution or quality baseline.

Run with Blender 4.5.3: --python this_file.py -- --public /public --output PATH.
Only uses the public contract and, for D3.4, its required packed print.
"""
import json
from pathlib import Path


def build(public, output, *, subdivisions=4):
    import bpy
    import numpy as np
    spec=json.loads((Path(public)/'scene_contract.json').read_text())
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    if any(output.iterdir()):raise FileExistsError('Example output must be empty: '+str(output))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene;scene.render.fps=round(spec['timeline']['fps'])
    scene.render.fps_base=scene.render.fps/spec['timeline']['fps']
    scene.unit_settings.system='METRIC'
    mapping=dict(version='d3-native-mapping-v2',task_id=spec['task_id'],components={},controls={})

    def mesh_object(name,v,f):
        mesh=bpy.data.meshes.new(name);mesh.from_pydata(v,[],f);mesh.update()
        obj=bpy.data.objects.new(name,mesh);scene.collection.objects.link(obj)
        mapping['components'][name]=[dict(object=name,polygons=None)]
        return obj

    if spec['task_id']=='D3.4':
        n=32;v=[]
        for z,radius in ((.15,.6),(1.35,.2)):
            v.extend([(radius*np.cos(2*np.pi*i/n),radius*np.sin(2*np.pi*i/n),z) for i in range(n)])
        faces=[]
        for i in range(n):
            j=(i+1)%n;faces.extend([(i,j,j+n),(i,j+n,i+n)])
        obj=mesh_object('dress',v,faces);mesh=obj.data;uv=mesh.uv_layers.new(name='UVMap')
        for polygon in mesh.polygons:
            ids=list(polygon.loop_indices);points=np.array([v[mesh.loops[i].vertex_index] for i in ids])
            u=np.arctan2(points[:,1],points[:,0])/(2*np.pi)+.5
            if np.ptp(u)>.5:u[u<.5]+=1
            for i,x,point in zip(ids,u,points):uv.data[i].uv=(x,(point[2]-.15)/1.2)
        material=bpy.data.materials.new('public_print');material.use_nodes=True
        tex=material.node_tree.nodes.new('ShaderNodeTexImage')
        tex.image=bpy.data.images.load(str(Path(public).resolve()/spec['dress']['texture']['file']));tex.image.pack()
        material.node_tree.links.new(tex.outputs['Color'],material.node_tree.nodes.get('Principled BSDF').inputs['Base Color'])
        mesh.materials.append(material)
        obj.shape_key_add(name='Basis');key=obj.shape_key_add(name='TinyBend')
        for point in key.data:point.co.x+=.001*(1.35-point.co.z)
        key.value=0;key.keyframe_insert('value',frame=1);key.value=1;key.keyframe_insert('value',frame=151)
    elif spec['task_id']=='D3.5':
        arm=bpy.data.objects.new('ExampleArmature',bpy.data.armatures.new('ExampleArmature'))
        scene.collection.objects.link(arm);bpy.context.view_layer.objects.active=arm;arm.select_set(True)
        bpy.ops.object.mode_set(mode='EDIT')
        for name in ('fixed','moving'):
            bone=arm.data.edit_bones.new(name);bone.head=(0,0,0);bone.tail=(0,0,1)
        bpy.ops.object.mode_set(mode='OBJECT')
        for frame,z in ((1,.1),(25,.2)):
            arm.pose.bones['moving'].location.z=z
            arm.pose.bones['moving'].keyframe_insert('location',frame=frame)
        xs=np.r_[np.linspace(-1,0,subdivisions+1),1.]
        for index,name in enumerate(spec['components']):
            v=[(x,y,.5+.2*index) for x in xs for y in (-.1,.1)]
            f=[(2*i,2*i+2,2*i+3) for i in range(len(xs)-1)]+[(2*i,2*i+3,2*i+1) for i in range(len(xs)-1)]
            obj=mesh_object(name,v,f);fixed=obj.vertex_groups.new(name='fixed');moving=obj.vertex_groups.new(name='moving')
            for i,(x,y,z) in enumerate(v):
                w=max(0,x)
                if w<1:fixed.add([i],1-w,'REPLACE')
                if w>0:moving.add([i],w,'REPLACE')
            mod=obj.modifiers.new('Skin','ARMATURE');mod.object=arm
    else:
        for index,name in enumerate(spec['components']):
            bpy.ops.mesh.primitive_cube_add(size=.1,location=(index*.15,0,.2))
            obj=bpy.context.object;obj.name=name
            mapping['components'][name]=[dict(object=obj.name,polygons=None)]
    if spec['controls']:
        rig=bpy.data.objects.new('ExampleControls',None);scene.collection.objects.link(rig)
        for name,control in spec['controls'].items():
            rig[name]=float(control['default'])
            mapping['controls'][name]=dict(object=rig.name,data_path='["'+name+'"]',index=None)
    scene.frame_set(1);bpy.context.view_layer.update()
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(output.resolve()/'scene.blend'))
    (output/'mapping.json').write_text(json.dumps(mapping,indent=2)+'\n')
    (output/'summary.md').write_text('Interface-only synthetic example. Does not satisfy target shape, motion, controls response or task quality. Replace the geometry and behavior before submitting.\n')
    return spec,mapping


if __name__=='__main__':
    import argparse,sys
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--public',required=True);p.add_argument('--output',required=True)
    args=p.parse_args(sys.argv[sys.argv.index('--')+1:]);build(args.public,args.output)
