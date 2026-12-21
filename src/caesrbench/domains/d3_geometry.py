"""Public geometry utilities. No source labels, case generators or scorers."""
import numpy as np
from .animated_scene import rotation


def mesh(vertices,triangles,color=(.65,.68,.72)):
    v=np.asarray(vertices,dtype=float);f=np.asarray(triangles,dtype=int)
    n=np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]])
    lengths=np.linalg.norm(n,axis=1)
    if not np.isfinite(v).all() or np.any(lengths<=1e-12):raise ValueError('Degenerate mesh')
    return dict(vertices=v.tolist(),triangles=f.tolist(),normals=np.repeat((n/lengths[:,None])[:,None,:],3,axis=1).tolist(),materials=[0]*len(f))


def scene(meshes):
    return dict(version='mesh-capture-v1-dev',meshes=meshes,
        materials=[dict(color=[.65,.68,.72],roughness=.7,metallic=0)],lights=[],
        environment=dict(color=[1.,1.,1.],strength=1.),cameras=[])


def box(size,center=(0,0,0)):
    x,y,z=np.asarray(size)/2
    v=np.array([[-x,-y,-z],[x,-y,-z],[x,y,-z],[-x,y,-z],[-x,-y,z],[x,-y,z],[x,y,z],[-x,y,z]])+center
    return mesh(v,[[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])


def grid(heights,extent):
    h=np.asarray(heights,dtype=float);ny,nx=h.shape
    x=np.linspace(extent[0],extent[1],nx);y=np.linspace(extent[2],extent[3],ny)
    xx,yy=np.meshgrid(x,y);v=np.stack([xx,yy,h],axis=-1).reshape(-1,3);faces=[]
    for j in range(ny-1):
        for i in range(nx-1):
            a=j*nx+i;faces.extend([[a,a+1,a+nx+1],[a,a+nx+1,a+nx]])
    return mesh(v,faces)


def transformed(m,matrix):
    v=np.asarray(m['vertices']);h=np.c_[v,np.ones(len(v))]
    return mesh((h@np.asarray(matrix).T)[:,:3],m['triangles'])


def ray_hits(m,origins,directions):
    """All positive ray/triangle intersections, bounded per ray (no NxMx3 array)."""
    v=np.asarray(m['vertices']);tri=v[np.asarray(m['triangles'])];a=tri[:,0];e1=tri[:,1]-a;e2=tri[:,2]-a
    result=[]
    for o,d in zip(np.asarray(origins),np.asarray(directions)):
        h=np.cross(np.broadcast_to(d,e2.shape),e2);det=np.einsum('ij,ij->i',e1,h)
        valid=np.abs(det)>1e-12;inv=np.divide(1.,det,out=np.zeros_like(det),where=valid)
        s=o-a;u=np.einsum('ij,ij->i',s,h)*inv;q=np.cross(s,e1)
        w=np.einsum('ij,j->i',q,d)*inv;t=np.einsum('ij,ij->i',e2,q)*inv
        hit=valid&(u>=-1e-9)&(w>=-1e-9)&(u+w<=1+1e-9)&(t>1e-9)
        values=np.sort(t[hit]);values=values[np.r_[True,np.diff(values)>1e-7]] if len(values) else values
        result.append(values)
    return result


def heights(m,xy,zmax=1e6):
    xy=np.asarray(xy);origins=np.c_[xy,np.full(len(xy),zmax)]
    hits=ray_hits(m,origins,np.tile([0,0,-1],(len(xy),1)))
    return np.array([zmax-h[0] if len(h) else np.nan for h in hits]),np.array([len(h) for h in hits])


def inside(meshes,points):
    p=np.asarray(points);answer=np.zeros(len(p),dtype=bool)
    direction=np.tile(np.array([1.,.173,.317]),(len(p),1))
    for m in meshes: answer |= np.array([len(h)%2==1 for h in ray_hits(m,p,direction)])
    return answer


def edges(m):
    f=np.asarray(m['triangles']);return np.unique(np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1),axis=0)


def projection(record,points):
    p=np.asarray(points,dtype=float);matrix=np.asarray(record['world_from_camera'])
    q=(p-matrix[:3,3])@matrix[:3,:3]
    if record['model']=='perspective':
        if np.any(q[:,2]<=record.get('near',.001)):raise ValueError('Point behind projection plane')
        q=q[:,:2]/q[:,2,None]
    else:q=q[:,:2]
    return q*np.array(record['scale'])+record['center']


def camera(identifier,width=128,height=128,eye=(3,-4,3),target=(0,0,0),span=5,model='orthographic'):
    eye=np.asarray(eye,dtype=float);f=np.asarray(target)-eye;f/=np.linalg.norm(f)
    reference=np.array([0,0,1.]) if abs(f[2])<.99 else np.array([0,1.,0])
    right=np.cross(f,reference);right/=np.linalg.norm(right);down=np.cross(f,right)
    matrix=np.eye(4);matrix[:3,:3]=np.column_stack([right,down,f]);matrix[:3,3]=eye
    return dict(id=identifier,model=model,width=width,height=height,world_from_camera=matrix.tolist(),
        scale=[width/span,height/span],center=[width/2,height/2],near=.001)


def surface_distance(meshes,points):
    """Exact point-to-triangle distance, streamed one point at a time."""
    vertices=[]
    for m in meshes:vertices.extend(np.asarray(m['vertices'])[np.asarray(m['triangles'])].tolist())
    tri=np.asarray(vertices);a,b,c=tri[:,0],tri[:,1],tri[:,2];ab=b-a;ac=c-a
    normals=np.cross(ab,ac);norm2=np.einsum('ij,ij->i',normals,normals)
    d00=np.einsum('ij,ij->i',ab,ab);d01=np.einsum('ij,ij->i',ab,ac);d11=np.einsum('ij,ij->i',ac,ac);den=d00*d11-d01*d01
    result=[]
    for p in points:
        ap=p-a;sd=np.einsum('ij,ij->i',ap,normals);projected=ap-normals*(sd/norm2)[:,None]
        d20=np.einsum('ij,ij->i',projected,ab);d21=np.einsum('ij,ij->i',projected,ac)
        u=(d11*d20-d01*d21)/den;v=(d00*d21-d01*d20)/den
        interior=(u>=0)&(v>=0)&(u+v<=1);best=np.where(interior,sd*sd/norm2,np.inf)
        for start,end in ((a,b),(b,c),(c,a)):
            edge=end-start;t=np.clip(np.einsum('ij,ij->i',p-start,edge)/np.einsum('ij,ij->i',edge,edge),0,1)
            delta=p-start-t[:,None]*edge;best=np.minimum(best,np.einsum('ij,ij->i',delta,delta))
        result.append(float(np.sqrt(best.min())))
    return np.asarray(result)
