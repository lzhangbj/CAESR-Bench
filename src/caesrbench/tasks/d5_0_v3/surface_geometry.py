"""Fixed area-weighted surface quadrature for rigid-pose RMS (no physics)."""
import hashlib
import json
from pathlib import Path
import numpy as np

METHOD = 'triangle_degree2_three_point_area_quadrature'

def mesh_triangles(path, scale):
    vertices, faces = [], []
    for line in Path(path).read_text().splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == 'v':
            vertices.append([float(x) for x in fields[1:4]])
        elif fields[0] == 'f':
            face = [int(x.split('/')[0]) - 1 for x in fields[1:]]
            if min(face) < 0:
                raise ValueError('Positive OBJ indices required')
            faces.extend([[face[0], face[k], face[k+1]] for k in range(1, len(face)-1)])
    v = np.asarray(vertices, dtype=float) * scale
    t = v[np.asarray(faces, dtype=int)]
    if not np.isfinite(t).all() or t.shape[1:] != (3, 3):
        raise ValueError('Invalid mesh')
    return v, t

def quadrature(triangles):
    t = np.asarray(triangles, dtype=float)
    area = np.linalg.norm(np.cross(t[:,1]-t[:,0], t[:,2]-t[:,0]), axis=1)/2
    t, area = t[area > 0], area[area > 0]
    if not len(t):
        raise ValueError('Empty surface')
    bary = np.array([[2/3,1/6,1/6],[1/6,2/3,1/6],[1/6,1/6,2/3]])
    points = np.einsum('ka,naj->nkj', bary, t).reshape(-1,3)
    weights = np.repeat(area / (3*area.sum()), 3)
    return points, weights

def moments(points, weights):
    p, w = np.asarray(points), np.asarray(weights)
    return w @ p, np.einsum('n,ni,nj->ij', w, p, p)

def rms_errors(pred_rotation, pred_position, ref_rotation, ref_position, symmetries, mean, second):
    """Exact moment evaluation of the frozen weighted point formula, per symmetry."""
    delta = np.asarray(pred_position)-np.asarray(ref_position)
    a = pred_rotation[None,:,:] - ref_rotation @ symmetries
    squared = (np.einsum('sij,jk,sik->s', a, second, a)
               + 2*np.einsum('i,sij,j->s', delta, a, mean) + delta @ delta)
    return np.sqrt(np.maximum(squared, 0.))

def write_samples(mesh, scale, path):
    v, triangles = mesh_triangles(mesh, scale)
    points, weights = quadrature(triangles)
    data = dict(schema='d50-surface-quadrature-v1', method=METHOD, units='m',
                mesh_sha256=hashlib.sha256(Path(mesh).read_bytes()).hexdigest(),
                scale=scale, points_m=points.tolist(), weights=weights.tolist())
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, allow_nan=False)+'\n')
    return dict(surface_samples=str(path), sample_count=len(points),
                surface_samples_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                bounding_box_diagonal_m=float(np.linalg.norm(np.ptp(v, axis=0))))


def uniform_surface_samples(triangles, count=256, seed=20261021):
    """Fixed seeded area-uniform triangle/barycentric draws; equal point weights."""
    t = np.asarray(triangles, dtype=float)
    area = np.linalg.norm(np.cross(t[:,1]-t[:,0], t[:,2]-t[:,0]), axis=1)/2
    if type(count) is not int or count <= 0 or not np.isfinite(area).all() or area.sum() <= 0:
        raise ValueError('Invalid surface sampling')
    rng = np.random.Generator(np.random.PCG64(seed))
    ids = rng.choice(len(t), size=count, p=area/area.sum())
    draws = rng.random((count, 2)); root = np.sqrt(draws[:,0])
    bary = np.column_stack([1-root, root*(1-draws[:,1]), root*draws[:,1]])
    return np.einsum('ni,nij->nj', bary, t[ids]), ids, bary


def write_point_samples(mesh, scale, path, count=256, seed=20261021):
    _, triangles = mesh_triangles(mesh, scale)
    points, ids, bary = uniform_surface_samples(triangles, count, seed)
    data = dict(schema='d50-uniform-trajectory-points-1', method='pcg64_area_uniform_barycentric',
        seed=seed, units='m', mesh_sha256=hashlib.sha256(Path(mesh).read_bytes()).hexdigest(),
        scale=scale, points_m=points.tolist(), triangle_ids=ids.tolist(), barycentric=bary.tolist())
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, allow_nan=False)+'\n')
    return dict(point_samples=str(path), point_sample_count=count,
        point_samples_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest())
