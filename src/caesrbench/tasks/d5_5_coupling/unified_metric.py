"""Streaming D5.5 adapter: fixed geometry units and 20 fixed x regions per grid.

Regional volume/velocity errors average to their v0.3 global errors at each grid.
All regions exist a priori; empty padding and candidate sampling cannot add units.
Temporal mean precedes the common rational curve and one weighted tail selection.
"""
import numpy as np
from caesrbench.tasks.c2_common.metric import summarize
from .scoring import observe, rotation, velocity_error, METRIC_VERSION
VERSION='c2-observable-v1:D5.5'
REGIONS=20


def frame_units(pred,ref,surface_points):
    body=[]
    for i,points in enumerate(surface_points):
        a=points@rotation(pred['body_quaternions_xyzw'][i]).T+pred['body_positions_m'][i]
        b=points@rotation(ref['body_quaternions_xyzw'][i]).T+ref['body_positions_m'][i]
        body.append(np.linalg.norm(a-b,axis=1))
    units=[*body];water=[]
    for h in (.08,.16):
        va,ua=observe(pred,h);vb,ub=observe(ref,h)
        shape=np.ceil(np.array([3.2,1.6,4.0])/h).astype(int)+2
        x=-1.6+np.arange(shape[0])*h
        bands=np.searchsorted(np.linspace(-1.6,1.6,REGIONS+1)[1:-1],x,side='right')
        region=np.repeat(bands,int(shape[1]*shape[2]))
        volume=np.bincount(region,weights=np.abs(va-vb),minlength=REGIONS)*REGIONS/(2*vb.sum())
        active=np.linalg.norm(ub,axis=1)>.05;false=(~active)&(np.linalg.norm(ua,axis=1)>.05)
        delta=np.linalg.norm(ua-ub,axis=1);mass=np.maximum(va,vb)
        contributions=np.zeros_like(vb);denom=vb[active].sum()
        if denom>0:contributions[active]=mass[active]*delta[active]/denom
        contributions[false]=mass[false]*delta[false]/vb.sum()
        velocity=np.bincount(region,weights=contributions,minlength=REGIONS)*REGIONS
        units.extend([volume,velocity]);water.append((float(volume.mean()),float(velocity.mean())))
    legacy_error=.5*min(1,float(np.mean([v.mean() for v in body]))/.1)+.5*np.mean([.5*min(1,v)+.5*min(1,u) for v,u in water])
    return np.concatenate(units),float(legacy_error)


def score_stream(pairs,surface_points):
    total=None;count=0;legacy=0.
    with np.errstate(over='raise',invalid='raise',divide='raise'):
        for pred,ref in pairs:
            values,old=frame_units(pred,ref,surface_points)
            if not np.isfinite(values).all():raise ValueError('Nonfinite observation error')
            total=values.copy() if total is None else total+values
            count+=1;legacy+=old
    if not count:raise ValueError('Empty future trajectory')
    weights=np.r_[*[np.full(len(p),.5/(3*len(p))) for p in surface_points],np.full(4*REGIONS,.25/(2*REGIONS))]
    scales=np.r_[np.full(sum(len(p) for p in surface_points),.1),np.ones(4*REGIONS)]
    result=summarize(total/count,scales,weights=weights)
    result.update(metric_version=VERSION,legacy_metric_version=METRIC_VERSION,legacy_score=100*(1-legacy/count),
                  scored_frames=count,temporal_operator='mean_future_observable_error',
                  raw_error_units='body:m; volume:relative_L1; velocity:m/s',
                  channel_weights=dict(body=.5,volume=.25,velocity=.25),regions_per_grid=REGIONS,
                  region_bounds_x_m=[-1.6,1.6],grid_spacing_m=[.08,.16])
    return result
