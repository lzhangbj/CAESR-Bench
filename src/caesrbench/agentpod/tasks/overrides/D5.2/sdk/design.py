"""Scene review v3: physical mesh, controls and authored convex objects (SI, Z-up)."""
import numpy as np
import os
from scipy.spatial import ConvexHull
REFINEMENT=2
if REFINEMENT not in [1,2,4]:raise ValueError('supported mesh factors: 1, 2, 4')
NX,NY=30*REFINEMENT+1,22*REFINEMENT+1
DT=.00125
FPS=25
DURATION=6.
CASES={
 'D1_box_slow':dict(role='demo',shape='box',title='木块：缓拉基线',times=[0,.5,3.5,6],offsets=[[0,0,0],[0,0,0],[.18,0,.015],[.18,0,.015]]),
 'D2_box_diagonal':dict(role='demo',shape='box',title='木块：急拉、急停、变角度',times=[0,.5,.9,1.65,2.15,2.65,3.15,4.1,4.7,6],offsets=[[0,0,0],[0,0,0],[.26,.09,.018],[.26,.09,.018],[.12,-.09,.025],[.12,-.09,.025],[.28,-.14,.055],[.28,-.14,.055],[.16,.10,.02],[.16,.10,.02]],arcs={1:[0,.04,.015],3:[.03,0,.02],5:[0,.04,.02],7:[.04,0,.025]}),
 'D3_cylinder_arc':dict(role='demo',shape='cylinder',title='圆柱：连续转向与速度脉冲',times=[0,.5,1.,1.6,2.2,2.65,3.4,4.05,4.65,6],offsets=[[0,0,0],[0,0,0],[.24,-.12,.035],[.24,-.12,.035],[.14,.14,.055],[.28,.04,.025],[.28,.04,.025],[.10,-.12,.035],[.22,-.02,.015],[.22,-.02,.015]],arcs={1:[0,-.04,.025],3:[.07,0,.02],4:[.03,.02,.02],6:[-.02,.03,.02]}),
 'D4_ellipsoid_zigzag':dict(role='demo',shape='ellipsoid',title='椭球：抬升、变角度与反向拉动',times=[0,.5,1.,1.6,2.25,2.8,3.35,4.,4.65,6],offsets=[[0,0,0],[0,0,0],[.22,.12,.07],[.22,.12,.07],[.12,-.14,.025],[.28,-.04,.09],[.28,-.04,.09],[.12,.14,.025],[.24,.02,.04],[.24,.02,.04]],arcs={1:[0,.04,.025],3:[.05,0,.03],4:[0,.04,.02],6:[.04,0,.025]}),
 'T1_box_cross':dict(role='development_test',shape='box',title='木块：快慢交替与交叉拉扯',times=[0,.5,1.8,2.25,2.8,3.25,3.8,4.3,4.8,6],offsets=[[0,0,0],[0,0,0],[.12,.06,.02],[.28,-.10,.035],[.28,-.10,.035],[.08,.12,.025],[.08,.12,.025],[.27,.04,.045],[.17,-.10,.02],[.17,-.10,.02]],arcs={1:[0,.03,.01],2:[.02,0,.02],4:[.03,0,.02],6:[0,-.04,.02]}),
 'T2_cylinder_reverse':dict(role='development_test',shape='cylinder',title='圆柱：急停、回拉与再加速',times=[0,.5,.9,1.65,2.15,2.8,3.25,3.9,4.5,6],offsets=[[0,0,0],[0,0,0],[.27,.10,.025],[.27,.10,.025],[.06,-.12,.025],[.06,-.12,.025],[.28,-.03,.055],[.28,-.03,.055],[.14,.14,.02],[.14,.14,.02]],arcs={1:[0,.03,.02],3:[.03,0,.025],5:[0,-.04,.02],7:[.04,0,.02]})}
# '<withheld>' marks a quantity that is intentionally withheld (not a value); see TASK_DETAILS.md.
PHYSICS=dict(dt_s=DT,stretch_E=200000.,shear_E=500.,poisson=.3,density_kg_m3=200.,thickness_radius_m=.0006,extension_cubic_rate=100.,bending_E=10000.,attachment_stiffness_N_m=300.,contact_distance_m=.001,friction_velocity_m_s=.001,contact_stiffness=4e8,cloth_table_friction='<withheld>',cloth_object_friction='<withheld>',self_friction='<withheld>',object_table_friction='<withheld>',rigid_kappa=1e8,object_mass_kg=.15,solver_velocity_tol_m_s=.0001)

