"""Bounded geometric crossing-curve length, independent of triangle footprint.

This diagnostic measures transverse surface intersections, not enclosed volume or
penetration depth. Collinear overlapping segments are unioned before measuring.
Coplanar and tangent contact, ordinary adjacency and continuous time are excluded.
"""
import numpy as np

VERSION='d3-horse-crossing-curves-v1'


def _intervals(tri, distances, direction, epsilon):
    points=[];valid=[]
    for i,j in ((0,1),(1,2),(2,0)):
        a=distances[:,i];b=distances[:,j];den=a-b
        t=np.divide(a,den,out=np.zeros_like(a),where=np.abs(den)>epsilon)
        points.append(tri[:,i]+t[:,None]*(tri[:,j]-tri[:,i]))
        valid.append((a*b<0)&(np.abs(den)>epsilon))
        points.append(tri[:,i]);valid.append(np.abs(a)<=epsilon)
    points=np.stack(points,axis=1);valid=np.stack(valid,axis=1)
    projected=np.einsum('nki,ni->nk',points,direction)
    low=np.where(valid,projected,np.inf).min(1)
    high=np.where(valid,projected,-np.inf).max(1)
    first=points[np.arange(len(points)),valid.argmax(1)]
    origin=first-np.einsum('ni,ni->n',first,direction)[:,None]*direction
    return low,high,origin


def triangle_segments(a,b,epsilon):
    """Closed triangle/plane intervals; caller resolves tangent edge contacts."""
    na=np.cross(a[:,1]-a[:,0],a[:,2]-a[:,0]);nb=np.cross(b[:,1]-b[:,0],b[:,2]-b[:,0])
    na/=np.maximum(np.linalg.norm(na,axis=1)[:,None],1e-30)
    nb/=np.maximum(np.linalg.norm(nb,axis=1)[:,None],1e-30)
    direction=np.cross(na,nb);angle=np.linalg.norm(direction,axis=1)
    direction/=np.maximum(angle[:,None],1e-30)
    da=np.einsum('nki,ni->nk',a-b[:,None,0],nb)
    db=np.einsum('nki,ni->nk',b-a[:,None,0],na)
    al,ah,origin=_intervals(a,da,direction,epsilon);bl,bh,_=_intervals(b,db,direction,epsilon)
    low=np.maximum(al,bl);high=np.minimum(ah,bh)
    valid=(angle>1e-8)&np.isfinite(low)&np.isfinite(high)&(high-low>epsilon)
    segments=np.zeros((len(a),2,3));segments[valid,0]=origin[valid]+low[valid,None]*direction[valid]
    segments[valid,1]=origin[valid]+high[valid,None]*direction[valid]
    return segments,valid,da,db,na,nb


def union_length(segments,epsilon):
    """Union collinear intervals; deterministic tolerance is in physical units."""
    groups={}
    for a,b in segments:
        direction=b-a;length=np.linalg.norm(direction)
        if length<=epsilon:continue
        direction/=length
        axis=int(np.argmax(np.abs(direction)))
        if direction[axis]<0:direction=-direction
        origin=a-np.dot(a,direction)*direction
        key=(*np.round(direction/1e-7).astype(np.int64),*np.round(origin/epsilon).astype(np.int64))
        groups.setdefault(key,[]).append(sorted((float(np.dot(a,direction)),float(np.dot(b,direction)))))
    total=0.;pieces=0
    for intervals in groups.values():
        intervals.sort();low,high=intervals[0]
        for a,b in intervals[1:]:
            if a<=high+epsilon:high=max(high,b)
            else:total+=high-low;pieces+=1;low,high=a,b
        total+=high-low;pieces+=1
    return float(total),pieces


