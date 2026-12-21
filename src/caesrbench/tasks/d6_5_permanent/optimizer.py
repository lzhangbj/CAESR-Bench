"""Dense inverse BFGS with rank-two O(n^2) updates, strong-Wolfe search.
Used to polish soft shell equilibria; acceptance still checks physical residuals.
"""
import numpy as np
from scipy.optimize import line_search
from types import SimpleNamespace
import warnings

def polish(fun,initial,gtol=2e-11,maxiter=5000):
 x=initial.copy();f,g=fun(x);H=np.eye(len(x));old_old=None;message='Iteration limit'
 cached_x=x.copy();cached_f=f;cached_g=g.copy()
 def evaluate(v):
  nonlocal cached_x,cached_f,cached_g
  if not np.array_equal(v,cached_x):cached_x=v.copy();cached_f,cached_g=fun(v)
  return cached_f,cached_g
 for k in range(maxiter):
  if np.max(abs(g))<=gtol:message='Gradient tolerance';break
  p=-H@g;slope=float(g@p)
  if not np.isfinite(slope) or slope>=0:H=np.eye(len(x));p=-g;slope=-float(g@g)
  with warnings.catch_warnings():
   warnings.simplefilter('ignore');ls=line_search(lambda v:evaluate(v)[0],lambda v:evaluate(v)[1],x,p,gfk=g,old_fval=f,old_old_fval=old_old,c1=1e-4,c2=.9,maxiter=30)
  rate=ls[0]
  if rate is None:
   rate=1.
   for _ in range(45):
    fn,gn=evaluate(x+rate*p)
    if np.isfinite(fn) and fn<=f+1e-4*rate*slope:break
    rate*=.5
   else:message='Line search could not improve';break
  xn=x+rate*p;fn,gn=evaluate(xn);s=xn-x;y=gn-g;sy=float(s@y)
  if np.max(abs(s))<1e-13*(1+np.max(abs(x))):message="No representable progress";break
  if sy>1e-14*np.linalg.norm(s)*np.linalg.norm(y) and sy>0:
   Hy=H@y;rho=1/sy
   H+=(rho+rho*rho*float(y@Hy))*np.outer(s,s)-rho*(np.outer(s,Hy)+np.outer(Hy,s))
  old_old=f;x=xn;f=fn;g=gn.copy()
 else:k=maxiter-1
 return SimpleNamespace(x=x,nit=k+1,message=message,fun=f,jac=g)
