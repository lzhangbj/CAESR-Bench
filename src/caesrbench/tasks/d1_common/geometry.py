"""Deterministic surface sampling and exact triangle queries, without Blender."""
import heapq
import numpy as np


def arrays(capture):
    vertices,faces=[],[];offset=0
    for mesh in capture['meshes']:
        v=np.asarray(mesh['vertices'],dtype=float);f=np.asarray(mesh['triangles'],dtype=np.int64)
        vertices.append(v);faces.append(f+offset);offset+=len(v)
    return np.concatenate(vertices),np.concatenate(faces)


def sample(vertices, faces, count=5000, seed=7103):
    tri=np.asarray(vertices)[np.asarray(faces)]
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    if not np.isfinite(tri).all() or area.sum()<=0:raise ValueError('Invalid surface')
    rng=np.random.default_rng(seed);ids=rng.choice(len(tri),count,p=area/area.sum())
    u=np.sqrt(rng.random(count));v=rng.random(count)
    return (1-u[:,None])*tri[ids,0]+(u*(1-v))[:,None]*tri[ids,1]+(u*v)[:,None]*tri[ids,2]


def closest_triangles(p,tri):
    """Nearest point to each triangle: plane interior or closest of three edges."""
    a,b,c=tri[:,0],tri[:,1],tri[:,2];ab=b-a;ac=c-a;ap=p-a
    d00=np.einsum('ij,ij->i',ab,ab);d01=np.einsum('ij,ij->i',ab,ac)
    d11=np.einsum('ij,ij->i',ac,ac);d20=np.einsum('ij,ij->i',ap,ab);d21=np.einsum('ij,ij->i',ap,ac)
    denom=d00*d11-d01*d01
    good=denom>1e-30;safe=np.where(good,denom,1)
    v=(d11*d20-d01*d21)/safe;w=(d00*d21-d01*d20)/safe
    inside=good&(v>=0)&(w>=0)&(v+w<=1)
    plane=a+v[:,None]*ab+w[:,None]*ac
    candidates=[]
    for start,end in ((a,b),(b,c),(c,a)):
        edge=end-start;dd=np.einsum('ij,ij->i',edge,edge)
        t=np.clip(np.einsum('ij,ij->i',p-start,edge)/np.maximum(dd,1e-300),0,1)
        candidates.append(start+t[:,None]*edge)
    candidates.append(plane)
    pts=np.stack(candidates,axis=1);dist=np.sum((pts-p)**2,axis=2);dist[~inside,3]=np.inf
    return pts[np.arange(len(tri)),np.argmin(dist,axis=1)]


class Surface:
    """AABB tree with exact leaf triangle projections, bounded leaf allocations."""
    def __init__(self,vertices,faces):
        self.tri=np.asarray(vertices,dtype=float)[np.asarray(faces,dtype=np.int64)]
        if self.tri.ndim!=3 or self.tri.shape[1:]!=(3,3) or not len(self.tri) or not np.isfinite(self.tri).all():raise ValueError('Invalid reference triangles')
        self.accelerator=None
        try:
            from mathutils.bvhtree import BVHTree
            self.accelerator=('blender',BVHTree.FromPolygons(np.asarray(vertices).tolist(),np.asarray(faces).tolist(),all_triangles=True))
        except ImportError:
            try:
                import trimesh,rtree
                self.accelerator=('trimesh',trimesh.Trimesh(vertices=vertices,faces=faces,process=False))
            except ImportError:pass
        if self.accelerator is not None:return
        self.nodes=[];centers=self.tri.mean(1)
        def build(ids):
            t=self.tri[ids];lo=t.min((0,1));hi=t.max((0,1));idx=len(self.nodes);self.nodes.append(None)
            if len(ids)<=24:self.nodes[idx]=(lo,hi,ids,None)
            else:
                axis=np.argmax(np.ptp(centers[ids],axis=0));ordered=ids[np.argsort(centers[ids,axis],kind='stable')];mid=len(ids)//2
                left,right=build(ordered[:mid]),build(ordered[mid:]);self.nodes[idx]=(lo,hi,None,(left,right))
            return idx
        build(np.arange(len(self.tri)))
    def query(self,points):
        points=np.asarray(points,dtype=float)
        if self.accelerator is not None:
            kind,tree=self.accelerator
            if kind=='blender':
                from mathutils import Vector
                return np.asarray([tuple(tree.find_nearest(Vector(p))[0]) for p in points])
            import trimesh
            return np.concatenate([trimesh.proximity.closest_point(tree,chunk)[0] for chunk in np.array_split(points,max(1,(len(points)+255)//256))])
        result=[]
        for p in points:
            best=np.inf;answer=None;queue=[(0.,0)]
            while queue:
                bound,idx=heapq.heappop(queue)
                if bound>best:continue
                lo,hi,ids,children=self.nodes[idx]
                if ids is not None:
                    near=closest_triangles(p,self.tri[ids]);d=np.sum((near-p)**2,axis=1);j=np.argmin(d)
                    if d[j]<best:best=d[j];answer=near[j]
                else:
                    for child in children:
                        a,b,_,_=self.nodes[child];delta=np.maximum(np.maximum(a-p,p-b),0);lower=float(delta@delta)
                        if lower<=best:heapq.heappush(queue,(lower,child))
            result.append(answer)
        return np.asarray(result)
    def distance(self,points):return np.linalg.norm(np.asarray(points)-self.query(points),axis=1)
