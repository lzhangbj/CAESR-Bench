"""Closed convex meshes, exact volume centroids, deterministic boundary samples."""
import math
import numpy as np
from scipy.spatial import ConvexHull

def mesh(shape,size):
 x,y,z=np.array(size)
 if shape=='triangle':
  xy=np.array([[-.52*x,-.45*y],[.48*x,-.33*y],[-.18*x,.55*y]])
  xy-=xy.mean(axis=0)
  vertices=np.array([[a,b,c] for c in [-z/2,z/2] for a,b in xy])
 else:vertices=np.array(np.meshgrid(*[[-a/2,a/2] for a in size],indexing='ij')).reshape(3,-1).T
 hull=ConvexHull(vertices);faces=hull.simplices.copy()
 for i,f in enumerate(faces):
  if np.dot(np.cross(vertices[f[1]]-vertices[f[0]],vertices[f[2]]-vertices[f[0]]),hull.equations[i,:3])<0:faces[i]=f[[0,2,1]]
 return vertices,faces,hull

def samples(v,f,spacing):
 points=[]
 if len(v)==8:
  size=np.ptp(v,axis=0);center=v.mean(0)
  for axis in range(3):
   other=[a for a in range(3) if a!=axis]
   grid=np.array(np.meshgrid(*[np.linspace(-size[a]/2,size[a]/2,math.ceil(size[a]/spacing)+1) for a in other],indexing='ij')).reshape(2,-1).T
   for sign in [-1,1]:
    p=np.zeros((len(grid),3));p[:,axis]=sign*size[axis]/2;p[:,other]=grid;points.extend(p+center)
  return np.unique(np.round(points,7),axis=0)
 for tri in v[f]:
  n=max(1,math.ceil(max(np.linalg.norm(tri[1]-tri[0]),np.linalg.norm(tri[2]-tri[0]),np.linalg.norm(tri[2]-tri[1]))/spacing))
  for i in range(n+1):
   for j in range(n+1-i):points.append(tri[0]+i/n*(tri[1]-tri[0])+j/n*(tri[2]-tri[0]))
 return np.unique(np.round(points,7),axis=0)

def write_obj(path,v,f):
 path.write_text('\n'.join(['v '+' '.join(map(str,p)) for p in v]+['f '+' '.join(str(int(j)+1) for j in tri) for tri in f])+'\n')

def geo(path,p):
 path.write_text(f'PGEOMETRY V5\nNPoints {len(p)} NPrims 0\nNPointGroups 0 NPrimGroups 0\nNPointAttrib 0 NVertexAttrib 0 NPrimAttrib 0 NAttrib 0\nPointAttrib\n'+''.join('%.9g %.9g %.9g 1 ()\n'%tuple(row) for row in p)+'beginExtra\nendExtra\n')

def yaw_matrix(a):
 c,s=np.cos(a),np.sin(a)
 return np.array([[c,-s,0],[s,c,0],[0,0,1.]])

def components(bodies,height=1.8):
 walls=[('floor',[0,0,-.04],[2.96,1.36,.08]),('left_wall',[-1.44,0,height/2],[.08,1.36,height]),('right_wall',[1.44,0,height/2],[.08,1.36,height]),('front_wall',[0,-.64,height/2],[2.8,.08,height]),('rear_wall',[0,.64,height/2],[2.8,.08,height])]
 result=[dict(name=n,role='wall',shape='box',position=p,size=s,yaw=0,density=1000.) for n,p,s in walls]
 result += [dict(name=n,role='paddle',shape='box',position=[x,0,height/2],size=[.1,1.20,height],yaw=0,density=1000.,direction=direction) for n,x,direction in [('left_paddle',-1.23,1),('right_paddle',1.23,-1)]]
 result += [dict(**b,role='float') for b in bodies]
 return result

def contact_mesh(v,f,levels=4):
 """Subdivide planar faces without changing the closed solid or its mass."""
 vertices=[np.array(x) for x in v];faces=np.array(f,dtype=int)
 for _ in range(levels):
  midpoints={};new=[]
  def midpoint(a,b):
   key=tuple(sorted((int(a),int(b))))
   if key not in midpoints:
    midpoints[key]=len(vertices);vertices.append((vertices[a]+vertices[b])/2)
   return midpoints[key]
  for a,b,c in faces:
   ab,bc,ca=midpoint(a,b),midpoint(b,c),midpoint(c,a)
   new.extend([(a,ab,ca),(ab,b,bc),(ca,bc,c),(ab,bc,ca)])
  faces=np.array(new,dtype=int)
 return np.array(vertices),faces

def inertia(vertices,faces,density):
 # Integrate signed tetrahedra (origin,a,b,c) exactly; coordinates are COM centered.
 volume=0.;first=np.zeros(3);second=np.zeros((3,3))
 for tri in vertices[faces]:
  vol=np.linalg.det(tri)/6;s=tri.sum(0);volume+=vol;first+=vol*s/4;second+=vol*(np.outer(s,s)+tri.T@tri)/20
 center=first/volume;second-=volume*np.outer(center,center)
 return volume*density,center,density*(np.trace(second)*np.eye(3)-second)
