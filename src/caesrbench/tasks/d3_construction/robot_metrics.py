"""Area moments for validating robot reference regions before exterior scoring."""
import numpy as np


def surface_moments(mesh):
    vertices=mesh['vertices'];faces=mesh['triangles']
    total=0.;first=np.zeros(3);second=np.zeros((3,3))
    for start in range(0,len(faces),65536):
        tri=vertices[faces[start:start+65536]]
        area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)*.5
        summed=tri.sum(1);total+=float(area.sum());first+=(area[:,None]*summed/3).sum(0)
        moment=(np.einsum('ni,nj->nij',summed,summed)+np.einsum('nki,nkj->nij',tri,tri))/12
        second+=(area[:,None,None]*moment).sum(0)
    if not np.isfinite(total) or total<=0:raise ValueError('Degenerate robot region')
    centroid=first/total;covariance=second/total-np.outer(centroid,centroid)
    return {'area':total,'centroid':centroid,'covariance':covariance}
