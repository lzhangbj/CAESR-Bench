"""Compiled stepping loop (rollout.cpp, gas side and MuJoCo stepping); pinned binding ABI."""
import ctypes
import hashlib
from pathlib import Path
import subprocess
import tempfile
import numpy as np
import mujoco
from .model import V0,B
from .pneumatics import RT

_LIB=None


def library():
    global _LIB
    if _LIB is not None:return _LIB
    if mujoco.__version__!='3.3.2':raise RuntimeError('Native ABI pinned to MuJoCo 3.3.2')
    src=Path(__file__).with_name('rollout.cpp');mj=Path(mujoco.__file__).parent
    digest=hashlib.sha256(src.read_bytes()+str(mj).encode()).hexdigest()[:20]
    cache=Path(tempfile.gettempdir())/'d105-softgripper-native';cache.mkdir(exist_ok=True)
    so=cache/f'rollout-{digest}.so'
    if not so.exists():
        fd, name=tempfile.mkstemp(prefix=so.stem+'-',suffix='.so',dir=cache)
        import os
        os.close(fd)
        tmp=Path(name)
        subprocess.run(['g++','-O3','-std=c++17','-shared','-fPIC',str(src),'-I'+str(mj/'include'),
                        str(mj/'libmujoco.so.3.3.2'),'-Wl,-rpath,'+str(mj),'-o',str(tmp)],check=True,capture_output=True)
        tmp.replace(so)
    lib=ctypes.CDLL(str(so));lib.rollout.restype=ctypes.c_int
    lib.rollout.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,
                          ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,
                          ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_void_p]
    _LIB=lib;return lib


def rollout(w,controls,stride):
    u=np.ascontiguousarray(controls,dtype=np.float64);f=w.fingers
    if u.ndim!=2 or u.shape[1]!=2*f+3 or not isinstance(stride,(int,np.integer)) or stride<1 or len(u)%stride:raise ValueError('Invalid control schedule')
    if not np.isfinite(u).all() or (u[:,:1+2*f]<0).any() or (u[:,:1+2*f]>1).any():raise ValueError('Invalid controls')
    if (np.abs(u[:,-2])>0.08).any() or (u[:,-1]<0).any() or (u[:,-1]>0.08).any():raise ValueError('Stage target outside public travel')
    qi=np.ascontiguousarray(w.qids,dtype=np.int32);di=np.ascontiguousarray(w.dids,dtype=np.int32);si=np.ascontiguousarray(w.sids,dtype=np.int32)
    state=np.r_[w.mass,w.supply_mass,w.valves.ravel(),w.external_mass,w.pressure_work]
    out=np.zeros((len(u)//stride+1,w.model.nq+w.model.nv+3*f+7+3*f*w.n))
    code=library().rollout(w.model._address,w.data._address,f,w.n,qi.ctypes.data,di.ctypes.data,si.ctypes.data,
                           state.ctypes.data,u.ctypes.data,len(u),stride,out.ctypes.data)
    if code:raise RuntimeError(f'Native rollout failed: {code}; discard world')
    w.mass=state[:f].copy();w.supply_mass=float(state[f]);w.valves=state[f+1:3*f+1].reshape(f,2).copy()
    w.external_mass=float(state[-2]);w.pressure_work=float(state[-1])
    i=1;result={'time':out[:,0]}
    for name,count in [('qpos',w.model.nq),('qvel',w.model.nv),('mass',f),('supply_mass',1),('valves',2*f),
                       ('external_mass',1),('pressure_work',1),('max_penetration',1),('contacts',1),('warnings',1),('tips',3*f*w.n)]:
        a=out[:,i:i+count];i+=count;result[name]=a[:,0] if count==1 else a
    # Shape conventions are stable even for single-finger worlds.
    result['mass']=out[:,1+w.model.nq+w.model.nv:1+w.model.nq+w.model.nv+f]
    result['tips']=result['tips'].reshape(-1,f,w.n,3)
    result['volume']=V0+B*result['qpos'][:,w.qids].sum(axis=2)
    result['pressure']=result['mass']*RT/result['volume']
    result['mass_error']=result['mass'].sum(axis=1)+result['supply_mass']-w.mass_initial-result['external_mass']
    return result
