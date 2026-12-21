"""Area sampling clipped to a box enclosing every eligible measured input ray.

Unknown giant outside surfaces must not starve the finite precision sample set.
Triangles crossing the box are clipped, not dropped based on their vertices.
"""
import numpy as np


def clip_polygon(polygon, axis, value, lower):
    out=[]
    for start,end in zip(polygon,polygon[1:]+polygon[:1]):
        a=(start[axis]>=value) if lower else (start[axis]<=value)
        b=(end[axis]>=value) if lower else (end[axis]<=value)
        if a:out.append(start)
        if a!=b:
            t=(value-start[axis])/(end[axis]-start[axis])
            out.append(start+t*(end-start))
    return out


def sample_bounded(vertices, faces, lower, upper, count=60000, seed=41417):
    vertices,faces=np.asarray(vertices),np.asarray(faces)
    lower,upper=np.asarray(lower),np.asarray(upper)
    chunks=[]
    for ff in np.array_split(faces,max(1,(len(faces)+65535)//65536)):
        tri=vertices[ff];lo=tri.min(1);hi=tri.max(1)
        outside=(hi<lower).any(1)|(lo>upper).any(1)
        inside=(lo>=lower).all(1)&(hi<=upper).all(1)
        chunks.append(tri[inside])
        boundary=[]
        for triangle in tri[~outside&~inside]:
            polygon=list(triangle)
            for axis in range(3):
                polygon=clip_polygon(polygon,axis,lower[axis],True)
                polygon=clip_polygon(polygon,axis,upper[axis],False)
                if len(polygon)<3:break
            boundary.extend([polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1))
        if boundary:chunks.append(np.asarray(boundary))
    tri=np.concatenate(chunks)
    if not len(tri):return np.empty((0,3))
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    if area.sum()<=0:return np.empty((0,3))
    rng=np.random.default_rng(seed);indices=rng.choice(len(tri),count,p=area/area.sum())
    chosen=tri[indices];u=np.sqrt(rng.random(count));v=rng.random(count)
    return ((1-u[:,None])*chosen[:,0]+(u*(1-v))[:,None]*chosen[:,1]+(u*v)[:,None]*chosen[:,2])
