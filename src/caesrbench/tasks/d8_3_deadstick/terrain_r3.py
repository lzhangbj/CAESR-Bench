"""Natural ridge: public deterministic 5 m triangular heightfield, metres NEU.

Render and collision share these exact vertices and a fixed SW--NE diagonal.
The collision rule remains the conservative rotated-airframe world-axis box.
"""
import math
import numpy as np
STEP=5.
N_MIN,N_MAX=-1150.,-250.
E_MIN,E_MAX=-250.,750.
N=np.arange(N_MIN,N_MAX+STEP,STEP);E=np.arange(E_MIN,E_MAX+STEP,STEP)
n,e=np.meshgrid(N,E,indexing='ij')
u=(n+700)/450;v=(e-250)/500
r=np.sqrt(u*u+v*v)
envelope=np.maximum(0,1-r*r)**2
# Smooth low-frequency shoulders plus irregular ridgelines; zero at boundary.
def noise_field(k,seed):
    rng=np.random.default_rng(seed);values=rng.random((k+1,k+1))
    xx=(n-N_MIN)/(N_MAX-N_MIN)*k;yy=(e-E_MIN)/(E_MAX-E_MIN)*k
    ii=np.minimum(xx.astype(int),k-1);jj=np.minimum(yy.astype(int),k-1)
    fx=xx-ii;fy=yy-jj;fx=fx*fx*(3-2*fx);fy=fy*fy*(3-2*fy)
    return (1-fx)*((1-fy)*values[ii,jj]+fy*values[ii,jj+1])+fx*((1-fy)*values[ii+1,jj]+fy*values[ii+1,jj+1])
shape=(.52+.48*noise_field(9,830)+.20*noise_field(25,831)+.07*noise_field(65,832))
Z=envelope*shape
Z*=240/float(Z.max())
MAX_HEIGHT=float(Z.max())
VERSION='d83-natural-heightfield-short-process-20261101'

def height(north,east):
    if not (N_MIN<=north<N_MAX and E_MIN<=east<E_MAX):return 0.
    i=int((north-N_MIN)//STEP);j=int((east-E_MIN)//STEP)
    a=(north-N[i])/STEP;b=(east-E[j])/STEP
    if a>=b:return float((1-a)*Z[i,j]+(a-b)*Z[i+1,j]+b*Z[i+1,j+1])
    return float((1-b)*Z[i,j]+(b-a)*Z[i,j+1]+a*Z[i+1,j+1])

def maximum_under_box(north,east,hn,he):
    """Exact maximum of the PL surface on an axis-aligned rectangle.

    Extrema occur at cell vertices or intersections of rectangle edges and
    the grid/diagonals. Enumerate those points, not just the box centre.
    """
    x0=max(N_MIN,north-hn);x1=min(N_MAX,north+hn)
    y0=max(E_MIN,east-he);y1=min(E_MAX,east+he)
    if x0>x1 or y0>y1:return 0.
    xs=N[(N>=x0)&(N<=x1)];ys=E[(E>=y0)&(E<=y1)]
    points=[(x,y) for x in (x0,x1) for y in (y0,y1)]
    points += [(x,y) for x in xs for y in (y0,y1)]
    points += [(x,y) for x in (x0,x1) for y in ys]
    # Every diagonal has (east-E_MIN)-(north-N_MIN)=k*STEP.
    k0=math.ceil(((y0-E_MIN)-(x1-N_MIN))/STEP)
    k1=math.floor(((y1-E_MIN)-(x0-N_MIN))/STEP)
    for k in range(k0,k1+1):
        c=E_MIN-N_MIN+k*STEP
        for x in (x0,x1):
            y=x+c
            if y0<=y<=y1:points.append((x,y))
        for y in (y0,y1):
            x=y-c
            if x0<=x<=x1:points.append((x,y))
    best=max((height(x,y) for x,y in points),default=0.)
    if len(xs) and len(ys):
        i0=int(round((xs[0]-N_MIN)/STEP));j0=int(round((ys[0]-E_MIN)/STEP))
        best=max(best,float(Z[i0:i0+len(xs),j0:j0+len(ys)].max()))
    return best

def mesh():
    verts=[(float(x),float(-y),float(z)) for x,y,z in zip(n.ravel(),e.ravel(),Z.ravel())]
    faces=[];cols=len(E)
    for i in range(len(N)-1):
        for j in range(cols-1):
            a=i*cols+j;b=a+cols;c=b+1;d=a+1
            faces.extend(((a,c,b),(a,d,c)))
    return verts,faces

def public_spec():
    return dict(version=VERSION,north_bounds_m=[N_MIN,N_MAX],east_bounds_m=[E_MIN,E_MAX],grid_spacing_m=STEP,peak_height_m=MAX_HEIGHT,
        coordinates='north/east/up',diagonal='(i,j) to (i+1,j+1)',source='terrain_r3.py',
        collision='Maximum triangle height under world-axis bounding box of rotated body envelope; contact when envelope bottom reaches terrain')
