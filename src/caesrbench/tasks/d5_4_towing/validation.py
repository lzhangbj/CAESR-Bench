"""Shared public trajectory contract (NumPy only)."""
import numpy as np

def validate(output):
    a={}
    for k,shape in [('time_s',(121,)),('qpos',(121,32)),('qvel',(121,30))]:
        try: v=np.asarray(output[k],dtype=float)
        except (KeyError,TypeError,ValueError) as e: raise ValueError('missing or invalid '+k) from e
        if v.shape!=shape or not np.isfinite(v).all(): raise ValueError('invalid '+k)
        a[k]=v
    if not np.allclose(a['time_s'],np.arange(121)/20,rtol=0,atol=1e-10): raise ValueError('wrong frame clock')
    for sl in (slice(3,7),slice(22,26)):
        if np.any(np.abs(np.linalg.norm(a['qpos'][:,sl],axis=1)-1)>1e-6): raise ValueError('invalid quaternion')
    return a

