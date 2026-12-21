"""Public fixed-grid environment solver, extracted unchanged from qualified v8.
Material response is supplied by a plugin; no reference material imported.
"""
import numpy as np
from scipy.optimize import minimize
from .mesh import Mesh
from .optimizer import polish
SOLVER_SCALE=.1
def spring_force(weights, offset):
 return weights@offset if hasattr(weights, "tocsr") else weights[:,None]*offset

class Equilibrium(Mesh):
 def __init__(self,n=17,plastic=True,hardening=.08,yield_stress=.16,linear_hardening=.2):
  super().__init__(n,False)
  # Distributed displacement boundary in four thin material bands. Not rigid clamps.
  x,y=self.X[:,:2].T;eps=1e-8
  self.regions=[np.flatnonzero(x<=-.375+eps),np.flatnonzero(x>=.375-eps),np.flatnonzero((y<=-.375+eps)&(abs(x)<.375-eps)),np.flatnonzero((y>=.375-eps)&(abs(x)<.375-eps))]
  self.bound=np.unique(np.concatenate(self.regions));self.mass=np.zeros(len(x))
  for j in range(3):np.add.at(self.mass,self.tri[:,j],self.area/3)
  self.mass/=self.mass.sum();self.frames=[];self.lasttarget=None;self.lastforces=np.zeros_like(self.x)
 def solve(self,target=None,perturb=0.,commit=True,gauge=None,forces=None,springs=None):
  x=self.x.copy();mask=np.ones_like(x,dtype=bool);forces=np.zeros_like(x) if forces is None else np.array(forces).copy();projected=target is None and gauge is None and springs is None
  if target is not None:
   mask[self.bound]=False;x=self.x+(target-(self.x if self.lasttarget is None else self.lasttarget));x[~mask]=target[~mask]
  elif gauge is not None:
   ia,ib,ic=gauge;ex=x[ib]-x[ia];ex/=np.linalg.norm(ex);ez=np.cross(ex,x[ic]-x[ia]);ez/=np.linalg.norm(ez);ey=np.cross(ez,ex);rot=np.column_stack([ex,ey,ez]);origin=x[ia].copy();x=(x-origin)@rot;forces=forces@rot
   mask[ia]=False;mask[ib,1:]=False;mask[ic,2]=False
  fixed=x.copy();ids=np.flatnonzero(mask.ravel())
  if projected:
   centered=x-self.mass@x;modes=[]
   for axis in np.eye(3):modes.append((self.mass[:,None]*np.broadcast_to(axis,x.shape)).ravel())
   for axis in np.eye(3):modes.append((self.mass[:,None]*np.cross(axis,centered)).ravel())
   Q=np.linalg.qr(np.array(modes).T)[0]
   project=lambda z:z-Q@(Q.T@z)
   def unpack(v):return fixed+project(v).reshape(x.shape)
   initial=np.zeros(x.size)
   if perturb:initial=project(np.random.default_rng(65).normal(size=x.size)*perturb)
  else:
   def unpack(v):
    z=fixed.copy();z.ravel()[ids]=v;return z
   initial=x.ravel()[ids].copy()
   if perturb:initial+=np.random.default_rng(65).normal(size=len(ids))*perturb
  def gradient(g):return project(g.ravel()) if projected else g.ravel()[ids]
  def fun(v):
   z=unpack(v);t=self.tri;u=z[t[:,1],:2]-z[t[:,0],:2];w=z[t[:,2],:2]-z[t[:,0],:2]
   # 3D membrane: a negative XY projection is not a physical inversion.
   # Actual degeneracy is rejected by the positive surface metric in energy().
   E,g,i=self.energy(z,relative=True)
   if springs is not None:
    weights,anchors=springs;offset=z-anchors;sf=spring_force(weights,offset);E+=.5*np.sum(offset*sf);g=g+sf
   return E-np.sum(forces*z),gradient(g-forces)
  r=minimize(fun,initial,jac=True,method='L-BFGS-B',options=dict(gtol=1e-8*SOLVER_SCALE,ftol=1e-15,maxiter=1500,maxls=40,maxcor=30))
  x=unpack(r.x);E,g,info=self.energy(x);g=g if springs is None else g+spring_force(springs[0],x-springs[1]);res=float(np.max(abs(gradient(g-forces))))
  if res>(2e-6*SOLVER_SCALE):
   r=minimize(fun,r.x,jac=True,method='CG',options=dict(gtol=1e-8*SOLVER_SCALE,maxiter=1500));x=unpack(r.x);E,g,info=self.energy(x);g=g if springs is None else g+spring_force(springs[0],x-springs[1]);res=float(np.max(abs(gradient(g-forces))))
  if (2e-6*SOLVER_SCALE)<res<.001:
   r=minimize(fun,r.x,jac=True,method='L-BFGS-B',options=dict(gtol=1e-9*SOLVER_SCALE,ftol=0.,maxiter=6000,maxls=50,maxcor=40));x=unpack(r.x);E,g,info=self.energy(x);g=g if springs is None else g+spring_force(springs[0],x-springs[1]);res=float(np.max(abs(gradient(g-forces))))
  if (res>(2e-6*SOLVER_SCALE) or (target is None and springs is None and not np.any(forces) and res>1e-10)) and len(initial)<2500:
   r=polish(fun,r.x,gtol=2e-11*SOLVER_SCALE,maxiter=5000)
   x=unpack(r.x);E,g,info=self.energy(x);g=g if springs is None else g+spring_force(springs[0],x-springs[1]);res=float(np.max(abs(gradient(g-forces))))
  if res>(2e-6*SOLVER_SCALE):
   def hessp(v,p):
    h=(2e-6*SOLVER_SCALE)/max(np.linalg.norm(p),1e-12)
    return (fun(v+h*p)[1]-fun(v-h*p)[1])/(2*h)
   r=minimize(fun,r.x,jac=True,hessp=hessp,method='trust-krylov',options=dict(gtol=2e-8*SOLVER_SCALE,maxiter=800,initial_trust_radius=.01,max_trust_radius=.2))
   x=unpack(r.x);E,g,info=self.energy(x);g=g if springs is None else g+spring_force(springs[0],x-springs[1]);res=float(np.max(abs(gradient(g-forces))))
  if info is None:raise RuntimeError('Invalid trial geometry at accepted point')
  if res>(2e-6*SOLVER_SCALE):raise RuntimeError(f'Equilibrium failed {res}, frame {len(self.frames)}, pose {target is not None}, {r.message}')
  reaction=float(np.max(abs((g-forces).ravel()-project((g-forces).ravel())))) if projected else float(np.max(abs((g-forces)[~mask]))) if np.any(~mask) else 0.
  if target is None and gauge is not None:x=x@rot.T+origin
  if commit:
   self.commit(x,info);self.lasttarget=None if target is None else target.copy()
  return x,info,dict(residual=res,constrained_gradient=reaction,iterations=int(r.nit),energy=E,gauge='centroid and rotation' if projected else 'patch' if target is not None else 'six point coordinates')
 def _advance(self,target=None,forces=None,depth=0,perturb=0.):
  previous=(self.x if self.lasttarget is None else self.lasttarget).copy() if target is not None else self.lastforces.copy()
  try:
   result=self.solve(target=target,forces=forces,perturb=perturb)
   self.lastforces=np.zeros_like(self.x) if forces is None else np.array(forces).copy()
   result[2]['adaptive_substeps']=1
   return result
  except RuntimeError:
   if depth>=6:raise
   if target is not None:
    first=self.advance(target=(previous+target)/2,depth=depth+1);second=self.advance(target=target,depth=depth+1)
   else:
    requested=np.zeros_like(self.x) if forces is None else np.array(forces)
    first=self.advance(forces=(previous+requested)/2,depth=depth+1);second=self.advance(forces=requested,depth=depth+1,perturb=perturb)
   second[2]['adaptive_substeps']+=first[2]['adaptive_substeps'];return second

 def advance(self,target=None,forces=None,depth=0,perturb=0.):
  # Only the outer increment owns rollback; successful recursive substeps retain order.
  checkpoint=self.checkpoint() if depth==0 else None
  try:return self._advance(target=target,forces=forces,depth=depth,perturb=perturb)
  except Exception:
   if checkpoint is not None:self.restore(checkpoint)
   raise
