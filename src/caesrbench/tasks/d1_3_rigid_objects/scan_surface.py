"""Checksums and measured-surface sampling for full-scene ScanNet++ preparation."""
import hashlib
import json
from pathlib import Path
import numpy as np


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')

def _sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def sample_objects(vertices, triangles, objects, parts, target_ids, *, per_object=5000, seed=13):
    rng = np.random.default_rng(seed)
    points, labels, part_labels, normals = [], [], [], []
    for oid in target_ids:
        indices = np.flatnonzero(objects == oid)
        tv = vertices[triangles[indices]]
        cross = np.cross(tv[:,1]-tv[:,0], tv[:,2]-tv[:,0])
        areas = np.linalg.norm(cross, axis=1)
        if not len(indices) or areas.sum() <= 0:
            raise ValueError(f'Object {oid} has no usable surface')
        selected = rng.choice(len(indices), per_object, p=areas/areas.sum())
        face = tv[selected]
        uv = rng.random((per_object,2)); u = np.sqrt(uv[:,0]); v = uv[:,1]
        points.append((1-u[:,None])*face[:,0] + (u*(1-v))[:,None]*face[:,1] + (u*v)[:,None]*face[:,2])
        labels.extend([oid]*per_object)
        part_labels.extend(parts[indices[selected]])
        normals.append(cross[selected]/areas[selected,None])
    return dict(points=np.concatenate(points), normals=np.concatenate(normals),
                labels=np.asarray(labels), part_labels=np.asarray(part_labels))
