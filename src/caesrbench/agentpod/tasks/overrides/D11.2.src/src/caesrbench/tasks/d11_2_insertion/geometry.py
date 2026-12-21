"""Visible meshes compiled from the actual collision/model geometry."""
import numpy as np
import mujoco

def visible_geometry(m):
    groups={}
    for i in range(m.ngeom):
        if m.geom_group[i]==3:continue
        name=m.geom(i).name or f'geom_{i}';body=int(m.geom_bodyid[i]);bname=m.body(body).name
        if body==0:continue # Workbench and supports are built from the same authored dimensions.
        typ=int(m.geom_type[i]);mid=int(m.geom_dataid[i]);matid=int(m.geom_matid[i])
        rgba=(m.mat_rgba[matid] if matid>=0 else m.geom_rgba[i]).tolist()
        finish='robot'
        if name.startswith('housing_'):finish='housing';rgba=[0.035,0.17,0.25,1]
        elif name.startswith('bushing_'):finish='bushing';rgba=[0.3,0.34,0.38,1]
        elif name.startswith('peg_'):finish='handle' if name=='peg_handle' else 'shaft';rgba=[0.34,0.39,0.43,1]
        elif '_pad' in name:finish='pad'
        elif name.startswith('fastener_'):finish='fastener'
        if finish=='robot':
            if max(rgba[:3])>0.85:rgba[:3]=[0.65,0.68,0.7]
            elif max(rgba[:3])<0.3:rgba[:3]=[0.025,0.03,0.035]
        key=(body,finish,tuple(rgba));g=groups.setdefault(key,dict(name=bname+'_'+finish+'_'+str(len(groups)),body_id=body,finish=finish,rgba=rgba,parts=[]))
        item=dict(name=name,type=typ,size=m.geom_size[i].tolist(),pos=m.geom_pos[i].tolist(),quat=m.geom_quat[i].tolist())
        if typ==int(mujoco.mjtGeom.mjGEOM_MESH):
            va=m.mesh_vertadr[mid];fa=m.mesh_faceadr[mid]
            item['vertices']=m.mesh_vert[va:va+m.mesh_vertnum[mid]].tolist();item['faces']=m.mesh_face[fa:fa+m.mesh_facenum[mid]].tolist()
        g['parts'].append(item)
    return list(groups.values())
