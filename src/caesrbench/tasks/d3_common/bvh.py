"""Deterministic triangle BVH for private rigid-mesh clearance queries."""
import heapq
import numpy as np
from caesrbench.domains.d3_geometry import ray_hits,surface_distance


class Surface:
    def __init__(self,mesh,*,check_solid=True):
        self.tri=np.asarray(mesh['vertices'])[np.asarray(mesh['triangles'])]
        self.low=self.tri.min(1);self.high=self.tri.max(1);self.centers=(self.low+self.high)/2;self.nodes=[]
        # CAD OBJ often duplicates geometric vertices across face groups.
        self.solid=None
        if check_solid:
            _,inverse=np.unique(np.round(self.tri.reshape(-1,3),9),axis=0,return_inverse=True)
            faces=inverse.reshape(-1,3);edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
            _,counts=np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)
            self.solid=bool(len(counts) and np.all(counts==2))
        self._build(np.arange(len(self.tri)))

    def _build(self,ids):
        index=len(self.nodes);low=self.low[ids].min(0);high=self.high[ids].max(0);self.nodes.append([low,high,None,None])
        if len(ids)<=16:self.nodes[index][2]=ids
        else:
            axis=int(np.argmax(high-low));order=ids[np.argsort(self.centers[ids,axis],kind='stable')];middle=len(order)//2
            self.nodes[index][3]=(self._build(order[:middle]),self._build(order[middle:]))
        return index

    def _mesh(self,ids):
        tri=self.tri[ids]
        return {'vertices':tri.reshape(-1,3),'triangles':np.arange(len(tri)*3).reshape(-1,3)}

    def inside(self,point):
        direction=np.array([1.,.173,.317]);stack=[0];hits=[];point=np.asarray(point)
        while stack:
            low,high,ids,children=self.nodes[stack.pop()];a=(low-point)/direction;b=(high-point)/direction
            if max(0.,float(np.minimum(a,b).max()))>float(np.maximum(a,b).min()):continue
            if ids is None:stack.extend(children)
            else:hits.extend(ray_hits(self._mesh(ids),[point],[direction])[0].tolist())
        if not hits:return False
        h=np.sort(hits);return bool(np.count_nonzero(np.r_[True,np.diff(h)>1e-7])%2)

    def distance(self,point):
        point=np.asarray(point);best=float('inf');queue=[(0.,0)]
        while queue:
            bound,index=heapq.heappop(queue)
            if bound>=best:continue
            low,high,ids,children=self.nodes[index]
            if ids is not None:best=min(best,float(surface_distance([self._mesh(ids)],[point])[0]))
            else:
                for child in children:
                    low,high,_,_=self.nodes[child];d=float(np.linalg.norm(np.maximum(0,np.maximum(low-point,point-high))))
                    if d<best:heapq.heappush(queue,(d,child))
        return best

    def distances(self,points,*,chunk_points=256):
        """Exact nearest-triangle distances, bounded vector batches.

        A nearby leaf supplies a conservative vertex upper bound; exact AABB lower bounds prune
        branches that cannot improve the current upper bound. Point/triangle
        arrays are at most chunk_points ×48×3 (16 triangle vertices); no
        point×whole-mesh allocation.
        Scalar distance remains an independent parity reference.
        """
        points=np.asarray(points,dtype=float)
        if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():
            raise ValueError('Distance points must be finite Nx3')
        if type(chunk_points) is not int or not 1<=chunk_points<=4096:
            raise ValueError('Distance batch bound')
        # Preserve scalar legacy behavior for degenerate leaves. Normal capture
        # geometry is nondegenerate; malformed/degenerate input gets no new
        # invented finite distance from the vertex-bound seed.
        edge1=self.tri[:,1]-self.tri[:,0];edge2=self.tri[:,2]-self.tri[:,0]
        normal=np.cross(edge1,edge2)
        gram=np.einsum('ij,ij->i',edge1,edge1)*np.einsum('ij,ij->i',edge2,edge2)-np.einsum('ij,ij->i',edge1,edge2)**2
        if np.any(np.einsum('ij,ij->i',normal,normal)==0) or np.any(gram==0):
            with np.errstate(divide='ignore',invalid='ignore'):
                return np.asarray([self.distance(p) for p in points])
        answer=np.full(len(points),np.inf)
        for start in range(0,len(points),chunk_points):
            p=points[start:start+chunk_points];best=np.full(len(p),np.inf)
            # Seed a valid upper bound from vertices in one nearby leaf.
            # This approximate lookup never chooses the answer: exact traversal
            # below still visits every box that can improve its bound.
            seeds=[(0,np.arange(len(p)))]
            while seeds:
                index,selected=seeds.pop();_,_,ids,children=self.nodes[index]
                if ids is not None:
                    d=p[selected,None,:]-self.tri[ids].reshape(-1,3)
                    best[selected]=np.einsum('pti,pti->pt',d,d).min(1)
                else:
                    left,right=children
                    def seed_bound(child):
                        lo,hi,_,_=self.nodes[child];d=np.maximum(0,np.maximum(lo-p[selected],p[selected]-hi));return np.einsum('ij,ij->i',d,d)
                    near_left=seed_bound(left)<=seed_bound(right)
                    for child,subset in ((left,selected[near_left]),(right,selected[~near_left])):
                        if len(subset):seeds.append((child,subset))
            stack=[(0,np.arange(len(p)))]
            while stack:
                index,selected=stack.pop();low,high,ids,children=self.nodes[index]
                delta=np.maximum(0,np.maximum(low-p[selected],p[selected]-high))
                selected=selected[np.einsum('ij,ij->i',delta,delta)<best[selected]]
                if not len(selected):continue
                if ids is not None:
                    tri=self.tri[ids];a,b,c=tri[:,0],tri[:,1],tri[:,2];ab=b-a;ac=c-a
                    normal=np.cross(ab,ac);norm2=np.einsum('ij,ij->i',normal,normal)
                    d00=np.einsum('ij,ij->i',ab,ab);d01=np.einsum('ij,ij->i',ab,ac);d11=np.einsum('ij,ij->i',ac,ac);den=d00*d11-d01*d01
                    if np.any(norm2==0) or np.any(den==0):
                        # Preserve historical scalar treatment of degenerate
                        # leaves (a NaN leaf never improves the upper bound).
                        with np.errstate(divide='ignore',invalid='ignore'):
                            distance=surface_distance([self._mesh(ids)],p[selected])
                        distance=np.where(np.isnan(distance),np.inf,distance)
                        best[selected]=np.minimum(best[selected],distance*distance)
                        continue
                    ap=p[selected,None,:]-a;sd=np.einsum('pti,ti->pt',ap,normal)
                    projected=ap-normal[None,:,:]*(sd/norm2)[:,:,None]
                    d20=np.einsum('pti,ti->pt',projected,ab);d21=np.einsum('pti,ti->pt',projected,ac)
                    u=(d11*d20-d01*d21)/den;v=(d00*d21-d01*d20)/den
                    value=np.where((u>=0)&(v>=0)&(u+v<=1),sd*sd/norm2,np.inf)
                    for a,b in ((a,b),(b,c),(c,a)):
                        edge=b-a;d=p[selected,None,:]-a
                        t=np.clip(np.einsum('pti,ti->pt',d,edge)/np.einsum('ti,ti->t',edge,edge),0,1)
                        d=d-t[:,:,None]*edge;value=np.minimum(value,np.einsum('pti,pti->pt',d,d))
                    best[selected]=np.minimum(best[selected],value.min(1))
                else:
                    stack.extend((child,selected) for child in children)
            answer[start:start+len(p)]=np.sqrt(best)
        return answer

    def intersections(self,point,direction):
        point=np.asarray(point);direction=np.asarray(direction);stack=[0];hits=[];moving=direction!=0
        while stack:
            low,high,ids,children=self.nodes[stack.pop()]
            if np.any(point[~moving]<low[~moving]-1e-10) or np.any(point[~moving]>high[~moving]+1e-10):continue
            a=(low[moving]-point[moving])/direction[moving];b=(high[moving]-point[moving])/direction[moving]
            if max(0.,float(np.minimum(a,b).max()))>float(np.maximum(a,b).min()):continue
            if ids is None:stack.extend(children)
            else:hits.extend(ray_hits(self._mesh(ids),[point],[direction])[0].tolist())
        if not hits:return np.array([])
        h=np.sort(hits);return h[np.r_[True,np.diff(h)>1e-7]]

    def heights(self,xy,zmax=1000001.):
        hits=[self.intersections([*p,zmax],[0,0,-1]) for p in xy]
        return np.array([zmax-h[0] if len(h) else np.nan for h in hits]),np.array([len(h) for h in hits])
