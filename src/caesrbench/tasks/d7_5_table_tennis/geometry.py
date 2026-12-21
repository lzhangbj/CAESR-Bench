"""Public static geometry from the effective model; no live object state."""
import hashlib
import json
import math
import numpy as np
import mujoco as mj
from caesrbench.tasks.c3_common.public_model import export_model
from .scene import HOLES, HOLE_RADIUS, WALL_X, WALL_THICKNESS, aperture_angles


def apertures():
    rows=[]
    for index,(_,yc,zc) in enumerate(HOLES):
        angles=aperture_angles(index)
        rows.append(dict(id=index+1,front_x_m=WALL_X,back_x_m=WALL_X+WALL_THICKNESS,
                         vertices_yz_m=[[yc+HOLE_RADIUS*math.cos(a),zc+HOLE_RADIUS*math.sin(a)] for a in angles],
                         normal_direction='+X',nominal_radius_m=HOLE_RADIUS))
    return rows


def public_model(m):
    bodies=[m.body(i).name for i in range(1,m.nbody) if m.body(i).name not in ('ball','target_indicator')]
    world=[m.geom(g).name for g in range(m.ngeom) if m.geom_bodyid[g]==0]
    out=export_model(m,bodies,world)
    out.update(schema_version='d75-public-model-v2',meshes={},apertures=apertures(),
               mesh_coordinates='Compiled mesh-local SI vertices; apply geom quaternion and translation once. Source scale and mesh centering are already applied.',
               collision_rule='MuJoCo mesh collision uses the convex hull of compiled vertices; triangles also describe the visual surface. Pair masks and body exclusions apply.')
    geoms=out['world_geoms']+[g for b in out['bodies'].values() for g in b['geoms']]
    for geom in geoms:
        g=m.geom(geom['name']).id
        geom.update(contype=int(m.geom_contype[g]),conaffinity=int(m.geom_conaffinity[g]),
                    margin_m=float(m.geom_margin[g]),gap_m=float(m.geom_gap[g]))
        if geom['type']=='mesh':
            mid=int(m.geom_dataid[g]);key=m.mesh(mid).name
            geom['mesh_ref']=key
            if key not in out['meshes']:
                va=int(m.mesh_vertadr[mid]);fa=int(m.mesh_faceadr[mid])
                data=dict(vertices_m=m.mesh_vert[va:va+m.mesh_vertnum[mid]].tolist(),
                          triangles=m.mesh_face[fa:fa+m.mesh_facenum[mid]].tolist())
                data['sha256']=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                out['meshes'][key]=data
    out['excluded_body_pairs']=[
        [m.body(int(sig)>>16).name,m.body(int(sig)&65535).name] for sig in m.exclude_signature
        if m.body(int(sig)>>16).name in bodies and m.body(int(sig)&65535).name in bodies]
    for body in out['bodies'].values():
        for joint in body['joints']:
            j=m.joint(joint['name']).id
            if joint['type'] in ('hinge','slide'):joint['reference_position']=float(m.qpos0[m.jnt_qposadr[j]])
    return out
