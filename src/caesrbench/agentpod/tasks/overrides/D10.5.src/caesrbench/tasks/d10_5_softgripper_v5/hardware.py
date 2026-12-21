"""Shared fixed visible hardware, coordinates relative to the palm geom.

These pieces are non-interacting fixtures in the prescribed trajectories;
their clearance was verified before admission. Shape dimensions are SI.
"""
import math
PALM_SIZE=(0.064,0.007,0)
def hardware():
 out=[]
 def add(name,kind,size,pos,color,yaw=0,vertices=64):out.append(dict(name=name,type=kind,size=list(size),pos=list(pos),color=list(color),yaw=yaw,vertices=vertices))
 add('top_cover','cylinder',(0.061,0.0015,0),(0,0,0.0085),(0.085,0.095,0.105,1))
 add('mount_flange','cylinder',(0.026,0.0045,0),(0,0,0.0145),(0.2,0.22,0.24,1))
 add('robot_wrist','cylinder',(0.019,0.0325,0),(0,0,0.0515),(0.065,0.075,0.085,1))
 for k in range(6):
  yaw=k*math.pi/3
  add(f'socket_screw_{k}','cylinder',(0.0024,0.0006,0),(0.051*math.cos(yaw),0.051*math.sin(yaw),0.0106),(0.15,0.16,0.17,1),vertices=6)
 for i in range(3):
  yaw=i*2*math.pi/3
  add(f'finger_cartridge_{i}','box',(0.01,0.009,0.008),(0.055*math.cos(yaw),0.055*math.sin(yaw),-0.012),(0.08,0.09,0.1,1),yaw)
  add(f'air_feed_fitting_{i}','cylinder',(0.0035,0.002,0),(0.042*math.cos(yaw),0.042*math.sin(yaw),0.012),(0.27,0.28,0.29,1))
 return out