def cloth_mesh():
 x=np.array([[i*.022/REFINEMENT-.33,j*.022/REFINEMENT-.242,.003] for i in range(NX) for j in range(NY)])
 f=[]
 for i in range(NX-1):
  for j in range(NY-1):
   a=i*NY+j;f.extend([[a,a+NY,a+1],[a+1,a+NY,a+NY+1]])
 f=np.array(f,np.int32)
 grip=np.array([(NX-1)*NY+j for j in range(NY//2-2*REFINEMENT,NY//2+2*REFINEMENT+1,REFINEMENT)])
 return x,f,grip

def object_mesh(shape):
 if shape=='box':
  # Small rounded edges belong to both collision and render geometry.
  v=[]
  for sx in [-1,1]:
   for sy in [-1,1]:
    for sz in [-1,1]:
     center=np.array([sx*.057,sy*.042,sz*.037])
     for axis in range(3):
      for sign in [-1,1]:
       p=center.copy();p[axis]+=.003*sign;v.append(p)
  v=np.unique(np.array(v),axis=0)
 elif shape=='cylinder':
  v=np.array([[.048*np.cos(a),.048*np.sin(a),z] for z in [-.045,.045] for a in np.linspace(0,2*np.pi,64,endpoint=False)])
 elif shape=='ellipsoid':
  v=np.array([[.075*np.sin(t)*np.cos(a),.048*np.sin(t)*np.sin(a),.042*np.cos(t)] for t in np.linspace(0,np.pi,17)[1:-1] for a in np.linspace(0,2*np.pi,32,endpoint=False)]+[[0,0,.042],[0,0,-.042]])
 else:raise ValueError(shape)
 h=ConvexHull(v);faces=h.simplices.copy()
 for i,face in enumerate(faces):
  if np.dot(np.cross(v[face[1]]-v[face[0]],v[face[2]]-v[face[0]]),v[face].mean(0))<0:faces[i,[1,2]]=faces[i,[2,1]]
 v[:,0]-=.04;v[:,1]+=.025;v[:,2]+=-v[:,2].min()+.005
 surface_n=len(v);v=np.vstack([v,v.mean(0)]);t=np.column_stack([faces,np.full(len(faces),surface_n)]).astype(np.int32)
 det=np.linalg.det(np.stack([v[t[:,j]]-v[t[:,0]] for j in [1,2,3]],axis=-1));neg=det<0;t[neg,0],t[neg,1]=t[neg,1].copy(),t[neg,0].copy()
 return v,t,faces,float(h.volume)

def motion(t,name):
 c=CASES[name];knots=np.array(c['times']);v=np.array(c['offsets']);k=int(np.clip(np.searchsorted(knots,t,side='right')-1,0,len(knots)-2));u=np.clip((t-knots[k])/(knots[k+1]-knots[k]),0,1)
 s=u*u*u*(10-15*u+6*u*u)
 # A curved segment changes instantaneous pulling direction as well as speed.
 arc=np.asarray(c.get('arcs',{}).get(k,[0.,0.,0.]))
 return v[k]+(v[k+1]-v[k])*s+arc*(64*u**3*(1-u)**3)

def to_native(x):return np.stack([x[...,0],x[...,2],-x[...,1]],axis=-1)
def to_public(x):return np.stack([x[...,0],-x[...,2],x[...,1]],axis=-1)


def validate_dt(dt):
 if not np.isfinite(dt) or dt<=0 or dt>1/FPS:
  raise ValueError('dt must be finite, positive and no larger than an output interval')
 for period in [1/FPS,DURATION]:
  if abs(round(period/dt)*dt-period)>1e-12:
   raise ValueError('dt must divide both the output interval and duration exactly')

CASES={k:v for k,v in CASES.items() if k in ['D2_box_diagonal','D3_cylinder_arc','D4_ellipsoid_zigzag']}
