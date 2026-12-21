"""Maintainer-only Bullet adapter. NEVER ship this module to the coding agent.

The geometry service uses only reset/shape/contact calls; the private reference
also uses stepping. Sharing this file is not an isolation boundary.
"""
from pathlib import Path
import importlib.metadata
import hashlib

import numpy as np
import pybullet as pb

from .state import validate_state

ENGINE = dict(restitutionVelocityThreshold=0., warmStartingFactor=0.,
              useSplitImpulse=1, contactSlop=0., contactERP=.08, enableConeFriction=0,
              deterministicOverlappingPairs=1, numSolverIterations=50,
              fixedTimeStep=1 / 240, numSubSteps=0)


def backend_identity():
    return {'distribution': 'pybullet', 'version': importlib.metadata.version('pybullet'),
            'api_version': pb.getAPIVersion(),
            'binary_sha256': hashlib.sha256(Path(pb.__file__).read_bytes()).hexdigest()}


class World:
    def __init__(self, scene, asset_root):
        self.scene = scene
        self.asset_root = Path(asset_root).resolve()
        self.client = pb.connect(pb.DIRECT)
        self.ids = {}
        self.ticks = 0

    def close(self):
        if self.client is not None:
            pb.disconnect(self.client)
            self.client = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def call(self, name, *args, **kwargs):
        return getattr(pb, name)(*args, physicsClientId=self.client, **kwargs)

    def reset(self, state, *, maximal=True, explicit_inertia=True):
        validate_state(state, [b['object_id'] for b in self.scene['bodies']], 0)
        self.call('resetSimulation')
        self.call('setPhysicsEngineParameter', **self.scene['engine'])
        self.call('setGravity', *self.scene['gravity_m_s2'])
        self.ids = {}
        self.ticks = 0
        rows = {b['object_id']: b for b in state['bodies']}
        for body in [self.scene['floor'], *self.scene['bodies']]:
            name = body['object_id']
            fixed = name == 'floor'
            path = (self.asset_root / body['shape'] / 'object.urdf').resolve()
            if not path.is_relative_to(self.asset_root):
                raise ValueError('Invalid asset path')
            i = self.call('loadURDF', str(path), useFixedBase=fixed,
                          globalScaling=body['scale'], useMaximalCoordinates=maximal)
            self.ids[name] = i
            self.call('changeDynamics', i, -1, mass=body['mass_kg'],
                      lateralFriction=body['friction'], restitution=body['restitution'],
                      linearDamping=0., angularDamping=0., rollingFriction=0., spinningFriction=0.,
                      contactProcessingThreshold=0.)
            if explicit_inertia and not fixed:
                self.call('changeDynamics', i, -1, localInertiaDiagonal=body['inertia_diagonal_kg_m2'])
            if not fixed:
                s = rows[name]
                self.call('resetBasePositionAndOrientation', i, s['position_m'], s['quaternion_xyzw'])
                self.call('resetBaseVelocity', i, s['linear_velocity_m_s'], s['angular_velocity_rad_s'])

    def state(self):
        rows = []
        for body in self.scene['bodies']:
            name = body['object_id']
            i = self.ids[name]
            p, q = self.call('getBasePositionAndOrientation', i)
            v, w = self.call('getBaseVelocity', i)
            rows.append(dict(object_id=name, position_m=list(p), quaternion_xyzw=list(q),
                             linear_velocity_m_s=list(v), angular_velocity_rad_s=list(w)))
        return dict(time_s=self.ticks * self.scene['engine']['fixedTimeStep'], bodies=rows)

    def advance(self, dt):
        tick = self.scene['engine']['fixedTimeStep']
        count = round(dt / tick)
        if count <= 0 or abs(count * tick - dt) > 1e-9:
            raise ValueError('advance must be a positive integer number of reference ticks')
        for _ in range(count):
            self.call('stepSimulation')
        self.ticks += count

    def contacts(self):
        """Strip every non-geometric field, canonicalize orientation/order."""
        self.call('performCollisionDetection')
        reverse = {v: k for k, v in self.ids.items()}
        out = []
        for row in self.call('getContactPoints'):
            a, b = reverse[row[1]], reverse[row[2]]
            pa, pbb, normal = list(row[5]), list(row[6]), list(row[7])
            if a > b:
                a, b, pa, pbb, normal = b, a, pbb, pa, [-x for x in normal]
            out.append(dict(body_a=a, body_b=b, point_a_world_m=pa, point_b_world_m=pbb,
                            normal_b_to_a_world=normal, signed_separation_m=row[8]))
        return sorted(out, key=lambda c: (c['body_a'], c['body_b'], *c['point_a_world_m'], *c['point_b_world_m']))


def rollout(scene, assets, initial, times):
    from .state import validate_times
    validate_times(times, scene['engine']['fixedTimeStep'])
    with World(scene, assets) as world:
        world.reset(initial)
        result, events = [], []
        for target in times:
            world.advance(target - world.ticks * scene['engine']['fixedTimeStep'])
            result.append(world.state())
            events.append(sorted({(c['body_a'], c['body_b']) for c in world.contacts()
                                  if c['signed_separation_m'] <= 0}))
        return result, events
