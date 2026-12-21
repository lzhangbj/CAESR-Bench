"""Derive reference-only observability masks without triangulation restrictions.

Native depth is already known. Reference support requires projection, depth and
position agreement in at least two input views; no parallax threshold is needed.
"""
import argparse
import json
from pathlib import Path
import numpy as np
from .contract import validate_snapshot


def visible_in_inputs(points, inputs, passes):
    count = np.zeros(len(points), np.int16)
    for camera, ref in zip(inputs, passes):
        pose = np.asarray(camera['world_from_camera'])
        local = (points-pose[:3, 3])@pose[:3, :3]
        z = local[:, 2]
        u = np.floor(camera['fx']*local[:, 0]/np.maximum(z, 1e-10)+camera['cx']).astype(np.int64)
        v = np.floor(camera['fy']*local[:, 1]/np.maximum(z, 1e-10)+camera['cy']).astype(np.int64)
        h, w = ref['depth'].shape
        ids = np.flatnonzero((z > 0) & (u >= 0) & (u < w) & (v >= 0) & (v < h))
        pixels = v[ids], u[ids]
        matches = ref['surface_valid'][pixels] & (np.abs(ref['depth'][pixels]-z[ids]) <= .02+.002*z[ids])
        # Position agreement rejects accidental depth agreement on different rays
        # at raster discontinuities, while allowing the finite pixel footprint.
        tolerance = .02+2*z[ids]/camera['fx']
        matches &= np.linalg.norm(ref['position'][pixels]-points[ids], axis=1) <= tolerance
        count[ids[matches]] += 1
    return count


def prepare(case):
    case = Path(case)
    reference = json.loads((case/'private/reference.json').read_text())
    validate_snapshot(reference)
    inputs = reference['cameras']['inputs']
    passes = []
    for camera in inputs:
        with np.load(case/camera.get('geometry_auxiliary', camera['auxiliary']), allow_pickle=False) as archive:
            passes.append({k: archive[k] for k in archive.files})
    output = case/'private/scoring_masks'
    output.mkdir(exist_ok=True)
    rows = []
    for camera in reference['cameras']['hidden']:
        with np.load(case/camera.get('geometry_auxiliary', camera['auxiliary']), allow_pickle=False) as archive:
            target = {k: archive[k] for k in archive.files}
        counts = visible_in_inputs(target['position'].reshape(-1, 3), inputs, passes).reshape(target['depth'].shape)
        observed = target['surface_valid'] & (counts >= 1)
        valid = target['surface_valid'] & (counts >= 2)
        np.savez_compressed(output/(camera['id']+'.npz'), appearance_observed=observed,
                            depth_valid=valid, input_visibility_count=counts)
        rows.append(dict(id=camera['id'], native_surface_fraction=float(target['surface_valid'].mean()),
                         appearance_observed_fraction=float(observed.mean()), depth_valid_fraction=float(valid.mean())))
    report = dict(version='native-observability-v1', snapshot=reference['snapshot'], views=rows,
                  input_surface_fractions=[float(p['surface_valid'].mean()) for p in passes],
                  policy='native surface validity plus projection/depth/position corroboration; no parallax threshold',
                  scientific_admission=False)
    (output/'audit.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case')
    args = parser.parse_args()
    print(json.dumps(prepare(args.case), indent=2))


if __name__ == '__main__':
    main()
