"""Fixed input-ray evidence for submitted precision; no prediction-derived masks."""
from pathlib import Path

import numpy as np
from scipy.ndimage import minimum_filter, maximum_filter

VERSION = 'd1.2-input-ray-region-v1'


class ObservedRegion:
    """Union of measured surface bands and known empty space in input images.

    Occluded volume is unknown and excluded. Samples outside every input frustum
    receive zero precision credit, preventing remote extra geometry from escaping
    the denominator. A one-pixel boundary guard avoids asserting empty space at
    raster edges. No hidden view or submitted visibility enters this region.
    """
    def __init__(self, root, meta):
        self.views = []
        self.tolerance = .0025 * float(meta['normalization_scale'])
        if not np.isfinite(self.tolerance) or self.tolerance <= 0:
            raise ValueError('Invalid observed-region scale')
        for camera in meta['cameras']['inputs']:
            relative = Path(camera['auxiliary'])
            if relative.is_absolute() or '..' in relative.parts or relative.parts[0] != 'private':
                raise ValueError('Unsafe input auxiliary path')
            path = Path(root) / relative
            if path.is_symlink() or not path.resolve().is_relative_to((Path(root)/'private').resolve()):
                raise ValueError('Unsafe input auxiliary path')
            with np.load(path, allow_pickle=False) as data:
                depth = np.asarray(data['depth'], float)
                foreground = np.asarray(data['silhouette'], bool)
            shape = (camera['height'], camera['width'])
            if depth.shape != shape or foreground.shape != shape or not foreground.any():
                raise ValueError('Invalid observed-region reference')
            if not np.all(np.isfinite(depth[foreground]) & (depth[foreground] > 0)):
                raise ValueError('Missing observed-region depth')
            near = minimum_filter(np.where(foreground, depth, np.inf), size=3, mode='constant', cval=np.inf)
            all_foreground = minimum_filter(foreground, size=3, mode='constant', cval=False)
            any_foreground = maximum_filter(foreground, size=3, mode='constant', cval=True)
            self.views.append((camera, near, all_foreground, any_foreground))
        if len(self.views) < 2:
            raise ValueError('Observed precision requires multiple input views')

    def classify(self, points):
        points = np.asarray(points, float)
        if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
            raise ValueError('Invalid observed-region queries')
        observed = np.zeros(len(points), bool)
        in_frustum = np.zeros(len(points), bool)
        for camera, near, all_fg, any_fg in self.views:
            pose = np.asarray(camera['world_from_camera'])
            local = (points - pose[:3, 3]) @ pose[:3, :3]
            z = local[:, 2]
            valid = z > 1e-12
            safe_z = np.where(valid, z, 1.)
            u = camera['fx'] * local[:, 0] / safe_z + camera['cx']
            v = camera['fy'] * local[:, 1] / safe_z + camera['cy']
            valid &= (u >= 1) & (u < camera['width'] - 1) & (v >= 1) & (v < camera['height'] - 1)
            ids = np.flatnonzero(valid)
            x, y = np.floor(u[ids]).astype(int), np.floor(v[ids]).astype(int)
            in_frustum[ids] = True
            # Interior surface pixels allow only a small fixed depth band;
            # mixed pixels certify space strictly in front of nearby geometry.
            limit = near[y, x] + np.where(all_fg[y, x], self.tolerance, -self.tolerance)
            observed[ids] |= (~any_fg[y, x]) | (z[ids] <= limit)
        outside = ~in_frustum
        return observed | outside, outside


def soft_f(precision_distance, recall_distance, eligible, outside, bands):
    """Same geometric objective for registration and held-out surface sampling."""
    rows = []
    for band in bands:
        credit = np.exp(-precision_distance / band)
        credit[outside] = 0.
        precision = float(credit[eligible].mean()) if eligible.any() else 0.
        recall = float(np.exp(-recall_distance / band).mean())
        rows.append((precision, recall, 2 * precision * recall / (precision + recall) if precision + recall else 0.))
    return rows
