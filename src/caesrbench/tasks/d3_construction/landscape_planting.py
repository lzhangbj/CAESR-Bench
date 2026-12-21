"""Local surface nonplanarity for the opt-in landscape v2 planting policy.

Area-uniform surface samples are grouped in public XY cells. The 5–95% spread
along the least-variance principal axis measures departure from a fitted plane;
a sloping sheet has zero spread. This is a finite 3D witness, not solid volume.
"""
import numpy as np


def local_structure(points, zone, policy):
    points=np.asarray(points,dtype=float)
    low,high=np.asarray(zone[:2]),np.asarray(zone[2:])
    selected=points[((points[:,:2]>=low)&(points[:,:2]<=high)).all(axis=1)]
    bins=np.floor((selected[:,:2]-low)/policy['cell_width_m']).astype(int)
    rows=[]
    for cell in np.unique(bins,axis=0):
        sample=selected[(bins==cell).all(axis=1)]
        if len(sample)<policy['minimum_samples_per_cell']:continue
        centered=sample-sample.mean(axis=0)
        _,axes=np.linalg.eigh(centered.T@centered/(len(sample)-1))
        distances=centered@axes[:,0]
        spread=float(np.quantile(distances,.95)-np.quantile(distances,.05))
        rows.append(dict(cell=cell.tolist(),samples=len(sample),normal_spread_m=spread,
                         passed=spread>=policy['minimum_normal_spread_m']-1e-6))
    fraction=sum(r['passed'] for r in rows)/len(rows) if rows else 0.
    return dict(method='area_uniform_local_best_fit_plane_residual',measured_cells=len(rows),
                nonplanar_cell_fraction=fraction,
                passed=len(rows)>=policy['minimum_measured_cells'] and fraction>=policy['minimum_nonplanar_cell_fraction'],
                cells=rows)
