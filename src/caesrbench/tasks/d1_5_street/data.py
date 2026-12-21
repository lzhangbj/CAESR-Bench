"""Frozen-state helpers and native D1.5 preparation entrypoint."""
import hashlib
import json
from pathlib import Path

import numpy as np



def write_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False)+'\n')


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''): digest.update(block)
    return digest.hexdigest()


def cameras(width, height=None):
    from .native_data import cameras as native_cameras
    return native_cameras(width, width if height is None else height)


def parallax_support(visible, directions):
    supported = np.zeros(len(visible[0]),dtype=bool)
    for i in range(len(visible)):
        for j in range(i):
            supported |= visible[i]&visible[j]&((directions[i]*directions[j]).sum(1)<np.cos(np.deg2rad(10)))
    return supported


def hidden_support(depth, camera, inputs, input_depths):
    """Reproject exact hidden depths into input depth buffers; reject disocclusions."""
    height,width = depth.shape; yy,xx = np.indices(depth.shape)
    local = np.stack([(xx+.5-camera['cx'])/camera['fx']*depth,
                      (yy+.5-camera['cy'])/camera['fy']*depth,depth],axis=-1).reshape(-1,3)
    pose = np.array(camera['world_from_camera']); points = local@pose[:3,:3].T+pose[:3,3]
    visible, directions = [], []
    for c, zref in zip(inputs,input_depths):
        matrix = np.array(c['world_from_camera']); delta = points-matrix[:3,3]
        rays = delta/np.maximum(np.linalg.norm(delta,axis=1)[:,None],1e-12)
        p = delta@matrix[:3,:3]; z = p[:,2]; safe = np.where(z>0,z,1)
        x = np.floor(c['fx']*p[:,0]/safe+c['cx']).astype(int)
        y = np.floor(c['fy']*p[:,1]/safe+c['cy']).astype(int)
        ok = (depth.ravel()>0)&(z>0)&(x>=0)&(x<width)&(y>=0)&(y<height)
        target = zref[np.clip(y,0,height-1),np.clip(x,0,width-1)]
        ok &= (target>0)&(np.abs(target-z)<.03+.002*z)
        visible.append(ok); directions.append(rays)
    return parallax_support(visible,directions).reshape(height,width)


def prepare_case(source_path, output_dir, **kwargs):
    from .native_data import prepare_case as prepare_native
    return prepare_native(source_path, output_dir, **kwargs)


if __name__=='__main__':
    from .native_data import main
    main()
