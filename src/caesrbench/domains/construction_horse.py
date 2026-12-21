"""Trusted Blender-side audits for the horse profile; never imports source assets."""
import hashlib
import json
import numpy as np


def mesh_arrays(obj, evaluated=False):
    import bpy
    graph=bpy.context.evaluated_depsgraph_get()
    target=obj.evaluated_get(graph) if evaluated else obj
    mesh=target.to_mesh() if evaluated else obj.data
    try:
        mesh.calc_loop_triangles()
        v=np.array([tuple(x.co) for x in mesh.vertices],dtype=float)
        f=np.array([tuple(x.vertices) for x in mesh.loop_triangles],dtype=np.int32)
        if evaluated:
            mat=np.array(target.matrix_world);v=v@mat[:3,:3].T+mat[:3,3]
        return v,f
    finally:
        if evaluated:target.to_mesh_clear()


def identity(obj):
    """Bind rest coordinates, polygon order, UVs, material graph and texture bytes."""
    def plain(v):
        if type(v) in (int,float,str,bool) or v is None:return v
        try:return list(v)
        except TypeError:return str(v)
    materials=[]
    for mat in obj.data.materials:
        if mat is None:raise ValueError('Empty material slot')
        if mat.animation_data or (mat.node_tree and mat.node_tree.animation_data):
            raise ValueError('Horse appearance must be static')
        item=dict(diffuse=list(mat.diffuse_color),nodes=[],links=[])
        if mat.use_nodes:
            for n in sorted(mat.node_tree.nodes,key=lambda x:x.name):
                if n.type=='GROUP':raise ValueError('Flatten material node groups during source curation')
                node=dict(name=n.name,type=n.bl_idname,mute=n.mute,
                    inputs=[(s.identifier,plain(s.default_value)) for s in n.inputs if hasattr(s,'default_value')])
                for key in ('operation','blend_type','data_type','uv_map','attribute_name','layer_name','interpolation','extension','projection','space','invert'):
                    if hasattr(n,key):node[key]=plain(getattr(n,key))
                if n.type=='TEX_IMAGE':
                    im=n.image
                    if im is None or not im.packed_file:raise ValueError('Pack horse textures')
                    node['texture']=dict(sha256=hashlib.sha256(bytes(im.packed_file.data)).hexdigest(),colorspace=im.colorspace_settings.name)
                item['nodes'].append(node)
            item['links']=sorted((l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier) for l in mat.node_tree.links)
        materials.append(item)
    payload=dict(co=[list(v.co) for v in obj.data.vertices],
        polygons=[list(p.vertices) for p in obj.data.polygons],
        materials=materials,material_indices=[p.material_index for p in obj.data.polygons],
        smooth=[p.use_smooth for p in obj.data.polygons],
        uv={u.name:[list(x.uv) for x in u.data] for u in obj.data.uv_layers},
        colors={a.name:[list(x.color) for x in a.data] for a in obj.data.color_attributes})
    return hashlib.sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()


def objects(mapping):
    import bpy
    result={}
    for region,selectors in mapping['components'].items():
        if len(selectors)!=1 or selectors[0]['polygons'] is not None:
            raise ValueError('Horse requires one complete, topology-preserved mesh per component')
        obj=bpy.data.objects.get(selectors[0]['object'])
        if obj is None or obj.type!='MESH':raise ValueError('Horse component must be a mesh')
        result[region]=obj
    if len({o.name for o in result.values()})!=len(result):raise ValueError('Horse component alias')
    return result


