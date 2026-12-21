"""Public local tool: replay the supplied model."""
import argparse
import json
from pathlib import Path
import numpy as np
from PIL import Image
from .model import controls, CAMERAS
from .world import World

def main():
 p=argparse.ArgumentParser();sub=p.add_subparsers(dest='op',required=True)
 r=sub.add_parser('replay');r.add_argument('--sequence',choices=['s01','s02','s03'],default='s01');r.add_argument('--actions',type=Path);r.add_argument('--output',type=Path,required=True);r.add_argument('--render-every',type=int,default=0)
 a=p.parse_args()
 if a.render_every<0: p.error('--render-every cannot be negative')
 u=np.load(a.actions)['actions'] if a.actions else controls(a.sequence)[1]
 a.output.mkdir(parents=True,exist_ok=True);w=World(a.sequence);states=[];times=[]
 try:
  for i in range(len(u)+1):
   if i:w.step(u[i-1])
   states.append(np.r_[w.data.qpos,w.data.qvel]);times.append(w.data.time)
   if a.render_every and i%a.render_every==0:
    for name,rgb in w.observe()['rgb'].items():Image.fromarray(rgb).save(a.output/f'{i:04d}_{name}.png')
  np.savez(a.output/'local_trajectory.npz',times=times,states=states)
  (a.output/'receipt.json').write_text(json.dumps(w.receipt(),indent=2))
 finally:w.close()
 return 0

if __name__=='__main__':raise SystemExit(main())
