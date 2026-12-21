"""Small deterministic CPU geometry backend for local D2 integration fixtures.

This is deliberately not a claim of Blender/CUDA appearance qualification.
Visible instance/depth buffers come from nearest triangle hits, not boxes.
"""
import math
import numpy as np


def mesh_scene(vertices, triangles, color):
    vertices = np.asarray(vertices, dtype=float)
    normals = []
    for tri in triangles:
        a, b, c = vertices[tri]
        n = np.cross(b-a, c-a)
        n /= np.linalg.norm(n)
        normals.append([n.tolist()]*3)
    return dict(version='mesh-capture-v1-dev', meshes=[dict(vertices=vertices.tolist(),
        triangles=triangles, materials=[0]*len(triangles), normals=normals)],
        materials=[dict(color=list(color), roughness=.7, metallic=0)], lights=[],
        environment=dict(color=[.3,.3,.3], strength=1), cameras=[])


def box(size, color, asymmetric=False):
    x,y,z = (v/2 for v in size)
    vertices = [[-x,-y,-z],[x,-y,-z],[x,y,-z],[-x,y,-z],
                [-x,-y,z],[x,-y,z],[x,y,z],[-x,y,z]]
    if asymmetric:
        vertices[6][2] *= .45
        vertices[7][2] *= .8
    triangles = [[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],
                 [1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]]
    return mesh_scene(vertices,triangles,color)


def sphere(radius, color, *, rings=5, sectors=12):
    # Closed convex UV mesh with exact extrema at +/- radius on each axis.
    vertices = [[0,0,radius]]
    for j in range(1,rings+1):
        theta = math.pi*j/(rings+1)
        for i in range(sectors):
            phi = 2*math.pi*i/sectors
            vertices.append([radius*math.sin(theta)*math.cos(phi),
                             radius*math.sin(theta)*math.sin(phi),radius*math.cos(theta)])
    bottom = len(vertices)
    vertices.append([0,0,-radius])
    triangles=[]
    for i in range(sectors):
        k=(i+1)%sectors
        triangles.append([0,1+i,1+k])
        for j in range(rings-1):
            a,b=1+j*sectors+i,1+j*sectors+k
            triangles.extend([[a,a+sectors,b+sectors],[a,b+sectors,b]])
        triangles.append([bottom,1+(rings-1)*sectors+k,1+(rings-1)*sectors+i])
    return mesh_scene(vertices,triangles,color)


def camera(camera_id, resolution, location, target=(0,0,.15)):
    eye=np.array(location,dtype=float)
    forward=np.array(target)-eye
    forward/=np.linalg.norm(forward)
    right=np.cross(forward,[0,0,1]);right/=np.linalg.norm(right)
    down=np.cross(forward,right)
    matrix=np.eye(4);matrix[:3,:3]=np.column_stack([right,down,forward]);matrix[:3,3]=eye
    return dict(id=camera_id,fx=resolution*.95,fy=resolution*.95,cx=resolution/2,
                cy=resolution/2,skew=0,distortion=[0]*5,world_from_camera=matrix.tolist())



from caesrbench.domains.animation_preview import render  # Shared preview/judge geometry semantics.
