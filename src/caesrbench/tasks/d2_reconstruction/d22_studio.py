"""D2.2 studio geometry shared by current reference generation and fixtures."""
from copy import deepcopy
from itertools import product

import numpy as np
from scipy.spatial import ConvexHull

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.tasks.d2_1_single_object_motion.data import asset
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import mesh_scene, sphere

VERSION = 'd2.2-beveled-studio-v1'
PHYSICS_PRIORS = {
    'version': 'd2.2-physics-priors-v1',
    'initial_linear_velocity_m_s': [0., 0., 0.],
    'initial_angular_velocity_rad_s': [0., 0., 0.],
    'gravity_m_s2': [0., 0., -9.81],
    'motion': 'gravity and rigid contact only; no hidden actuation',
    'track': {'lateral_friction': 0., 'rolling_resistance': 0., 'spinning_resistance': 0.},
    'tabletop': 'frictional',
    'linear_damping': 0., 'angular_damping': 0., 'restitution': 0.,
    'collisions': 'closed convex target meshes identical to visible surfaces; fixed table and continuous triangle-mesh track',
    'scope': 'prior information only; authored animation accepted; no parameter recovery or simulator replay required',
}


def beveled_box(size, color, radius=.002):
    """Closed convex rounded box, with exact requested outer dimensions."""
    half = np.asarray(size, dtype=float) / 2
    if not 0 < radius < half.min():
        raise ValueError('Bevel radius must be inside the box')
    directions = np.array([v for v in product((-1., 0., 1.), repeat=3) if any(v)])
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    core = np.array(list(product((-1., 1.), repeat=3))) * (half - radius)
    points = np.unique((core[:, None, :] + radius * directions).reshape(-1, 3), axis=0)
    hull = ConvexHull(points)
    faces = hull.simplices.copy()
    for i, face in enumerate(faces):
        a, b, c = points[face]
        if np.dot(np.cross(b-a, c-a), hull.equations[i, :3]) < 0:
            faces[i] = face[[0, 2, 1]]
    used = np.unique(faces)
    remap = {old: new for new, old in enumerate(used)}
    faces = np.array([[remap[v] for v in f] for f in faces])
    points = points[used]
    result = mesh_scene(points, faces.tolist(), color)
    # Analytic rounded-box normals preserve flat faces and smooth the bevel.
    normals = points - np.clip(points, -half+radius, half-radius)
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    result['meshes'][0]['normals'] = normals[faces].tolist()
    return result


def scene(variant=0):
    from caesrbench.tasks.d2_2_contact_motion.physics import scene as legacy_scene
    assets, positions, masses, context, parts = legacy_scene(variant)
    for aid, record in assets.items():
        original = record['scene']
        dimensions = np.ptp(np.asarray(original['meshes'][0]['vertices']), axis=0)
        if aid == 'a0':
            surface = sphere(float(dimensions.max()/2), original['materials'][0]['color'], rings=23, sectors=48)
            mesh = surface['meshes'][0]
            vertices = np.asarray(mesh['vertices'])
            normals = vertices / np.linalg.norm(vertices, axis=1)[:, None]
            mesh['normals'] = normals[np.asarray(mesh['triangles'])].tolist()
        else:
            surface = beveled_box(dimensions, original['materials'][0]['color'])
        assets[aid] = asset(surface)
    # A shared-vertex curved surface avoids independent plank seams. The same
    # closed triangle mesh is both the visible ramp and static concave collider.
    angles = np.linspace(0, np.pi/2, 129)
    vertices = [[-.65-r*np.cos(t), y, .65-r*np.sin(t)]
                for t in angles for r, y in ((.65,-.19),(.65,.19),(.68,-.19),(.68,.19))]
    faces = []
    for i in range(len(angles)-1):
        a, b = 4*i, 4*(i+1)
        for quad in ((a,a+1,b+1,b),(a+2,b+2,b+3,a+3),
                     (a,b,b+2,a+2),(a+1,a+3,b+3,b+1)):
            faces.extend([[quad[0],quad[1],quad[2]],[quad[0],quad[2],quad[3]]])
    for quad in ((0,2,3,1),(512,513,515,514)):
        faces.extend([[quad[0],quad[1],quad[2]],[quad[0],quad[2],quad[3]]])
    faces = [face[::-1] for face in faces]  # outward winding, including the concave running surface
    ramp = mesh_scene(vertices, faces, [.38,.43,.47])
    context['meshes'] = context['meshes'][:1] + ramp['meshes']
    context['materials'] = context['materials'][:1] + ramp['materials']
    context['meshes'][1]['materials'] = [1]*len(faces)
    parts = parts[:1] + [dict(vertices=vertices, triangles=faces, friction=0.)]
    return assets, positions, masses, context, parts


def appearance(assets, context, capture, *, yaw=0):
    from caesrbench.tasks.d2_2_contact_motion.appearance import apply
    assets, context, capture = apply(assets, context, capture, yaw=yaw)
    from caesrbench.domains.procedural_materials import promote
    # Satin finishes retain highlights without turning the ball into a mirror.
    for aid, record in assets.items():
        record['scene'] = promote(record['scene'])
        material = record['scene']['materials'][0]
        material.update(roughness=.38 if aid == 'a0' else .46, metallic=.18 if aid == 'a0' else 0.)
        material['procedural'] = dict(kind='noise', color=(np.asarray(material['color'])*.9).tolist(),
            scale=[80., 80., 80.], detail=2., roughness=.5)
        record['sha256'] = asset_digest(record)
    context = promote(context)
    for material in context['materials']:
        material['roughness'] = max(.45, material['roughness'])
        material['metallic'] = min(.25, material['metallic'])
        if material['metallic'] == 0:
            material['procedural'] = dict(kind='noise', color=(np.asarray(material['color'])*.88).tolist(),
                scale=[3., 180., 5.], detail=2., roughness=.6)
    for binding in capture['bindings']:
        binding['asset_sha256'] = assets[binding['asset_id']]['sha256']
    return assets, context, capture


def verify_physics(evidence):
    """Fail before publishing a disclosure that disagrees with measured setup."""
    if evidence.get('engine_version') != '3.2.7' or evidence.get('gravity_m_s2') != [0, 0, -9.81]:
        raise ValueError('Unqualified engine or gravity')
    velocities = np.asarray(evidence['initial_velocities'])
    if velocities.shape != (10, 2, 3) or not np.array_equal(velocities, np.zeros_like(velocities)):
        raise ValueError('Bodies must start at rest')
    audit = evidence['dynamics_audit']
    roles = [body['role'] for body in audit]
    if roles.count('tabletop') != 1 or roles.count('track') != 1 or roles.count('target') != 10 or len(roles) != 12:
        raise ValueError('Incomplete studio dynamics audit')
    for body in audit:
        if any(body[k] != 0 for k in ('rolling_friction', 'spinning_friction', 'restitution')):
            raise ValueError('Unexpected contact resistance')
        if body['role'] == 'track' and body['lateral_friction'] != 0:
            raise ValueError('Track must be frictionless')
        if body['role'] in ('tabletop', 'target') and body['lateral_friction'] <= 0:
            raise ValueError('Tabletop/target contacts must be frictional')
    if sum(b['role'] == 'target' for b in audit) != 10 or not evidence['release_ball']:
        raise ValueError('Incomplete or externally held episode')
    if evidence.get('damping') != {'linear': 0., 'angular': 0.}:
        raise ValueError('Undisclosed damping')
    return deepcopy(PHYSICS_PRIORS)
