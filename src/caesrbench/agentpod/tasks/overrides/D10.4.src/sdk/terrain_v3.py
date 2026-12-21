"""Known rigid forest road; identical height surface for contact and appearance."""
import numpy as np
from numba import njit
ROCKS=np.array([(5.0,0.8,0.09,0.75,0.55),(7.0,-0.7,0.12,0.7,0.6),(10.0,0.85,0.1,0.8,0.65),(12.0,-0.85,0.13,0.9,0.6),(15.0,0.5,0.08,0.6,0.6),(18.0,-0.7,0.12,0.8,0.6),(22.0,0.8,0.1,0.9,0.65)])
@njit(cache=True)
def sample(x,y):
    h=0.025*np.sin(0.6*x)*np.sin(1.1*y)+0.035*np.sin(0.35*x)
    dx=0.015*np.cos(0.6*x)*np.sin(1.1*y)+0.01225*np.cos(0.35*x)
    dy=0.0275*np.sin(0.6*x)*np.cos(1.1*y)
    for cx,cy,a,sx,sy in ROCKS:
        u=(x-cx)/sx;v=(y-cy)/sy
        e=a*np.exp(-u**4-v**4)
        h+=e;dx+=e*(-4*u**3/sx);dy+=e*(-4*v**3/sy)
    slope=0.08*np.exp(-((x-15)/4)**2)
    h+=slope*y;dx+=slope*y*(-2*(x-15)/16);dy+=slope
    n=np.array([-dx,-dy,1.0]);n/=np.linalg.norm(n)
    return h,n

def height(x,y):
    x,y=np.broadcast_arrays(x,y)
    return np.array([sample(float(a),float(b))[0] for a,b in zip(x.flat,y.flat)]).reshape(x.shape)

@njit(cache=True)
def support(x,y,radius,hx=1.0,hy=0.0):
    # Five-point longitudinal tire-envelope approximation; ONE pneumatic patch.
    best=-1e+30;bx=x;by=y
    for offset in (-0.18,-0.09,0.0,0.09,0.18):
        h,_=sample(x+offset*hx,y+offset*hy)
        effective=h-(radius-np.sqrt(radius*radius-offset*offset))
        if effective>best:best=effective;bx=x+offset*hx;by=y+offset*hy
    _,n=sample(bx,by)
    return best,n
