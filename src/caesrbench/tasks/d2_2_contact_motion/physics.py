"""Private gravity-driven reference generation; never installed in agent/judge tools.

All bodies start at rest. Only gravity and rigid contact forces advance them;
there are no prescribed trajectories, launch impulses, or timed domino triggers.
"""
from importlib.metadata import version
import math

import numpy as np

from caesrbench.domains.animated_scene import rotation
from caesrbench.tasks.d2_1_single_object_motion.data import asset, binding
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, sphere

VERSION = 'd2.2-quarter-track-domino-v2'
DURATION = 3.0
STEP = 1 / 1920
CAPTURE_HZ = 480
DOMINO_COUNT = 7


def scene(variant=0):
    """Return the same visible convex geometry used by the physics solver."""
    radius = .09 if (variant // 2) % 2 else .10
    assets = {'a0': asset(sphere(radius, [.92, .22, .10], rings=15, sectors=32)),
              'a1': asset(box([.075, .22, .32], [.15, .62, .85]))}
    colors = [[.92,.65,.12], [.58,.32,.80], [.15,.70,.58], [.90,.35,.52],
              [.22,.45,.85], [.90,.48,.12], [.55,.72,.20]]
    positions = [[-1.3 + radius, 0, .65], [-.35, 0, .16]]
    masses = [.16, .10]
    for i in range(DOMINO_COUNT):
        assets[f'a{i+2}'] = asset(box([.035, .16, .26], colors[i]))
        positions.append([-.13 + .18*i, 0, .13])
        masses.append(.045)
    assets['a9'] = asset(box([.16, .16, .20], [.40,.75,.35]))
    positions.append([.35, .55, .10])
    masses.append(0)

    # A quarter-circle channel with a vertical entrance and horizontal exit.
    # Tangential planks tile the arc; their exact meshes are both seen and hit.
    context = box([3.4, 1.8, .06], [.38,.38,.40])
    for v in context['meshes'][0]['vertices']:
        v[2] -= .03
    static_parts = [([3.4,1.8,.06], [0,0,-.03], [1,0,0,0], .65)]
    segments = 64
    for i in range(segments):
        theta = (i + .5) * math.pi / (2*segments)
        beta = math.pi/2 - theta
        q = [math.cos(beta/2), 0, math.sin(beta/2), 0]
        normal = np.array([math.cos(theta), 0, math.sin(theta)])
        p = np.array([-.65-.65*math.cos(theta), 0, .65-.65*math.sin(theta)]) - .015*normal
        size = [2*.65*math.tan(math.pi/(4*segments)), .38, .03]
        plank = box(size, [.25,.32,.40])
        offset = len(context['materials'])
        context['materials'].extend(plank['materials'])
        mesh = plank['meshes'][0]
        mesh['vertices'] = (np.asarray(mesh['vertices']) @ rotation(q).T + p).tolist()
        mesh['normals'] = (np.asarray(mesh['normals']) @ rotation(q).T).tolist()
        mesh['materials'] = [offset]*len(mesh['triangles'])
        context['meshes'].append(mesh)
        static_parts.append((size, p.tolist(), q, 0.))
    return assets, positions, masses, context, static_parts


def simulate(variant=0, *, step=STEP, release_ball=True, studio=False):
    """Bake a deterministic Bullet run and retain solver evidence privately."""
    try:
        import pybullet as pb
    except ImportError as exc:
        raise RuntimeError('D2.2 preparation requires the d2-physics extra (pybullet==3.2.7)') from exc
    if version('pybullet') != '3.2.7':
        raise RuntimeError('D2.2 reference generation requires pybullet==3.2.7')
    scene_factory = scene
    if studio:
        from caesrbench.tasks.d2_reconstruction.d22_studio import scene as scene_factory
    assets, positions, masses, context, parts = scene_factory(variant)
    client = pb.connect(pb.DIRECT)
    try:
        pb.setPhysicsEngineParameter(fixedTimeStep=step, numSolverIterations=100,
                                    deterministicOverlappingPairs=1, physicsClientId=client)
        pb.setGravity(0,0,-9.81,physicsClientId=client)
        dynamics_audit = []
        for part_index, part in enumerate(parts):
            if isinstance(part, dict):
                friction = part['friction']
                shape = pb.createCollisionShape(pb.GEOM_MESH, vertices=part['vertices'],
                    indices=np.asarray(part['triangles']).ravel().tolist(),
                    flags=pb.GEOM_FORCE_CONCAVE_TRIMESH, physicsClientId=client)
                body = pb.createMultiBody(0, shape, physicsClientId=client)
            else:
                size, p, q, friction = part
                shape = pb.createCollisionShape(pb.GEOM_BOX, halfExtents=(np.array(size)/2).tolist(), physicsClientId=client)
                body = pb.createMultiBody(0, shape, basePosition=p, baseOrientation=[*q[1:],q[0]], physicsClientId=client)
            pb.changeDynamics(body,-1,lateralFriction=friction,restitution=0,collisionMargin=0,
                              rollingFriction=0,spinningFriction=0,physicsClientId=client)
            if studio:
                info = pb.getDynamicsInfo(body,-1,physicsClientId=client)
                dynamics_audit.append(dict(role='tabletop' if part_index == 0 else 'track',
                    lateral_friction=info[1], restitution=info[5], rolling_friction=info[6], spinning_friction=info[7]))
        bodies = []
        for i, (p, mass) in enumerate(zip(positions,masses)):
            vertices = assets[f'a{i}']['scene']['meshes'][0]['vertices']
            if i == 0 or studio:
                shape = pb.createCollisionShape(pb.GEOM_MESH, vertices=vertices, physicsClientId=client)
            else:
                shape = pb.createCollisionShape(pb.GEOM_BOX, halfExtents=np.max(vertices,axis=0).tolist(), physicsClientId=client)
            body = pb.createMultiBody(mass if i or release_ball else 0, shape, basePosition=p, physicsClientId=client)
            pb.changeDynamics(body,-1,lateralFriction=.55,restitution=0,linearDamping=0,
                              angularDamping=0,rollingFriction=0 if studio else .002,spinningFriction=0 if studio else .002,
                              collisionMargin=0,physicsClientId=client)
            pb.resetBaseVelocity(body,[0,0,0],[0,0,0],physicsClientId=client)
            bodies.append(body)
            if studio:
                info = pb.getDynamicsInfo(body,-1,physicsClientId=client)
                dynamics_audit.append(dict(role='target', lateral_friction=info[1],
                    restitution=info[5], rolling_friction=info[6], spinning_friction=info[7]))
        count = round(DURATION/step)
        if not math.isclose(count*step,DURATION):
            raise ValueError('Physics step must divide the capture interval')
        stride = round(1/(CAPTURE_HZ*step))
        if stride < 1 or not math.isclose(stride*step,1/CAPTURE_HZ):
            raise ValueError('Physics step must divide the 480 Hz capture step')
        tracks = [binding(f't{i}',f'a{i}',assets[f'a{i}'],[],[]) for i in range(len(bodies))]
        first_contacts = {}
        velocities = []
        max_penetration = 0.
        energies = []
        for k in range(count+1):
            t = k*step
            energy = 0.
            sample_velocity = []
            for i, body in enumerate(bodies if k % stride == 0 else []):
                p, q = pb.getBasePositionAndOrientation(body,physicsClientId=client)
                v, w = pb.getBaseVelocity(body,physicsClientId=client)
                inertia = pb.getDynamicsInfo(body,-1,physicsClientId=client)[2]
                local_w = rotation([q[3],*q[:3]]).T @ w
                energy += masses[i]*(9.81*p[2]+np.dot(v,v)/2) + np.dot(inertia,local_w**2)/2
                tracks[i]['times'].append(t)
                tracks[i]['translations'].append(list(p))
                tracks[i]['quaternions'].append([q[3],*q[:3]])
                sample_velocity.append([list(v),list(w)])
            if k % stride == 0:
                energies.append(float(energy))
                velocities.append(sample_velocity)
            for c in pb.getContactPoints(physicsClientId=client):
                max_penetration = max(max_penetration, -c[8])
                if c[1] in bodies and c[2] in bodies and c[9] > 0:
                    pair = tuple(sorted((bodies.index(c[1]),bodies.index(c[2]))))
                    first_contacts.setdefault(pair,t)
            if k < count:
                pb.stepSimulation(physicsClientId=client)
        # Stationary context target has exact fixed channels, not redundant samples.
        tracks[-1]['times'] = [0,DURATION]
        tracks[-1]['translations'] = [tracks[-1]['translations'][0]]*2
        tracks[-1]['quaternions'] = [[1,0,0,0]]*2
        evidence = dict(generator=VERSION,engine='pybullet',engine_version=version('pybullet'),
                        step_seconds=step,capture_hz=CAPTURE_HZ,solver_iterations=100,gravity_m_s2=[0,0,-9.81],
                        initial_velocities=velocities[0],masses_kg=masses,
                        energy_joules=energies,velocities=velocities,
                        max_solver_penetration_m=max_penetration,
                        first_contacts=[dict(pair=[f't{a}',f't{b}'],time=t) for (a,b),t in first_contacts.items()],
                        release_ball=release_ball,collision_geometry='supplied convex meshes; identical static track boxes')
    finally:
        pb.disconnect(client)

    # Rotate the entire experiment, including its fixed track. These transforms
    # preserve the physics and do not alter the independently fixed camera rig.
    yaw = (math.pi if variant%2 else 0) + (math.pi/6 if (variant//4)%2 else 0)
    if yaw:
        from caesrbench.tasks.d2_common.quaternions import quaternion_product
        q = [math.cos(yaw/2),0,0,math.sin(yaw/2)]
        r = rotation(q)
        for track in tracks:
            track['translations'] = (np.asarray(track['translations']) @ r.T).tolist()
            track['quaternions'] = [quaternion_product(q,p) for p in track['quaternions']]
        for mesh in context['meshes']:
            mesh['vertices'] = (np.asarray(mesh['vertices']) @ r.T).tolist()
            mesh['normals'] = (np.asarray(mesh['normals']) @ r.T).tolist()
    evidence['world_yaw_radians'] = yaw
    if studio:
        from caesrbench.tasks.d2_reconstruction.d22_studio import appearance, VERSION as STUDIO_VERSION, verify_physics
        evidence.update(generator=STUDIO_VERSION, dynamics_audit=dynamics_audit,
                        damping={'linear':0., 'angular':0.},
                        collision_geometry='convex hulls of exact visible target vertices; continuous visible triangle-mesh track')
        if release_ball:
            evidence['verified_public_priors'] = verify_physics(evidence)
        assets, context, result = appearance(assets, context,
            dict(version='d2-animation-v1',interval=[0,DURATION],bindings=tracks), yaw=yaw)
        tracks = result['bindings']
    return assets, context, dict(version='d2-animation-v1',interval=[0,DURATION],bindings=tracks), evidence
