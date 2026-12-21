"""Shared camera projection and visible instance masks for reconstruction."""
import math
import numpy as np
from .real_case import finite, rigid


def project(points,camera):
    world_from_camera=rigid(camera['world_from_camera'])
    points=(finite(points)-world_from_camera[:3,3])@world_from_camera[:3,:3]
    if any(camera.get('distortion',[0]*5)):
        raise ValueError('Real-case visual scoring currently requires audited rectified cameras')
    z=points[:,2]
    xy=np.column_stack((camera['fx']*points[:,0]/np.where(z>0,z,1)+camera.get('skew',0)*points[:,1]/np.where(z>0,z,1)+camera['cx'], camera['fy']*points[:,1]/np.where(z>0,z,1)+camera['cy']))
    return xy,z

def instance_masks(state, assets, contract, camera, *, return_depth=False):
    """Z-buffer all targets together; perspective-correct nearest visible surface.

    Triangles crossing the camera near plane are clipped in 3D before projection.
    """
    height,width=int(camera['height']),int(camera['width'])
    depth=np.full((height,width),np.inf)
    labels=np.full((height,width),-1,dtype=int)
    ids=[]
    bindings=[b for b in contract['targets'] if b['target_id'] in state['targets']]
    if contract.get('context'):
        from copy import deepcopy
        assets=dict(assets);state=deepcopy(state)
        assets['__context']={'scene':contract['context']}
        state['targets']['__context']={'vertices':[v for mesh in contract['context']['meshes'] for v in mesh['vertices']]}
        bindings.append({'target_id':'__context','asset_id':'__context'})
    for target_index,binding in enumerate(bindings):
        tid=binding['target_id'];ids.append(tid)
        asset=assets[binding['asset_id']]
        vertices=np.asarray(state['targets'][tid]['vertices'])
        xy,z=project(vertices,camera)
        offset=0
        for mesh in asset['scene']['meshes']:
            for triangle in mesh['triangles']:
                idx=np.asarray(triangle)+offset
                near=1e-6
                if np.all(z[idx]>=near):
                    pieces=[(xy[idx],z[idx])]
                elif np.all(z[idx]<near):
                    continue
                else:
                    polygon=[(vertices[j],z[j]) for j in idx];clipped=[]
                    for previous,current in zip(polygon[-1:]+polygon[:-1],polygon):
                        pv,pz=previous;cv,cz=current
                        if (pz>=near)!=(cz>=near):
                            u=(near-pz)/(cz-pz);clipped.append(pv+u*(cv-pv))
                        if cz>=near:clipped.append(cv)
                    pieces=[project([clipped[0],clipped[i],clipped[i+1]],camera) for i in range(1,len(clipped)-1)]
                for p,zt in pieces:
                    x0=max(0,int(math.floor(p[:,0].min())));x1=min(width,int(math.ceil(p[:,0].max())))
                    y0=max(0,int(math.floor(p[:,1].min())));y1=min(height,int(math.ceil(p[:,1].max())))
                    if x0>=x1 or y0>=y1:continue
                    denominator=(p[1,1]-p[2,1])*(p[0,0]-p[2,0])+(p[2,0]-p[1,0])*(p[0,1]-p[2,1])
                    if abs(denominator)<1e-12:continue
                    yy,xx=np.mgrid[y0:y1,x0:x1].astype(float);xx+=.5;yy+=.5
                    a=((p[1,1]-p[2,1])*(xx-p[2,0])+(p[2,0]-p[1,0])*(yy-p[2,1]))/denominator
                    b=((p[2,1]-p[0,1])*(xx-p[2,0])+(p[0,0]-p[2,0])*(yy-p[2,1]))/denominator
                    c=1-a-b; inside=(a>=0)&(b>=0)&(c>=0)
                    inv=a/zt[0]+b/zt[1]+c/zt[2]
                    candidate=np.divide(1,inv,out=np.full_like(inv,np.inf),where=inside&(inv>0))
                    nearer=candidate<depth[y0:y1,x0:x1]
                    depth[y0:y1,x0:x1][nearer]=candidate[nearer]
                    labels[y0:y1,x0:x1][nearer]=target_index
            offset+=len(mesh['vertices'])
    masks={tid:labels==i for i,tid in enumerate(ids) if tid!='__context'}
    return (masks,depth) if return_depth else masks
