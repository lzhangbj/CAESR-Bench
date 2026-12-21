"""Frozen dimensionless mesh and public bending geometry."""
import numpy as np
L=.16
THICK=.003
MU=300000.
FORCE=MU*THICK*L
class Mesh:
 def __init__(self,n=17,soft=True):
  self.n=n; self.soft=soft
  self.X=np.array([(x,y,0.) for y in np.linspace(-.5,.5,n) for x in np.linspace(-.5,.5,n)])
  tris=[]
  for j in range(n-1):
   for i in range(n-1):
    a=j*n+i;b=a+1;c=a+n;d=c+1
    tris.extend([(a,b,d),(a,d,c)] if (i+j)%2==0 else [(a,b,c),(b,d,c)])
  self.tri=np.array(tris)
  D=np.stack([self.X[self.tri[:,1],:2]-self.X[self.tri[:,0],:2],self.X[self.tri[:,2],:2]-self.X[self.tri[:,0],:2]],axis=2)
  self.inv=np.linalg.inv(D);self.area=np.linalg.det(D)/2
  x,y=self.X[:,0],self.X[:,1]
  self.grips=[np.flatnonzero((x==-.5)&(abs(y)<=.251)),np.flatnonzero((x==.5)&(abs(y)<=.251)),np.flatnonzero((y==-.5)&(abs(x)<=.251)),np.flatnonzero((y==.5)&(abs(x)<=.251))]
  self.free=np.setdiff1d(np.arange(len(self.X)),np.concatenate(self.grips))
  # Discrete isotropic shell bending, from normal jumps across shared edges.
  edges={}; pairs=[]; weights=[]
  for ti,face in enumerate(tris):
   for ia,ib in [(face[0],face[1]),(face[1],face[2]),(face[2],face[0])]:
    e=tuple(sorted((ia,ib)))
    if e in edges:
     tj=edges[e]; pairs.append((tj,ti));weights.append(3*np.sum((self.X[ia]-self.X[ib])**2)/(self.area[ti]+self.area[tj]))
    else:edges[e]=ti
  self.hinges=np.array(pairs);self.bw=np.array(weights)*(THICK/L)**2/3
  self.H=np.zeros(len(tris));self.x=self.X.copy();self.q=0.;self.logs=[]
