"""Surface integrals shared by public native audits and numeric judging."""
import numpy as np

VERSION = 'd3-rest-area-measurement-v1'


def triangle_areas(vertices, faces):
    t = np.asarray(vertices)[faces]
    return np.linalg.norm(np.cross(t[:, 1]-t[:, 0], t[:, 2]-t[:, 0]), axis=1)/2


def surface_mean_square(values, rest, faces):
    """Exact integral of squared piecewise-linear vector fields / neutral area.

    E[|sum(lambda_i*u_i)|^2] = (sum|u_i|^2 + |sum u_i|^2)/12.
    A vertex-lumped quadrature would still change under exact subdivision.
    """
    area = triangle_areas(rest, faces)
    total = float(area.sum())
    if total <= 1e-20:
        raise ValueError('Degenerate rest surface')
    u = np.asarray(values)[faces]
    integral = (np.sum(u*u, axis=(1, 2)) + np.sum(u.sum(axis=1)**2, axis=1))/12
    return float(np.dot(area, integral)/total)


def area_deformation(vertices, rest, faces):
    """Area mean absolute principal stretch error; rest-area collapse fraction."""
    area = triangle_areas(rest, faces)
    valid = area > 1e-20
    if not valid.any():
        raise ValueError('Degenerate rest surface')
    f = faces[valid]; r = rest[f]; v = vertices[f]
    e1, e2 = r[:, 1]-r[:, 0], r[:, 2]-r[:, 0]
    length = np.linalg.norm(e1, axis=1)
    tangent = e1/length[:, None]
    along = np.sum(e2*tangent, axis=1)
    height = 2*area[valid]/length
    # Map an orthonormal 2D neutral tangent basis into posed 3D.
    a = (v[:, 1]-v[:, 0])/length[:, None]
    b = ((v[:, 2]-v[:, 0])-a*along[:, None])/height[:, None]
    stretches = np.linalg.svd(np.stack((a, b), axis=2), compute_uv=False)
    strain = float(np.dot(area[valid], np.abs(stretches-1).mean(axis=1))/area[valid].sum())
    posed = triangle_areas(vertices, faces)
    collapse = float(area[posed < .2*area].sum()/area.sum())
    return strain, collapse
