"""Trusted full-surface triangle intersection diagnostic (not agent input).
AABB/sphere broad phase and triangle SAT; normal shared-edge/point contact is separated from strict transverse
interior crossings. Reports all tested frames, tolerance and sample face pairs.
"""
import numpy as np
from scipy.spatial import cKDTree

def intersections(x,faces,eps=1e-8):
    tri=x[faces];centers=tri.mean(1);radius=np.linalg.norm(tri-centers[:,None],axis=-1).max(1)
    pairs=cKDTree(centers).query_pairs(2*radius.max()+eps,output_type='ndarray')
    if not len(pairs):return dict(count=0,pairs=[])
    d=np.linalg.norm(centers[pairs[:,0]]-centers[pairs[:,1]],axis=1);pairs=pairs[d<=radius[pairs[:,0]]+radius[pairs[:,1]]+eps]
    shared=np.sum(faces[pairs[:,0],:,None]==faces[pairs[:,1],None,:],axis=(1,2));pairs=pairs[shared<2]  # Shared-edge facets cannot strictly straddle each other's planes.
    hits=[];proper=[]
    for first in range(0,len(pairs),4096):
        ids=pairs[first:first+4096];a=tri[ids[:,0]];b=tri[ids[:,1]]
        overlap=np.all(np.minimum(a.max(1),b.max(1))>=np.maximum(a.min(1),b.min(1))-eps,axis=1);ids=ids[overlap];a=a[overlap];b=b[overlap]
        if not len(ids):continue
        ea=np.roll(a,-1,axis=1)-a;eb=np.roll(b,-1,axis=1)-b;na=np.cross(ea[:,0],ea[:,1]);nb=np.cross(eb[:,0],eb[:,1]);axes=np.concatenate([na[:,None],nb[:,None],np.cross(ea[:,:,None],eb[:,None,:]).reshape(-1,9,3),np.cross(na[:,None],ea),np.cross(nb[:,None],eb)],axis=1)
        length=np.linalg.norm(axes,axis=-1);axes/=np.maximum(length[...,None],1e-30)
        pa=np.einsum('nai,nvi->nav',axes,a);pb=np.einsum('nai,nvi->nav',axes,b);sep=(pa.max(-1)<pb.min(-1)-eps)|(pb.max(-1)<pa.min(-1)-eps);hit=~np.any(sep&(length>1e-20),axis=1)
        shared_one=np.any(faces[ids[:,0],:,None]==faces[ids[:,1],None,:],axis=(1,2));hits.extend(ids[hit&~shared_one].tolist())
        n1=na/np.maximum(np.linalg.norm(na,axis=-1)[:,None],1e-30);n2=nb/np.maximum(np.linalg.norm(nb,axis=-1)[:,None],1e-30);d1=np.einsum('ni,nvi->nv',n1,b-a[:,0,None]);d2=np.einsum('ni,nvi->nv',n2,a-b[:,0,None]);crossing=hit&(d1.min(1)<-eps)&(d1.max(1)>eps)&(d2.min(1)<-eps)&(d2.max(1)>eps);# Mutual plane straddle alone is insufficient for triangles sharing
        # one vertex: their line intervals can touch at that vertex only.
        direction=np.cross(n1,n2);direction/=np.maximum(np.linalg.norm(direction,axis=-1)[:,None],1e-30)
        def interval(t,dist):
            nxt=np.roll(t,-1,axis=1);dn=np.roll(dist,-1,axis=1);den=dist-dn
            alpha=np.divide(dist,den,out=np.zeros_like(dist),where=np.abs(den)>1e-30)
            point=t+alpha[...,None]*(nxt-t)
            valid=(alpha>=0)&(alpha<=1)&(np.abs(den)>1e-30)
            value=np.einsum('nvi,ni->nv',point,direction)
            return np.min(np.where(valid,value,np.inf),axis=1),np.max(np.where(valid,value,-np.inf),axis=1)
        alo,ahi=interval(a,d2);blo,bhi=interval(b,d1)
        crossing&=(np.minimum(ahi,bhi)-np.maximum(alo,blo)>eps)
        proper.extend(ids[crossing].tolist())
    return dict(count=len(hits),proper_crossing_count=len(proper),proper_pairs=proper[:30],pairs=hits[:30],tolerance_m=eps,candidates=len(pairs))

def audit(states,faces):
    result=[]
    for i,x in enumerate(states):result.append(dict(frame=i,**intersections(x,faces)))
    return dict(frames=len(states),total_intersecting_pairs=sum(x['count'] for x in result),proper_crossing_pairs=sum(x.get('proper_crossing_count',0) for x in result),frames_with_intersection=sum(x['count']>0 for x in result),rows=result,method='Sphere/AABB broad phase and triangle SAT. Strict transverse crossings require positive-length overlap of plane-intersection intervals and include pairs sharing one vertex; shared-edge pairs cannot strictly straddle and are skipped. Normal shared-vertex contacts omitted from contact-only counts. 10 nm tolerance. Coplanar contact candidates need interpretation; coincident adjacent-face foldover is outside this transverse diagnostic.')
