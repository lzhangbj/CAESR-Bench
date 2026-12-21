"""Bounded nonlocal surface-crossing diagnostic with explicit unresolved status.

Coplanar touch is not a volumetric crossing. Adjacent faces and the published
rest-neighbourhood envelope are excluded; collapsed-area checks remain separate.
"""
import numpy as np


def crossings(a,b,epsilon=1e-7,exemptions=()):
    def directed(edges,tri):
        starts=edges;ends=np.roll(edges,-1,axis=1);direction=ends-starts
        e1=tri[:,1]-tri[:,0];e2=tri[:,2]-tri[:,0];h=np.cross(direction,e2[:,None,:]);den=np.einsum('ni,nki->nk',e1,h)
        normal_length=np.linalg.norm(np.cross(e1,e2),axis=1)[:,None]
        valid=np.abs(den)>1e-12*normal_length*np.linalg.norm(direction,axis=2);inv=np.divide(1.,den,out=np.zeros_like(den),where=valid);s=starts-tri[:,None,0,:]
        u=np.einsum('nki,nki->nk',s,h)*inv;q=np.cross(s,e1[:,None,:]);v=np.einsum('nki,nki->nk',direction,q)*inv;t=np.einsum('ni,nki->nk',e2,q)*inv
        hits=valid&(u>epsilon)&(v>epsilon)&(u+v<1-epsilon)&(t>epsilon)&(t<1-epsilon)
        points=starts+t[:,:,None]*direction
        for center,radius in exemptions:hits &= np.linalg.norm(points-np.asarray(center),axis=2)>radius
        return np.any(hits,axis=1)
    return directed(a,b)|directed(b,a)


def check(vertices,faces,rest,*,rest_exclusion_m=.015,max_pairs=200000,contact_regions=()):
    faces=np.asarray(faces);tri=np.asarray(vertices)[faces];neutral=np.asarray(rest)[faces];low=tri.min(1);high=tri.max(1);centers=(low+high)/2;nodes=[]
    directions=np.roll(tri,-1,axis=1)-tri;directions/=np.linalg.norm(directions,axis=2)[:,:,None]
    normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);normals/=np.linalg.norm(normals,axis=1)[:,None]
    edge_bounds=np.abs(directions).max(1);normal_bounds=np.abs(normals)
    dominant=np.argmax(normal_bounds,axis=1);orientation=dominant*2+(normals[np.arange(len(normals)),dominant]>=0)
    restlow=neutral.min(1);resthigh=neutral.max(1);area=np.linalg.norm(np.cross(neutral[:,1]-neutral[:,0],neutral[:,2]-neutral[:,0]),axis=1)/2
    def build(ids):
        i=len(nodes);lo=low[ids].min(0);hi=high[ids].max(0)
        shared={int(v) for v in faces[ids[0]] if np.all(np.any(faces[ids]==v,axis=1))}
        nodes.append([lo,hi,None,None,restlow[ids].max(0),resthigh[ids].min(0),shared,edge_bounds[ids].max(0),normal_bounds[ids].max(0)])
        if len(ids)<=16:nodes[i][2]=ids
        else:
            if orientation[ids].min()!=orientation[ids].max():
                order=ids[np.argsort(orientation[ids],kind='stable')];cuts=np.flatnonzero(np.diff(orientation[order]))+1;n=int(cuts[np.argmin(np.abs(cuts-len(order)/2))])
            else:
                axis=np.argmax(hi-lo);order=ids[np.argsort(centers[ids,axis],kind='stable')];n=len(order)//2
            nodes[i][3]=(build(order[:n]),build(order[n:]))
        return i
    exemptions=[(np.asarray(vertices)[r['surface_vertex_ids']].mean(0),r['radius_m']) for r in contact_regions]
    build(np.arange(len(faces)));stack=[(0,0)];pairs=0;hit=set();examples=[]
    while stack:
        i,j=stack.pop();a,b=nodes[i],nodes[j]
        if np.any(a[0]>b[1]) or np.any(b[0]>a[1]):continue
        # Safe group exclusions: every pair shares a vertex, or every possible
        # rest-AABB pair lies inside the already-published exclusion radius.
        # Max lower / min upper endpoints bound every pairwise box gap.
        if a[6].intersection(b[6]):continue
        # Bound every normalized edge/face dot product in both directions.
        # Parallel/coplanar groups cannot pass the crossing kernel's angle test.
        if np.dot(a[7],b[8])<=1e-12 and np.dot(b[7],a[8])<=1e-12:continue
        farthest=np.maximum(0,np.maximum(a[4]-b[5],b[4]-a[5]))
        if np.dot(farthest,farthest)<=rest_exclusion_m**2:continue
        if a[2] is not None and b[2] is not None:
            aa,bb=np.meshgrid(a[2],b[2],indexing='ij');aa=aa.ravel();bb=bb.ravel()
            ok=(aa<bb) if i==j else (aa!=bb);aa=aa[ok];bb=bb[ok]
            ok=np.all(low[aa]<=high[bb],axis=1)&np.all(low[bb]<=high[aa],axis=1)
            aa=aa[ok];bb=bb[ok]
            if not len(aa):continue
            adjacent=np.any(faces[aa,:,None]==faces[bb,None,:],axis=(1,2))
            gap=np.linalg.norm(np.maximum(0,np.maximum(restlow[aa]-resthigh[bb],restlow[bb]-resthigh[aa])),axis=1)
            ok=(~adjacent)&(gap>rest_exclusion_m);aa=aa[ok];bb=bb[ok];pairs+=len(aa)
            if pairs>max_pairs:return {'status':'unresolved','tested_pairs':pairs,'crossed_rest_area_fraction':None,'examples':examples}
            if len(aa):
                found=crossings(tri[aa],tri[bb],exemptions=exemptions);hit.update(aa[found].tolist());hit.update(bb[found].tolist())
                examples.extend([[int(x),int(y)] for x,y in zip(aa[found],bb[found])][:max(0,8-len(examples))])
        elif i==j:
            l,r=a[3];stack.extend([(l,l),(l,r),(r,r)])
        elif a[2] is None:
            stack.extend((child,j) for child in a[3])
        else:stack.extend((i,child) for child in b[3])
    return {'status':'measured','tested_pairs':pairs,'crossed_rest_area_fraction':float(area[list(hit)].sum()/area.sum()) if hit else 0.,'examples':examples}
