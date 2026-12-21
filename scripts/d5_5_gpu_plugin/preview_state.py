"""Own-output top-view diagnostic PNG; no reference data or rendered truth."""
import json,struct,sys,zlib
from pathlib import Path
import numpy as np
folder=Path(sys.argv[1]);paths=sorted((folder/'states').glob('*.npz'))
assert paths
with np.load(paths[-1],allow_pickle=False) as z:
 x=z['positions'];b=z['body_positions']
 assert x.ndim==2 and x.shape[1]==3 and len(x)<=250000 and b.shape==(3,3)
 assert np.isfinite(x).all() and np.isfinite(b).all()
 image=np.full((400,800,3),245,dtype=np.uint8)
 def pixels(points):
  return np.c_[np.clip((points[:,0]+1.6)/3.2*799,0,799).astype(int),np.clip((.8-points[:,1])/1.6*399,0,399).astype(int)]
 p=pixels(x);image[p[:,1],p[:,0]]=[38,132,178]
 for (u,v),color in zip(pixels(b),[[230,130,55],[77,175,202],[237,186,39]]):
  image[max(0,v-5):min(400,v+6),max(0,u-5):min(800,u+6)]=color
 def chunk(kind,data):return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
 raw=b''.join(b'\0'+row.tobytes() for row in image)
 png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',800,400,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')
 (folder/'own_top.png').write_bytes(png)
 print('Own top-view sample diagnostic at frame '+paths[-1].stem)

trajectory=[]
for path in paths:
 with np.load(path,allow_pickle=False) as z:
  x=z['positions'];v=z['velocities']
  assert x.ndim==2 and x.shape[1]==3 and len(x)<=250000 and v.shape==x.shape
  assert np.isfinite(x).all() and np.isfinite(v).all()
  trajectory.append(dict(time_s=float(z['time']),body_positions_mesh_origin_m=z['body_positions'].tolist(),body_quaternions_xyzw=z['body_quaternions_xyzw'].tolist(),body_linear_velocities_m_s=z['body_velocities'].tolist(),body_angular_velocities_rad_s=z['body_angular_velocities'].tolist(),fluid_min_m=x.min(0).tolist(),fluid_max_m=x.max(0).tolist(),fluid_mean_m=x.mean(0).tolist(),fluid_max_speed_m_s=float(np.linalg.norm(v,axis=1).max())))
(folder/'own_trajectory_summary.json').write_text(json.dumps(dict(source='Own candidate output only; no reference feedback',body_position_convention='mesh origin, not COM',frames=trajectory),indent=2))
