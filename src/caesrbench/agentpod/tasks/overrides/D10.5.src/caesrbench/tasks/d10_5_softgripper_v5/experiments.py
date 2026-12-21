"""Three fixed ten-second controls; all settling is included."""
import numpy as np
DT=0.0001
SAMPLE_DT=0.04
EXPERIMENTS={
 's01':dict(object_kind='teapot',object_mass=0.06,object_yaw=30.0,duration=10.0),
 's02':dict(object_kind='teapot',object_mass=0.06,object_yaw=90.0,duration=10.0),
 's03':dict(object_kind='figurine',object_mass=0.045,object_yaw=30.0,duration=10.0),
}
def schedule(sequence,dt=DT):
 c=EXPERIMENTS[sequence]
 t=np.arange(round(c['duration']/dt))*dt
 u=np.zeros((len(t),9));u[:,0]=1
 u[:,1:4]=(t<8.2)[:,None];u[:,4:7]=(t>=8.2)[:,None]
 u[:,7]=np.interp(t,[0,3,4.5,5.5,6.5,8,10],[0,0,0.012,0.025,-0.012,0,0])
 u[:,8]=np.interp(t,[0,1.5,3.5,6.5,8,10],[0,0,0.04,0.04,0,0])
 if sequence=='s02':
  u[:,1:4]=np.clip((t[:,None]-np.array([0.1,0.25,0.4]))/0.45,0,1)
  u[t>=8.2,1:4]=0
  mask=(t>=4.6)&(t<5.4);u[mask,1:4]=0;u[mask,4:7]=0.12
 if sequence=='s03':
  u[:,7]*=-1
  mask=(t>=4.6)&(t<5.0);u[mask,1:4]=0;u[mask,4:7]=0.08
 return u

def command(sequence,t):
 if not np.isfinite(t) or not 0<=t<10:raise ValueError('Time outside sequence')
 u=schedule(sequence)[min(int(t/DT),99999)]
 return u[0],u[1:4].copy(),u[4:7].copy(),tuple(u[7:])
