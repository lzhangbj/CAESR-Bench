"""Known planar compliant-chain components and a generic midpoint driver.

Contains no chain/wheel contact response or parameter defaults. The caller must
supply a contact callback. Full conditioned reset state is supplied externally.
"""
import math
from dataclasses import dataclass
import numpy as np
from numba import njit

@dataclass
class ComponentConfig:
 nodes:int=58
 pitch:float=.06
 teeth:int=20
 spacing:float=.54
 height:float=.72
 roller:float=.011
 tooth_radius:float=.018
 root_radius:float=.177
 idler_radius:float=.072
 node_mass:float=.025
 link_k:float=220000.
 link_c:float=24.
 hinge_k:float=.002
 hinge_c:float=.008
 inertia:float=.018
 drag:float=.008
 idler_mass:float=.45
 idler_k:float=55.
 idler_c:float=1.5
 idler_rest:float=.20
 idler_inertia:float=.0018
 dt:float=.000005
 fps:int=48
 duration:float=8.
 @property
 def radius(self):return self.pitch/(2*math.sin(math.pi/self.teeth))


def component_parameters(c):
 return np.array([c.pitch,c.teeth,c.spacing,c.height,c.roller,c.tooth_radius,c.root_radius,c.idler_radius,c.node_mass,c.link_k,c.link_c,c.inertia,c.drag,c.idler_mass,c.idler_k,c.idler_c,c.idler_rest,c.idler_inertia,c.radius,c.hinge_k,c.hinge_c],dtype=np.float64)

@njit(cache=True,nogil=True)
def known_forces(x,v,p):
 n=len(x)
 pitch,nt,space,height,rr,tr,root,ir,mass,lk,lc,I,drag,im,ik,ic,iz,ii,R,bk,bc=p;nt=int(nt)
 f=np.empty_like(x);f[:,0]=0.;f[:,1]=-mass*9.81
 links=0.
 for i in range(n):
  j=(i+1)%n;dx=x[j,0]-x[i,0];dz=x[j,1]-x[i,1];l=math.sqrt(dx*dx+dz*dz);nx=dx/l;nz=dz/l
  tension=lk*(l-pitch)+lc*((v[j,0]-v[i,0])*nx+(v[j,1]-v[i,1])*nz)
  f[i,0]+=tension*nx;f[i,1]+=tension*nz;f[j,0]-=tension*nx;f[j,1]-=tension*nz;links=max(links,abs(l/pitch-1))
 for i in range(n):
  prev=(i-1)%n;j=(i+1)%n;dx0=x[i,0]-x[prev,0];dz0=x[i,1]-x[prev,1];dx1=x[j,0]-x[i,0];dz1=x[j,1]-x[i,1];l0=math.sqrt(dx0*dx0+dz0*dz0);l1=math.sqrt(dx1*dx1+dz1*dz1);ux0=dx0/l0;uz0=dz0/l0;ux1=dx1/l1;uz1=dz1/l1
  alpha=math.atan2(ux0*uz1-uz0*ux1,ux0*ux1+uz0*uz1);om0=(ux0*(v[i,1]-v[prev,1])-uz0*(v[i,0]-v[prev,0]))/l0;om1=(ux1*(v[j,1]-v[i,1])-uz1*(v[j,0]-v[i,0]))/l1;moment=-bk*alpha-bc*(om1-om0)
  fx=-moment*uz1/l1;fz=moment*ux1/l1;f[j,0]+=fx;f[j,1]+=fz;f[i,0]-=fx;f[i,1]-=fz
  fx=moment*uz0/l0;fz=-moment*ux0/l0;f[i,0]+=fx;f[i,1]+=fz;f[prev,0]-=fx;f[prev,1]-=fz
 return f,links

@njit(cache=True,nogil=True)
def derivative(x,v,a,w,iv,spin,controls,p,t,contact_fn,contact_parameters):
 n=len(x)
 pitch,nt,space,height,rr,tr,root,ir,mass,lk,lc,I,drag,im,ik,ic,iz,ii,R,bk,bc=p;nt=int(nt)
 f,links=known_forces(x,v,p)
 tau=np.zeros(3);spin_tau=np.zeros(n)
 idlerfz,stats,contact=contact_fn(x,v,a,w,iv,spin,p,contact_parameters,f,tau,spin_tau)
 diagnostic=np.array([stats[0],links,stats[1],stats[2],tau[0],tau[1],idlerfz,stats[3]])
 drive=np.interp(t,controls[:,0],controls[:,1]);brake=np.interp(t,controls[:,0],controls[:,2])
 tau[0]=(tau[0]+drive-drag*w[0])/I;tau[1]=(tau[1]-brake*math.tanh(w[1]/.06)-drag*w[1])/I;tau[2]=(tau[2]-.001*w[2])/ii
 accel=f/mass;ids=np.array([iv[1],(idlerfz-im*9.81-ik*(iv[0]-iz)-ic*iv[1])/im]);sr=(spin_tau-.000002*spin)/(.5*mass*rr*rr)
 return accel,tau,ids,sr,diagnostic,contact

