"""Native static texture/UV audit for the supplied-scenario dress."""
import hashlib
import json
import numpy as np
from .construction_materials import material_image


def print_signature(mapping):
    """Bind evaluated UV placement and material assignment, independent of pose."""
    import bpy
    graph=bpy.context.evaluated_depsgraph_get();rows=[]
    for sel in mapping['components']['dress']:
        obj=bpy.data.objects[sel['object']].evaluated_get(graph);mesh=obj.to_mesh()
        try:
            if any(len(p.vertices)!=3 for p in mesh.polygons):
                raise ValueError('Dress requires fixed triangles: triangulate before baking animation')
            mesh.calc_loop_triangles();allowed=set(sel['polygons']) if sel['polygons'] is not None else None
            materials={}
            for t in mesh.loop_triangles:
                if allowed is not None and t.polygon_index not in allowed:continue
                index=t.material_index
                if index not in materials:materials[index]=material_image(mesh.materials[index] if index<len(mesh.materials) else None)
                info=materials[index];uv=None
                if info:
                    layer=mesh.uv_layers.get(info[1]) if info[1] else mesh.uv_layers.active
                    if layer is not None:uv=[list(layer.data[i].uv[:]) for i in t.loops]
                rows.append([list(t.vertices),info,uv])
        finally:obj.to_mesh_clear()
    return hashlib.sha256(json.dumps(rows,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def audit(mapping,spec):
    import bpy
    from .construction_worker import set_controls,configure_geometry_evaluation
    bpy.context.scene.frame_set(1);set_controls(mapping,{'scenario':0});configure_geometry_evaluation(bpy.context.scene)
    graph=bpy.context.evaluated_depsgraph_get();total=0.;matched=0.;materials={}
    for sel in mapping['components']['dress']:
        original=bpy.data.objects[sel['object']]
        if any(m.type in ('UV_WARP','UV_PROJECT') for m in original.modifiers):raise ValueError('Dress requires static UVs')
        if original.data.animation_data:raise ValueError('Animated dress mesh attributes unsupported; shape keys are supported')
        obj=original.evaluated_get(graph);mesh=obj.to_mesh()
        try:
            if any(len(p.vertices)!=3 for p in mesh.polygons):
                raise ValueError('Dress requires fixed triangles: triangulate before baking animation')
            mesh.calc_loop_triangles();matrix=np.asarray(obj.matrix_world);v=np.array([p.co[:] for p in mesh.vertices])@matrix[:3,:3].T+matrix[:3,3]
            allowed=set(sel['polygons']) if sel['polygons'] is not None else None
            for t in mesh.loop_triangles:
                if allowed is not None and t.polygon_index not in allowed:continue
                xyz=v[list(t.vertices)];area=float(np.linalg.norm(np.cross(xyz[1]-xyz[0],xyz[2]-xyz[0]))/2);total+=area
                mat=mesh.materials[t.material_index] if t.material_index<len(mesh.materials) else None;key=mat.as_pointer() if mat else 0
                if key not in materials:materials[key]=material_image(mat)
                info=materials[key]
                if not info or info[0]!=spec['dress']['texture']['sha256']:continue
                layer=mesh.uv_layers.get(info[1]) if info[1] else mesh.uv_layers.active
                if layer is None:continue
                uv=np.array([layer.data[i].uv[:] for i in t.loops]);expected=np.column_stack((np.arctan2(xyz[:,1],xyz[:,0])/(2*np.pi)+.5,(xyz[:,2]-.15)/1.2))
                du=(uv[:,0]-expected[:,0]+.5)%1-.5
                if max(np.max(abs(du)),np.max(abs(uv[:,1]-expected[:,1])))<=.05 and np.ptp(uv[:,0])<.5:matched+=area
        finally:obj.to_mesh_clear()
    quality=matched/max(total,1e-12)
    return dict(version='d3-dress-print-v1',area_m2=total,matching_area_m2=matched,quality=quality,passed=quality>=.95,signature=print_signature(mapping))
