"""Offline LPIPS v0.1 AlexNet forward metric with pinned numeric weights.

NumPy implementation checked against lpips==0.1.4; no Torch, pickle, network,
submitted code or submission-controlled weights are needed by the judge.
"""
from functools import lru_cache
import hashlib
from pathlib import Path
import numpy as np
from PIL import Image

PROFILE = 'lpips-v0.1-alex-rgb256-graymask-v1'
WEIGHTS_SHA256 = '1e928944af0fa4f37ab4f27f2ba4ffc7aade75ba7ae7748296d501550fdb5969'
DEFAULT_WEIGHTS = Path('private_data/d1_dependencies/lpips/alex_v01.npz')


@lru_cache(maxsize=2)
def load_weights(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>16*1024**2:
        raise ValueError('Invalid pinned LPIPS weight file')
    if hashlib.sha256(path.read_bytes()).hexdigest()!=WEIGHTS_SHA256:
        raise ValueError('LPIPS weight hash mismatch')
    with np.load(path,allow_pickle=False) as z:return {k:z[k] for k in z.files}


def _conv(x,w,b,stride=1,padding=0):
    if padding:x=np.pad(x,((0,0),(padding,padding),(padding,padding)))
    k=w.shape[-1]
    patches=np.lib.stride_tricks.sliding_window_view(x,(k,k),axis=(1,2))[:,::stride,::stride]
    c,h,ww,_,_=patches.shape
    matrix=np.ascontiguousarray(patches.transpose(0,3,4,1,2)).reshape(c*k*k,h*ww)
    return np.maximum((w.reshape(len(w),-1)@matrix+b[:,None]).reshape(len(w),h,ww),0)


def _pool(x):
    return np.lib.stride_tricks.sliding_window_view(x,(3,3),axis=(1,2))[:,::2,::2].max(axis=(-2,-1))


def features(rgb,weights):
    x=(np.asarray(rgb,np.float32).transpose(2,0,1)*2-1-weights['shift'][:,None,None])/weights['scale'][:,None,None]
    for i in range(5):
        if i in (1,2):x=_pool(x)
        x=_conv(x,weights[f'conv{i}_weight'],weights[f'conv{i}_bias'],stride=4 if i==0 else 1,padding=2 if i in (0,1) else 1)
        yield x/(np.sqrt(np.sum(x*x,axis=0,keepdims=True))+1e-10)


def distance_arrays(a,b,weights):
    """Exact float32 LPIPS architecture on identically sized >=64 RGB arrays."""
    if a.shape!=b.shape or a.ndim!=3 or a.shape[2]!=3 or min(a.shape[:2])<64:
        raise ValueError('LPIPS expects matching RGB images at least 64 pixels across')
    total=0.
    for i,(x,y) in enumerate(zip(features(a,weights),features(b,weights))):
        total+=float(np.mean(np.sum((x-y)**2*weights[f'linear{i}'][:,None,None],axis=0)))
    if not np.isfinite(total):raise ValueError('Nonfinite perceptual distance')
    return max(0.,total)


def preprocess(reference,prediction,mask=None):
    a,b=np.asarray(reference),np.asarray(prediction)
    if a.shape!=b.shape or a.ndim!=3 or a.shape[2]!=3 or not np.isfinite(a).all() or not np.isfinite(b).all() or min(a.min(),b.min())<0 or max(a.max(),b.max())>1:
        raise ValueError('Expected matching finite RGB in [0,1]')
    valid=np.ones(a.shape[:2],bool) if mask is None else np.asarray(mask,bool)
    if valid.shape!=a.shape[:2] or not valid.any():raise ValueError('Empty or invalid LPIPS reference mask')
    # Same fixed neutral background in both images. Never use predicted support.
    a=np.where(valid[:,:,None],a,.5);b=np.where(valid[:,:,None],b,.5)
    h,w=a.shape[:2];scale=min(1.,256/max(h,w));ow,oh=max(1,round(w*scale)),max(1,round(h*scale))
    def convert(x):
        # Float-channel bilinear resize is explicitly pinned, without 8-bit re-quantization.
        x=np.stack([np.asarray(Image.fromarray(x[:,:,c].astype(np.float32)).resize((ow,oh),Image.Resampling.BILINEAR)) for c in range(3)],axis=2)
        return np.pad(x,((0,max(0,64-oh)),(0,max(0,64-ow)),(0,0)),constant_values=.5)
    return convert(a),convert(b)


def compare(reference,prediction,mask,weights_path):
    a,b=preprocess(reference,prediction,mask)
    return dict(value=distance_arrays(a,b,load_weights(str(Path(weights_path).resolve()))),profile=PROFILE,
                weights_sha256=WEIGHTS_SHA256,width=a.shape[1],height=a.shape[0],
                preprocessing='float RGB bilinear longest-edge<=256; pad short edge to64; reference-excluded pixels gray0.5')
