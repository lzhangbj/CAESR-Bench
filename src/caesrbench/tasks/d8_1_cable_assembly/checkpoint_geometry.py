"""Geometry helpers for current cable and connector checkpoints."""
import numpy as np
import mujoco
import itertools

def cable_points(model,data):
    ids=np.array([g for g in range(model.ngeom) if model.body(model.geom_bodyid[g]).name.startswith('wire_') and model.geom_contype[g] and model.geom_type[g]==mujoco.mjtGeom.mjGEOM_CAPSULE],dtype=int)
    centres=data.geom_xpos[ids];axes=data.geom_xmat[ids].reshape(-1,3,3)[:,:,2]*model.geom_size[ids,1,None]
    minus,plus=centres-axes,centres+axes
    origin=data.xpos[model.geom_bodyid[ids]]
    forward=np.linalg.norm(minus-origin,axis=1)<=np.linalg.norm(plus-origin,axis=1)
    starts=np.where(forward[:,None],minus,plus);ends=np.where(forward[:,None],plus,minus)
    return np.vstack([starts,ends[-1]]),float(model.geom_size[ids[0],0])

def box_corners_in_socket(model,data,name):
    g=model.geom(name).id;s=data.body('socket');R=s.xmat.reshape(3,3)
    corners=np.array(list(itertools.product([-1.,1.],repeat=3)))*model.geom_size[g]
    world=corners@data.geom_xmat[g].reshape(3,3).T+data.geom_xpos[g]
    local=(world-s.xpos)@R
    return local

def projected_overlap_area(points,lower,upper):
    """Exact convex projection/rectangle overlap, rather than AABB overlap."""
    pts=sorted(set(map(tuple,np.asarray(points,dtype=float))))
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    low=[];high=[]
    for seq,out in [(pts,low),(pts[::-1],high)]:
        for point in seq:
            while len(out)>=2 and cross(out[-2],out[-1],point)<=0:out.pop()
            out.append(point)
    polygon=[np.asarray(p) for p in low[:-1]+high[:-1]]
    for axis,bound,sign in [(0,lower[0],1),(0,upper[0],-1),(1,lower[1],1),(1,upper[1],-1)]:
        if not polygon:return 0.
        clipped=[]
        for a,b in zip(polygon,polygon[1:]+polygon[:1]):
            fa=sign*(a[axis]-bound);fb=sign*(b[axis]-bound)
            if fa>=0:clipped.append(a)
            if (fa>=0)!=(fb>=0):clipped.append(a+(b-a)*fa/(fa-fb))
        polygon=clipped
    if len(polygon)<3:return 0.
    p=np.asarray(polygon);return float(abs(np.dot(p[:,0],np.roll(p[:,1],-1))-np.dot(p[:,1],np.roll(p[:,0],-1)))/2)
