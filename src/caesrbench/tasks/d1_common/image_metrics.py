"""Fixed image diagnostics; masks come from references, never predictions."""
import numpy as np
from scipy.ndimage import gaussian_filter,binary_erosion


def compare(reference,prediction,mask=None, *, masked_windows=False):
    a,b=np.asarray(reference,dtype=float),np.asarray(prediction,dtype=float)
    if a.shape!=b.shape or a.ndim!=3 or a.shape[2]!=3 or not np.isfinite(a).all() or not np.isfinite(b).all() or min(a.min(),b.min())<0 or max(a.max(),b.max())>1:raise ValueError('Expected same-sized finite RGB images in [0,1]')
    valid=np.ones(a.shape[:2],bool) if mask is None else np.asarray(mask,bool)
    if valid.shape!=a.shape[:2] or not valid.any():raise ValueError('Empty/invalid reference mask')
    error=a[valid]-b[valid];mse=float(np.mean(error**2))
    # Only windows wholly within reliable support enter SSIM.
    centers=valid if masked_windows else binary_erosion(valid,structure=np.ones((11,11)),border_value=0)
    if masked_windows:
        # Fixed neutral context prevents excluded background from affecting foreground SSIM.
        a=np.where(valid[...,None],a,.5);b=np.where(valid[...,None],b,.5)
    ssim=None
    if centers.any():
        options=dict(sigma=(1.5,1.5,0),truncate=10/3,mode='reflect')
        ma=gaussian_filter(a,**options);mb=gaussian_filter(b,**options)
        va=np.maximum(gaussian_filter(a*a,**options)-ma*ma,0);vb=np.maximum(gaussian_filter(b*b,**options)-mb*mb,0)
        covariance=gaussian_filter(a*b,**options)-ma*mb
        score=((2*ma*mb+.01**2)*(2*covariance+.03**2))/((ma*ma+mb*mb+.01**2)*(va+vb+.03**2))
        ssim=float(np.clip(np.mean(score[centers]),-1.,1.))
    return dict(rgb_mae=float(np.abs(error).mean()),psnr=None if mse==0 else float(-10*np.log10(mse)),exact_rgb_match=mse==0,ssim=ssim,ssim_window=11,ssim_sigma=1.5,reference_pixels=int(valid.sum()),ssim_pixels=int(centers.sum()),ssim_mask_policy='reference-centers-neutral-context' if masked_windows else 'eroded-full-windows')
