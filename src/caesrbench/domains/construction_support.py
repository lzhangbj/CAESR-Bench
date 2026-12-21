"""Topology-independent, bounded orthographic support-footprint measurement."""
import numpy as np


def footprint_points(mesh, axis=2, side=0, *, grid=64, depth_m=.003,
                     maximum_pixel_tests=50_000_000):
    """First outward ray hits near the actual surface extreme.

    Equal occupied rays carry equal footprint mass. Retriangulation, duplicated
    vertices and exact subdivision do not change ray positions or intersections.
    This finite grid measures contact coverage, not mechanical equilibrium.
    """
    if axis not in (0, 1, 2) or side not in (0, 1):
        raise ValueError('Invalid support direction')
    v=np.asarray(mesh['vertices'],float);f=np.asarray(mesh['triangles'],int)
    tri=v[f]
    valid=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)>2e-10
    tri=tri[valid]
    if not len(tri): return np.empty((0,3))
    low=tri.min((0,1));high=tri.max((0,1));axes=[i for i in range(3) if i!=axis]
    span=(high-low)[axes]
    if np.any(span<=1e-12): return np.empty((0,3))
    step=span/grid
    hits=np.full((grid,grid),np.inf if side==0 else -np.inf)
    work=0
    for t in tri:
        xy=t[:,axes];a,b,c=xy
        u=b-a;w=c-a;det=u[0]*w[1]-u[1]*w[0]
        if abs(det)<=1e-18: continue
        lo=np.maximum(0,np.ceil((xy.min(0)-low[axes])/step-.5-1e-9).astype(int))
        hi=np.minimum(grid-1,np.floor((xy.max(0)-low[axes])/step-.5+1e-9).astype(int))
        if np.any(hi<lo): continue
        work+=int(np.prod(hi-lo+1))
        if work>maximum_pixel_tests: raise ValueError('Support footprint work budget exceeded')
        i,j=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1),indexing='ij')
        x=low[axes[0]]+(i+.5)*step[0]-a[0]
        y=low[axes[1]]+(j+.5)*step[1]-a[1]
        beta=(x*w[1]-y*w[0])/det;gamma=(u[0]*y-u[1]*x)/det
        inside=(beta>=-1e-9)&(gamma>=-1e-9)&(beta+gamma<=1+1e-9)
        z=t[0,axis]+beta*(t[1,axis]-t[0,axis])+gamma*(t[2,axis]-t[0,axis])
        ii,jj=i[inside],j[inside]
        hits[ii,jj]=(np.minimum if side==0 else np.maximum)(hits[ii,jj],z[inside])
    edge=(low,high)[side][axis]
    i,j=np.where(np.isfinite(hits)&(abs(hits-edge)<=depth_m+1e-10))
    points=np.empty((len(i),3))
    points[:,axes[0]]=low[axes[0]]+(i+.5)*step[0]
    points[:,axes[1]]=low[axes[1]]+(j+.5)*step[1]
    points[:,axis]=hits[i,j]
    return points


def measure_support(state, objects, *, tolerance_m=.015):
    """Shared public diagnostic and judge measurement of installation contact."""
    from caesrbench.tasks.d3_common.bvh import Surface
    surfaces={};meshes={};bounds={}
    for name,mesh in state.items():
        tri=np.asarray(mesh['vertices'],float)[np.asarray(mesh['triangles'],int)]
        tri=tri[np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)>2e-10]
        if not len(tri): continue
        clean=dict(vertices=tri.reshape(-1,3),triangles=np.arange(len(tri)*3).reshape(-1,3))
        meshes[name]=clean;surfaces[name]=Surface(clean,check_solid=False)
        bounds[name]=(tri.min((0,1)),tri.max((0,1)))
    rows=[]
    for item in objects:
        name=item['id'];axis=2;side=0
        target='floor' if item['support_z_m']==0 else 'workbench' if item['support_z_m'] is not None else None
        if name=='saw': target='north_wall_right';axis=1;side=1
        if name=='ceiling_fixture': target='ceiling';side=1
        if target is None: continue
        fraction=quality=0.;count=0
        if name in meshes and target in meshes:
            points=footprint_points(meshes[name],axis,side);count=len(points)
            fraction=float(np.mean(surfaces[target].distances(points)<=tolerance_m+1e-10)) if count else 0.
            edge=bounds[name][side][axis]
            error=0. if item['support_z_m'] is None else abs(float(edge)-item['support_z_m'])
            quality=min(fraction,float(np.clip(1-max(0.,error-tolerance_m)/(2*tolerance_m),0,1)))
        rows.append(dict(id=name,target=target,contact_fraction=fraction,quality=quality,
            measurement_version='d32-support-footprint-v2',occupied_rays=count,grid=64))
    return rows