@njit(cache=True,nogil=True)
def evolve(x0,v0,a0,w0,id0,spin0,controls,p,frames,stride,dt,contact_fn,contact_parameters,start_time=0.):
 n=len(x0);x=x0.copy();v=v0.copy();a=a0.copy();w=w0.copy();iv=id0.copy();spin=spin0.copy()
 xs=np.empty((frames,n,2));vs=np.empty_like(xs);aa=np.empty((frames,3));ww=np.empty_like(aa);ids=np.empty((frames,2));spins=np.empty((frames,n));diag=np.empty((frames,8));contacts=np.empty((frames,n,3),np.int16)
 for step in range((frames-1)*stride+1):
  t=start_time+step*dt;dv,dw,di,ds,dd,ct=derivative(x,v,a,w,iv,spin,controls,p,t,contact_fn,contact_parameters)
  if step%stride==0:
   k=step//stride;xs[k]=x;vs[k]=v;aa[k]=a;ww[k]=w;ids[k]=iv;spins[k]=spin;diag[k]=dd;contacts[k]=ct
  if step==(frames-1)*stride:break
  xm=x+.5*dt*v;vm=v+.5*dt*dv;am=a+.5*dt*w;wm=w+.5*dt*dw;im=iv+.5*dt*di;sm=spin+.5*dt*ds
  dv,dw,di,ds,dd,ct=derivative(xm,vm,am,wm,im,sm,controls,p,t+.5*dt,contact_fn,contact_parameters)
  x+=dt*vm;v+=dt*dv;a+=dt*wm;w+=dt*dw;iv+=dt*di;spin+=dt*ds
 return xs,vs,aa,ww,ids,spins,diag,contacts

STATE_KEYS = ('x','v','angle','omega','idler','spin')
OUTPUT_KEYS = STATE_KEYS + ('diagnostics','contacts')

@njit(cache=True,nogil=True)
def no_contact(x,v,a,w,iv,spin,p,q,f,tau,spin_tau):
 """Explicit disconnected example; does not transmit forces or constrain motion."""
 return 0.,np.zeros(4),np.full((len(x),3),-1,np.int16)

class Simulator:
 """Stateful callback-driven driver. All public state arrays are copied on reset/output."""
 def __init__(self, config, contact_fn, contact_parameters):
  if config.dt<=0 or config.fps<=0 or config.duration<0:
   raise ValueError('dt/fps must be positive and duration nonnegative')
  self.config=config
  self.p=component_parameters(config)
  self.callback=contact_fn
  self.q=np.asarray(contact_parameters,dtype=np.float64).copy()
  if self.q.ndim!=1 or not np.isfinite(self.q).all():
   raise ValueError('contact parameters must be a finite 1D array')
  self.state=None
  self.frame=0
  self.stride=max(1,round(1/(config.fps*config.dt)))
  self.dt=1/(config.fps*self.stride)

 def reset(self, state):
  shapes=((self.config.nodes,2),(self.config.nodes,2),(3,),(3,),(2,),(self.config.nodes,))
  values=[np.array(state[k],dtype=np.float64,copy=True) for k in STATE_KEYS]
  if any(v.shape!=shape or not np.isfinite(v).all() for v,shape in zip(values,shapes)):
   raise ValueError('invalid reset shape or nonfinite state')
  self.state=values
  self.frame=0
  return self.output()

 def output(self):
  if self.state is None:raise RuntimeError('reset required')
  return {k:v.copy() for k,v in zip(STATE_KEYS,self.state)} | {'time':self.frame/self.config.fps}

 def step(self, controls, frames=1):
  if self.state is None:raise RuntimeError('reset required')
  if not isinstance(frames,int) or isinstance(frames,bool) or frames<1:
   raise ValueError('frames must be a positive integer')
  ctrl=np.asarray(controls,dtype=np.float64)
  if ctrl.ndim!=2 or ctrl.shape[1]!=3 or len(ctrl)<2 or not np.isfinite(ctrl).all():
   raise ValueError('controls must be a finite K x 3 array, K >= 2')
  if np.any(np.diff(ctrl[:,0])<=0) or np.any(ctrl[:,2]<0):
   raise ValueError('control times must increase and brake must be nonnegative')
  start=self.frame/self.config.fps;end=(self.frame+frames)/self.config.fps
  if ctrl[0,0]>start or ctrl[-1,0]<end:
   raise ValueError('controls must cover the entire requested interval')
  result=evolve(*self.state,ctrl,self.p,frames+1,self.stride,self.dt,self.callback,self.q,start)
  if not all(np.isfinite(v).all() for v in result[:6]):
   raise FloatingPointError('nonfinite rollout; state not advanced')
  self.state=[v[-1].copy() for v in result[:6]]
  times=(self.frame+np.arange(frames+1))/self.config.fps
  self.frame+=frames
  return dict(zip(OUTPUT_KEYS,result)) | {'time':times}
