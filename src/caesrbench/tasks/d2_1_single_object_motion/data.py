"""Private deterministic D2.1 fixture preparation, never an agent tool.

Small CPU fixtures exercise contracts locally. Production profile qualification
still requires the pinned Blender pipeline and independently audited coverage.
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
from pathlib import Path
import numpy as np
from PIL import Image
from .fixture_geometry import box, camera
from .geometry_pass import render

VERSION='d2.1-synthetic-fixture-v1'


def write_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+'\n')


def asset(scene):
    from caesrbench.domains.animation_capture import asset_digest
    value={'scene':scene}
    value['sha256']=asset_digest(value)
    return value


def binding(target_id, asset_id, record, times, positions, yaws=None):
    yaws=[0]*len(times) if yaws is None else yaws
    return dict(target_id=target_id,asset_id=asset_id,asset_sha256=record['sha256'],
                times=list(times),translations=positions,
                quaternions=[[math.cos(a/2),0,0,math.sin(a/2)] for a in yaws],joints={})


def specification(variant=0):
    alternate=(variant//2)%2==1
    mover_size=[.38,.18,.24] if alternate else [.32,.22,.28]
    assets={'a0':asset(box(mover_size,[.85,.2,.12],True)),
            'a1':asset(box([.22,.28,.2],[.15,.7,.3])),
            'a2':asset(box([.2,.18,.3],[.2,.35,.9]))}
    times=[0,.25,.55,.9,1.2,1.55,1.75,2]
    sign=1 if variant%2==0 else -1
    positions=[[sign*x,y,.14] for x,y in [(-.5,-.15),(-.5,-.15),(-.3,-.08),(-.05,.13),(.17,.08),(.43,-.12),(.43,-.12),(.43,-.12)]]
    rotations=[0,0,.25,.7,.95,1.25,1.25,1.25]
    if alternate:
        positions=[[sign*x,y,mover_size[2]/2] for x,y in
                   [(-.5,-.2),(-.5,-.2),(-.3,-.3),(-.02,-.13),(.15,.15),(.43,-.08),(.43,-.08),(.43,-.08)]]
        rotations=[0,0,-.2,-.75,-1.25,-1.55,-1.55,-1.55]
    capture=dict(version='d2-animation-v1',interval=[0,2],bindings=[
        binding('t0','a0',assets['a0'],times,positions,rotations),
        binding('t1','a1',assets['a1'],[0,2],[[-.48,.52,.1]]*2),
        binding('t2','a2',assets['a2'],[0,2],[[.47,.49,.15]]*2)])
    public_times=[0,.15,.25,.4,.55,.75,.9,1.2,1.4,1.55,1.75,2]
    hidden_times=[.24,.61,1.11,1.49,1.79]
    contract=dict(version='d2-scene-contract-v1',task_id='D2.1',interval=[0,2],
        frame='K',units={'length':'metres','time':'seconds','angle':'radians'},
        targets=[dict(target_id=f't{i}',asset_id=f'a{i}',role='moving' if i==0 else 'stationary',observable_rotation=True,rotation_symmetries=([[1,0,0,0]] if i==0 else [[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]])) for i in range(3)],
        context=box([2,1.8,.06],[.38,.38,.4]),
        renderer='cpu-triangle-fixture-v1',qualified=False)
    for v in contract['context']['meshes'][0]['vertices']:v[2]-=.03
    return assets,contract,capture,public_times,hidden_times


def camera_at(index,t,resolution,moving=False):
    locations=[(2.4,-3,2.1),(-2.5,-2.2,2.3)]
    eye=list(locations[index])
    if moving and index==1:
        eye[0]+=.35*math.sin(t*.7);eye[1]+=.2*math.cos(t*.7)
    return camera(f'c{index}',resolution,eye)


def evaluation_camera(reference, index, time, resolution, moving=False):
    """Use versioned private cameras; legacy references retain their original rig."""
    if 'hidden_cameras' in reference:
        records=[r['camera'] for r in reference['hidden_cameras'] if r['time']==time]
        if len(records)!=2:
            raise ValueError('Expected two private cameras at each hidden time')
        return records[index]
    return camera_at(index,time,resolution,moving)


def world(capture,assets,t):
    from caesrbench.domains.animated_scene import evaluate_animation
    result=evaluate_animation(capture,assets,t)
    by_target={b['target_id']:b for b in capture['bindings']}
    for tid,target in result['targets'].items():
        target['materials']=assets[by_target[tid]['asset_id']]['scene']['materials']
        for mesh,original in zip(target['meshes'],assets[by_target[tid]['asset_id']]['scene']['meshes']):
            mesh['materials']=original['materials'][:]
    return result






def load_case(root):
    root=Path(root)
    return tuple(json.loads((root/path).read_text()) for path in
                 ('public/scene_contract.json','public/assets.json','private/reference.json'))