def measure(mesh,character_length_m,*,max_faces=200000,max_pairs=1000000,include_segments=False):
    L=float(character_length_m)
    if not np.isfinite(L) or L<=0:raise ValueError('Positive character length required')
    vertices=np.asarray(mesh['vertices'],float);faces=np.asarray(mesh['triangles'])
    if (vertices.ndim!=2 or vertices.shape[1]!=3 or not np.isfinite(vertices).all()
        or faces.ndim!=2 or faces.shape[1]!=3 or faces.dtype.kind not in 'iu'
        or not len(faces) or faces.min()<0 or faces.max()>=len(vertices)):raise ValueError('Invalid crossing surface')
    base=dict(version=VERSION,character_length_m=L,curve_length_m=None,length_fraction=None,tested_pairs=0,
              exclusions=['Ordinary two-face edge adjacency','Coplanar and tangent contact','Solid containment',
                          'Between-query crossings; no continuous-time proof'],
              limitation='Crossing-curve length is not penetration depth, enclosed volume or anatomical validity.')
    if len(faces)>max_faces:return dict(base,status='unresolved_face_budget')
    epsilon=L*1e-9;weld_epsilon=L*1e-9
    tri=vertices[faces];area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)/2
    tri=tri[area>L*L*1e-14]
    if not len(tri):return dict(base,status='unresolved_collapsed_surface')
    _,weld=np.unique(np.round(tri.reshape(-1,3)/weld_epsilon),axis=0,return_inverse=True);wf=weld.reshape(-1,3)
    vertex_count=int(weld.max())+1
    edges=np.sort(np.concatenate([wf[:,[0,1]],wf[:,[1,2]],wf[:,[2,0]]]),axis=1)
    edge_keys,edge_counts=np.unique(edges[:,0]*vertex_count+edges[:,1],return_counts=True)
    low=tri.min(1);high=tri.max(1);center=(low+high)/2;nodes=[]
    def build(ids):
        i=len(nodes);lo=low[ids].min(0);hi=high[ids].max(0);nodes.append([lo,hi,ids,None])
        if len(ids)>16:
            axis=np.argmax(hi-lo);order=ids[np.argsort(center[ids,axis],kind='stable')];cut=len(order)//2
            nodes[i][2]=None;nodes[i][3]=(build(order[:cut]),build(order[cut:]))
        return i
    # Only built when a curve lies exactly on a tessellation edge.
    edge_thirds=None
    def transversal(ids,distances,other_normals,other_origins):
        nonlocal edge_thirds
        good=(distances.min(1)<-epsilon)&(distances.max(1)>epsilon)
        for i in np.flatnonzero(~good):
            on=np.flatnonzero(np.abs(distances[i])<=epsilon)
            if len(on)!=2:continue
            if edge_thirds is None:
                edge_thirds={}
                for face,points in zip(wf,tri):
                    for u,v,w in ((0,1,2),(1,2,0),(2,0,1)):
                        edge_thirds.setdefault(tuple(sorted((int(face[u]),int(face[v])))),[]).append(points[w])
            key=tuple(sorted(int(wf[ids[i],j]) for j in on))
            d=(np.asarray(edge_thirds[key])-other_origins[i])@other_normals[i]
            good[i]=d.min()<-epsilon and d.max()>epsilon
        return good
    build(np.arange(len(tri)));stack=[(0,0)];tested=0;segments=[]
    while stack:
        i,j=stack.pop();a,b=nodes[i],nodes[j]
        if np.any(a[0]>b[1]+epsilon) or np.any(b[0]>a[1]+epsilon):continue
        if a[2] is not None and b[2] is not None:
            aa,bb=np.meshgrid(a[2],b[2],indexing='ij');aa=aa.ravel();bb=bb.ravel()
            keep=aa<bb if i==j else aa!=bb;aa=aa[keep];bb=bb[keep]
            keep=np.all(low[aa]<=high[bb]+epsilon,axis=1)&np.all(low[bb]<=high[aa]+epsilon,axis=1)
            # A crossing may coincide with tessellation vertices or edges on
            # both sheets. Exclude only ordinary two-face edge adjacency;
            # a welded crossing edge has four incident faces and is retained.
            matches=np.any(wf[aa,:,None]==wf[bb,None,:],axis=2)
            shared=matches.sum(1)
            edge_pairs=np.flatnonzero(keep&(shared==2))
            if len(edge_pairs):
                endpoints=wf[aa[edge_pairs]][matches[edge_pairs]].reshape(-1,2)
                endpoints.sort(axis=1)
                keys=endpoints[:,0]*vertex_count+endpoints[:,1]
                keep[edge_pairs] &= edge_counts[np.searchsorted(edge_keys,keys)]>2
            # Reject vertex-only adjacency only when a separating face plane
            # proves the intersection is confined to that vertex. This avoids
            # spending the pair budget on a high-valence, noncrossing fan.
            vertex_pairs=np.flatnonzero(keep&(shared==1))
            if len(vertex_pairs):
                x=tri[aa[vertex_pairs]];y=tri[bb[vertex_pairs]]
                nx=np.cross(x[:,1]-x[:,0],x[:,2]-x[:,0]);ny=np.cross(y[:,1]-y[:,0],y[:,2]-y[:,0])
                nx/=np.maximum(np.linalg.norm(nx,axis=1)[:,None],1e-30)
                ny/=np.maximum(np.linalg.norm(ny,axis=1)[:,None],1e-30)
                dx=np.einsum('nki,ni->nk',x-y[:,None,0],ny)
                dy=np.einsum('nki,ni->nk',y-x[:,None,0],nx)
                def possible(d):
                    return ((d.min(1)<-epsilon)&(d.max(1)>epsilon))|((np.abs(d)<=epsilon).sum(1)>=2)
                keep[vertex_pairs] &= possible(dx)&possible(dy)
            aa=aa[keep];bb=bb[keep]
            if tested+len(aa)>max_pairs:return dict(base,status='unresolved_pair_budget',tested_pairs=tested+len(aa))
            tested+=len(aa)
            if not len(aa):continue
            seg,good,da,db,na,nb=triangle_segments(tri[aa],tri[bb],epsilon)
            ids=np.flatnonzero(good)
            if len(ids):
                good[ids] &= transversal(aa[ids],da[ids],nb[ids],tri[bb[ids],0])
                good[ids] &= transversal(bb[ids],db[ids],na[ids],tri[aa[ids],0])
                segments.extend(seg[good])
        elif i==j:
            l,r=a[3];stack.extend([(l,l),(l,r),(r,r)])
        elif a[2] is None:stack.extend((c,j) for c in a[3])
        else:stack.extend((i,c) for c in b[3])
    segments=np.asarray(segments).reshape(-1,2,3)
    length,pieces=union_length(segments,L*1e-8)
    result=dict(base,status='measured_transverse_crossing_curves',tested_pairs=tested,
                curve_length_m=length,length_fraction=length/L,raw_segments=len(segments),union_intervals=pieces)
    if include_segments:result['segments']=segments.tolist()
    return result