def audit(mapping,spec):
    from caesrbench.tasks.d3_construction.horse_images import is_image_horse
    image_mode=is_image_horse(spec)
    result={}
    for region,obj in objects(mapping).items():
        expected=spec['organic_keypoints']['meshes'][region] if not image_mode else None
        if not image_mode and (len(obj.data.vertices)!=expected['vertex_count'] or identity(obj)!=expected['identity_sha256']):
            raise ValueError('Horse rest geometry/UV/material identity mismatch: '+region)
        if image_mode and (not np.allclose(np.array(obj.matrix_world),np.eye(4),atol=1e-7) or obj.animation_data or obj.constraints):
            raise ValueError('Image horse mesh transforms must be applied and static; animate bones')
        if image_mode and (obj.hide_render or not obj.visible_camera):
            raise ValueError('Image-horse mapped surfaces must be camera-visible')
        if image_mode and any(m.type!='ARMATURE' for m in obj.modifiers):
            raise ValueError('Apply image-horse modeling modifiers; leave only Armature')
        if obj.data.shape_keys or obj.data.animation_data:
            raise ValueError('Horse v1 disallows shape keys and animated mesh data; use skeletal skinning')
        arms=[m for m in obj.modifiers if m.type=='ARMATURE' and m.show_render and m.object]
        if len(arms)!=1 or any(m.type not in {'ARMATURE','CORRECTIVE_SMOOTH'} for m in obj.modifiers):
            raise ValueError('Horse requires one active Armature; optional Corrective Smooth only')
        arm=arms[0]
        if not arm.use_vertex_groups or arm.use_bone_envelopes or arm.vertex_group:
            raise ValueError('Horse requires explicit, unmasked vertex-group skinning')
        bones={b.name for b in arm.object.data.bones if b.use_deform}
        groups={g.index for g in obj.vertex_groups if g.name in bones}
        covered=sum(abs(sum(g.weight for g in v.groups if g.group in groups)-1.)<=.01 for v in obj.data.vertices)
        fraction=covered/max(1,len(obj.data.vertices))
        if fraction<.99:raise ValueError('Insufficient normalized skeletal skin weights')
        result[region]=dict(identity_sha256=identity(obj),skin_coverage=fraction,armature=arm.object.name)
    if image_mode:
        import bpy
        selected=set(objects(mapping).values())
        if any(o.type in {'MESH','CURVE','SURFACE','FONT'} and o not in selected for o in bpy.context.scene.objects):
            raise ValueError('All visible geometry must belong to mapped image-horse components')
        if len({r['armature'] for r in result.values()})!=1:raise ValueError('One shared horse armature required')
    from caesrbench.tasks.d3_construction.horse_images import AREA_POLICY
    measurement='d3-rest-area-measurement-v1' if spec.get('image_horse',{}).get('scoring_revision')==AREA_POLICY else 'vertex-rms-v1'
    return dict(version='d3-image-horse-rig-audit-v1' if image_mode else 'd3-horse-rig-audit-v1',passed=True,components=result,ablation_measurement=measurement)


def export_rest(mapping,folder):
    folder.mkdir();records={};counts=dict(vertices=0,triangles=0)
    for region,obj in objects(mapping).items():
        v,f=mesh_arrays(obj)
        np.savez_compressed(folder/(region+'.npz'),vertices=v,triangles=f)
        records[region]=dict(file=region+'.npz',vertices=len(v),triangles=len(f))
        counts['vertices']+=len(v);counts['triangles']+=len(f)
    return records,counts


def ablation(mapping, *, area_weighted=False):
    """Measure surface response to disabling skinning at the SAME timestamp."""
    import bpy
    meshes=objects(mapping);before={k:mesh_arrays(o,True)[0] for k,o in meshes.items()}
    neutral={k:mesh_arrays(o,False) for k,o in meshes.items()} if area_weighted else None
    flags=[]
    try:
        for obj in meshes.values():
            for m in obj.modifiers:
                if m.type=='ARMATURE':
                    flags.append((m,m.show_viewport));m.show_viewport=False
            obj.update_tag()
        bpy.context.view_layer.update()
        if area_weighted:
            from .construction_surface import surface_mean_square
            return {k:float(np.sqrt(surface_mean_square(before[k]-mesh_arrays(o,True)[0],*neutral[k]))) for k,o in meshes.items()}
        return {k:float(np.sqrt(np.mean(np.sum((before[k]-mesh_arrays(o,True)[0])**2,axis=1)))) for k,o in meshes.items()}
    finally:
        for m,v in flags:m.show_viewport=v
        for o in meshes.values():o.update_tag()
        bpy.context.view_layer.update()


def semantic_materials(mapping):
    """Trusted opaque part-color render; submitted shaders cannot spoof labels."""
    import bpy
    saved=[];created=[]
    for index,(region,color) in enumerate(zip(('body','hair','eyes'),((1,0,0),(0,1,0),(0,0,1)))):
        obj=objects(mapping)[region]
        mat=bpy.data.materials.new('_caesrbench_semantic_'+region);mat.use_nodes=True
        mat.node_tree.nodes.clear();shader=mat.node_tree.nodes.new('ShaderNodeEmission')
        shader.inputs['Color'].default_value=(*color,1);shader.inputs['Strength'].default_value=1
        sink=mat.node_tree.nodes.new('ShaderNodeOutputMaterial');mat.node_tree.links.new(shader.outputs[0],sink.inputs['Surface'])
        saved.append((obj,list(obj.data.materials),[p.material_index for p in obj.data.polygons],obj.hide_render))
        obj.hide_render=False;obj.data.materials.clear();obj.data.materials.append(mat)
        for face in obj.data.polygons:face.material_index=0
        created.append(mat)
    def restore():
        for obj,materials,indices,hidden in saved:
            obj.data.materials.clear()
            for mat in materials:obj.data.materials.append(mat)
            for face,index in zip(obj.data.polygons,indices):face.material_index=index
            obj.hide_render=hidden
        for mat in created:bpy.data.materials.remove(mat)
    return restore
