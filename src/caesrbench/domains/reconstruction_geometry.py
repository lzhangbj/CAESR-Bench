"""Closed-convex reconstructed surface validation; never silently convexify assets."""
from collections import Counter
import numpy as np
from scipy.spatial import ConvexHull, QhullError


def validate_closed_convex(scene):
    """Require a consistently wound closed surface equal to its convex hull.

    Coplanar retriangulation and welded material seams are accepted. Open meshes,
    concavity, internal faces and disconnected shells are rejected. Return the
    validated hull triangulation for trusted collision geometry construction.
    """
    vertices, triangles, offset = [], [], 0
    for mesh in scene['meshes']:
        vertices.extend(mesh['vertices'])
        triangles.extend((np.asarray(mesh['triangles'], dtype=int)+offset).tolist())
        offset += len(mesh['vertices'])
    vertices = np.asarray(vertices, dtype=float)
    triangles = np.asarray(triangles, dtype=int)
    if len(vertices) < 4 or len(triangles) < 4 or not np.isfinite(vertices).all():
        raise ValueError('Closed-convex target requires a finite volumetric surface')
    # Weld exact geometric seams without altering collision geometry.
    _, welded = np.unique(vertices, axis=0, return_inverse=True)
    edges, winding = Counter(), Counter()
    for face in welded[triangles]:
        for a,b in zip(face, np.roll(face, -1)):
            if a == b:
                raise ValueError('Closed-convex target has a degenerate edge')
            key = tuple(sorted((int(a),int(b))))
            edges[key] += 1
            winding[key] += 1 if a < b else -1
    if any(count != 2 for count in edges.values()) or any(winding.values()):
        raise ValueError('Closed-convex target requires closed consistently wound mesh edges')
    try:
        hull = ConvexHull(vertices)
    except QhullError as error:
        raise ValueError('Closed-convex target has no valid three-dimensional hull') from error
    tri = vertices[triangles]
    cross = np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])
    area = float(np.linalg.norm(cross, axis=1).sum()/2)
    volume = abs(float(np.einsum('ij,ij->i', tri[:,0], np.cross(tri[:,1],tri[:,2])).sum()/6))
    if hull.volume <= 1e-15 or not np.isclose(volume,hull.volume,rtol=1e-7,atol=1e-12) or not np.isclose(area,hull.area,rtol=1e-7,atol=1e-10):
        raise ValueError('Target surface must be convex without internal or disconnected surfaces')
    faces = []
    for face, plane in zip(hull.simplices,hull.equations):
        a,b,c = vertices[face]
        if np.dot(np.cross(b-a,c-a),plane[:3]) < 0:
            face = face[::-1]
        faces.append(face.tolist())
    return dict(vertices=vertices, triangles=np.asarray(faces,dtype=np.int32), volume_m3=float(hull.volume))
