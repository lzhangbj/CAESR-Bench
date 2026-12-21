"""Private input-ray support. Missing scan data never defines empty space."""
from pathlib import Path
import numpy as np


def scaled_camera(camera, maximum=1024):
    scale = min(1., maximum/max(camera['width'], camera['height']))
    w, h = round(camera['width']*scale), round(camera['height']*scale)
    return dict(camera, width=w, height=h, fx=camera['fx']*w/camera['width'],
                fy=camera['fy']*h/camera['height'], cx=camera['cx']*w/camera['width'],
                cy=camera['cy']*h/camera['height'])


def lift_depth(camera, depth):
    y, x = np.indices(depth.shape)
    local = np.stack(((x+.5-camera['cx'])/camera['fx']*depth,
                      (y+.5-camera['cy'])/camera['fy']*depth, depth), axis=-1)
    pose = np.asarray(camera['world_from_camera'])
    return local @ pose[:3, :3].T + pose[:3, 3]


class InputRegion:
    def __init__(self, root, reference):
        from caesrbench.tasks.d1_common.evaluation import safe_path
        self.views = []
        for camera in reference['cameras']['inputs']:
            with np.load(safe_path(Path(root), camera['geometry_auxiliary']), allow_pickle=False) as data:
                depth, valid = data['depth'], data['valid']
            small = scaled_camera(camera, reference['support_profile']['map_max_edge'])
            if depth.shape != (small['height'], small['width']) or valid.shape != depth.shape:
                raise ValueError('Input reference depth dimensions')
            self.views.append((small, depth, valid))

    def project(self, points, camera, depth, valid):
        pose = np.asarray(camera['world_from_camera'])
        local = (points-pose[:3, 3]) @ pose[:3, :3]
        z = local[:, 2]
        safe = np.maximum(z, 1e-12)
        x = camera['fx']*local[:, 0]/safe+camera['cx']
        y = camera['fy']*local[:, 1]/safe+camera['cy']
        inside = (z > 0) & (x >= 0) & (y >= 0) & (x < camera['width']) & (y < camera['height'])
        ids = np.flatnonzero(inside)
        xx, yy = np.floor(x[ids]).astype(int), np.floor(y[ids]).astype(int)
        ids, xx, yy = ids[valid[yy, xx]], xx[valid[yy, xx]], yy[valid[yy, xx]]
        measured = depth[yy, xx]
        # A fixed numerical/raster band, not a claim of sensor uncertainty.
        band = np.maximum(.005, measured*1.5/min(camera['fx'], camera['fy']))
        return ids, z[ids], measured, band

    def classify(self, points):
        """Eligible = measured surface or known free space on an input ray."""
        points = np.asarray(points)
        eligible = np.zeros(len(points), bool)
        for camera, depth, valid in self.views:
            ids, z, measured, band = self.project(points, camera, depth, valid)
            eligible[ids[z <= measured+band]] = True
        return eligible

    def multiview(self, points):
        """Conservative two-view support with a real >=2-degree ray pair.

        Compare each subsequent visible ray to the first visible ray. This can
        exclude marginal configurations but cannot invent a qualifying pair.
        """
        points = np.asarray(points)
        count = np.zeros(len(points), np.uint16)
        first = np.zeros((len(points), 3))
        parallax = np.zeros(len(points), bool)
        for camera, depth, valid in self.views:
            ids, z, measured, band = self.project(points, camera, depth, valid)
            ids = ids[np.abs(z-measured) <= band]
            delta = points[ids]-np.asarray(camera['world_from_camera'])[:3, 3]
            direction = delta/np.maximum(np.linalg.norm(delta, axis=1)[:, None], 1e-12)
            old = count[ids] > 0
            parallax[ids[old]] |= np.sum(first[ids[old]]*direction[old], axis=1) <= np.cos(np.deg2rad(2.))
            first[ids[~old]] = direction[~old]
            count[ids] += 1
        return (count >= 2) & parallax
