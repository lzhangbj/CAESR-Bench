"""Versioned D2.1 studio case: numeric rounded assets and a lit timber stage.

The original fixture and frozen v7 campaign remain reproducible. This generator
retains their motion/time contract while replacing appearance and camera framing.
"""
import argparse
import math
from pathlib import Path

import numpy as np

from .data import asset, specification as fixture_specification, write_json
from .fixture_geometry import camera, mesh_scene

VERSION = 'd2.1-studio-v1'


def rounded_box(size, color, radius=.012, *, roughness=.3, metallic=0., wedge=False):
    """Portable rounded cuboid with analytic normals; optional asymmetric top."""
    half = np.asarray(size)/2
    core = half-radius
    vertices, normals, triangles = [], [], []
    for axis in range(3):
        u, v = [i for i in range(3) if i != axis]
        grids = [np.array([-half[k], -half[k]+radius*.35, -core[k],
                          core[k], half[k]-radius*.35, half[k]]) for k in (u,v)]
        for sign in (-1,1):
            start = len(vertices)
            for a in grids[0]:
                for b in grids[1]:
                    p = np.zeros(3); p[axis] = sign*half[axis]; p[u]=a; p[v]=b
                    q = np.clip(p,-core,core)
                    n = p-q; n /= np.linalg.norm(n)
                    p = q+radius*n
                    if wedge:
                        # Keep the support face at -half[2], lower the top by a
                        # different amount along X/Y, and transform normals by J^-T.
                        dx,dy=.047/(2*half[0]),.021/(2*half[1])
                        drop=dx*(p[0]+half[0])+dy*(p[1]+half[1])
                        f=(p[2]+half[2])/(2*half[2]); jz=1-drop/(2*half[2])
                        n=np.array([n[0]+f*dx*n[2]/jz,n[1]+f*dy*n[2]/jz,n[2]/jz])
                        n/=np.linalg.norm(n);p[2]-=f*drop
                    vertices.append(p.tolist());normals.append(n.tolist())
            for i in range(5):
                for j in range(5):
                    a=start+6*i+j
                    for tri in ([a,a+6,a+7],[a,a+7,a+1]):
                        points=np.asarray([vertices[k] for k in tri])
                        if np.dot(np.cross(points[1]-points[0],points[2]-points[0]),np.mean([normals[k] for k in tri],axis=0))<0:
                            tri=list(reversed(tri))
                        triangles.append(tri)
    scene=mesh_scene(vertices,triangles,color)
    scene['meshes'][0]['normals']=[[normals[k] for k in tri] for tri in triangles]
    scene['materials'][0].update(roughness=roughness,metallic=metallic)
    return scene


def camera_at(index, time, resolution):
    return camera(f'c{index}',resolution,[(1.65,-2.1,1.65),(-1.75,-1.9,1.8)][index],target=(0,.08,.055))


def specification():
    _,contract,capture,public_times,hidden_times=fixture_specification()
    assets={
        'a0':asset(rounded_box([.32,.22,.28],[.55,.12,.065],roughness=.27,wedge=True)),
        'a1':asset(rounded_box([.22,.28,.2],[.07,.28,.16],roughness=.3)),
        'a2':asset(rounded_box([.2,.18,.3],[.055,.15,.38],roughness=.25)),
    }
    for binding in capture['bindings']:
        binding['asset_sha256']=assets[binding['asset_id']]['sha256']
    context=rounded_box([1.9,1.6,.12],[.16,.079,.035],radius=.012,roughness=.42)
    for vertex in context['meshes'][0]['vertices']:vertex[2]-=.06

    def add(scene):
        offset=len(context['materials']);context['materials'].extend(scene['materials'])
        for mesh in scene['meshes']:
            mesh['materials']=[i+offset for i in mesh['materials']];context['meshes'].append(mesh)

    # Replace the planar upper face, avoiding coplanar overlapping surfaces.
    mesh=context['meshes'][0]
    keep=[i for i,t in enumerate(mesh['triangles']) if not all(abs(mesh['vertices'][v][2])<1e-10 for v in t)]
    for field in ('triangles','normals','materials'):mesh[field]=[mesh[field][i] for i in keep]
    nx,ny=8,64;vertices=[];triangles=[];materials=[]
    for j in range(ny+1):
        for i in range(nx+1):
            x=-.938+1.876*i/nx
            warp=0 if j in (0,ny) else .0025*math.sin(8*x+j*.23)
            vertices.append([x,-.788+1.576*j/ny+warp,0])
    for j in range(ny):
        for i in range(nx):
            a=j*(nx+1)+i
            triangles.extend([[a,a+1,a+nx+2],[a,a+nx+2,a+nx+1]]);materials.extend([j,j])
    timber=mesh_scene(vertices,triangles,[.16,.079,.035])
    tones=np.random.default_rng(211).uniform(.82,1.12,ny)
    timber['materials']=[dict(color=(np.array([.16,.079,.035])*tone).tolist(),roughness=.42,metallic=0.) for tone in tones]
    timber['meshes'][0]['materials']=materials;add(timber)
    # Continuous floor and curved sweep behind the scene; all below/outside motion.
    add(mesh_scene([[-30,-30,-.135],[30,-30,-.135],[30,30,-.135],[-30,30,-.135]],[[0,1,2],[0,2,3]],[.21,.225,.24]))
    verts=[]
    for t in np.linspace(0,math.pi/2,33):
        y=1.4+1.6*math.sin(t);z=-.135+1.6*(1-math.cos(t));verts.extend([[-20,y,z],[20,y,z]])
    verts.extend([[-20,3,8],[20,3,8]])
    faces=[]
    for i in range(33):
        a=2*i;faces.extend([[a,a+1,a+3],[a,a+3,a+2]])
    add(mesh_scene(verts,faces,[.21,.225,.24]))

    def area(name,position,power,size,color):
        matrix=np.array(camera(name,64,position,target=(0,0,.08))['world_from_camera']);matrix[:3,1:3]*=-1
        return dict(kind='AREA',power=power,color=color,size=size,size_y=size,matrix=matrix.tolist())
    context['lights']=[area('key',(-1.5,-2.1,3.3),360,2.3,[1.,.9,.8]),
                       area('fill',(2.1,-.3,2.6),150,2.,[.8,.88,1.]),
                       area('rim',(.1,2,2.8),260,1.7,[1.,.95,.88])]
    context['environment']=dict(color=[.32,.36,.42],strength=.3)
    contract.update(context=context,observation_profile=VERSION,
                    render_settings=dict(denoise=True,view_transform='AgX'),
                    motion_policy=dict(version='d2.1-public-time-interpolant-v1',max_knots_per_target=4096))
    return assets,contract,capture,public_times,hidden_times
