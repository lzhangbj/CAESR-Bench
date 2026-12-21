"""Measured parser/BVH envelope on a large numeric mesh, not whitespace padding.

Run in Blender under an outer wall/CPU/memory watchdog. Declared limits remain
attempt budgets, not a guarantee that every legal 512 MiB scene can finish.
"""
import argparse
import gc
import json
import resource
import time
from pathlib import Path

import numpy as np

from caesrbench.domains.mesh_scene import parse_capture
from caesrbench.domains.scene_limits import PACKAGE_BYTES
from caesrbench.tasks.d1_common.geometry import Surface, sample
from .qualification import save_json


def measure(output):
    started=time.monotonic()
    n=768
    yy,xx=np.mgrid[:n,:n]
    vertices=np.c_[xx.ravel()/n,yy.ravel()/n,(.04*np.sin(xx/31)*np.cos(yy/29)).ravel()]
    ids=np.arange(n*n).reshape(n,n)
    a,b,c,d=(ids[:-1,:-1].ravel(),ids[:-1,1:].ravel(),ids[1:,:-1].ravel(),ids[1:,1:].ravel())
    faces=np.concatenate([np.c_[a,b,c],np.c_[b,d,c]])
    tri=vertices[faces];normal=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    normal/=np.linalg.norm(normal,axis=1)[:,None]
    camera=dict(id='a',fx=300.,fy=300.,cx=160.,cy=90.,skew=0.,distortion=[0.]*5,world_from_camera=np.eye(4).tolist())
    scene=dict(version='mesh-capture-v2-dev',meshes=[dict(vertices=vertices.tolist(),triangles=faces.tolist(),
        normals=np.repeat(normal[:,None,:],3,axis=1).tolist(),materials=[0]*len(faces),uvs=None)],
        materials=[dict(color=[.5]*3,roughness=.5,metallic=0.,texture=None)],textures=[],lights=[],
        environment=dict(color=[.5]*3,strength=1.),cameras=[camera])
    encoded=json.dumps(scene,separators=(',',':')).encode();del scene,tri,normal;gc.collect()
    size=len(encoded)
    if not 256*1024**2<=size<=PACKAGE_BYTES:
        raise ValueError('Nontrivial test mesh is outside the intended 256–512 MiB envelope: '+str(size))
    kwargs=dict(shared_intrinsics=False,image_sizes={'a':[320,180]})
    parsed=parse_capture(encoded,['a'],**kwargs)
    del parsed;gc.collect()
    # Test the exact limit only after the real numeric mesh has exercised parsing.
    boundary=encoded+b' '*(PACKAGE_BYTES-size)
    parsed=parse_capture(boundary,['a'],**kwargs);del parsed;gc.collect()
    rejected=False
    try: parse_capture(boundary+b' ',['a'],**kwargs)
    except ValueError as exc: rejected='Capture byte limit' in str(exc)
    if not rejected: raise AssertionError('Oversized capture accepted')
    del boundary,encoded;gc.collect()
    surface=Surface(vertices,faces)
    points=sample(vertices,faces,4096)
    error=float(surface.distance(points).max())
    result=dict(task_id='D1.4',status='passed' if error<1e-5 else 'failed',
        vertices=len(vertices),triangles=len(faces),nontrivial_capture_bytes=size,
        byte_boundary_passed=rejected,accepted_bytes=PACKAGE_BYTES,rejected_bytes=PACKAGE_BYTES+1,
        exact_queries=4096,max_surface_error=error,seconds=time.monotonic()-started,
        peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
        budget_failure_tests_passed=False,
        limitations=['Local parser/BVH stress, not a GPU render of a worst-case scene.',
                    'Arbitrary scenes can exhaust the enforced 5/20 minute or memory budget and fail; no extra mesh-count cap.'])
    save_json(output,result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();print(json.dumps(measure(args.output)),flush=True)


if __name__=='__main__':main()
