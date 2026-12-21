"""Task-owned studio materials and static construction for the domino scene.

Target vertices and all motion channels are unchanged. Support cheeks are outside
the moving bodies' swept volume. The original track panels remain the running
surface and collision geometry.
"""
from copy import deepcopy
import math

import numpy as np

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.animated_scene import rotation
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, camera, mesh_scene

VERSION = 'd2.2-studio-appearance-v1'


def apply(assets, context, capture, *, yaw=0):
    assets, context, capture = deepcopy((assets, context, capture))
    palette = [[.62,.18,.055], [.045,.19,.23], [.63,.43,.18], [.25,.15,.22],
               [.13,.29,.23], [.52,.23,.19], [.12,.23,.35], [.58,.32,.12],
               [.35,.39,.21], [.21,.27,.22]]
    for asset_id, record in assets.items():
        i=int(asset_id.removeprefix('a'))
        record['scene']['materials'][0].update(color=palette[i],
            roughness=.19 if i==0 else .34, metallic=.72 if i==0 else 0.)
        if i==0:
            mesh=record['scene']['meshes'][0]
            vertices=np.asarray(mesh['vertices'])
            normals=vertices/np.linalg.norm(vertices,axis=1)[:,None]
            mesh['normals']=normals[np.asarray(mesh['triangles'])].tolist()
        record['sha256']=asset_digest(record)
    for body in capture['bindings']:
        body['asset_sha256']=assets[body['asset_id']]['sha256']

    # Satin walnut-toned table and brushed aluminum running surface.
    context['materials'][0].update(color=[.16,.083,.038],roughness=.48,metallic=0.)
    for material in context['materials'][1:]:
        material.update(color=[.38,.43,.47],roughness=.27,metallic=.8)
    orientation=rotation([math.cos(yaw/2),0,0,math.sin(yaw/2)])

    def add(scene):
        offset=len(context['materials'])
        context['materials'].extend(scene['materials'])
        for mesh in scene['meshes']:
            mesh['vertices']=(np.asarray(mesh['vertices'])@orientation.T).tolist()
            mesh['normals']=(np.asarray(mesh['normals'])@orientation.T).tolist()
            mesh['materials']=[i+offset for i in mesh['materials']]
            context['meshes'].append(mesh)

    # Numeric face colors keep the timber grain portable through the existing
    # untextured animation contract. This retessellates only the flat tabletop;
    # all its vertices remain exactly at the original support height z=0.
    tabletop=context['meshes'][0]
    for key in ('triangles','normals','materials'):
        tabletop[key]=[v for i,v in enumerate(tabletop[key]) if i not in (2,3)]
    nx,ny=16,128
    vertices=[]
    for j in range(ny+1):
        for i in range(nx+1):
            x=-1.7+3.4*i/nx
            warp=0 if j in (0,ny) else .005*math.sin(3*x+j*.15)+.003*math.sin(8*x+j*.09)
            vertices.append([x,-.9+1.8*j/ny+warp,0])
    triangles=[];indices=[]
    rng=np.random.default_rng(2201)
    tones=rng.uniform(.72,1.12,ny)
    for j in range(ny):
        for i in range(nx):
            a=j*(nx+1)+i;b=a+1;c=a+nx+1;d=c+1
            triangles.extend([[a,b,d],[a,d,c]])
            indices.extend([j,j])
    timber=mesh_scene(vertices,triangles,[.16,.083,.038])
    timber['materials']=[dict(color=(np.array([.16,.083,.038])*tone).tolist(),roughness=.48,metallic=0.) for tone in tones]
    timber['meshes'][0]['materials']=indices
    add(timber)

    # Two continuous plywood cheeks meet the underside of the track. Their
    # inner faces are at |y|=.145 m; the ball stays within |y|=.10 m.
    radius=.68
    end=math.asin(.65/radius)
    outline=[[-.65-radius,0]]+[
        [-.65-radius*math.cos(t),max(0,.65-radius*math.sin(t))]
        for t in np.linspace(0,end,49)]
    for side in (-1,1):
        ys=sorted([side*.145,side*.175])
        vertices=[[x,y,z] for y in ys for x,z in outline]
        n=len(outline);triangles=[]
        for k in range(1,n-1):
            triangles.extend([[0,k+1,k],[n,n+k,n+k+1]])
        for k in range(n):
            j=(k+1)%n
            triangles.extend([[k,j,n+j],[k,n+j,n+k]])
        cheek=mesh_scene(vertices,triangles,[.34,.22,.12])
        cheek['materials'][0]['roughness']=.38
        add(cheek)
    # A thicker timber apron below the existing tabletop; it cannot contact any
    # target. The broad studio floor receives cast shadows beneath the table.
    apron=box([3.38,1.78,.10],[.14,.075,.035])
    for v in apron['meshes'][0]['vertices']:
        v[2]-=.11
    add(apron)
    floor=box([200,200,.10],[.19,.205,.22])
    for v in floor['meshes'][0]['vertices']:
        v[2]-=.215
    add(floor)

    # A curved studio backdrop removes the artificial floor/world horizon.
    verts=[]
    for t in np.linspace(0,math.pi/2,33):
        y=2.2+2*math.sin(t);z=-.165+2*(1-math.cos(t))
        verts.extend([[-15,y,z],[15,y,z]])
    verts.extend([[-15,4.2,8],[15,4.2,8]])
    faces=[]
    for i in range(33):
        a=2*i;faces.extend([[a,a+1,a+3],[a,a+3,a+2]])
    add(mesh_scene(verts,faces,[.19,.205,.22]))

    def area(name, position, power, size, color):
        m=np.asarray(camera(name,64,position,target=(0,0,.05))['world_from_camera'])
        m[:3,1:3]*=-1
        return dict(kind='AREA',power=power,color=color,size=size,size_y=size,
                    matrix=m.tolist())
    context['lights']=[area('key',(-1.5,-2.0,3.8),450,3.0,[1.,.89,.77]),
                       area('fill',(2.2,-.1,3.0),180,2.4,[.78,.86,1.]),
                       area('rim',(-.8,2.2,2.5),300,2.0,[1.,.95,.87])]
    context['environment']=dict(color=[.32,.36,.42],strength=.35)
    return assets,context,capture
